"""Recent predictions and counters for the dashboard.

With several API pods behind one service, the dashboard must see every pod's
results, so in Kubernetes they go to Redis. Locally an in-memory store is enough.
"""

import json
import threading
from collections import deque

RECENT_LIMIT = 200
RECENT_KEY = "fraudshield:recent"
STATS_KEY = "fraudshield:stats"


class MemoryStore:
    def __init__(self):
        self._recent = deque(maxlen=RECENT_LIMIT)
        self._stats = {"total": 0, "flagged": 0}
        self._lock = threading.Lock()

    def add(self, record):
        with self._lock:
            self._recent.appendleft(record)
            self._stats["total"] += 1
            self._stats["flagged"] += int(record["is_fraud"])

    def recent(self, limit):
        with self._lock:
            return list(self._recent)[:limit]

    def stats(self):
        with self._lock:
            return dict(self._stats)


class RedisStore:
    def __init__(self, url):
        import redis

        self.redis = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)

    def add(self, record):
        pipe = self.redis.pipeline()
        pipe.lpush(RECENT_KEY, json.dumps(record))
        pipe.ltrim(RECENT_KEY, 0, RECENT_LIMIT - 1)
        pipe.hincrby(STATS_KEY, "total", 1)
        if record["is_fraud"]:
            pipe.hincrby(STATS_KEY, "flagged", 1)
        pipe.execute()

    def recent(self, limit):
        return [json.loads(item) for item in self.redis.lrange(RECENT_KEY, 0, limit - 1)]

    def stats(self):
        raw = self.redis.hgetall(STATS_KEY)
        return {"total": int(raw.get("total", 0)), "flagged": int(raw.get("flagged", 0))}


def make_store(redis_url=None):
    return RedisStore(redis_url) if redis_url else MemoryStore()
