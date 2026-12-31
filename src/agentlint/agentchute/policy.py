"""Cached AgentChute org policy and declarative policy rules."""

from __future__ import annotations

import fnmatch
import json
import logging
import os
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any

from agentlint.agentchute.settings import get_enabled_value, has_agentchute_credentials
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.recorder import safe_command_summary
from agentlint.utils import unique_fields
from agentlint.utils.paths import read_local_text

logger = logging.getLogger("agentlint.agentchute.policy")

_SUPPORTED_OPERATORS = {
    "equals",
    "contains",
    "starts_with",
    "ends_with",
    "glob",
    "path_under",
    "command_verb",
    "package_name",
}


def _policy_root() -> Path:
    return Path(
        os.environ.get("AGENTLINT_AGENTCHUTE_POLICY_DIR", "~/.cache/agentlint/agentchute")
    ).expanduser()


def _policy_path() -> Path:
    return _policy_root() / "policy.json"


def _meta_path() -> Path:
    return _policy_root() / "policy-meta.json"


def load_cached_policy(*, strict: bool = False) -> dict | None:
    path = _policy_path()
    try:
        policy = json.loads(
            read_local_text(path, limit=10 * 1024 * 1024), object_pairs_hook=unique_fields
        )
    except FileNotFoundError:
        if strict and path.is_symlink():
            raise ValueError("Missing target for linked policy.") from None
        return None
    except (OSError, ValueError, RecursionError):
        if strict:
            raise ValueError("Cannot read cached policy.") from None
        return None
    errors = validate_policy(policy)
    if errors:
        if strict:
            raise ValueError(f"Invalid cached policy. {errors[0]}")
        return None
    if strict:
        _validate_requirements(policy.get("required_packs", []))
    return policy


def _managed(pack: dict) -> bool:
    return pack.get("type") == "cloud_feed" or pack.get("managed_by") == "agentchute"


def _validate_requirements(packs: list) -> None:
    for pack in packs:
        if not isinstance(pack, dict):
            raise ValueError("Required packs must be objects.")
        name = pack.get("name")
        if _managed(pack) and not name:
            name = pack.get("id")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing a required pack name.")


def policy_status() -> dict:
    return _inspect_cache()[1]


def _inspect_cache() -> tuple[dict | None, dict]:
    try:
        cached = load_cached_policy(strict=True)
    except ValueError as exc:
        return None, cache_status(None) | {"error": str(exc)}
    return cached, cache_status(cached)


def cache_status(cached: dict | None) -> dict:
    """Report the version of the loaded policy, even if the cache changes later."""
    from datetime import datetime

    meta = _read_meta()
    info = cached if cached is not None else meta
    version = info.get("version")
    updated = info.get("updated_at")
    try:
        datetime.fromisoformat(updated)
    except (ValueError, TypeError):
        updated = None
    return {
        "cached": cached is not None,
        "version": version if type(version) is int else None,
        "updated_at": updated,
        # Old service responses may contain unredacted data.
        "error": "Legacy policy metadata reports an error." if meta.get("error") else None,
    }


def policy_diagnostics(config=None, *, online: bool = False) -> dict:
    """Report local enforcement. The legacy online flag cannot enable network access."""
    return inspect_policy(config, online=online)[1]


def inspect_policy(config=None, *, online: bool = False) -> tuple[dict | None, dict]:
    """Describe exactly the rules loadable from one local snapshot."""
    cached, status = _inspect_cache()
    try:
        rules = build_policy_rules(cached or {}, strict=True)
    except ValueError as exc:
        status["error"] = str(exc)
        cached = None
        rules = []
    if config is not None:
        packs = config.configured_packs
        rules = [rule for rule in rules if config.selects_rule(rule, packs)]
    status.update(
        {
            "configured_enabled": get_enabled_value(config),
            "credential_present": has_agentchute_credentials(),
            "active_rule_ids": [rule.id for rule in rules],
            "locked_rules": sum(bool(getattr(rule, "locked", False)) for rule in rules),
            "cached_rules_enforced": bool(rules),
            "connection": "local-only" if online else "not checked",
            "restart_for_policy_cache": False,
            "restart_for_environment_changes": True,
        }
    )
    return cached, status


