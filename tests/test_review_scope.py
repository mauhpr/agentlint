"""Review scope is opt-in, range-specific and informational at every severity."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from tests.test_ci import GitRepo

git = GitRepo().git


def commit(root, files):
    for path, source in files.items():
        name = root / path
        name.parent.mkdir(parents=True, exist_ok=True)
        name.write_text(source)
    git(root, "add", ".")
    git(root, "commit", "-qm", "fixture")


@pytest.fixture
def root(tmp_path):
    GitRepo()._run_ci(
        tmp_path,
        files={"app.py": "x = 1\n"},
        config="severity: strict\npacks: [universal]\nprojects:\n  src/new/api/: {}\n",
    )
    git(tmp_path, "branch", "trunk")
    return tmp_path


def review(root, base="trunk"):
    args = ["--review-scope", "--diff", f"{base}...HEAD"]
    data = GitRepo().scan(root, *args)
    ordinary = GitRepo().scan(root, *args[1:])
    assert "review_scope" not in ordinary
    scope = data.pop("review_scope")
    assert data == ordinary
    return scope


def test_component_reviews_cover_every_path_and_tip_without_feature_guesses(root):
    git(root, "rm", "app.py")
    (root / "art.mp4").write_bytes(b"binary\0")
    commit(
        root,
        {
            "src/new/api/item.py": "value=1\n",
            "src/new/api/tests/test_item.py": "from item import value\n\ndef test_value(): assert value == 1\n",
            "docs/notes.md": "first\n",
            "views/test-panel.js": "export const value = 42\n",
        },
    )
    git(root, "branch", "middle")
    commit(root, {"docs/notes.md": "second\n"})
    result = GitRepo().scan(root, "--diff", "trunk...HEAD", "--stack-parent", "middle")
    scope = result["review_scope"]
    assert not scope["groups"] and not scope["advisory"]
    first, *rest = scope["component_reviews"]
    assert first["component"] == "src/new/api" and first["source"] == "project"
    assert first["includes_source_and_tests"] and first["file_count"] == 2
    assert all(not row["includes_source_and_tests"] for row in rest)
    assert sorted(p for row in [first, *rest] for p in row["files"]) == scope["ungrouped_files"]
    assert scope["total_count"] == 6
    assert sum(row["finding_count"] for row in [first, *rest]) == len(result["violations"]) > 0
    assert scope["immediate_parent"]["file_count"] == 1
    assert scope["immediate_parent"]["components"] == {"docs": ["docs/notes.md"]}
    assert not scope["immediate_parent"]["files"]
    assert scope["stack"]["ranges"][0]["components"]["."] == ["app.py", "art.mp4"]


def test_review_scope_keeps_every_size_and_existing_finding_expanded(tmp_path):
    GitRepo()._run_ci(tmp_path, config="packs: [quality]\n", files={"prior-file.js": "start()\n"})
    commit(
        tmp_path, {"prior-file.js": "end()\n", **{f"item{i}.js": "run()\n" * 210 for i in range(7)}}
    )
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--diff", "HEAD^...HEAD", "--review-scope"]
    )
    assert text.exit_code == 0, text.output
    assert "prior-file.js" in text.output and "collapsed" not in text.output
    assert all(f"item{i}.js" in text.output for i in range(7))
    assert "tip vs first parent" in text.output and "8 paths" in text.output


def test_stack_uses_immediate_target_and_recomputes_after_retarget(root):
    commit(
        root,
        {
            f"{component}/features/{area}/handler{index}.ts": f"const n = {index};\n"
            for component in ("src/new/api", "mobile/ios", "mobile/android")
            for area in ("messages", "reports")
            for index in range(4)
        },
    )
    git(root, "branch", "parent")
    commit(
        root,
        {
            "src/new/api/feature.ts": "export const ready = true;\n",
            "mobile/ios/features/messages/tests/ComposeTests.swift": "// coverage\n",
            "mobile/android/Main.kt": "// entry\n",
        },
    )
    child = review(root, "parent")
    assert child["advisory"] is None
    assert child["components"] == {
        "src/new/api": {"authored": {"files": 1, "added": 1, "removed": 0}},
        "mobile/ios": {"tests": {"files": 1, "added": 1, "removed": 0}},
        "mobile/android": {"authored": {"files": 1, "added": 1, "removed": 0}},
    }
    retargeted = review(root)
    assert retargeted["base_sha"] != child["base_sha"] and retargeted["tip_sha"] == child["tip_sha"]
    assert set(retargeted["shared_areas"]) == {"messages", "reports"}
    assert set(retargeted["groups"]) == {"messages", "reports"}
    assert "feature directory" in retargeted["groups"]["messages"]["evidence"]
    assert len(retargeted["groups"]["messages"]["files"]) == 12
    assert retargeted["groups"]["messages"]["supporting_files"] == [
        "mobile/ios/features/messages/tests/ComposeTests.swift"
    ]
    assert retargeted["groups"]["reports"]["supporting_files"] == []
    assert retargeted["advisory"]["severity"] == "info"
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(root), "--diff", "trunk...HEAD", "--review-scope"]
    )
    assert text.exit_code == 0 and text.output.count("Consider separate reviews") == 1
    assert "generated clients and tests" in text.output
    assert "src/new/api/features/messages/" in text.output


def test_one_schema_change_with_clients_migrations_and_tests_stays_together(root):
    commit(
        root,
        {
            "api/types.proto": "message Item {}\n",
            "api/migrations/v1.sql": "select 1;\n",
            "api/messages.ts": "const changed = true;\n",
            "mobile/ios/MessagesView.swift": "struct Page {}\n",
            "mobile/android/MessagesScreen.kt": "class Page\n",
            "mobile/android/src/androidTest/kotlin/Payments.kt": "class Fake\n",
            "mobile/ios/UnitTests/Payments.swift": "struct Fake {}\n",
            "api/tests/test_reports.py": "def test_report(): assert report_count() == 2\n",
            "mobile/ios/generated/Reports.swift": "struct Reports {}\n" * 7,
            "mobile/android/Reports.kt": "// Code generated by generator. DO NOT EDIT.\n",
            "mobile/ios/client.generated.swift": "// service\n",
            "clients/Reports.pb.go": "package generated\n",
            "tools/uv.lock": "version = 1\n",
            "tools/package-lock.json": "{}\n",
            "README.md": "Review instructions\n",
        },
    )
    data = review(root)
    assert data["advisory"] is None and list(data["shared_areas"]) == ["messages"]
    components = data["components"]
    assert components["api"]["schemas"]["files"] == components["api"]["migrations"]["files"] == 1
    assert components["mobile/ios"]["generated"] == {"files": 2, "added": 8, "removed": 0}
    assert components["mobile/android"]["tests"]["files"] == 1
    assert components["tools"]["lockfiles"]["files"] == 2
    assert components["."]["support"]["files"] == 1


def test_rename_is_mechanical_and_moved_file_still_scanned(root):
    git(root, "mv", "app.py", "service.py")
    git(root, "commit", "-qm", "rename")
    report = review(root)
    assert report["advisory"] is None
    assert report["components"]["."]["mechanical"]["files"] == 1
    assert report["ungrouped_files"] == ["service.py"]
    assert report["grouped_count"] == 0 and report["total_count"] == 1


@pytest.mark.parametrize("mixed", [True, False])
def test_multiword_support_needs_a_whole_name_or_a_matching_directory(root, mixed):
    features = ["TrailStop", "TrailStopMap", "NativeStopMap"]
    if mixed:
        features.append("Chat")
    implementation = {
        f"mobile/{platform}/{name}.{ext}": f"// {name}\n"
        for name in features
        for platform, ext in (("android", "kt"), ("ios", "swift"))
    }
    supporting = [
        "docs/TrailStop/overview.md",
        "docs/native-stop-map.test.mjs",
        "mobile/ios/tests/TrailStopTest.swift",
        "packages/media/trail-stop.svg",
    ]
    outside = [
        "assets/first-trail.svg",
        "docs/general.md",
        "docs/native-assets.mjs",
        "mobile/ios/Account.swift",
    ]
    if mixed:
        outside += ["docs/chat-trail-stop.md", "assets/trail-stop/chat.svg"]
    commit(root, {**implementation, **dict.fromkeys(supporting + outside, "// note\n")})
    result = review(root)
    assert bool(result["advisory"]) == mixed
    assert result["groups"]["trail stop"]["supporting_files"] == sorted(supporting)
    assert result["ungrouped_files"] == sorted(outside)
    assert result["grouped_count"] == len(implementation) + len(supporting)
    assert result["total_count"] == result["grouped_count"] + len(outside)
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(root), "--diff", "trunk...HEAD", "--review-scope"]
    )
    assert text.exit_code == 0
    assert f"{result['grouped_count']} of {result['total_count']} paths grouped" in text.output
    assert "ungrouped_files" in text.output


@pytest.mark.parametrize("renames", ["true", "false"])
def test_review_partitions_the_git_change_including_skipped_paths(root, renames):
    git(root, "config", "diff.renames", renames)
    commit(root, {"gone.txt": "removed\n", "old name.py": "run()\n"})
    git(root, "branch", "before")
    git(root, "mv", "old name.py", "new name.py")
    (root / "gone.txt").unlink()
    (root / "image.bin").write_bytes(b"\x00\xff")
    commit(
        root,
        {
            "mobile/ios/Chat.swift": "// feature\n",
            "mobile/android/Chat.kt": "// feature\n",
            "docs/chat.md": "docs\n",
            "notes\t1.md": "unassigned\n",
            "mobile/ios/Forms.swift": "// forms\n",
            "mobile/android/Forms.kt": "// forms\n",
        },
    )
    result = review(root, "before")
    reported = [
        name
        for group in result["groups"].values()
        for name in group["files"] + group["supporting_files"]
    ]
    assert len(reported) == result["grouped_count"] == 5
    expected = ["image.bin", "gone.txt", "new name.py", "notes\t1.md"]
    if renames == "false":
        expected.append("old name.py")
    assert result["ungrouped_files"] == sorted(expected)
    assert len(set(reported + expected)) == result["total_count"] == 5 + len(expected)


def test_empty_range_has_an_empty_partition(root):
    result = review(root)
    assert result["ungrouped_files"] == []
    assert result["total_count"] == result["grouped_count"] == 0


def _mobile_change(*, mixed):
    files = {
        "docs/design/trails.mjs": "export const board = 'trails';\n",
        "docs/design/Map.board": "preview\n",
        "mobile/fixtures/trails.json": "[\n" + "1,\n" * 797 + "1\n]\n",
        "mobile/fixtures/Chat.kt": "class Example\n",
        "mobile/fixtures/Forms.swift": "struct Model {}\n",
    }
    for component, ext in (("mobile/ios", "swift"), ("mobile/android", "kt")):
        for name in ("TrailsMap", "DemoMap", "ClientDashboard", "MainActivity", "ClientRouter"):
            files[f"{component}/{name}.{ext}"] = f"// {name}\n"
        files[f"{component}/tests/TrailsMapTest.{ext}"] = "// test\n"
        if mixed:
            suffix = "View" if ext == "swift" else "Screen"
            for name in ("Chat", "Forms"):
                files[f"{component}/{name}{suffix}.{ext}"] = f"// {name}\n"
                files[f"{component}/tests/{name}Test.{ext}"] = "// test\n"
    return files


@pytest.mark.parametrize("second_group", [False, True])
def test_one_word_support_requires_a_match_regardless_of_group_count(root, second_group):
    files = {"backend/inventory.py": "n = 1", "site/inventory.ts": "export const n = 1"}
    if second_group:
        files.update({"backend/tickets.py": "n = 2", "site/tickets.ts": "export const n = 2"})
    related = ["site/tests/inventory.test.ts", "docs/inventory/overview.md"]
    unrelated = ["docs/outdoors.md", "theme/Colors.kt", "site/main.css", "site/inventorying.js"]
    (root / "clip.mp4").write_bytes(b"\0movie")
    commit(root, {**files, **dict.fromkeys(related + unrelated, "// note\n")})
    result = review(root)
    assert result["groups"]["inventory"]["supporting_files"] == sorted(related)
    assert result["ungrouped_files"] == sorted([*unrelated, "clip.mp4"])
    assert result["grouped_count"] == len(files) + len(related)
    assert result["total_count"] == result["grouped_count"] + len(result["ungrouped_files"])
    assert (
        len({path for row in result["component_reviews"] for path in row["files"]})
        == result["total_count"]
    )


def test_cross_platform_feature_uses_only_matching_supporting_edits(root):
    before = {
        f"mobile/{platform}/{name}.{ext}": "// previous\n"
        for platform, ext in (("android", "kt"), ("ios", "swift"))
        for name in ("Account", "History", "DemoScreen")
    }
    before["mobile/android/src/main/res/values/demo.xml"] = "<resources/>\n"
    commit(root, before)
    git(root, "branch", "before")
    files = {**_mobile_change(mixed=False), **{path: "// navigate\n" for path in before}}
    files["mobile/android/tests/DemoFlowTest.kt"] = "// navigation\n"
    files["mobile/ios/tests/DemoFlowTests.swift"] = "// navigation\n"
    commit(root, files)
    scope = review(root, "before")
    assert scope["advisory"] is None
    assert list(scope["groups"]) == ["map"]
    group = scope["groups"]["map"]
    assert group["components"] == ["mobile/android", "mobile/ios"]
    assert set(group["files"]) == {p for p in files if p.endswith(("Map.kt", "Map.swift"))}
    supporting = {
        "docs/design/Map.board",
        "docs/design/trails.mjs",
        "mobile/fixtures/trails.json",
        "mobile/android/src/main/res/values/demo.xml",
        *(
            f"mobile/{platform}/{name}.{ext}"
            for platform, ext in (("android", "kt"), ("ios", "swift"))
            for name in ("DemoScreen", "tests/TrailsMapTest")
        ),
        "mobile/ios/tests/DemoFlowTests.swift",
        "mobile/android/tests/DemoFlowTest.kt",
    }
    assert set(group["supporting_files"]) == supporting
    assert set(scope["ungrouped_files"]) == files.keys() - set(group["files"]) - supporting
    assert scope["components"]["mobile/fixtures"]["support"]["added"] == 800


def test_mixed_features_show_reasons_and_files_for_one_advisory(root):
    commit(root, _mobile_change(mixed=True))
    report = review(root)
    assert report["advisory"]["severity"] == "info"
    groups = report["groups"]
    assert set(groups) == {"chat", "forms", "map"}
    assert sorted(groups["chat"]["files"]) == [
        "mobile/android/ChatScreen.kt",
        "mobile/ios/ChatView.swift",
    ]
    assert "mobile/ios/tests/ChatTest.swift" in groups["chat"]["supporting_files"]
    assert "mobile/fixtures/trails.json" in groups["map"]["supporting_files"]
    assert "map" in groups["map"]["evidence"]
    assert "source" in groups["forms"]["evidence"]
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(root), "--diff", "trunk...HEAD", "--review-scope"]
    )
    assert text.exit_code == 0 and text.output.count("Consider separate reviews") == 1
    assert "ChatScreen.kt" in text.output and "FormsView.swift" in text.output


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["TrailStop", "TrailStopMap"], {"trail stop"}),
        (
            ["TrailStop", "TrailStopMap", "NativeStopMap", "TrailStopRouting"],
            {"trail stop"},
        ),
        (
            ["TrailStop", "TrailStopMap", "NativeStopMap", "Chat", "Billing", "DemoMap"],
            {"trail stop", "chat", "billing", "demo map"},
        ),
        (
            ["TrailStop", "TrailStopMap", "BusStop", "BusStopMap", "NativeStopMap"],
            {"trail stop", "bus stop", "native stop map"},
        ),
        (["Team", "TeamChat", "TeamForms"], {"team", "team chat", "team forms"}),
    ],
)
def test_feature_names_need_a_specific_shared_root_and_unambiguous_extensions(
    root, names, expected
):
    files = {
        f"mobile/{platform}/{name}.{ext}": f"// {name}\n"
        for platform, ext in (("android", "kt"), ("ios", "swift"))
        for name in names
    }
    commit(root, files)
    result = review(root)
    groups = result["groups"]
    assert set(groups) == expected
    assert bool(result["advisory"]) == (len(expected) > 1)
    assert sorted(path for group in groups.values() for path in group["files"]) == sorted(files)
    if "trail stop" in groups:
        assert "trail stop" in groups["trail stop"]["evidence"]
        assert "mobile/ios/TrailStopMap.swift" in groups["trail stop"]["files"]


def test_related_file_names_in_different_components_remain_distinct(root):
    files = {
        f"{directory}/{platform}/{name}.{ext}": f"// {name}\n"
        for directory, names in (
            ("mobile", ["TrailStop", "TrailStopMap"]),
            ("apps", ["NativeStopMap", "TrailStopForms"]),
        )
        for platform, ext in (("android", "kt"), ("ios", "swift"))
        for name in names
    }
    commit(root, files)
    groups = review(root)["groups"]
    assert set(groups) == {"trail stop", "native stop map", "trail stop forms"}
    assert groups["trail stop"]["components"] == ["mobile/android", "mobile/ios"]
    assert groups["native stop map"]["components"] == ["apps/android", "apps/ios"]


def test_matching_edits_need_corroboration_for_a_split(root):
    paths = [
        f"mobile/{platform}/{name}.{ext}"
        for platform, ext in (("android", "kt"), ("ios", "swift"))
        for name in ("TeamChat", "TeamBilling")
    ]
    commit(root, {path: "first\n" for path in paths})
    git(root, "branch", "before")
    commit(root, {path: "second\n" for path in paths})
    assert review(root, "before")["advisory"] is None
    commit(
        root,
        {
            f"mobile/{platform}/tests/{name}Test.{ext}": "// tests\n"
            for platform, ext in (("android", "kt"), ("ios", "swift"))
            for name in ("Chat", "Billing")
        },
    )
    assert set(review(root, "before")["groups"]) == {"billing", "chat"}


@pytest.mark.parametrize("args", [[], ["--staged"], ["--diff", "HEAD"], ["--diff", "trunk..HEAD"]])
def test_require_unambiguous_local_comparison(root, args):
    result = CliRunner().invoke(main, ["ci", "--review-scope", "--project-dir", str(root), *args])
    assert result.exit_code == 2
    assert "TARGET...HEAD" in result.output
