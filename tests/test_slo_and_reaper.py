from datetime import datetime, timezone

from skyhigh.reaper import find_zombies, plan_actions
from skyhigh.slo import Request, percentile, slo_report


def test_ttp_excludes_approval_wait():
    r = Request("REQ-1", "2026-12-01T10:00:00Z", "success", vm_ready_at="2026-12-01T11:00:00Z",
                approval_requested_at="2026-12-01T10:01:00Z", approval_granted_at="2026-12-01T10:41:00Z")
    assert r.ttp_minutes() == 20


def test_failed_requests_do_not_count_toward_ttp():
    assert Request("REQ-2", "2026-12-01T10:00:00Z", "rolled_back").ttp_minutes() is None


def test_report_attainment_and_budget():
    reqs = [Request(f"REQ-{i}", "2026-12-01T10:00:00Z", "success",
                    vm_ready_at=f"2026-12-01T10:{m:02d}:00Z")
            for i, m in enumerate([12, 14, 15, 18, 20, 22, 25, 28, 29, 41])]
    reqs.append(Request("REQ-99", "2026-12-01T10:00:00Z", "rolled_back"))
    rep = slo_report(reqs, target_minutes=30, objective=0.9)
    assert rep["successful"] == 10 and rep["within_target"] == 9
    assert rep["attainment"] == 0.9 and rep["slo_met"]
    assert rep["success_rate"] == round(10 / 11, 4)
    assert rep["ttp_p95_min"] == 41


def test_percentile_nearest_rank():
    assert percentile([1, 2, 3, 4], 0.5) == 2
    assert percentile([5], 0.95) == 5


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
VMS = [
    {"moid": "vm-1", "request_id": "REQ-1", "state": "provisioning", "created_at": "2026-12-01T09:00:00Z"},
    {"moid": "vm-2", "request_id": "REQ-2", "state": "provisioning", "created_at": "2026-12-01T11:50:00Z"},
    {"moid": "vm-3", "request_id": "REQ-3", "state": "active", "created_at": "2026-11-01T09:00:00Z"},
    {"moid": "vm-4", "request_id": "REQ-4", "state": "provisioning", "created_at": "2026-11-29T09:00:00Z"},
    {"moid": "vm-5", "request_id": "REQ-5", "state": "provisioning", "created_at": "2026-12-01T08:00:00Z"},
]


def test_reaper_finds_only_stale_provisioning_vms():
    zombies = find_zombies(VMS, active={"REQ-5"}, now=NOW)
    assert [z["moid"] for z in zombies] == ["vm-1", "vm-4"]


def test_reaper_powers_off_first_destroys_later():
    actions = plan_actions(find_zombies(VMS, active=set(), now=NOW), NOW)
    assert ("power_off_and_page", "vm-1") in actions
    assert ("destroy", "vm-4") in actions
