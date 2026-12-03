terraform {
  required_version = ">= 1.5.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    newrelic = { source = "newrelic/newrelic", version = "3.27.1" }
    random   = "~> 3.5"
  }
}

# Registry module, version constraint
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "5.1.0"
  tags    = { Name = "closing}brace", Env = "${var.env}" }
}

# Git module over https, pinned to a tag
module "rds_alerts" {
  source = "git::https://github.com/acme/terraform-modules.git//new_relic/alerts/rds_alerts?ref=v1.4.2"
}

# GitHub shorthand, tracking a branch
module "bucket" {
  source = "github.com/acme/terraform-modules//aws/s3?ref=main"
}

# scp-style ssh, pinned to a commit
module "iam" {
  source = "git@github.com:acme/terraform-modules.git//aws/iam?ref=0123456789abcdef0123456789abcdef01234567"
}

# No ref at all: follows the default branch
module "unpinned" {
  source = "git::https://github.com/acme/terraform-modules.git//aws/sqs"
}

# Credentials accidentally embedded in the URL must never reach the report
module "leaky" {
  source = "git::https://oauth2:SUPERSECRET@github.com/acme/terraform-modules.git//aws/sns?ref=v0.3.0"
}

# Local module
module "thing" {
  source = "./modules/thing"
}

# Source built from a variable: cannot be resolved statically
module "dynamic" {
  source = "${var.module_base}//aws/kms?ref=v9.9.9"
}

# module "retired" {
#   source = "git::https://github.com/acme/terraform-modules.git//aws/old?ref=v0.1.0"
# }

resource "aws_iam_policy" "p" {
  name   = "p"
  policy = <<-EOT
    { "note": "see ?ref=not-a-module in this text", "x": "}" }
  EOT
}
