"""Optional Redis-backed cache with seamless in-memory fallback.

When ``REDIS_URL`` is configured and reachable, dashboard read caches
(``/api/jobs``, ``/api/tracker``, job descriptions) are stored in Redis so
multiple workers/restarts share warm state. When ``REDIS_URL`` is unset or
Redis is unavailable, every operation falls back transparently to the
in-process dictionaries in :mod:`src.dashboard.state`.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Any

from src.core.logger import get_logger
from src.dashboard import state

logger = get_logger(__name__)

_KEY_PREFIX = "karriere:v1:"
_DESC_TTL_SECONDS = 60 * 60 * 24  # 24 hours
_LOCAL_JOBS_CACHE_MAX = 50

_REDIS_CLIENT: Any = None
_REDIS_URL_BOUND: str = ""
_REDIS_LOCK = threading.Lock()


def get_redis_url() -> str:
    """Return configured REDIS_URL or empty string."""
    return os.getenv("REDIS_URL", "").strip()


def get_redis_client() -> Any | None:
    """Return a lazily initialized Redis client, or None if disabled/unavailable."""
    global _REDIS_CLIENT, _REDIS_URL_BOUND
    url = get_redis_url()
    if not url:
        return None
    if _REDIS_CLIENT is not None and _REDIS_URL_BOUND == url:
        return _REDIS_CLIENT
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None and _REDIS_URL_BOUND == url:
            return _REDIS_CLIENT
        try:
            import redis

            client = redis.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
            _REDIS_CLIENT = client
            _REDIS_URL_BOUND = url
            return _REDIS_CLIENT
        except Exception as exc:
            logger.debug(f"[Cache] Redis unavailable, using in-memory fallback: {exc}")
            return None


def close_redis_client() -> None:
    """Close the active Redis client pool (used on shutdown/tests)."""
    global _REDIS_CLIENT, _REDIS_URL_BOUND
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None:
            try:
                _REDIS_CLIENT.close()
            except Exception:
                pass
            _REDIS_CLIENT = None
            _REDIS_URL_BOUND = ""


def _full_key(key: str) -> str:
    return f"{_KEY_PREFIX}{key}"


def _local_bucket(key: str) -> tuple[dict, str]:
    if key.startswith("jobs:"):
        bucket = state.CACHE.setdefault("jobs", {})
        return bucket, key
    return state.CACHE, key


def cache_get_json(key: str, *, ttl: int = state.CACHE_TTL_SECONDS) -> Any | None:
    """Fetch a JSON-serialized entry from Redis, falling back to state.CACHE."""
    client = get_redis_client()
    if client is not None:
        try:
            raw = client.get(_full_key(key))
            if raw is not None:
                return json.loads(raw)
        except Exception as exc:
            logger.debug(f"[Cache] Redis GET failed for {key}: {exc}")

    bucket, local_key = _local_bucket(key)
    entry = bucket.get(local_key)
    if isinstance(entry, dict) and "data" in entry and "time" in entry:
        if (time.time() - float(entry["time"])) < ttl:
            return entry["data"]
        bucket.pop(local_key, None)
    return None


def cache_set_json(key: str, value: Any, *, ttl: int = state.CACHE_TTL_SECONDS) -> None:
    """Store a JSON-serialized entry in Redis (if enabled) and state.CACHE."""
    client = get_redis_client()
    if client is not None:
        try:
            payload = json.dumps(value, default=str)
            client.setex(_full_key(key), int(ttl), payload)
        except Exception as exc:
            logger.debug(f"[Cache] Redis SETEX failed for {key}: {exc}")

    bucket, local_key = _local_bucket(key)
    if key.startswith("jobs:") and len(bucket) >= _LOCAL_JOBS_CACHE_MAX:
        for k in list(bucket.keys())[:10]:
            bucket.pop(k, None)
    bucket[local_key] = {"data": value, "time": time.time()}


def cache_delete_prefix(prefix: str) -> None:
    """Delete all keys starting with ``prefix`` from Redis and state.CACHE."""
    client = get_redis_client()
    if client is not None:
        try:
            pattern = f"{_KEY_PREFIX}{prefix}*"
            cursor = 0
            while True:
                cursor, keys = client.scan(cursor=cursor, match=pattern, count=200)
                if keys:
                    client.delete(*keys)
                if cursor == 0:
                    break
        except Exception as exc:
            logger.debug(f"[Cache] Redis SCAN/DEL failed for {prefix}: {exc}")

    if prefix.startswith("jobs"):
        state.CACHE["jobs"] = {}
    else:
        for k in list(state.CACHE.keys()):
            if k.startswith(prefix):
                if k == "tracker":
                    state.CACHE["tracker"] = None
                else:
                    state.CACHE.pop(k, None)


def get_desc_cached(url: str) -> str | None:
    """Retrieve a cached job description by URL from Redis or DESC_CACHE."""
    if not url:
        return None
    if url in state.DESC_CACHE:
        return state.DESC_CACHE[url]
    client = get_redis_client()
    if client is not None:
        try:
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
            val = client.get(_full_key(f"desc:{digest}"))
            if val is not None:
                state.set_desc_cache(url, val)
                return val
        except Exception as exc:
            logger.debug(f"[Cache] Redis desc GET failed: {exc}")
    return None


def set_desc_cached(url: str, desc: str) -> None:
    """Store a job description in DESC_CACHE and Redis (24h TTL)."""
    if not url:
        return
    state.set_desc_cache(url, desc)
    client = get_redis_client()
    if client is not None:
        try:
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
            client.setex(_full_key(f"desc:{digest}"), _DESC_TTL_SECONDS, desc)
        except Exception as exc:
            logger.debug(f"[Cache] Redis desc SETEX failed: {exc}")


def clear_all_caches() -> None:
    """Invalidate job and tracker caches in both Redis and in-memory state."""
    cache_delete_prefix("jobs")
    cache_delete_prefix("tracker")
