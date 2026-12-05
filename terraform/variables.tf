variable "project_id" {
  description = "GCP project to deploy into."
  type        = string
}

variable "region" {
  description = "Region for Cloud Run, Cloud SQL and Artifact Registry (Mumbai keeps latency low for Indian users)."
  type        = string
  default     = "asia-south1"
}

variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "kisanvaani"
}

variable "image_tag" {
  description = "Tag of the app image pushed to Artifact Registry (see output docker_push)."
  type        = string
  default     = "phase3"
}

variable "network" {
  description = "VPC network used for Direct VPC egress (gateway -> internal services, Cloud NAT -> model APIs)."
  type        = string
  default     = "default"
}

variable "subnetwork" {
  description = "Subnetwork in var.region for Direct VPC egress."
  type        = string
  default     = "default"
}

variable "db_tier" {
  description = "Cloud SQL machine tier. db-f1-micro is enough for the pilot (13 tables, < 10k rows)."
  type        = string
  default     = "db-f1-micro"
}

variable "qdrant_url" {
  description = "Qdrant endpoint (e.g. a Qdrant Cloud cluster in the same region). Empty = rag-service builds an embedded index in the container on start."
  type        = string
  default     = ""
}

variable "embed_backend" {
  description = "auto | fastembed | hash. auto uses BAAI/bge-m3 (downloaded on first start)."
  type        = string
  default     = "auto"
}

variable "llm_provider" {
  description = "auto | gemini | groq | template."
  type        = string
  default     = "auto"
}

variable "max_instances" {
  description = "Upper bound of Cloud Run instances per service (cost guard)."
  type        = number
  default     = 4
}

# ---- API keys: optional. An empty key is simply not deployed and that model falls back offline.
variable "sarvam_api_key" {
  description = "Sarvam AI key (saaras:v3 STT, bulbul:v3 TTS)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "gemini_api_key" {
  description = "Google AI Studio key for Gemini 2.5 Flash."
  type        = string
  default     = ""
  sensitive   = true
}

variable "groq_api_key" {
  description = "Groq key for Llama-3.3-70B."
  type        = string
  default     = ""
  sensitive   = true
}
