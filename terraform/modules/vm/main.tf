# vCenter side: look up placement, then clone from the content library.
#
# API calls behind these resources (vSphere Automation REST API):
#   POST /api/session                                       get a session token
#   GET  /api/vcenter/cluster?names=<cluster>               placement
#   GET  /api/vcenter/storage/policies                      storage policy ID
#   POST /api/vcenter/vm-template/library-items/{id}?action=deploy
#        body: placement, vm_home_storage.storage_policy, disk_storage.storage_policy,
#              guest_customization.name, hardware_customization.nics, powered_on
#   POST /api/cis/tagging/tag-association/{tag_id}?action=attach   vSphere tags

data "vsphere_datacenter" "dc" {
  name = var.datacenter
}

data "vsphere_compute_cluster" "cluster" {
  name          = var.cluster
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_datastore" "vsan" {
  name          = "${var.cluster}-vsan"
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_storage_policy" "tier" {
  name = var.storage_policy
}

# An NSX segment shows up in vCenter as a network the VM NIC can use.
data "vsphere_network" "segment" {
  name          = var.nsx_segment
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_content_library" "golden" {
  name = var.content_library
}

data "vsphere_content_library_item" "template" {
  name       = var.template_item
  type       = "vm-template"
  library_id = data.vsphere_content_library.golden.id
}

data "vsphere_tag_category" "category" {
  for_each = var.vsphere_tags
  name     = each.key
}

data "vsphere_tag" "tag" {
  for_each    = var.vsphere_tags
  name        = each.value
  category_id = data.vsphere_tag_category.category[each.key].id
}

resource "vsphere_virtual_machine" "vm" {
  for_each = toset(var.vm_names)

  name              = each.key
  folder            = var.folder
  resource_pool_id  = data.vsphere_compute_cluster.cluster.resource_pool_id
  datastore_id      = data.vsphere_datastore.vsan.id
  storage_policy_id = data.vsphere_storage_policy.tier.id   # VM home
  num_cpus          = var.vcpu
  memory            = var.memory_mb
  tags              = [for t in data.vsphere_tag.tag : t.id]

  network_interface {
    network_id   = data.vsphere_network.segment.id
    adapter_type = "vmxnet3"
  }

  disk {
    label             = "os"
    size              = 80
    unit_number       = 0
    storage_policy_id = data.vsphere_storage_policy.tier.id
  }

  dynamic "disk" {
    for_each = var.data_disk_gb > 0 ? [1] : []
    content {
      label             = "data"
      size              = var.data_disk_gb
      unit_number       = 1
      storage_policy_id = data.vsphere_storage_policy.tier.id
    }
  }

  clone {
    template_uuid = data.vsphere_content_library_item.template.id
    # Hostname and network come from the vCenter customization spec, so
    # Linux and Windows share one code path here.
    customization_spec {
      id = data.vsphere_guest_os_customization.spec.id
    }
  }

  extra_config = {
    "guestinfo.skyhigh.request_id"    = var.request_id
    "guestinfo.skyhigh.backup_policy" = var.backup_policy
  }

  lifecycle {
    # Day-2 changes go through a new request, not drift on this resource.
    ignore_changes = [clone]
  }
}

data "vsphere_guest_os_customization" "spec" {
  name = var.customization_spec
}

# High availability = two VMs that DRS must keep on different ESX hosts.
resource "vsphere_compute_cluster_vm_anti_affinity_rule" "ha" {
  count               = var.anti_affinity ? 1 : 0
  name                = "aa-${var.request_id}"
  compute_cluster_id  = data.vsphere_compute_cluster.cluster.id
  virtual_machine_ids = [for vm in vsphere_virtual_machine.vm : vm.id]
}

# vSphere HA restart order: prod and HA pairs come back first after a host failure.
resource "vsphere_ha_vm_override" "priority" {
  for_each               = vsphere_virtual_machine.vm
  compute_cluster_id     = data.vsphere_compute_cluster.cluster.id
  virtual_machine_id     = each.value.id
  ha_vm_restart_priority = var.ha_restart_priority
}
