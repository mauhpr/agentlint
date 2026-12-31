"""One local, network-restricted Python process per set of trusted extension rules.

The process lives only as long as its rules. Extension code runs after isolation,
including imports and factories. Only JSON data crosses the process boundary.
"""

from __future__ import annotations

import json
import logging
import os
import selectors
import subprocess
import sys
import threading
import time
import weakref
from contextlib import contextmanager
from dataclasses import asdict, fields

from agentlint import offline
from agentlint.core.analysis import AnalysisDiagnostic, Certainty, PythonProject, VerifiedFact
from agentlint.core.models import FileMove, HookEvent, Rule, RuleContext, Severity, Violation

_INTERNAL = {"analysis", "ci_scan", "ci_snapshot_bytes", "ci_project_commands", "scoped_run"}
_CONTEXT_KEYS = tuple(f.name for f in fields(RuleContext) if f.name not in _INTERNAL)
_TIMEOUT = 10


def _context_data(context: RuleContext) -> dict:
    data = {key: getattr(context, key) for key in _CONTEXT_KEYS}
    data["session_state"] = {k: v for k, v in context.session_state.items() if k != "file_cache"}
    data["event"] = context.event.value
    data["snapshot"] = context.analysis.snapshot
    if context.file_move:
        data["file_move"] = asdict(context.file_move)
    return data


def _observations(rule, records):
    """Return this rule's conclusions without serializing the file or its syntax trees."""
    rows = []
    for record in records:
        row = asdict(record)
        if row.pop("rule_id") != rule.id:
            raise ValueError("Unexpected analysis owner")
        row.pop("certainty")  # derived from the observation type
        rows.append(row)
    return rows


def _evaluate(rule: Rule, data: dict) -> dict:
    data["event"] = HookEvent(data["event"])
    if move := data["file_move"]:
        if isinstance(move.get("snapshot_counts"), list):
            move["snapshot_counts"] = tuple(move["snapshot_counts"])
        data["file_move"] = FileMove(**move)
    for key in ("diff_counts", "edit_counts"):
        if isinstance(data[key], list):
            data[key] = tuple(data[key])
    snapshot = data.pop("snapshot")
    ctx = RuleContext(**data)
    analysis = ctx.analysis
    analysis.snapshot = snapshot
    findings = [dict(v.to_dict(), comparison_key=v.comparison_key) for v in rule.evaluate(ctx)]
    if not isinstance(ctx.session_state, dict):
        raise TypeError("Invalid custom rule session state")
    ctx.session_state.pop("file_cache", None)
    return {
        "findings": findings,
        "state": ctx.session_state,
        "diagnostics": _observations(rule, analysis.diagnostics),
        "verified": _observations(rule, analysis.verified),
        "checked": rule.id in analysis.checked_rules,
        "skipped": analysis.skipped_rules.get(rule.id),
    }


def _description(rule: Rule) -> dict:
    if not isinstance(rule.tool_names, (tuple, list)) or not all(
        isinstance(name, str) and name.strip() for name in rule.tool_names
    ):
        raise ValueError("Expected a sequence of nonempty tool names")
    return {
        "id": rule.id,
        "pack": rule.pack,
        "description": rule.description,
        "severity": rule.severity.value,
        "events": [e.value for e in HookEvent if rule.matches_event(e)],
        "locked": bool(getattr(rule, "locked", False)),
        "tool_names": rule.tool_names,
        "compare_snapshots": rule.compare_snapshots,
    }


def _serve(reader, writer) -> None:
    from agentlint.packs import _custom_rules, _installed_rules

    source = json.loads(reader.readline())
    failures = []
    rules = (
        _custom_rules(source, failures)
        if isinstance(source, str)
        else _installed_rules(failures, source)
    )
    writer.write(json.dumps(([_description(rule) for rule in rules], failures)).encode() + b"\n")
    writer.flush()
    related = {}
    for line in reader:
        index, data = json.loads(line)
        try:
            if data["related_files"] is not None:
                related = data["related_files"]
            data["related_files"] = related.copy()
            result = json.dumps(_evaluate(rules[index], data), allow_nan=False)
        except Exception as exc:
            result = json.dumps({"error": type(exc).__name__})
        writer.write(result.encode() + b"\n")
        writer.flush()


def _worker() -> None:
    # Extension prints and subprocesses must never share the response channel.
    with os.fdopen(os.dup(0), "rb") as reader, os.fdopen(os.dup(1), "wb") as writer:
        with open(os.devnull, "r+b") as devnull:
            os.dup2(devnull.fileno(), 0)
            os.dup2(devnull.fileno(), 1)
        _serve(reader, writer)


def _close(process):
    with process:
        offline.stop_group(process)


class ExtensionBudget:
    """Share up to three seconds of worker time on a live hook.

    A local checker may run between worker calls. Count it only against
    the absolute host deadline, leaving the worker's unused time intact.
    """

    def __init__(self, deadline: float | None = None):
        self.deadline = deadline
        self.remaining = 3.0

    @contextmanager
    def window(self):
        start = time.perf_counter()
        if self.deadline is None:
            yield start + _TIMEOUT
            return
        if self.remaining <= 0 or start >= self.deadline:
            raise offline.OfflineUnavailable("Offline rule process unavailable (TimeoutError)")
        try:
            yield min(self.deadline, start + self.remaining)
        finally:
            self.remaining -= time.perf_counter() - start


