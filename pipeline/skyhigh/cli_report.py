"""Report stage: always runs, even after a failure.

1. Re-sends any audit events the SIEM didn't accept during the run (audit-spool/).
   If any still can't be sent, the job fails: an unaudited run is an incident.
2. Pushes the request's Time to Provision to the metrics store, where the
   SLO dashboard reads it (Prometheus Pushgateway shown here).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

from .audit import SiemSink
from .slo import Request


def push_ttp(req: Request, gateway: str) -> None:
    ttp = req.ttp_minutes()
    lines = [f'iaas_request_outcome{{outcome="{req.outcome}"}} 1']
    if ttp is not None:
        lines.append(f"iaas_time_to_provision_minutes {ttp:.2f}")
    body = ("\n".join(lines) + "\n").encode()
    url = f"{gateway}/metrics/job/iaas_pipeline/request_id/{req.request_id}"
    urllib.request.urlopen(urllib.request.Request(url, data=body, method="PUT"), timeout=5)


def main(request_id: str) -> int:
    journal = Path("audit-log")   # every event of this run, delivered or not
    events = [json.loads(p.read_text()) for p in journal.glob("*.json")] if journal.exists() else []
    final = next((e for e in events if e["event_type"].startswith("provision.")
                  and e["event_type"] != "provision.started"), None)
    failed = SiemSink().replay()
    if final and os.environ.get("PUSHGATEWAY_URL"):
        t = final.get("timing", {})
        push_ttp(Request(request_id, t.get("submitted_at") or t.get("started_at"),
                         final["outcome"], t.get("finished_at")), os.environ["PUSHGATEWAY_URL"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
