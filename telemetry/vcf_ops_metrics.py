"""Pull three VM metrics from VCF Operations for the app-team dashboards.

  CPU Ready (%)        cpu|readyPct            VM waited for a physical CPU
  Disk latency (ms)    virtualDisk|totalLatency read + write latency the VM sees
  Memory contention (%) mem|host_contentionPct  VM couldn't get the memory it wanted

Stat keys can differ between releases and object types. Confirm them once
with GET /suite-api/api/resources/{id}/statkeys and keep this map in config.

Calls used (VCF Operations REST API):
  POST /suite-api/api/auth/token/acquire            -> {"token": ...}
  GET  /suite-api/api/resources?name=<vm>&resourceKind=VirtualMachine
  POST /suite-api/api/resources/stats/query          resourceId[], statKey[]
Header on every call after login:  Authorization: OpsToken <token>

The output is Prometheus text, scraped by the dashboard stack. Each series is
labelled with the VM's app and request tags, so a team's dashboard can
filter to its own VMs (filtering, not authorization).
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.parse
import urllib.request

METRICS = {
    "cpu|readyPct": ("vm_cpu_ready_percent", "warn above 5%, act above 10%"),
    "virtualDisk|totalLatency": ("vm_disk_latency_ms", "warn above 20 ms"),
    "mem|host_contentionPct": ("vm_memory_contention_percent", "warn above 1%"),
}


class VcfOps:
    def __init__(self, host: str, user: str, password: str, auth_source: str = "skyhigh.local",
                 verify_ca: str | None = None):
        self.base = f"https://{host}/suite-api/api"
        self.ctx = ssl.create_default_context(cafile=verify_ca)
        body = {"username": user, "password": password, "authSource": auth_source}
        self.token = self._call("POST", "/auth/token/acquire", body, auth=False)["token"]

    def _call(self, method: str, path: str, body: dict | None = None, auth: bool = True) -> dict:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = f"OpsToken {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, context=self.ctx, timeout=30) as resp:
            return json.loads(resp.read())

    def vm_resource_id(self, vm_name: str) -> str | None:
        q = urllib.parse.urlencode({"name": vm_name, "resourceKind": "VirtualMachine"})
        found = self._call("GET", f"/resources?{q}").get("resourceList", [])
        return found[0]["identifier"] if found else None

    def latest_stats(self, resource_ids: list[str], minutes: int = 15) -> dict:
        end = int(time.time() * 1000)
        body = {"resourceId": resource_ids, "statKey": list(METRICS),
                "begin": end - minutes * 60_000, "end": end,
                "rollUpType": "AVG", "intervalType": "MINUTES", "intervalQuantifier": 5}
        return self._call("POST", "/resources/stats/query", body)


def to_prometheus(stats: dict, labels_by_id: dict[str, dict]) -> str:
    out = []
    for item in stats.get("values", []):
        labels = labels_by_id.get(item["resourceId"], {})
        label_txt = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
        for stat in item.get("stat-list", {}).get("stat", []):
            key = stat["statKey"]["key"]
            if key in METRICS and stat.get("data"):
                out.append(f"{METRICS[key][0]}{{{label_txt}}} {stat['data'][-1]}")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    ops = VcfOps(os.environ["VCFOPS_HOST"], os.environ["VCFOPS_USER"], os.environ["VCFOPS_PASSWORD"])
    vm = os.environ.get("VM_NAME", "payments-prod-01")
    rid = ops.vm_resource_id(vm)
    if rid:
        print(to_prometheus(ops.latest_stats([rid]), {rid: {"vm": vm}}))
