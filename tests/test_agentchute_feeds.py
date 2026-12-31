"""Feed reads are local, including legacy callers that request network refresh."""

from __future__ import annotations

import json
import time

import pytest

from agentlint.agentchute import cloud_feed


@pytest.fixture(autouse=True)
def isolated_feed_cache(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Feed read attempted network access")

    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setenv("AGENTLINT_FEEDS_DIR", str(tmp_path / "feeds"))
    monkeypatch.setenv("AGENTCHUTE_LICENSE_KEY", "ac_team_test_xxx")
    monkeypatch.setenv("AGENTCHUTE_API_URL", "https://api.example.test/v1")
    monkeypatch.setenv("AGENTCHUTE_ENABLED", "true")
    return tmp_path / "feeds"


def seed(name, contents, *, ttl):
    root = cloud_feed._feeds_dir()
    root.mkdir(parents=True, exist_ok=True)
    cloud_feed._data_path(name).write_text(json.dumps(contents))
    cloud_feed._meta_path(name).write_text(
        json.dumps({"fetched_at": time.time(), "ttl": ttl, "etag": "stored"})
    )


@pytest.mark.parametrize("ttl", [0, 3600])
def test_existing_cache_does_not_leak_without_license(monkeypatch, ttl):
    seed("compromised-packages", ["cached"], ttl=ttl)
    monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY")
    assert cloud_feed.get("compromised-packages", default=set()) == set()


@pytest.mark.parametrize("options", [{}, {"allow_network": False}, {"allow_network": True}])
@pytest.mark.parametrize("ttl", [0, 3600])
def test_empty_fresh_and_stale_feeds_stay_local(isolated_feed_cache, options, ttl):
    assert cloud_feed.get("example", default=["fallback"], **options) == ["fallback"]
    assert not isolated_feed_cache.exists()
    seed("example", ["cached"], ttl=ttl)
    before = {path: path.read_bytes() for path in isolated_feed_cache.iterdir()}
    assert cloud_feed._read_cache("example").is_fresh == (ttl != 0)
    assert cloud_feed.get("example", default=["fallback"], **options) == ["cached"]
    assert {path: path.read_bytes() for path in isolated_feed_cache.iterdir()} == before


@pytest.mark.parametrize(
    "metadata",
    ["{bad", "[]", json.dumps({"ttl": "invalid"}), json.dumps({"fetched_at": None})],
)
def test_invalid_feed_or_metadata_returns_default(isolated_feed_cache, metadata):
    isolated_feed_cache.mkdir()
    (isolated_feed_cache / "bad.json").write_text("[]", encoding="utf-8")
    (isolated_feed_cache / "bad.meta").write_text(metadata, encoding="utf-8")
    assert cloud_feed.get("bad", default="fallback") == "fallback"
    (isolated_feed_cache / "bad.json").write_text("{bad", encoding="utf-8")
    (isolated_feed_cache / "bad.meta").write_text("{}", encoding="utf-8")
    assert cloud_feed.get("bad", default="fallback") == "fallback"


def test_cache_refuses_oversized_payload(isolated_feed_cache, monkeypatch):
    seed("huge", "oversized", ttl=60)
    monkeypatch.setattr(cloud_feed, "MAX_FEED_BYTES", 5)
    assert cloud_feed.get("huge") is None
    assert (isolated_feed_cache / "huge.json").read_text() == '"oversized"'


def test_clear_preserves_unrelated_files_and_unrecognized_pairs(isolated_feed_cache):
    seed("feed", ["x"], ttl=60)
    for name in (
        "notes",
        "data.json",
        "data.meta",
        "missing.json",
        "orphan.meta",
        "saved.copy.meta",
    ):
        (isolated_feed_cache / name).write_text("{}")
    assert cloud_feed.clear() == 2
    assert len(list(isolated_feed_cache.iterdir())) == 6
    with pytest.raises(ValueError):
        cloud_feed.clear("../data")


def test_clear_only_selected_snapshots(isolated_feed_cache):
    assert cloud_feed.clear() == 0
    seed("feed-a", ["x"], ttl=3600)
    seed("feed-b", ["y"], ttl=0)
    assert cloud_feed.clear("feed-a") == 2
    assert not (isolated_feed_cache / "feed-a.json").exists()
    assert not (isolated_feed_cache / "feed-a.meta").exists()
    assert cloud_feed.get("feed-b") == ["y"]
    assert cloud_feed.clear() == 2
    assert not list(isolated_feed_cache.iterdir())


def test_bulk_clear_preserves_names_and_bytes_outside_valid_cache_pairs(isolated_feed_cache):
    seed("active", ["x"], ttl=60)
    retained = {
        "data.json": b'{"customer": "fixture"}',
        "data.meta": b"{}",
        "saved.copy.json": b"[]",
        "saved.copy.meta": b'{"fetched_at":0,"ttl":60}',
        "bad.json": b"[]",
        "bad.meta": b'{"fetched_at":[],"ttl":60}',
        "orphan.meta": b'{"fetched_at":0,"ttl":60}',
    }
    for name, body in retained.items():
        (isolated_feed_cache / name).write_bytes(body)
    assert cloud_feed.clear() == 2
    assert {p.name: p.read_bytes() for p in isolated_feed_cache.iterdir()} == retained


@pytest.mark.parametrize("use_alias", [True, False])
def test_legacy_clear_preserves_active_operator_files(isolated_feed_cache, monkeypatch, use_alias):
    seed("blocked-domains", {"domains": ["example.test"]}, ttl=30)
    root = isolated_feed_cache
    if use_alias:
        root = isolated_feed_cache.parent / "alias"
        root.symlink_to(isolated_feed_cache, target_is_directory=True)
    monkeypatch.setenv("AGENTLINT_LOCAL_FEEDS_DIR", str(root))
    direct = root / "secret-patterns.json"
    direct.write_text('{"patterns":[]}')
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    assert cloud_feed.clear("secret-patterns") == 0
    assert cloud_feed.clear("blocked-domains") == 0
    assert cloud_feed.clear() == 0
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before
