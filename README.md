# Ray Tune × GKE で並列ハイパーパラメータチューニング

記事「Ray Tune と GKE で「並列ハイパーパラメータチューニング」をやってみよう」で使ったコードです。

LightGBM（Covertype データセット、CPU のみ）のハイパーパラメータを Ray Tune でチューニングし、
次の 3 パターンで実行時間を比べます。すべて同じクラスタ・同じスクリプトで、ワーカーの数と同時実行数だけを変えます。

| パターン | ワーカー（ノード）数 | 同時に動かすトライアル数 |
| --- | --- | --- |
| A. 逐次 | 1 | 1 |
| B. 1 ノード並列 | 1 | 7 |
| C. 分散 | 4 | 28 |

探索はランダムサーチ（乱数シード固定）、LightGBM は `deterministic=True` の 1 スレッド学習なので、
どのパターンでも同じ 56 通りの組み合わせを試し、各トライアルの精度も同じになります。違うのは実行時間だけです。

## 構成

```
terraform/   GKE Standard クラスタ（Ray Operator アドオン、Workload Identity）、ノードプール、
             Artifact Registry、GCS バケット、IAM
k8s/         Namespace / ServiceAccount、RayCluster
tune/        tune_lgbm.py（チューニング本体）、compare.py（比較表とグラフ）、Dockerfile、cloudbuild.yaml
results/     compare.py の入力（まとめ JSON）と出力（グラフ）の置き場所
```

| リソース | 内容 |
| --- | --- |
| GKE Standard クラスタ（ゾーン） | Ray Operator アドオンと Workload Identity を有効化 |
| ノードプール `system` | e2-standard-4 × 1 台。kube-system と Ray のヘッド Pod を置く |
| ノードプール `ray-worker` | n2-standard-8 × 0〜4 台（自動で増減）。Ray のワーカー Pod（7 CPU）を 1 ノードに 1 つ置く |
| Artifact Registry | Ray ＋ LightGBM ＋ データ入りのコンテナイメージ |
| Cloud Storage | Ray Tune の結果の保存先。Pod から Workload Identity で書き込む |

## 動作確認したバージョン

- GKE 1.36.6-gke.1146000（REGULAR チャネル）、Ray Operator アドオンの KubeRay v1.6.2
- Ray 2.61.0（`rayproject/ray:2.61.0-py312-cpu`）、LightGBM 4.7.0、scikit-learn 1.10.0
- Terraform 1.6 以降、Google プロバイダ 8.12 系

RayCluster の `authOptions`（トークン認証）は KubeRay v1.6.0 以降の機能です。

## 必要なもの

