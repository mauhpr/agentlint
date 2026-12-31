"""End-to-end readiness checks with local Git refs, reports, and linked trees."""

from __future__ import annotations

import json
import subprocess

import pytest
import yaml
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.config import load_config
from agentlint.evidence import write_receipt
from tests.test_project_evidence import hook, invoke
from tests.test_proof import CHECK, POLICY, UNIT, verify
from tests.test_proof import repo as repo


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def commit(repo, rel="api/a.py", value="n=1\n"):
    (repo / rel).write_text(value)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "synthetic")
    return git(repo, "rev-parse", "HEAD")


def impact(repo, *args):
    return json.loads(invoke(repo, "impact", "--json", *args))


def forecast(base, tip, paths):
    return dict(
        base=base,
        tip=tip,
        paths=paths,
        fallback=[],
        jobs=[
            dict(name="check", runner="linux", paths=[], draft=True, reason="Every PR"),
            dict(name="tests", runner="macos", paths=paths, draft=False, reason="Source edits"),
        ],
    )


def test_forecast_on_the_reviewed_revision_and_smallest_command(repo):
    base = git(repo, "rev-parse", "HEAD")
    tip = commit(repo)
    data = forecast(base, tip, ["api/a.py"])
    args = ["impact", "--project-dir", str(repo), "--forecast", "-", "--diff", "HEAD~...HEAD"]

    def run(*flags):
        result = CliRunner().invoke(main, [*args, *flags], input=json.dumps(data))
        assert result.exit_code == 0, (result.output, result.exception)
        return result.output

    summary = json.loads(run("--json"))
    assert summary["base"] == base and summary["tip"] == tip
    assert summary["components"] == ["api"]
    assert summary["forecast"]["ready"] == {"linux": 1, "macos": 1}
    assert summary["forecast"]["draft"] == {"linux": 1}
    assert summary["missing"] == ["recovery"]
    assert summary["next_command"] == CHECK
    assert not summary["requirements"][0]["verified"]
    assert "Source edits" in run() and "api/a.py" in run()
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    assert json.loads(run("--json"))["missing"] == ["recovery"]
    verify(repo)
    verified = json.loads(run("--json"))
    assert not verified["missing"] and verified["requirements"][0]["verified"]
    (repo / "shared/x").write_text("new")
    assert json.loads(run("--json"))["missing"] == ["recovery"]


def test_a_stale_or_invalid_forecast_cannot_be_reported_as_current(repo):
    base = git(repo, "rev-parse", "HEAD")
    tip = commit(repo)
    valid = forecast(base, tip, ["api/a.py"])
    for bad in [
        {"base": tip},
        {"tip": base},
        {"paths": []},
        {"fallback": ["foreign"]},
        {"jobs": []},
        {"jobs": valid["jobs"] * 2},
        {"jobs": [dict(valid["jobs"][0], draft=1)]},
        {"jobs": [dict(valid["jobs"][1], paths=["foreign"])]},
        {"jobs": [dict(valid["jobs"][0], name="x\nsecret")]},
    ]:
        args = [
            "impact",
            "--json",
            "--project-dir",
            str(repo),
            "--forecast",
            "-",
            "--diff",
            "HEAD~...HEAD",
        ]
        result = CliRunner().invoke(main, args, input=json.dumps(valid | bad))
        assert result.exit_code != 0 and "forecast" in result.output.lower(), (bad, result.output)


def test_explicit_stack_against_the_immediate_parent_includes_moves(repo):
    base = git(repo, "rev-parse", "HEAD")
    middle = commit(repo)
    git(repo, "mv", "api/a.py", "docs/other.py")
    tip = commit(repo, "shared/x", "7")
    data = impact(repo, "--diff", f"{base}...HEAD", "--stack-parent", middle)
    assert set(data["paths"]) == {"docs/other.py", "shared/x"}
    stack = data["review_scope"]["stack"]
    assert stack["ranges"][1]["base_sha"] == middle and stack["ranges"][1]["tip_sha"] == tip
    assert stack["ranges"][1]["depends_on"] == [1]
    assert stack["ranges"][1]["requirements"] == ["recovery"]
    last = impact(repo, "--diff", f"{middle}...HEAD")
    assert set(last["paths"]) == {"api/a.py", "docs/other.py", "shared/x"}
    assert "api" in last["components"] and len(last["requirements"]) == 1


