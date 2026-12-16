"""tune_lgbm.py が出力したまとめ JSON を読み込み、パターンごとの比較表とグラフを作る。

使い方:
    uv run --group plot python compare.py ../results/*.json --out-dir ../results

出力:
    - 標準出力に Markdown の比較表（そのまま記事に貼れる）
    - wall_time.png : パターンごとの実行時間（横棒）
    - timeline.png  : トライアルがいつ、どのワーカーで動いたか（パターンごとに 1 段）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from matplotlib import font_manager  # noqa: E402

# 日本語フォント（macOS → Linux の順に、インストールされている最初のものを使う）
_installed = {f.name for f in font_manager.fontManager.ttflist}
plt.rcParams["font.family"] = next(
    (name for name in ["Hiragino Sans", "Noto Sans CJK JP", "IPAexGothic"] if name in _installed), "DejaVu Sans"
)

SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e5e5e5"
# カテゴリ色（ワーカーごとの色）。この順で割り当てる
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def load(paths: list[str]) -> list[dict]:
    """まとめ JSON を読み込み、同じパターンが複数あれば最後に実行したものだけを残す。

    やり直したパターン（例: 同時実行数の上限が効いていなかった 1 回目の A）を
    表とグラフの両方から外すため。外したファイルは標準エラーに出す。
    """
    latest: dict[str, tuple[str, dict]] = {}
    for p in paths:
        s = json.loads(Path(p).read_text())
        kept = latest.get(s["pattern"])
        if kept is None or s["fit_started_at"] > kept[1]["fit_started_at"]:
            if kept is not None:
                print(f"skip: {kept[0]}（{s['pattern']} の古い実行）", file=sys.stderr)
            latest[s["pattern"]] = (p, s)
        else:
            print(f"skip: {p}（{s['pattern']} の古い実行）", file=sys.stderr)
    # パターン名（A-..., B-..., C-...）の順に並べる
    return sorted((s for _, s in latest.values()), key=lambda s: s["pattern"])


def markdown_table(summaries: list[dict]) -> str:
    base = summaries[0]["wall_time_s"]
    lines = [
        "| パターン | ワーカー数 | 同時実行数 | トライアル数 | 実行時間 | 速さ（{}比） | 最良の精度 | ワーカーのノード時間 |".format(
            summaries[0]["pattern"]
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        concurrency = s["max_concurrent"] or int(s["cluster_cpus"] // s["cpus_per_trial"])
        wall = s["wall_time_s"]
        node_hours = wall * s["num_cpu_nodes"] / 3600
        lines.append(
            f"| {s['pattern']} | {s['num_cpu_nodes']} | {concurrency} | {len(s['trials'])} "
            f"| {wall / 60:.1f} 分 | {base / wall:.1f} 倍 | {s['best']['valid_accuracy']:.4f} | {node_hours:.2f} 時間 |"
        )
    return "\n".join(lines)


def style_axes(ax: plt.Axes) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT_SECONDARY, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot_wall_time(summaries: list[dict], out: Path) -> None:
    base = summaries[0]["wall_time_s"]
    labels = [s["pattern"] for s in summaries][::-1]
    minutes = [s["wall_time_s"] / 60 for s in summaries][::-1]

    fig, ax = plt.subplots(figsize=(8, 0.9 * len(summaries) + 1.2), facecolor=SURFACE)
    style_axes(ax)
    ax.barh(labels, minutes, height=0.5, color=SERIES[0])
    for y, (m, s) in enumerate(zip(minutes, summaries[::-1])):
        ax.text(m, y, f"  {m:.1f} 分（{base / s['wall_time_s']:.1f} 倍）", va="center", color=TEXT_PRIMARY, fontsize=10)
    ax.set_xlabel("実行時間（分）", color=TEXT_SECONDARY)
    ax.set_xlim(0, max(minutes) * 1.3)
    ax.tick_params(axis="y", labelcolor=TEXT_PRIMARY, labelsize=10)
    ax.set_title(f"{summaries[0]['num_samples']} トライアルのチューニングにかかった時間", loc="left", color=TEXT_PRIMARY, fontsize=12)
    fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)


def assign_lanes(trials: list[dict]) -> list[tuple[dict, int]]:
    """ワーカーごとに、重ならないトライアルを同じ段に詰める。

    段の数 = そのワーカーで同時に動いていたトライアルの数。ワーカーの段はまとめて並べる。
    """
    placed = []
    offset = 0
    for host in sorted({t["hostname"] or "" for t in trials}):
        lane_ends: list[float] = []
        for t in sorted((t for t in trials if (t["hostname"] or "") == host), key=lambda t: t["started_at"]):
            for i, end in enumerate(lane_ends):
                if end <= t["started_at"]:
                    lane_ends[i] = t["finished_at"]
                    placed.append((t, offset + i))
                    break
            else:
                lane_ends.append(t["finished_at"])
                placed.append((t, offset + len(lane_ends) - 1))
        offset += len(lane_ends)
    return placed


def plot_timeline(summaries: list[dict], out: Path) -> None:
    # ワーカー（Pod 名）ごとに色を固定する。全パターンを通して同じ順番で割り当てる
    hosts: list[str] = []
    for s in summaries:
        for t in s["trials"]:
            if t["hostname"] and t["hostname"] not in hosts:
                hosts.append(t["hostname"])
    color_of = {h: SERIES[i % len(SERIES)] for i, h in enumerate(hosts)}

    x_max = max(s["wall_time_s"] for s in summaries) / 60
    lane_counts = [len({lane for _, lane in assign_lanes(s["trials"])}) for s in summaries]
    fig, axes = plt.subplots(
        len(summaries),
        1,
        figsize=(10, 1.2 + sum(max(c, 3) * 0.12 + 0.6 for c in lane_counts)),
        sharex=True,
        gridspec_kw={"height_ratios": [max(c, 3) for c in lane_counts]},
        facecolor=SURFACE,
        squeeze=False,
    )
    for ax, s in zip(axes[:, 0], summaries):
        style_axes(ax)
        t0 = s["fit_started_at"]
        for t, lane in assign_lanes(s["trials"]):
            start = (t["started_at"] - t0) / 60
            width = (t["finished_at"] - t["started_at"]) / 60
            # 隣り合うトライアルの境目が見えるよう、背景色の細い縁を付ける
            ax.barh(lane, width, left=start, height=0.8, color=color_of.get(t["hostname"], SERIES[0]), edgecolor=SURFACE, linewidth=1)
        ax.set_yticks([])
        ax.invert_yaxis()
        ax.set_xlim(0, x_max * 1.02)
        ax.set_title(f"{s['pattern']}（{s['wall_time_s'] / 60:.1f} 分）", loc="left", color=TEXT_PRIMARY, fontsize=11)
    axes[-1, 0].set_xlabel("チューニング開始からの経過時間（分）", color=TEXT_SECONDARY)

    if len(hosts) >= 2:
        handles = [plt.Rectangle((0, 0), 1, 1, color=color_of[h]) for h in hosts]
        # Pod 名は長く、共通部分（ray-tune-cpu-worker-worker-）が続くので末尾だけを凡例に出す
        prefix = hosts[0].rsplit("-", 1)[0] + "-" if all(h.rsplit("-", 1)[0] == hosts[0].rsplit("-", 1)[0] for h in hosts) else ""
        labels = [h.removeprefix(prefix) for h in hosts]
        fig.legend(
            handles,
            labels,
            loc="lower center",
            ncol=min(len(hosts), 6),
            frameon=False,
            fontsize=9,
            title=f"トライアルを実行したワーカー Pod（{prefix}xxxxx）" if prefix else "トライアルを実行したワーカー Pod",
            title_fontsize=9,
        )
        fig.tight_layout(rect=(0, 0.08, 1, 1))
    else:
        fig.tight_layout()
    fig.savefig(out, dpi=200)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("summaries", nargs="+", help="tune_lgbm.py が出力したまとめ JSON")
    parser.add_argument("--out-dir", default=".", help="グラフの保存先")
    args = parser.parse_args()

    summaries = load(args.summaries)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(markdown_table(summaries))
    plot_wall_time(summaries, out_dir / "wall_time.png")
    plot_timeline(summaries, out_dir / "timeline.png")
    print(f"\nsaved: {out_dir / 'wall_time.png'}, {out_dir / 'timeline.png'}")


if __name__ == "__main__":
    main()
