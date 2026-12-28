"""One directory order for local evidence reads and privacy-safe diagnostics."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


def receipts_dir() -> Path:
    return Path(
        os.environ.get("AGENTLINT_RECEIPTS_DIR", "~/.cache/agentlint/receipts")
    ).expanduser()


def receipt_stores(extra_dirs: list[str] | None) -> list[tuple[str, Path]]:
    primary = "AGENTLINT_RECEIPTS_DIR" if "AGENTLINT_RECEIPTS_DIR" in os.environ else "default"
    return [(primary, receipts_dir())] + [
        (f"evidence.receipts_dirs[{i}]", Path(d).expanduser())
        for i, d in enumerate(extra_dirs or [])
    ]


def evidence_sources(extra_dirs: list[str] | None = None) -> list[dict[str, str]]:
    """Describe exactly the configured stores without disclosing their paths."""
    sources = []
    for source, directory in receipt_stores(extra_dirs):
        identity = hashlib.sha256(os.fsencode(directory.absolute())).hexdigest()[:12]
        try:
            directory.stat()
            readable = directory.is_dir() and os.access(directory, os.R_OK | os.X_OK)
            status = "available" if readable else "unavailable"
        except FileNotFoundError:
            status = "missing"
        except (OSError, ValueError):
            status = "unavailable"
        sources.append(dict(source=source, id=identity, status=status))
    return sources


def describe_sources(sources: list[dict]) -> str:
    return "Receipt stores · " + ", ".join(
        f"{s['source']} #{s['id']} ({s['status']})" for s in sources
    )
