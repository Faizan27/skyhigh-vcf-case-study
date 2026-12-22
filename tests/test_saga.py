"""The brief's scenario: VM created, NSX attachment fails. No zombie allowed."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from skyhigh.saga import PermanentError, Saga, Step, TransientError

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "audit-event.schema.json").read_text())

CTX = {"request_id": "REQ-004211", "run_id": "run-1", "requester_upn": "a.khan@skyhigh.local",
       "environment": "prod", "security_zone": "pci"}


class Sink:
    def __init__(self):
        self.sent = []

    def send(self, e):
        Draft202012Validator(SCHEMA).validate(e)   # every event must match the SIEM schema
        self.sent.append(e)


class FakeVCF:
    """Stands in for vCenter + NSX. Tracks what exists."""

    def __init__(self, nsx_failures, kind=TransientError):
        self.vms, self.nsx_tags = set(), {}
        self.nsx_failures, self.kind, self.nsx_calls = nsx_failures, kind, 0

    def apply(self, ctx):
        self.vms.add("payments-prod-01")              # idempotent: a set, not a list
        self.nsx_calls += 1
        if self.nsx_calls <= self.nsx_failures:
            raise self.kind("NSX 503 Service Unavailable")
        self.nsx_tags["payments-prod-01"] = {"zone": "pci", "state": "provisioning"}

    def destroy(self, ctx):
        self.vms.clear()
        self.nsx_tags.clear()


def steps(vcf, configure_ok=True):
    def configure(ctx):
        if not configure_ok:
            raise PermanentError("ansible: unreachable")
    return [Step("plan", lambda c: None),
            Step("apply_vm_and_nsx", vcf.apply, vcf.destroy, retries=3),
            Step("configure_guest", configure, lambda c: None, retries=0)]


def test_transient_nsx_failure_is_retried_and_succeeds():
    vcf, sink = FakeVCF(nsx_failures=2), Sink()
    result = Saga(steps(vcf), dict(CTX), sink, sleep=lambda s: None).run()
    assert result.outcome == "success"
    assert vcf.vms == {"payments-prod-01"}            # still one VM after three attempts
    assert vcf.nsx_calls == 3


def test_nsx_keeps_failing_vm_is_destroyed():
    """The brief's exact scenario: the VM exists, the NSX attachment never works."""
    vcf, sink = FakeVCF(nsx_failures=99), Sink()
    result = Saga(steps(vcf), dict(CTX), sink, sleep=lambda s: None).run()
    assert result.failed_step == "apply_vm_and_nsx"
    assert vcf.nsx_calls == 4                          # 1 try + 3 retries
    assert result.outcome == "rolled_back"
    assert result.compensated == [{"step": "apply_vm_and_nsx", "status": "undone"}]
    assert vcf.vms == set()                            # the half-built VM is gone


def test_permanent_nsx_error_is_not_retried():
    vcf, sink = FakeVCF(nsx_failures=99, kind=PermanentError), Sink()
    result = Saga(steps(vcf), dict(CTX), sink, sleep=lambda s: None).run()
    assert vcf.nsx_calls == 1
    assert vcf.vms == set()


def test_later_failure_undoes_vm_in_reverse_order():
    vcf, sink = FakeVCF(nsx_failures=0), Sink()
    result = Saga(steps(vcf, configure_ok=False), dict(CTX), sink, sleep=lambda s: None).run()
    assert result.outcome == "rolled_back"
    assert [a["step"] for a in result.compensated] == ["configure_guest", "apply_vm_and_nsx"]
    assert vcf.vms == set()                            # no zombie left behind


def test_failed_undo_is_reported_not_hidden():
    vcf, sink = FakeVCF(nsx_failures=0), Sink()

    def broken_destroy(ctx):
        raise PermanentError("vCenter: VM locked")

    s = steps(vcf, configure_ok=False)
    s[1] = Step("apply_vm_and_nsx", vcf.apply, broken_destroy, retries=0)
    result = Saga(s, dict(CTX), sink, sleep=lambda s: None).run()
    assert result.outcome == "failure"
    assert result.residual == ["apply_vm_and_nsx"]


def test_every_step_is_audited():
    vcf, sink = FakeVCF(nsx_failures=0), Sink()
    Saga(steps(vcf), dict(CTX), sink, sleep=lambda s: None).run()
    assert [e["event_type"] for e in sink.sent] == ["step.completed"] * 3


def test_siem_outage_never_stops_the_run_and_is_replayed(tmp_path):
    from skyhigh.audit import SiemSink
    sink = SiemSink(url=None, spool_dir=str(tmp_path / "spool"), journal_dir=str(tmp_path / "log"))
    vcf = FakeVCF(nsx_failures=0)
    result = Saga(steps(vcf), dict(CTX), sink, sleep=lambda s: None).run()
    assert result.outcome == "success"                 # SIEM down did not abort provisioning
    assert sink.undelivered == 3
    assert len(list((tmp_path / "log").iterdir())) == 3   # journal has every event
    assert sink.replay() == 3                          # still down: report stage would fail
