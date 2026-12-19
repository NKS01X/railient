locals {
  cognito_scope = "railient/trips"
  cognito_jwt = var.cognito_domain_prefix == null ? null : {
    issuer   = "https://${aws_cognito_user_pool.web[0].endpoint}"
    audience = aws_cognito_user_pool_client.web[0].id
    scope    = local.cognito_scope
  }
  active_web_jwt = var.cognito_domain_prefix == null ? var.web_jwt : local.cognito_jwt
}

resource "aws_cognito_user_pool" "web" {
  count                    = var.cognito_domain_prefix == null ? 0 : 1
  name                     = "${var.project}-users"
  user_pool_tier           = "LITE"
  deletion_protection      = "ACTIVE"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  admin_create_user_config {
    allow_admin_create_user_only = false
  }

  username_configuration {
    case_sensitive = false
  }

  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = true
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  lifecycle {
    precondition {
      condition = var.web_jwt == null && length(var.cors_origins) > 0 && alltrue([
        for origin in var.cors_origins :
        can(regex("^(https://[A-Za-z0-9.-]+(:[0-9]+)?|http://localhost(:[0-9]+)?)$", origin))
      ])
      error_message = "Cognito requires exact HTTPS or localhost origins and cannot be combined with an external JWT issuer."
    }
  }
}

resource "aws_cognito_user_pool_domain" "web" {
  count        = var.cognito_domain_prefix == null ? 0 : 1
  domain       = var.cognito_domain_prefix
  user_pool_id = aws_cognito_user_pool.web[0].id
}

resource "aws_cognito_resource_server" "web" {
  count        = var.cognito_domain_prefix == null ? 0 : 1
  user_pool_id = aws_cognito_user_pool.web[0].id
  identifier   = "railient"
  name         = "Railient API"

  scope {
    scope_name        = "trips"
    scope_description = "Read and manage your trips"
  }
}

resource "aws_cognito_user_pool_client" "web" {
  count                                = var.cognito_domain_prefix == null ? 0 : 1
  name                                 = "${var.project}-browser"
  user_pool_id                         = aws_cognito_user_pool.web[0].id
  generate_secret                      = false
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = concat(["openid"], tolist(aws_cognito_resource_server.web[0].scope_identifiers))
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = [for origin in var.cors_origins : "${origin}/auth/callback"]
  logout_urls                          = [for origin in var.cors_origins : "${origin}/"]
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
  access_token_validity                = 15
  id_token_validity                    = 15
  refresh_token_validity               = 1

  lifecycle {
    # Cognito omits this creation-only flag on import. A null-to-false
    # difference would replace the client ID embedded in the web app.
    ignore_changes = [generate_secret]

    postcondition {
      condition     = self.client_secret == null || self.client_secret == ""
      error_message = "Railient requires a public Cognito browser client without a secret."
    }
  }

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }
}

# Styles the hosted sign-in and sign-up pages to match the web app.
resource "aws_cognito_user_pool_ui_customization" "web" {
  count        = var.cognito_domain_prefix == null ? 0 : 1
  user_pool_id = aws_cognito_user_pool.web[0].id
  css          = file("${path.module}/cognito-ui.css")
  image_file   = filebase64("${path.module}/../web/public/railient.png")

  depends_on = [aws_cognito_user_pool_domain.web]
}
