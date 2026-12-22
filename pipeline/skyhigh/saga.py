"""Run provisioning as a saga: every step that changes something has an undo.

Answer to "the VM is created but the NSX security group attachment fails":

1. The VM is born safe. It is tagged state=provisioning, which puts it in the
   NSX quarantine group (firewall: only the automation runners in, only AD,
   DNS and patching out), and it is not in the CMDB or DNS yet. A half-built VM can't serve traffic.
2. The NSX step is retried. Tag updates are idempotent (set the full tag list,
   don't append), so a retry after a timeout can't double-apply anything.
   Only transient errors (timeouts, 429, 5xx) are retried, with backoff.
3. If it still fails, the failed step's own undo runs first (it may have
   half-finished: the VM exists, the tags don't), then completed steps are
   undone in reverse order. Here the VM is destroyed with `terraform destroy`
   on the request's own state, which is safe even if nothing was created.
4. Each undo is itself retried. If an undo fails, the run is marked
   failure (not rolled_back) with the residual resources listed, an incident
   is opened, and the reaper (reaper.py) keeps trying from the tags. Nothing
   is left silently.
5. Re-running the same request is safe: state is keyed by request_id, so
   Terraform converges instead of creating a second VM.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Callable

from .audit import build_event


class TransientError(Exception):
    """Worth retrying: timeout, HTTP 429/502/503/504, lock contention."""


class PermanentError(Exception):
    """Not worth retrying: bad input, 4xx other than 429, policy refusal."""


@dataclass
class Step:
    name: str
    do: Callable[[dict], None]
    undo: Callable[[dict], None] | None = None
    retries: int = 3
    base_delay_s: float = 2.0
    # A step can fail halfway (VM created, NSX tags not set), so by default its
    # own undo runs too. Undo actions must be safe when there's nothing to undo.
    undo_if_failed: bool = True


@dataclass
class RunResult:
    outcome: str                      # success | failure | rolled_back
    failed_step: str | None = None
    error: str | None = None
    completed: list[str] = field(default_factory=list)
    compensated: list[dict] = field(default_factory=list)
    residual: list[str] = field(default_factory=list)
    step_durations_ms: dict[str, int] = field(default_factory=dict)


class Saga:
    def __init__(self, steps: list[Step], ctx: dict, sink, sleep=time.sleep, clock=time.monotonic):
        self.steps, self.ctx, self.sink = steps, ctx, sink
        self.sleep, self.clock = sleep, clock

    def _attempt(self, fn: Callable[[dict], None], step: Step) -> int:
        """Run fn with retries on TransientError. Returns attempts used."""
        for attempt in range(1, step.retries + 2):
            try:
                fn(self.ctx)
                return attempt
            except TransientError:
                if attempt > step.retries:
                    raise
                delay = step.base_delay_s * (2 ** (attempt - 1))
                self.sleep(delay + random.uniform(0, delay / 2))   # jitter
        raise AssertionError("unreachable")

    def run(self) -> RunResult:
        result = RunResult(outcome="success")
        done: list[Step] = []
        for step in self.steps:
            t0 = self.clock()
            try:
                attempts = self._attempt(step.do, step)
            except (TransientError, PermanentError) as exc:
                result.step_durations_ms[step.name] = int((self.clock() - t0) * 1000)
                result.failed_step, result.error = step.name, f"{type(exc).__name__}: {exc}"
                self.sink.send(build_event("step.failed", "failure", self.ctx,
                               step={"name": step.name, "error": result.error}))
                partial = [step] if step.undo_if_failed else []
                self._compensate(done + partial, result)
                return result
            result.step_durations_ms[step.name] = int((self.clock() - t0) * 1000)
            result.completed.append(step.name)
            done.append(step)
            self.sink.send(build_event("step.completed", "success", self.ctx,
                           step={"name": step.name, "attempts": attempts,
                                 "duration_ms": result.step_durations_ms[step.name]}))
        return result

    def _compensate(self, done: list[Step], result: RunResult) -> None:
        result.outcome = "rolled_back"
        for step in reversed(done):
            if step.undo is None:
                continue
            try:
                self._attempt(step.undo, step)
                result.compensated.append({"step": step.name, "status": "undone"})
            except (TransientError, PermanentError) as exc:
                result.compensated.append({"step": step.name, "status": "undo_failed",
                                           "error": str(exc)})
                result.residual.append(step.name)
        if result.residual:
            result.outcome = "failure"   # rollback incomplete: needs a human
