terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 4.0"
    }
  }
}

module "inner" {
  source = "git::https://github.com/acme/terraform-modules.git//aws/tags?ref=v2.0.0"
}