def test_local_and_staged_use_the_right_inputs(repo):
    (repo / "api/m.py").write_text("a")
    git(repo, "add", "api/m.py")
    verify(repo)
    assert not impact(repo, "--staged")["missing"]
    (repo / "api/m.py").write_text("b")
    assert not impact(repo, "--staged")["missing"]
    assert impact(repo)["missing"] == ["recovery"]
    verify(repo)
    assert impact(repo, "--staged")["missing"] == ["recovery"]
    assert not impact(repo)["missing"]


def test_human_checks_are_distinct_from_automation(repo):
    config = yaml.safe_load((repo / "agentlint.yml").read_text())
    rule = config["evidence"]["requirements"][0]
    rule.update(critical=True, reviews=["device-es", "device-en"])
    (repo / "agentlint.yml").write_text(yaml.safe_dump(config))
    commit(repo)
    verify(repo)
    args = ["--diff", "HEAD~...HEAD"]
    assert impact(repo, *args)["missing"] == ["recovery"]
    for name in rule["reviews"]:
        path = write_receipt(
            "review", repo=str(repo), command="local", exit_code=0, result="passed"
        )
        path.write_text(json.dumps(json.loads(path.read_text()) | {"check": name}))
    assert impact(repo, *args)["missing"] == []
    (repo / "docs/x").write_text("dirty")
    assert impact(repo, *args)["missing"] == ["recovery"]


@pytest.mark.parametrize(
    "policy",
    [
        "bad",
        [{}],
        [None],
        [{"name": "x", "paths": ["api/*"], "commands": ["other"]}],
        [{"name": "x", "paths": ["api/*"], "reviews": ["bad id"]}],
        [{"name": "x", "paths": ["../*"], "commands": [UNIT]}],
        [{"name": "x", "paths": ["./api/*"], "commands": [UNIT]}],
        [{"name": "x", "paths": ["C:/code/*"], "commands": [UNIT]}],
        [{"name": "x", "paths": ["api/*"], "commands": UNIT}],
        [{"name": "x", "paths": ["api/*"], "critical": "true"}],
        [{"name": "x", "paths": ["api/*"]}],
        POLICY["evidence"]["requirements"] * 2,
    ],
)
def test_invalid_requirement_never_disappears(repo, policy):
    config = yaml.safe_load((repo / "agentlint.yml").read_text())
    config["evidence"]["requirements"] = policy
    (repo / "agentlint.yml").write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="evidence"):
        load_config(str(repo))
    assert "evidence" in invoke(repo, "impact", exit_code=1)


def test_only_overlapping_local_edits_identified(repo):
    target = repo.parent / "another tree"
    git(repo, "worktree", "add", "-q", "--detach", str(target), "HEAD")
    (repo / "api/test.py").write_text("ours")
    (target / "docs/x").write_text("unrelated")
    (target / "api/test.py").write_text("theirs")
    hook(target, path="api/test.py", agent="second")
    assert "overlaps" not in impact(repo)
    rows = impact(repo, "--worktrees", "--session-id", "active")["overlaps"]
    assert len(rows) == 1 and rows[0]["worktree"] == str(target)
    assert rows[0]["paths"] == ["api/test.py"] and rows[0]["agent_id"] == "second"
    assert "theirs" not in str(rows)


def test_review_import_and_retry_prompt(repo):
    from tests.test_history import job, page

    base = git(repo, "rev-parse", "HEAD")
    tip = commit(repo, value="".join(f"x{i}={i}\n" for i in range(610)))
    args = ["--diff", f"{base}...HEAD"]
    ci = repo.parent / "ci.json"
    ci.write_text(invoke(repo, "ci", "--review-scope", "--format", "json", *args))
    jobs = repo.parent / "jobs.json"
    plan = repo.parent / "plan.json"
    plan.write_text(json.dumps(forecast(base, tip, ["api/a.py"])))
    jobs.write_text(
        json.dumps(
            page(
                job(1, "tests", "timed_out", head_sha=tip),
                job(2, "tests", "timed_out", 2, head_sha=tip),
            )
        )
    )
    flags = [*args, "--forecast", str(plan), "--jobs", str(jobs), "--ci-report", str(ci)]
    data = impact(repo, *flags)
    assert data["ci"]["status"] == "passed" and data["history"]["repeated_timeouts"] == 1
    text = invoke(repo, "impact", *flags)
    for part in (
        "Last failure",
        "step unknown",
        "undiagnosed",
        "unsuccessful",
        "Missing jobs",
        "this revision",
    ):
        assert part in text
    assert "review-scope" in invoke(repo, "impact", *args)
    assert "--jobs" in invoke(repo, "impact", "--draft", exit_code=1)
    assert "committed" in invoke(repo, "impact", "--jobs", str(jobs), exit_code=1)
    assert impact(repo, *flags, "--draft", "--diagnosed", "1")["history"]["stage"] == "draft"


