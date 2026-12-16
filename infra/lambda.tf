locals {
  environment = {
    TRIPS_TABLE         = aws_dynamodb_table.trips.name
    TIMETABLE_TABLE     = aws_dynamodb_table.timetable.name
    STATION_STATE_TABLE = aws_dynamodb_table.state.name
    SNS_TOPIC_ARN       = aws_sns_topic.alerts.arn
    DATA_MODE           = var.data_mode
    ENABLE_DEMO_TICK    = tostring(var.enable_demo_tick)
    NTES_TIMEOUT        = "10"
    NTES_RETRIES        = "2"
    STALE_AFTER_MIN     = "25"
  }
  handlers = {
    api    = "backend.handlers.trip_api.handler"
    poller = "backend.handlers.poller_worker.handler"
  }
}
resource "aws_cloudwatch_log_group" "lambda" {
  for_each          = local.handlers
  name              = "/aws/lambda/${var.project}-${each.key}"
  retention_in_days = 14
}
resource "aws_lambda_function" "app" {
  for_each                       = local.handlers
  function_name                  = "${var.project}-${each.key}"
  role                           = aws_iam_role.lambda[each.key].arn
  handler                        = each.value
  runtime                        = "python3.12"
  architectures                  = ["x86_64"]
  filename                       = var.lambda_zip
  source_code_hash               = filebase64sha256(var.lambda_zip)
  memory_size                    = var.lambda_memory
  timeout                        = each.key == "poller" ? 180 : 28
  reserved_concurrent_executions = each.key == "poller" ? 1 : -1
  environment {
    variables = local.environment
  }
  depends_on = [aws_iam_role_policy.data, aws_iam_role_policy_attachment.logs, aws_cloudwatch_log_group.lambda]
}
