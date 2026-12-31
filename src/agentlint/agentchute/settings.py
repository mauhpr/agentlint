"""Read legacy local credentials and settings for cache access and diagnostics.

An enabled flag describes a previous installation. It cannot turn on a connection.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agentlint.utils.paths import read_local_text, read_snapshot
from agentlint.utils.storage import write_atomic

ENV_AGENTCHUTE_ENABLED = "AGENTCHUTE_ENABLED"
ENV_AGENTCHUTE_LICENSE_KEY = "AGENTCHUTE_LICENSE_KEY"
ENV_AGENTCHUTE_CREDENTIALS_FILE = "AGENTLINT_AGENTCHUTE_CREDENTIALS_FILE"

PROFILE_BEGIN = "# >>> agentlint agentchute >>>"
PROFILE_END = "# <<< agentlint agentchute <<<"


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def local_credentials_path() -> Path:
    override = os.environ.get(ENV_AGENTCHUTE_CREDENTIALS_FILE)
    if override:
        return Path(override).expanduser()
    xdg_home = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg_home).expanduser() if xdg_home else Path.home() / ".config"
    return root / "agentlint" / "agentchute.json"


def read_legacy_metadata(path: Path) -> dict[str, Any]:
    """Read optional settings or delivery metadata. Never use for policy or cursors."""
    try:
        data = json.loads(read_local_text(path, limit=64 * 1024))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def get_enabled_value(config: Any | None = None) -> bool:
    env_value = _parse_bool(os.environ.get(ENV_AGENTCHUTE_ENABLED))
    if env_value is not None:
        return env_value

    local_value = _parse_bool(read_legacy_metadata(local_credentials_path()).get("enabled"))
    if local_value is not None:
        return local_value

    if config is not None:
        agentchute_cfg = getattr(config, "agentchute", None)
        if isinstance(agentchute_cfg, dict) and "enabled" in agentchute_cfg:
            return bool(agentchute_cfg.get("enabled", False))

    return False


def has_agentchute_credentials() -> bool:
    """Check for an existing pairing without returning or recording its value."""
    if os.environ.get(ENV_AGENTCHUTE_LICENSE_KEY, "").strip():
        return True
    stored = read_legacy_metadata(local_credentials_path()).get("license_key")
    return isinstance(stored, str) and bool(stored.strip())


def remove_profile_block(path: Path) -> bool:
    """Remove only complete, unedited legacy blocks. Keep all other bytes intact."""
    import io
    import re
    import shlex
    import stat

    previous = path.lstat()
    if not stat.S_ISREG(previous.st_mode) or previous.st_nlink != 1:
        raise ValueError("Specify a regular, unlinked shell profile.")
    text = read_snapshot(path, limit=10 * 1024 * 1024, newline="")
    kept: list[str] = []
    inside = found = False
    for line in io.StringIO(text, newline=""):
        value = line.rstrip("\r\n")
        if value == PROFILE_BEGIN and not inside:
            inside = True
        elif value == PROFILE_END and inside:
            inside = False
            found = True
        elif inside or value == PROFILE_END:
            # The installer wrote one shlex.quote value per line. Only
            # remove exact round trips, never a trailing command or comment.
            match = re.fullmatch(r"export AGENTCHUTE_(?:API_URL|LICENSE_KEY|ENABLED)=(.+)", value)
            try:
                words = shlex.split(match[1]) if match else []
            except ValueError:
                words = []
            if not match or len(words) != 1 or shlex.quote(words[0]) != match[1]:
                raise ValueError(
                    "Unexpected content in a managed profile block. Review it manually."
                )
        else:
            kept.append(line)
    if inside:
        raise ValueError("Incomplete managed profile block. Review it manually.")
    if found:
        write_atomic(path, "".join(kept), original=previous)
    return found
