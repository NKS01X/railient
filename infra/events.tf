resource "aws_cloudwatch_event_rule" "poller" {
  name                = "${var.project}-poller"
  schedule_expression = "rate(5 minutes)"
  state               = var.enable_poller && var.data_mode == "ntes" ? "ENABLED" : "DISABLED"
}
resource "aws_cloudwatch_event_target" "poller" {
  rule      = aws_cloudwatch_event_rule.poller.name
  target_id = "poller"
  arn       = aws_lambda_function.app["poller"].arn
}
resource "aws_lambda_permission" "events" {
  statement_id  = "AllowEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.app["poller"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.poller.arn
}
