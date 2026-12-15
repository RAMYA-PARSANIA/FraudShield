"""Shared state for the API: predictions, cases, blocked cards, users and sessions.

Several API pods run behind one service, so in Kubernetes everything lives in
Redis and every pod sees the same data. Without REDIS_URL (local runs, tests)
MiniRedis keeps the same data in memory, so the logic below is written once.
"""

import json
import threading
import time

PREFIX = "fraudshield:"
RECENT_LIMIT = 200
CASE_LIMIT = 500
CARD_HISTORY = 10
CARD_TTL = 24 * 3600
CASE_TTL = 7 * 24 * 3600

# fields kept in a card's history; the full record is in the recent list and the logs
HISTORY_FIELDS = (
    "txn_id", "scored_at", "merchant", "merchant_category", "city", "amount",
    "fraud_probability", "is_fraud", "decision",
)


class MiniRedis:
    """The handful of Redis commands the store uses, kept in memory."""

    def __init__(self):
        self._data = {}
        self._expires = {}
        self._lock = threading.RLock()

    def _live(self, key):
        # Expiry is lazy, like Redis itself: nothing sweeps old keys in the
        # background, a key is dropped the first time it is read past its deadline.
        deadline = self._expires.get(key)
        if deadline is not None and deadline <= time.monotonic():
            self._data.pop(key, None)
            self._expires.pop(key, None)
        return self._data.get(key)

    def pipeline(self):
        return _Pipeline(self)

    def get(self, key):
        with self._lock:
            return self._live(key)

    def mget(self, keys):
        with self._lock:
            return [self._live(k) for k in keys]

    def set(self, key, value, ex=None):
        with self._lock:
            self._data[key] = str(value)
            self._expires.pop(key, None)
            if ex:
                self._expires[key] = time.monotonic() + ex

    def delete(self, *keys):
        with self._lock:
            for key in keys:
                self._data.pop(key, None)
                self._expires.pop(key, None)

    def expire(self, key, seconds):
        with self._lock:
            if self._live(key) is not None:
                self._expires[key] = time.monotonic() + seconds

    def incr(self, key):
        with self._lock:
            value = int(self._live(key) or 0) + 1
            self._data[key] = str(value)
            return value

    def lpush(self, key, *values):
        with self._lock:
            items = self._live(key)
            if items is None:
                items = self._data[key] = []
            for value in values:
                items.insert(0, value)

    @staticmethod
    def _span(items, start, stop):
        # Redis ranges include the stop index, and -1 means the last item
        return items[start:(stop % len(items) + 1) if stop < 0 and items else stop + 1]

    def ltrim(self, key, start, stop):
        with self._lock:
            items = self._live(key)
            if items is not None:
                items[:] = self._span(items, start, stop)

    def lrange(self, key, start, stop):
        with self._lock:
            return list(self._span(self._live(key) or [], start, stop))

    def hget(self, key, field):
        with self._lock:
            return (self._live(key) or {}).get(field)

    def hgetall(self, key):
        with self._lock:
            return dict(self._live(key) or {})

    def hset(self, key, field, value):
        with self._lock:
            self._data.setdefault(key, {})[field] = str(value)

    def hsetnx(self, key, field, value):
        with self._lock:
            table = self._data.setdefault(key, {})
            if field in table:
                return False
            table[field] = str(value)
            return True

    def hdel(self, key, field):
        with self._lock:
            return int((self._live(key) or {}).pop(field, None) is not None)

    def hincrby(self, key, field, amount=1):
        with self._lock:
            table = self._data.setdefault(key, {})
            table[field] = str(int(table.get(field, 0)) + amount)


class _Pipeline:
    def __init__(self, client):
        self._client = client
        self._calls = []

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self._calls.append((name, args, kwargs))
            return self
        return queue

    def execute(self):
        with self._client._lock:
            return [getattr(self._client, name)(*a, **kw) for name, a, kw in self._calls]


def _load(raw):
    return json.loads(raw) if raw else None


