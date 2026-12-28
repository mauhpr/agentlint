"""Evidence coverage should be explainable without sharing private store locations."""

import json
import shutil

import yaml

from agentlint.evidence import receipts_dir
from tests.test_impact import impact
from tests.test_project_evidence import invoke
from tests.test_proof import CHECK, POLICY, explain, verify
from tests.test_proof import repo as repo


def test_store_switch_preserves_privacy_and_explains_an_absent_run(repo, monkeypatch):
    (repo / "api/a.py").write_text("value = 1\n")
    verify(repo)
    first = impact(repo)
    [source] = first["evidence_sources"]
    assert source["source"] == "AGENTLINT_RECEIPTS_DIR" and source["status"] == "available"
    assert explain(repo)["receipt_source"] == source["source"]
    assert "AGENTLINT_RECEIPTS_DIR" in invoke(repo, "impact")
    assert first["requirements"][0]["verified"]
    private = repo.parent / "private-directory-do-not-log"
    monkeypatch.setenv("AGENTLINT_RECEIPTS_DIR", str(private))
    switched = impact(repo)
    assert switched["evidence_sources"][0]["status"] == "missing"
    assert switched["evidence_sources"][0]["id"] != source["id"]
    assert switched["missing"] == ["recovery"] and switched["next_command"] == CHECK
    assert explain(repo)["reason"] == "unobserved"
    for args in (("evidence", "--explain"), ("impact",), ("ci",)):
        text = invoke(repo, *args)
        data = json.loads(
            invoke(repo, *args, *(["--format", "json"] if args[0] == "ci" else ["--json"]))
        )
        assert "AGENTLINT_RECEIPTS_DIR" in text and "missing" in text
        assert "private-directory-do-not-log" not in text + json.dumps(data)
        assert data["evidence_sources"] == switched["evidence_sources"]
    assert "agentlint verify" in invoke(repo, "evidence", "--explain")
    assert not private.exists()


def test_external_evidence_uses_reader_assigned_source_and_cannot_spoof_it(repo, monkeypatch):
    external = repo.parent / "private-external"
    policy = {**POLICY, "evidence": {**POLICY["evidence"], "receipts_dirs": [str(external)]}}
    (repo / "agentlint.yml").write_text(yaml.safe_dump(policy))
    verify(repo)
    [receipt] = receipts_dir().glob("*.json")
    receipt.write_text(json.dumps({**json.loads(receipt.read_text()), "_source": "fake"}))
    shutil.move(receipts_dir(), external)
    monkeypatch.delenv("AGENTLINT_RECEIPTS_DIR")
    monkeypatch.setenv("HOME", str(repo.parent))
    data = json.loads(invoke(repo, "evidence", "--explain", "--json"))
    assert [s["source"] for s in data["evidence_sources"]] == [
        "default",
        "evidence.receipts_dirs[0]",
    ]
    assert data["suites"][0]["status"] == "verified"
    assert data["suites"][0]["receipt_source"] == "evidence.receipts_dirs[0]"
    assert "private-external" not in json.dumps(data)
    assert "evidence.receipts_dirs[0]" in invoke(repo, "evidence", "--explain")
    assert "fake" not in json.dumps(data)


def test_unmapped_root_and_named_projects_have_examples_and_guidance(repo):
    (repo / "ui").mkdir()
    (repo / "ui/view.ts").write_text("export {}\n")
    (repo / "docs/x").write_text("updated")
    (repo / "api/test.py").write_text("print(42)")
    report = impact(repo)
    assert report["unmapped_paths"] == ["docs/x", "ui/view.ts"]
    assert report["unverified_projects"] == [".", "api", "docs"]
    text = invoke(repo, "impact")
    assert "ui/view.ts" in text and "docs/x" in text
    assert "projects" in text and "evidence.suites" in text
    assert "agentlint verify" in text
    assert CHECK in text


def test_non_directory_is_unavailable_and_does_not_imply_test_failure(repo, monkeypatch):
    location = repo.parent / "unavailable-store"
    location.write_text("not a directory")
    monkeypatch.setenv("AGENTLINT_RECEIPTS_DIR", str(location))
    assert impact(repo)["evidence_sources"][0]["status"] == "unavailable"
    assert explain(repo)["reason"] == "unobserved"
