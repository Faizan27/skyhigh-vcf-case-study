"""Pipeline entry points, one per CI stage.

  python -m skyhigh.cli gate      request.json
  python -m skyhigh.cli provision request.json

Run by .github/workflows/provision.yml; GITHUB_* variables come from the runner.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

from .audit import SiemSink, build_event, now_iso, sha256_of
from .gate import GateDecision, LdapDirectory, check_zone_write
from .saga import Saga
from .steps import TF_DIR, standard_steps
from .translate import RequestInvalid, translate, write_tfvars


def _run_url() -> str | None:
    """Link to this GitHub Actions run, built from the runner's standard variables."""
    server, repo, run = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None


def _ctx(request: dict, variables: dict) -> dict:
    run_id = os.environ.get("GITHUB_RUN_ID")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    return {
        "request_id": request["request_id"],
        # A re-run of the same workflow run gets a new attempt number, so each
        # attempt is its own run in the audit trail.
        "run_id": f"{run_id}-{attempt}" if run_id else str(uuid.uuid4()),
        "pipeline_id": run_id,
        "job_url": _run_url(),
        "git_commit_sha": os.environ.get("GITHUB_SHA"),
        "module_version": os.environ.get("MODULE_VERSION"),
        "source": os.environ.get("REQUEST_SOURCE", "catalog"),
        # Must be the authenticated requester the catalog passes in, never a
        # value the user typed: the catalog sets it from the SSO session.
        "requester_upn": request["requester_upn"],
        "approver_upn": request.get("approver_upn"),
        "environment": request["environment"],
        "security_zone": request["security_zone"],
        "cost_centre": request["cost_centre"],
        "vm_names": variables["vm_names"],
        "nsx_tags": variables["nsx_tags"],
        "nsx_segment_path": f"/infra/segments/{variables['nsx_segment']}",
        "guest_family": variables["guest_family"],
        "inputs_sha256": sha256_of(request),
        "submitted_at": request.get("submitted_at"),
    }


def gate(request: dict, sink: SiemSink) -> int:
    try:
        variables = translate(request)
    except RequestInvalid as exc:
        print(f"request invalid: {exc}", file=sys.stderr)
        return 2
    ctx = _ctx(request, variables)
    try:
        directory = LdapDirectory(os.environ["AD_URL"], os.environ["AD_BIND_DN"],
                                  os.environ["AD_BIND_PASSWORD"], os.environ["AD_BASE_DN"])
        d = check_zone_write(directory, request["requester_upn"], request["security_zone"],
                             variables["required_ad_group"])
    except Exception as exc:   # AD unreachable or bind refused: fail closed, and audit it
        d = GateDecision(False, f"AD lookup failed ({type(exc).__name__}): fail closed",
                         request["requester_upn"], request["security_zone"],
                         variables["required_ad_group"], ["ad_reachable"])
    sink.send(build_event("gate.allowed" if d.allowed else "gate.denied",
                          "success" if d.allowed else "denied", ctx,
                          gate={"allowed": d.allowed, "reason": d.reason,
                                "required_group": d.required_group, "checks": d.checks}))
    if not d.allowed:
        print(f"DENIED: {d.reason}", file=sys.stderr)
        return 3
    write_tfvars(variables, TF_DIR)
    return 0


def provision(request: dict, sink: SiemSink) -> int:
    variables = translate(request)
    ctx = _ctx(request, variables)
    started = now_iso()
    sink.send(build_event("provision.started", "unknown", ctx))
    result = Saga(standard_steps(), ctx, sink).run()
    final = {"success": "provision.succeeded", "rolled_back": "provision.rolled_back",
             "failure": "provision.failed"}[result.outcome]
    sink.send(build_event(final, result.outcome, ctx,
                          timing={"submitted_at": ctx["submitted_at"], "started_at": started,
                                  "finished_at": now_iso(),
                                  "step_durations_ms": result.step_durations_ms},
                          step={"name": result.failed_step, "error": result.error}
                          if result.failed_step else None,
                          compensation={"actions": result.compensated,
                                        "residual_resources": result.residual}
                          if result.compensated or result.residual else None))
    return 0 if result.outcome == "success" else 1


def main(argv: list[str]) -> int:
    stage, path = argv[1], Path(argv[2])
    request = json.loads(path.read_text())
    sink = SiemSink()
    return {"gate": gate, "provision": provision}[stage](request, sink)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
