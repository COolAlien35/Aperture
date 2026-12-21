resource "aws_appautoscaling_target" "service" {
  for_each           = setintersection(local.workloads, toset(["gateway", "consumer"]))
  min_capacity       = local.services[each.key].minimum
  max_capacity       = local.services[each.key].maximum
  resource_id        = "service/${aws_ecs_cluster.staging.name}/${aws_ecs_service.service[each.key].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

resource "aws_appautoscaling_policy" "gateway" {
  for_each           = var.runtime == null ? {} : { CPU = 60, Memory = 70 }
  name               = "aperture-staging-gateway-${lower(each.key)}"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.service["gateway"].resource_id
  scalable_dimension = aws_appautoscaling_target.service["gateway"].scalable_dimension
  service_namespace  = aws_appautoscaling_target.service["gateway"].service_namespace
  target_tracking_scaling_policy_configuration {
    target_value       = each.value
    scale_in_cooldown  = 300
    scale_out_cooldown = 60
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverage${each.key}Utilization"
    }
  }
}

locals {
  lag_steps = var.runtime == null ? {} : {
    backlog = { delta = 1, periods = 2, threshold = 1000, comparison = "GreaterThanOrEqualToThreshold" }
    drained = { delta = -1, periods = 10, threshold = 0, comparison = "LessThanOrEqualToThreshold" }
  }
}

resource "aws_appautoscaling_policy" "consumer" {
  for_each           = local.lag_steps
  name               = "aperture-staging-consumer-${each.key}"
  policy_type        = "StepScaling"
  resource_id        = aws_appautoscaling_target.service["consumer"].resource_id
  scalable_dimension = aws_appautoscaling_target.service["consumer"].scalable_dimension
  service_namespace  = aws_appautoscaling_target.service["consumer"].service_namespace
  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    cooldown                = each.value.delta > 0 ? 120 : 300
    metric_aggregation_type = "Maximum"
    step_adjustment {
      metric_interval_lower_bound = each.value.delta > 0 ? 0 : null
      metric_interval_upper_bound = each.value.delta < 0 ? 0 : null
      scaling_adjustment          = each.value.delta
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "consumer" {
  for_each            = local.lag_steps
  alarm_name          = "aperture-staging-consumer-${each.key}"
  namespace           = "AWS/Kafka"
  metric_name         = "SumOffsetLag"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = each.value.periods
  comparison_operator = each.value.comparison
  threshold           = each.value.threshold
  treat_missing_data  = "missing"
  alarm_actions       = [aws_appautoscaling_policy.consumer[each.key].arn]
  dimensions = {
    "Cluster Name"   = aws_msk_cluster.broker.cluster_name
    "Consumer Group" = local.consumer_group
    Topic            = local.topics.usage.name
  }
}

resource "aws_cloudwatch_metric_alarm" "task_floor" {
  for_each            = local.workloads
  alarm_name          = "aperture-staging-${each.key}-below-floor"
  alarm_description   = "ECS tasks below the service floor. See docs/ALERTS.md#staging-tasks"
  namespace           = "ECS/ContainerInsights"
  metric_name         = "RunningTaskCount"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  comparison_operator = "LessThanThreshold"
  threshold           = local.services[each.key].minimum
  treat_missing_data  = "breaching"
  alarm_actions       = local.operations_actions
  ok_actions          = local.operations_actions
  dimensions = {
    ClusterName = aws_ecs_cluster.staging.name
    ServiceName = aws_ecs_service.service[each.key].name
  }
}
