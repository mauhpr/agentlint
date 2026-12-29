"""The same source should get the same checks in every supported JS/TS module."""

from pathlib import Path

import pytest

from agentlint.models import HookEvent, RuleContext
from agentlint.packs.quality.naming_conventions import NamingConventions
from agentlint.packs.quality.no_dead_imports import NoDeadImports, _find_unused
from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from agentlint.packs.quality.no_large_diff import NoLargeDiff
from agentlint.packs.universal.drift_detector import DriftDetector
from agentlint.packs.universal.no_debug_artifacts import NoDebugArtifacts
from agentlint.packs.universal.no_vulnerable_import import _extract_imports
from agentlint.packs.universal.test_with_changes import TestWithChanges as ChangesRule
from tests.test_ci import GitRepo

MODULES = ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts")
ES = ("js", "jsx", "ts", "tsx", "mjs", "mts")
GUARD = "function run() {\n  try { return task() }\n  catch (error) { return null }\n}\n"
BARE = "function run() {\n  return task()\n}\n"
BODY = "run()\n" * 201


def stage(root, files):
    for name, content in files.items():
        (root / name).write_text(content)
    GitRepo().git(root, "add", ".")


def test_module_finding_parity_for_the_index_and_a_committed_range(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={f"run.{ext}": GUARD for ext in MODULES},
        config="packs: [universal, quality]\n",
    )
    controls = {
        **{f"run.{ext}": GUARD.replace("null", "false") for ext in MODULES},
        **{f"batch.{ext}": "run()\n" * 200 for ext in MODULES},
        **{f"load.{ext}": "import { item } from './items.js'\nexport default item\n" for ext in ES},
    }
    stage(tmp_path, controls)
    good = repo.scan(tmp_path, "--staged", "--require-complete")
    assert good["files_evaluated"] == 22 and good["violations"] == []
    stage(
        tmp_path,
        {
            **{f"run.{ext}": BARE for ext in MODULES},
            **{f"batch.{ext}": BODY for ext in MODULES},
            **{
                f"load.{ext}": "import { item } from './items.js'\nexport default 1\n" for ext in ES
            },
        },
    )
    staged = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Module changes")
    stage(tmp_path, controls)
    committed = repo.scan(
        tmp_path, "--diff", "HEAD^...HEAD", "--review-scope", "--require-complete"
    )
    for result in (staged, committed):
        assert result["files_changed"] == result["files_evaluated"] == 22
        assert not result["analysis_diagnostics"]
        expected = {
            **{f"run.{ext}": "no-error-handling-removal" for ext in MODULES},
            **{f"batch.{ext}": "no-large-diff" for ext in MODULES},
            **{f"load.{ext}": "no-dead-imports" for ext in ES},
        }
        assert len(result["violations"]) == len(expected)
        assert {Path(v["file_path"]).name: v["rule_id"] for v in result["violations"]} == expected
    assert staged["violations"] == committed["violations"]


def test_commonjs_uses_local_bindings_in_the_index_and_committed_tip(tmp_path):
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [quality]\n")
    used = {
        "read.cjs": "const {read: load} = require('./store'); module.exports = load\n",
        "read.cts": "import store = require('./store'); export = store\n",
    }
    unused = {
        "read.cjs": "const {read: load} = require('./store'); module.exports = 1\n",
        "read.cts": "import store = require('./store'); export = 1\n",
    }
    stage(tmp_path, used)
    assert not repo.scan(tmp_path, "--staged", "--require-complete")["violations"]
    stage(tmp_path, unused)
    staged = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Unused CommonJS bindings")
    stage(tmp_path, used)
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--require-complete")
    assert staged["violations"] == committed["violations"]
    assert len(committed["violations"]) == 2
    assert {v["message"].split()[-1] for v in committed["violations"]} == {"load", "store"}
    assert all(v["rule_id"] == "no-dead-imports" for v in committed["violations"])


def write(name, *, before=GUARD, after=BARE, config=None):
    return RuleContext(
        event=HookEvent.POST_TOOL_USE,
        tool_name="Write",
        project_dir="/repo",
        tool_input={"file_path": name, "content": after},
        file_content_before=before,
        file_content=after,
        config=config or {},
    )


