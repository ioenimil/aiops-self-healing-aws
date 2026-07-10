# Terraform state backend. Local state for now; swap for an S3 backend
# (bucket + DynamoDB lock table) when remote state is needed.
terraform {
  backend "local" {
    path = "terraform.tfstate"
  }
}
