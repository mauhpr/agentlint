"""Exercise hook benchmark correctness in CI. Wall-clock limits run on a reference host."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def benchmark():
    script = Path(__file__).resolve().parents[1] / "scripts" / "benchmark_hooks.py"
    spec = importlib.util.spec_from_file_location("benchmark_hooks", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_percentiles_are_nearest_rank_and_sensitive_to_long_tails(benchmark):
    assert benchmark.summarize([0.1234]) == {"median": 0.12, "p95": 0.12, "p99": 0.12}
    assert benchmark.summarize(list(range(100, 0, -1))) == {"median": 50.5, "p95": 95, "p99": 99}
    assert benchmark.summarize([1] * 28 + [302, 301])["p95"] == 301


@pytest.mark.parametrize(
    ("name", "baseline", "limit"),
    [
        ("read", 80, 100),  # allow twenty milliseconds of noise
        ("write", 150, 180),  # or a twenty percent difference
        ("write", 100.05, 120.06),  # the exact decimal boundary is inclusive
        ("deny", 270, 250),  # always enforce the total cap
        ("observe", 220, 200),
        ("plugin_observe", 200, 200),
    ],
)
def test_reference_limits_include_every_repo_and_session(benchmark, name, baseline, limit):
    def installation(fresh, repeated):
        return {"hooks": {name: {"fresh": {"p95": fresh}, "repeated": {"p95": repeated}}}}

    report = {
        "fixture_files": 1000,
        "candidate": installation(limit, limit),
        "baseline": installation(baseline, baseline),
    }
    assert not benchmark.regressions(report)
    report["candidate"] = installation(limit + 1, limit + 0.01)
    errors = benchmark.regressions(report)
    assert len(errors) == 2
    assert all("1000 files" in row and name in row for row in errors)
    assert "fresh" in errors[0] and "repeated" in errors[1]


def test_partial_comparison_cannot_certify_a_release(benchmark, monkeypatch, capsys):
    for args, message in (
        (["--check"], "--check requires both installations"),
        (
            ["--check", "--baseline", "absent", "--plugin", "a", "--baseline-plugin", "b"],
            "existing engine and resolver paths",
        ),
        (["--baseline-plugin", "local"], "--baseline-plugin requires --baseline"),
        (["--samples", "0"], "at least one timed sample"),
    ):
        monkeypatch.setattr(sys, "argv", ["benchmark_hooks.py", "--engine", "local", *args])
        with pytest.raises(SystemExit) as exc:
            benchmark.main()
        assert exc.value.code == 2 and message in capsys.readouterr().err


def test_silent_noop_cannot_look_like_a_fast_observation(benchmark, tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    def pretend_success(args, **kwargs):
        return CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(benchmark.subprocess, "run", pretend_success)
    monkeypatch.setattr(benchmark.subprocess, "check_output", lambda *a, **kw: "agentlint 3")
    _, cases, sample = benchmark.configure(tmp_path / "fixture", tmp_path / "engine", None, 1)
    assert set(cases) == {"read", "write", "deny", "observe"}
    for name in cases:
        with pytest.raises(RuntimeError, match="Missing session update"):
            sample(name, "test")


@pytest.mark.parametrize("error", [None, "event", "call", "session", "platform", "status"])
def test_observation_requires_the_actual_completion(benchmark, tmp_path, monkeypatch, error):
    import json
    import os
    from subprocess import CompletedProcess

    from agentlint.activity import observe

    def pretend(args, **kwargs):
        if args[0] != "git":
            raw = json.loads(kwargs["input"])
            monkeypatch.setenv("AGENTLINT_CACHE_DIR", kwargs["env"]["AGENTLINT_CACHE_DIR"])
            if error == "call":
                raw["tool_use_id"] = "other"
            if error == "session":
                raw["session_id"] = "other"
            if error == "status":
                raw["tool_response"] = {"exit_code": 1}
            observe(
                raw,
                event="PreToolUse" if error == "event" else "PostToolUse",
                project_dir=str(kwargs["cwd"]),
                platform="codex" if error == "platform" else "claude",
            )
            # Repeated writes can share an mtime on tmpfs.
            os.utime(Path(kwargs["env"]["AGENTLINT_CACHE_DIR"]) / "activity.sqlite3", (1, 1))
        return CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(benchmark.subprocess, "run", pretend)
    monkeypatch.setattr(benchmark.subprocess, "check_output", lambda *a, **kw: "agentlint 3")
    _, _, sample = benchmark.configure(
        tmp_path / "fixture", tmp_path / "engine", tmp_path / "wrapper", 1
    )
    for method in ("observe", "plugin_observe"):
        if error is None:
            assert sample(method, "warm") > 0
            assert sample(method, "warm") > 0
        else:
            with pytest.raises(RuntimeError, match="observation"):
                sample(method, "warm")


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("engine", "plugin"),
        ("baseline", "baseline-plugin"),
        ("engine", "baseline"),
        ("plugin", "baseline-plugin"),
    ],
)
@pytest.mark.parametrize("alias", ["path", "symlink", "hardlink"])
def test_check_cannot_reuse_a_binary_for_distinct_roles(
    benchmark, tmp_path, monkeypatch, capsys, left, right, alias
):
    paths = {k: tmp_path / k for k in ("engine", "plugin", "baseline", "baseline-plugin")}
    for role, path in paths.items():
        if role != right:
            path.touch()
    if alias == "symlink":
        paths[right].symlink_to(paths[left])
    elif alias == "hardlink":
        paths[right].hardlink_to(paths[left])
    else:
        paths[right] = paths[left]
    args = ["benchmark_hooks.py", "--check", "--samples", "100"]
    for role, path in paths.items():
        args.extend(["--" + role, str(path)])
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(benchmark, "benchmark", lambda *_: pytest.fail("duplicate roles accepted"))
    with pytest.raises(SystemExit) as exc:
        benchmark.main()
    assert exc.value.code == 2 and "distinct" in capsys.readouterr().err


def test_active_timing_requires_new_work_even_when_timestamps_collide(
    benchmark, tmp_path, monkeypatch
):
    import json
    import os
    from subprocess import CompletedProcess

    calls = iter([1, 2, 2])

    def pretend(args, **kwargs):
        if args[0] != "git":
            env = kwargs["env"]
            state = Path(env["AGENTLINT_CACHE_DIR"]) / (env["AGENTLINT_SESSION_ID"] + ".json")
            state.parent.mkdir(exist_ok=True)
            state.write_text(json.dumps({"violation_log": {"total_evaluations": next(calls)}}))
            os.utime(state, (1, 1))
        return CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(benchmark.subprocess, "run", pretend)
    monkeypatch.setattr(benchmark.subprocess, "check_output", lambda *a, **kw: "agentlint 3")
    _, _, sample = benchmark.configure(tmp_path / "fixture", tmp_path / "engine", None, 1)
    assert sample("read", "warm") > 0
    assert sample("read", "warm") > 0
    with pytest.raises(RuntimeError, match="Missing session update"):
        sample("read", "warm")
