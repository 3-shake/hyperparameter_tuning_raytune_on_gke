# ---------------------------------------------------------------------------
# GKE Standard クラスタ（ゾーン）
#   - Ray Operator アドオンを有効にし、KubeRay（RayCluster などのカスタムリソース）を GKE に管理させる
#   - Workload Identity を有効にし、Pod から GCS に鍵なしで書き込めるようにする
# ---------------------------------------------------------------------------
resource "google_container_cluster" "this" {
  name     = var.cluster_name
  location = var.zone

  # initial_node_count と node_config を書かないと、デフォルトのノードプールなしでクラスタが作られる
  # （GKE 1.36.4-gke.1469000 以降。REGULAR チャネルの既定バージョンはこれより新しい）。
  # ノードは下で定義する 2 つのノードプールだけを使う

  release_channel {
    channel = "REGULAR"
  }

  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  addons_config {
    ray_operator_config {
      enabled = true
    }
  }

  resource_labels     = var.labels
  deletion_protection = false

  depends_on = [google_project_service.this]
}

# kube-system の Pod と Ray のヘッド Pod を置くプール（常に 1 台）
resource "google_container_node_pool" "system" {
  name       = "system"
  cluster    = google_container_cluster.this.id
  location   = var.zone
  node_count = 1

  node_config {
    machine_type    = var.system_machine_type
    disk_size_gb    = 50
    service_account = google_service_account.gke_nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    labels          = merge(var.labels, { "ray-tune/pool" = "system" })
    resource_labels = var.labels

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}

# トライアルを実行する Ray ワーカー用のプール。
# RayCluster のワーカー数に合わせて、クラスタオートスケーラーが 0 台から増減させる
resource "google_container_node_pool" "worker" {
  name     = "ray-worker"
  cluster  = google_container_cluster.this.id
  location = var.zone

  autoscaling {
    min_node_count = 0
    max_node_count = var.worker_max_nodes
  }

  node_config {
    machine_type    = var.worker_machine_type
    disk_size_gb    = 100
    spot            = var.worker_spot
    service_account = google_service_account.gke_nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    labels          = merge(var.labels, { "ray-tune/pool" = "worker" })
    resource_labels = var.labels

    # Ray ワーカー以外の Pod が載らないようにする（ワーカー Pod 側で toleration を付ける）
    taint {
      key    = "ray-tune/worker"
      value  = "true"
      effect = "NO_SCHEDULE"
    }

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}
