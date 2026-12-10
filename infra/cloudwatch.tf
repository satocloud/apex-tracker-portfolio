resource "aws_cloudwatch_log_group" "collector" {
  name              = "/aws/lambda/portfolio-demo-collector"
  retention_in_days = 14

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}

resource "aws_cloudwatch_log_group" "web" {
  name              = "/aws/lambda/portfolio-demo-web"
  retention_in_days = 14

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}
