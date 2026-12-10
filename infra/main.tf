terraform {
  required_version = ">= 1.15.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.23"
    }
  }
}

provider "aws" {
  region                  = "ap-northeast-1"
  allowed_account_ids     = ["000000000000"]
  skip_metadata_api_check = true
  max_retries             = 0

  # 構成を閲覧し validate するための例。全サービスの接続先をローカルに限定する。
  endpoints {
    cloudfront = "http://127.0.0.1:1"
    cloudwatch = "http://127.0.0.1:1"
    dynamodb   = "http://127.0.0.1:1"
    iam        = "http://127.0.0.1:1"
    lambda     = "http://127.0.0.1:1"
    logs       = "http://127.0.0.1:1"
    s3         = "http://127.0.0.1:1"
    scheduler  = "http://127.0.0.1:1"
    sns        = "http://127.0.0.1:1"
    sts        = "http://127.0.0.1:1"
  }
}

data "aws_caller_identity" "current" {}
