variable "devops_guru_tag_key" {
  description = "Tag key that scopes DevOps Guru coverage to this stack (must begin with 'devops-guru-')."
  type        = string

  validation {
    condition     = startswith(var.devops_guru_tag_key, "devops-guru-")
    error_message = "DevOps Guru requires the scoping tag key to begin with 'devops-guru-'."
  }
}

variable "devops_guru_tag_values" {
  description = "Tag values in scope. ['*'] means any value of the tag key."
  type        = list(string)
  default     = ["*"]
}
