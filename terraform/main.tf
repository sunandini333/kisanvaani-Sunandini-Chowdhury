# KisanVaani on Google Cloud: the docker-compose topology mapped to managed services.
#
#   gateway         Cloud Run, public           -> rag / vision / voice over Direct VPC egress
#   rag-service     Cloud Run, internal ingress
#   vision-service  Cloud Run, internal ingress
#   voice-service   Cloud Run, internal ingress  -> Sarvam via Cloud NAT
#   ingest          Cloud Run job (scripts/ingest.py), run once per data-pack change
#   PostgreSQL 16   Cloud SQL (private to the services through the Cloud SQL connector)
#   Qdrant          var.qdrant_url (Qdrant Cloud), or embedded in rag-service when empty
#   Secrets         Secret Manager: DATABASE_URL and the optional model API keys
#
# terraform init && terraform apply -var project_id=... ; then push the image (output docker_push)
# and run the ingest job once (output run_ingest).

terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.10"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  image = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.app.repository_id}/app:${var.image_tag}"

  # The three optional API keys; only non-empty ones become secrets / env vars.
  api_keys = {
    SARVAM_API_KEY = var.sarvam_api_key
    GEMINI_API_KEY = var.gemini_api_key
    GROQ_API_KEY   = var.groq_api_key
  }
  enabled_keys = nonsensitive(toset([for k, v in local.api_keys : k if v != ""]))

  common_env = {
    APP_FIXED_NOW   = "2026-12-01T21:30:00+05:30"
    EMBED_BACKEND   = var.embed_backend
    EMBED_MODEL     = "BAAI/bge-m3"
    EMBED_DOWNLOAD  = "true"
    EMBED_CACHE_DIR = "/tmp/models"
    LLM_PROVIDER    = var.llm_provider
    QDRANT_URL      = var.qdrant_url
    QDRANT_PATH     = "/tmp/qdrant" # embedded index when qdrant_url is empty (container is non-root)
  }

  internal_services = {
    rag = {
      port   = 8001
      module = "services.rag_service.app:app"
      cpu    = "2"
      memory = "4Gi" # bge-m3 ONNX in memory
      keys   = []
    }
    vision = {
      port   = 8002
      module = "services.vision_service.app:app"
      cpu    = "1"
      memory = "1Gi"
      keys   = []
    }
    voice = {
      port   = 8003
      module = "services.voice_service.app:app"
      cpu    = "1"
      memory = "512Mi"
      keys   = ["SARVAM_API_KEY"]
    }
  }
}

# ---- APIs -------------------------------------------------------------------------------------
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
    "compute.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

# ---- Image registry ---------------------------------------------------------------------------
resource "google_artifact_registry_repository" "app" {
  location      = var.region
  repository_id = var.name
  format        = "DOCKER"
  description   = "KisanVaani app image (one image, five roles)"
  depends_on    = [google_project_service.apis]
}

# ---- Runtime identity (least privilege) -------------------------------------------------------
resource "google_service_account" "run" {
  account_id   = "${var.name}-run"
  display_name = "KisanVaani Cloud Run runtime"
}

resource "google_project_iam_member" "run_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.run.email}"
}

# ---- PostgreSQL -------------------------------------------------------------------------------
resource "random_password" "db" {
  length  = 32
  special = false
}

resource "google_sql_database_instance" "main" {
  name             = "${var.name}-pg"
  database_version = "POSTGRES_16"
  region           = var.region

  settings {
    tier              = var.db_tier
    availability_type = "ZONAL"
    disk_autoresize   = true

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }

    ip_configuration {
      ipv4_enabled = true # reached only through the IAM-authorised Cloud SQL connector
      ssl_mode     = "ENCRYPTED_ONLY"
    }
  }

  deletion_protection = true
  depends_on          = [google_project_service.apis]
}

resource "google_sql_database" "app" {
  name     = var.name
  instance = google_sql_database_instance.main.name
}

resource "google_sql_user" "app" {
  name     = var.name
  instance = google_sql_database_instance.main.name
  password = random_password.db.result
}

# ---- Secrets ----------------------------------------------------------------------------------
resource "google_secret_manager_secret" "database_url" {
  secret_id = "${var.name}-database-url"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "database_url" {
  secret      = google_secret_manager_secret.database_url.id
  secret_data = "postgresql+psycopg://${google_sql_user.app.name}:${random_password.db.result}@/${google_sql_database.app.name}?host=/cloudsql/${google_sql_database_instance.main.connection_name}"
}

resource "google_secret_manager_secret" "api_key" {
  for_each  = local.enabled_keys
  secret_id = "${var.name}-${lower(replace(each.key, "_", "-"))}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "api_key" {
  for_each    = local.enabled_keys
  secret      = google_secret_manager_secret.api_key[each.key].id
  secret_data = local.api_keys[each.key]
}

resource "google_secret_manager_secret_iam_member" "database_url" {
  secret_id = google_secret_manager_secret.database_url.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.run.email}"
}

