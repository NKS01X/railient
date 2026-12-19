locals {
  seasonal = var.prediction_mode != "mathematical"
  poller_environment = {
    SNS_PRIVATE_TEST_OWNER = var.sns_private_test_owner
    FOG_SEASONAL_ML        = tostring(local.seasonal)
    FOG_MODEL_DIR          = "/opt/ml/artifacts_eval"
    FOG_PREDICTION_MODE    = var.prediction_mode
    OMP_NUM_THREADS        = "2"
    OPENBLAS_NUM_THREADS   = "1"
  }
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
resource "aws_lambda_layer_version" "ml" {
  for_each                 = local.seasonal ? toset(["scipy", "predictor"]) : toset([])
  layer_name               = "${var.project}-${each.key}"
  filename                 = "${path.module}/../build/${each.key}.zip"
  source_code_hash         = filebase64sha256("${path.module}/../build/${each.key}.zip")
  compatible_runtimes      = ["python3.12"]
  compatible_architectures = ["x86_64"]
  lifecycle {
    create_before_destroy = true
  }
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
  memory_size                    = each.key == "poller" && local.seasonal ? max(4096, var.lambda_memory) : var.lambda_memory
  layers                         = each.key == "poller" ? [for layer in aws_lambda_layer_version.ml : layer.arn] : []
  timeout                        = each.key == "poller" ? 180 : 28
  reserved_concurrent_executions = each.key == "poller" ? var.poller_reserved_concurrency : -1
  environment {
    variables = merge(local.environment, each.key == "poller" ? local.poller_environment : {})
  }
  depends_on = [aws_iam_role_policy.data, aws_iam_role_policy_attachment.logs, aws_cloudwatch_log_group.lambda]
}
