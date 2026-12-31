"""Offline execution covers discovery, construction, evaluation and descendants."""

import json
import os
import time

import pytest
from click.testing import CliRunner

from agentlint import extensions, offline
from agentlint.cli import main
from agentlint.core.analysis import Certainty
from agentlint.core.models import FileMove, HookEvent, RuleContext, Severity
from agentlint.packs import load_custom_rules, load_installed_rules
from tests.test_reliable_evaluation import hook

SOURCE = """
import os
import socket
from agentlint.models import Rule, RuleContext, Violation, Severity, HookEvent


def isolated():
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
    except PermissionError:
        return True
    return False


assert isolated()
print('not a protocol message')


class ProjectRule(Rule):
    id = 'custom-guard'
    pack = 'custom'
    description = 'offline example'
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]

    def __init__(self):
        assert isolated()
        self.calls = 0

    def evaluate(self, context):
        assert isolated()
        self.calls += 1
        print("incidental output")
        if context.command == "error":
            raise ValueError("private text")
        if context.command == "block":
            import time
            time.sleep(60)
        context.session_state["pid"] = os.getpid()
        context.session_state["calls"] = self.calls
        return [Violation(self.id, "Reviewed " + str(len(context.file_content or '')), self.severity)]
"""


def project(root, code=SOURCE):
    (root / "agentlint.yml").write_text("packs: [custom]\ncustom_rules_dir: rules\n")
    directory = root / "rules"
    directory.mkdir()
    (directory / "guard.py").write_text(code)
    return directory


def test_extensions_reuse_one_process_only_for_the_lifetime_of_the_pack(tmp_path):
    project(tmp_path)
    [rule] = load_custom_rules("rules", str(tmp_path))
    assert rule.matches_event(HookEvent.PRE_TOOL_USE)
    assert not rule.matches_event(HookEvent.POST_TOOL_USE)
    root = str(tmp_path)
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, root)
    ctx.file_content = "μ" * 200000
    ctx.session_state["previous"] = "x" * 256000
    assert rule.evaluate(ctx)[0].message == "Reviewed 200000"
    pid = ctx.session_state["pid"]
    assert pid != os.getpid()
    issue = rule.evaluate(ctx)[0]
    assert issue.severity is Severity.ERROR and issue.certainty == Certainty.POSSIBLE
    assert ctx.session_state["calls"] == 2 and ctx.session_state["pid"] == pid
    process = rule.host.proc
    del rule
    assert process.wait(timeout=5) is not None


def test_real_extension_through_hook_keeps_output_and_failures_private(tmp_path):
    project(tmp_path)
    result = hook(tmp_path, "Bash", {"command": "ls"})
    assert "custom-guard" in result.output and "deny" in result.output
    assert "incidental output" not in result.output and "protocol message" not in result.output
    [rule] = load_custom_rules("rules", str(tmp_path))
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "error"}, str(tmp_path))
    with pytest.raises(offline.OfflineUnavailable, match="ValueError") as error:
        rule.evaluate(ctx)
    assert "private text" not in str(error.value)
    failed = hook(tmp_path, "Bash", {"command": "error"})
    assert "deny" in failed.output and "ValueError" in failed.output
    assert "private text" not in failed.output


def test_import_that_requires_network_cannot_disable_a_guard(tmp_path):
    project(tmp_path, "import socket\nsocket.socket().bind(('127.0.0.1', 0))")
    response = hook(tmp_path, "Bash", {"command": "ls"})
    assert "deny" in response.output and "Offline rule process unavailable" in response.output


def test_bad_module_surfaces_its_name_without_private_content(tmp_path, caplog):
    directory = project(tmp_path)
    (directory / "missing.py").write_text("raise ValueError('private text')")
    (rule,) = load_custom_rules("rules", str(tmp_path))
    assert rule.id == "custom-guard"
    assert "missing.py" in caplog.text and "private text" not in caplog.text
    failed = hook(tmp_path, "Bash", {"command": "ls"})
    assert "deny" in failed.output and "missing.py" in failed.output
    assert "private text" not in failed.output


def test_non_json_policy_cannot_bypass_a_guard(tmp_path):
    project(tmp_path)
    policy = tmp_path / "agentlint.yml"
    policy.write_text(policy.read_text() + "rules:\n  another-rule: {start: 2026-09-01}\n")
    response = hook(tmp_path, "Bash", {"command": "ls"})
    assert "deny" in response.output and "JSON" in response.output
    assert "2026-09-01" not in response.output
    write = hook(tmp_path, "Write", {"file_path": "f.py", "content": "# agentlint:ignore-file\n"})
    assert "deny" in write.output and "JSON" in write.output