- 課金が有効な Google Cloud プロジェクト
- `gcloud`、`terraform`、`kubectl`、[`uv`](https://docs.astral.sh/uv/)

```bash
gcloud auth login
gcloud auth application-default login
cd tune && uv sync --group plot && cd ..
```

## 手順

### 1. インフラを作る

```bash
cp terraform/terraform.tfvars.example terraform/terraform.tfvars   # project_id を書く
terraform -chdir=terraform init
terraform -chdir=terraform apply

$(terraform -chdir=terraform output -raw get_credentials_command)
export IMAGE=$(terraform -chdir=terraform output -raw image):v1
export RESULTS=$(terraform -chdir=terraform output -raw results_bucket)
```

### 2. コンテナイメージを作る

Cloud Build でビルドし、Artifact Registry に push します。ビルドには Terraform で作った専用のサービスアカウントを使い、
ログは `cloudbuild.yaml` で Cloud Logging にだけ送ります。

```bash
cd tune
$(terraform -chdir=../terraform output -raw build_command)
cd ..
```

### 3. Ray クラスタを起動する（ワーカー 1 台）

```bash
kubectl apply -f k8s/namespace.yaml
sed "s|IMAGE_URI|${IMAGE}|g" k8s/raycluster.yaml | kubectl apply -f -
kubectl -n ray-tune get raycluster
kubectl -n ray-tune get pods -o wide
```

別のターミナルで、ヘッドのサービスにポートフォワードします（ダッシュボードとジョブの投入に使います）。

```bash
kubectl -n ray-tune port-forward svc/ray-tune-head-svc 8265:8265
```

Ray 2.61 はトークン認証が既定で有効です。`ray job submit` を実行するターミナルで `tune` に移動し、KubeRay が作ったトークンを読み込みます。以降の `uv run ray job submit` も、このターミナル（`tune` ディレクトリ）で実行します。

```bash
cd tune
export RAY_AUTH_TOKEN=$(kubectl -n ray-tune get secret ray-tune -o jsonpath='{.data.auth_token}' | base64 -d)
uv run ray job list --address http://localhost:8265
```

- ターミナルを開き直したら、もう一度 `export` してください
- RayCluster を作り直すとトークンとヘッド Pod が変わるので、`export` と `port-forward` をやり直してください
- ブラウザで http://localhost:8265 を開くとトークンを求められるので、同じトークンを貼り付けます

### 4. パターン A：逐次（ワーカー 1 台、同時に 1 トライアル）

```bash
uv run ray job submit --address http://localhost:8265 -- \
  python /home/ray/app/tune_lgbm.py --pattern A-sequential --max-concurrent 1 \
  --storage-path "${RESULTS}/ray-results"
```

### 5. パターン B：1 ノード並列（ワーカー 1 台、同時に 7 トライアル）

```bash
uv run ray job submit --address http://localhost:8265 -- \
  python /home/ray/app/tune_lgbm.py --pattern B-single-node \
  --storage-path "${RESULTS}/ray-results"
```

### 6. パターン C：分散（ワーカー 4 台、同時に 28 トライアル）

ワーカーの数を 4 に増やすと、GKE のクラスタオートスケーラーが `ray-worker` プールのノードを 4 台に増やします。

```bash
kubectl -n ray-tune patch raycluster ray-tune --type json \
  -p '[{"op":"replace","path":"/spec/workerGroupSpecs/0/replicas","value":4}]'
kubectl get nodes -l ray-tune/pool=worker -w
kubectl -n ray-tune get pods -o wide
```

```bash
uv run ray job submit --address http://localhost:8265 -- \
  python /home/ray/app/tune_lgbm.py --pattern C-distributed \
  --storage-path "${RESULTS}/ray-results"
```

### 7.（おまけ）パターン D：分散＋ASHA

見込みのないトライアルを途中で打ち切ります。構成はパターン C と同じで、スケジューラだけを変えます。

```bash
uv run ray job submit --address http://localhost:8265 -- \
  python /home/ray/app/tune_lgbm.py --pattern D-distributed-asha --scheduler asha \
  --storage-path "${RESULTS}/ray-results"
```

### 8. 結果を比べる

各パターンのまとめ JSON は `${RESULTS}/ray-results/summaries/` に保存されています。
ダウンロードして、比較表（Markdown）とグラフ（`wall_time.png`、`timeline.png`）を作ります。

```bash
cd ..
gcloud storage cp "${RESULTS}/ray-results/summaries/*.json" results/
cd tune
uv run --group plot python compare.py ../results/*.json --out-dir ../results
```

同じパターンの JSON が複数あるときは、最後に実行したものだけを使います。

### 9. 後片付け

```bash
cd ..   # tune/ からリポジトリのルートに戻る
kubectl delete raycluster ray-tune -n ray-tune   # ワーカーノードは自動で 0 台に戻る
terraform -chdir=terraform destroy
```

`gcloud builds submit` がソースのアップロード用に作るバケット（`<プロジェクト ID>_asia-northeast1_cloudbuild`）は
Terraform の管理外なので、destroy しても残ります。不要なら手動で削除してください。

## ローカルで小さく試す（GKE なし）

```bash
cd tune
uv sync --group plot
uv run python tune_lgbm.py --pattern local --num-samples 8 --train-rows 20000 \
  --max-rounds 100 --local-num-cpus 4 --output-dir ../results/local
```

## 注意

- 検証用の構成です。GKE のノード（特にワーカーの n2-standard-8 × 4）は起動している間ずっと課金されるので、使い終わったらすぐに後片付けしてください
- `terraform.tfvars` で `worker_spot = true` にすると Spot VM で安くなりますが、途中でノードが停止されると実行時間の比較がぶれます
- GCS バケットは `force_destroy = true` です。`terraform destroy` で結果もまとめて消えます
