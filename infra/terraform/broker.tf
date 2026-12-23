locals {
  topics = {
    usage = { name = "aperture.usage-events", retention_ms = 604800000 }
    dlq   = { name = "aperture.usage-events.dlq", retention_ms = 1209600000 }
  }
  consumer_group = "aperture-consumer-group"
}

resource "aws_cloudwatch_log_group" "broker" {
  name              = "/aperture/staging/msk"
  retention_in_days = 14
}

resource "aws_msk_configuration" "broker" {
  name              = "aperture-staging"
  kafka_versions    = ["3.9.x"]
  server_properties = <<-PROPERTIES
    auto.create.topics.enable=false
    default.replication.factor=2
    min.insync.replicas=2
    num.partitions=3
    log.retention.hours=168
    unclean.leader.election.enable=false
  PROPERTIES
}

resource "aws_kms_key" "broker" {
  description             = "Aperture staging MSK broker storage"
  enable_key_rotation     = true
  deletion_window_in_days = 7
}

resource "aws_msk_cluster" "broker" {
  cluster_name           = "aperture-staging"
  kafka_version          = "3.9.x"
  number_of_broker_nodes = 2
  broker_node_group_info {
    instance_type   = "kafka.m5.large"
    client_subnets  = local.data_subnets
    security_groups = [aws_security_group.service["broker"].id]
    storage_info {
      ebs_storage_info {
        volume_size = 20
      }
    }
    connectivity_info {
      public_access {
        type = "DISABLED"
      }
    }
  }
  configuration_info {
    arn      = aws_msk_configuration.broker.arn
    revision = aws_msk_configuration.broker.latest_revision
  }
  client_authentication {
    unauthenticated = false
    sasl {
      iam   = true
      scram = false
    }
  }
  encryption_info {
    encryption_at_rest_kms_key_arn = aws_kms_key.broker.arn

    encryption_in_transit {
      client_broker = "TLS"
      in_cluster    = true
    }
  }
  logging_info {
    broker_logs {
      cloudwatch_logs {
        enabled   = true
        log_group = aws_cloudwatch_log_group.broker.name
      }
    }
  }
}

locals {
  broker_arn = aws_msk_cluster.broker.arn
  topic_arns = { for k, topic in local.topics : k => "${replace(local.broker_arn, ":cluster/", ":topic/")}/${topic.name}" }
  group_arn  = "${replace(local.broker_arn, ":cluster/", ":group/")}/${local.consumer_group}"
}

resource "aws_iam_role_policy" "broker" {
  for_each = toset(["relay", "consumer"])
  role     = aws_iam_role.task[each.key].id
  name     = "usage-stream"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Resource = local.broker_arn
      Action   = concat(["kafka-cluster:Connect", "kafka-cluster:DescribeCluster"], each.key == "relay" ? ["kafka-cluster:WriteDataIdempotently"] : [])
      }, {
      Effect   = "Allow"
      Resource = each.key == "relay" ? local.topic_arns.usage : local.topic_arns.dlq
      Action   = ["kafka-cluster:DescribeTopic", "kafka-cluster:WriteData"]
      }], each.key == "consumer" ? [{
      Effect   = "Allow"
      Resource = local.topic_arns.usage
      Action   = ["kafka-cluster:DescribeTopic", "kafka-cluster:ReadData"]
      }, {
      Effect   = "Allow"
      Resource = local.group_arn
      Action   = ["kafka-cluster:DescribeGroup", "kafka-cluster:AlterGroup"]
    }] : [])
  })
}

# The future private topic initializer consumes this specification. Runtime
# tasks may neither create topics nor change retention.
output "topic_specification" {
  value = { for key, topic in local.topics : key => {
    name               = topic.name
    partitions         = 3
    replication_factor = 2
    config = {
      "retention.ms"           = tostring(topic.retention_ms)
      "cleanup.policy"         = "delete"
      "min.insync.replicas"    = "2"
      "message.timestamp.type" = key == "dlq" ? "LogAppendTime" : "CreateTime"
    }
  } }
}

output "staging_broker_arn" {
  description = "Approved cluster identifier for the private topic operator."
  value       = aws_msk_cluster.broker.arn
}
