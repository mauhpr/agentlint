"""Compare one static prediction per component with independent visible-text observations."""

import hashlib
import json
from itertools import product
from pathlib import Path

import pytest

from agentlint.models import HookEvent, RuleContext
from agentlint.packs.react.react_empty_state import ReactEmptyState

HERE = Path(__file__).parent
RAW = (HERE / "cases.json").read_text(encoding="utf-8")
CASES = json.loads(RAW)
COMPONENTS = CASES["components"]
STATES = list(product(CASES["items"], CASES["expanded"]))
OBSERVATIONS = json.loads((HERE / "observations.json").read_text(encoding="utf-8"))
BLANK = OBSERVATIONS["blank"]


def test_recording_matches_inputs():
    assert OBSERVATIONS["sha256"] == hashlib.sha256(RAW.encode()).hexdigest()
    assert COMPONENTS.keys() == BLANK.keys()
    assert len(COMPONENTS) == len(set(COMPONENTS.values())) == 76
    assert len(STATES) == 12
    for name, vector in BLANK.items():
        assert len(vector) == len(STATES) and set(vector) <= {".", "B"}, name


def test_alias_mutation_changes_only_singleton_views():
    # Each render needs fresh rows. Popping a shared array would corrupt later controls.
    assert (
        COMPONENTS["alias-pop"].replace("other.pop()", "other.reverse()")
        == COMPONENTS["alias-reverse"]
    )
    for (rows, _), pop, reverse in zip(
        STATES, BLANK["alias-pop"], BLANK["alias-reverse"], strict=True
    ):
        assert (pop == "B") == (len(rows) == 1)
        assert reverse == "."


@pytest.mark.parametrize(
    "alias, copy",
    [
        ("alias-source-pop", "slice-source-pop"),
        ("reverse-alias-pop", "reverse-copy-pop"),
        ("sort-alias-splice", "sort-copy-splice"),
        ("member-alias-clear", "member-copy-clear"),
        ("wrapped-receiver", "wrapped-copy"),
        ("chain-mutation", "chain-copy"),
        ("var-shadow", "var-guard"),
        ("conditional-direct", "conditional-length"),
        ("conditional-child", "fixed-sibling"),
        ("nullable-child", "nonnullable-child"),
        ("optional-hidden", "length-hidden"),
        ("parenthesized-null", "parenthesized-visible"),
        ("destructured-alias", "destructured-reverse"),
        ("mutable-alias", "mutable-copy"),
        ("late-pop", "late-reverse"),
    ],
)
def test_mutations_and_conditional_content_have_browser_witnesses(alias, copy):
    assert "B" in BLANK[alias]
    assert set(BLANK[copy]) == {"."}


@pytest.mark.parametrize("name", COMPONENTS)
def test_react_empty_state_matches_rendered_text(name, tmp_path):
    context = RuleContext(
        HookEvent.PRE_TOOL_USE,
        "Write",
        {"file_path": "List.tsx", "content": COMPONENTS[name]},
        str(tmp_path),
    )
    findings = ReactEmptyState().evaluate(context)
    assert not context.analysis.diagnostics
    witnesses = [state for state, marker in zip(STATES, BLANK[name], strict=True) if marker == "B"]
    if witnesses:
        assert not context.analysis.verified
    expected = ["react-empty-state"] if witnesses else []
    assert [finding.rule_id for finding in findings] == expected, f"blank inputs: {witnesses}"
