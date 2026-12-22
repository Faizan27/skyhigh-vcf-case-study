"""Turn a validated catalog request into Terraform and Ansible variables.

The mapping lives in catalog/input-mapping.yaml so the platform team can change
what "large" or "gold" means without touching code.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
MAPPING_FILE = ROOT / "catalog" / "input-mapping.yaml"
SCHEMA_FILE = ROOT / "catalog" / "vm-request.schema.json"


class RequestInvalid(ValueError):
    """The request does not match the catalog schema or a platform rule."""


def load_mapping(path: Path = MAPPING_FILE) -> dict:
    return yaml.safe_load(path.read_text())


def validate_request(request: dict) -> None:
    schema = json.loads(SCHEMA_FILE.read_text())
    errors = sorted(Draft202012Validator(schema).iter_errors(request), key=str)
    if errors:
        raise RequestInvalid("; ".join(e.message for e in errors))
    # Platform rules the schema can't express.
    if request["environment"] == "prod" and request.get("backup", "yes") == "no":
        raise RequestInvalid("backup cannot be turned off in prod")
    if request["security_zone"] == "pci" and request["environment"] == "dev":
        raise RequestInvalid("the PCI zone has no dev environment")


def translate(request: dict, mapping: dict | None = None) -> dict:
    """Return the variables for one request. Pure function: same input, same output."""
    validate_request(request)
    m = mapping or load_mapping()
    size = m["size"][request["size"]]
    os_ = m["os"][request["os"]]
    ha = m["high_availability"][request["high_availability"]]
    tier = m["performance_tier"][request["performance_tier"]]
    env = m["environment"][request["environment"]]
    zone = m["security_zone"][request["security_zone"]]
    backup = m["backup"][request.get("backup", "yes")]

    base = f"{request['app_name']}-{request['environment']}"
    names = [f"{base}-{i + 1:02d}" for i in range(ha["instance_count"])]

    return {
        "request_id": request["request_id"],
        "vm_names": names,
        "vcpu": size["vcpu"],
        "memory_mb": size["memory_mb"],
        "data_disk_gb": request["data_disk_gb"],
        "template_item": os_["template_item"],
        "guest_family": os_["guest_family"],
        "customization_spec": os_["customization_spec"],
        "anti_affinity": ha["anti_affinity"],
        "ha_restart_priority": ha["ha_restart_priority"],
        "storage_policy": tier["storage_policy"],
        "cluster": env["cluster"],
        "folder": env["folder"],
        "backup_policy": env["backup_policy"] if backup["backup_tag"] != "backup-none" else "none",
        "nsx_segment": zone["nsx_segment"],
        "nsx_tags": {
            "zone": zone["nsx_zone_tag"],
            "env": request["environment"],
            "app": request["app_name"],
            "request": request["request_id"],
            "state": "provisioning",   # flipped to "active" by the verify step
        },
        "vsphere_tags": {
            "cost-centre": request["cost_centre"],
            "owner": request["requester_upn"],
            "backup": backup["backup_tag"],
        },
        # Ansible-only values, written to a separate vars file.
        "ansible": {
            "config_role": os_["config_role"],
            "hardening_profile": zone["hardening_profile"],
            "app_name": request["app_name"],
            "env": request["environment"],
        },
        "required_ad_group": zone["ad_writer_group"],
    }


def write_tfvars(variables: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    tf = {k: v for k, v in variables.items() if k not in ("ansible", "required_ad_group")}
    path = out_dir / "request.auto.tfvars.json"
    path.write_text(json.dumps(tf, indent=2, sort_keys=True))
    (out_dir / "ansible-vars.json").write_text(json.dumps(variables["ansible"], indent=2))
    return path
