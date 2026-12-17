# Bucket, region and allowed_account_ids come from the reviewed bootstrap output.
terraform {
  backend "s3" {
    key                  = "staging/terraform.tfstate"
    encrypt              = true
    use_lockfile         = true
    workspace_key_prefix = "staging/workspaces"
  }
}
