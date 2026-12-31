"""Exercise snapshot-backed guards with actual local files and no legacy account."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentlint.models import HookEvent, RuleContext
from agentlint.packs import load_rules
from tests.test_decision_contract import portable

VULNERABLE = [{"events": [{"introduced": "0"}, {"fixed": "2.0.0"}]}]
GHSA = {"records": [{"ecosystem": "npm", "package": "sample", "vulnerable_versions": VULNERABLE}]}
CASES = [
    (
        "no-compromised-dependency",
        "compromised-packages",
        {"packages": ["sample"]},
        "npm install sample",
    ),
    (
        "no-blocked-domain-fetch",
        "blocked-domains",
        {"domains": ["blocked.test"]},
        "curl https://blocked.test/page",
    ),
    (
        "no-malicious-url-fetch",
        "malicious-urls",
        {"urls": ["https://blocked.test/page"]},
        "curl https://blocked.test/page",
    ),
    (
        "no-leaked-secret-pattern",
        "secret-patterns",
        {"patterns": [{"id": "test-pattern", "regex": "synthetic-[a-z]+"}]},
        {"file_path": "demo.js", "content": "const data = 'synthetic-private';"},
    ),
    (
        "no-compromised-action",
        "compromised-actions",
        {"actions": [{"repo": "demo/sample", "vulnerable_versions": VULNERABLE}]},
        {
            "file_path": ".github/workflows/test.yml",
            "content": "steps:\n  - uses: demo/sample@v1.0.0\n",
        },
    ),
    (
        "no-vulnerable-import",
        "ghsa-vulns",
        GHSA,
        {"file_path": "test.js", "content": "import sample from 'sample';"},
    ),
    ("no-vulnerable-version-install", "ghsa-vulns", GHSA, "npm install sample@1.0.0"),
    (
        "no-nvd-critical-cve-install",
        "nvd-cves",
        {
            "records": [
                {
                    "cve_id": "CVE-2026-0001",
                    "severity": "CRITICAL",
                    "metadata": {"cpe_matches": ["cpe:2.3:a:nginx:nginx:1.24.0:*:*:*:*:*:*:*"]},
                }
            ]
        },
        "docker pull nginx:1.24.0",
    ),
    (
        "token-burn-against-team-budget",
        "team-budget-status",
        {"status": "over", "percent_used": 120},
        None,
    ),
]


@pytest.fixture
def local_snapshots(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A local check must never contact a host")

    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setenv("AGENTLINT_LOCAL_FEEDS_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTLINT_FEEDS_DIR", str(tmp_path / "old"))
    return tmp_path


@pytest.mark.parametrize(("name", "feed", "data", "tool"), CASES, ids=[case[0] for case in CASES])
def test_snapshot_supplies_guard_without_a_key(local_snapshots, name, feed, data, tool):
    rule = next(rule for rule in load_rules(["security", "universal"]) if rule.id == name)
    ctx = RuleContext(
        event=HookEvent.STOP if tool is None else HookEvent.PRE_TOOL_USE,
        tool_name="" if tool is None else "Write" if isinstance(tool, dict) else "Bash",
        tool_input=tool if isinstance(tool, dict) else {"command": tool or ""},
        project_dir=str(local_snapshots),
    )
    assert not rule.evaluate(ctx)
    file = local_snapshots / f"{feed}.json"
    payload = json.dumps(data)
    file.write_text(payload)
    violations = rule.evaluate(ctx)
    assert violations and violations[0].rule_id == name
    assert "agentchute" not in str(violations).lower()
    if name == "no-leaked-secret-pattern":
        assert "synt" not in violations[0].message and "vate" not in violations[0].message
    assert file.read_text() == payload
    file.unlink()
    assert not rule.evaluate(ctx)


def test_local_first_falls_back_only_for_missing_entries(local_snapshots, monkeypatch):
    from agentlint import feeds

    monkeypatch.setenv("AGENTCHUTE_LICENSE_KEY", "legacy")
    old = local_snapshots / "old"
    old.mkdir()
    (old / "compromised-packages.json").write_text('["old"]')
    (old / "compromised-packages.meta").write_text("{}")
    assert feeds.get("compromised-packages") == ["old"]
    current = local_snapshots / "compromised-packages.json"
    current.write_text('{"packages":["local"]}')
    assert feeds.get("compromised-packages") == {"packages": ["local"]}
    current.write_text('{"packages":null}')
    with pytest.raises(ValueError):
        feeds.get("compromised-packages")


@pytest.mark.parametrize(
    "data",
    [
        "{",
        "[]",
        '{"domains":true}',
        '{"domains":[{}]}',
        '{"domains":[],"domains":[]}',
        "[" * 2000,
        "large",
    ],
    ids=["syntax", "list", "bool", "items", "duplicate", "depth", "size"],
)
def test_malformed_explicit_source_never_becomes_a_clean_verdict(local_snapshots, data):
    path = local_snapshots / "blocked-domains.json"
    path.write_text(
        '{"domains":["private-marker"]}' + " " * (10 * 1024 * 1024) if data == "large" else data
    )
    (local_snapshots / "agentlint.yml").write_text("packs: [universal, security]\n")
    result = portable(
        local_snapshots,
        "Bash",
        {"command": "curl https://blocked.test/"},
        adapter="claude",
        event="PreToolUse",
        code=2,
    )
    assert result["decision"] == "incomplete"
    assert "private-marker" not in json.dumps(result)
    assert any(
        "blocked-domains.json" in v["message"] and v["certainty"] == "unknown"
        for v in result["violations"]
    )


def test_untrusted_paths_and_non_regular_inputs_are_refused(local_snapshots, monkeypatch):
    from agentlint import feeds

    with pytest.raises(ValueError):
        feeds.get("../other")
    file = local_snapshots / "compromised-packages.json"
    file.symlink_to(Path("absent.json"))
    with pytest.raises(ValueError):
        feeds.get("compromised-packages")
    monkeypatch.setenv("AGENTLINT_LOCAL_FEEDS_DIR", ".")
    with pytest.raises(ValueError):
        feeds.get("compromised-packages")


def test_bad_blocking_snapshot_refuses_approval_without_disclosing_data(local_snapshots):
    (local_snapshots / "compromised-packages.json").write_text('{"packages":"private-content"}')
    data = portable(
        local_snapshots,
        "Bash",
        {"command": "npm install sample"},
        adapter="codex",
        event="PreToolUse",
        code=1,
    )
    assert data["decision"] == "deny"
    assert any(
        v["rule_id"] == "no-compromised-dependency" and v["certainty"] == "unknown"
        for v in data["violations"]
    )
    assert "private-content" not in json.dumps(data)


@pytest.mark.parametrize(
    "name,payload",
    [
        ("compromised-packages", {"packages": [" "]}),
        ("blocked-domains", {"domains": ["https://blocked.test"]}),
        ("malicious-urls", {"urls": ["host-without-scheme.test"]}),
        ("malicious-urls", {"urls": ["https://blocked.test:bad/"]}),
        ("blocked-domains", {"domains": ["blocked.test:bad"]}),
        ("blocked-domains", {"domains": ["blocked.test:"]}),
        ("blocked-domains", {"domains": [".:443"]}),
        ("blocked-domains", {"domains": ["bad host.test"]}),
        ("secret-patterns", {"patterns": [{"id": "bad", "regex": "["}]}),
        ("secret-patterns", {"patterns": [{"regex": "example"}]}),
        ("secret-patterns", {"patterns": [{"id": "a", "regex": "example"}] * 501}),
        ("ghsa-vulns", {"records": [{"package": "example"}]}),
        (
            "ghsa-vulns",
            {
                "records": [
                    {
                        "ecosystem": "npm",
                        "package": "foo",
                        "vulnerable_versions": [{"events": [{}]}],
                    }
                ]
            },
        ),
        ("compromised-actions", {"actions": [{"repo": "org/foo", "vulnerable_versions": []}]}),
        (
            "compromised-actions",
            {
                "actions": [
                    {"repo": "org/foo", "vulnerable_versions": [{"events": [{"fixed": True}]}]}
                ]
            },
        ),
        (
            "nvd-cves",
            {
                "records": [
                    {
                        "severity": "CRITICAL",
                        "cve_id": "example",
                        "metadata": {"cpe_matches": "unsupported"},
                    }
                ]
            },
        ),
        (
            "nvd-cves",
            {
                "records": [
                    {
                        "severity": "CRITICAL",
                        "cve_id": "example",
                        "metadata": {"cpe_matches": ["unsupported"]},
                    }
                ]
            },
        ),
    ],
)
def test_incomplete_local_records_cannot_hide_unchecked_guard(local_snapshots, name, payload):
    from agentlint import feeds

    (local_snapshots / f"{name}.json").write_text(json.dumps(payload))
    with pytest.raises(feeds.SnapshotError):
        feeds.get(name)


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"status": "unsupported"},
        {"percent_used": False},
        {"percent_used": -1},
        {"percent_used": float("inf")},
    ],
)
def test_invalid_budget_is_unknown(local_snapshots, data):
    from agentlint import feeds

    (local_snapshots / "team-budget-status.json").write_text(json.dumps(data))
    with pytest.raises(feeds.SnapshotError):
        feeds.get("team-budget-status")


def test_discarded_version_range_is_unknown(local_snapshots):
    from agentlint import feeds

    data = {"actions": [{"repo": "demo/action", "vulnerable_versions": [{"events": []}]}]}
    (local_snapshots / "compromised-actions.json").write_text(json.dumps(data))
    with pytest.raises(feeds.SnapshotError):
        feeds.get("compromised-actions")


@pytest.mark.parametrize(
    ("name", "feed", "data", "tool"), [case for case in CASES if case[3] is not None]
)
def test_retries_cannot_grant_access_for_a_blocking_security_snapshot(
    local_snapshots, name, feed, data, tool
):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine

    (local_snapshots / f"{feed}.json").write_text(json.dumps(data))
    config = AgentLintConfig(packs=["security", "universal"], severity="strict")
    rule = next(rule for rule in load_rules(config.packs) if rule.id == name)
    engine = Engine(config, [rule])
    state = {}
    for _ in range(12):
        ctx = RuleContext(
            HookEvent.PRE_TOOL_USE,
            "Write" if isinstance(tool, dict) else "Bash",
            tool if isinstance(tool, dict) else {"command": tool},
            str(local_snapshots),
            session_state=state,
        )
        result = engine.evaluate(ctx)
        assert result.is_blocking and result.violations[0].rule_id == name


def test_broken_strict_snapshot_blocks_before_tool_runs(local_snapshots):
    (local_snapshots / "blocked-domains.json").write_text("{")
    (local_snapshots / "agentlint.yml").write_text(
        "packs: [universal,security]\nseverity: strict\n"
    )
    data = portable(
        local_snapshots,
        "Bash",
        {"command": "curl https://blocked.test/"},
        adapter="claude",
        event="PreToolUse",
        code=1,
    )
    assert data["decision"] == "deny"
    assert any(
        v["rule_id"] == "no-blocked-domain-fetch"
        and v["severity"] == "error"
        and v["certainty"] == "unknown"
        for v in data["violations"]
    )


@pytest.mark.parametrize("severity", [1, True, None, {}, "unrecognized"])
def test_invalid_pattern_severity_cannot_disable_protection(local_snapshots, severity):
    (local_snapshots / "secret-patterns.json").write_text(
        json.dumps({"patterns": [{"id": "example", "regex": "marker", "severity": severity}]})
    )
    (local_snapshots / "agentlint.yml").write_text("packs: [universal,security]\n")
    data = portable(
        local_snapshots,
        "Write",
        {"content": "marker", "file_path": str(local_snapshots / "demo.txt")},
        adapter="codex",
        event="PreToolUse",
        code=1,
    )
    assert data["decision"] == "deny"
    assert any(
        v["rule_id"] == "no-leaked-secret-pattern" and v["certainty"] == "unknown"
        for v in data["violations"]
    )


@pytest.mark.parametrize(
    "cpe",
    [
        "cpe:2.3:",
        "cpe:2.3:a:vendor:name:1.0:*:*:*:*:*:*:\\",
        "cpe:/",
        "cpe:2.3:a:vendor::2:*:*:*:*:*:*:*",
        "cpe:/a:vendor:product",
        "cpe:2.3:a:vendor:product:1.0",
    ],
)
def test_truncated_cpe_cannot_yield_a_clean_result(local_snapshots, cpe):
    from agentlint import feeds

    record = {"severity": "CRITICAL", "cve_id": "example", "metadata": {"cpe_matches": [cpe]}}
    (local_snapshots / "nvd-cves.json").write_text(json.dumps({"records": [record]}))
    with pytest.raises(feeds.SnapshotError):
        feeds.get("nvd-cves")


@pytest.mark.parametrize(
    "authority",
    ["BLOCKED.test:443", "blocked.test.", "user:private-user@blocked.test", "blocked.test"],
)
def test_fetch_checks_share_host_identity_and_suppress_private_parts(
    local_snapshots, monkeypatch, authority
):
    from click.testing import CliRunner

    from agentlint.adapters.mcp import MCPAdapter
    from agentlint.cli import main

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(local_snapshots))
    (local_snapshots / "agentlint.yml").write_text("packs: [security]\n")
    (local_snapshots / "blocked-domains.json").write_text(
        json.dumps({"domains": ["Blocked.Test."]})
    )
    (local_snapshots / "malicious-urls.json").write_text(
        json.dumps({"urls": ["https://blocked.test/private-path"]})
    )
    args = {
        "command": f"curl 'https://{authority}/private-path?token=private-query#private-fragment'"
    }
    expected = {"no-malicious-url-fetch", "no-blocked-domain-fetch"}
    response = portable(local_snapshots, "Bash", args, adapter="claude", event="PreToolUse", code=1)
    assert expected <= {v["rule_id"] for v in response["violations"]}
    embedded = MCPAdapter().check_event("pre_tool_use", "Bash", args)
    assert expected <= {v["rule_id"] for v in embedded}
    result = CliRunner().invoke(
        main,
        [
            "check",
            "--adapter",
            "codex",
            "--event",
            "PreToolUse",
            "--project-dir",
            str(local_snapshots),
        ],
        input=json.dumps(
            {
                "tool_name": "Bash",
                "tool_input": args,
                "cwd": str(local_snapshots),
                "session_id": "fetch",
            }
        ),
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    for report in (json.dumps(response), json.dumps(embedded), result.output):
        assert "blocked.test" in report and "private-" not in report


@pytest.mark.parametrize(
    "command,name",
    [
        ("npm install sample@1.0.0", "sample"),
        ("npm install @org/example@1.0.0", "@org/example"),
        ("npm install other sample", "sample"),
        ("npm install sample && pwd $HOME", "sample"),
        ("FOO=bar; npm install sample", "sample"),
        ("env MODE=local bash -lc 'npm i sample'", "sample"),
        ("uv pip install sample", "sample"),
        ("uv run --locked pip install sample", "sample"),
        ("sudo npm install sample", "sample"),
        ("sudo -u developer /usr/bin/npm install sample", "sample"),
        ("npm i -D 'other@1' 'sample@1.2.3'", "sample"),
        ("npm --prefix docs i --workspace test sample@latest", "sample"),
        ("pnpm add good @org/example@^2.0", "@org/example"),
        ("yarn add --dev good sample", "sample"),
        ("pip install --upgrade other sample==1.1", "sample"),
        ("python3 -m pip install -r requirements.txt 'sample[cli]==1.1'", "sample"),
        ("cargo add other sample@2.0", "sample"),
        ("gem install other sample", "sample"),
    ],
)
def test_local_package_guard_checks_every_literal_operand(local_snapshots, command, name):
    (local_snapshots / "compromised-packages.json").write_text(json.dumps({"packages": [name]}))
    data = portable(
        local_snapshots, "Bash", {"command": command}, adapter="claude", event="PreToolUse", code=1
    )
    assert any(
        v["rule_id"] == "no-compromised-dependency" and name in v["message"]
        for v in data["violations"]
    )


def test_advisory_snapshots_check_the_same_secondary_pins(local_snapshots):
    (local_snapshots / "ghsa-vulns.json").write_text(json.dumps(GHSA))
    nvd = next(data for _, name, data, _ in CASES if name == "nvd-cves")
    (local_snapshots / "nvd-cves.json").write_text(json.dumps(nvd))
    data = portable(
        local_snapshots,
        "Bash",
        {"command": "npm install safe sample@1.0.0 nginx@1.24.0"},
        adapter="claude",
        event="PreToolUse",
        code=1,
    )
    assert {"no-vulnerable-version-install", "no-nvd-critical-cve-install"} <= {
        v["rule_id"] for v in data["violations"]
    }


@pytest.mark.parametrize(
    "events",
    [
        [{"fixed": "none"}],
        [{"introduced": "1"}, {"introduced": "2"}],
        [{"introduced": "0"}, {"fixed": "1"}, {"introduced": "2"}, {"fixed": "3"}],
        [{"fixed": "1"}, {"last_affected": "2"}],
        [{"fixed": "1"}, {"introduced": "0"}],
        [{"introduced": "2"}, {"fixed": "1"}],
    ],
)
def test_invalid_advisory_interval_blocks_as_unknown(local_snapshots, events):
    data = {"records": [dict(GHSA["records"][0], vulnerable_versions=[{"events": events}])]}
    (local_snapshots / "ghsa-vulns.json").write_text(json.dumps(data))
    result = portable(
        local_snapshots,
        "Bash",
        {"command": "npm install sample@1.0.0"},
        adapter="claude",
        event="PreToolUse",
        code=1,
    )
    assert any(
        v["rule_id"] == "no-vulnerable-version-install" and v["certainty"] == "unknown"
        for v in result["violations"]
    )


@pytest.mark.parametrize("index", [4, 6])
def test_malformed_advisory_summary_never_allows_a_match(local_snapshots, index):
    name, feed, source, tool = CASES[index]
    key = next(iter(source))
    data = {key: [dict(source[key][0], summary=["private-marker"])]}
    (local_snapshots / "agentlint.yml").write_text("packs: [universal,security]\n")
    (local_snapshots / f"{feed}.json").write_text(json.dumps(data))
    result = portable(
        local_snapshots,
        "Write" if isinstance(tool, dict) else "Bash",
        tool if isinstance(tool, dict) else {"command": tool},
        adapter="claude",
        event="PreToolUse",
        code=1,
    )
    assert any(v["rule_id"] == name and v["certainty"] == "unknown" for v in result["violations"])
    assert "private-marker" not in json.dumps(result)


def test_separate_intervals_preserve_disjoint_coverage(local_snapshots):
    intervals = [
        {"events": [{"introduced": "0"}, {"fixed": "1"}]},
        {"events": [{"introduced": "3"}, {"last_affected": "4"}]},
    ]
    data = {"records": [dict(GHSA["records"][0], vulnerable_versions=intervals, summary=None)]}
    (local_snapshots / "ghsa-vulns.json").write_text(json.dumps(data))
    for version, blocked in (("0.9", True), ("1", False), ("3", True), ("4", True), ("5", False)):
        result = portable(
            local_snapshots,
            "Bash",
            {"command": "npm install sample@" + version},
            adapter="claude",
            event="PreToolUse",
            code=int(blocked),
        )
        assert (
            any(v["rule_id"] == "no-vulnerable-version-install" for v in result["violations"])
            == blocked
        )


def test_advisory_snapshot_is_consistent_inside_one_patch_and_refreshed_after_it(
    local_snapshots, monkeypatch
):
    from agentlint import feeds
    from agentlint.config import AgentLintConfig
    from agentlint.packs.universal.no_vulnerable_import import NoVulnerableImport
    from agentlint.tool_calls import evaluate_tool_call
    from tests.test_codex_patch import context, envelope

    snapshot = local_snapshots / "ghsa-vulns.json"
    targets = 12
    patch = envelope(
        "\n".join(f"*** Add File: mod{i}.js\n+import sample from 'sample';" for i in range(targets))
    )
    count = 0
    read = feeds.read_snapshot

    def tracked(path, **kw):
        nonlocal count
        if path == snapshot:
            count += 1
        return read(path, **kw)

    monkeypatch.setattr(feeds, "read_snapshot", tracked)

    def evaluate():
        return evaluate_tool_call(
            context(local_snapshots, patch),
            AgentLintConfig(packs=["universal"]),
            [NoVulnerableImport()],
            patch=True,
        )[0]

    for i, source in enumerate((GHSA, {"records": []}, None, GHSA, "broken"), 1):
        if source is None:
            snapshot.unlink()
        else:
            snapshot.write_text(json.dumps(source))
        result = evaluate()
        assert len(result.violations) == (targets if source in (GHSA, "broken") else 0)
        assert count == i
        if source == "broken":
            assert result.decision == "incomplete" and len(result.failed_rule_ids) == targets
            assert len({v.file_path for v in result.violations}) == targets
            assert all("ghsa-vulns.json" in v.message for v in result.violations)


@pytest.mark.parametrize(
    "version,blocked", [("2.0.0-rc.1", True), ("2.0.0", False), ("2.0", False)]
)
def test_local_advisory_prerelease_precedes_the_exact_fix(local_snapshots, version, blocked):
    (local_snapshots / "ghsa-vulns.json").write_text(json.dumps(GHSA))
    result = portable(
        local_snapshots,
        "Bash",
        {"command": "npm install sample@" + version},
        adapter="claude",
        event="PreToolUse",
        code=int(blocked),
    )
    assert (
        any(v["rule_id"] == "no-vulnerable-version-install" for v in result["violations"])
        == blocked
    )


def test_unknown_advisory_version_cannot_prove_fix():
    from agentlint.utils.advisories import matches_any_range

    assert matches_any_range(None, [{"events": [{"fixed": "1"}]}])
