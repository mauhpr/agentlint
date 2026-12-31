"""Validate a data-only handoff from a repository-owned CI selector."""

from __future__ import annotations

import re
from collections import Counter


def _names(names: object, valid: set[str]) -> bool:
    return (
        isinstance(names, list)
        and all(isinstance(p, str) and p in valid for p in names)
        and len(set(names)) == len(names)
    )


def _estimate(value: object) -> dict:
    """Accept only selector-supplied ranges in whole seconds and currency minor units."""
    if (
        not isinstance(value, dict)
        or not value
        or set(value) - {"runner_seconds", "minor_units", "currency"}
    ):
        raise ValueError("Invalid forecast estimate.")
    for key in ("runner_seconds", "minor_units"):
        if key not in value:
            continue
        pair = value[key]
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or any(type(n) is not int for n in pair)
            or not 0 <= pair[0] <= pair[1]
        ):
            raise ValueError(
                "Expected an ordered forecast estimate with nonnegative integer bounds."
            )
    if "minor_units" in value or "currency" in value:
        code = value.get("currency")
        if (
            "minor_units" not in value
            or not isinstance(code, str)
            or not re.fullmatch("[A-Z]{3}", code)
        ):
            raise ValueError("A forecast price needs minor units and a three-letter currency code.")
    return value


def _budget(jobs: list[dict]) -> dict:
    """Partial estimates must never produce a low total. No conversion or billing assumptions."""
    estimates = [j.get("estimate", {}) for j in jobs]
    if not any(estimates):
        return {}
    totals = {}
    for stage in ("draft", "ready"):
        group = [e for j, e in zip(jobs, estimates, strict=True) if stage == "ready" or j["draft"]]
        total = {}
        for key in ("runner_seconds", "minor_units"):
            if not group or not all(key in e for e in group):
                continue
            if key == "minor_units":
                codes = {e["currency"] for e in group}
                if len(codes) != 1:
                    continue
                total["currency"] = codes.pop()
            total[key] = [sum(e[key][i] for e in group) for i in (0, 1)]
        totals[stage] = total
    return {"estimates": totals}


def describe_estimate(value: dict) -> str:
    seconds = value.get("runner_seconds")
    units = value.get("minor_units")
    duration = f"{seconds[0]}–{seconds[1]} runner seconds" if seconds else "runner time unknown"
    price = f"{units[0]}–{units[1]} {value['currency']} minor units" if units else "price unknown"
    return f"selector estimate · {duration} · {price}"


def forecast(data: dict, base: str, tip: str, paths: list[str]) -> dict:
    """Reject stale, ambiguous or malformed input rather than predict a cheap run."""
    if not isinstance(data, dict) or data.get("base") != base or data.get("tip") != tip:
        raise ValueError("The forecast does not match the Git merge base and tip.")
    allowed = set(paths)
    if not _names(data.get("paths"), allowed) or set(data["paths"]) != allowed:
        raise ValueError("The forecast path list differs from this Git comparison.")
    if not _names(data.get("fallback", []), allowed):
        raise ValueError("Invalid forecast fallback paths.")
    items = data.get("jobs")
    if not isinstance(items, list) or not items:
        raise ValueError("Expected a nonempty list of forecast jobs.")
    seen = set()
    jobs = []
    for job in items:
        if (
            not isinstance(job, dict)
            or not isinstance(job.get("name"), str)
            or not job["name"].strip()
            or len(job["name"]) > 200
            or not job["name"].isprintable()
            or not isinstance(job.get("runner"), str)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", job["runner"])
        ):
            raise ValueError("Expected literal forecast job names and runner classes.")
        reason = job.get("reason")
        if (
            job["name"] in seen
            or type(job.get("draft")) is not bool
            or not _names(job.get("paths"), allowed)
            or not isinstance(reason, str)
            or not 0 < len(reason) <= 160
            or not reason.isprintable()
        ):
            raise ValueError(
                "Expected distinct forecast jobs with draft flags, reasons and matching paths."
            )
        seen.add(job["name"])
        jobs.append({key: job[key] for key in ("name", "runner", "draft", "reason", "paths")})
        if "estimate" in job:
            jobs[-1]["estimate"] = _estimate(job["estimate"])
    return dict(
        jobs=jobs,
        **_budget(jobs),
        ready=dict(Counter(j["runner"] for j in jobs)),
        draft=dict(Counter(j["runner"] for j in jobs if j["draft"])),
        fallback=data.get("fallback", []),
    )


def attach_forecast(report: dict, data: dict | list) -> None:
    """A selector can report a single PR or each explicit stack range."""
    if not isinstance(data, list):
        report["forecast"] = forecast(data, report["base"], report["tip"], report["paths"])
        return
    rows = report["review_scope"].get("stack", {}).get("ranges", [])
    if not rows or len(data) != len(rows):
        raise ValueError("Supply one forecast per explicit stack range in order.")
    ready, draft = Counter(), Counter()
    for row, info in zip(rows, data, strict=True):
        paths = sorted(set(row["files"]) | set(row["renames"].values()))
        result = forecast(info, row["base_sha"], row["tip_sha"], paths)
        row["forecast"] = result
        ready.update(result["ready"])
        draft.update(result["draft"])
    jobs = [job for row in rows for job in row["forecast"]["jobs"]]
    report["forecast"] = dict(
        ranges=len(rows), ready=dict(ready), draft=dict(draft), **_budget(jobs)
    )
