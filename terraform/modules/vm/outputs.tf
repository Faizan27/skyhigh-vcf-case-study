output "vm_moids" {
  description = "vCenter managed object IDs (vm-1234)."
  value       = [for vm in vsphere_virtual_machine.vm : vm.moid]
}

output "vm_instance_uuids" {
  description = "UUIDs NSX and VCF Operations use to identify the VMs."
  value       = [for vm in vsphere_virtual_machine.vm : vm.id]
}

output "ip_addresses" {
  description = "Primary guest IPs, reported by VMware Tools."
  value       = [for vm in vsphere_virtual_machine.vm : vm.default_ip_address]
}
