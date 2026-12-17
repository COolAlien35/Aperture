locals {
  data_subnets = [for zone in keys(local.zones) : aws_subnet.tier["data-${zone}"].id]
  cache_acl = {
    gateway        = "on ~* -@all +ping +hello +get +set +del +incr +incrbyfloat +expire +pexpire +time +hget +hset +hdel +hincrby +zadd +zrem +zcard +zrange +zremrangebyscore +eval +evalsha +script|load +script|exists"
    reconciliation = "on ~budget:limit:* -@all +ping +hello +get"
  }
}

resource "aws_elasticache_subnet_group" "cache" {
  name       = "aperture-staging"
  subnet_ids = local.data_subnets
}

resource "aws_elasticache_parameter_group" "cache" {
  name   = "aperture-staging"
  family = "valkey8"
  parameter {
    name  = "maxmemory-policy"
    value = "noeviction"
  }
}

resource "aws_elasticache_user" "service" {
  for_each      = local.cache_acl
  engine        = "VALKEY"
  user_id       = "aperture-staging-${each.key}"
  user_name     = "aperture-staging-${each.key}"
  access_string = each.value
  authentication_mode {
    type = "iam"
  }
}

resource "aws_elasticache_user_group" "cache" {
  engine        = "VALKEY"
  user_group_id = "aperture-staging"
  user_ids      = [for user in aws_elasticache_user.service : user.user_id]
}

resource "aws_elasticache_replication_group" "cache" {
  replication_group_id        = "aperture-staging"
  description                 = "Aperture staging admission and expiring cache"
  engine                      = "valkey"
  engine_version              = "8.0"
  node_type                   = "cache.t4g.small"
  port                        = 6379
  num_cache_clusters          = 2
  preferred_cache_cluster_azs = var.staging.zones
  multi_az_enabled            = true
  automatic_failover_enabled  = true
  transit_encryption_enabled  = true
  transit_encryption_mode     = "required"
  at_rest_encryption_enabled  = true
  snapshot_retention_limit    = 0
  parameter_group_name        = aws_elasticache_parameter_group.cache.name
  subnet_group_name           = aws_elasticache_subnet_group.cache.name
  security_group_ids          = [aws_security_group.service["cache"].id]
  user_group_ids              = [aws_elasticache_user_group.cache.user_group_id]
}

resource "aws_iam_role_policy" "cache" {
  for_each = local.cache_acl
  role     = aws_iam_role.task[each.key].id
  name     = "cache-connect"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "elasticache:Connect"
      Resource = [aws_elasticache_replication_group.cache.arn, aws_elasticache_user.service[each.key].arn]
    }]
  })
}
