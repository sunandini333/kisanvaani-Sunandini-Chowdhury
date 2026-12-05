output "gateway_url" {
  description = "Public URL of the web app and API."
  value       = google_cloud_run_v2_service.gateway.uri
}

output "internal_service_urls" {
  description = "rag / vision / voice (internal ingress only)."
  value       = { for k, s in google_cloud_run_v2_service.internal : k => s.uri }
}

output "image" {
  description = "Image every service runs."
  value       = local.image
}

output "docker_push" {
  description = "Build and push the image before the first apply of the services."
  value       = "gcloud auth configure-docker ${var.region}-docker.pkg.dev && docker build -t ${local.image} .. && docker push ${local.image}"
}

output "run_ingest" {
  description = "Load the data pack into Cloud SQL + Qdrant (run once, and after every data-pack change)."
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.ingest.name} --region ${var.region} --wait"
}

output "cloudsql_connection_name" {
  value = google_sql_database_instance.main.connection_name
}

output "deployed_api_keys" {
  description = "Which optional model keys were deployed (names only, never values)."
  value       = sort(tolist(local.enabled_keys))
}
