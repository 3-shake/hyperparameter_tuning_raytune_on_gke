# ---------------------------------------------------------------------------
# コンテナイメージの置き場所
# ---------------------------------------------------------------------------
resource "google_artifact_registry_repository" "this" {
  repository_id = var.cluster_name
  location      = var.region
  format        = "DOCKER"
  labels        = var.labels

  depends_on = [google_project_service.this]
}

# ---------------------------------------------------------------------------
# Ray Tune の結果（各トライアルの記録と、比較用のまとめ JSON）の保存先
# マルチノードで Ray Tune を動かすときは、全ノードから読み書きできる共有ストレージを指定する
# ---------------------------------------------------------------------------
resource "google_storage_bucket" "ray_results" {
  name                        = "${var.project_id}-${var.cluster_name}-results"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true # 検証用なので、destroy でオブジェクトごと消す
  labels                      = var.labels

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.this]
}
