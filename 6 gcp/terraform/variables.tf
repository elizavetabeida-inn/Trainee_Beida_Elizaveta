variable "project_id" {
  type = string
  validation {
    condition     = length(var.project_id) > 0
    error_message = "project_id cannot be empty."
  }
}

variable "region" {
  type    = string
  default = "europe-central2"
}

variable "env" {
  type    = string
  default = "dev"
  validation {
    condition     = contains(["dev", "staging", "prod"], var.env)
    error_message = "env must be dev, staging, or prod."
  }
}

variable "owner" {
  type    = string
  default = "student"
}

variable "weather_location" {
  type    = string
  default = "warsaw"
}

variable "tomorrow_api_key" {
  type      = string
  sensitive = true
}