def test_repeated_process_errors_never_degrade(tmp_path):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine

    project(tmp_path)
    engine = Engine(AgentLintConfig(packs=["custom"]), load_custom_rules("rules", str(tmp_path)))
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "error"}, str(tmp_path))
    for _ in range(12):
        result = engine.evaluate(ctx)
        assert result.is_blocking and result.violations[0].certainty is Certainty.UNKNOWN


def test_timeout_closes_the_process(tmp_path, monkeypatch):
    project(tmp_path)
    [rule] = load_custom_rules("rules", str(tmp_path))
    monkeypatch.setattr(extensions, "_TIMEOUT", 0.15)
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "block"}, str(tmp_path))
    start = time.monotonic()
    with pytest.raises(offline.OfflineUnavailable, match="Timeout"):
        rule.evaluate(ctx)
    assert time.monotonic() - start < 5
    assert rule.host.proc.poll() is not None


@pytest.mark.parametrize("phase", ["import", "evaluate"])
def test_hook_shares_a_deadline_across_loading_and_evaluation(tmp_path, phase):
    project(tmp_path, "import time\ntime.sleep(60)" if phase == "import" else SOURCE)
    start = time.perf_counter()
    response = hook(tmp_path, "Bash", {"command": "block"})
    assert "deny" in response.output and "TimeoutError" in response.output
    assert time.perf_counter() - start < 5


def test_native_denial_and_incomplete_scan_when_extension_host_unavailable(tmp_path, monkeypatch):
    project(tmp_path, "raise RuntimeError('must not run in parent')")
    calls = []

    def unavailable(*_, **kwargs):
        calls.append(kwargs)
        raise offline.OfflineUnavailable("Offline execution unavailable on this host")

    monkeypatch.setattr(offline, "popen_offline", unavailable)
    for adapter in ("codex", "claude"):
        response = hook(tmp_path, "Bash", {"command": "ls"}, adapter=adapter)
        assert "deny" in response.output and "Offline execution unavailable" in response.output
    response = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--staged", "--format", "json"]
    )
    assert response.exit_code == 2 and json.loads(response.output)["status"] == "incomplete"
    listing = CliRunner().invoke(main, ["list-rules", "--project-dir", str(tmp_path)])
    assert listing.exit_code and "No unrestricted fallback" in listing.output
    assert len(calls) == 4


def test_installed_pack_metadata_isolated_before_calling_factory(monkeypatch):
    class Metadata:
        name = "example"
        value = "module:factory"
        dist = None

        def load(self):
            pytest.fail("entry points must not be imported into the hook")

    monkeypatch.setattr("agentlint.packs.entry_points", lambda **_: [Metadata()])
    captured = []
    monkeypatch.setattr(
        extensions, "load_extensions", lambda root, **_: captured.append(root) or []
    )
    assert load_installed_rules() == []
    assert captured == [[["example", "module:factory", "", "", ""]]]


def test_context_wire_format_keeps_snapshots_out_of_internal_state(tmp_path):
    from tests.test_packs_loader import DummyRule

    class Example(DummyRule):
        def evaluate(self, ctx):
            assert ctx.file_content == "after" and ctx.file_content_before == "before"
            assert ctx.diff_counts == (1, 2) and ctx.edit_counts == (2, 3)
            assert ctx.file_move.source == "a"
            assert ctx.file_move.snapshot_counts == (10, 20)
            assert ctx.event == HookEvent.POST_TOOL_USE
            ctx.session_state["ok"] = True
            return []

    context = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Edit",
        {},
        str(tmp_path),
        file_content="after",
        file_content_before="before",
        file_move=FileMove("a", "b", "before", "after", 1, 2, (10, 20)),
        ci_snapshot_bytes=b"binary",
        diff_counts=(1, 2),
        edit_counts=(2, 3),
    )
    rule = Example()
    assert extensions._description(rule)["events"] == ["PreToolUse"]
    rule.tool_names = ("",)
    with pytest.raises(ValueError, match="nonempty tool names"):
        extensions._description(rule)
    rule.tool_names = ()
    data = json.loads(json.dumps(extensions._context_data(context)))
    assert "ci_snapshot_bytes" not in data and "analysis" not in data
    result = extensions._evaluate(rule, data)
    assert result["state"] == {"ok": True} and result["findings"] == []
    assert result["diagnostics"] == result["verified"] == []


