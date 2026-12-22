variable "request_id" {
  type        = string
  description = "Catalog request ID; also the Terraform state key."
}

variable "vm_names" {
  type        = list(string)
  description = "One name per instance. Two names when high availability is on."
}

variable "vcpu" {
  type = number
}

variable "memory_mb" {
  type = number
}

variable "data_disk_gb" {
  type    = number
  default = 0
}

variable "template_item" {
  type        = string
  description = "Content library item name of the golden template."
}

variable "content_library" {
  type    = string
  default = "skyhigh-golden-images"
}

variable "guest_family" {
  type = string
  validation {
    condition     = contains(["linux", "windows"], var.guest_family)
    error_message = "guest_family must be linux or windows."
  }
}

variable "customization_spec" {
  type        = string
  description = "vCenter guest customization spec (hostname, network, timezone)."
}

variable "anti_affinity" {
  type    = bool
  default = false
}

variable "ha_restart_priority" {
  type    = string
  default = "medium"
}

variable "storage_policy" {
  type        = string
  description = "vSAN storage policy name, from the performance tier."
}

variable "datacenter" {
  type    = string
  default = "skyhigh-dc1"
}

variable "cluster" {
  type = string
}

variable "folder" {
  type = string
}

variable "backup_policy" {
  type = string
}

variable "nsx_segment" {
  type        = string
  description = "NSX segment display name for the security zone."
}

variable "nsx_tags" {
  type        = map(string)
  description = "NSX tags (scope = key, tag = value). Zone groups match on these."
}

variable "vsphere_tags" {
  type        = map(string)
  description = "vSphere tags (category = key, tag = value) for cost and ownership."
}

variable "lifecycle_state" {
  type        = string
  description = "provisioning while being built (quarantine), active once verified."
  validation {
    condition     = contains(["provisioning", "active"], var.lifecycle_state)
    error_message = "lifecycle_state must be provisioning or active."
  }
}
