data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}
# Use static handler keys so CLI imports work before IAM roles enter state.
resource "aws_iam_role" "lambda" {
  for_each           = local.handlers
  name               = "${var.project}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}
resource "aws_iam_role_policy_attachment" "logs" {
  for_each   = local.handlers
  role       = aws_iam_role.lambda[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_iam_role_policy" "data" {
  for_each = local.handlers
  name     = "${var.project}-${each.key}-data"
  role     = aws_iam_role.lambda[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query", "dynamodb:BatchWriteItem"]
        Resource = [aws_dynamodb_table.trips.arn, "${aws_dynamodb_table.trips.arn}/index/GSI1", aws_dynamodb_table.timetable.arn, aws_dynamodb_table.state.arn]
      }
      ], each.key == "poller" && var.sns_private_test_owner != "" ? [{
        Effect   = "Allow"
        Action   = ["sns:Publish"]
        Resource = [aws_sns_topic.alerts.arn]
    }] : [])
  })
}
