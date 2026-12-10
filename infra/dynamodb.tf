resource "aws_dynamodb_table" "history" {
  name         = "portfolio-demo-history"
  billing_mode = "PROVISIONED"
  table_class  = "STANDARD"

  read_capacity  = 5
  write_capacity = 1

  hash_key  = "player_id"
  range_key = "record_key"

  attribute {
    name = "player_id"
    type = "S"
  }

  attribute {
    name = "record_key"
    type = "S"
  }

  deletion_protection_enabled = true

  tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }
}