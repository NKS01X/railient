output "api_url" {
  value = aws_apigatewayv2_api.http.api_endpoint
}
output "trips_table" {
  value = aws_dynamodb_table.trips.name
}
output "timetable_table" {
  value = aws_dynamodb_table.timetable.name
}
output "station_state_table" {
  value = aws_dynamodb_table.state.name
}
output "sns_topic_arn" {
  value = aws_sns_topic.alerts.arn
}
output "region" {
  value = var.region
}

output "frontend_env" {
  value = var.cognito_domain_prefix == null ? null : {
    VITE_API_BASE_URL      = aws_apigatewayv2_api.http.api_endpoint
    VITE_USE_MOCK          = "false"
    VITE_DATA_MODE         = var.data_mode
    VITE_COGNITO_ISSUER    = local.cognito_jwt.issuer
    VITE_COGNITO_CLIENT_ID = local.cognito_jwt.audience
    VITE_COGNITO_DOMAIN    = "https://${aws_cognito_user_pool_domain.web[0].domain}.auth.${var.region}.amazoncognito.com"
    VITE_COGNITO_SCOPE     = local.cognito_scope
  }
}
