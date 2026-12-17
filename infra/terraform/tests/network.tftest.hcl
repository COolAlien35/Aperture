mock_provider "aws" {}

variables {
  alarm_topic_arn = "arn:aws:sns:ap-south-1:123456789012:aperture-staging-operations"
  capacity = {
    available_reads  = 10
    available_writes = 10
    table_reads      = 6
    table_writes     = 6
    index_reads      = 4
    index_writes     = 4
  }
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

run "ledger_capacity" {
  command = plan
  assert {
    condition = (
      aws_dynamodb_table.ledger.billing_mode == "PROVISIONED" &&
      aws_dynamodb_table.ledger.table_class == "STANDARD" &&
      aws_dynamodb_table.ledger.deletion_protection_enabled &&
      aws_dynamodb_table.ledger.server_side_encryption[0].enabled &&
      !aws_dynamodb_table.ledger.point_in_time_recovery[0].enabled &&
      aws_dynamodb_table.ledger.hash_key == "PK" && aws_dynamodb_table.ledger.range_key == "SK" &&
      one(aws_dynamodb_table.ledger.global_secondary_index).name == "team_id-index" &&
      one(aws_dynamodb_table.ledger.global_secondary_index).hash_key == "GSI1PK" &&
      one(aws_dynamodb_table.ledger.global_secondary_index).range_key == "GSI1SK" &&
      one(aws_dynamodb_table.ledger.global_secondary_index).projection_type == "ALL" &&
      aws_dynamodb_table.ledger.read_capacity + one(aws_dynamodb_table.ledger.global_secondary_index).read_capacity == 10 &&
      aws_dynamodb_table.ledger.write_capacity + one(aws_dynamodb_table.ledger.global_secondary_index).write_capacity == 10
    )
    error_message = "Ledger and team index must match the application schema and share the approved allocation."
  }
}

run "excess_index_reads" {
  command = plan
  variables {
    capacity = merge(var.capacity, { index_reads = 5 })
  }
  expect_failures = [var.capacity]
}

run "excess_table_writes" {
  command = plan
  variables {
    capacity = merge(var.capacity, { table_writes = 7 })
  }
  expect_failures = [var.capacity]
}

run "private_dependencies" {
  command = plan
  assert {
    condition = (
      aws_elasticache_replication_group.cache.multi_az_enabled &&
      aws_elasticache_replication_group.cache.automatic_failover_enabled &&
      aws_elasticache_replication_group.cache.at_rest_encryption_enabled &&
      aws_elasticache_replication_group.cache.transit_encryption_mode == "required" &&
      one(aws_elasticache_parameter_group.cache.parameter).value == "noeviction" &&
      toset(keys(aws_iam_role_policy.cache)) == toset(["gateway", "reconciliation"]) &&
      toset(keys(aws_iam_role_policy.broker)) == toset(["relay", "consumer"]) &&
      aws_msk_cluster.broker.number_of_broker_nodes == 2 &&
      aws_msk_cluster.broker.broker_node_group_info[0].connectivity_info[0].public_access[0].type == "DISABLED" &&
      aws_msk_cluster.broker.client_authentication[0].sasl[0].iam &&
      !aws_msk_cluster.broker.client_authentication[0].unauthenticated &&
      aws_msk_cluster.broker.encryption_info[0].encryption_in_transit[0].client_broker == "TLS" &&
      aws_msk_cluster.broker.encryption_info[0].encryption_in_transit[0].in_cluster &&
      strcontains(aws_msk_configuration.broker.server_properties, "min.insync.replicas=2") &&
      local.topics.dlq.retention_ms == 2 * local.topics.usage.retention_ms
    )
    error_message = "Cache or broker isolation, authentication, encryption or durability changed."
  }
}

run "data_service_alerts" {
  command = plan
  assert {
    condition = (
      length(aws_cloudwatch_metric_alarm.throttles) == 4 &&
      aws_cloudwatch_metric_alarm.throttles["index-write"].dimensions["GlobalSecondaryIndexName"] == "team_id-index" &&
      aws_cloudwatch_metric_alarm.throttles["table-read"].metric_name == "ReadThrottleEvents" &&
      length(aws_cloudwatch_metric_alarm.cache_memory) == 2 &&
      aws_cloudwatch_metric_alarm.cache_memory[0].threshold == 80 &&
      aws_cloudwatch_metric_alarm.offline.metric_name == "OfflinePartitionsCount" &&
      output.topic_specification.dlq.config["message.timestamp.type"] == "LogAppendTime" &&
      output.topic_specification.usage.replication_factor == 2
    )
    error_message = "Expected table, index, cache and Kafka alarms and durable topic configuration."
  }
}

run "reject_external_topic" {
  command = plan
  variables {
    alarm_topic_arn = "arn:aws:sns:ap-south-1:999999999999:aperture-staging-operations"
  }
  expect_failures = [var.alarm_topic_arn]
}
