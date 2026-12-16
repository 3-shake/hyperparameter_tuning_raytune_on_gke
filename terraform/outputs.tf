output "get_credentials_command" {
  description = "kubectl の接続先をこのクラスタにするコマンド"
  value       = "gcloud container clusters get-credentials ${google_container_cluster.this.name} --zone ${var.zone} --project ${var.project_id}"
}

output "image" {
  description = "チューニング用コンテナイメージの URI（タグなし）"
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.this.repository_id}/ray-tune-lgbm"
}

output "results_bucket" {
  description = "Ray Tune の結果を保存するバケット"
  value       = "gs://${google_storage_bucket.ray_results.name}"
}

output "build_command" {
  description = "tune/ ディレクトリで実行する、イメージのビルドコマンド（タグは v1）"
  value       = "gcloud builds submit --project ${var.project_id} --region ${var.region} --config cloudbuild.yaml --service-account ${google_service_account.cloudbuild.id} --default-buckets-behavior regional-user-owned-bucket --substitutions _IMAGE=${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.this.repository_id}/ray-tune-lgbm:v1 ."
}
