# ---------------------------------------------------------------------------
# ノード用のサービスアカウント（デフォルトの Compute Engine SA は権限が広いので使わない）
# ---------------------------------------------------------------------------
resource "google_service_account" "gke_nodes" {
  account_id   = "${var.cluster_name}-nodes"
  display_name = "GKE nodes for ${var.cluster_name}"
}

locals {
  node_roles = [
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/monitoring.viewer",
    "roles/stackdriver.resourceMetadata.writer",
  ]
}

resource "google_project_iam_member" "gke_nodes" {
  for_each = toset(local.node_roles)

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.gke_nodes.email}"
}

# ノードがコンテナイメージを pull できるようにする
resource "google_artifact_registry_repository_iam_member" "gke_nodes_reader" {
  repository = google_artifact_registry_repository.this.name
  location   = google_artifact_registry_repository.this.location
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.gke_nodes.email}"
}

# ---------------------------------------------------------------------------
# Workload Identity：Ray の Pod（Kubernetes SA）に、結果保存用バケットへの書き込みを許可する
# Google のサービスアカウントを介さず、Kubernetes SA を直接プリンシパルとして指定する
# ---------------------------------------------------------------------------
locals {
  ray_ksa_principal = "principal://iam.googleapis.com/projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/${var.project_id}.svc.id.goog/subject/ns/${var.k8s_namespace}/sa/${var.k8s_service_account}"
}

resource "google_storage_bucket_iam_member" "ray_results" {
  for_each = toset([
    "roles/storage.objectUser", # オブジェクトの読み書き
    # Ray Tune（pyarrow）は保存先を準備するときにバケットの情報を読む（storage.buckets.get）。
    # objectUser にはこの権限がないため、バケット単位で付けられる legacyBucketReader を足す
    "roles/storage.legacyBucketReader",
  ])

  bucket = google_storage_bucket.ray_results.name
  role   = each.value
  member = local.ray_ksa_principal
}

# ---------------------------------------------------------------------------
# Cloud Build でイメージをビルドするときに使うサービスアカウント
# （プロジェクトによってはデフォルトの SA に権限がなく、ビルドが失敗するため専用に作る）
# ---------------------------------------------------------------------------
resource "google_service_account" "cloudbuild" {
  account_id   = "${var.cluster_name}-build"
  display_name = "Cloud Build for ${var.cluster_name} image"
}

resource "google_project_iam_member" "cloudbuild" {
  for_each = toset([
    "roles/logging.logWriter",
    # gcloud builds submit がアップロードしたソース（<project>_<region>_cloudbuild バケット）を読む
    "roles/storage.objectViewer",
    "roles/storage.bucketViewer",
  ])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.cloudbuild.email}"
}

resource "google_artifact_registry_repository_iam_member" "cloudbuild_writer" {
  repository = google_artifact_registry_repository.this.name
  location   = google_artifact_registry_repository.this.location
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.cloudbuild.email}"
}
