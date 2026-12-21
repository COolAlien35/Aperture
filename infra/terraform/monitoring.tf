variable "alarm_topic_arn" {
  description = "Approved staging SNS topic with a CloudWatch publish policy. Configure recipients separately."
  type        = string
  nullable    = false
  validation {
    condition     = can(regex("^arn:aws:sns:${var.staging.region}:${var.staging.account_id}:aperture-staging-[a-zA-Z0-9_-]+$", var.alarm_topic_arn))
    error_message = "Alarm topic must be an Aperture staging topic in the approved region and account."
  }
}

locals {
  operations_actions = [var.alarm_topic_arn]
  throttle_dimensions = {
    table = { TableName = aws_dynamodb_table.ledger.name }
    index = { TableName = aws_dynamodb_table.ledger.name, GlobalSecondaryIndexName = "team_id-index" }
  }
  throttles = merge([for kind, dimensions in local.throttle_dimensions : {
    for direction in ["Read", "Write"] : "${kind}-${lower(direction)}" => {
      dimensions = dimensions
      metric     = "${direction}ThrottleEvents"
    }
  }]...)
}

resource "aws_cloudwatch_metric_alarm" "throttles" {
  for_each            = local.throttles
  alarm_name          = "aperture-staging-ledger-${each.key}-throttle"
  alarm_description   = "Provisioned capacity throttled. See docs/ALERTS.md#staging-ledger"
  namespace           = "AWS/DynamoDB"
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.operations_actions
  ok_actions          = local.operations_actions
}

resource "aws_cloudwatch_metric_alarm" "cache_memory" {
  count               = 2
  alarm_name          = "aperture-staging-cache-memory-${count.index}"
  alarm_description   = "Valkey memory pressure. See docs/ALERTS.md#staging-cache"
  namespace           = "AWS/ElastiCache"
  metric_name         = "DatabaseMemoryUsagePercentage"
  dimensions          = { CacheClusterId = sort(tolist(aws_elasticache_replication_group.cache.member_clusters))[count.index] }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 80
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.operations_actions
  ok_actions          = local.operations_actions
}

resource "aws_cloudwatch_metric_alarm" "offline" {
  alarm_name          = "aperture-staging-kafka-offline"
  alarm_description   = "Offline Kafka partitions. See docs/ALERTS.md#staging-broker"
  namespace           = "AWS/Kafka"
  metric_name         = "OfflinePartitionsCount"
  dimensions          = { "Cluster Name" = aws_msk_cluster.broker.cluster_name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.operations_actions
  ok_actions          = local.operations_actions
}
