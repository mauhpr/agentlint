"""Feed reads are local, including legacy callers that request network refresh."""

from __future__ import annotations

import json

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


@pytest.mark.parametrize("ttl", [0, 3600])
def test_existing_cache_does_not_leak_without_license(monkeypatch, ttl):
    cloud_feed._write_cache("compromised-packages", ["cached"], etag="stored", ttl=ttl)
    monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY")
    assert cloud_feed.get("compromised-packages", default=set()) == set()


@pytest.mark.parametrize("options", [{}, {"allow_network": False}, {"allow_network": True}])
@pytest.mark.parametrize("ttl", [0, 3600])
def test_empty_fresh_and_stale_feeds_stay_local(isolated_feed_cache, options, ttl):
    assert cloud_feed.get("example", default=["fallback"], **options) == ["fallback"]
    assert not isolated_feed_cache.exists()
    cloud_feed._write_cache("example", ["cached"], etag="stored", ttl=ttl)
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


def test_write_cache_refuses_oversized_payload(isolated_feed_cache, monkeypatch):
    monkeypatch.setattr(cloud_feed, "_MAX_FEED_BYTES", 5)
    assert not cloud_feed._write_cache("huge", "oversized", etag=None, ttl=60)
    assert not (isolated_feed_cache / "huge.json").exists()
    assert not (isolated_feed_cache / "huge.meta").exists()


def test_clear_only_selected_snapshots(isolated_feed_cache):
    assert cloud_feed.clear() == 0
    cloud_feed._write_cache("feed-a", ["x"], etag="v", ttl=3600)
    cloud_feed._write_cache("feed-b", ["y"], etag=None, ttl=0)
    assert cloud_feed.clear("feed-a") == 2
    assert not (isolated_feed_cache / "feed-a.json").exists()
    assert not (isolated_feed_cache / "feed-a.meta").exists()
    assert cloud_feed.get("feed-b") == ["y"]
    assert cloud_feed.clear() == 2
    assert not list(isolated_feed_cache.iterdir())
