mock_provider "aws" {}

mock_provider "aws" {
  alias = "edge"
}

variables {
  runtime = {
    digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    prices = {
      anthropic = {
        fixture = { version = "test", input_nano = 2, output_nano = 7, max_input_tokens = 100 }
      }
    }
  }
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
    account_id            = "123456789012"
    region                = "ap-south-1"
    zones                 = ["ap-south-1a", "ap-south-1b"]
    vpc_cidr              = "10.42.0.0/16"
    hostname              = "api.staging.example.com"
    hosted_zone_id        = "ZEXAMPLE"
    certificate_arn       = "arn:aws:acm:ap-south-1:123456789012:certificate/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    owner                 = "synthetic"
    provider_egress_cidrs = ["192.0.2.42/32"]
    expiry                = "2099-01-01T00:00:00Z"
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
      length(aws_nat_gateway.tasks) == 2 && length(aws_vpc_endpoint.gateway) == 2 &&
      length(aws_vpc_endpoint.interface) == 4 &&
      alltrue([for endpoint in aws_vpc_endpoint.interface : endpoint.private_dns_enabled])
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
      aws_lb.gateway.drop_invalid_header_fields && aws_lb.gateway.internal &&
      !aws_route53_record.gateway.allow_overwrite &&
      aws_cloudfront_vpc_origin.gateway.vpc_origin_endpoint_config[0].origin_protocol_policy == "https-only"
    )
    error_message = "HTTPS, readiness, DNS collision or stream drain contract changed."
  }

  assert {
    condition = (
      length(aws_iam_role.task) == 4 && length(aws_iam_role.execution) == 4 &&
      length(aws_secretsmanager_secret.runtime) == 4 &&
      toset(keys(aws_iam_role_policy.inject)) == toset(["gateway"]) &&
      !contains(local.injected_secrets.gateway, "REDIS_URL") &&
      jsondecode(local.task_trust).Statement[0].Condition.StringEquals["aws:SourceAccount"] == var.staging.account_id
    )
    error_message = "Execution role or application secret boundaries changed."
  }

  assert {
    condition = (
      data.aws_ec2_managed_prefix_list.cloudfront.name == "com.amazonaws.global.cloudfront.origin-facing" &&
      aws_vpc_security_group_ingress_rule.https.cidr_ipv4 == null &&
      toset(keys(aws_vpc_security_group_egress_rule.provider)) == toset(["192.0.2.42/32"]) &&
      toset(keys(aws_vpc_security_group_egress_rule.endpoints)) == local.tasks &&
      length(aws_vpc_security_group_egress_rule.gateway_endpoints) == 8 &&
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

run "reject_unbounded_provider_egress" {
  command = plan
  variables {
    staging = merge(var.staging, { provider_egress_cidrs = ["0.0.0.0/0"] })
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
      aws_wafv2_web_acl.dashboard.scope == "CLOUDFRONT" &&
      length(aws_wafv2_web_acl.dashboard.rule) == 2 &&
      one(aws_s3_bucket_server_side_encryption_configuration.dashboard.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "aws:kms" &&
      aws_kms_key.dashboard.enable_key_rotation &&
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

  override_resource {
    target          = aws_kms_key.broker
    override_during = plan
    values = {
      arn = "arn:aws:kms:ap-south-1:123456789012:key/11111111-1111-1111-1111-111111111111"
    }
  }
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
      aws_msk_cluster.broker.encryption_info[0].encryption_at_rest_kms_key_arn == aws_kms_key.broker.arn &&
      aws_kms_key.broker.enable_key_rotation &&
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

run "private_fargate" {
  command = plan
  assert {
    condition = (
      length(aws_ecs_service.service) == 4 && length(aws_iam_role_policy.execution) == 4 &&
      aws_ecr_repository.runtime.image_tag_mutability == "IMMUTABLE" &&
      aws_ecr_repository.runtime.image_scanning_configuration[0].scan_on_push &&
      alltrue([for name, task in aws_ecs_task_definition.service :
        task.network_mode == "awsvpc" && task.runtime_platform[0].cpu_architecture == "X86_64" &&
        task.skip_destroy && aws_cloudwatch_log_group.task[name].retention_in_days == 14
      ]) &&
      alltrue([for name, service in aws_ecs_service.service :
        service.launch_type == "FARGATE" && !service.network_configuration[0].assign_public_ip &&
        service.deployment_circuit_breaker[0].enable && service.deployment_circuit_breaker[0].rollback &&
        service.deployment_minimum_healthy_percent == 100 && service.deployment_maximum_percent == 200 &&
        service.wait_for_steady_state && !service.enable_execute_command &&
        service.desired_count == (name == "gateway" ? 2 : 1) &&
        length(service.load_balancer) == (name == "gateway" ? 1 : 0)
      ])
    )
    error_message = "Require private Fargate tasks, immutable images, log retention and rolling rollback."
  }

  assert {
    condition = (
      length(aws_cloudwatch_metric_alarm.task_floor) == 4 &&
      aws_cloudwatch_metric_alarm.task_floor["gateway"].threshold == 2 &&
      aws_cloudwatch_metric_alarm.task_floor["consumer"].treat_missing_data == "breaching" &&
      aws_appautoscaling_target.service["gateway"].min_capacity == 2 &&
      aws_appautoscaling_target.service["gateway"].max_capacity == 4 &&
      aws_appautoscaling_target.service["consumer"].min_capacity == 1 &&
      aws_appautoscaling_target.service["consumer"].max_capacity == output.topic_specification.usage.partitions &&
      aws_cloudwatch_metric_alarm.consumer["drained"].treat_missing_data == "missing" &&
      length(aws_appautoscaling_policy.gateway) == 2 && length(aws_appautoscaling_policy.consumer) == 2
    )
    error_message = "Worker scaling must respect Kafka partitions and preserve the two-gateway floor."
  }
}

run "bootstrap_without_image" {
  command = plan
  variables {
    runtime = null
  }
  assert {
    condition     = length(aws_ecs_service.service) == 0 && length(aws_ecs_task_definition.service) == 0 && length(aws_appautoscaling_target.service) == 0
    error_message = "Bootstrap must not start tasks or autoscaling before a reviewed digest exists."
  }
}

run "reject_tag" {
  command = plan
  variables {
    runtime = merge(var.runtime, { digest = "latest" })
  }
  expect_failures = [var.runtime]
}

run "reject_empty_prices" {
  command = plan
  variables {
    runtime = merge(var.runtime, { prices = {} })
  }
  expect_failures = [var.runtime]
}

run "reject_invalid_hostname" {
  command = plan
  variables {
    staging = merge(var.staging, { hostname = "https://api.example.com/path" })
  }
  expect_failures = [var.staging]
}

run "reject_foreign_zone" {
  command = plan
  variables {
    staging = merge(var.staging, { zones = ["ap-south-1a", "us-east-1b"] })
  }
  expect_failures = [var.staging]
}

run "zonal_routes" {
  command = plan

  override_resource {
    target          = aws_nat_gateway.tasks["ap-south-1a"]
    override_during = plan
    values          = { id = "nat-aaaaaaaaaaaaaaaaa" }
  }
  override_resource {
    target          = aws_nat_gateway.tasks["ap-south-1b"]
    override_during = plan
    values          = { id = "nat-bbbbbbbbbbbbbbbbb" }
  }
  override_resource {
    target          = aws_route_table.tier["tasks-ap-south-1a"]
    override_during = plan
    values          = { id = "rtb-aaaaaaaaaaaaaaaaa" }
  }
  override_resource {
    target          = aws_route_table.tier["tasks-ap-south-1b"]
    override_during = plan
    values          = { id = "rtb-bbbbbbbbbbbbbbbbb" }
  }
  assert {
    condition = (
      aws_route.tasks["ap-south-1a"].nat_gateway_id == "nat-aaaaaaaaaaaaaaaaa" &&
      aws_route.tasks["ap-south-1a"].route_table_id == "rtb-aaaaaaaaaaaaaaaaa" &&
      aws_route.tasks["ap-south-1b"].nat_gateway_id == "nat-bbbbbbbbbbbbbbbbb" &&
      aws_route.tasks["ap-south-1b"].route_table_id == "rtb-bbbbbbbbbbbbbbbbb"
    )
    error_message = "Each private task route table must use its own zone's NAT."
  }
}

run "ledger_permissions" {
  command = plan
  override_resource {
    target          = aws_dynamodb_table.ledger
    override_during = plan
    values          = { arn = "arn:aws:dynamodb:ap-south-1:123456789012:table/aperture-staging-ledger" }
  }
  assert {
    condition = alltrue([for name, actions in {
      gateway        = ["DescribeTable", "GetItem", "Query", "PutItem", "UpdateItem", "ConditionCheckItem"]
      relay          = ["GetItem", "Query", "UpdateItem", "DeleteItem"]
      consumer       = ["GetItem", "PutItem", "UpdateItem", "DeleteItem", "ConditionCheckItem"]
      reconciliation = ["GetItem", "Query", "Scan", "PutItem", "UpdateItem"]
      } : (
      toset(jsondecode(aws_iam_role_policy.ledger[name].policy).Statement[0].Action) == toset([for action in actions : "dynamodb:${action}"]) &&
      jsondecode(aws_iam_role_policy.ledger[name].policy).Statement[0].Resource == aws_dynamodb_table.ledger.arn &&
      length(jsondecode(aws_iam_role_policy.ledger[name].policy).Statement) == (contains(["gateway", "relay"], name) ? 2 : 1)
    )])
    error_message = "Service-specific ledger actions, resources or statement counts changed."
  }
  assert {
    condition = alltrue([for name in ["gateway", "relay"] : (
      one(jsondecode(aws_iam_role_policy.ledger[name].policy).Statement[1].Action) == "dynamodb:Query" &&
      jsondecode(aws_iam_role_policy.ledger[name].policy).Statement[1].Resource == "${aws_dynamodb_table.ledger.arn}/index/team_id-index"
    )])
    error_message = "Only Query on the team index is expected."
  }
}
