"""Rule: check file names against configurable naming conventions.

Validates that file names follow expected patterns per language:
- Python: snake_case.py
- JS/TS: camelCase or PascalCase for components
- Test files: test_ prefix or .test. / .spec. suffix
"""

from __future__ import annotations

import re
from pathlib import PurePath

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import SCRIPT_EXTENSIONS

_SNAKE_CASE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CAMEL_CASE_RE = re.compile(r"^[a-z][a-zA-Z0-9]*$")
_PASCAL_CASE_RE = re.compile(r"^[A-Z][a-zA-Z0-9]*$")
_KEBAB_CASE_RE = re.compile(r"^[a-z][a-z0-9-]*$")

_EXT_TO_CONVENTION = {
    "py": "snake_case",
    "rb": "snake_case",
    "rs": "snake_case",
    "go": "snake_case",
    "tsx": "PascalCase",
    "jsx": "PascalCase",
}

# TSX/JSX also accept kebab-case (very common in React: my-component.tsx)
_ALTERNATIVE_CONVENTIONS = {
    "tsx": ["kebab-case"],
    "jsx": ["kebab-case"],
}

_CONVENTION_RE = {
    "snake_case": _SNAKE_CASE_RE,
    "camelCase": _CAMEL_CASE_RE,
    "PascalCase": _PASCAL_CASE_RE,
    "kebab-case": _KEBAB_CASE_RE,
}

# Files that are conventionally allowed to break naming rules
_EXEMPT_NAMES = {
    "__init__",
    "__main__",
    "conftest",
    "setup",
    "index",
    "Makefile",
    "Dockerfile",
    "Procfile",
    "Gemfile",
    "Rakefile",
    "Vagrantfile",
}

# Path markers for migration files (Alembic, Django, etc.)
_DEFAULT_MIGRATION_MARKERS = {"migration", "alembic", "versions"}


class NamingConventions(Rule):
    id = "naming-conventions"
    description = "Checks file names against language-specific naming conventions"
    severity = Severity.INFO
    events = [HookEvent.PRE_TOOL_USE]
    pack = "quality"
    tool_names = ("Write", "Edit")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []
        if context.tool_input.get("patch_action") == "delete":
            return []

        file_path = context.file_path
        if not file_path:
            return []

        p = PurePath(file_path)
        stem = p.stem
        ext = p.suffix.lstrip(".")

        if ext not in _EXT_TO_CONVENTION and p.suffix not in SCRIPT_EXTENSIONS:
            context.analysis.skipped_rules[self.id] = "unsupported"
            return []

        # Skip exempt files
        if (
            not stem
            or stem in _EXEMPT_NAMES
            or stem.startswith("test_")
            or ".test." in p.name
            or ".spec." in p.name
        ):
            context.analysis.skipped_rules[self.id] = "exempt"
            return []

        # Determine expected convention
        rule_config = context.config.get(self.id, {})

        # Skip migration files (Alembic generates non-standard filenames like 92cd48a3c5f4_msg.py)
        migration_markers = rule_config.get("migration_paths", list(_DEFAULT_MIGRATION_MARKERS))
        if any(marker in file_path.lower() for marker in migration_markers):
            context.analysis.skipped_rules[self.id] = "exempt"
            return []

        # User can override per extension: { python: "snake_case", typescript: "camelCase" }
        convention_name = None
        if ext in ("py",) and "python" in rule_config:
            convention_name = rule_config["python"]
        elif ext in {"js", "mjs", "cjs"} and "javascript" in rule_config:
            convention_name = rule_config["javascript"]
        elif p.suffix in SCRIPT_EXTENSIONS:
            convention_name = rule_config.get("typescript", "camelCase")
        elif ext in ("tsx", "jsx") and "react_components" in rule_config:
            convention_name = rule_config["react_components"]
        else:
            convention_name = _EXT_TO_CONVENTION.get(ext)

        if not convention_name:
            return []

        pattern = _CONVENTION_RE.get(convention_name)
        if not pattern:
            return []

        context.analysis.checked_rules.add(self.id)
        if pattern.match(stem):
            return []

        # Check alternative conventions (e.g., kebab-case for TSX/JSX)
        for alt_name in (
            () if "react_components" in rule_config else _ALTERNATIVE_CONVENTIONS.get(ext, [])
        ):
            alt_pattern = _CONVENTION_RE.get(alt_name)
            if alt_pattern and alt_pattern.match(stem):
                return []

        # A directory move can preserve an established basename. Use the Git
        # snapshot or inspected patch, never a lookup against the live checkout.
        if context.file_move:
            inherited = PurePath(context.file_move.source).name == p.name
        elif context.ci_scan is not None:
            previous = context.tool_input.get("previous_path")
            inherited = (
                PurePath(previous).name == p.name if previous else context.tool_name == "Edit"
            )
        else:
            inherited = context.file_content_before is not None or context.tool_name == "Edit"
        if inherited:
            return [
                Violation(
                    rule_id=self.id,
                    message=f"Existing filename '{p.name}' predates this change ({convention_name} convention)",
                    severity=self.severity,
                    file_path=file_path,
                    status="existing",
                )
            ]

        return [
            Violation(
                rule_id=self.id,
                message=f"File '{p.name}' doesn't follow {convention_name} convention",
                severity=self.severity,
                file_path=file_path,
                status="new",
                suggestion=f"Rename to {convention_name} format (e.g., {self._suggest_name(stem, convention_name, ext)})",
            )
        ]

    def _suggest_name(self, stem: str, convention: str, ext: str) -> str:
        """Generate a suggested filename in the target convention."""
        # Split on common separators
        words = re.split(r"[^a-zA-Z0-9]+|(?<=[a-z])(?=[A-Z])", stem)
        words = [w.lower() for w in words if w]
        if not words or words[0][0].isdigit():
            words.insert(0, "example")

        if convention == "snake_case":
            return "_".join(words) + f".{ext}"
        elif convention == "kebab-case":
            return "-".join(words) + f".{ext}"
        elif convention == "camelCase":
            return words[0] + "".join(w.capitalize() for w in words[1:]) + f".{ext}"
        elif convention == "PascalCase":
            return "".join(w.capitalize() for w in words) + f".{ext}"
        return f"{stem}.{ext}"