class _Host:
    def __init__(self, budget: ExtensionBudget, end: float):
        self.budget = budget
        self.related = {}
        self.lock = threading.Lock()
        try:
            no_user = sys.flags.no_user_site or os.environ.get("PYTHONNOUSERSITE")
            flags = ["-I"] if no_user else ["-E", "-P"]
            self.proc = offline.popen_offline(
                [sys.executable, *flags, "-m", __name__],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                deadline=end,
            )
        except subprocess.TimeoutExpired as exc:
            raise offline.OfflineUnavailable(
                "Offline rule process unavailable (TimeoutError)"
            ) from exc
        self.close = weakref.finalize(self, _close, self.proc)
        os.set_blocking(self.proc.stdin.fileno(), False)

    def evaluate(self, index, context):
        with self.lock, self.budget.window() as end:
            data = _context_data(context)
            # Multi-file patches share the same related snapshots. Compare
            # contents too, because callers can edit a mapping in place.
            if data["related_files"] == self.related:
                data["related_files"] = None
            response = self.request([index, data], end)
            if data["related_files"] is not None:
                self.related = dict(data["related_files"])
            return response

    def request(self, value, end):
        # A wedged extension must not strand a hook. Bound both writes and reads
        # since a request can contain a full file and exceed pipe capacity.
        try:
            request = memoryview(json.dumps(value, allow_nan=False).encode() + b"\n")
        except (TypeError, ValueError, RecursionError) as exc:
            raise offline.OfflineUnavailable(
                "Custom rules need JSON-compatible configuration, inputs and session data"
            ) from exc
        reply = bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(self.proc.stdin, selectors.EVENT_WRITE)
                while True:
                    left = end - time.perf_counter()
                    if left <= 0 or not selector.select(left):
                        raise TimeoutError
                    if request:
                        try:
                            request = request[os.write(self.proc.stdin.fileno(), request) :]
                        except BlockingIOError:
                            continue
                        if not request:
                            selector.unregister(self.proc.stdin)
                            selector.register(self.proc.stdout, selectors.EVENT_READ)
                    else:
                        chunk = os.read(self.proc.stdout.fileno(), 65536)
                        if not chunk:
                            raise EOFError
                        reply.extend(chunk)
                        if reply.endswith(b"\n"):
                            return json.loads(reply)
        except (OSError, ValueError, EOFError, RecursionError) as exc:
            self.close()
            raise offline.OfflineUnavailable(
                f"Offline rule process unavailable ({type(exc).__name__})"
            ) from exc


class _Extension(Rule):
    def __init__(self, host, index, info):
        self.host = host
        self.index = index
        self.id = info["id"]
        self.pack = info["pack"]
        self.description = info["description"]
        self.severity = Severity(info["severity"])
        self.events = [HookEvent(event) for event in info["events"]]
        self.locked = info["locked"]
        self.tool_names = tuple(info["tool_names"])
        self.compare_snapshots = info["compare_snapshots"]

    def evaluate(self, context):
        response = self.host.evaluate(self.index, context)
        if "error" in response:
            raise offline.OfflineUnavailable(f"Custom rule failed ({response['error']})")
        issues = []
        for row in response["findings"]:
            row["severity"] = Severity(row["severity"])
            row["certainty"] = Certainty(row["certainty"])
            issues.append(Violation(**row))
        analysis = context.analysis
        for record in response["diagnostics"]:
            if project := record.get("python_project"):
                record["python_project"] = PythonProject(**project)
            diagnostic = AnalysisDiagnostic(self.id, **record)
            if diagnostic not in analysis.diagnostics:
                analysis.diagnostics.append(diagnostic)
        for record in response["verified"]:
            fact = VerifiedFact(self.id, **record)
            if fact not in analysis.verified:
                analysis.verified.append(fact)
        if response["checked"]:
            analysis.checked_rules.add(self.id)
        if response["skipped"] is not None:
            analysis.skipped_rules[self.id] = response["skipped"]
        state = response["state"]
        if "file_cache" in context.session_state:
            state["file_cache"] = context.session_state["file_cache"]
        if context.session_state != state:
            context.session_state.clear()
            context.session_state.update(state)
        return issues


def load_extensions(
    source: str | list[list[str]], *, budget: ExtensionBudget | None = None, strict: bool = True
) -> list[Rule]:
    budget = budget or ExtensionBudget()
    with budget.window() as end:
        host = _Host(budget, end)
        descriptions, failures = host.request(source, end)
    if failures:
        message = "Cannot load custom rule " + ", ".join(failures[:3])
        if strict:
            host.close()
            raise offline.OfflineUnavailable(message)
        logging.getLogger("agentlint").warning(message)
    return [_Extension(host, index, row) for index, row in enumerate(descriptions)]


if __name__ == "__main__":
    offline._check_boundary()
    _worker()