def test_extensionless_source_preserves_the_default_but_respects_an_explicit_list():
    rule = NoLargeDiff()
    case = write("build", before="", after=BODY)
    assert rule.evaluate(case)
    case.config[rule.id] = {"extensions": [".mjs"]}
    assert not rule.evaluate(case)
    case.config[rule.id] = {"extensions": [""]}
    assert rule.evaluate(case)


@pytest.mark.parametrize("suffix", MODULES)
def test_policy_and_exemptions(suffix):
    filename = "batch." + suffix
    size = NoLargeDiff()
    assert size.evaluate(write(filename, before="", after=BODY))
    assert size.evaluate(write(filename, before=BODY, after=""))
    assert not size.evaluate(
        write(filename, before="", after=BODY, config={size.id: {"extensions": [".py"]}})
    )
    assert not size.evaluate(write("db/migrate/" + filename, before="", after=BODY))
    assert not size.evaluate(write("batch.test." + suffix, before="", after=BODY))
    assert size.evaluate(
        write(
            "batch.test." + suffix,
            before="",
            after=BODY,
            config={size.id: {"exempt_test_files": False}},
        )
    )
    guards = NoErrorHandlingRemoval()
    assert guards.evaluate(write(filename))
    assert guards.evaluate(write(filename, before="get().catch(handle)", after="get()"))
    assert not guards.evaluate(write("batch.spec." + suffix))
    assert not guards.evaluate(write(filename, after=GUARD))
    assert not guards.evaluate(write(filename, config={guards.id: {"enabled": False}}))
    imports = NoDeadImports()
    source = (
        "const item = require('./items')"
        if suffix in ("cjs", "cts")
        else "import item from './items'"
    )
    ignored = write("index." + suffix, after=source, config={imports.id: {"grace_period": False}})
    assert not imports.evaluate(ignored)
    ignored.config[imports.id]["ignore_files"] = []
    assert imports.evaluate(ignored)
    live = write(filename, after=source)
    assert not imports.evaluate(live)
    assert imports.evaluate(live)
    assert not imports.evaluate(
        write(
            filename,
            after=source,
            config={imports.id: {"grace_period": False, "ignore_files": [filename]}},
        )
    )


@pytest.mark.parametrize("suffix", ["mjs", "mts", "cjs", "cts"])
def test_module_naming_policy(suffix):
    rule = NamingConventions()
    filename = "format-rate." + suffix
    [notice] = rule.evaluate(write(filename, before=None))
    assert "formatRate." + suffix in notice.suggestion
    assert not rule.evaluate(
        write(filename, before=None, config={rule.id: {"typescript": "kebab-case"}})
    )
    assert not rule.evaluate(write("format-rate.test." + suffix, before=None))
    assert not rule.evaluate(write("migrations/" + filename))
    config = {rule.id: {"typescript": "kebab-case"}}
    [notice] = rule.evaluate(write("formatRate." + suffix, before=None, config=config))
    assert filename in notice.suggestion
    [notice] = rule.evaluate(write("---." + suffix, before=None))
    assert "example." + suffix in notice.suggestion


@pytest.mark.parametrize("ext", ["cjs", "cts", "js", "ts"])
@pytest.mark.parametrize(
    ("source", "missing"),
    [
        ("const api = require('api');", ["api"]),
        ("let api = require('./client'); api.run()", []),
        ("var {read, save: store} = require('./file'); module.exports = {store}", ["read"]),
        ("const {read: load, save} = require('./file'); load()", ["save"]),
        ("const {read: load} = require('./file'); read()", ["load"]),
        ("const {read, save} = require('./file'); module.exports = { read, save }", []),
        ("require('setup'); module.exports = require('./file')", []),
        ("const _unused = require('setup')", []),
        ("const variable = require(moduleName)", []),
        ("// const ignored = require('demo')", []),
        ("const sample = \"const demo = require('example')\"", []),
        ("/*\nconst ignored = require('example')\n*/", []),
    ],
)
def test_static_commonjs_bindings(ext, source, missing):
    assert _find_unused("file." + ext, source) == missing


