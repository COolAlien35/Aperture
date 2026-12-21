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
  for_each    = setunion(local.tasks, toset(["alb", "cache", "broker"]))
  name_prefix = "aperture-${each.key}-"
  description = "Aperture staging ${each.key}"
  vpc_id      = aws_vpc.staging.id
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.service["alb"].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "https" {
  for_each          = local.tasks
  security_group_id = aws_security_group.service[each.key].id
  cidr_ipv4         = "0.0.0.0/0"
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
