# Thin wrapper over the pinned community VPC module (research.md R1/R2).
# One VPC, two public subnets across two AZs, public IPs, no NAT (cost: lab).

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.0"

  name = "${var.project}-vpc"
  cidr = var.vpc_cidr

  azs            = var.availability_zones
  public_subnets = [for i, az in var.availability_zones : cidrsubnet(var.vpc_cidr, 8, i)]

  # Public-subnet-only topology: instances get public IPs, no NAT gateway.
  enable_nat_gateway      = false
  map_public_ip_on_launch = true
  enable_dns_hostnames    = true
  enable_dns_support      = true

  public_subnet_tags = {
    Tier = "public"
  }
}
