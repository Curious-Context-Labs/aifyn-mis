# -*- coding: utf-8 -*-
"""Key-value storage for the AiFyn cloud (WORKPLAN P2-4).

Two backends with the same methods:
- UpstashStore: Upstash Redis over its REST API (env KV_REST_API_URL, KV_REST_API_TOKEN, the names Vercel's
  Upstash integration sets), through httpx.
- MemoryStore: an in-process stand-in for tests and local runs (not persistent; one process only).

Only a small Redis subset is used: strings with expiry, counters, lists, sets and hashes. Values are strings;
callers store JSON text where they need structure.
"""
import fnmatch
import os
import threading
import time

import httpx


class Store:
    kind = "base"

    def get(self, key): raise NotImplementedError
    def set(self, key, value, ex=None, nx=False): raise NotImplementedError
    def delete(self, *keys): raise NotImplementedError
    def incr(self, key, ex=None): raise NotImplementedError
    def expire(self, key, seconds): raise NotImplementedError
    def ttl(self, key): raise NotImplementedError
    def rpush(self, key, *values): raise NotImplementedError
    def lpop(self, key): raise NotImplementedError
    def lrange(self, key, start, stop): raise NotImplementedError
    def ltrim(self, key, start, stop): raise NotImplementedError
    def lrem(self, key, count, value): raise NotImplementedError
    def sadd(self, key, *members): raise NotImplementedError
    def srem(self, key, *members): raise NotImplementedError
    def smembers(self, key): raise NotImplementedError
    def hset(self, key, mapping): raise NotImplementedError
    def hget(self, key, field): raise NotImplementedError
    def hgetall(self, key): raise NotImplementedError
    def hdel(self, key, *fields): raise NotImplementedError
    def scan_keys(self, pattern): raise NotImplementedError


class MemoryStore(Store):
    kind = "memory"

    def __init__(self, clock=time.time):
        self._d, self._exp, self._lock, self.clock = {}, {}, threading.RLock(), clock

    def _live(self, key):
        e = self._exp.get(key)
        if e is not None and self.clock() >= e:
            self._d.pop(key, None)
            self._exp.pop(key, None)
        return key in self._d

    def _typed(self, key, factory):
        if not self._live(key):
            self._d[key] = factory()
        v = self._d[key]
        if not isinstance(v, type(factory())):
            raise TypeError(f"WRONGTYPE {key}")
        return v

    def get(self, key):
        with self._lock:
            return self._d[key] if self._live(key) and isinstance(self._d[key], str) else None

    def set(self, key, value, ex=None, nx=False):
        with self._lock:
            if nx and self._live(key):
                return False
            self._d[key] = str(value)
            self._exp.pop(key, None)
            if ex:
                self._exp[key] = self.clock() + int(ex)
            return True

    def delete(self, *keys):
        with self._lock:
            n = 0
            for k in keys:
                if self._live(k):
                    n += 1
                self._d.pop(k, None)
                self._exp.pop(k, None)
            return n

    def incr(self, key, ex=None):
        with self._lock:
            new = not self._live(key)
            v = int(self._d.get(key, "0")) + 1
            self._d[key] = str(v)
            if new and ex:
                self._exp[key] = self.clock() + int(ex)
            return v

    def expire(self, key, seconds):
        with self._lock:
            if not self._live(key):
                return False
            self._exp[key] = self.clock() + int(seconds)
            return True

    def ttl(self, key):
        with self._lock:
            if not self._live(key):
                return -2
            e = self._exp.get(key)
            return -1 if e is None else max(0, int(round(e - self.clock())))

    def rpush(self, key, *values):
        with self._lock:
            lst = self._typed(key, list)
            lst.extend(str(v) for v in values)
            return len(lst)

    def lpop(self, key):
        with self._lock:
            if not self._live(key):
                return None
            lst = self._typed(key, list)
            v = lst.pop(0) if lst else None
            if not lst:
                self.delete(key)
            return v

    def lrange(self, key, start, stop):
        with self._lock:
            if not self._live(key):
                return []
            lst = self._typed(key, list)
            stop = len(lst) if stop == -1 else stop + 1
            return list(lst[start:stop])

    def ltrim(self, key, start, stop):
        with self._lock:
            if self._live(key):
                lst = self._typed(key, list)
                stop = len(lst) if stop == -1 else stop + 1
                lst[:] = lst[start:stop]
                if not lst:
                    self.delete(key)
            return True

    def lrem(self, key, count, value):
        with self._lock:
            if not self._live(key):
                return 0
            lst = self._typed(key, list)
            n, out = 0, []
            for v in lst:
                if v == str(value) and (count == 0 or n < count):
                    n += 1
                    continue
                out.append(v)
            lst[:] = out
            if not lst:
                self.delete(key)
            return n

    def sadd(self, key, *members):
        with self._lock:
            s = self._typed(key, set)
            before = len(s)
            s.update(str(m) for m in members)
            return len(s) - before

    def srem(self, key, *members):
        with self._lock:
            if not self._live(key):
                return 0
            s = self._typed(key, set)
            n = sum(1 for m in members if str(m) in s)
            s.difference_update(str(m) for m in members)
            if not s:
                self.delete(key)
            return n

    def smembers(self, key):
        with self._lock:
            return set(self._typed(key, set)) if self._live(key) else set()

    def hset(self, key, mapping):
        with self._lock:
            h = self._typed(key, dict)
            n = sum(1 for k in mapping if str(k) not in h)
            h.update({str(k): str(v) for k, v in mapping.items()})
            return n

    def hget(self, key, field):
        with self._lock:
            return self._typed(key, dict).get(str(field)) if self._live(key) else None

    def hgetall(self, key):
        with self._lock:
            return dict(self._typed(key, dict)) if self._live(key) else {}

    def hdel(self, key, *fields):
        with self._lock:
            if not self._live(key):
                return 0
            h = self._typed(key, dict)
            n = sum(1 for f in fields if h.pop(str(f), None) is not None)
            if not h:
                self.delete(key)
            return n

    def scan_keys(self, pattern):
        with self._lock:
            return sorted(k for k in list(self._d) if self._live(k) and fnmatch.fnmatchcase(k, pattern))


