"""Local URL identity and fetch argument selection shared by snapshot checks."""

from __future__ import annotations

import re
from urllib.parse import SplitResult, urlsplit

from agentlint.utils.shell import executable_operations

_HOST = re.compile(r"[^\s/:@?#\[\]\\]+")
_FETCH = {"curl", "wget", "fetch", "http", "httpie", "axel", "aria2c"}
_VERB = re.compile(r"\b(?:" + "|".join(sorted(_FETCH)) + r")\b(?!:)", re.I)
_URL = re.compile(r"""https?://[^\s"'`)>|]+""", re.I)


def extract_fetch_urls(command: str) -> list[str]:
    if not command or not _VERB.search(command):
        return []
    operations = executable_operations(command, _FETCH)
    # Preserve conservative matching inside opaque shell expressions.
    sources = [command] if operations is None else [op.text for op in operations]
    return [url.rstrip(".,;:") for source in sources for url in _URL.findall(source)]


def domain_key(entry: str) -> str | None:
    """Match a host on any port, or normalize one explicit port in a domain feed."""
    # Hosts lists are large. Avoid constructing a URL for every plain name.
    if ":" not in entry and "[" not in entry:
        return entry.lower().rstrip(".") if _HOST.fullmatch(entry) else None
    if re.search(r"[\s/@?#\\]", entry) or entry.endswith(":"):
        return None
    try:
        target = urlsplit("//" + entry)
        host = (target.hostname or "").rstrip(".")
        if not host:
            return None
        port = target.port
    except ValueError:
        return None
    authority = f"[{host}]" if ":" in host else host
    return authority if port is None else f"{authority}:{port}"


def fetch_target(url: str) -> SplitResult | None:
    """Normalize the authority for matching. Only .hostname is safe to display."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return None
    if not host or parsed.scheme not in {"http", "https"}:
        return None
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if parsed.scheme == "https" else 80):
        authority += f":{port}"
    return parsed._replace(netloc=authority)
