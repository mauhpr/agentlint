"""Rule pack loader."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING

from agentlint.models import Rule

if TYPE_CHECKING:
    from agentlint.config import AgentLintConfig
    from agentlint.extensions import ExtensionBudget

logger = logging.getLogger("agentlint")

PACK_MODULES = {
    "universal": "agentlint.packs.universal",
    "quality": "agentlint.packs.quality",
    "python": "agentlint.packs.python",
    "frontend": "agentlint.packs.frontend",
    "react": "agentlint.packs.react",
    "seo": "agentlint.packs.seo",
    "security": "agentlint.packs.security",
    "autopilot": "agentlint.packs.autopilot",
}


def load_rules(active_packs: list[str]) -> list[Rule]:
    """Load rules from all active packs."""
    rules: list[Rule] = []
    for pack_name in active_packs:
        module_path = PACK_MODULES.get(pack_name)
        if module_path:
            module = importlib.import_module(module_path)
            rules.extend(getattr(module, "RULES", []))
    return rules


def load_project_rules(
    config: AgentLintConfig,
    project_dir: str,
    *,
    include_policy: bool = True,
    extension_deadline: float | None = None,
) -> list[Rule]:
    """Load built-in, installed custom, repo-local custom, and policy rules."""
    packs = config.configured_packs
    rules = load_rules(packs)
    budget = None
    if extension_deadline is not None:
        from agentlint.extensions import ExtensionBudget

        budget = ExtensionBudget(extension_deadline)
    rules.extend(r for r in load_installed_rules(budget=budget) if r.pack in packs)
    if config.custom_rules_dir:
        rules.extend(
            r
            for r in load_custom_rules(
                config.custom_rules_dir, project_dir, budget=budget, strict=True
            )
            if r.pack in packs
        )
    if include_policy:
        try:
            from agentlint.agentchute.policy import build_policy_rules

            rules.extend(build_policy_rules())
        except Exception:
            logger.debug("Failed to load AgentChute policy rules", exc_info=True)
    return rules


def load_checked_rules(
    config: AgentLintConfig, project_dir: str, *, extension_deadline: float | None = None
) -> tuple[list[Rule], list[str]]:
    """Validate decision and CI policy against one local snapshot of org requirements."""
    from agentlint.agentchute.policy import (
        build_policy_rules,
        cache_status,
        load_cached_policy,
        missing_required_packs,
    )
    from agentlint.packs.universal.cli_integration import validate_commands

    validate_commands(config.rules.get("cli-integration", {}))
    try:
        cached = load_cached_policy(strict=True)
        config.cached_policy_status = cache_status(cached)
        policy = cached or {}
        policy_rules = build_policy_rules(policy, strict=True)
        missing_packs = missing_required_packs(policy)
    except Exception:
        raise ValueError("Cannot check cached policy or required packs.") from None
    rules = load_project_rules(
        config, project_dir, include_policy=False, extension_deadline=extension_deadline
    )
    missing = set(config.configured_packs) - {rule.pack for rule in rules}
    if missing:
        raise ValueError("Unknown or unavailable pack(s): " + ", ".join(sorted(missing)))
    return [*rules, *policy_rules], missing_packs


def _entry_point_ids(entries) -> list[list[str]]:
    """Describe the same installed distributions without running any of their code."""
    return sorted(
        [
            [
                ep.name,
                ep.value,
                ep.dist.name if ep.dist else "",
                ep.dist.version if ep.dist else "",
                str(ep.dist.locate_file("")) if ep.dist else "",
            ]
            for ep in entries
        ]
    )


def load_installed_rules(*, budget: ExtensionBudget | None = None) -> list[Rule]:
    """Inspect local entry point metadata without importing extension code."""
    entries = entry_points(group="agentlint.rules")
    if not entries:
        return []
    from agentlint.extensions import load_extensions

    return load_extensions(_entry_point_ids(entries), budget=budget)


def _installed_rules(failures: list[str], expected: list[list[str]] | None = None) -> list[Rule]:
    entries = entry_points(group="agentlint.rules")
    if expected is not None and _entry_point_ids(entries) != expected:
        failures.append("pack. Installed entry points differ in the isolated interpreter")
        return []
    rules: list[Rule] = []
    for ep in entries:
        try:
            factory = ep.load()
            produced = factory()
            if isinstance(produced, Rule):
                rules.append(produced)
            else:
                for item in produced or []:
                    if isinstance(item, Rule):
                        rules.append(item)
        except OSError:
            # A blocked operation must never silently remove a configured guard.
            raise
        except Exception as exc:
            failures.append(f"entry point {ep.name!r} ({type(exc).__name__})")
    return rules


def load_custom_rules(
    custom_rules_dir: str,
    project_dir: str,
    *,
    budget: ExtensionBudget | None = None,
    strict: bool = False,
) -> list[Rule]:
    """Load rules only after the operating system confirms offline execution."""
    root = Path(project_dir) / custom_rules_dir
    if not root.is_dir() or not any(p for p in root.glob("*.py") if not p.name.startswith("_")):
        return []
    from agentlint.extensions import load_extensions

    return load_extensions(str(root.absolute()), budget=budget, strict=strict)


def _custom_rules(directory: str, failures: list[str]) -> list[Rule]:
    root = Path(directory)
    rules: list[Rule] = []
    for py_file in sorted(root.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        try:
            mod_name = f"agentlint_custom.{py_file.stem}"
            spec = importlib.util.spec_from_file_location(mod_name, py_file)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)

            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, Rule)
                    and attr is not Rule
                    and hasattr(attr, "id")
                ):
                    rules.append(attr())
        except OSError:
            raise
        except Exception as exc:
            failures.append(f"module {py_file.name!r} ({type(exc).__name__})")

    return rules