class StoreError(RuntimeError):
    pass


class UpstashStore(Store):
    """Upstash Redis REST: POST <url> with a JSON command array, bearer token; answers {"result": ...}."""
    kind = "upstash"

    def __init__(self, url, token, client=None, timeout=10.0):
        self.url, self.token = url.rstrip("/"), token
        self.client = client or httpx.Client(timeout=timeout)

    def cmd(self, *args):
        r = self.client.post(self.url, json=[str(a) for a in args],
                             headers={"Authorization": f"Bearer {self.token}"})
        try:
            d = r.json()
        except ValueError:
            raise StoreError(f"store answered HTTP {r.status_code}")
        if r.status_code != 200 or "error" in d:
            raise StoreError(str(d.get("error") or f"HTTP {r.status_code}")[:200])
        return d.get("result")

    @staticmethod
    def _pairs(flat):
        flat = flat or []
        return {flat[i]: flat[i + 1] for i in range(0, len(flat), 2)}

    def get(self, key):
        return self.cmd("GET", key)

    def set(self, key, value, ex=None, nx=False):
        a = ["SET", key, value] + (["EX", int(ex)] if ex else []) + (["NX"] if nx else [])
        return self.cmd(*a) == "OK"

    def delete(self, *keys):
        return int(self.cmd("DEL", *keys)) if keys else 0

    def incr(self, key, ex=None):
        v = int(self.cmd("INCR", key))
        if v == 1 and ex:
            self.cmd("EXPIRE", key, int(ex))
        return v

    def expire(self, key, seconds):
        return bool(self.cmd("EXPIRE", key, int(seconds)))

    def ttl(self, key):
        return int(self.cmd("TTL", key))

    def rpush(self, key, *values):
        return int(self.cmd("RPUSH", key, *values))

    def lpop(self, key):
        return self.cmd("LPOP", key)

    def lrange(self, key, start, stop):
        return list(self.cmd("LRANGE", key, start, stop) or [])

    def ltrim(self, key, start, stop):
        return self.cmd("LTRIM", key, start, stop) == "OK"

    def lrem(self, key, count, value):
        return int(self.cmd("LREM", key, count, value))

    def sadd(self, key, *members):
        return int(self.cmd("SADD", key, *members))

    def srem(self, key, *members):
        return int(self.cmd("SREM", key, *members))

    def smembers(self, key):
        return set(self.cmd("SMEMBERS", key) or [])

    def hset(self, key, mapping):
        flat = [x for kv in mapping.items() for x in kv]
        return int(self.cmd("HSET", key, *flat))

    def hget(self, key, field):
        return self.cmd("HGET", key, field)

    def hgetall(self, key):
        return self._pairs(self.cmd("HGETALL", key))

    def hdel(self, key, *fields):
        return int(self.cmd("HDEL", key, *fields))

    def scan_keys(self, pattern):
        out, cur = set(), "0"
        while True:
            cur, keys = self.cmd("SCAN", cur, "MATCH", pattern, "COUNT", 500)
            out.update(keys or [])
            if str(cur) == "0":
                return sorted(out)


def store_from_env(env=None):
    """Upstash when KV_REST_API_URL and KV_REST_API_TOKEN are set, otherwise the in-memory store."""
    env = os.environ if env is None else env
    url, tok = env.get("KV_REST_API_URL"), env.get("KV_REST_API_TOKEN")
    if url and tok:
        return UpstashStore(url, tok)
    return MemoryStore()
