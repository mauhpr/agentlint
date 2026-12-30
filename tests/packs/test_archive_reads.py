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
        'import gzip; config.ready = True; gzip.open("input").read()',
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


ZIP = 'import zipfile\nwith zipfile.ZipFile("private.zip") as data:\n    '
STREAM = ZIP + 'with data.open("private.txt") as stream:\n        print(stream.read(4))'
CREATE = 'import zipfile\nwith zipfile.ZipFile("private.zip", "w") as z:\n    z.writestr("a", b"b")'


@pytest.mark.parametrize("adapter", ["codex", "claude"])
@pytest.mark.parametrize("source", [STREAM, CREATE])
def test_zip_stream_and_creation_on_both_adapters(tmp_path, adapter, source):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    stdin = "python3 -I -B - <<'PY'\n" + source + "\nPY"
    result = hook(tmp_path, "Bash", {"command": stdin}, adapter=adapter)
    assert result.exit_code == 0
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") == (source == CREATE)
    if source == CREATE:
        assert "Confirmed Python file write" in result.output
        assert "ZipFile" in result.output
    assert "private." not in result.output
    assert not list(tmp_path.glob("private*"))


@pytest.mark.parametrize(
    "source",
    [
        ZIP + 'print(data.namelist(), data.read("item"))',
        STREAM,
        ZIP + 'print(data.open("item", "r").read())',
        ZIP + "for name in data.namelist():\n        print(data.open(name).read(4))",
        'import zipfile as z; f = z.ZipFile("x", "r"); print(f.open("item", "r").read())',
        'from zipfile import ZipFile as Z; f=Z(file=path, mode="r"); g=f; g.open(name=member)',
        'from zipfile import ZipFile; print(ZipFile(path).open(key, mode="r").read())',
        'from zipfile import ZipFile\nwith ZipFile("x", mode="r") as z:\n    z.open("y", mode="r")',
        "import zipfile\nwith zipfile.ZipFile(path) as z, z.open(member) as f:\n    print(f.read(4))",
        'import zipfile\nwith zipfile.ZipFile("x"):\n    pass',
    ],
)
def test_zip_stream_read_modes_and_members(source):
    assert not violations(command(source))
    assert not violations("python3 -I - <<'PY'\n" + source + "\nPY")


@pytest.mark.parametrize(
    "source",
    [
        CREATE,
        'import zipfile as z; z.ZipFile("private", mode="a")',
        'from zipfile import ZipFile as Z; Z(file="private", mode="x")',
        'from zipfile import PyZipFile as Archive; Archive("private", "w")',
        'import zipfile; zipfile.PyZipFile("private").writepy("private")',
        'import zipfile; zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED)',
        'import zipfile; zipfile.ZipFile("private","a").open("item")',
        ZIP + 'data.open("private", "w")',
        ZIP + 'data.open("r", mode="w")',
        ZIP + 'data.writestr("private", b"x")',
        ZIP + 'data.write("private")',
        ZIP + 'data.extract("private")',
        ZIP + 'data.extractall("private")',
    ],
)
def test_known_zip_mutation_identifies_api_and_redacts_values(source):
    [issue] = violations(command(source))
    assert "Confirmed Python file write" in issue.message
    assert "ZIP" in issue.suggestion
    assert "private" not in repr(issue)


@pytest.mark.parametrize(
    "source",
    [
        'import zipfile; zipfile.ZipFile("private", selected)',
        'import zipfile; zipfile.ZipFile("private", mode="rb")',
        'import zipfile; zipfile.ZipFile("private", "r", mode="w")',
        'import zipfile; zipfile.ZipFile("private", **options)',
        "import zipfile; zipfile.ZipFile(*args)",
        'import zipfile; make = zipfile.ZipFile; make("private", "w")',
        'from zipfile import ZipFile as Z; from other import C as Z; Z("private","w")',
        'from .zipfile import ZipFile; ZipFile("private", "r")',
        'import zipfile as z; z.ZipFile = other; z.ZipFile("private")',
        'import zipfile; from other import *; zipfile.ZipFile("private")',
        'import zipfile; zipfile=custom; zipfile.ZipFile("private")',
        'from zipfile import ZipFile; ZipFile = fake; ZipFile("private")',
        'obj.open("r", "w")',
        'import zipfile; unknown.extractall("private")',
        'import zipfile; f=zipfile.ZipFile("x"); f=other; f.open("r","w")',
        ZIP + 'data.open("r", "w", mode="r")',
        ZIP + 'data.open("r", **options)',
        ZIP + 'data.open("r", selected)',
        ZIP + 'data.open("r", "rb")',
        ZIP + 'data.open(name="x", file="other")',
        ZIP + 'data.open("a", open("private", "w"))',
        ZIP + 'data=other\n    data.open("r","w")',
        ZIP + 'save=data.writestr\n    save("private", b"")',
        ZIP + 'def f(data):\n        data.open("r","w")',
        ZIP + 'pass\ndata.open("r","w")',
    ],
)
def test_uncertain_zip_use_does_not_gain_a_read_exemption(source):
    [issue] = violations(command(source))
    assert "Cannot classify" in issue.message
    assert "private" not in repr(issue)


def test_archive_mode_guidance_and_unrelated_writes():
    [issue] = violations(command(ZIP + 'data.open("item", mode=unknown)'))
    assert "'r'" in issue.suggestion and "'rb'" not in issue.suggestion
    assert violations(command(STREAM) + " > maintained.txt")
    assert violations(command(STREAM + '\nopen("private.txt", "w")'))
    assert violations("python3 -X dev -c " + shlex.quote(CREATE))
    assert violations(command(ZIP + 'data.open(lookup.write_text("out"))'))
    assert violations(command('open("file", "w", mode="r")'))


def test_zip_member_reference_is_unresolved_and_gets_zip_guidance():
    [issue] = violations(command(ZIP + 'lookup=data.open\n    lookup("item", "w")'))
    assert "Cannot classify" in issue.message
    assert "ZIP" in issue.suggestion and "'rb'" not in issue.suggestion
