variable "project_id" {
  description = "検証に使う GCP プロジェクトの ID"
  type        = string
}

variable "region" {
  description = "リージョン（Artifact Registry と GCS バケットの場所）"
  type        = string
  default     = "asia-northeast1"
}

variable "zone" {
  description = "GKE クラスタを作るゾーン。ゾーンクラスタは 1 つ目の管理手数料が無料枠に入る"
  type        = string
  default     = "asia-northeast1-a"
}

variable "cluster_name" {
  type    = string
  default = "ray-tune"
}

# ---------------------------------------------------------------------------
# ノードプール
# ---------------------------------------------------------------------------
variable "system_machine_type" {
  description = "system プール（kube-system と Ray のヘッド Pod）のマシンタイプ"
  type        = string
  default     = "e2-standard-4"
}

variable "worker_machine_type" {
  description = "ワーカープール（トライアルを実行する Ray ワーカー Pod）のマシンタイプ。1 ノードに 1 ワーカー Pod を置く"
  type        = string
  default     = "n2-standard-8"
}

variable "worker_max_nodes" {
  description = "ワーカープールの最大ノード数。RayCluster のワーカー数に合わせて 0 から自動で増減する"
  type        = number
  default     = 4
}

variable "worker_spot" {
  description = "ワーカーを Spot VM にするか。安くなるが、途中で停止されると実行時間の比較がぶれる"
  type        = bool
  default     = false
}

# ---------------------------------------------------------------------------
# Ray（Kubernetes 側の名前。k8s/ のマニフェストと合わせる）
# ---------------------------------------------------------------------------
variable "k8s_namespace" {
  type    = string
  default = "ray-tune"
}

variable "k8s_service_account" {
  description = "Ray の Pod が使う Kubernetes サービスアカウント。Workload Identity で GCS に書き込む"
  type        = string
  default     = "ray-tune"
}

variable "labels" {
  description = "全リソースに付けるラベル（請求額の絞り込み用）"
  type        = map(string)
  default     = { purpose = "ray-tune-blog" }
}