@pytest.mark.parametrize(
    ("ext", "source", "missing"),
    [
        ("cts", "import tools = require('./lib')", ["tools"]),
        ("mts", "import type { Token as Key } from './types'\nexport type ID = Key", []),
        ("mjs", "import {\n foo as load,\n item,\n} from './data'\nload()", ["item"]),
        ("mjs", "import { value } from './data'; use(value)", []),
        ("mts", "import { type Item, run } from './data'\nrun()", ["Item"]),
        ("mjs", "import './setup'", []),
        ("mjs", "import * as fmt from './fmt'", ["fmt"]),
        ("mjs", "import Demo, {value as val} from './items'\nDemo(val)", []),
        ("mjs", "import { $foo } from './data'\nconsole.log($foo)", []),
        ("mjs", "import { value } from './data'\nconsole.log(`id ${value}`)", []),
        ("mjs", "import { value } from './data'\n// value\nconsole.log('value')", ["value"]),
        ("mjs", "const text = `\nimport item from './data'\n`", []),
        ("mts", "import{ foo, }from 'other'\nexport default 1", ["foo"]),
        ("mts", "import { runtime as run } from 'lib'\nexport { run }", []),
        ("cjs", "const {run: start, ended} = require('./data'); start()", ["ended"]),
        ("mjs", "/*\nimport unused from './example'\n*/", []),
        ("txt", "const item = require('x')", []),
    ],
)
def test_module_bindings(ext, source, missing):
    assert _find_unused("file." + ext, source) == missing


@pytest.mark.parametrize("ext", MODULES)
def test_source_checks_use_the_same_module_families(tmp_path, ext):
    path = tmp_path / ("logic." + ext)
    path.write_text("debugger;\n")
    ctx = write(str(path))
    ctx.project_dir = str(tmp_path)
    ctx.session_state["changed_files"] = [str(path)]
    assert NoDebugArtifacts().evaluate(ctx)
    assert ChangesRule().evaluate(ctx)
    assert _extract_imports("import 'some-package'", str(path)) == [("npm", "some-package")]
    drift = DriftDetector()
    ctx.config[drift.id] = {"extensions": [".py"]}
    drift.evaluate(ctx)
    assert not ctx.session_state.get("edited_files")
    ctx.config.clear()
    drift.evaluate(ctx)
    assert ctx.session_state["edited_files"] == [str(path)]


@pytest.mark.parametrize("ext", MODULES)
@pytest.mark.parametrize(
    "expr,used",
    [
        ('{ util: "x" }', False),
        ("row.util", False),
        ("row?.util", False),
        ("1", False),
        ("'util'", False),
        ("1 // util", False),
        ("name=>util(name)", True),
        ("`id ${util}`", True),
        ('{[util]: "x"}', True),
        ("{util}", True),
        ("{util(){return 1}}", False),
        ("util.value", True),
        ("row?.[util]", True),
        ("`util ${row.util}`", False),
    ],
)
def test_property_names_are_not_local_references(ext, expr, used):
    source = "import { util } from './lib';\nexport const label=" + expr + "\n"
    assert _find_unused("label." + ext, source) == ([] if used else ["util"])


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("export {other as data}", ["data"]),
        ("export {data as renamed}", []),
        ("export {data} from './other'", ["data"]),
        ("export const x=<div data={item} />", ["data"]),
        ("export const x=<span>{data}</span>", []),
    ],
)
def test_import_alias_reference_context(expr, expected):
    assert _find_unused("view.tsx", "import { value as data } from './lib'; " + expr) == expected


def test_incomplete_module_does_not_claim_success():
    ctx = write("logic.mjs", after="import { item } from 'm';\nconst v = (")
    assert not NoDeadImports().evaluate(ctx)
    [issue] = ctx.analysis.diagnostics
    assert issue.status == "skipped" and issue.line == 2 and issue.rule_id == "no-dead-imports"


def test_python_explicit_reexports_only_apply_at_module_scope():
    code = (
        "from .parser import Parser as Parser, Unused as renamed\n"
        "import math as math\n"
        "def f():\n"
        "    from lib import Internal as Internal\n"
        "    return 2\n"
    )
    assert _find_unused("public.py", code) == ["renamed", "Internal"]
