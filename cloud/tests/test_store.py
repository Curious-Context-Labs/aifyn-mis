"""Both store backends behave the same; Upstash is exercised through a fake REST endpoint (httpx.MockTransport)."""
import json

import httpx
import pytest

from aifyn_cloud.store import MemoryStore, StoreError, UpstashStore, store_from_env


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def fake_upstash(backing, token="tok"):
    """A tiny Upstash REST server in front of a MemoryStore."""
    def handler(req):
        if req.headers.get("authorization") != f"Bearer {token}":
            return httpx.Response(401, json={"error": "Unauthorized"})
        a = json.loads(req.content)
        c, k, rest = a[0].upper(), (a[1] if len(a) > 1 else None), a[2:]
        m = backing
        if c == "GET": r = m.get(k)
        elif c == "SET":
            ex = int(rest[rest.index("EX") + 1]) if "EX" in rest else None
            r = "OK" if m.set(k, rest[0], ex=ex, nx="NX" in rest) else None
        elif c == "DEL": r = m.delete(*a[1:])
        elif c == "INCR": r = m.incr(k)
        elif c == "EXPIRE": r = int(m.expire(k, int(rest[0])))
        elif c == "TTL": r = m.ttl(k)
        elif c == "RPUSH": r = m.rpush(k, *rest)
        elif c == "LPOP": r = m.lpop(k)
        elif c == "LRANGE": r = m.lrange(k, int(rest[0]), int(rest[1]))
        elif c == "LTRIM": m.ltrim(k, int(rest[0]), int(rest[1])); r = "OK"
        elif c == "LREM": r = m.lrem(k, int(rest[0]), rest[1])
        elif c == "SADD": r = m.sadd(k, *rest)
        elif c == "SREM": r = m.srem(k, *rest)
        elif c == "SMEMBERS": r = sorted(m.smembers(k))
        elif c == "HSET": r = m.hset(k, dict(zip(rest[::2], rest[1::2])))
        elif c == "HGET": r = m.hget(k, rest[0])
        elif c == "HGETALL": r = [x for kv in m.hgetall(k).items() for x in kv]
        elif c == "HDEL": r = m.hdel(k, *rest)
        elif c == "SCAN": r = ["0", m.scan_keys(a[3])]
        else: return httpx.Response(400, json={"error": f"ERR unknown command {c}"})
        return httpx.Response(200, json={"result": r})
    return handler


@pytest.fixture(params=["memory", "upstash"])
def pair(request):
    clock = Clock()
    mem = MemoryStore(clock=clock)
    if request.param == "memory":
        return mem, clock
    client = httpx.Client(transport=httpx.MockTransport(fake_upstash(mem)))
    return UpstashStore("https://example-kv.upstash.io", "tok", client=client), clock


def test_strings_counters_expiry(pair):
    s, clock = pair
    assert s.get("a") is None
    assert s.set("a", "1") and s.get("a") == "1"
    assert s.set("a", "2", nx=True) is False and s.get("a") == "1"
    assert s.set("b", "x", ex=60) and s.ttl("b") == 60 and s.ttl("a") == -1 and s.ttl("zz") == -2
    clock.t += 61
    assert s.get("b") is None
    assert s.incr("n", ex=10) == 1 and s.incr("n", ex=10) == 2
    clock.t += 11
    assert s.get("n") is None
    assert s.delete("a", "nope") == 1


def test_lists_sets_hashes(pair):
    s, _ = pair
    assert s.rpush("q", "m1", "m2", "m3") == 3
    assert s.lrange("q", 0, -1) == ["m1", "m2", "m3"]
    assert s.lpop("q") == "m1"
    assert s.lrem("q", 0, "m3") == 1 and s.lrange("q", 0, -1) == ["m2"]
    s.rpush("h", *[str(i) for i in range(10)])
    s.ltrim("h", -3, -1)
    assert s.lrange("h", 0, -1) == ["7", "8", "9"]
    assert s.sadd("s", "a", "b", "a") == 2 and s.smembers("s") == {"a", "b"}
    assert s.srem("s", "a") == 1 and s.smembers("s") == {"b"}
    assert s.hset("x", {"f": "1", "g": "2"}) == 2
    assert s.hget("x", "f") == "1" and s.hgetall("x") == {"f": "1", "g": "2"}
    assert s.hdel("x", "f") == 1 and s.hgetall("x") == {"g": "2"}
    assert s.scan_keys("x*") == ["x"]


def test_upstash_errors_and_env():
    client = httpx.Client(transport=httpx.MockTransport(fake_upstash(MemoryStore(), token="right")))
    with pytest.raises(StoreError):
        UpstashStore("https://kv.example", "wrong", client=client).get("a")
    assert store_from_env({}).kind == "memory"
    assert store_from_env({"KV_REST_API_URL": "https://kv.example", "KV_REST_API_TOKEN": "t"}).kind == "upstash"
