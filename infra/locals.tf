locals {
  # DevOps Guru requires the scoping tag key to begin with "devops-guru-"
  # (research.md R8). Applied to every resource via the provider default_tags
  # so the tag-scoped resource collection (T032) covers the whole stack.
  devops_guru_tag_key = "devops-guru-${var.project}"

  common_tags = merge(
    {
      Project                     = var.project
      ManagedBy                   = "terraform"
      (local.devops_guru_tag_key) = var.project
    },
    var.extra_tags,
  )
}
