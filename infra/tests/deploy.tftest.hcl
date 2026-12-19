mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}
run "safe_defaults" {
  command = plan
  assert {
    condition     = aws_cloudwatch_event_rule.poller.state == "DISABLED" && length(aws_lambda_layer_version.ml) == 2
    error_message = "Package the seasonal predictor without starting scheduled polling."
  }
  assert {
    condition     = aws_apigatewayv2_route.routes["POST /trips/{id}/outcome"].authorization_type == "AWS_IAM" && aws_apigatewayv2_route.routes["GET /health"].authorization_type == "NONE"
    error_message = "Only health checks should be public."
  }
}
run "replay" {
  command = plan
  variables {
    prediction_mode  = "mathematical"
    data_mode        = "replay"
    enable_poller    = true
    enable_demo_tick = true
  }
  assert {
    condition     = length(aws_lambda_layer_version.ml) == 0 && aws_cloudwatch_event_rule.poller.state == "DISABLED" && aws_apigatewayv2_route.routes["POST /demo/tick"].authorization_type == "AWS_IAM"
    error_message = "Replay must stay isolated from polling."
  }
}

run "web_jwt" {
  command = plan
  variables {
    prediction_mode  = "mathematical"
    data_mode        = "replay"
    enable_demo_tick = true
    web_jwt = {
      issuer   = "https://issuer.example.com"
      audience = "fog-mode"
      scope    = "fog:trips"
    }
  }
  assert {
    condition = alltrue([
      for route, config in aws_apigatewayv2_route.routes :
      route == "GET /health" ? config.authorization_type == "NONE" : (
        config.authorization_type == "JWT" && toset(config.authorization_scopes) == toset(["fog:trips"])
      )
    ])
    error_message = "Browser routes must require a scoped access token, except public health."
  }
}
