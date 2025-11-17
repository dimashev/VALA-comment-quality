variable "project_name" {
  description = "Base name for project resources."
  type        = string
  default     = "vala-comment-quality"
}

variable "environment" {
  description = "Deployment environment (e.g., dev, staging, prod)."
  type        = string
  default     = "dev"
}

variable "aws_region" {
  description = "AWS region to deploy resources into."
  type        = string
  default     = "eu-west-1"
}

variable "lambda_memory_mb" {
  description = "Memory size for the comment scoring Lambda function."
  type        = number
  default     = 512
}

variable "lambda_timeout_seconds" {
  description = "Timeout for the comment scoring Lambda (in seconds)."
  type        = number
  default     = 5
}

variable "openai_api_key_ssm_param_name" {
  description = "Name of the SSM parameter storing the OpenAI API key."
  type        = string
  default     = "/vala/comment-quality/openai/api_key"
}


