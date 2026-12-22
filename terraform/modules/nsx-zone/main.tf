# Owned by the platform team, applied once per zone (not per request).
# Request pipelines only tag VMs; these groups and rules decide what tags mean.
#
# API calls behind these resources (NSX Policy API):
#   PATCH /policy/api/v1/infra/domains/default/groups/{group-id}
#   PATCH /policy/api/v1/infra/domains/default/security-policies/{policy-id}

terraform {
  required_providers {
    nsxt = {
      source  = "vmware/nsxt"
      version = "~> 3.8"
    }
  }
}

variable "zone" {
  type        = string
  description = "Zone tag value, for example pci or general."
}

variable "automation_runner_cidrs" {
  type        = list(string)
  description = "Pipeline runners that may reach quarantined VMs for configuration."
}

variable "platform_service_cidrs" {
  type        = list(string)
  description = "AD domain controllers, DNS, Satellite/WSUS: what a VM must reach to be configured."
}

variable "segment_path" {
  type        = string
  description = "Policy path of the zone's NSX segment, for example /infra/segments/seg-pci-cde."
}

# VMs in this zone that have passed verification.
resource "nsxt_policy_group" "zone_active" {
  display_name = "grp-zone-${var.zone}"
  description  = "Active VMs in the ${var.zone} zone. Membership by tag only."

  criteria {
    condition {
      key         = "Tag"
      member_type = "VirtualMachine"
      operator    = "EQUALS"
      value       = "zone|${var.zone}"
    }
    condition {
      key         = "Tag"
      member_type = "VirtualMachine"
      operator    = "EQUALS"
      value       = "state|active"
    }
  }
}

# Any VM still being built, in any zone.
resource "nsxt_policy_group" "quarantine" {
  display_name = "grp-quarantine-${var.zone}"

  criteria {
    condition {
      key         = "Tag"
      member_type = "VirtualMachine"
      operator    = "EQUALS"
      value       = "state|provisioning"
    }
    condition {
      key         = "Tag"
      member_type = "VirtualMachine"
      operator    = "EQUALS"
      value       = "zone|${var.zone}"
    }
  }
}

resource "nsxt_policy_group" "runners" {
  display_name = "grp-automation-runners"

  criteria {
    ipaddress_expression {
      ip_addresses = var.automation_runner_cidrs
    }
  }
}

resource "nsxt_policy_group" "platform_services" {
  display_name = "grp-platform-services"

  criteria {
    ipaddress_expression {
      ip_addresses = var.platform_service_cidrs
    }
  }
}

# Everything attached to the zone's segment, tagged or not.
resource "nsxt_policy_group" "segment" {
  display_name = "grp-segment-${var.zone}"

  criteria {
    path_expression {
      member_paths = [var.segment_path]
    }
  }
}

# Quarantine: only the automation runners may connect (SSH/WinRM). Everything
# else to or from a provisioning VM is dropped. This is what makes a
# half-built VM harmless if the pipeline dies mid-run.
data "nsxt_policy_service" "ssh" {
  display_name = "SSH"
}

resource "nsxt_policy_service" "winrm_https" {
  display_name = "svc-winrm-https"

  l4_port_set_entry {
    display_name      = "tcp-5986"
    protocol          = "TCP"
    destination_ports = ["5986"]
  }
}

resource "nsxt_policy_security_policy" "quarantine" {
  display_name    = "sp-quarantine-${var.zone}"
  category        = "Emergency"
  sequence_number = 10

  rule {
    display_name       = "runners-to-quarantine"
    source_groups      = [nsxt_policy_group.runners.path]
    destination_groups = [nsxt_policy_group.quarantine.path]
    services           = [data.nsxt_policy_service.ssh.path, nsxt_policy_service.winrm_https.path]
    action             = "ALLOW"
    logged             = true
  }

  # The guest must reach AD, DNS and patching to be configured at all.
  rule {
    display_name       = "quarantine-to-platform-services"
    source_groups      = [nsxt_policy_group.quarantine.path]
    destination_groups = [nsxt_policy_group.platform_services.path]
    action             = "ALLOW"
    logged             = true
  }

  rule {
    display_name       = "quarantine-drop-in"
    destination_groups = [nsxt_policy_group.quarantine.path]
    action             = "DROP"
    logged             = true
  }

  rule {
    display_name  = "quarantine-drop-out"
    source_groups = [nsxt_policy_group.quarantine.path]
    action        = "DROP"
    logged        = true
  }
}

# Last rule for the zone: anything on the segment that no earlier rule allowed
# is dropped. This covers the seconds between the VM booting and its NSX tags
# being set, when it is in no group yet. The app teams' own allow rules for
# grp-zone-<zone> sit in the Application category above this.
resource "nsxt_policy_security_policy" "zone_default_deny" {
  display_name    = "sp-zone-${var.zone}-default-deny"
  category        = "Application"
  sequence_number = 999999

  rule {
    display_name       = "segment-drop-in"
    destination_groups = [nsxt_policy_group.segment.path]
    action             = "DROP"
    logged             = true
  }

  rule {
    display_name  = "segment-drop-out"
    source_groups = [nsxt_policy_group.segment.path]
    action        = "DROP"
    logged        = true
  }
}

output "zone_group_path" {
  value = nsxt_policy_group.zone_active.path
}
