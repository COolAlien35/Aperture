variable "runtime" {
  description = "Reviewed runtime digest and public price configuration. Explicit null is for initial bootstrap without workloads."
  type = object({
    digest = string
    prices = map(map(object({
      version          = string
      input_nano       = number
      output_nano      = number
      max_input_tokens = number
    })))
  })
  validation {
    condition     = var.runtime == null ? true : can(regex("^sha256:[0-9a-f]{64}$", var.runtime.digest))
    error_message = "Pin the reviewed linux/amd64 manifest by SHA-256 digest. Tags are forbidden."
  }
  validation {
    condition = var.runtime == null ? true : (
      length(var.runtime.prices) > 0 &&
      alltrue([for provider, models in var.runtime.prices :
        contains(["anthropic", "openai"], provider) && length(models) > 0 &&
        alltrue([for model, rate in models :
          length(trimspace(model)) > 0 && length(trimspace(rate.version)) > 0 &&
          alltrue([for n in [rate.input_nano, rate.output_nano, rate.max_input_tokens] : n >= 1 && floor(n) == n])
        ])
      ])
    )
    error_message = "Supply a versioned price catalog with positive integer nano-USD rates and token bounds."
  }
}

resource "aws_ecr_repository" "runtime" {
  name                 = "aperture/runtime"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration {
    scan_on_push = true
  }
  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecs_cluster" "staging" {
  name = "aperture-staging"
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_cloudwatch_log_group" "task" {
  for_each          = local.tasks
  name              = "/aperture/staging/${each.key}"
  retention_in_days = 14
}

resource "aws_iam_role_policy" "execution" {
  for_each = local.tasks
  name     = "pull-runtime-and-write-logs"
  role     = aws_iam_role.execution[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"]
        Resource = aws_ecr_repository.runtime.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.task[each.key].arn}:*"
      }
    ]
  })
}

locals {
  workloads = var.runtime == null ? toset([]) : local.tasks
  services = {
    gateway        = { module = "gateway.server", cpu = 1024, memory = 2048, minimum = 2, maximum = 4 }
    relay          = { module = "relay.main", cpu = 256, memory = 512, minimum = 1, maximum = 1 }
    consumer       = { module = "consumer.main", cpu = 512, memory = 1024, minimum = 1, maximum = 3 }
    reconciliation = { module = "reconciliation.main", cpu = 256, memory = 512, minimum = 1, maximum = 1 }
  }
  kafka_env = {
    KAFKA_BROKER            = aws_msk_cluster.broker.bootstrap_brokers_sasl_iam
    KAFKA_SECURITY_PROTOCOL = "SASL_SSL"
    KAFKA_SASL_MECHANISM    = "OAUTHBEARER"
    KAFKA_USAGE_TOPIC       = local.topics.usage.name
  }
  service_env = {
    gateway = {
      APERTURE_PRICES   = jsonencode(try(var.runtime.prices, {}))
      DASHBOARD_ORIGINS = "https://${aws_cloudfront_distribution.dashboard.domain_name}"
    }
    relay = local.kafka_env
    consumer = merge(local.kafka_env, {
      KAFKA_GROUP_ID  = local.consumer_group
      KAFKA_DLQ_TOPIC = local.topics.dlq.name
    })
    reconciliation = {}
  }
  environment = { for name in local.workloads : name => merge({
    APERTURE_ENV       = "staging"
    AWS_DEFAULT_REGION = var.staging.region
    DYNAMODB_TABLE     = aws_dynamodb_table.ledger.name
    }, local.service_env[name], contains(keys(local.cache_acl), name) ? {
    APERTURE_CACHE_HOST  = aws_elasticache_replication_group.cache.primary_endpoint_address
    APERTURE_CACHE_USER  = aws_elasticache_user.service[name].user_name
    APERTURE_CACHE_GROUP = aws_elasticache_replication_group.cache.replication_group_id
  } : {}) }
  gateway_health = {
    command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).close()"]
    interval    = 15
    timeout     = 5
    retries     = 3
    startPeriod = 30
  }
}

resource "aws_ecs_task_definition" "service" {
  for_each                 = local.workloads
  family                   = "aperture-staging-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = tostring(local.services[each.key].cpu)
  memory                   = tostring(local.services[each.key].memory)
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  skip_destroy             = true
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([merge({
    name                   = each.key
    image                  = "${aws_ecr_repository.runtime.repository_url}@${var.runtime.digest}"
    command                = ["python", "-m", local.services[each.key].module]
    user                   = "10001:10001"
    essential              = true
    readonlyRootFilesystem = true
    stopTimeout            = 30
    environment            = [for k, v in local.environment[each.key] : { name = k, value = v }]
    secrets = [for key in lookup(local.injected_secrets, each.key, toset([])) : {
      name = key, valueFrom = aws_secretsmanager_secret.runtime[key].arn
    }]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.task[each.key].name
        awslogs-region        = var.staging.region
        awslogs-stream-prefix = each.key
      }
    }
    }, { for key, value in {
      healthCheck  = local.gateway_health
      portMappings = [{ containerPort = 8000, protocol = "tcp" }]
  } : key => value if each.key == "gateway" })])
}

resource "aws_ecs_service" "service" {
  for_each                           = local.workloads
  name                               = each.key
  cluster                            = aws_ecs_cluster.staging.id
  task_definition                    = aws_ecs_task_definition.service[each.key].arn
  desired_count                      = local.services[each.key].minimum
  launch_type                        = "FARGATE"
  platform_version                   = "1.4.0"
  availability_zone_rebalancing      = "ENABLED"
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200
  health_check_grace_period_seconds  = each.key == "gateway" ? 60 : null
  enable_execute_command             = false
  wait_for_steady_state              = true
  propagate_tags                     = "SERVICE"

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    assign_public_ip = false
    subnets          = [for zone in keys(local.zones) : aws_subnet.tier["tasks-${zone}"].id]
    security_groups  = [aws_security_group.service[each.key].id]
  }
  dynamic "load_balancer" {
    for_each = each.key == "gateway" ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.gateway.arn
      container_name   = "gateway"
      container_port   = 8000
    }
  }
  lifecycle {
    ignore_changes = [desired_count]
  }
  depends_on = [
    aws_lb_listener_rule.gateway, aws_route.tasks, aws_route_table_association.tier,
    aws_vpc_endpoint.gateway, aws_vpc_endpoint.interface,
    aws_vpc_security_group_egress_rule.endpoints, aws_vpc_security_group_ingress_rule.endpoints,
    aws_vpc_security_group_egress_rule.gateway_endpoints, aws_vpc_security_group_egress_rule.provider,
    aws_iam_role_policy.execution, aws_iam_role_policy.inject, aws_iam_role_policy.ledger,
    aws_iam_role_policy.cache, aws_iam_role_policy.broker
  ]
}
