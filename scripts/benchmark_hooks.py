"""Compare installed AgentLint hooks in interleaved, fresh processes on a synthetic repo.

Only point this at trusted local executables. No packages are installed.
Results use wall-clock milliseconds on this host. See docs/performance.md for the reference gate.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import random
import shutil
import sqlite3
import statistics
import subprocess
import tempfile
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path


def check_observation(database: Path, session: str, invocation: str):
    """One writer per fixture. Verify the last inserted receipt after stopping the timer."""
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT state, payload FROM observations WHERE kind='action' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    expected = {
        "platform": "claude",
        "tool_name": "Bash",
        "session_id": session,
        "tool_use_id": invocation,
        "state": "completed",
        "source_event": "PostToolUse",
    }
    record = json.loads(row[1]) if row else {}
    if not row or row[0] != "completed" or not expected.items() <= record.items():
        raise RuntimeError("Missing or mismatched Claude observation")


def configure(root: Path, binary: Path, wrapper: Path | None, files: int):
    """Create an independent project, user environment and Git history for each installation."""
    binary = binary.absolute()
    root.mkdir()
    home = root / "home"
    home.mkdir()
    repo = root / "repo"
    repo.mkdir()
    (repo / "agentlint.yml").write_text("packs: [universal, quality, react, security]\n")
    env = {
        "PATH": str(binary.parent) + os.pathsep + os.environ["PATH"],
        "HOME": str(home),
        "TMPDIR": str(root),
        "UV_OFFLINE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "AGENTCHUTE_ENABLED": "false",
        **{f"XDG_{k}_HOME": str(home / k) for k in ("CACHE", "CONFIG", "STATE", "DATA")},
    }
    for i in range(files):
        folder = repo / f"group-{i // 50:03d}"
        folder.mkdir(exist_ok=True)
        (folder / f"example{i}.py").write_text(f"value = {i}\n")
    for args in (
        ["init", "-q"],
        ["add", "."],
        [
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "synthetic",
        ],
    ):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, timeout=30)
    version = subprocess.check_output(
        [binary, "--version"], text=True, cwd=repo, env=env, timeout=15
    ).strip()
    if not version.startswith("agentlint "):
        raise ValueError("Expected an AgentLint console script")
    shell = {"tool_name": "Bash", "tool_input": {"command": "git status --short"}}
    write = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(repo / "List.tsx"),
            "content": "function List({rows}) {return rows.length ? rows.map(item) : <p>Empty</p>}",
        },
    }
    blocked = {"tool_name": "Bash", "tool_input": {"command": "cp before.txt after.txt"}}
    cases = {
        "read": (binary, "check", "codex", shell),
        "write": (binary, "check", "claude", write),
        "deny": (binary, "check", "claude", blocked),
        "observe": (binary, "observe", "claude", shell),
    }
    if wrapper:
        if (
            subprocess.check_output(
                [wrapper.absolute(), "--version"], text=True, cwd=repo, env=env, timeout=15
            ).strip()
            != version
        ):
            raise ValueError("The resolver selected a different installation")
        cases["plugin_observe"] = (wrapper.absolute(), "observe", "claude", shell)

    identifiers = itertools.count()
    checked: dict[str, int] = {}

    def sample(name, session):
        executable, action, adapter, tool = cases[name]
        identity = f"synthetic-{name}-{session}"
        policy_env = {
            **env,
            "AGENTLINT_SESSION_ID": identity,
            "AGENTLINT_CACHE_DIR": str(home / identity),
        }
        event = "PreToolUse" if action == "check" else "PostToolUse"
        invocation = f"tool-{next(identifiers)}"
        payload = json.dumps(
            dict(
                tool,
                hook_event_name=event,
                cwd=str(repo),
                session_id=identity,
                tool_use_id=invocation,
            )
        )
        state = (
            home / identity / ("activity.sqlite3" if action == "observe" else f"{identity}.json")
        )
        cmd = [executable, action, "--event", event, "--adapter", adapter, "--project-dir", repo]
        start = time.perf_counter_ns()
        result = subprocess.run(
            cmd, cwd=repo, env=policy_env, input=payload, text=True, capture_output=True, timeout=20
        )
        elapsed = (time.perf_counter_ns() - start) / 1e6
        output = result.stdout + result.stderr
        if result.returncode or result.stderr:
            raise RuntimeError(f"Unexpected status or diagnostic from {name}")
        if not state.is_file():
            raise RuntimeError(f"Missing session update for {name}")
        if action == "observe":
            check_observation(state, identity, invocation)
        else:
            # Fast writes can have identical timestamps. Check the work itself.
            count = json.loads(state.read_text()).get("violation_log", {}).get("total_evaluations")
            if type(count) is not int or count != checked.get(identity, 0) + 1:
                raise RuntimeError(f"Missing session update for {name}")
            checked[identity] = count
        if name == "deny":
            decision = json.loads(result.stdout)["hookSpecificOutput"]
            if decision.get("permissionDecision") != "deny" or "no-bash-file-write" not in output:
                raise RuntimeError("Lost the protected write control")
        elif "deny" in output.lower() or "block" in output.lower():
            raise RuntimeError(f"Unexpected restriction on {name}")
        return elapsed

    return version, cases, sample


def summarize(values: list[float]) -> dict:
    timed = sorted(values)
    return dict(
        median=round(statistics.median(timed), 2),
        p95=round(timed[math.ceil(0.95 * len(timed)) - 1], 2),
        p99=round(timed[math.ceil(0.99 * len(timed)) - 1], 2),
    )


def benchmark(args, root: Path, files: int) -> dict:
    root.mkdir()
    targets = {"candidate": configure(root / "candidate", args.engine, args.plugin, files)}
    if args.baseline:
        targets["baseline"] = configure(
            root / "baseline", args.baseline, args.baseline_plugin, files
        )
    measurements = {}
    report = {"fixture_files": files}
    for label, (version, cases, sample) in targets.items():
        report[label] = {"engine": version, "hooks": {}}
        for name in cases:
            sample(name, "warm")
            for state in ("fresh", "repeated"):
                measurements[label, name, state] = []

    order = list(measurements)
    randomizer = random.Random(112)
    for i in range(args.samples):
        randomizer.shuffle(order)
        for key in order:
            label, name, state = key
            sample = targets[label][2]
            measurements[key].append(sample(name, i if state == "fresh" else "warm"))
    for (label, name, state), values in measurements.items():
        report[label]["hooks"].setdefault(name, {})[state] = summarize(values)
    return report


def regressions(report: dict) -> list[str]:
    """Apply the controlled reference-host p95 budget and a same-host noise margin."""
    issues = []
    for name, modes in report["candidate"]["hooks"].items():
        for state, measured in modes.items():
            baseline = Decimal(str(report["baseline"]["hooks"][name][state]["p95"]))
            ceiling = 200 if "observe" in name else 250
            limit = min(ceiling, max(baseline * Decimal("1.20"), baseline + 20))
            if Decimal(str(measured["p95"])) > limit:
                issues.append(
                    f"{report['fixture_files']} files · {name} · {state} · "
                    f"p95 {measured['p95']:.2f} ms exceeded {limit:.2f} ms"
                )
    return issues


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine", type=Path, default=shutil.which("agentlint"))
    cli.add_argument("--plugin", type=Path, help="Local candidate bin/resolve-and-run.sh")
    cli.add_argument("--baseline", type=Path, help="Local reference agentlint executable")
    cli.add_argument("--baseline-plugin", type=Path, help="Local reference resolver")
    cli.add_argument("--samples", type=int, default=30, help="Samples per case and session type")
    cli.add_argument(
        "--check", action="store_true", help="Enforce the documented reference-host budget"
    )
    args = cli.parse_args()
    if args.samples < 1 or not args.engine:
        cli.error("Supply an installed engine and at least one timed sample.")
    if args.baseline_plugin and not args.baseline:
        cli.error("--baseline-plugin requires --baseline")
    if args.check and (
        args.samples < 30 or not args.baseline or not args.plugin or not args.baseline_plugin
    ):
        cli.error("--check requires both installations, both resolvers and at least 30 samples")
    if args.check:
        try:
            engines = (args.engine, args.baseline)
            resolvers = (args.plugin, args.baseline_plugin)
            if (
                args.engine.samefile(args.baseline)
                or args.plugin.samefile(args.baseline_plugin)
                or any(engine.samefile(resolver) for engine in engines for resolver in resolvers)
            ):
                cli.error("Use distinct engines and separate plugin resolvers for --check.")
        except OSError:
            cli.error("Supply existing engine and resolver paths for --check.")
    with tempfile.TemporaryDirectory(prefix="agentlint-timing-") as temp:
        reports = [benchmark(args, Path(temp) / str(files), files) for files in (1, 1000)]
    issues = [issue for report in reports for issue in regressions(report)] if args.check else None
    print(
        json.dumps(
            dict(unit="ms", samples=args.samples, fixtures=reports, regressions=issues), indent=2
        )
    )
    if issues:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
