variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "project" {
  type    = string
  default = "fog-mode"
}
variable "lambda_zip" {
  type        = string
  description = "Path relative to infra/ to the built Python 3.12 Lambda ZIP"
  default     = "../build/lambda.zip"
}
variable "data_mode" {
  type    = string
  default = "ntes"
  validation {
    condition     = contains(["ntes", "replay"], var.data_mode)
    error_message = "Choose ntes or replay."
  }
}
variable "enable_demo_tick" {
  type    = bool
  default = false
}
variable "enable_poller" {
  type        = bool
  description = "Enable only after seeding and verifying integration."
  default     = false
}
variable "alert_email" {
  type        = string
  default     = ""
  description = "Optional SNS subscription; must be confirmed."
}
variable "webhook_url" {
  type        = string
  default     = ""
  description = "Optional HTTPS SNS endpoint; must handle subscription confirmation."
  validation {
    condition     = var.webhook_url == "" || startswith(var.webhook_url, "https://")
    error_message = "Webhook must use HTTPS."
  }
}
variable "cors_origins" {
  type        = list(string)
  description = "Explicit frontend origins, not an authentication mechanism."
  default     = ["http://localhost:5173"]
}
variable "lambda_memory" {
  type    = number
  default = 256
}

variable "prediction_mode" {
  type        = string
  description = "Seasonal poller inference. Other months always use the mathematical engine."
  default     = "hybrid"
  validation {
    condition     = contains(["hybrid", "shadow", "mathematical"], var.prediction_mode)
    error_message = "Choose hybrid, shadow or mathematical."
  }
}

variable "poller_reserved_concurrency" {
  type        = number
  description = "Use -1 for the account pool. Set 1 when the account has spare reserved concurrency."
  default     = -1
  validation {
    condition     = contains([-1, 1], var.poller_reserved_concurrency)
    error_message = "Use -1 or 1."
  }
}

variable "web_jwt" {
  type = object({
    issuer   = string
    audience = string
    scope    = string
  })
  description = "OIDC issuer, API audience and required access-token scope for browser clients. Null uses AWS IAM."
  default     = null
  validation {
    condition     = var.web_jwt == null ? true : startswith(var.web_jwt.issuer, "https://") && trimspace(var.web_jwt.audience) != "" && trimspace(var.web_jwt.scope) != ""
    error_message = "Configure an HTTPS issuer, API audience and required access-token scope."
  }
}

variable "cognito_domain_prefix" {
  type        = string
  default     = null
  description = "Unique Cognito prefix in the selected region. Null leaves Cognito unprovisioned."
  validation {
    condition     = var.cognito_domain_prefix == null ? true : can(regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", var.cognito_domain_prefix))
    error_message = "Use a lowercase domain prefix of up to 63 letters, digits, or hyphens."
  }
}

variable "sns_private_test_owner" {
  type        = string
  default     = ""
  description = "Exact authenticated owner for private SNS tests. Empty disables external delivery."
}

variable "monthly_budget" {
  type = object({
    usd   = number
    email = string
  })
  default     = null
  description = "Optional AWS cost budget for the selected account."
  validation {
    condition     = var.monthly_budget == null ? true : var.monthly_budget.usd > 0 && can(regex("^[^@ ]+@[^@ ]+$", var.monthly_budget.email))
    error_message = "Provide a positive USD amount and a notification email."
  }
}
