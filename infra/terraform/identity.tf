# Create empty containers only. Populate values outside Terraform.
locals {
  injected_secrets = {
    gateway        = toset(["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "APERTURE_OPS_TOKEN", "APERTURE_CACHE_SECRET", "REDIS_URL"])
    reconciliation = toset(["REDIS_URL"])
  }
  task_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.staging.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ecs:${var.staging.region}:${var.staging.account_id}:*" }
      }
    }]
  })
}

resource "aws_secretsmanager_secret" "runtime" {
  for_each                = setunion(values(local.injected_secrets)...)
  name                    = "aperture/staging/${each.key}"
  recovery_window_in_days = 7
}

resource "aws_iam_role" "execution" {
  for_each           = local.tasks
  name_prefix        = "aperture-stage-exec-${each.key}-"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role" "task" {
  for_each           = local.tasks
  name_prefix        = "aperture-stage-task-${each.key}-"
  assume_role_policy = local.task_trust
}

resource "aws_iam_role_policy" "inject" {
  for_each = local.injected_secrets
  name     = "read-referenced-secrets"
  role     = aws_iam_role.execution[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "secretsmanager:GetSecretValue"
      Resource = [for key in each.value : aws_secretsmanager_secret.runtime[key].arn]
    }]
  })
}