def test_multi_agent_ownership_and_unavailable_trees(repo, monkeypatch):
    (repo / "api/test.py").write_text("updated")
    hook(repo, path="api/test.py", agent="first")
    hook(repo, path="api/test.py", agent="second")
    flags = ["--worktrees", "--session-id", "active"]
    rows = impact(repo, *flags)["overlaps"]
    assert {row["agent_id"] for row in rows} == {"first", "second"}
    assert all(row["paths"] == ["api/test.py"] for row in rows)
    assert "Overlap" in invoke(repo, "impact", *flags)
    assert not impact(repo, "--worktrees")["overlaps"]
    assert not impact(repo, *flags[:-1], "alt")["overlaps"]

    def broken(_):
        raise OSError

    monkeypatch.setattr("agentlint.impact._dirty", broken)
    assert impact(repo, *flags)["unavailable_worktrees"] == [str(repo)]
    monkeypatch.setattr("agentlint.proof.worktrees", broken)
    assert not impact(repo, *flags)["worktrees_available"]
    assert "unavailable" in invoke(repo, "impact", *flags)


def test_no_verification_suggestion_on_wrong_checkout(repo):
    earlier = commit(repo)
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK)
    commit(repo, value="newer")
    flags = ["--diff", f"{earlier}~...{earlier}"]
    reviewed = impact(repo, *flags)
    assert not reviewed["checkout_matches"] and reviewed["next_command"] is None
    assert "Checkout differs" in invoke(repo, "impact", *flags)
    check = reviewed["requirements"][0]["checks"][0]
    assert check["reason"] == "other_revision" and check["proof"] is None
    assert check["observation"]["revision"] == earlier
    assert check["observation"]["result"] == "passed"
    assert reviewed["readiness"]["local_evidence"] == "incomplete"
    other = impact(repo, *flags, "--session-id", "elsewhere")
    assert not other["readiness"]["observations"]


def test_ordered_stack_forecasts_use_both_sides_of_a_rename(repo):
    base = git(repo, "rev-parse", "HEAD")
    mid = commit(repo)
    git(repo, "mv", "api/a.py", "docs/copy.py")
    tip = commit(repo, rel="shared/x", value="second")
    plan = repo.parent / "series.json"
    first = forecast(base, mid, ["api/a.py"])
    second = forecast(mid, tip, ["api/a.py", "docs/copy.py", "shared/x"])
    args = ["--diff", base + "...HEAD", "--stack-parent", mid, "--forecast", str(plan)]
    for sequence in ([second, first], [first], [first, dict(second, paths=["shared/x"])]):
        plan.write_text(json.dumps(sequence))
        assert "forecast" in invoke(repo, "impact", *args, exit_code=1).lower()
    plan.write_text(json.dumps([first, second]))
    data = impact(repo, *args)
    assert data["forecast"] == dict(ranges=2, ready=dict(linux=2, macos=2), draft=dict(linux=2))
    assert data["review_scope"]["stack"]["ranges"][1]["depends_on"] == [1]
    text = invoke(repo, "impact", *args)
    assert "2 reviews" in text and "immediate parent" in text
    assert "one PR" in invoke(repo, "impact", *args, "--jobs", str(plan), exit_code=1)


def test_no_silent_incomplete_stack_or_changing_head(repo, monkeypatch):
    import agentlint.impact as module
    import agentlint.review_scope as scope

    first = commit(repo)
    tip = commit(repo, value="two")

    def broken(*a, **kw):
        raise OSError

    monkeypatch.setattr(scope, "changes", broken)
    assert "stack comparison" in invoke(
        repo, "impact", "--diff", "HEAD~2...HEAD", "--stack-parent", first, exit_code=1
    )
    for heads in ([first], [tip, first]):
        monkeypatch.setattr(module, "git_head", lambda _, remaining=heads: remaining.pop(0))
        assert "HEAD changed" in invoke(repo, "impact", exit_code=1)


