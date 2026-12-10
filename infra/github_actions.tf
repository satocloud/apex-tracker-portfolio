resource "aws_iam_openid_connect_provider" "github_actions" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}

resource "aws_iam_role" "github_actions_deploy" {
  name = "portfolio-demo-github-actions-deploy-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "sts:AssumeRoleWithWebIdentity"
      Principal = {
        Federated = aws_iam_openid_connect_provider.github_actions.arn
      }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub"                 = "repo:EXAMPLE_OWNER@<OWNER_ID>/EXAMPLE_REPO@<REPOSITORY_ID>:ref:refs/heads/main"
          "token.actions.githubusercontent.com:repository_id"       = "<REPOSITORY_ID>"
          "token.actions.githubusercontent.com:repository_owner_id" = "<OWNER_ID>"
          "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
          "token.actions.githubusercontent.com:actor_id"            = "<ACTOR_ID>"
        }
      }
    }]
  })

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}

resource "aws_iam_role_policy" "github_actions_deploy" {
  name = "portfolio-demo-github-actions-deploy-policy"
  role = aws_iam_role.github_actions_deploy.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["lambda:UpdateFunctionCode", "lambda:GetFunctionConfiguration"]
        Resource = [
          aws_lambda_function.collector.arn,
          aws_lambda_function.web.arn
        ]
      },
      {
        Effect = "Allow"
        Action = "s3:PutObject"
        Resource = [
          "${aws_s3_bucket.web.arn}/index.html",
          "${aws_s3_bucket.web.arn}/static/*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = "cloudfront:CreateInvalidation"
        Resource = aws_cloudfront_distribution.web.arn
      }
    ]
  })
}
