"""Use source text only. The Python examples are never evaluated."""

import json

import pytest

from tests.packs.test_archive_reads import command
from tests.packs.test_python_file_write import violations
from tests.test_reliable_evaluation import hook

READ = 'from pathlib import Path\ntext = Path("unprinted.txt").read_text()\n'
REPLACE = 'print(text.replace("red", "blue"))'
RENAME = 'text = Path("unprinted.txt")\ntext.replace("moved.txt")'


@pytest.mark.parametrize("adapter", ["claude", "codex"])
@pytest.mark.parametrize("source", [READ + REPLACE, READ + RENAME])
def test_replace_decision_on_both_adapters(tmp_path, adapter, source):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    result = hook(tmp_path, "Bash", {"command": command(source)}, adapter=adapter)
    assert result.exit_code == 0
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") == (source == READ + RENAME)
    assert "unprinted.txt" not in result.output and "moved.txt" not in result.output


@pytest.mark.parametrize(
    "source",
    [
        'text="literal"; ' + REPLACE,
        'text=b"literal"; print(text.replace(b"a", b"b"))',
        READ + REPLACE,
        READ + 'copy=text.replace("red","blue"); print(copy.replace("green","yellow"))',
        'from pathlib import Path; Path("private").read_text().replace("a", "b")',
        'from pathlib import Path as P; src=P(file); text=src.read_text(encoding="utf8"); '
        + REPLACE,
        'import pathlib as p; source=p.Path("private"); raw=source.read_text(); text=raw; '
        + REPLACE,
        "import pathlib; src=pathlib.Path(file); text=src.read_text().strip().lower(); " + REPLACE,
        "from pathlib import Path; raw=Path(file).name; text=raw; " + REPLACE,
    ],
)
def test_proven_string_receiver_in_inline_and_heredoc(source):
    assert not violations(command(source))
    assert not violations("python3 -I - <<'PY'\n" + source + "\nPY")
    assert violations(command(source) + " > maintained.txt")


@pytest.mark.parametrize(
    "source",
    [
        READ + RENAME,
        READ + "text = unknown\n" + REPLACE,
        READ + "def f(text):\n    " + REPLACE,
        READ + "for text in other:\n    " + REPLACE,
        READ + "try: pass\nexcept Error as text:\n    " + REPLACE,
        READ + "match value:\n    case {**text}:\n        " + REPLACE,
        READ + "del text\n" + REPLACE,
        READ + "from other import *\n" + REPLACE,
        READ + "from other import text\n" + REPLACE,
        READ + "setattr(Path, 'read_text', other)\n" + REPLACE,
        READ + "Path.read_text = other\n" + REPLACE,
        READ + 'print(text.replace("a", open("private","w")))',
        READ + 'print(text.replace("a", Path("private").replace("out")))',
        READ + 'print(text.replace("a","b")); open("file", "w")',
        'from pathlib import Path; text = Path("a"); copy=text; copy.replace("b")',
        'from other import Path; text=Path("a").read_text(); ' + REPLACE,
        'from pathlib import Path; Path=lookup; text=Path("a").read_text(); ' + REPLACE,
        'from pathlib import Path; text=Path("a").read_text().unknown(); ' + REPLACE,
        "text=handle.read_text(); " + REPLACE,
        'text=other; other="literal"; ' + REPLACE,
        "text=text; " + REPLACE,
        'print(text.replace("red", "blue")); text="literal"',
        'text="x"; text=unknown; alias=text; alias.replace("out")',
    ],
)
def test_reassignment_shadowing_and_nested_writes_stay_blocked(source):
    assert violations(command(source))
    assert violations("python3 -I - <<'PY'\n" + source + "\nPY")
