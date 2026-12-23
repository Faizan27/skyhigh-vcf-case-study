"""Concrete pipeline steps. Each wraps one tool and classifies its errors.

Terraform state for a request lives at s3://skyhigh-tfstate/iaas/<request_id>.tfstate
(an S3-compatible object store on-prem), so re-runs of the same request
converge and two requests never share state.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from .saga import PermanentError, Step, TransientError

TF_DIR = Path(__file__).resolve().parents[2] / "terraform" / "live" / "request"
ANSIBLE_DIR = Path(__file__).resolve().parents[2] / "ansible"

TRANSIENT = re.compile(
    r"(timeout|timed out|connection reset|503|502|504|429|too many requests|"
    r"state lock|temporarily unavailable|ServiceUnavailable)", re.I)


def _run(cmd: list[str], cwd: Path, env: dict | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if proc.returncode == 0:
        return proc.stdout
    err = (proc.stderr or proc.stdout)[-2000:]
    raise (TransientError if TRANSIENT.search(err) else PermanentError)(err)


def tf(ctx: dict, *args: str) -> str:
    backend = f"-backend-config=key=iaas/{ctx['request_id']}.tfstate"
    _run(["terraform", "init", "-input=false", "-reconfigure", backend], TF_DIR)
    return _run(["terraform", *args], TF_DIR)


def plan(ctx):
    tf(ctx, "plan", "-input=false", "-out=tfplan", "-var=lifecycle_state=provisioning")
    shown = json.loads(tf(ctx, "show", "-json", "tfplan"))
    deletes = [r["address"] for r in shown.get("resource_changes", [])
               if "delete" in r["change"]["actions"]]
    if deletes:
        raise PermanentError(f"plan would delete resources: {deletes}")
    ctx["plan_sha256"] = hashlib.sha256(Path(TF_DIR, "tfplan").read_bytes()).hexdigest()


def apply(ctx):
    # Creates the VM(s) via vCenter and sets NSX tags in one apply.
    # If the NSX tag call fails, the VM is already in state; the retry re-runs
    # apply, which only re-attempts the tags.
    tf(ctx, "apply", "-input=false", "-auto-approve", "-var=lifecycle_state=provisioning")
    out = json.loads(tf(ctx, "output", "-json"))
    ctx["vm_moids"] = out["vm_moids"]["value"]
    ctx["vm_instance_uuids"] = out["vm_instance_uuids"]["value"]
    ctx["ip_addresses"] = out["ip_addresses"]["value"]


def destroy(ctx):
    # lifecycle_state has no default in terraform/live/request, so destroy needs it too
    # (otherwise -input=false fails). The value does not affect what gets destroyed.
    tf(ctx, "destroy", "-input=false", "-auto-approve", "-var=lifecycle_state=provisioning")


def _connection_args(ctx) -> list[str]:
    """How Ansible reaches the guest. Linux: SSH with the runner's key, which the
    golden template trusts. Windows: WinRM over HTTPS on 5986; the local admin
    password set by the Sysprep spec is fetched from Vault by the inventory
    plugin, never passed on the command line."""
    if ctx["guest_family"] == "windows":
        return ["-e", "ansible_connection=winrm", "-e", "ansible_port=5986",
                "-e", "ansible_winrm_scheme=https", "-e", "ansible_winrm_transport=ntlm"]
    return ["-e", "ansible_connection=ssh", "-e", "ansible_user=svc-ansible"]


def configure(ctx):
    inventory = ",".join(ctx["ip_addresses"]) + ","
    _run(["ansible-playbook", "site.yml", "-i", inventory,
          "-e", f"@{TF_DIR / 'ansible-vars.json'}",
          "-e", f"guest_family={ctx['guest_family']}", *_connection_args(ctx)], ANSIBLE_DIR)


def unconfigure(ctx):
    # Remove the computer object from AD and deregister the patch agent,
    # so a destroyed VM doesn't leave a stale AD account behind.
    inventory = ",".join(ctx["ip_addresses"]) + ","
    _run(["ansible-playbook", "decommission.yml", "-i", inventory,
          "-e", f"guest_family={ctx['guest_family']}", *_connection_args(ctx)], ANSIBLE_DIR)


def verify_and_activate(ctx):
    # Health checks ran at the end of the playbook; flip the state tag so the
    # VM leaves quarantine and joins its zone group.
    tf(ctx, "apply", "-input=false", "-auto-approve", "-var=lifecycle_state=active")


def standard_steps() -> list[Step]:
    return [
        Step("plan", plan, None, retries=2),
        Step("apply_vm_and_nsx", apply, destroy, retries=3, base_delay_s=5),
        Step("configure_guest", configure, unconfigure, retries=1, base_delay_s=10),
        Step("verify_and_activate", verify_and_activate, None, retries=2),
    ]
