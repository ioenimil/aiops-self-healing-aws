# AWS provider configuration: named CLI profile, single region (eu-west-1).
provider "aws" {
  region  = var.region
  profile = var.aws_profile

  # Every resource created by this provider inherits these tags (FR-014,
  # research.md R8) — including the devops-guru-<project> scoping tag.
  default_tags {
    tags = local.common_tags
  }
}