def test_forecast_fallback_and_matrix_names(repo):
    base = git(repo, "rev-parse", "HEAD")
    tip = commit(repo)
    plan = forecast(base, tip, ["api/a.py"])
    plan["jobs"][1]["name"] = "Quality / integration (3.13, x64)"
    plan["fallback"] = ["api/a.py"]
    file = repo.parent / "plan.json"
    file.write_text(json.dumps(plan))
    text = invoke(repo, "impact", "--forecast", str(file))
    assert "Full suite fallback" in text and plan["jobs"][1]["name"] in text
    plan["jobs"][1]["name"] = "bad\nlog"
    file.write_text(json.dumps(plan))
    assert "forecast" in invoke(repo, "impact", "--forecast", str(file), exit_code=1)
    for bad in ({"base": None}, True, [], None):
        file.write_text(json.dumps(bad))
        assert "Error" in invoke(repo, "impact", "--forecast", str(file), exit_code=1)


def test_empty_worktree_invalid_boundaries_and_unknown_agents(repo):
    assert "No changes" in invoke(repo, "impact")
    for args in (
        ["--staged", "--diff", "HEAD...HEAD"],
        ["--diff", "HEAD"],
        ["--stack-parent", "HEAD"],
        ["--diff", "unavailable...HEAD"],
    ):
        assert "Error" in invoke(repo, "impact", *args, exit_code=1)
    other = repo.parent / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(other), "HEAD")
    for tree in [repo, other]:
        (tree / "docs/x").write_text("updated")
    text = invoke(repo, "impact", "--worktrees")
    assert "unknown" in text and "unmapped projects" in text
    empty = repo.parent / "unborn"
    empty.mkdir()
    git(empty, "init", "-q")
    assert "with a commit" in invoke(empty, "impact", exit_code=1)


def test_works_with_manual_checks_alone_and_no_project_map(repo):
    (repo / "agentlint.yml").write_text(
        "packs: [universal]\nevidence:\n  requirements:\n    - name: review\n      paths: ['shared/*']\n      reviews: [approval]\n"
    )
    (repo / "shared/x").write_text("updated")
    data = impact(repo)
    assert data["missing"] == ["review"] and not data["next_command"]
    assert data["components"] == ["."]
    assert "No exact suites" in invoke(repo, "evidence", "--explain")


def test_impact_groups_origins_and_counts_reused_job_successes(repo):
    from tests.test_history import job, page

    base = git(repo, "rev-parse", "HEAD")
    mid = commit(repo, value="".join(f"x{i} = {i}\n" for i in range(400)))
    tip = commit(repo, value="".join(f"x{i} = {i}\n" for i in range(620)))
    flags = ["--diff", f"{base}...HEAD", "--stack-parent", mid]
    scan = repo.parent / "ci.json"
    scan.write_text(invoke(repo, "ci", "--format", "json", *flags))
    jobs = repo.parent / "records.json"
    prior = job(head_sha=tip)
    jobs.write_text(json.dumps(page(prior, dict(prior, id=2, run_attempt=2))))
    args = [*flags, "--ci-report", str(scan), "--jobs", str(jobs)]
    output = invoke(repo, "impact", *args)
    assert "Review 2" in output and "combined 620" in output
    assert "carried from job 1 · 0s additional" in output
    assert "billing unknown" in output
    data = impact(repo, *args)
    assert (
        data["ci"]["finding_origins"]
        == json.loads(scan.read_text())["review_scope"]["stack"]["finding_origins"]
    )
    assert "#1 " in invoke(repo, "ci", *flags)


