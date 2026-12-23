terraform {
  required_version = "= 1.13.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.21.0"
    }
  }
}

variable "state" {
  description = "Persistent state storage target and pre-existing restricted infrastructure role."
  type = object({
    account_id = string
    region     = string
    role_name  = string
    owner      = string
    suffix     = string
  })
  nullable = false
  validation {
    condition = (
      can(regex("^[0-9]{12}$", var.state.account_id)) &&
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.state.region)) &&
      can(regex("^aperture-staging-infra-[a-z0-9-]{1,40}$", var.state.role_name)) &&
      length(trimspace(var.state.owner)) > 0 &&
      can(regex("^[a-z0-9]{8,16}$", var.state.suffix))
    )
    error_message = "Set a 12-digit account, commercial AWS region, named Aperture staging infrastructure role, owner and unique lowercase alphanumeric suffix."
  }
}

provider "aws" {
  region              = var.state.region
  allowed_account_ids = [var.state.account_id]
  default_tags {
    tags = {
      Project     = "Aperture"
      Environment = "staging"
      Owner       = var.state.owner
      Purpose     = "terraform-state"
    }
  }
}

locals {
  bucket     = "aperture-staging-state-${var.state.account_id}-${var.state.suffix}"
  bucket_arn = "arn:aws:s3:::${local.bucket}"
  state_arn  = "${local.bucket_arn}/staging/terraform.tfstate"
  role_arn   = "arn:aws:iam::${var.state.account_id}:role/${var.state.role_name}"
}

resource "aws_s3_bucket" "state" {
  bucket        = local.bucket
  force_destroy = false
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_kms_key" "state" {
  description         = "Aperture persistent Terraform state"
  enable_key_rotation = true

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.state.arn
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "RequireTLS"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [local.bucket_arn, "${local.bucket_arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        Sid       = "RestrictStateData"
        Effect    = "Deny"
        Principal = "*"
        Action    = ["s3:GetObject*", "s3:PutObject*", "s3:DeleteObject*"]
        Resource  = "${local.bucket_arn}/*"
        Condition = { ArnNotEquals = { "aws:PrincipalArn" = local.role_arn } }
      },
      {
        Sid       = "KeepStateVersions"
        Effect    = "Deny"
        Principal = "*"
        Action    = ["s3:DeleteObject", "s3:DeleteObjectVersion"]
        Resource  = local.state_arn
      }
    ]
  })
  depends_on = [aws_s3_bucket_public_access_block.state, aws_s3_bucket_ownership_controls.state]
}

resource "aws_iam_role_policy" "backend" {
  name = "aperture-staging-state"
  role = var.state.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "ListWorkspacePrefix"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = local.bucket_arn
        Condition = { StringLike = { "s3:prefix" = ["staging/workspaces/*", "staging/terraform.tfstate"] } }
      },
      {
        Sid      = "State"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = local.state_arn
      },
      {
        Sid      = "Lock"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${local.state_arn}.tflock"
      },
      {
        Sid      = "StateEncryption"
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.state.arn
        Condition = {
          StringEquals = {
            "kms:ViaService"                   = "s3.${var.state.region}.amazonaws.com"
            "kms:EncryptionContext:aws:s3:arn" = [local.state_arn, "${local.state_arn}.tflock"]
          }
        }
      }
    ]
  })
  depends_on = [aws_s3_bucket_policy.state, aws_s3_bucket_versioning.state, aws_s3_bucket_server_side_encryption_configuration.state]
}

output "backend_config" {
  description = "Partial staging backend configuration without credentials."
  value       = <<-CONFIG
    bucket              = "${local.bucket}"
    region              = "${var.state.region}"
    allowed_account_ids = ["${var.state.account_id}"]
    kms_key_id          = "${aws_kms_key.state.arn}"
  CONFIG
}
