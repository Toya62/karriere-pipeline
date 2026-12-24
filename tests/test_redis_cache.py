"""Tests for optional Redis cache layer and in-memory fallback."""

from fastapi.testclient import TestClient

from src.dashboard import cache as cache_mod
from src.dashboard import state


class _FakeRedis:
    """Minimal in-memory stand-in for redis.Redis supporting get/setex/scan/delete."""

    def __init__(self):
        self.store: dict[str, str] = {}
        self.closed = False

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, val: str):
        self.store[key] = val

    def scan(self, cursor: int = 0, match: str = "*", count: int = 200):
        prefix = match[:-1] if match.endswith("*") else match
        matched = [k for k in list(self.store.keys()) if k.startswith(prefix)]
        return 0, matched

    def delete(self, *keys: str):
        for k in keys:
            self.store.pop(k, None)

    def close(self):
        self.closed = True


class _BrokenRedis:
    def get(self, key: str):
        raise ConnectionError("redis down")

    def setex(self, key: str, ttl: int, val: str):
        raise ConnectionError("redis down")

    def scan(self, cursor: int = 0, match: str = "*", count: int = 200):
        raise ConnectionError("redis down")

    def delete(self, *keys: str):
        raise ConnectionError("redis down")

    def close(self):
        pass


def test_in_memory_fallback_when_redis_url_unset(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    cache_mod.close_redis_client()
    state.clear_data_caches()

    cache_mod.cache_set_json("jobs:1:abc", [{"title": "Backend Engineer"}])
    assert cache_mod.cache_get_json("jobs:1:abc") == [{"title": "Backend Engineer"}]

    cache_mod.cache_set_json("tracker_1", [{"company": "Acme"}])
    assert cache_mod.cache_get_json("tracker_1") == [{"company": "Acme"}]

    state.clear_data_caches()
    assert cache_mod.cache_get_json("jobs:1:abc") is None
    assert cache_mod.cache_get_json("tracker_1") is None


def test_redis_read_write_and_prefix_delete(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(cache_mod, "get_redis_client", lambda: fake)
    state.clear_data_caches()

    cache_mod.cache_set_json("jobs:42:q1", [{"id": 1}], ttl=60)
    assert "karriere:v1:jobs:42:q1" in fake.store

    # Wipe local state to verify read comes from Redis
    state.CACHE["jobs"] = {}
    assert cache_mod.cache_get_json("jobs:42:q1") == [{"id": 1}]

    cache_mod.cache_set_json("tracker_42", [{"company": "Beta"}], ttl=60)
    assert "karriere:v1:tracker_42" in fake.store

    cache_mod.clear_all_caches()
    assert "karriere:v1:jobs:42:q1" not in fake.store
    assert "karriere:v1:tracker_42" not in fake.store


def test_broken_redis_falls_back_gracefully(monkeypatch):
    monkeypatch.setattr(cache_mod, "get_redis_client", lambda: _BrokenRedis())
    state.clear_data_caches()

    cache_mod.cache_set_json("jobs:7:k", [{"ok": True}], ttl=60)
    assert cache_mod.cache_get_json("jobs:7:k") == [{"ok": True}]

    cache_mod.set_desc_cached("https://example.com/job/1", "Python FastAPI")
    assert cache_mod.get_desc_cached("https://example.com/job/1") == "Python FastAPI"


def test_jobs_endpoint_uses_cache_and_clears_on_invalidation(monkeypatch, tmp_path):
    db_file = tmp_path / "test_cache.db"
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr("src.dashboard.routers.jobs.DB_PATH", str(db_file))
    monkeypatch.setattr("src.dashboard.dismissals.sync_dismissals_from_json", lambda *a, **kw: 0)

    from src.db.database import get_db_connection, setup_db

    setup_db(str(db_file))
    conn = get_db_connection(str(db_file))
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO jobs (company, title, url, location, description, scraped_at, portal) "
        "VALUES ('Acme', 'Python Dev', 'https://example.com/1', 'Berlin', 'Python', '2026-12-23', 'linkedin')"
    )
    conn.commit()
    conn.close()

    fake = _FakeRedis()
    monkeypatch.setattr(cache_mod, "get_redis_client", lambda: fake)
    state.clear_data_caches()

    from src.dashboard.app import create_app

    client = TestClient(create_app())
    r1 = client.get("/api/jobs?dataset=linkedin")
    assert r1.status_code == 200
    assert len(r1.json()) == 1
    assert any(k.startswith("karriere:v1:jobs:") for k in fake.store)

    # Cached response survives even if local RAM cache is cleared
    state.CACHE["jobs"] = {}
    r2 = client.get("/api/jobs?dataset=linkedin")
    assert r2.status_code == 200
    assert len(r2.json()) == 1

    state.clear_data_caches()
    assert not any(k.startswith("karriere:v1:jobs:") for k in fake.store)
