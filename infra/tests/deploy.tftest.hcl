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
    condition = alltrue([
      for instances in [keys(aws_iam_role.lambda), keys(aws_iam_role_policy_attachment.logs), keys(aws_iam_role_policy.data)] :
      instances == ["api", "poller"]
    ])
    error_message = "Preserve the api and poller IAM addresses when recovering partial state."
  }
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

run "cognito_replay" {
  command = plan
  variables {
    cognito_domain_prefix = "railient-test"
    cors_origins          = ["http://localhost:5173", "https://railient.example.com"]
    data_mode             = "replay"
    enable_demo_tick      = true
    enable_poller         = false
  }

  assert {
    condition     = aws_apigatewayv2_route.routes["POST /demo/tick"].authorization_type == "JWT" && contains(aws_apigatewayv2_route.routes["GET /trips"].authorization_scopes, "railient/trips")
    error_message = "Cognito access tokens must be scoped for trips and replay."
  }
  assert {
    condition = (
      !aws_cognito_user_pool_client.web[0].generate_secret &&
      toset(aws_cognito_user_pool_client.web[0].allowed_oauth_flows) == toset(["code"]) &&
      contains(aws_cognito_user_pool_client.web[0].callback_urls, "https://railient.example.com/auth/callback") &&
      aws_cloudwatch_event_rule.poller.state == "DISABLED"
    )
    error_message = "The browser uses a public code-flow client and replay does not run the poller."
  }
}
