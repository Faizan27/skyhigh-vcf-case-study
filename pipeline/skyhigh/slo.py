"""Time to Provision (TTP) for IaaS, calculated from pipeline events.

Definition (agree it with the app teams, then never change it quietly):

  TTP = vm_ready_at - submitted_at - approval_wait

  submitted_at   the catalog request timestamp (VCF Automation request record)
  vm_ready_at    when verify_and_activate succeeded: the VM is in its zone
                 group and passed health checks, not merely powered on
  approval_wait  approval_granted_at - approval_requested_at, excluded because
                 the platform doesn't control how long a human takes

Only requests that end in success count toward TTP. Failed and rolled-back
requests count against a separate success-rate SLI, so a fast failure can't
improve the TTP numbers.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class Request:
    request_id: str
    submitted_at: str
    outcome: str
    vm_ready_at: str | None = None
    approval_requested_at: str | None = None
    approval_granted_at: str | None = None

    def ttp_minutes(self) -> float | None:
        if self.outcome != "success" or not self.vm_ready_at:
            return None
        total = (_ts(self.vm_ready_at) - _ts(self.submitted_at)).total_seconds()
        if self.approval_requested_at and self.approval_granted_at:
            total -= (_ts(self.approval_granted_at) - _ts(self.approval_requested_at)).total_seconds()
        return max(total, 0) / 60


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile, no interpolation (easy to explain and audit)."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    rank = max(1, -(-int(p * 100) * len(ordered) // 100))   # ceil(p * n)
    return ordered[rank - 1]


def slo_report(requests: list[Request], target_minutes: float = 30.0,
               objective: float = 0.95) -> dict:
    """Example objective: 95% of successful requests ready within 30 minutes,
    measured over a rolling 28 days. Both numbers are placeholders to agree."""
    ttps = [t for r in requests if (t := r.ttp_minutes()) is not None]
    finished = [r for r in requests if r.outcome in ("success", "failure", "rolled_back")]
    within = sum(1 for t in ttps if t <= target_minutes)
    attainment = within / len(ttps) if ttps else 1.0
    allowed_misses = (1 - objective) * len(ttps)
    return {
        "requests": len(requests),
        "successful": len(ttps),
        "success_rate": round(len(ttps) / len(finished), 4) if finished else None,
        "ttp_p50_min": round(percentile(ttps, 0.50), 1) if ttps else None,
        "ttp_p95_min": round(percentile(ttps, 0.95), 1) if ttps else None,
        "within_target": within,
        "attainment": round(attainment, 4),
        "objective": objective,
        "slo_met": attainment >= objective,
        "error_budget_remaining": round(1 - ((len(ttps) - within) / allowed_misses), 3)
        if allowed_misses else None,
    }
