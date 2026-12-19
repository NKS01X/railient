resource "aws_budgets_budget" "monthly" {
  count        = var.monthly_budget == null ? 0 : 1
  name         = "${var.project}-monthly"
  budget_type  = "COST"
  limit_amount = var.monthly_budget.usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.monthly_budget.email]
  }
}
