output "api_url" {
  description = "Cloud Run's own address, which Cloud Scheduler calls; the site goes through Hosting."
  value       = google_cloud_run_v2_service.api.uri
}

output "registry" {
  description = "Where API images are pushed."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.api.repository_id}"
}

output "api_image" {
  description = "The image the service runs, to pass again to an apply that changes something else."
  value       = var.api_image
}