@pytest.mark.parametrize("state", ["None", "{'result': float('nan')}"])
def test_invalid_extension_state_fails_closed_without_damaging_the_session(tmp_path, state):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine

    project(
        tmp_path,
        SOURCE.replace("self.calls += 1", f"context.session_state = {state}\n        return []"),
    )
    rules = load_custom_rules("rules", str(tmp_path))
    engine = Engine(AgentLintConfig(packs=["custom"]), rules)
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, str(tmp_path))
    ctx.session_state["keep"] = True
    result = engine.evaluate(ctx)
    assert result.is_blocking
    assert result.violations[0].certainty is Certainty.UNKNOWN
    assert ctx.session_state["keep"] is True


def test_worker_serves_one_private_error_then_continues_with_the_same_rules(tmp_path):
    from io import BytesIO

    rules = project(
        tmp_path,
        """
from agentlint.models import Rule, Severity, HookEvent, Violation

class TestRule(Rule):
    id = 'custom-guard'
    pack = 'custom'
    description = 'test'
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    calls = 0

    def evaluate(self, ctx):
        self.calls += 1
        if ctx.command == 'error':
            raise ValueError('private text')
        ctx.session_state['calls'] = self.calls
        return [Violation(self.id, 'Reviewed', self.severity)]
""",
    )
    (rules / "_private.py").write_text("raise RuntimeError()")
    (rules / "missing.py").write_text("raise TypeError('private text')")
    messages = [str(rules)]
    for command in ("error", "ls"):
        ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": command}, str(tmp_path))
        messages.append([0, extensions._context_data(ctx)])
    stream = BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
    output = BytesIO()
    extensions._serve(stream, output)
    wire = output.getvalue()
    assert b"private text" not in wire
    metadata, error, result = map(json.loads, wire.splitlines())
    assert [entry["id"] for entry in metadata[0]] == ["custom-guard"]
    assert metadata[1] == ["module 'missing.py' (TypeError)"]
    assert error == {"error": "ValueError"}
    assert result["state"]["calls"] == 2
    assert result["findings"][0]["message"] == "Reviewed"


def test_installed_pack_missing_from_the_isolated_worker_cannot_disappear(tmp_path, monkeypatch):
    metadata = tmp_path / "guard_pack-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: guard-pack\nVersion: 1.0\n")
    (metadata / "entry_points.txt").write_text("[agentlint.rules]\nextra = guard:factory\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(offline.OfflineUnavailable, match="entry points"):
        load_installed_rules()
    response = hook(tmp_path, "Bash", {"command": "ls"})
    assert "deny" in response.output and "entry points" in response.output


def test_a_rule_crash_cannot_count_as_a_smoke_detection(tmp_path):
    project(
        tmp_path,
        SOURCE.replace('if context.command == "error":', 'if context.tool_name == "Write":'),
    )
    response = CliRunner().invoke(main, ["test", "--project-dir", str(tmp_path)])
    assert response.exit_code == 2
    assert "incomplete" in response.output.lower() and "custom-guard" in response.output
    assert "blocked risky fixture" not in response.output and "private text" not in response.output


def test_an_installed_entry_point_runs_its_factory_and_guard_offline(tmp_path):
    import subprocess
    import sys
    import venv
    from pathlib import Path

    env = tmp_path / "isolated"
    venv.EnvBuilder(symlinks=True).create(env)
    executable = env / "bin" / "python"
    site = Path(
        subprocess.check_output(
            [executable, "-I", "-c", "import site; print(site.getsitepackages()[0])"], text=True
        ).strip()
    )
    # Reuse the current test installation without writing into its site-packages.
    (site / "dependencies.pth").write_text(
        "".join(f"{p}\n" for p in sys.path if p and Path(p).is_absolute())
    )
    metadata = site / "guard_pack-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: guard-pack\nVersion: 1.0\n")
    (metadata / "entry_points.txt").write_text("[agentlint.rules]\nextra = guard:factory\n")
    (site / "guard.py").write_text(
        SOURCE + "\ndef factory():\n    assert isolated()\n    return ProjectRule()\n"
    )
    (tmp_path / "agentlint.yml").write_text("packs: [custom]\n")
    proc = subprocess.run(
        [
            executable,
            "-I",
            "-m",
            "agentlint",
            "check",
            "--event",
            "PreToolUse",
            "--adapter",
            "claude",
            "--project-dir",
            str(tmp_path),
        ],
        cwd=tmp_path,
        timeout=20,
        text=True,
        capture_output=True,
        input=json.dumps(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "ls"},
                "cwd": str(tmp_path),
                "session_id": "installed-rule",
            }
        ),
    )
    assert proc.returncode == 0, proc.stderr
    decision = json.loads(proc.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "custom-guard" in decision["permissionDecisionReason"]


def test_loading_uses_up_the_original_evaluation_budget(tmp_path, monkeypatch):
    from types import SimpleNamespace

    project(tmp_path)
    start = time.perf_counter()
    clock = SimpleNamespace(now=start)
    monkeypatch.setattr(extensions, "time", SimpleNamespace(perf_counter=lambda: clock.now))
    [rule] = load_custom_rules(
        "rules", str(tmp_path), budget=extensions.ExtensionBudget(start + 3.0)
    )
    clock.now = start + 2.75
    waits = []

    def timeout(self, seconds):
        waits.append(seconds)
        return []

    monkeypatch.setattr(extensions.selectors.DefaultSelector, "select", timeout)
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, str(tmp_path))
    with pytest.raises(offline.OfflineUnavailable, match="TimeoutError"):
        rule.evaluate(ctx)
    assert waits == [0.25]
    assert rule.host.proc.poll() is not None


