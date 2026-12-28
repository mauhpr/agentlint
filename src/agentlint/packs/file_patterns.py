"""Source suffixes and filename exemptions shared by built-in rules."""

from __future__ import annotations

import posixpath
from fnmatch import fnmatchcase
from itertools import pairwise

SCRIPT_EXTENSIONS = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")
JS_TS_EXTENSIONS = (*SCRIPT_EXTENSIONS, ".jsx", ".tsx")
NATIVE_HANDLERS = {".kt": "Kotlin", ".swift": "Swift"}
CODE_EXTENSIONS = frozenset(
    {
        *JS_TS_EXTENSIONS,
        ".py",
        ".rs",
        ".go",
        ".rb",
        ".java",
        ".kt",
        ".swift",
        ".c",
        ".cpp",
        ".h",
        ".cs",
        ".ex",
        ".vue",
        ".svelte",
    }
)

_TEST_PATTERNS = (
    "test_*",
    "*_test.*",
    "*.spec.*",
    "*.test.*",
    "*_spec.*",
    "conftest.py",
    "*Test.kt",
    "*Tests.kt",
    "*Test.swift",
    "*Tests.swift",
    "*Test.java",
    "*Tests.java",
)


_TEST_SOURCE_SETS = {"test", "androidTest", "testFixtures", "commonTest", "jvmTest", "iosTest"}


def native_test_path(path: str) -> bool:
    """Recognize native test targets and source sets separately from file names."""
    *directories, basename = posixpath.normpath(path.replace("\\", "/")).split("/")
    if basename.endswith(".swift") and any(d.endswith("Tests") for d in directories):
        return True
    return basename.endswith((".kt", ".java")) and any(
        parent == "src" and source in _TEST_SOURCE_SETS for parent, source in pairwise(directories)
    )


def exempt_test_file(path: str | None, rule_config: dict, *, native_roots: bool = False) -> bool:
    """Keep basename exemptions independent from opt-in test directories."""
    if not path or not rule_config.get("exempt_test_files", True):
        return False
    if native_roots is True and native_test_path(path):
        return True
    basename = path.replace("\\", "/").rsplit("/", 1)[-1]
    patterns = rule_config.get("test_file_patterns", _TEST_PATTERNS)
    return any(fnmatchcase(basename, pattern) for pattern in patterns)
