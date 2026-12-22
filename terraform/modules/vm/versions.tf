terraform {
  required_version = ">= 1.6"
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
