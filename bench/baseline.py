#!/usr/bin/env python3
"""Same-pipeline Python baseline for BloodAPI's in-process benchmark.

Mirrors the Blood `GatewayState` pipeline over the same synthetic workload: longest-prefix
route match, HS256 JWT verification (base64url decode + JSON parse + HMAC-SHA256 via the
stdlib hmac module + constant-time compare + exp check), per-key token-bucket rate limiter,
OrderedDict LRU + TTL cache, single-flight role bookkeeping, closed circuit breaker, and
per-request latency recording. No sockets, no HTTP framing — the same scope as
`bloodapi bench N`.

Usage: python3 bench/baseline.py [N]
Prints one JSON object on stdout.
"""
import base64
import hashlib
import hmac
import json
import sys
import time
from collections import OrderedDict

SECRET = b"bench-secret"
KEYS = 64
CAPACITY = 1_000_000
REFILL_PER_SEC = 1_000_000
CACHE_TTL_NS = 60_000 * 1_000_000
CACHE_MAX_BYTES = 8_388_608
CACHE_MAX_ENTRIES = 4096


def b64url_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def b64url_decode(s: str):
    if len(s) % 4 == 1:
        return None
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except Exception:
        return None


def jwt_sign(secret: bytes, header: dict, payload: dict) -> str:
    h = b64url_encode(json.dumps(header, separators=(",", ":")).encode())
    p = b64url_encode(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{h}.{p}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{h}.{p}.{b64url_encode(sig)}"


def jwt_verify(token: str, secret: bytes, now_s: int):
    parts = token.split(".")
    if len(parts) != 3:
        return None
    h_b = b64url_decode(parts[0])
    p_b = b64url_decode(parts[1])
    s_b = b64url_decode(parts[2])
    if h_b is None or p_b is None or s_b is None:
        return None
    header = json.loads(h_b)
    if header.get("alg") != "HS256":
        return None
    expect = hmac.new(secret, f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256).digest()
    if len(s_b) != 32 or not hmac.compare_digest(s_b, expect):
        return None
    claims = json.loads(p_b)
    if "exp" not in claims or now_s >= int(claims["exp"]):
        return None
    return claims


class Limiter:
    __slots__ = ("capacity", "refill_per_sec", "buckets")

    def __init__(self, capacity, refill_per_sec):
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self.buckets = {}

    def take(self, key, now_ns):
        b = self.buckets.get(key)
        if b is None:
            # capacity in (tokens, last_ns) fixed-point; keep float tokens
            self.buckets[key] = [self.capacity - 1.0, now_ns]
            return True, self.capacity - 1
        tokens, last = b
        elapsed = now_ns - last
        if elapsed > 0:
            tokens = min(float(self.capacity), tokens + elapsed * (self.refill_per_sec / 1_000_000_000.0))
            b[1] = now_ns
        if tokens >= 1.0:
            tokens -= 1.0
            b[0] = tokens
            return True, int(tokens)
        b[0] = tokens
        return False, 0


class Cache:
    __slots__ = ("entries", "max_bytes", "max_entries", "total_bytes", "hits", "misses")

    def __init__(self, max_bytes, max_entries):
        self.entries = OrderedDict()
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.total_bytes = 0
        self.hits = 0
        self.misses = 0

    def get(self, key, now_ns):
        e = self.entries.get(key)
        if e is None:
            self.misses += 1
            return None
        if now_ns >= e[3] + e[4]:
            del self.entries[key]
            self.total_bytes -= len(key) + len(e[2])
            self.misses += 1
            return None
        self.hits += 1
        self.entries.move_to_end(key)
        return e

    def put(self, key, status, ctype, body, ttl_ns, now_ns):
        size = len(key) + len(body) + len(ctype) + 64
        if key in self.entries:
            self.total_bytes -= len(key) + len(self.entries[key][2])
            del self.entries[key]
        while self.entries and (self.total_bytes + size > self.max_bytes or len(self.entries) >= self.max_entries):
            old_key, old_e = self.entries.popitem(last=False)
            self.total_bytes -= len(old_key) + len(old_e[2])
        self.entries[key] = (status, ctype, body, now_ns, ttl_ns)
        self.total_bytes += size


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0
    idx = int((p / 100.0) * (len(sorted_vals) - 1) + 0.5)
    if idx >= len(sorted_vals):
        idx = len(sorted_vals) - 1
    return sorted_vals[idx]


def run(n: int):
    routes = [
        {
            "prefix": "/api/",
            "upstream": "http://bench.stub/api",
            "strip_prefix": True,
            "auth": True,
            "limit_rps": CAPACITY,
        }
    ]
    token = jwt_sign(
        SECRET,
        {"alg": "HS256", "typ": "JWT"},
        {"sub": "bench", "iss": "bloodapi", "aud": "gateway", "exp": 4102444800},
    )
    payload = '{"ok":true,"items":[1,2,3,4,5,6,7,8]}'
    limiter = Limiter(CAPACITY, REFILL_PER_SEC)
    cache = Cache(CACHE_MAX_BYTES, CACHE_MAX_ENTRIES)
    now_s = 1_700_000_000
    latencies = [0] * n
    ok2xx = 0
    started = time.perf_counter_ns()
    perf = time.perf_counter_ns
    for i in range(n):
        now = perf()
        path = f"/api/items/{i % KEYS}"
        # route match: longest prefix
        best = None
        best_len = 0
        for r in routes:
            if path.startswith(r["prefix"]) and len(r["prefix"]) > best_len:
                best, best_len = r, len(r["prefix"])
        if best is None:
            latencies[i] = perf() - now
            continue
        # auth
        claims = jwt_verify(token, SECRET, now_s)
        if claims is None or not claims.get("sub"):
            latencies[i] = perf() - now
            continue
        principal = claims["sub"]
        # rate limit
        allowed, remaining = limiter.take(f"{best['prefix']}|{principal}", now)
        if not allowed:
            latencies[i] = perf() - now
            continue
        # cache lookup (GET, ttl > 0)
        ck = f"GET {path}"
        hit = cache.get(ck, now)
        if hit is not None:
            ok2xx += 1
            latencies[i] = perf() - now
            continue
        # single-flight leader + closed breaker + stub upstream 200
        cache.put(ck, 200, "application/json", payload, CACHE_TTL_NS, now)
        ok2xx += 1
        latencies[i] = perf() - now
    elapsed = time.perf_counter_ns() - started
    latencies.sort()
    elapsed_s = elapsed / 1e9
    total_cache = cache.hits + cache.misses
    return {
        "n": n,
        "keys": KEYS,
        "elapsed_ns": elapsed,
        "elapsed_ms": elapsed / 1e6,
        "req_per_s": (n / elapsed_s) if elapsed_s > 0 else 0.0,
        "p50_ns": percentile(latencies, 50),
        "p95_ns": percentile(latencies, 95),
        "p99_ns": percentile(latencies, 99),
        "cache_hits": cache.hits,
        "cache_misses": cache.misses,
        "cache_hit_ratio": (cache.hits / total_cache) if total_cache else 0.0,
        "requests": n,
        "ok_2xx": ok2xx,
    }


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000
    if n <= 0:
        n = 1
    print(json.dumps(run(n)))


if __name__ == "__main__":
    main()
