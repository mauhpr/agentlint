"""Filename conventions shared by the size rules."""

from __future__ import annotations

from fnmatch import fnmatchcase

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


def exempt_test_file(path: str | None, rule_config: dict) -> bool:
    """Only match basenames. A production file under a test-named path still counts."""
    if not path or not rule_config.get("exempt_test_files", True):
        return False
    basename = path.replace("\\", "/").rsplit("/", 1)[-1]
    patterns = rule_config.get("test_file_patterns", _TEST_PATTERNS)
    return any(fnmatchcase(basename, pattern) for pattern in patterns)
