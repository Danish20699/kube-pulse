variable "aws_region" {
  description = "AWS region to deploy kube-pulse"
  type        = string
  default     = "ap-southeast-2"
}

variable "instance_type" {
  description = "EC2 instance type (Free Plan credit-friendly)"
  type        = string
  default     = "t3.micro"
}

variable "image_tag" {
  description = "Immutable GHCR image tag built by GitHub Actions"
  type        = string
  default     = "sha-ee2aa28"
}

variable "app_version" {
  description = "APP_VERSION passed into kube-pulse container"
  type        = string
  default     = "v2"
}