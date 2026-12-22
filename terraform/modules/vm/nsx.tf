# NSX side: tag the VM. Tags are what put it in a security group.
#
# The zone groups are not created per request. They are owned by the platform
# team (modules/nsx-zone) and match on tags, for example:
#   zone=pci AND state=active      -> grp-zone-pci   (PCI firewall rules)
#   state=provisioning             -> grp-quarantine (deny all but automation)
#
# API call behind this resource (NSX Policy API):
#   POST /policy/api/v1/infra/realized-state/virtual-machines/{external-id}/tags
#        body: {"tags": [{"scope": "zone", "tag": "pci"}, ...]}
# The full tag list is sent each time, so a retry can't double-apply tags.

resource "nsxt_policy_vm_tags" "vm" {
  for_each    = vsphere_virtual_machine.vm
  instance_id = each.value.id   # VM UUID, which NSX uses to find the VM

  dynamic "tag" {
    for_each = merge(var.nsx_tags, { state = var.lifecycle_state })
    content {
      scope = tag.key
      tag   = tag.value
    }
  }
}
