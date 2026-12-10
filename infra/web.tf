resource "aws_lambda_function" "web" {
  function_name = "portfolio-demo-web"
  role          = aws_iam_role.lambda["web"].arn
  handler       = "lambda_web.lambda_handler"
  runtime       = "python3.13"
  architectures = ["arm64"]

  memory_size = 256
  timeout     = 30

  filename         = var.lambda_zip_paths.web
  source_code_hash = filebase64sha256(var.lambda_zip_paths.web)

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }

  environment {
    variables = {
      APEX_PLAYER_NAME           = var.apex_player_name
      APEX_PLATFORM              = "PS4"
      APEX_POLL_INTERVAL_SECONDS = "10800"
    }
  }

  depends_on = [
    aws_iam_role_policy.lambda["web"]
  ]

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}

resource "aws_lambda_function_url" "web" {
  function_name      = aws_lambda_function.web.function_name
  authorization_type = "AWS_IAM"
}