def test_selector_allocation_failure_does_not_drop_a_custom_guard(tmp_path, monkeypatch):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine

    project(tmp_path)
    [rule] = load_custom_rules("rules", str(tmp_path))
    engine = Engine(AgentLintConfig(packs=["custom"]), [rule])

    def unavailable():
        raise OSError("private OS detail")

    monkeypatch.setattr(extensions.selectors, "DefaultSelector", unavailable)
    context = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, str(tmp_path))
    result = engine.evaluate(context)
    assert result.is_blocking and result.violations[0].certainty == Certainty.UNKNOWN
    assert "private OS detail" not in result.violations[0].message
    assert rule.host.proc.poll() is not None


def test_activity_status_keeps_prior_observations_without_starting_rules(tmp_path, monkeypatch):
    from tests.test_activity import _hook

    _hook(tmp_path, "PermissionRequest", adapter="codex")
    project(tmp_path)

    def unreachable(*args, **kwargs):
        pytest.fail("reading saved activity should not start an extension")

    monkeypatch.setattr(offline, "popen_offline", unreachable)
    for flags in (
        ["--summary"],
        ["--json", "--summary", "--section", "activity"],
        ["--json", "--section", "activity"],
    ):
        result = CliRunner().invoke(main, ["status", "--project-dir", str(tmp_path), *flags])
        assert result.exit_code == 0, result.output
        if "--json" in flags:
            activity = json.loads(result.output)["activity"]
            rows = activity["observed_blockers" if "--summary" in flags else "actions"]
            assert len(rows) == 1 and rows[0]["approval_status"] == "observed_only"
            assert rows[0]["needs_click"] is None
        else:
            assert "unconfirmed" in result.output


def test_related_patch_payload_transfers_once_without_cross_rule_mutation(tmp_path, monkeypatch):
    project(
        tmp_path,
        SOURCE.replace(
            "self.calls += 1",
            """self.calls += 1
        context.session_state['sample'] = context.related_files.get('a', '')[:1]
        context.related_files.clear()""",
        ),
    )
    [rule] = load_custom_rules("rules", str(tmp_path))
    sizes = []
    write = os.write

    def record(fd, chunk):
        count = write(fd, chunk)
        if fd == rule.host.proc.stdin.fileno():
            sizes.append(count)
        return count

    monkeypatch.setattr(extensions.os, "write", record)
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Edit", {}, str(tmp_path))
    ctx.related_files["a"] = "a" * 200_000
    for _ in range(8):
        rule.evaluate(ctx)
        assert ctx.session_state["sample"] == "a"
    assert sum(sizes) < 300_000
    ctx.related_files["a"] = "b"
    rule.evaluate(ctx)
    assert ctx.session_state["sample"] == "b"
    ctx.related_files.clear()
    rule.evaluate(ctx)
    assert ctx.session_state["sample"] == ""


def test_stop_report_bounds_workers_and_completes_session_cleanup(tmp_path, monkeypatch):
    from agentlint import cli

    project(tmp_path)
    deadlines = []
    cleaned = []

    def timeout(*args, **kwargs):
        deadlines.append(kwargs.get("extension_deadline"))
        raise offline.OfflineUnavailable("Offline rule process unavailable (TimeoutError)")

    monkeypatch.setattr(cli, "load_project_rules", timeout)
    monkeypatch.setattr(cli, "cleanup_session", lambda: cleaned.append(True))
    start = time.perf_counter()
    result = CliRunner().invoke(main, ["report", "--project-dir", str(tmp_path)], input="{}")
    assert result.exit_code == 0, result.output
    assert start < deadlines[0] <= start + 29
    assert cleaned == [True]
    assert "incomplete" in json.loads(result.output)["systemMessage"].lower()


