"""Audit hook: one JSON event per pipeline milestone, sent to the SIEM.

Every run emits at least two events: provision.started and exactly one of
provision.succeeded / provision.failed / provision.rolled_back / gate.denied.
Each step also emits step.completed or step.failed. The schema is in
schemas/audit-event.schema.json and is checked in CI.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import urllib.request
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = "1.2"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_of(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def build_event(event_type: str, outcome: str, ctx: dict, **sections) -> dict:
    """ctx carries the run-wide fields; sections add step/gate/target detail."""
    severity = {"success": "info", "failure": "high", "denied": "medium",
                "rolled_back": "high", "unknown": "low"}[outcome]
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "timestamp": now_iso(),
        "event_type": event_type,
        "outcome": outcome,
        "severity": severity,
        "correlation": {
            "request_id": ctx["request_id"],
            "run_id": ctx["run_id"],
            "pipeline_id": ctx.get("pipeline_id"),
            "job_url": ctx.get("job_url"),
        },
        "actor": {
            "requester_upn": ctx["requester_upn"],
            "approver_upn": ctx.get("approver_upn"),
            "service_account": ctx.get("service_account", "svc-iaas-pipeline"),
            "source": ctx.get("source", "catalog"),
        },
        "change": {
            "git_commit_sha": ctx.get("git_commit_sha"),
            "module_version": ctx.get("module_version"),
            "inputs_sha256": ctx.get("inputs_sha256"),
            "plan_sha256": ctx.get("plan_sha256"),
        },
        "target": {
            "environment": ctx["environment"],
            "security_zone": ctx["security_zone"],
            "cost_centre": ctx.get("cost_centre"),
            "vm_names": ctx.get("vm_names", []),
            "vm_moids": ctx.get("vm_moids", []),
            "vm_instance_uuids": ctx.get("vm_instance_uuids", []),
            "ip_addresses": ctx.get("ip_addresses", []),
            "nsx_segment_path": ctx.get("nsx_segment_path"),
            "nsx_tags": ctx.get("nsx_tags", {}),
        },
        "host": {"runner": socket.gethostname()},
    }
    event.update({k: v for k, v in sections.items() if v is not None})
    return event


class SiemSink:
    """Posts events to a SIEM HTTP collector (Splunk HEC style).

    send() never raises: a SIEM outage must not stop a provisioning run halfway,
    because that would skip the rollback. Every event is also written to a local
    journal (audit-log/), which the report stage reads for timings. Events the
    SIEM didn't accept go to audit-spool/; the report stage re-sends them and
    fails if any are still undelivered, because an unaudited change is an incident.
    """

    def __init__(self, url: str | None = None, token: str | None = None,
                 spool_dir: str = "audit-spool", journal_dir: str = "audit-log"):
        self.url = url or os.environ.get("SIEM_URL")
        self.token = token or os.environ.get("SIEM_TOKEN")
        self.spool_dir, self.journal_dir = spool_dir, journal_dir
        self.sent: list[dict] = []
        self.undelivered = 0

    def _post(self, event: dict) -> bool:
        if not self.url:
            return False
        body = json.dumps({"sourcetype": "skyhigh:iaas:audit", "event": event}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Authorization": f"Splunk {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5):
                return True
        except OSError:
            return False

    def send(self, event: dict) -> None:
        self.sent.append(event)
        self._write(self.journal_dir, event)
        if not self._post(event):
            self._write(self.spool_dir, event)
            self.undelivered += 1

    def replay(self) -> int:
        """Re-send spooled events. Returns how many are still undelivered."""
        if not os.path.isdir(self.spool_dir):
            return 0
        left = 0
        for name in sorted(os.listdir(self.spool_dir)):
            path = os.path.join(self.spool_dir, name)
            with open(path) as f:
                event = json.load(f)
            if self._post(event):
                os.remove(path)
            else:
                left += 1
        return left

    @staticmethod
    def _write(directory: str, event: dict) -> None:
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, f"{event['event_id']}.json"), "w") as f:
            json.dump(event, f)
