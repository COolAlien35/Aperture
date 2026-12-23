locals {
  tasks = toset(["gateway", "relay", "consumer", "reconciliation"])
  flows = {
    alb_gateway          = { source = "alb", destination = "gateway", port = 8000 }
    gateway_cache        = { source = "gateway", destination = "cache", port = 6379 }
    reconciliation_cache = { source = "reconciliation", destination = "cache", port = 6379 }
    relay_broker         = { source = "relay", destination = "broker", port = 9098 }
    consumer_broker      = { source = "consumer", destination = "broker", port = 9098 }
  }
}

resource "aws_security_group" "service" {
  for_each    = setunion(local.tasks, toset(["alb", "cache", "broker", "endpoints"]))
  name_prefix = "aperture-${each.key}-"
  description = "Aperture staging ${each.key}"
  vpc_id      = aws_vpc.staging.id
}

data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.service["alb"].id
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "provider" {
  for_each          = var.staging.provider_egress_cidrs
  security_group_id = aws_security_group.service["gateway"].id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_ingress_rule" "endpoints" {
  for_each                     = local.tasks
  security_group_id            = aws_security_group.service["endpoints"].id
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_security_group_egress_rule" "endpoints" {
  for_each                     = local.tasks
  security_group_id            = aws_security_group.service[each.key].id
  referenced_security_group_id = aws_security_group.service["endpoints"].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

locals {
  gateway_endpoint_flows = {
    for pair in setproduct(local.tasks, toset(["s3", "dynamodb"])) :
    "${pair[0]}-${pair[1]}" => { task = pair[0], service = pair[1] }
  }
}

resource "aws_vpc_security_group_egress_rule" "gateway_endpoints" {
  for_each          = local.gateway_endpoint_flows
  security_group_id = aws_security_group.service[each.value.task].id
  prefix_list_id    = aws_vpc_endpoint.gateway[each.value.service].prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_ingress_rule" "private" {
  for_each                     = local.flows
  security_group_id            = aws_security_group.service[each.value.destination].id
  referenced_security_group_id = aws_security_group.service[each.value.source].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}

resource "aws_vpc_security_group_egress_rule" "private" {
  for_each                     = local.flows
  security_group_id            = aws_security_group.service[each.value.source].id
  referenced_security_group_id = aws_security_group.service[each.value.destination].id
  ip_protocol                  = "tcp"
  from_port                    = each.value.port
  to_port                      = each.value.port
}