resource "google_secret_manager_secret_iam_member" "api_key" {
  for_each  = local.enabled_keys
  secret_id = google_secret_manager_secret.api_key[each.key].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.run.email}"
}

# ---- Egress: Cloud NAT so services on Direct VPC egress can reach Sarvam / Gemini / Groq -----
resource "google_compute_router" "nat" {
  name       = "${var.name}-router"
  region     = var.region
  network    = var.network
  depends_on = [google_project_service.apis]
}

resource "google_compute_router_nat" "nat" {
  name                               = "${var.name}-nat"
  router                             = google_compute_router.nat.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
}

# ---- Internal services: rag, vision, voice ----------------------------------------------------
resource "google_cloud_run_v2_service" "internal" {
  for_each            = local.internal_services
  name                = "${var.name}-${each.key}"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = false

  template {
    service_account = google_service_account.run.email

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    vpc_access {
      network_interfaces {
        network    = var.network
        subnetwork = var.subnetwork
      }
      egress = "ALL_TRAFFIC"
    }

    containers {
      image   = local.image
      command = ["uvicorn"]
      args    = [each.value.module, "--host", "0.0.0.0", "--port", tostring(each.value.port)]

      ports {
        container_port = each.value.port
      }

      resources {
        limits = {
          cpu    = each.value.cpu
          memory = each.value.memory
        }
      }

      dynamic "env" {
        for_each = local.common_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = setintersection(toset(each.value.keys), local.enabled_keys)
        content {
          name = env.value
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.api_key[env.value].secret_id
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/health"
        }
        period_seconds    = 10
        failure_threshold = 60
      }

      liveness_probe {
        http_get {
          path = "/health"
        }
        period_seconds = 30
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.api_key, google_compute_router_nat.nat]
}

# ---- Gateway: the only public service --------------------------------------------------------
resource "google_cloud_run_v2_service" "gateway" {
  name                = "${var.name}-gateway"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account = google_service_account.run.email

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    vpc_access {
      network_interfaces {
        network    = var.network
        subnetwork = var.subnetwork
      }
      egress = "ALL_TRAFFIC" # internal-ingress services are reachable only from the VPC
    }

    volumes {
      name = "cloudsql"
      cloud_sql_instance {
        instances = [google_sql_database_instance.main.connection_name]
      }
    }

    containers {
      image   = local.image
      command = ["uvicorn"]
      args    = ["services.gateway.app:app", "--host", "0.0.0.0", "--port", "8000"]

      ports {
        container_port = 8000
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      dynamic "env" {
        for_each = merge(local.common_env, {
          RAG_SERVICE_URL    = google_cloud_run_v2_service.internal["rag"].uri
          VISION_SERVICE_URL = google_cloud_run_v2_service.internal["vision"].uri
          VOICE_SERVICE_URL  = google_cloud_run_v2_service.internal["voice"].uri
        })
        content {
          name  = env.key
          value = env.value
        }
      }

      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.database_url.secret_id
            version = "latest"
          }
        }
      }

      dynamic "env" {
        for_each = setintersection(toset(["GEMINI_API_KEY", "GROQ_API_KEY"]), local.enabled_keys)
        content {
          name = env.value
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.api_key[env.value].secret_id
              version = "latest"
            }
          }
        }
      }

      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }

      startup_probe {
        http_get {
          path = "/health"
        }
        period_seconds    = 10
        failure_threshold = 30
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.database_url,
    google_secret_manager_secret_iam_member.api_key,
    google_secret_manager_secret_version.database_url,
    google_project_iam_member.run_sql,
  ]
}

# Farmers use the web app without a Google account; identity is checked by the gateway.
resource "google_cloud_run_v2_service_iam_member" "gateway_public" {
  name     = google_cloud_run_v2_service.gateway.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# Internal services: ingress INTERNAL_ONLY means only traffic from the project's VPC (the gateway's
# Direct VPC egress) reaches them; the internet cannot. The app does not mint ID tokens, so the
# invoker binding is open and the network boundary is the control.
resource "google_cloud_run_v2_service_iam_member" "internal_invoker" {
  for_each = local.internal_services
  name     = google_cloud_run_v2_service.internal[each.key].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ---- Ingestion job ----------------------------------------------------------------------------
resource "google_cloud_run_v2_job" "ingest" {
  name                = "${var.name}-ingest"
  location            = var.region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.run.email
      timeout         = "1800s"
      max_retries     = 1

      vpc_access {
        network_interfaces {
          network    = var.network
          subnetwork = var.subnetwork
        }
        egress = "ALL_TRAFFIC"
      }

      volumes {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [google_sql_database_instance.main.connection_name]
        }
      }

      containers {
        image   = local.image
        command = ["python", "scripts/ingest.py"]

        resources {
          limits = {
            cpu    = "2"
            memory = "4Gi"
          }
        }

        dynamic "env" {
          for_each = local.common_env
          content {
            name  = env.key
            value = env.value
          }
        }

        env {
          name = "DATABASE_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.database_url.secret_id
              version = "latest"
            }
          }
        }

        volume_mounts {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.database_url, google_project_iam_member.run_sql]
}
