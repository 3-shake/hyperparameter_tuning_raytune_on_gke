"""Ray Tune で LightGBM のハイパーパラメータを並列チューニングする。

題材は Covertype（森林の植生を 54 個の特徴量から 7 クラスに分類する表形式データ、約 58 万行）。
GPU を使わず CPU だけで学習できる。

同じスクリプトを、引数だけ変えて次の 3 パターンで実行し、実行時間を比べる。

  A. 逐次        : ワーカー 1 台、同時に動かすトライアルは 1 つ（--max-concurrent 1）
  B. 1 ノード並列 : ワーカー 1 台、7 トライアルを同時に動かす
  C. 分散        : ワーカー 4 台、28 トライアルを同時に動かす

探索はランダムサーチで乱数シードを固定しているため、どのパターンでも
「同じ 56 個のハイパーパラメータの組み合わせ」を試す。LightGBM も deterministic=True で
1 スレッド学習なので、各トライアルの精度はパターンによらず同じになる。違うのは実行時間だけ。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import lightgbm as lgb
import numpy as np
import ray
from ray import tune
from ray.tune.schedulers import ASHAScheduler, FIFOScheduler
from ray.tune.search import BasicVariantGenerator
from sklearn.datasets import fetch_covtype
from sklearn.model_selection import train_test_split

METRIC = "valid_accuracy"
MODE = "max"

# 探索空間。学習率や葉の数で 1 トライアルの所要時間が大きく変わるため、
# トライアルごとに長さがばらばらになる（Ray が空いた CPU に次々と割り当てる様子がわかる）
SEARCH_SPACE = {
    "learning_rate": tune.loguniform(0.02, 0.3),
    "num_leaves": tune.lograndint(16, 256),
    "min_child_samples": tune.randint(5, 100),
    "feature_fraction": tune.uniform(0.5, 1.0),
    "bagging_fraction": tune.uniform(0.5, 1.0),
    "lambda_l1": tune.loguniform(1e-8, 10.0),
    "lambda_l2": tune.loguniform(1e-8, 10.0),
}


def load_data(train_rows: int, valid_rows: int, seed: int) -> dict[str, np.ndarray]:
    """Covertype を読み込み、学習用と検証用に分ける。

    コンテナイメージにはビルド時にダウンロード済みのデータを入れてある（SCIKIT_LEARN_DATA）。
    """
    X, y = fetch_covtype(return_X_y=True)
    y = y - 1  # ラベルを 1〜7 から 0〜6 にする
    X_train, X_valid, y_train, y_valid = train_test_split(
        X.astype(np.float32),
        y.astype(np.int32),
        train_size=train_rows,
        test_size=valid_rows,
        stratify=y,
        random_state=seed,
    )
    return {"X_train": X_train, "y_train": y_train, "X_valid": X_valid, "y_valid": y_valid}


def train_lgbm(config: dict, data: dict, cpus_per_trial: int, max_rounds: int, report_every: int) -> None:
    """1 トライアル分の学習。Ray が空いている CPU を見つけて、この関数を実行する。"""
    started_at = time.time()
    params = {
        "objective": "multiclass",
        "num_class": 7,
        "metric": ["multi_error", "multi_logloss"],
        "num_threads": cpus_per_trial,  # Ray が割り当てた CPU 数だけスレッドを使う
        "deterministic": True,
        "force_row_wise": True,
        "bagging_freq": 1,
        "seed": 42,
        "verbosity": -1,
        **config,
    }
    dtrain = lgb.Dataset(data["X_train"], data["y_train"])
    dvalid = lgb.Dataset(data["X_valid"], data["y_valid"], reference=dtrain)

    def report_to_tune(env: lgb.callback.CallbackEnv) -> None:
        # report_every ラウンドごとに途中経過を Ray Tune に送る（ASHA で打ち切るときに使う）
        rounds = env.iteration + 1
        if rounds % report_every != 0:
            return
        scores = {name: value for _, name, value, _ in env.evaluation_result_list}
        tune.report(
            {
                METRIC: 1.0 - scores["multi_error"],
                "valid_logloss": scores["multi_logloss"],
                "num_rounds": rounds,
                "trial_started_at": started_at,
                "reported_at": time.time(),
                "finished_training": False,
            }
        )

    booster = lgb.train(
        params,
        dtrain,
        num_boost_round=max_rounds,
        valid_sets=[dvalid],
        valid_names=["valid"],
        callbacks=[lgb.early_stopping(stopping_rounds=30, verbose=False), report_to_tune],
    )

    # 最後に、early stopping で選ばれたラウンドの精度を報告する
    best = booster.best_score["valid"]
    tune.report(
        {
            METRIC: 1.0 - best["multi_error"],
            "valid_logloss": best["multi_logloss"],
            "num_rounds": booster.best_iteration,
            "trial_started_at": started_at,
            "reported_at": time.time(),
            "finished_training": True,
        }
    )


def write_summary(summary: dict, output_dir: str | None, storage_path: str | None, experiment: str) -> None:
    """結果のまとめを JSON で保存する。標準出力にも 1 行で出す（ray job logs から拾えるように）。"""
    text = json.dumps(summary, ensure_ascii=False)
    print(f"SUMMARY_JSON {text}")

    if output_dir:
        path = Path(output_dir) / f"{experiment}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"summary saved: {path}")

    if storage_path and storage_path.startswith("gs://"):
        import pyarrow.fs as pafs

        fs, base = pafs.FileSystem.from_uri(storage_path)
        with fs.open_output_stream(f"{base}/summaries/{experiment}.json") as f:
            f.write(json.dumps(summary, ensure_ascii=False, indent=2).encode())
        print(f"summary saved: {storage_path}/summaries/{experiment}.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pattern", required=True, help="比較用のラベル（例: A-sequential, B-single-node, C-distributed）")
    parser.add_argument("--num-samples", type=int, default=56, help="試すハイパーパラメータの組み合わせの数")
    parser.add_argument("--max-concurrent", type=int, default=0, help="同時に動かすトライアルの上限。0 なら空いている CPU の数だけ")
    parser.add_argument("--cpus-per-trial", type=int, default=1, help="1 トライアルが使う CPU 数（LightGBM のスレッド数）")
    parser.add_argument("--train-rows", type=int, default=200_000)
    parser.add_argument("--valid-rows", type=int, default=50_000)
    parser.add_argument("--max-rounds", type=int, default=500, help="ブースティングの最大ラウンド数")
    parser.add_argument("--report-every", type=int, default=10, help="途中経過を報告する間隔（ラウンド）")
    parser.add_argument("--scheduler", choices=["fifo", "asha"], default="fifo", help="asha にすると見込みのないトライアルを途中で打ち切る")
    parser.add_argument("--seed", type=int, default=42, help="探索の乱数シード。同じ値なら同じ組み合わせを試す")
    parser.add_argument("--storage-path", default=os.environ.get("RAY_STORAGE_PATH"), help="結果の保存先（gs://... ）。未指定ならローカル")
    parser.add_argument("--output-dir", default=None, help="まとめ JSON をローカルにも保存するディレクトリ")
    parser.add_argument("--local-num-cpus", type=int, default=None, help="ローカルで試すときの CPU 数（GKE 上では指定しない）")
    args = parser.parse_args()

    # ray job submit で実行したときは、既存の Ray クラスタにつながる
    ray.init(num_cpus=args.local_num_cpus)
    resources = ray.cluster_resources()
    cpu_nodes = [n for n in ray.nodes() if n["Alive"] and n["Resources"].get("CPU", 0) > 0]
    print(f"cluster CPUs={resources.get('CPU')}, nodes with CPU={len(cpu_nodes)}")

    data = load_data(args.train_rows, args.valid_rows, args.seed)
    print(f"train={data['X_train'].shape}, valid={data['X_valid'].shape}")

    # データは with_parameters で Ray のオブジェクトストアに 1 回だけ置き、各ノードに配る
    trainable = tune.with_parameters(
        train_lgbm,
        data=data,
        cpus_per_trial=args.cpus_per_trial,
        max_rounds=args.max_rounds,
        report_every=args.report_every,
    )
    trainable = tune.with_resources(trainable, {"cpu": args.cpus_per_trial})

    if args.scheduler == "asha":
        scheduler = ASHAScheduler(
            time_attr="training_iteration",
            max_t=args.max_rounds // args.report_every + 1,
            grace_period=5,  # 最低 5 回（= 50 ラウンド）は学習させる
            reduction_factor=3,
        )
    else:
        scheduler = FIFOScheduler()

    experiment = f"{args.pattern}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
    tuner = tune.Tuner(
        trainable,
        param_space=SEARCH_SPACE,
        tune_config=tune.TuneConfig(
            metric=METRIC,
            mode=MODE,
            num_samples=args.num_samples,
            # 同時実行数の上限は BasicVariantGenerator に直接渡す。
            # search_alg に BasicVariantGenerator を渡したうえで TuneConfig(max_concurrent_trials=...) を
            # 指定しても、Ray Tune は警告を出すだけで上限を無視する（Ray 2.61 で確認）
            search_alg=BasicVariantGenerator(random_state=args.seed, max_concurrent=args.max_concurrent),
            scheduler=scheduler,
        ),
        run_config=tune.RunConfig(
            name=experiment,
            storage_path=args.storage_path,
            # Spot VM の停止などでトライアルが落ちたら、2 回まで再実行する
            failure_config=tune.FailureConfig(max_failures=2),
        ),
    )

    fit_started_at = time.time()
    results = tuner.fit()
    wall_time_s = time.time() - fit_started_at

    best = results.get_best_result(metric=METRIC, mode=MODE, scope="last")
    trials = []
    for r in results:
        m = r.metrics or {}
        trials.append(
            {
                "trial_id": m.get("trial_id"),
                "started_at": m.get("trial_started_at"),
                "finished_at": m.get("reported_at"),
                "duration_s": (m.get("reported_at") or 0) - (m.get("trial_started_at") or 0),
                METRIC: m.get(METRIC),
                "num_rounds": m.get("num_rounds"),
                # done は Ray Tune の予約キーなので、自前のフラグは finished_training にしている
                "completed": bool(m.get("finished_training")),  # False なら ASHA で打ち切られた
                "hostname": m.get("hostname"),  # Ray Tune が自動で付ける。GKE ではワーカー Pod の名前になる
                "config": r.config,
                "error": str(r.error) if r.error else None,
            }
        )

    summary = {
        "pattern": args.pattern,
        "experiment": experiment,
        "fit_started_at": fit_started_at,
        "wall_time_s": wall_time_s,
        "num_samples": args.num_samples,
        "max_concurrent": args.max_concurrent,
        "cpus_per_trial": args.cpus_per_trial,
        "scheduler": args.scheduler,
        "cluster_cpus": resources.get("CPU"),
        "num_cpu_nodes": len(cpu_nodes),
        "train_rows": args.train_rows,
        "best": {METRIC: best.metrics[METRIC], "num_rounds": best.metrics["num_rounds"], "config": best.config},
        "num_errors": results.num_errors,
        "trials": trials,
    }

    print("=" * 60)
    print(f"pattern        : {args.pattern}")
    print(f"wall time      : {wall_time_s:,.1f} s ({wall_time_s / 60:.1f} min)")
    print(f"trials         : {len(trials)} (errors: {results.num_errors})")
    print(f"best accuracy  : {best.metrics[METRIC]:.4f}")
    print(f"best config    : {best.config}")
    print("=" * 60)

    write_summary(summary, args.output_dir, args.storage_path, experiment)


if __name__ == "__main__":
    main()
