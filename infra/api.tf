resource "aws_apigatewayv2_api" "http" {
  name          = "${var.project}-api"
  protocol_type = "HTTP"
  cors_configuration {
    allow_origins = var.cors_origins
    allow_methods = ["GET", "POST", "DELETE", "OPTIONS"]
    allow_headers = ["content-type", "authorization"]
    max_age       = 300
  }
}
resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.app["api"].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 29000
}
resource "aws_apigatewayv2_authorizer" "web" {
  count            = var.web_jwt == null && var.cognito_domain_prefix == null ? 0 : 1
  api_id           = aws_apigatewayv2_api.http.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "fog-mode-web"
  jwt_configuration {
    audience = [local.active_web_jwt.audience]
    issuer   = local.active_web_jwt.issuer
  }
}
resource "aws_apigatewayv2_route" "routes" {
  for_each = toset(concat([
    "GET /health", "GET /meta/trains", "POST /trips", "GET /trips", "GET /trips/{id}", "DELETE /trips/{id}", "POST /trips/{id}/outcome"
  ], var.enable_demo_tick && var.data_mode == "replay" ? ["POST /demo/tick"] : []))
  api_id               = aws_apigatewayv2_api.http.id
  route_key            = each.key
  target               = "integrations/${aws_apigatewayv2_integration.lambda.id}"
  authorization_type   = each.key == "GET /health" ? "NONE" : var.web_jwt == null && var.cognito_domain_prefix == null ? "AWS_IAM" : "JWT"
  authorizer_id        = each.key == "GET /health" ? null : one(aws_apigatewayv2_authorizer.web[*].id)
  authorization_scopes = each.key == "GET /health" || (var.web_jwt == null && var.cognito_domain_prefix == null) ? null : [local.active_web_jwt.scope]
}
resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit = 20
    throttling_rate_limit  = 10
  }
}
resource "aws_lambda_permission" "gateway" {
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.app["api"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
