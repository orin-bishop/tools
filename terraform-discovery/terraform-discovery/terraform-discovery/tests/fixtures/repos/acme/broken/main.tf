module "half_written" {
  source = "git::https://github.com/acme/terraform-modules.git//aws/s3?ref=v7.7.7"
  # missing closing brace on purpose: the parser fails, the ref= text scan must still find it
