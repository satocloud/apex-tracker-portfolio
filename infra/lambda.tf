variable "lambda_zip_paths" {
  description = "Paths to the two privately built artifacts; static validation requires no ZIPs."
  type = object({
    collector = string
    web       = string
  })
}

variable "apex_player_name" {
  description = "APEX player name"
  type        = string
  sensitive   = true

  validation {
    condition     = length(trimspace(var.apex_player_name)) > 0
    error_message = "Player name must not be empty."
  }
}

resource "aws_lambda_function" "collector" {
  function_name = "portfolio-demo-collector"

  role    = aws_iam_role.lambda["collector"].arn
  handler = "lambda_collector.lambda_handler"
  runtime = "python3.13"

  architectures = ["arm64"]
  memory_size   = 256
  timeout       = 60

  filename         = var.lambda_zip_paths.collector
  source_code_hash = filebase64sha256(var.lambda_zip_paths.collector)

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }

  environment {
    variables = {
      APEX_PLAYER_NAME = var.apex_player_name
      APEX_PLATFORM    = "PS4"
    }
  }

  depends_on = [
    aws_iam_role_policy.lambda["collector"]
  ]

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}
