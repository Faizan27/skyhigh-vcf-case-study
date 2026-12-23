# SKYHIGH VCF 9 self-service IaaS – sample code

Sample code for the SKYHIGH case study: one governed pipeline that turns a
catalog request into a hardened Linux or Windows VM on VMware Cloud Foundation 9.

This is a design sample. The Python logic is unit tested (`pytest`, 27
tests). The Terraform and Ansible are written against the public provider and
module docs but have **not** been run against a real VCF 9 environment. Check
resource arguments, stat keys and CIS role variables against your versions
before use.

## How it maps to the brief

| Brief item | Where |
| --- | --- |
| API workflow: vCenter, storage policy | `terraform/modules/vm/main.tf`, sequence below |
| API workflow: NSX segment / security group | `terraform/modules/vm/nsx.tf`, `terraform/modules/nsx-zone/` |
| API workflow: configuration management | `ansible/` |
| Input-to-variable translation | `catalog/input-mapping.yaml`, `pipeline/skyhigh/translate.py` |
| Validation gate (AD / zone write) | `pipeline/skyhigh/gate.py` |
| Idempotency and partial failure | `pipeline/skyhigh/saga.py`, `pipeline/skyhigh/reaper.py`, `tests/test_saga.py` |
| Audit hook (SIEM fields) | `schemas/audit-event.schema.json`, `schemas/examples/`, `pipeline/skyhigh/audit.py` |
| Telemetry from VCF Operations | `telemetry/vcf_ops_metrics.py` |
| SLO: Time to Provision | `pipeline/skyhigh/slo.py`, `pipeline/skyhigh/cli_report.py` |
| The pipeline itself | `.github/workflows/provision.yml` (build), `.github/workflows/pr.yml` (checks) |

## API call sequence for one VM

vCenter calls use the vSphere Automation REST API. NSX calls use the NSX Policy API.

| # | System | Call | Purpose |
| --- | --- | --- | --- |
| 1 | vCenter | `POST /api/session` | Session token (header `vmware-api-session-id`) |
| 2 | vCenter | `GET /api/vcenter/cluster?names=wld02-cl01` | Placement target |
| 3 | vCenter | `GET /api/vcenter/folder?names=prod&type=VIRTUAL_MACHINE` | Folder |
| 4 | vCenter | `GET /api/vcenter/storage/policies` | ID of `vsan-esa-raid1-ftt1` |
| 5 | vCenter | `POST /api/content/library/item?action=find` | Golden template item ID |
| 6 | vCenter | `GET /api/vcenter/network?names=seg-pci-cde` | The NSX segment as a vCenter network |
| 7 | vCenter | `POST /api/vcenter/vm-template/library-items/{item}?action=deploy` | Deploy with placement, `vm_home_storage` and `disk_storage` storage policy, `hardware_customization` (NIC network, CPU, memory), `guest_customization` spec |
| 8 | vCenter | DRS rule via vSphere Web Services (`ReconfigureComputeResource_Task`, anti-affinity rule spec) | HA pairs on different hosts. The Terraform provider does this for you |
| 9 | vCenter | `POST /api/cis/tagging/tag-association/{tag_id}?action=attach` | Cost centre, owner, backup tags |
| 10 | vCenter | `GET /api/vcenter/vm/{vm}` and `GET /api/vcenter/vm/{vm}/guest/identity` | Instance UUID for NSX; IP once VMware Tools reports it |
| 11 | NSX | `POST /policy/api/v1/infra/realized-state/virtual-machines/{external-id}/tags` | Tags `zone`, `env`, `app`, `request`, `state=provisioning` |
| 12 | NSX | `GET /policy/api/v1/infra/domains/default/groups/grp-quarantine-pci/members/virtual-machines` | Optional verification (not implemented in `steps.py`): confirm the VM is quarantined |
| 13 | Ansible | SSH (Linux) or WinRM HTTPS (Windows) | Patching registration, AD join, CIS hardening, SIEM log forwarding, health checks |
| 14 | NSX | Same tag call with `state=active` | VM leaves quarantine, joins `grp-zone-pci` |
| 15 | NSX | `GET .../groups/grp-zone-pci/members/virtual-machines` | Optional verification (not implemented in `steps.py`): confirm zone membership |

Zone segments and groups are created once by the platform team
(`modules/nsx-zone`). When an app needs its own segment, the pipeline adds:
`PATCH /policy/api/v1/infra/segments/{segment-id}` (subnets, `connectivity_path`
to the Tier-1 gateway) and `PATCH /policy/api/v1/infra/domains/default/groups/{group-id}`.
With VCF 9 VPCs, the subnet call is
`PATCH /policy/api/v1/orgs/default/projects/{project}/vpcs/{vpc}/subnets/{subnet}`.

## Partial failure in one paragraph

The VM is created with `state=provisioning`, which puts it in a quarantine
group whose firewall rule drops everything except the automation runners. If
the NSX tag call fails, the pipeline retries it (tag updates replace the whole
list, so retries are safe). If it keeps failing, the saga runs the failed
step's own undo and then undoes earlier steps in reverse: `terraform destroy`
on the request's own state. Every action and undo is audited. If an undo
fails, the run is marked failed with the residual resources listed, and the
reaper keeps cleaning up from the tags. `tests/test_saga.py` covers these cases.

## Run the tests

```
python3 -m pytest -q tests/
```

Needs `pytest`, `jsonschema` and `pyyaml`. `ldap3` is only needed for real AD lookups.

## The pipeline on GitHub Actions

- **`.github/workflows/pr.yml`** runs on every pull request, on GitHub-hosted runners with no secrets: Terraform format and validate, `ansible-lint`, the unit tests, and a check that every request file passes the catalog rules.
- **`.github/workflows/provision.yml`** builds the VM. It starts from a VCF Automation `repository_dispatch` event, a merge to `main` that adds a request file, or a manual `workflow_dispatch`. It runs on self-hosted runners on the management network, gets short-lived secrets from Vault with the job's OIDC token, uses a GitHub environment per SKYHIGH environment (so prod can require a reviewer), and a `concurrency` group so one request never runs twice at once.

VCF Automation starts a run with:

```
POST https://api.github.com/repos/<org>/<repo>/dispatches
Authorization: Bearer <GitHub App installation token>
{"event_type": "vm-request", "client_payload": {"request_id": "REQ-004211"}}
```
