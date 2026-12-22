# Root module for one catalog request. The pipeline writes
# request.auto.tfvars.json here and sets the state key to the request ID.

terraform {
  required_version = ">= 1.6"

  backend "s3" {
    bucket                      = "skyhigh-tfstate"
    region                      = "us-east-1" # required by the S3 client; on-prem object store
    endpoints                   = { s3 = "https://objects.skyhigh.local" }
    use_path_style              = true
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    use_lockfile                = true
    # key is set at init: -backend-config=key=iaas/<request_id>.tfstate
  }

  required_providers {
    vsphere = {
      source  = "vmware/vsphere"
      version = "~> 2.10"
    }
    nsxt = {
      source  = "vmware/nsxt"
      version = "~> 3.8"
    }
  }
}

# Credentials come from environment variables injected by the pipeline from
# Vault (VSPHERE_USER / VSPHERE_PASSWORD, NSXT_USERNAME / NSXT_PASSWORD).
provider "vsphere" {
  vsphere_server = "vcenter-wld01.skyhigh.local"
}

provider "nsxt" {
  host = "nsx-wld01.skyhigh.local"
}

variable "request_id" { type = string }
variable "vm_names" { type = list(string) }
variable "vcpu" { type = number }
variable "memory_mb" { type = number }
variable "data_disk_gb" { type = number }
variable "template_item" { type = string }
variable "guest_family" { type = string }
variable "customization_spec" { type = string }
variable "anti_affinity" { type = bool }
variable "ha_restart_priority" { type = string }
variable "storage_policy" { type = string }
variable "cluster" { type = string }
variable "folder" { type = string }
variable "backup_policy" { type = string }
variable "nsx_segment" { type = string }
variable "nsx_tags" { type = map(string) }
variable "vsphere_tags" { type = map(string) }
variable "lifecycle_state" { type = string }

module "vm" {
  source = "../../modules/vm"

  request_id          = var.request_id
  vm_names            = var.vm_names
  vcpu                = var.vcpu
  memory_mb           = var.memory_mb
  data_disk_gb        = var.data_disk_gb
  template_item       = var.template_item
  guest_family        = var.guest_family
  customization_spec  = var.customization_spec
  anti_affinity       = var.anti_affinity
  ha_restart_priority = var.ha_restart_priority
  storage_policy      = var.storage_policy
  cluster             = var.cluster
  folder              = var.folder
  backup_policy       = var.backup_policy
  nsx_segment         = var.nsx_segment
  nsx_tags            = var.nsx_tags
  vsphere_tags        = var.vsphere_tags
  lifecycle_state     = var.lifecycle_state
}

output "vm_moids" { value = module.vm.vm_moids }
output "vm_instance_uuids" { value = module.vm.vm_instance_uuids }
output "ip_addresses" { value = module.vm.ip_addresses }
