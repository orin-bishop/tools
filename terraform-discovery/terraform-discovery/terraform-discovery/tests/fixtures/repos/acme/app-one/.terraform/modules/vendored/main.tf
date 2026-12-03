# Vendored copy created by `terraform init`. Must NOT be counted: it would double-count every module.
module "vendored_dupe" {
  source = "git::https://github.com/acme/terraform-modules.git//aws/vendored?ref=v0.0.1"
}
