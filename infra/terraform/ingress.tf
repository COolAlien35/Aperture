resource "aws_lb" "gateway" {
  name                       = "aperture-staging"
  internal                   = true
  load_balancer_type         = "application"
  subnets                    = [for zone in keys(local.zones) : aws_subnet.tier["data-${zone}"].id]
  security_groups            = [aws_security_group.service["alb"].id]
  idle_timeout               = 160
  drop_invalid_header_fields = true
  depends_on                 = [aws_route_table_association.tier]
}

resource "aws_lb_target_group" "gateway" {
  name_prefix          = "ap-gw-"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.staging.id
  deregistration_delay = 160
  health_check {
    path    = "/health/ready"
    matcher = "200"
  }
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.gateway.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.staging.certificate_arn
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  default_action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      status_code  = "404"
    }
  }
}

resource "aws_lb_listener_rule" "gateway" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  condition {
    host_header {
      values = [var.staging.hostname]
    }
  }
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.gateway.arn
  }
}

resource "aws_route53_record" "gateway" {
  zone_id         = var.staging.hosted_zone_id
  name            = var.staging.hostname
  type            = "A"
  allow_overwrite = false
  alias {
    name                   = aws_lb.gateway.dns_name
    zone_id                = aws_lb.gateway.zone_id
    evaluate_target_health = true
  }
}

resource "aws_cloudfront_vpc_origin" "gateway" {
  vpc_origin_endpoint_config {
    name                   = "aperture-staging-gateway"
    arn                    = aws_lb.gateway.arn
    http_port              = 80
    https_port             = 443
    origin_protocol_policy = "https-only"
    origin_ssl_protocols {
      items    = ["TLSv1.2"]
      quantity = 1
    }
  }
  depends_on = [aws_internet_gateway.public, aws_vpc_security_group_ingress_rule.https, aws_lb_listener_rule.gateway]
}
