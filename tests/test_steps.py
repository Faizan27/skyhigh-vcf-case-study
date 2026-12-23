"""Argument-list checks for the Terraform calls in steps.py (unit tests only, no real Terraform)."""
import re
from pathlib import Path

from skyhigh import steps

CTX = {"request_id": "REQ-004211"}


def _capture(monkeypatch, fn):
    calls = []

    def fake_run(cmd, cwd, env=None):
        calls.append(cmd)
        return "{}"

    monkeypatch.setattr(steps, "_run", fake_run)
    try:
        fn(dict(CTX))
    except Exception:
        pass
    return calls


def test_destroy_passes_lifecycle_state(monkeypatch):
    calls = _capture(monkeypatch, steps.destroy)
    destroy_cmds = [c for c in calls if c[1] == "destroy"]
    assert destroy_cmds, "destroy was not invoked"
    assert "-var=lifecycle_state=provisioning" in destroy_cmds[0]
    assert "-auto-approve" in destroy_cmds[0]


def test_every_plan_apply_destroy_call_passes_lifecycle_state():
    src = Path(steps.__file__).read_text()
    calls = re.findall(r'tf\(ctx,\s*"(plan|apply|destroy)"[^)]*\)', src)
    full = re.findall(r'tf\(ctx,\s*"(?:plan|apply|destroy)"[^)]*\)', src)
    assert len(full) >= 4 and calls
    for call in full:
        assert "-var=lifecycle_state=" in call, call
