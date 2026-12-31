"""Docs stay in sync with the code: generated pages, rule coverage, links."""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _gen_docs():
    spec = importlib.util.spec_from_file_location("gen_docs", ROOT / "scripts" / "gen_docs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_docs_are_current():
    assert _gen_docs().main(["--check"]) == 0, "Run: uv run python scripts/gen_docs.py"


def test_every_rule_has_a_section():
    from agentlint.packs import PACK_MODULES, load_rules

    text = (ROOT / "docs" / "rules.md").read_text()
    missing = [r.id for r in load_rules(list(PACK_MODULES)) if f"### `{r.id}`" not in text]
    assert missing == []


def _slug(heading: str) -> str:
    """GitHub-style heading anchor."""
    text = heading.strip().lower()
    text = re.sub(r"[`*~]", "", text)
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_code = False
    for line in path.read_text().splitlines():
        if line.startswith("```"):
            in_code = not in_code
        if in_code:
            continue
        match = re.match(r"^#{1,6}\s+(.*)$", line)
        if match:
            slug = _slug(match.group(1))
            n = counts.get(slug, 0)
            counts[slug] = n + 1
            anchors.add(slug if n == 0 else f"{slug}-{n}")
    return anchors


_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def _markdown_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [ROOT / p for p in [*out, *untracked] if (ROOT / p).exists()]


def test_relative_links_and_anchors_resolve():
    broken = []
    for path in _markdown_files():
        in_code = False
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if line.startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            for target in _LINK.findall(line):
                if re.match(r"^[a-z]+:", target) or target.startswith("<"):
                    continue
                file_part, _, anchor = target.partition("#")
                dest = (path.parent / file_part).resolve() if file_part else path
                if not dest.exists():
                    broken.append(f"{path.relative_to(ROOT)}:{number} -> {target}")
                elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
                    broken.append(f"{path.relative_to(ROOT)}:{number} -> {target} (no anchor)")
    assert broken == []


def test_documented_subagent_notice_matches_hook():
    from agentlint.packs.autopilot.subagent_safety_briefing import _SAFETY_MESSAGE

    page = (ROOT / "docs/subagent-safety.md").read_text()
    assert _SAFETY_MESSAGE in " ".join(page.split())


def test_llms_index_covers_published_guides():
    docs = ROOT / "docs"
    base = "https://mauhpr.github.io/agentlint/"
    targets = {
        url.removeprefix(base)
        for url in _LINK.findall((docs / "llms.txt").read_text())
        if url.startswith(base) and "#" not in url
    }
    pages = {path.relative_to(docs) for path in docs.rglob("*.md")}
    expected = {
        "" if path == Path("README.md") else path.with_suffix("").as_posix() + "/"
        for path in pages
        if path.parts[0] not in {"plans", "overrides"}
    }
    assert targets == expected


def test_ci_installations_use_current_engine():
    from agentlint import __version__

    pins = re.findall(r"agentlint==([^\s`]+)", (ROOT / "docs" / "ci.md").read_text())
    assert pins and set(pins) == {__version__}


def test_documented_machine_readable_examples(tmp_path):
    """Check snippets as data. Never execute commands or import code from Markdown."""
    import ast
    import json
    import textwrap
    import tomllib

    import yaml

    from agentlint.config import load_config
    from agentlint.packs.universal.cli_integration import validate_commands

    fence = re.compile(r"^( *)```(json|toml|yaml|python)\n(.*?)^\1```[ \t]*$", re.M | re.S)
    for path in [ROOT / "README.md", ROOT / "SECURITY.md", *(ROOT / "docs").rglob("*.md")]:
        text = path.read_text()
        for match in fence.finditer(text):
            _, lang, body = match.groups()
            code = textwrap.dedent(body)
            line = text.count("\n", 0, match.start()) + 1
            try:
                if lang == "python":
                    ast.parse(code)
                elif lang == "json":
                    json.loads(code)
                elif lang == "toml":
                    tomllib.loads(code)
                else:
                    documents = list(yaml.safe_load_all(code))
                    for item in documents:
                        if not isinstance(item, dict) or not item.keys() & {
                            "stack",
                            "severity",
                            "packs",
                            "projects",
                            "rules",
                            "evidence",
                            "exceptions",
                            "circuit_breaker",
                            "workspace",
                        }:
                            continue
                        (tmp_path / "agentlint.yml").write_text(code)
                        config = load_config(str(tmp_path), strict=True)
                        validate_commands(config.rules.get("cli-integration", {}))
            except (ValueError, SyntaxError, yaml.YAMLError) as exc:
                raise AssertionError(f"{path.relative_to(ROOT)}:{line} invalid {lang}") from exc


def test_sample_policy_keeps_detection_and_supports_its_documented_override(tmp_path):
    from agentlint.config import load_config

    sample = (ROOT / "agentlint.yml.example").read_text()
    policy = tmp_path / "agentlint.yml"
    policy.write_text(sample)
    config = load_config(str(tmp_path), strict=True)
    assert config.packs == ["universal", "quality"]
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "package.json").write_text('{"dependencies":{"react":"latest"}}')
    detected = load_config(str(tmp_path), strict=True)
    assert {"python", "frontend", "react"} <= set(detected.packs)
    assert not detected.packs_explicit
    block = re.search(r"^# rules:\n(?:#  .*\n)+", sample, re.M)[0]
    policy.write_text(sample.replace(block, block.replace("# ", "")))
    edited = load_config(str(tmp_path), strict=True)
    assert edited.rules["max-file-size"]["limit"] == 300
    assert edited.packs == detected.packs
