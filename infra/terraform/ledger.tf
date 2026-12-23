variable "capacity" {
  description = "Reviewed unused DynamoDB Standard allowance for this account and region, including indexes."
  type = object({
    available_reads  = number
    available_writes = number
    table_reads      = number
    table_writes     = number
    index_reads      = number
    index_writes     = number
  })
  nullable = false
  validation {
    condition = (
      alltrue([for n in values(var.capacity) : n >= 1 && floor(n) == n]) &&
      var.capacity.table_reads + var.capacity.index_reads <= var.capacity.available_reads &&
      var.capacity.table_writes + var.capacity.index_writes <= var.capacity.available_writes
    )
    error_message = "Table and index require positive integer units within the verified remaining read and write allowances."
  }
}

variable "retire_ledger" {
  description = "Disable ledger deletion protection in a separately reviewed cleanup preparation plan."
  type        = bool
  default     = false
}

resource "aws_dynamodb_table" "ledger" {
  name                        = "aperture-staging-ledger"
  table_class                 = "STANDARD"
  billing_mode                = "PROVISIONED"
  read_capacity               = var.capacity.table_reads
  write_capacity              = var.capacity.table_writes
  deletion_protection_enabled = !var.retire_ledger
  hash_key                    = "PK"
  range_key                   = "SK"

  dynamic "attribute" {
    for_each = toset(["PK", "SK", "GSI1PK", "GSI1SK"])
    content {
      name = attribute.value
      type = "S"
    }
  }

  global_secondary_index {
    name            = "team_id-index"
    hash_key        = "GSI1PK"
    range_key       = "GSI1SK"
    projection_type = "ALL"
    read_capacity   = var.capacity.index_reads
    write_capacity  = var.capacity.index_writes
  }

  server_side_encryption {
    enabled = true
  }

  # No global expiry or paid PITR without record eligibility and cost review.
  point_in_time_recovery {
    enabled = false
  }
}

locals {
  ledger_actions = {
    gateway        = ["DescribeTable", "GetItem", "Query", "PutItem", "UpdateItem", "ConditionCheckItem"]
    relay          = ["GetItem", "Query", "UpdateItem", "DeleteItem"]
    consumer       = ["GetItem", "PutItem", "UpdateItem", "DeleteItem", "ConditionCheckItem"]
    reconciliation = ["GetItem", "Query", "Scan", "PutItem", "UpdateItem"]
  }
}

resource "aws_iam_role_policy" "ledger" {
  for_each = local.ledger_actions
  role     = aws_iam_role.task[each.key].id
  name     = "ledger"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Action   = [for action in each.value : "dynamodb:${action}"]
      Resource = aws_dynamodb_table.ledger.arn
      }], contains(["gateway", "relay"], each.key) ? [{
      Effect   = "Allow"
      Action   = ["dynamodb:Query"]
      Resource = "${aws_dynamodb_table.ledger.arn}/index/team_id-index"
    }] : [])
  })
}
