mock_provider "aws" {}

variables {
  staging = {
    account_id      = "123456789012"
    region          = "ap-south-1"
    zones           = ["ap-south-1a", "ap-south-1b"]
    vpc_cidr        = "10.42.0.0/16"
    hostname        = "api.staging.example.com"
    hosted_zone_id  = "ZEXAMPLE"
    certificate_arn = "arn:aws:acm:ap-south-1:123456789012:certificate/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    owner           = "synthetic"
    expiry          = "2099-01-01T00:00:00Z"
  }
}

run "isolated_network" {
  command = plan

  assert {
    condition = (
      length(aws_subnet.tier) == 6 &&
      length(distinct([for subnet in aws_subnet.tier : subnet.cidr_block])) == 6 &&
      alltrue([for subnet in aws_subnet.tier : !subnet.map_public_ip_on_launch]) &&
      length(aws_route_table_association.tier) == 6 &&
      length(aws_route.public) == 2 && length(aws_route.tasks) == 2 &&
      length(aws_nat_gateway.tasks) == 2 && length(aws_vpc_endpoint.gateway) == 2
    )
    error_message = "Expected six private-address subnets, two zonal exits and two gateway endpoints."
  }

  assert {
    condition = (
      aws_lb_listener.https.port == 443 && aws_lb_listener.https.protocol == "HTTPS" &&
      aws_lb_listener.https.default_action[0].type == "fixed-response" &&
      aws_lb_target_group.gateway.target_type == "ip" &&
      aws_lb_target_group.gateway.health_check[0].path == "/health/ready" &&
      aws_lb_target_group.gateway.deregistration_delay == "160" && aws_lb.gateway.idle_timeout == 160 &&
      aws_lb.gateway.drop_invalid_header_fields && !aws_route53_record.gateway.allow_overwrite
    )
    error_message = "HTTPS, readiness, DNS collision or stream drain contract changed."
  }

  assert {
    condition = (
      length(aws_iam_role.task) == 4 && length(aws_iam_role.execution) == 4 &&
      length(aws_secretsmanager_secret.runtime) == 5 &&
      toset(keys(aws_iam_role_policy.inject)) == toset(["gateway", "reconciliation"]) &&
      local.injected_secrets.reconciliation == toset(["REDIS_URL"]) &&
      jsondecode(local.task_trust).Statement[0].Condition.StringEquals["aws:SourceAccount"] == var.staging.account_id
    )
    error_message = "Execution role or application secret boundaries changed."
  }

  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.https.from_port == 443 &&
      aws_vpc_security_group_ingress_rule.https.to_port == 443 &&
      length(aws_vpc_security_group_ingress_rule.private) == 5 &&
      alltrue([for flow in values(local.flows) : contains([
        "alb:gateway:8000", "gateway:cache:6379", "reconciliation:cache:6379",
        "relay:broker:9098", "consumer:broker:9098"
      ], "${flow.source}:${flow.destination}:${flow.port}")])
    )
    error_message = "Unexpected private service access or public port."
  }
}

run "duplicate_zone" {
  command = plan
  variables {
    staging = merge(var.staging, { zones = ["ap-south-1a", "ap-south-1a"] })
  }
  expect_failures = [var.staging]
}

run "wrong_region_certificate" {
  command = plan
  variables {
    staging = merge(var.staging, { certificate_arn = replace(var.staging.certificate_arn, "ap-south-1", "us-east-1") })
  }
  expect_failures = [var.staging]
}

run "expired_target" {
  command = plan
  variables {
    staging = merge(var.staging, { expiry = "2020-01-01T00:00:00Z" })
  }
  expect_failures = [aws_vpc.staging]
}

run "private_dashboard" {
  command = plan
  assert {
    condition = (
      aws_s3_bucket_public_access_block.dashboard.block_public_acls &&
      aws_s3_bucket_public_access_block.dashboard.block_public_policy &&
      aws_s3_bucket_public_access_block.dashboard.ignore_public_acls &&
      aws_s3_bucket_public_access_block.dashboard.restrict_public_buckets &&
      aws_cloudfront_origin_access_control.dashboard.signing_behavior == "always" &&
      aws_cloudfront_distribution.dashboard.default_cache_behavior[0].viewer_protocol_policy == "https-only" &&
      aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].path_pattern == "/api/*" &&
      aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].viewer_protocol_policy == "https-only" &&
      aws_cloudfront_distribution.dashboard.ordered_cache_behavior[0].cache_policy_id == data.aws_cloudfront_cache_policy.disabled.id &&
      data.aws_cloudfront_cache_policy.disabled.name == "Managed-CachingDisabled"
    )
    error_message = "Dashboard origin must stay private and the API must use HTTPS with caching disabled."
  }
}