def test_estimates_add_runner_time_without_implying_billing(repo):
    base = git(repo, "rev-parse", "HEAD")
    mid = commit(repo)
    tip = commit(repo, value="x = 2")
    data = forecast(base, tip, ["api/a.py"])
    data["jobs"][0]["estimate"] = dict(runner_seconds=[3, 6], currency="USD", minor_units=[1, 2])
    data["jobs"][1]["estimate"] = dict(runner_seconds=[8, 9], currency="USD", minor_units=[4, 8])
    plan = repo.parent / "plan.json"
    args = ["--diff", base + "...HEAD", "--forecast", str(plan)]
    plan.write_text(json.dumps(data))
    sizes = impact(repo, *args)["forecast"]["estimates"]
    assert sizes["ready"] == dict(runner_seconds=[11, 15], currency="USD", minor_units=[5, 10])
    assert sizes["draft"] == data["jobs"][0]["estimate"]
    text = invoke(repo, "impact", *args)
    assert "11–15 runner seconds" in text and "5–10 USD minor units" in text
    data["jobs"][1]["estimate"]["currency"] = "EUR"
    plan.write_text(json.dumps(data))
    assert impact(repo, *args)["forecast"]["estimates"]["ready"] == {"runner_seconds": [11, 15]}
    del data["jobs"][1]["estimate"]
    plan.write_text(json.dumps([dict(data, tip=mid), dict(data, base=mid)]))
    multi = [*args, "--stack-parent", mid]
    impact_plan = impact(repo, *multi)["forecast"]
    assert not impact_plan["estimates"]["ready"]
    assert impact_plan["estimates"]["draft"]["runner_seconds"] == [6, 12]
    assert "price unknown" in invoke(repo, "impact", *multi)


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        "cheap",
        {"minor_units": [1, 2]},
        {"currency": "USD"},
        {"runner_seconds": [1, 0]},
        {"runner_seconds": [True, 4]},
        {"minor_units": [-1, 2], "currency": "USD"},
        {"minor_units": [1.5, 2], "currency": "USD"},
        {"minor_units": [1, 2], "currency": "usd"},
        {"runner_seconds": [3]},
        {"unknown": "ignored"},
        {"runner_seconds": "0"},
    ],
)
def test_invalid_estimates_never_silently_become_free(value):
    from agentlint.forecast import forecast as validate

    data = forecast("base", "tip", ["path"])
    data["jobs"][0]["estimate"] = value
    with pytest.raises(ValueError, match="forecast"):
        validate(data, "base", "tip", ["path"])


def test_required_command_takes_priority_and_repeated_receipts_count_once(repo):
    policy = yaml.safe_load((repo / "agentlint.yml").read_text())
    policy["evidence"]["suites"].reverse()
    rule = policy["evidence"]["requirements"][0]
    rule.update(critical=True)
    policy["evidence"]["requirements"].append(dict(rule, name="second"))
    (repo / "agentlint.yml").write_text(yaml.safe_dump(policy))
    commit(repo)
    flags = ["--diff", "HEAD~...HEAD"]
    pending = impact(repo, *flags)
    assert pending["next_command"] == CHECK
    assert pending["readiness"]["missing_critical"] == ["recovery", "second"]
    assert "Critical evidence outstanding" in invoke(repo, "impact", *flags)
    verify(repo)
    summary = impact(repo, *flags)["readiness"]
    assert (
        summary["required_suites"] == summary["verified_suites"] == summary["observed_suites"] == 1
    )
    assert summary["relevant_suites"] == 2
    assert summary["observations"][0]["required"]
    assert summary["local_evidence"] == "incomplete"  # agentlint.yml is unmapped
    assert {"unmapped_paths", "scan_unavailable", "job_history_unavailable"} <= set(
        summary["risks"]
    )


def test_session_matches_test_evidence_and_rejects_a_different_adapter(repo):
    assert impact(repo)["readiness"]["local_evidence"] == "no_changes"
    (repo / "api/test.py").write_text("test = 1")
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK)
    named = ["--session-id", "active", "--adapter"]
    summary = impact(repo, *named, "claude")["readiness"]
    assert summary["local_evidence"] == "matched"
    assert summary["observations"][0]["result"] == "passed"
    assert "observed passed" in invoke(repo, "impact", *named, "claude")
    other = impact(repo, *named, "codex")
    assert other["requirements"][0]["checks"][0]["reason"] == "other_session"
    assert not other["readiness"]["observations"]
    assert "session_unavailable" in other["readiness"]["risks"]
    hook(repo, CHECK, report={"status": "timed_out"})
    revised = impact(repo, *named, "claude")["readiness"]
    assert revised["local_evidence"] == "incomplete"
    assert revised["observations"][0]["result"] == "timed_out"
    assert revised["observations"][0]["status"] == "unverified"


def test_adapter_cannot_claim_an_ambient_integration_key(repo, monkeypatch):
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "custom")
    (repo / "api/test.py").write_text("test = 1")
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK)
    selected = ["--session-id", "custom"]
    scoped = impact(repo, *selected, "--adapter", "codex")
    assert scoped["session"]["status"] == "unavailable"
    assert scoped["readiness"]["local_evidence"] == "incomplete"
    assert scoped["readiness"]["observations"] == []
    monkeypatch.delenv("AGENTLINT_SESSION_ID")
    plain = impact(repo, *selected)
    assert plain["session"]["status"] == "available"
    assert plain["readiness"]["local_evidence"] == "matched"