class Store:
    def __init__(self, client):
        self.r = client

    @staticmethod
    def key(*parts):
        return PREFIX + ":".join(parts)

    # predictions

    def add_prediction(self, record, open_case):
        """Record a scored transaction everywhere it is needed, in one round trip.

        The recent feed, the counters, the card's history and (for flagged
        transactions) the review case are all written through a single pipeline,
        so a pod never leaves the dashboard totals out of step with the feed.
        """
        stats = self.key("stats")
        pipe = self.r.pipeline()
        pipe.lpush(self.key("recent"), json.dumps(record))
        pipe.ltrim(self.key("recent"), 0, RECENT_LIMIT - 1)
        pipe.hincrby(stats, "total", 1)
        if record["is_fraud"]:
            pipe.hincrby(stats, "flagged", 1)
        if record["decision"] == "decline":
            pipe.hincrby(stats, "declined", 1)

        card = self.key("card", record["card_id"])
        pipe.lpush(card, json.dumps({f: record[f] for f in HISTORY_FIELDS}))
        pipe.ltrim(card, 0, CARD_HISTORY - 1)
        pipe.expire(card, CARD_TTL)

        if open_case:
            case = {**record, "status": "open", "reviewed_by": None, "reviewed_at": None, "note": ""}
            pipe.set(self.key("case", record["txn_id"]), json.dumps(case), ex=CASE_TTL)
            pipe.lpush(self.key("cases"), record["txn_id"])
            pipe.ltrim(self.key("cases"), 0, CASE_LIMIT - 1)
        pipe.execute()

    def recent(self, limit):
        return [json.loads(item) for item in self.r.lrange(self.key("recent"), 0, limit - 1)]

    def stats(self):
        raw = self.r.hgetall(self.key("stats"))
        names = ("total", "flagged", "declined", "confirmed", "legitimate")
        return {name: int(raw.get(name, 0)) for name in names}

    def card_history(self, card_id):
        return [json.loads(item) for item in self.r.lrange(self.key("card", card_id), 0, CARD_HISTORY - 1)]

    # cases

    def cases(self):
        ids = self.r.lrange(self.key("cases"), 0, CASE_LIMIT - 1)
        if not ids:
            return []
        raw = self.r.mget([self.key("case", txn_id) for txn_id in ids])
        return [json.loads(item) for item in raw if item]

    def case(self, txn_id):
        return _load(self.r.get(self.key("case", txn_id)))

    def save_review(self, case):
        pipe = self.r.pipeline()
        pipe.set(self.key("case", case["txn_id"]), json.dumps(case), ex=CASE_TTL)
        pipe.hincrby(self.key("stats"), case["status"], 1)
        pipe.execute()

    # blocked cards

    def block(self, card_id, info):
        self.r.hset(self.key("blocked"), card_id, json.dumps(info))

    def unblock(self, card_id):
        return bool(self.r.hdel(self.key("blocked"), card_id))

    def blocked(self, card_id):
        return _load(self.r.hget(self.key("blocked"), card_id))

    def all_blocked(self):
        return {card: json.loads(info) for card, info in self.r.hgetall(self.key("blocked")).items()}

    # users and sessions

    def user(self, username):
        return _load(self.r.hget(self.key("users"), username))

    def create_user(self, username, data):
        return bool(self.r.hsetnx(self.key("users"), username, json.dumps(data)))

    def update_user(self, username, data):
        self.r.hset(self.key("users"), username, json.dumps(data))

    def start_session(self, token, username, ttl):
        self.r.set(self.key("session", token), username, ex=ttl)

    def session_user(self, token):
        return self.r.get(self.key("session", token))

    def end_session(self, token):
        self.r.delete(self.key("session", token))

    def failed_logins(self, username):
        return int(self.r.get(self.key("failed", username)) or 0)

    def record_failed_login(self, username, window):
        failures = self.r.incr(self.key("failed", username))
        self.r.expire(self.key("failed", username), window)
        return failures

    def clear_failed_logins(self, username):
        self.r.delete(self.key("failed", username))


def make_store(redis_url=None):
    if not redis_url:
        return Store(MiniRedis())
    import redis

    client = redis.Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True)
    return Store(client)
