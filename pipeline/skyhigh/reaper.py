"""Zombie reaper: the safety net behind the saga.

Runs every 15 minutes. Any VM still tagged state=provisioning whose request
has no running pipeline and is older than the grace period is a zombie:
power it off, keep it quarantined, page the platform on-call, and destroy it
after a second grace period unless someone marks it hold=true.

The two inputs are injected so this can be tested without vCenter:
  list_vms()        -> [{"moid", "name", "request_id", "state", "created_at", "hold"}]
  active_requests() -> set of request_ids with a pipeline still running
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def find_zombies(vms: list[dict], active: set[str], now: datetime,
                 grace: timedelta = timedelta(minutes=90)) -> list[dict]:
    zombies = []
    for vm in vms:
        if vm.get("state") != "provisioning" or vm.get("hold"):
            continue
        if vm["request_id"] in active:
            continue
        created = datetime.fromisoformat(vm["created_at"].replace("Z", "+00:00"))
        if now - created > grace:
            zombies.append(vm)
    return zombies


def plan_actions(zombies: list[dict], now: datetime,
                 destroy_after: timedelta = timedelta(hours=24)) -> list[tuple[str, str]]:
    actions = []
    for vm in zombies:
        created = datetime.fromisoformat(vm["created_at"].replace("Z", "+00:00"))
        if now - created > destroy_after:
            actions.append(("destroy", vm["moid"]))
        else:
            actions.append(("power_off_and_page", vm["moid"]))
    return actions


if __name__ == "__main__":   # illustrative wiring only
    now = datetime.now(timezone.utc)
    print(plan_actions(find_zombies([], set(), now), now))
