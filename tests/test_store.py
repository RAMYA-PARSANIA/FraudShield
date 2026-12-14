import time

from app.store import MiniRedis, Store


def test_keys_expire(monkeypatch):
    r = MiniRedis()
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    r.set("session", "asha", ex=60)
    assert r.get("session") == "asha"
    now[0] += 61
    assert r.get("session") is None


def test_lists_are_trimmed_and_newest_first():
    r = MiniRedis()
    for i in range(5):
        r.lpush("items", str(i))
    r.ltrim("items", 0, 2)
    assert r.lrange("items", 0, -1) == ["4", "3", "2"]


def test_pipeline_runs_commands_in_order():
    r = MiniRedis()
    r.pipeline().hincrby("stats", "total", 2).hincrby("stats", "total", 3).execute()
    assert r.hgetall("stats") == {"total": "5"}


def test_users_are_created_once():
    store = Store(MiniRedis())
    assert store.create_user("asha", {"password": "x"})
    assert not store.create_user("asha", {"password": "y"})
    assert store.user("asha") == {"password": "x"}
