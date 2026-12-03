module "rds_from_stack" {
  source = "../../../../modules/thing"
}

module "alerts" {
  source = "git::https://github.com/acme/terraform-modules.git//new_relic/alerts/rds_alerts?ref=v1.3.0"
}