def validate_policy(policy: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(policy, dict):
        return ["policy must be an object"]
    if "version" in policy and type(policy["version"]) is not int:
        errors.append("version must be an integer")
    rules = policy.get("rules", [])
    if not isinstance(rules, list):
        errors.append("rules must be a list")
        return errors
    if len(rules) > 200:
        errors.append("rules must contain at most 200 entries")
    seen = set()
    for i, rule in enumerate(rules):
        prefix = f"rules[{i}]"
        if not isinstance(rule, dict):
            errors.append(f"{prefix} must be an object")
            continue
        if not isinstance(rule.get("id"), str) or not rule["id"].strip():
            errors.append(f"{prefix}.id is required")
        elif rule["id"] in seen:
            errors.append(f"{prefix}.id must be unique")
        else:
            seen.add(rule["id"])
        for option in ("enabled", "locked"):
            if option in rule and type(rule[option]) is not bool:
                errors.append(f"{prefix}.{option} must be a boolean")
        tool = rule.get("tool")
        if tool is not None and (
            not isinstance(tool, str) or not tool.strip() or tool != tool.strip()
        ):
            errors.append(f"{prefix}.tool must be a nonempty tool name")
        if tool == "Any":
            errors.append(f"{prefix}.tool must be omitted to match any tool")
        if rule.get("severity", "warning") not in ("error", "warning", "info"):
            errors.append(f"{prefix}.severity is invalid")
        if rule.get("event") is not None and rule["event"] not in (e.value for e in HookEvent):
            errors.append(f"{prefix}.event is invalid")
        match = rule.get("match")
        if not isinstance(match, dict):
            errors.append(f"{prefix}.match is required")
            continue
        op = match.get("operator")
        if not isinstance(op, str) or op not in _SUPPORTED_OPERATORS:
            errors.append(f"{prefix}.match.operator is unsupported")
        if not isinstance(match.get("field"), str) or not match["field"]:
            errors.append(f"{prefix}.match.field is required")
        if not isinstance(match.get("value"), (str, int, float, bool)):
            errors.append(f"{prefix}.match.value must be scalar")
    packs = policy.get("required_packs", [])
    if not isinstance(packs, list):
        errors.append("required_packs must be a list")
    return errors


def build_policy_rules(policy: dict | None = None, *, strict: bool = False) -> list[Rule]:
    policy = policy if policy is not None else load_cached_policy()
    if not policy:
        return []
    rules: list[Rule] = []
    for raw in policy.get("rules") or []:
        if raw.get("enabled", True) is False:
            continue
        if raw.get("source", "declarative") != "declarative":
            if strict:
                raise ValueError("Unsupported source for an active cached rule.")
            continue
        try:
            rules.append(DeclarativePolicyRule(raw, version=policy.get("version")))
        except Exception:
            if strict:
                raise ValueError("Cannot load a cached policy rule.") from None
            logger.debug("agentlint.agentchute.policy: skipped invalid policy rule", exc_info=True)
    return rules


def required_packs(policy: dict | None = None) -> list[dict]:
    policy = policy if policy is not None else load_cached_policy()
    if not policy:
        return []
    packs = policy.get("required_packs") or []
    return [p for p in packs if isinstance(p, dict) and (p.get("name") or p.get("id"))]


def missing_required_packs(policy: dict | None = None) -> list[str]:
    missing: list[str] = []
    for pack in required_packs(policy):
        if _managed(pack):
            continue
        name = str(pack.get("name") or "")
        if not name:
            continue
        try:
            package_version(name)
        except PackageNotFoundError:
            missing.append(name)
    return missing


class DeclarativePolicyRule(Rule):
    pack = "universal"

    def __init__(self, raw: dict, *, version: int | None = None):
        self.raw = raw
        self.version = str(version) if version is not None else "unknown"
        self.id = str(raw["id"])
        self.description = str(raw.get("description") or raw.get("message") or self.id)
        self.severity = Severity(str(raw.get("severity", "warning")))
        event = raw.get("event")
        self.events = [HookEvent.from_string(event)] if event else list(HookEvent)
        self.locked = bool(raw.get("locked", False))

    def evaluate(self, context: RuleContext) -> list[Violation]:
        tool = self.raw.get("tool")
        if tool and tool != context.tool_name:
            return []
        if not _matches(context, self.raw.get("match") or {}):
            return []
        match = self.raw.get("match") or {}
        operation = (
            safe_command_summary(context.command or "")
            if context.tool_name == "Bash"
            else context.tool_name
        )
        source = f"cached AgentChute policy v{self.version} ({_policy_path()})"
        condition = f"{match.get('field', 'input')} {match.get('operator', 'matches')}"
        return [
            Violation(
                rule_id=self.id,
                message=(f"{self.raw.get('message') or self.description}. Matched {condition}"),
                severity=self.severity,
                file_path=context.file_path,
                suggestion=self.raw.get("suggestion")
                or "Run 'agentlint policy explain' and ask the workspace policy owner for a scoped change.",
                operation=operation,
                policy_source=source,
            )
        ]


def load_cached_policy_version() -> str:
    """Identify the policy version used for a block explanation."""
    version = (load_cached_policy() or {}).get("version")
    return str(version) if version is not None else "unknown"


def _matches(context: RuleContext, match: dict) -> bool:
    field = str(match.get("field") or "")
    operator = str(match.get("operator") or "")
    expected = str(match.get("value", ""))
    actual = _field_value(context, field)
    text = "" if actual is None else str(actual)
    if _matches_text(text, operator, expected):
        return True
    # The adapter makes file paths absolute. Retain repository-relative
    # policy matching without mistaking a shell's file metadata for a write.
    if field not in {"file_path", "tool_input.file_path"} or not context.file_path:
        return False
    relative = context.relative_file_path
    if relative and _matches_text(relative, operator, expected):
        return True
    if context.ci_scan is not None:
        return False  # A Git snapshot must never inherit checkout symlinks.
    root = Path(context.project_dir)
    target = (root / context.file_path).resolve()
    root = root.resolve()
    return _matches_text(str(target), operator, expected) or (
        target.is_relative_to(root)
        and _matches_text(target.relative_to(root).as_posix(), operator, expected)
    )


def _matches_text(actual_s: str, operator: str, expected: str) -> bool:
    if operator == "equals":
        return actual_s == expected
    if operator == "contains":
        return expected in actual_s
    if operator == "starts_with":
        return actual_s.startswith(expected)
    if operator == "ends_with":
        return actual_s.endswith(expected)
    if operator == "glob":
        return fnmatch.fnmatch(actual_s, expected)
    if operator == "path_under":
        path = actual_s.replace("\\", "/")
        root = expected.rstrip("/").replace("\\", "/")
        return path == root or path.startswith(root + "/")
    if operator == "command_verb":
        return (actual_s.strip().split() or [""])[0] == expected
    if operator == "package_name":
        return actual_s.lower() == expected.lower()
    return False


def _field_value(context: RuleContext, field: str) -> Any:
    if field == "command":
        return context.command
    if field == "tool_name":
        return context.tool_name
    if field == "event":
        return context.event.value
    if field == "prompt":
        return context.prompt
    if field.startswith("tool_input."):
        value: Any = context.tool_input
        for part in field.split(".")[1:]:
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value
    return context.tool_input.get(field)


def _read_meta() -> dict:
    try:
        meta = json.loads(
            read_local_text(_meta_path(), limit=64 * 1024), object_pairs_hook=unique_fields
        )
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}
