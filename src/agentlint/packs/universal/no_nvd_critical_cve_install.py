from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.universal.install_operands import install_operands
from agentlint.utils.bash import strip_string_args

_DOCKER_IMAGE = re.compile(
    r"\bdocker\s+(?:pull|run|create)\s+(?:-[\w-]+(?:\s+\S+)?\s+)*"
    r"(?P<image>[\w./:-]+:[\w][\w.\-+_]*)",
    re.I,
)
_SEPARATORS = re.compile(r"[\s_.]+")


@dataclass(frozen=True)
class VersionedArtifact:
    product: str
    version: str


def _normalize_product(value: str) -> str:
    value = value.strip().lower().replace("\\", "").replace("@", "")
    value = _SEPARATORS.sub("-", value)
    return re.sub(r"[^a-z0-9/-]+", "-", value).strip("-")


def _version_variants(value: str) -> set[str]:
    raw = value.strip().lower().replace("\\", "")
    if not raw or raw in {"*", "-", "na", "n/a"}:
        return set()
    variants = {raw, raw.lstrip("v")}
    for sep in ("-", "+", "~"):
        if sep in raw:
            variants.add(raw.split(sep, 1)[0].lstrip("v"))
    return {item for item in variants if item}


def _package_name_variants(name: str) -> set[str]:
    normalized = _normalize_product(name)
    if not normalized:
        return set()
    return {normalized, normalized.rsplit("/", 1)[-1]} if "/" in normalized else {normalized}


def _docker_artifact(image: str) -> VersionedArtifact | None:
    if ":" not in image:
        return None
    name, version = image.strip().rsplit(":", 1)
    product = _normalize_product(name.rsplit("/", 1)[-1])
    if not product or not version or version == "latest":
        return None
    return VersionedArtifact(product, version)


def _extract_versioned_artifacts(command: str) -> list[VersionedArtifact]:
    artifacts: list[VersionedArtifact] = []
    for _, name, version in install_operands(command):
        if version:
            artifacts.extend(VersionedArtifact(p, version) for p in _package_name_variants(name))
    for match in _DOCKER_IMAGE.finditer(strip_string_args(command)):
        artifact = _docker_artifact(match.group("image"))
        if artifact is not None:
            artifacts.append(artifact)
    return sorted(set(artifacts), key=lambda item: (item.product, item.version))


def _cpe_product_versions(cpe: str) -> list[VersionedArtifact]:
    pair = feeds.cpe_product_version(cpe.strip())
    if pair is None:
        return []
    product = _normalize_product(pair[0])
    versions = _version_variants(pair[1])
    return [VersionedArtifact(product, version) for version in versions if product]


def _is_blocking_cve(record: dict[str, Any]) -> bool:
    if str(record.get("severity") or "").upper() == "CRITICAL":
        return True
    metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
    cisa = metadata.get("cisa") if isinstance(metadata, dict) else {}
    return isinstance(cisa, dict) and bool(cisa)


def _critical_cpe_index(records: list[Any]) -> dict[VersionedArtifact, list[dict[str, Any]]]:
    index: dict[VersionedArtifact, list[dict[str, Any]]] = {}
    for record in records:
        if not isinstance(record, dict) or not _is_blocking_cve(record):
            continue
        metadata = record.get("metadata") if isinstance(record.get("metadata"), dict) else {}
        cpes = metadata.get("cpe_matches") if isinstance(metadata, dict) else []
        for cpe in cpes if isinstance(cpes, list) else []:
            if isinstance(cpe, str):
                for artifact in _cpe_product_versions(cpe):
                    index.setdefault(artifact, []).append(record)
    return index


class NoNvdCriticalCveInstall(Rule):
    id = "no-nvd-critical-cve-install"
    description = "Blocks package installs or container pulls matching a critical CPE version in the local NVD snapshot."
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "universal"
    tool_names = ("Bash",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names or not context.command:
            return []
        artifacts = _extract_versioned_artifacts(context.command)
        if not artifacts:
            return []
        feed_data = feeds.get("nvd-cves", default={"records": []})
        records = feed_data.get("records") if isinstance(feed_data, dict) else []
        index = _critical_cpe_index(records) if isinstance(records, list) else {}
        violations: list[Violation] = []
        for artifact in artifacts:
            matches = [
                record
                for version in _version_variants(artifact.version)
                for record in index.get(VersionedArtifact(artifact.product, version), [])
            ]
            if matches:
                violations.append(self._violation(artifact, matches[0]))
        return violations

    def _violation(self, artifact: VersionedArtifact, record: dict[str, Any]) -> Violation:
        cve_id = record.get("cve_id") or "CVE"
        severity = record.get("severity") or "UNKNOWN"
        summary = str(record.get("summary") or "").strip()
        suffix = f" — {summary}" if summary else ""
        return Violation(
            rule_id=self.id,
            message=(
                f"{artifact.product}@{artifact.version} matches {cve_id} "
                f"in the cached NVD feed (severity: {severity}){suffix}"
            ),
            severity=self.severity,
            suggestion=(
                "Use a fixed version or verify the artifact is not the affected product. "
                "Check the date of your local NVD snapshot."
            ),
        )
