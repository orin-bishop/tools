# This file is maintained automatically by "terraform init".
provider "registry.terraform.io/hashicorp/aws" {
  version     = "5.31.0"
  constraints = "~> 5.0"
  hashes = [
    "h1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa=",
    "zh:0000000000000000000000000000000000000000000000000000000000000000",
  ]
}

provider "registry.terraform.io/newrelic/newrelic" {
  version     = "3.27.1"
  constraints = "3.27.1"
  hashes = [
    "h1:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb=",
  ]
}

# pulled in by a module, not declared at the root
provider "registry.terraform.io/hashicorp/time" {
  version = "0.9.1"
}
