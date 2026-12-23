terraform {
  required_version = "= 1.13.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.21.0"
    }
  }
}

variable "staging" {
  description = "Reviewed staging target. Never pass credentials or secret values."
  type = object({
    account_id            = string
    region                = string
    zones                 = tuple([string, string])
    vpc_cidr              = string
    hostname              = string
    hosted_zone_id        = string
    certificate_arn       = string
    owner                 = string
    expiry                = string
    provider_egress_cidrs = optional(set(string), [])
  })
  nullable = false

  validation {
    condition = alltrue([
      for cidr in var.staging.provider_egress_cidrs :
      can(cidrnetmask(cidr)) && can(regex("/(2[4-9]|3[0-2])$", cidr))
    ])
    error_message = "Provider egress must use reviewed IPv4 CIDRs between /24 and /32."
  }

  validation {
    condition = (
      can(regex("^[0-9]{12}$", var.staging.account_id)) &&
      can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.staging.region)) &&
      length(distinct(var.staging.zones)) == 2 &&
      alltrue([for az in var.staging.zones : can(regex("^${var.staging.region}[a-z]$", az))])
    )
    error_message = "Provide a 12-digit account and two distinct zones in the selected region."
  }

  validation {
    condition     = can(regex("^10\\.([0-9]{1,3})\\.0\\.0/16$", var.staging.vpc_cidr)) && can(cidrnetmask(var.staging.vpc_cidr))
    error_message = "Choose a private 10.x.0.0/16 network."
  }

  validation {
    condition = (
      can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", var.staging.hostname)) &&
      length(var.staging.hostname) <= 253 &&
      can(regex("^Z[A-Z0-9]+$", var.staging.hosted_zone_id)) &&
      can(regex("^arn:aws:acm:${var.staging.region}:${var.staging.account_id}:certificate/[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$", var.staging.certificate_arn))
    )
    error_message = "Provide a DNS name, Route 53 zone ID and ACM certificate in the target account and region."
  }

  validation {
    condition     = length(trimspace(var.staging.owner)) > 0 && can(timecmp(var.staging.expiry, var.staging.expiry))
    error_message = "Set an owner and an RFC 3339 expiry."
  }
}

provider "aws" {
  region              = var.staging.region
  allowed_account_ids = [var.staging.account_id]
  default_tags {
    tags = {
      Project     = "Aperture"
      Environment = "staging"
      Owner       = var.staging.owner
      ExpiryDate  = var.staging.expiry
    }
  }
}

provider "aws" {
  alias               = "edge"
  region              = "us-east-1"
  allowed_account_ids = [var.staging.account_id]
  default_tags {
    tags = {
      Project     = "Aperture"
      Environment = "staging"
      Owner       = var.staging.owner
      ExpiryDate  = var.staging.expiry
    }
  }
}
