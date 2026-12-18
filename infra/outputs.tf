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
