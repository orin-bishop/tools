provider "aws" {
  region = "us-east-1"
}

provider "aws" {
  alias  = "west"
  region = "us-west-2"
}

# not listed in required_providers anywhere in this directory
provider "random" {}
provider "null" {}
