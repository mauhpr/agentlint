"""Classify archive reads as syntax only. Never run a sample or open its path."""

import json
import shlex

import pytest

from tests.packs.test_python_file_write import violations
from tests.test_reliable_evaluation import hook

READS = [
    'import gzip; print(gzip.open("private.gz", "rb").read())',
    'import gzip; print(gzip.open("private.gz", mode="rb").read())',
    'import tarfile; print(tarfile.open("private.tgz", "r:gz").getnames())',
    'import tarfile; print(tarfile.open("private.tgz", mode="r:gz").getnames())',
]


def command(source):
    return "python3 -I -c " + shlex.quote(source)


@pytest.mark.parametrize("adapter", ["claude", "codex"])
@pytest.mark.parametrize(
    "source",
    READS
    + [
        'import gzip; gzip.open("private.gz", "wb")',
        'import tarfile; tarfile.open("private.tgz", mode="w:gz")',
        READS[0] + '; open("private.txt", "w")',
        READS[2] + '; output.write_text("private")',
    ],
)
def test_read_only_archive_inspection_on_both_adapters(tmp_path, adapter, source):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    result = hook(tmp_path, "Bash", {"command": command(source)}, adapter=adapter)
    assert result.exit_code == 0
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") == (source not in READS)
    assert "private." not in result.output
    assert not list(tmp_path.glob("private*"))


@pytest.mark.parametrize(
    "source",
    [
        'from gzip import open as load; load(filename="input", mode="rt").read()',
        'import gzip as g; g.open("input").read()',
        'from tarfile import open as archive; archive(name="input").getnames()',
        'import tarfile as t; t.open("input", mode="r:*").getnames()',
        'import tarfile as t; t.open("input", "r|xz").getmembers()',
        'import tarfile; seen=set(); data=tarfile.open("input.tar","r"); seen.add(data.getnames()[0])',
        'from gzip import decompress, open as read; read("input", mode="rb").read()',
        'from tarfile import open as load; load("input.tar", "r").extractfile("name").read()',
        'import gzip\nwith gzip.open("input", "rb") as f:\n    print(f.read())',
    ],
)
def test_imported_archive_signatures_work_in_both_python_inputs(source):
    assert not violations(command(source))
    assert not violations("python3 -I - <<'PY'\n" + source + "\nPY")


@pytest.mark.parametrize(
    "source",
    [
        'gzip.open("private", mode="rb")',
        'import external as gzip; gzip.open("private", mode="rb")',
        'import external as gzip; gzip.open(filename="private", mode="rb")',
        'from gzip import open as read; from other import func as read; read("private", "rb")',
        'import gzip as g; import io as g; g.open("private", "rb")',
        'import gzip; gzip = other; gzip.open("private", mode="rb")',
        'import gzip; gzip.open = other; gzip.open("private", "rb")',
        'import tarfile; from other import *; tarfile.open("private","r:gz")',
        'from .gzip import open as read; read("private", "rb")',
        'from gzip import open as read; read = unknown; read("private", "rb")',
        'import other as a; import gzip as a; a.open("private", "rb")',
        'import tarfile as t; import gzip as t; t.open("private", "rb")',
        'gzip.open("private","rb"); import gzip',
        'def f(gzip):\n    return gzip.open("private", "rb")\nimport gzip',
        'import gzip; setattr(gzip,"open",other); gzip.open("private", "rb")',
        'import gzip; gzip.open(path, "rb")',
        'import gzip; gzip.open(f"{name}.gz", mode="rt")',
        'import gzip; gzip.open("private", "rb", mode="wb")',
        'import gzip; gzip.open("private", "wb", mode="rb")',
        'import gzip; gzip.open("private", mode=selected)',
        'import gzip; gzip.open("private", "r:gz")',
        'import gzip; gzip.open("private", *args)',
        'import gzip; gzip.open("private", **options)',
        'import gzip; gzip.open("private", "rb", 1)',
        'import gzip; gzip.open(filename="private", mode="r+")',
        'import tarfile; tarfile.open(name="private", fileobj=other, mode="r")',
        'import tarfile; tarfile.open("private", name="other")',
        'import tarfile; tarfile.open("private", "r:bad")',
        'import tarfile; tarfile.open("private", mode="x")',
        'from tarfile import open as t; t("private", "a")',
        'import tarfile; tarfile.open("private", "r:gz").extractall()',
        'import tarfile as t; obj=t.open("private", "r:gz"); obj.extract(member)',
        'from tarfile import open as t; obj=t("private"); obj.addfile(record)',
        'import tarfile; obj=tarfile.open("private","r"); obj.add("private")',
        'import tarfile; tarfile.open("private", "r").add("other")',
        'import tarfile\nwith tarfile.open("private", "r") as obj:\n    obj.add("private")',
        READS[0] + '; import os; os.remove("private")',
        READS[2] + "; import subprocess; subprocess.run(args)",
    ],
)
def test_unresolved_bindings_dynamic_arguments_and_writes_stay_blocked(source):
    [issue] = violations(command(source))
    assert "private" not in issue.message


def test_archive_read_does_not_authorize_an_output_redirect_or_later_command():
    for suffix in (" > output", "; " + command('open("data", "a")')):
        assert violations(command(READS[2]) + suffix)
