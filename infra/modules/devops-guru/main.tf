# Amazon DevOps Guru scoped to THIS stack only, via the devops-guru-<project>
# tag applied to every resource by the root default_tags (research.md R8,
# FR-012). Never account-wide (Constitution cost/scoping constraint).
resource "aws_devopsguru_resource_collection" "this" {
  type = "AWS_TAGS"

  tags {
    app_boundary_key = var.devops_guru_tag_key
    tag_values       = var.devops_guru_tag_values
  }
}
