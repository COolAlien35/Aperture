locals {
  zones = { for i, zone in var.staging.zones : zone => i }
  tiers = { public = 0, tasks = 16, data = 32 }
  subnets = merge([for tier, offset in local.tiers : {
    for zone, index in local.zones : "${tier}-${zone}" => {
      zone = zone
      cidr = cidrsubnet(var.staging.vpc_cidr, 8, offset + index)
    }
  }]...)
}

resource "aws_vpc" "staging" {
  cidr_block           = var.staging.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  lifecycle {
    precondition {
      condition     = timecmp(var.staging.expiry, plantimestamp()) > 0
      error_message = "Staging approval has expired."
    }
  }
}

resource "aws_subnet" "tier" {
  for_each                = local.subnets
  vpc_id                  = aws_vpc.staging.id
  availability_zone       = each.value.zone
  cidr_block              = each.value.cidr
  map_public_ip_on_launch = false
  tags                    = { Name = "aperture-staging-${each.key}" }
}

resource "aws_internet_gateway" "public" {
  vpc_id = aws_vpc.staging.id
}

resource "aws_eip" "nat" {
  for_each = local.zones
  domain   = "vpc"
}

resource "aws_nat_gateway" "tasks" {
  for_each      = local.zones
  allocation_id = aws_eip.nat[each.key].id
  subnet_id     = aws_subnet.tier["public-${each.key}"].id
  depends_on    = [aws_internet_gateway.public]
}

resource "aws_route_table" "tier" {
  for_each = local.subnets
  vpc_id   = aws_vpc.staging.id
  tags     = { Name = "aperture-staging-${each.key}" }
}

resource "aws_route_table_association" "tier" {
  for_each       = local.subnets
  subnet_id      = aws_subnet.tier[each.key].id
  route_table_id = aws_route_table.tier[each.key].id
}

resource "aws_route" "public" {
  for_each               = local.zones
  route_table_id         = aws_route_table.tier["public-${each.key}"].id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.public.id
}

resource "aws_route" "tasks" {
  for_each               = local.zones
  route_table_id         = aws_route_table.tier["tasks-${each.key}"].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.tasks[each.key].id
}

resource "aws_vpc_endpoint" "gateway" {
  for_each          = toset(["s3", "dynamodb"])
  vpc_id            = aws_vpc.staging.id
  service_name      = "com.amazonaws.${var.staging.region}.${each.key}"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [for zone in keys(local.zones) : aws_route_table.tier["tasks-${zone}"].id]
}

resource "aws_vpc_endpoint" "interface" {
  for_each            = toset(["ecr.api", "ecr.dkr", "logs", "secretsmanager"])
  vpc_id              = aws_vpc.staging.id
  service_name        = "com.amazonaws.${var.staging.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = [for zone in keys(local.zones) : aws_subnet.tier["tasks-${zone}"].id]
  security_group_ids  = [aws_security_group.service["endpoints"].id]
  private_dns_enabled = true
}