def test_incomplete_patch_preview_returns_a_denial_with_a_reason(tmp_path, monkeypatch):
    project(tmp_path)

    def refuse(*args, **kwargs):
        raise offline.OfflineUnavailable("Offline launch unavailable")

    monkeypatch.setattr(offline, "popen_offline", refuse)
    patch = "*** Begin Patch\n*** Add File: note.md\n+read\n*** End Patch\n"
    response = CliRunner().invoke(
        main, ["check-patch", "--json", "--project-dir", str(tmp_path)], input=patch
    )
    assert response.exit_code == 1
    report = json.loads(response.output)
    assert report["decision"] == "deny" and report["rules_evaluated"] == 0
    assert report["violations"][0]["certainty"] == "unknown"
    assert "Offline launch unavailable" in response.output


def test_only_worker_time_uses_the_shared_budget(monkeypatch):
    from types import SimpleNamespace

    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(extensions, "time", SimpleNamespace(perf_counter=lambda: clock.now))
    budget = extensions.ExtensionBudget(8.0)
    with budget.window() as until:
        assert until == 3
        clock.now = 1
    clock.now += 4
    with budget.window() as until:
        assert until == 7
        clock.now = 6
    clock.now = 7.5
    with budget.window() as until:
        assert until == 8


def test_worker_returns_its_analysis_without_sharing_source_or_other_rules(tmp_path):
    project(
        tmp_path,
        SOURCE.split("    def evaluate")[0]
        + """
    def evaluate(self, context):
        from agentlint.core.analysis import VerifiedFact

        analysis = context.analysis
        if not analysis.python_tree(context.file_content, self.id, context.file_path):
            analysis.skipped_rules[self.id] = "syntax"
            return []
        analysis.checked_rules.update((self.id, 'another-rule'))
        analysis.skipped_rules['another-rule'] = "skip"
        analysis.verified.append(VerifiedFact(self.id, context.file_path, analysis.snapshot, 'parsed'))
        return [Violation(self.id, "Check", self.severity, comparison_key="site")]
""",
    )
    [rule] = load_custom_rules("rules", str(tmp_path))

    def check(content):
        ctx = RuleContext(
            HookEvent.PRE_TOOL_USE,
            "Write",
            {"file_path": "example.py"},
            str(tmp_path),
            file_content=content,
        )
        ctx.analysis.snapshot = "before"
        findings = rule.evaluate(ctx)
        assert ctx.analysis.parsed_tree(content) is None
        return ctx.analysis, findings

    incomplete, issues = check("private_identifier = (")
    assert not issues
    [diagnostic] = incomplete.diagnostics
    assert diagnostic.reason == "SyntaxError" and diagnostic.snapshot == "before"
    assert "private_identifier" not in str(diagnostic)
    assert incomplete.skipped_rules == {rule.id: "syntax"}
    assert not incomplete.verified

    verified, [finding] = check("pass")
    assert finding.comparison_key == "site"
    assert "comparison_key" not in finding.to_dict()
    assert not verified.diagnostics and not verified.skipped_rules
    assert verified.checked_rules == {rule.id}
    [fact] = verified.verified
    assert fact.snapshot == "before" and fact.certainty == Certainty.VERIFIED