def test_imported_check_cannot_lose_checkout_mismatch_when_checkout_is_restored(repo):
    cfg = repo / "agentlint.yml"
    policy = yaml.safe_load(cfg.read_text())
    policy["rules"] = {
        "cli-integration": {
            "commands": [{"name": "audit", "scope": "project", "command": "python3 -I api/test.py"}]
        }
    }
    cfg.write_text(yaml.safe_dump(policy))
    commit(repo)
    args = ["--diff", "HEAD~...HEAD"]
    path = repo / "api/a.py"
    original = path.read_text()
    path.write_text("local = True\n")
    ci = repo.parent / "scan.json"
    ci.write_text(invoke(repo, "ci", "--review-scope", "--format", "json", *args))
    [check] = json.loads(ci.read_text())["external_checks"]
    assert check["input_status"] == "mismatch" and check["status"] == "passed"
    path.write_text(original)
    flags = [*args, "--ci-report", str(ci)]
    result = impact(repo, *flags)
    assert result["checkout_matches"] is True
    assert result["ci"]["external_checks"] == {"unverified": 1}
    assert result["ci"]["external_input_issues"] == {"mismatch": 1}
    assert "unverified_external_inputs" in result["readiness"]["risks"]
    assert "1 mismatch" in invoke(repo, "impact", *flags)


@pytest.mark.parametrize("cache", ["missing", "different_adapter"])
def test_no_cross_host_proof_when_review_rows_are_missing_or_partial(repo, monkeypatch, cache):
    from agentlint import review_store
    from agentlint.evidence import receipts_dir
    from agentlint.session import native_key

    (repo / "api/test.py").write_text("test = 1")
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK)
    [path] = receipts_dir().glob("*.json")
    current = json.loads(path.read_text())
    alternate = dict(current, session_id=native_key("codex", "active"), command=UNIT)
    if cache == "missing":
        monkeypatch.setattr(review_store, "_path", lambda: repo.parent / "absent")
        (receipts_dir() / "second.json").write_text(json.dumps(alternate))
    else:
        path.write_text(json.dumps(alternate))
    selected = ["--session-id", "active"]
    for cmd in (["impact"], ["evidence", "--explain"]):
        assert "Ambiguous" in invoke(repo, *cmd, *selected, exit_code=1)
    flags = [*selected, "--adapter", "codex"]
    detail = impact(repo, *flags)["readiness"]
    assert detail["local_evidence"] == "incomplete" and detail["observed_suites"] == 1
    data = json.loads(invoke(repo, "evidence", "--explain", "--json", *flags))
    [receipt] = data["receipts"]
    assert receipt["session_id"] == alternate["session_id"]
    assert data["suites"][0]["status"] == "unverified"


def test_evidence_adapter_requires_session(repo):
    for args in (["--adapter", "codex"], ["--session-id", "  "]):
        assert "session" in invoke(repo, "evidence", "--explain", *args, exit_code=2)


def test_external_status_and_suite_proof_are_independent(repo):
    commit(repo)
    flags = ["--diff", "HEAD~...HEAD"]
    report = json.loads(invoke(repo, "ci", "--review-scope", "--format", "json", *flags))
    ci = repo.parent / "scan.json"

    def summary(result):
        ci.write_text(json.dumps(dict(report, external_checks=[dict(status=result)])))
        return impact(repo, *flags, "--ci-report", str(ci))["readiness"]

    passed = summary("passed")
    assert passed["local_evidence"] == "incomplete" and not passed["verified_suites"]
    assert "failed_external_checks" not in passed["risks"]
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK)
    failed = summary("failed")
    assert failed["local_evidence"] == "matched" and failed["verified_suites"] == 1
    assert "failed_external_checks" in failed["risks"]


def test_selecting_a_different_worker_changes_attribution_only(repo):
    path = "api/test.py"
    hook(repo, path=path, event="PreToolUse", agent="author", call="edit")
    (repo / path).write_text("test = 1")
    hook(repo, path=path, agent="author", call="edit")
    hook(repo, CHECK, event="PreToolUse", agent="tester")
    hook(repo, CHECK, agent="tester")
    selected = ["--session-id", "active", "--adapter", "claude", "--agent-id"]
    author = impact(repo, *selected, "author")
    tester = impact(repo, *selected, "tester")
    assert author["session"]["paths"]["observed"] == [path]
    assert tester["session"]["paths"]["other_agent"] == [path]
    output = invoke(repo, "impact", *selected, "tester")
    assert "other_agent · 1 path ·" in output and "1 paths" not in output
    assert (
        author["readiness"]["local_evidence"] == tester["readiness"]["local_evidence"] == "matched"
    )
    assert author["readiness"]["observations"] == tester["readiness"]["observations"]
