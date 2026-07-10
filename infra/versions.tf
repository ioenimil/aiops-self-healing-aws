# Pinned Terraform + provider versions (research.md R1, Constitution Principle I).
# All community module versions are pinned at their `source`/`version` call sites
# in the module wrappers; the constraints below are the shared floor/ceiling.
terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    # Used to package the app source into a zip that user-data unpacks on the
    # instance (registry-free app delivery, research.md R3).
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}
