resource "aws_sns_topic" "alerts" {
  name = "${var.project}-alerts"

  lifecycle {
    precondition {
      condition     = (var.alert_email == "" && var.webhook_url == "") || var.sns_private_test_owner != ""
      error_message = "Subscriptions to the shared SNS topic require one dedicated private test account."
    }
  }
}
resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}
resource "aws_sns_topic_subscription" "webhook" {
  count     = var.webhook_url == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "https"
  endpoint  = var.webhook_url
}
