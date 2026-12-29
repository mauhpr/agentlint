"""An async signature can be required even when the implementation is immediate."""

import pytest

from agentlint.packs.python import async_protocols
from agentlint.packs.python.no_unnecessary_async import NoUnnecessaryAsync
from tests.packs.test_python_post import _ctx


def check(source):
    context = _ctx("Write", {"file_path": "lib/reader.py", "content": source})
    return NoUnnecessaryAsync().evaluate(context)


EXAMPLE = """from typing import Protocol

class Source(Protocol):
    async def fetch(self, key: str) -> str: ...

class Local:
    async def fetch(self, key: str) -> str:
        return key

async def show(src: Source) -> str:
    return await src.fetch("title")

result = show(Local())
"""


@pytest.mark.parametrize(
    "source",
    [
        EXAMPLE,
        EXAMPLE.replace("show(Local())", "show(src=Local())"),
        EXAMPLE.replace("src: Source", 'src: "Source"'),
        EXAMPLE.replace("from typing import Protocol", "import typing as t").replace(
            "(Protocol)", "(t.Protocol)"
        ),
        EXAMPLE.replace("typing import Protocol", "typing_extensions import Protocol as P").replace(
            "(Protocol)", "(P)"
        ),
        EXAMPLE.replace("class Local:", "class Local(Source):").split("async def show")[0],
    ],
)
def test_matching_async_contract_with_local_evidence(source):
    assert not check(source)


def test_same_name_never_clears_an_unrelated_method_or_function():
    other = (
        EXAMPLE
        + """
class Standalone:
    async def fetch(self, key: str) -> str:
        return key

async def fetch():
    return 10
"""
    )
    findings = check(other)
    assert [item.line for item in findings] == [16, 19]
    assert "Source" in findings[0].suggestion
    assert "Source" not in findings[1].suggestion


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("src: Source", "src: Other"),
        ("await src.fetch", "await other.fetch"),
        ("return await src.fetch", "async def nested(): return await src.fetch"),
        ("return await src.fetch", "return src.fetch"),
        ("result = show(Local())", "result = show(Remote())"),
        ("result = show(Local())", "result = show(*instances)"),
        ("result = show(Local())", "result = something.show(Local())"),
        ("result = show(Local())", "result = show()"),
        ("result = show(Local())", "def outside(show): return show(Local())"),
        ("class Local:", "class Local:\n    pass\nclass Local:"),
        ("class Local:", "class Local:\n    async def fetch(self, key: str) -> str: return key"),
        ("def fetch(self, key: str) -> str:\n", "def fetch(self, key: int) -> str:\n"),
        ("def fetch(self, key: str) -> str:\n", "def fetch(self, key: str) -> int:\n"),
        ("class Source(Protocol):", "class Source(Protocol):\n    async def close(self): ..."),
        ("from typing import Protocol", "from app import Protocol"),
    ],
)
def test_uncertain_contract_keeps_the_local_method(before, after):
    changed = EXAMPLE.replace(before, after)
    assert changed != EXAMPLE
    assert any("fetch()" in v.message for v in check(changed))


def test_contract_without_a_local_caller_keeps_one_shared_caution():
    source = """from typing import Protocol
class Channel(Protocol):
    async def read(self) -> str: ...
    async def close(self) -> None: ...

class Buffer:
    async def read(self) -> str:
        return ""
    async def close(self) -> None:
        self.closed = True
"""
    issues = check(source)
    assert [issue.line for issue in issues] == [7, 9]
    [suggestion] = {issue.suggestion for issue in issues}
    assert "Channel" in suggestion and "callers" in suggestion


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("class Source(Protocol):", "Protocol = other\nclass Source(Protocol):"),
        ("class Source(Protocol):", "class Source(Protocol):\n    required_id: int"),
        ("class Source(Protocol):", "class Source(Protocol):\n    @staticmethod"),
        ("class Local:", "class Local:\n    @external"),
        ("class Source(Protocol):", "class Source(Protocol):\n    async def fetch(self): ..."),
        ("return await src.fetch", "return await 'src'.fetch"),
        ("return await src.fetch", "return await fetch"),
        ("return await src.fetch", "src = other\n    return await src.fetch"),
        ("show(Local())", "show(Local(), src=Other())"),
    ],
)
def test_ambiguous_or_dynamic_usage_does_not_hide_the_method(before, after):
    changed = EXAMPLE.replace(before, after)
    assert changed != EXAMPLE
    assert any("fetch()" in item.message for item in check(changed))


def test_direct_await_requires_a_concrete_implementation_and_matching_protocol():
    source = EXAMPLE.split("async def show")[0]
    assert not check(source + "async def main(): return await Local().fetch('page')")
    assert check(source + "async def main(): return await Unrelated().fetch('page')")


def test_signature_comparison_failure_cannot_clear_a_finding(monkeypatch):
    def fail(function):
        raise RecursionError

    monkeypatch.setattr(async_protocols, "_signature", fail)
    [finding] = check(EXAMPLE)
    assert finding.line == 7 and "fetch()" in finding.message


def test_repeated_structural_matches_preserve_an_explicit_contract():
    example = (
        EXAMPLE + "\nclass Other(Protocol):\n    async def fetch(self, key: str) -> str: ...\n"
    )
    assert not check(example)
