mock_provider "aws" {}

variables {
  state = {
    account_id = "123456789012"
    region     = "ap-south-1"
    role_name  = "aperture-staging-infra-example"
    owner      = "fixture"
    suffix     = "fixture123"
  }
}

run "protected_state" {
  command = plan
  override_resource {
    target          = aws_kms_key.state
    override_during = plan
    values = {
      arn = "arn:aws:kms:ap-south-1:123456789012:key/11111111-1111-1111-1111-111111111111"
    }
  }
  assert {
    condition = (
      !aws_s3_bucket.state.force_destroy &&
      aws_s3_bucket_public_access_block.state.block_public_acls &&
      aws_s3_bucket_public_access_block.state.block_public_policy &&
      aws_s3_bucket_public_access_block.state.ignore_public_acls &&
      aws_s3_bucket_public_access_block.state.restrict_public_buckets &&
      aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled" &&
      aws_s3_bucket_ownership_controls.state.rule[0].object_ownership == "BucketOwnerEnforced" &&
      one(aws_s3_bucket_server_side_encryption_configuration.state.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms" &&
      one(aws_s3_bucket_server_side_encryption_configuration.state.rule).apply_server_side_encryption_by_default[0].kms_master_key_id == aws_kms_key.state.arn &&
      aws_kms_key.state.enable_key_rotation
    )
    error_message = "State storage must stay private, versioned, encrypted and protected from forced deletion."
  }
  assert {
    condition = (
      length(jsondecode(aws_iam_role_policy.backend.policy).Statement) == 4 &&
      jsondecode(aws_iam_role_policy.backend.policy).Statement[1].Resource == local.state_arn &&
      !contains(jsondecode(aws_iam_role_policy.backend.policy).Statement[1].Action, "s3:DeleteObject") &&
      jsondecode(aws_iam_role_policy.backend.policy).Statement[2].Resource == "${local.state_arn}.tflock" &&
      contains(jsondecode(aws_iam_role_policy.backend.policy).Statement[2].Action, "s3:DeleteObject") &&
      jsondecode(aws_s3_bucket_policy.state.policy).Statement[0].Condition.Bool["aws:SecureTransport"] == "false" &&
      jsondecode(aws_s3_bucket_policy.state.policy).Statement[1].Condition.ArnNotEquals["aws:PrincipalArn"] == local.role_arn &&
      jsondecode(aws_s3_bucket_policy.state.policy).Statement[2].Effect == "Deny" &&
      strcontains(output.backend_config, local.bucket) && strcontains(output.backend_config, var.state.account_id)
    )
    error_message = "Restrict object access to the infrastructure role and deletion to the exact lock."
  }
}

run "reject_application_role" {
  command = plan
  variables {
    state = merge(var.state, { role_name = "aperture-stage-task-gateway" })
  }
  expect_failures = [var.state]
}

run "reject_wrong_account_format" {
  command = plan
  variables {
    state = merge(var.state, { account_id = "1234" })
  }
  expect_failures = [var.state]
}
