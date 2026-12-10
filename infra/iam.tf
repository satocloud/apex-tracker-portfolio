resource "aws_iam_role" "lambda" {
  for_each = toset(["collector", "web"])

  name = "portfolio-demo-${each.key}-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "sts:AssumeRole"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
    }]
  })
}

resource "aws_iam_role_policy" "lambda" {
  for_each = aws_iam_role.lambda

  name = "portfolio-demo-${each.key}-policy"
  role = each.value.id

  policy = jsonencode({
    Version = "2012-10-17"

    Statement = concat(
      [
        {
          Effect = "Allow"
          Action = each.key == "collector" ? [
            "dynamodb:GetItem",
            "dynamodb:Query",
            "dynamodb:PutItem",
            "dynamodb:UpdateItem"
            ] : [
            "dynamodb:GetItem",
            "dynamodb:Query"
          ]
          Resource = aws_dynamodb_table.history.arn
        },
        {
          Effect = "Allow"
          Action = [
            "logs:CreateLogGroup",
            "logs:CreateLogStream",
            "logs:PutLogEvents"
          ]
          Resource = [
            "arn:aws:logs:ap-northeast-1:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/portfolio-demo-${each.key}",
            "arn:aws:logs:ap-northeast-1:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/portfolio-demo-${each.key}:*"
          ]
        }
      ],
      each.key == "collector" ? [
        {
          Effect   = "Allow"
          Action   = ["ssm:GetParameter"]
          Resource = "arn:aws:ssm:ap-northeast-1:${data.aws_caller_identity.current.account_id}:parameter/portfolio-demo/example/api-key"
        }
      ] : []
    )
  })
}