terraform {
  required_providers {
    newrelic = {
      source  = "newrelic/newrelic"
      version = ">= 3.20.0"
    }
  }
}

module "common" {
  source = "../common"
}