def test_worker_respects_a_disabled_user_site(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONNOUSERSITE", "1")
    project(tmp_path, "import sys\nassert sys.flags.no_user_site\n" + SOURCE)
    [rule] = load_custom_rules("rules", str(tmp_path))
    assert rule.id == "custom-guard"


def test_ci_requires_complete_analysis_from_worker_rules(tmp_path):
    from tests.test_ci import GitRepo
    from tests.test_reliable_evaluation import scan

    project(
        tmp_path,
        SOURCE.split("    def evaluate")[0]
        + """
    def evaluate(self, context):
        context.analysis.python_tree(context.file_content, self.id, context.file_path)
        return []
""",
    )
    GitRepo()._run_ci(
        tmp_path,
        config=(tmp_path / "agentlint.yml").read_text(),
        # No built-in Python rule can make this check incomplete.
        files={"module.fixture": "pass\n"},
    )
    target = tmp_path / "module.fixture"
    target.write_text("secret_identifier = (\n")
    report = scan(tmp_path, "--require-complete", exit_code=1)
    assert report["status"] == "incomplete" and report["files_incomplete"] == 1
    issues = report["analysis_diagnostics"]
    assert [row["rule_id"] for row in issues] == ["custom-guard"]
    [issue] = issues
    assert issue["reason"] == "SyntaxError"
    assert "secret_identifier" not in json.dumps(report)
    target.write_text("value = 1\n")
    assert scan(tmp_path, "--require-complete")["status"] == "passed"


def test_worker_cannot_report_a_fact_on_behalf_of_a_different_rule(tmp_path):
    project(
        tmp_path,
        SOURCE.split("    def evaluate")[0]
        + """
    def evaluate(self, context):
        from agentlint.core.analysis import VerifiedFact

        context.analysis.verified.append(VerifiedFact("other", "", "after", "not ours"))
        return []
""",
    )
    [rule] = load_custom_rules("rules", str(tmp_path))
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, str(tmp_path))
    with pytest.raises(offline.OfflineUnavailable, match="ValueError"):
        rule.evaluate(ctx)
    assert not ctx.analysis.verified


@pytest.mark.parametrize("name", ["Bash", "Write"])
def test_custom_tool_selection_and_facts_survive_the_worker_boundary(tmp_path, name):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine

    project(
        tmp_path,
        SOURCE.split("    def evaluate")[0]
        + """
    tool_names = ("Write",)

    def evaluate(self, context):
        from agentlint.core import VerifiedFact

        context.analysis.verified.append(
            VerifiedFact(self.id, context.file_path or "", "after", "validated")
        )
        return []
""",
    )
    [rule] = load_custom_rules("rules", str(tmp_path))
    engine = Engine(AgentLintConfig(packs=["custom"]), [rule])
    args = {"command": "ls"} if name == "Bash" else {"file_path": "example.py", "content": "pass"}
    context = RuleContext(HookEvent.PRE_TOOL_USE, name, args, str(tmp_path))
    first = engine.evaluate(context)
    second = engine.evaluate(context)
    assert first.to_dict() == second.to_dict()
    assert first.rules_evaluated == int(name == "Write")
    assert len(first.verified_facts) == len(context.analysis.verified) == first.rules_evaluated
    assert rule.tool_names == ("Write",)


@pytest.mark.parametrize("selector", ["'Write'", "(None,)", "('',)"])
def test_malformed_tool_selection_cannot_silently_skip_a_custom_rule(tmp_path, selector):
    project(tmp_path, SOURCE + "\n    tool_names = " + selector)
    with pytest.raises(offline.OfflineUnavailable):
        load_custom_rules("rules", str(tmp_path), strict=True)


def test_multi_file_dispatch_does_not_retransmit_originals(tmp_path, monkeypatch):
    from agentlint.adapters.codex_patch import patch_contexts
    from tests.test_codex_patch import context, envelope

    project(
        tmp_path,
        SOURCE.replace(
            "self.calls += 1",
            """self.calls += 1
        assert 'file_cache' not in context.session_state
        assert context.file_content_before.endswith('old\\n')
        assert context.file_content.endswith('new\\n')
        context.session_state['file_cache']={'foreign':'overwrite'}""",
        ),
    )
    [rule] = load_custom_rules("rules", str(tmp_path))
    size = 32000
    targets = 18
    patch = []
    for i in range(targets):
        (tmp_path / f"component{i}.py").write_text("#" * size + "\nold\n")
        patch.append(f"*** Update File: component{i}.py\n@@\n-old\n+new")
    base = context(tmp_path, envelope("\n".join(patch)))
    expanded = patch_contexts(base)
    cache = base.session_state["file_cache"]
    sizes = []
    request = rule.host.request

    def measure(value, end):
        reply = request(value, end)
        sizes.append(len(json.dumps(value)) + len(json.dumps(reply)))
        return reply

    monkeypatch.setattr(rule.host, "request", measure)
    for item in expanded:
        rule.evaluate(item)
        assert item.session_state["file_cache"] is cache
    assert base.session_state["calls"] == targets and "foreign" not in cache
    assert sum(sizes) < 8 * size * targets


def test_expired_budget_never_encodes_input(monkeypatch):
    budget = extensions.ExtensionBudget(time.perf_counter() - 1)
    with pytest.raises(offline.OfflineUnavailable), budget.window():
        pytest.fail("worker would have received an expired request")
