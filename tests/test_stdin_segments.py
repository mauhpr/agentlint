"""Shell examples are parser input only."""

import pytest

from agentlint.models import Severity
from tests.test_awk_writes import evaluate
from tests.test_session_storage import invoke

XML_READ = """python3 -I - <<'PY'
from xml.etree import ElementTree as ET
assert ET.parse('file.xml').getroot() is not None
PY"""


@pytest.mark.parametrize("platform", ["codex", "claude"])
@pytest.mark.parametrize(
    "suffix,reason",
    [
        ("", None),
        ("\ngit status --short", None),
        ("\ncp old /tmp/checked.mp4", None),
        ("\ncp old public/movie.mp4", "via cp"),
        ('\ncp old "$target"', "unresolved destination"),
    ],
)
def test_xml_stdin_followed_by_a_second_operation(tmp_path, platform, suffix, reason):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    result = invoke(tmp_path, platform, XML_READ + suffix)
    if reason:
        assert result["permissionDecision"] == "deny"
        message = result["permissionDecisionReason"]
        assert "segment 2, line 5" in message and reason in message
        assert "file.xml" not in message and "$target" not in message
    else:
        assert "permissionDecision" not in result


@pytest.mark.parametrize(
    "tail,fragment",
    [
        ("\ngit status\necho x > destination", "segment 3, line 6"),
        ("\ncp old /tmp/out; cp /tmp/out new.py", "segment 3, line 5"),
        ("\ncp old $(private_lookup)", "substitution"),
        ("\npython - <<'PY'\nprint(2)\nPY", "additional heredoc"),
        ("\n$runner arg", "unverified command"),
        ("\n(unknown", "unsupported shell syntax"),
        ("\nsh -c 'echo text > maintained.py'", "redirect"),
    ],
)
def test_unknown_tail_stays_blocked_with_redacted_location(tail, fragment):
    [issue] = evaluate(XML_READ + tail)
    assert issue.severity == Severity.ERROR and fragment in issue.message
    assert "private_lookup" not in repr(issue)
    assert issue.line == (6 if "line 6" in fragment else 5)


@pytest.mark.parametrize(
    "command",
    [
        XML_READ.replace("'PY'", "PY"),
        XML_READ.replace("assert ET", "open('out','w'); assert ET"),
        XML_READ.replace("<<'PY'", "<<'PY' > maintained.py"),
        XML_READ.replace("<<'PY'", "<<'PY' && cp old out"),
        XML_READ.replace("<<'PY'", "<<'PY' <<'LATER'"),
        XML_READ.removesuffix("PY"),
        XML_READ.replace("<<'PY'", "<<'PY' | bash"),
        "cat <<'DOC' > maintained.txt\nread\nDOC",
    ],
)
def test_status_never_exempts_first_segment(command):
    assert evaluate(command + "\ngit status")


@pytest.mark.parametrize(
    "command",
    [
        "cp video.MP4 public/",
        "cp in export.webm",
        "mv tmp assets/title.woff2",
        "cp in out.ttf",
        "cp in out.PNG",
        "cat source > dist/music.mp3",
        'cp video.mp4 "$dir"',
    ],
)
def test_binary_asset_guidance_offers_reviewed_import_without_text_patch(command):
    [issue] = evaluate(command)
    assert issue.severity == Severity.ERROR
    assert "trusted renderer" in issue.suggestion and "binary import" in issue.suggestion
    assert "apply_patch" not in issue.suggestion


def test_regular_text_copies_keep_text_guidance():
    [issue] = evaluate("cp in notes.md")
    assert "apply_patch" in issue.suggestion
