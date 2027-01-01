# BloodAPI

An HTTP edge gateway written in Blood 0.0.28: longest-prefix routing to upstreams, HS256 JWT auth,
per-principal token-bucket rate limiting, an LRU+TTL byte-budgeted response cache with
single-flight coalescing, a per-route circuit breaker, a log-linear latency histogram / metrics
snapshot, an admin JSON API and a live dark dashboard — all in one native binary, with the SHA-256,
HMAC, JWT, limiter, cache, breaker and histogram engines implemented from scratch in pure Blood
and unit-tested (no `std.crypto`). Toolchain: Blood `0.0.28`. License: MIT (`LICENSE`).

## Status

**Working and verified on this host** (`blood check` ok, `blood test` → 54 passed / 0 failed,
`blood build blood_api.main -o bloodapi` ok, live server curl-verified):

- Pure engine modules: `sha256.blood` (SHA-256 + HMAC-SHA256, RFC vectors), `jwt.blood` (base64url,
  compact HS256 verify, typ/alg/exp/nbf/iat/iss/aud, constant-time compare), `ratelimit.blood`
  (token bucket with refill math, retry-after, LRU key eviction, idle GC, `SharedLimiter` wrapper),
  `cache.blood` (LRU + TTL + byte budget, counters, hit ratio), `singleflight.blood` (in-flight
  coalescing table), `breaker.blood` (closed/open/half-open with probe permits and cooldown),
  `metrics.blood` (log-linear histogram, per-route counters, JSON snapshot).
- Pipeline (`gateway.blood`): route match → JWT auth → rate limit → cache (GET, TTL) →
  single-flight → breaker → proxy → cache store → metrics. Every stage is also exercised
  directly by unit tests with an injected clock.
- HTTP layer (`server.blood`): `http.App` with dashboard, `/api/stats`, `/api/routes`,
  `/api/health`, `POST /api/cache/clear`, built-in `/api/echo`, and a wildcard proxy catch-all
  through `http.Client` (real sockets, `tls.Disabled`, plain `http://` upstreams). A
  `local://echo` upstream scheme lets `gateway.json` demo the whole pipeline in one process.
- CLI (`main.blood`): `serve --port 8114 --config gateway.json`, `bench [n]`, `verify-jwt`,
  `token`, `help`.
- Dashboard (`web_ui.blood`): dark inline HTML/CSS/JS, 1 s polling, stat cards (RPS, p50/p99,
  cache hit %, breaker states), per-route table, breakers/limiters table, latency sparkline on
  `<canvas>`, and a "try it" panel that sends requests through the gateway and shows `X-Cache`
  and `X-RateLimit-Remaining`. No CDN.
- Tests: 54 (engine unit tests + HTTP tests through `http.call` with `http.Client.Stub`).

**Partial / caveats:**

- The end-to-end socket benchmark ran with **N=5000** (not the brief's 20,000) because this host's
  loopback HTTP is slow (~0.3–1 ms/request); medians of 3 runs, both thread modes. Blood **loses**
  to the bare Node echo server there — see the numbers below.
- The in-process benchmark measures a synthetic single-threaded GET workload (64 keys cycling,
  one fixed valid JWT, 1M rps limit, 60 s TTL, stub upstream) — it is a pipeline-cost comparison,
  not an HTTP-server benchmark.
- Upstream responses are buffered fully in memory (4 MiB cap per response) and re-served as
  `text/plain`-style `http.Response.text` bodies with the upstream `Content-Type`.
- `blood lint` reports 165 advisory warnings (mostly `needless_clone` on string literals); not fixed.

**Not done yet:**

- TLS termination for inbound HTTPS and HTTPS upstreams (`tls.Disabled` is provided; no TLS backend
  wired).
- Admin API auth; the dashboard and admin endpoints are open on the listen address (loopback by
  default in `http.serve`).
- Config hot-reload / admin config mutation; route table is loaded once at startup.
- Persistent metrics or cache across restarts; everything is in-process.
- Streaming request/response bodies, WebSockets, method allowlists per route, header rewriting,
  retries, per-client-IP rate limiting (limit key is JWT `sub`, or `X-Forwarded-For`/`anon` for
  open routes).
- Sub-microsecond histogram resolution below 1 µs (buckets are 1 µs wide up to 512 µs, then
  log-linear).

## Quickstart

Environment (Blood 0.0.28 + clang 18):

```bash
export PATH="$HOME/.blood/bin:$PATH"
export BLOOD_CC=$HOME/.local/clang18/bin/clang
```

Build, check, test, run:

```bash
blood pkg lock
blood check
blood test                       # 54 tests
blood build blood_api.main -o bloodapi

./bloodapi help
./bloodapi serve --port 8114 --config gateway.json
```

Other CLI commands:

```bash
./bloodapi token --secret dev-secret --sub alice --ttl 3600   # mint a demo HS256 JWT
./bloodapi verify-jwt "$TOKEN" --secret dev-secret [--iss bloodapi] [--aud gateway]
./bloodapi bench 200000                                       # in-process JSON benchmark
```

`gateway.json` (the shipped demo config) routes `/api/` to the built-in `local://echo`
upstream (rate-limited, cached 2 s), `/svc/` to `local://echo` behind JWT auth with a 5 rps
burst limit, and `/open/` with no auth/limit/cache. Point any route's `upstream` at a real
`http://host:port` to proxy over sockets.

## API reference

All responses carry `X-Request-Id`, `X-Route`, `X-Latency-Us`; proxied/pipeline responses add
`X-Cache: HIT|MISS|BYPASS`; rate-limited routes add `X-RateLimit-Remaining` / `X-RateLimit-Limit`,
and 429s add `Retry-After` (seconds). Errors are `{"error":"<code>","message":"<text>"}`:
`missing_token`, `jwt_*`, `rate_limited`, `breaker_open`, `upstream_unreachable` (502),
`not_found` (404).

Admin + own API (always local):

| Method | Path | Description |
|---|---|---|
| GET | `/` | dark dashboard UI |
| GET | `/api/health` | `{"ok":true,"service":"bloodapi","routes":N,"uptime_ms":...}` |
| GET | `/api/stats` | metrics (rps, p50/p95/p99 µs, status classes), cache, flights, breakers, limiters, routes |
| GET | `/api/routes` | configured route table with `count` |
| POST | `/api/cache/clear` | `{"cleared":N}` |
| GET/POST | `/api/echo` | built-in echo (when no configured route matches `/api/echo`; otherwise it flows through the `/api/` route) |

Demo transcript (server started with `./bloodapi serve --port 8114 --config gateway.json` and
`TOK=$(./bloodapi token --secret dev-secret --sub burst)`):

```console
$ curl -s -i http://127.0.0.1:8114/svc/items
HTTP/1.1 401 Unauthorized
X-Cache: BYPASS
X-Request-Id: req-1
X-Route: /svc/
X-Latency-Us: 100
Content-Type: application/json

{"error":"missing_token","message":"route requires an Authorization: Bearer token"}

$ curl -s -i -H "Authorization: Bearer $TOK" http://127.0.0.1:8114/svc/items
HTTP/1.1 200 OK
X-Cache: MISS
X-Request-Id: req-2
X-Route: /svc/
X-Latency-Us: 91
X-RateLimit-Remaining: 4
X-RateLimit-Limit: 5
Content-Type: application/json

{"ok":true,"method":"GET","path":"/items","query":"","echo":"","upstream":"local://echo"}

$ curl -s -i -H "Authorization: Bearer $TOK" http://127.0.0.1:8114/svc/items
HTTP/1.1 200 OK
X-Cache: HIT
X-Request-Id: req-3
X-Route: /svc/
X-Latency-Us: 69
X-RateLimit-Remaining: 3
X-RateLimit-Limit: 5

$ for i in 1 2 3 4 5 6 7; do curl -s -o /dev/null -w "%{http_code} " \
    -H "Authorization: Bearer $TOK2" http://127.0.0.1:8114/svc/burst$i; done
200 200 200 200 200 429 429

$ curl -s -i -H "Authorization: Bearer $TOK2" http://127.0.0.1:8114/svc/burst8
HTTP/1.1 429 Too Many Requests
X-Cache: BYPASS
X-RateLimit-Remaining: 0
X-RateLimit-Limit: 5
Retry-After: 1
Content-Type: application/json

{"error":"rate_limited","message":"retry in ... ms"}

$ curl -s http://127.0.0.1:8114/api/stats
{"uptime_ms":...,"metrics":{"requests":3,"rps":0,"p50_us":9,"p95_us":92,"p99_us":92,
 "status":{"2xx":2,"4xx":1,"5xx":0},"cache_hits":1,"auth_failed":1,...
 "cache":{"entries":1,"bytes":167,"hits":1,"misses":1,"hit_ratio_bp":5000,...},
 "breakers":[{"route":"/svc/","state":"closed",...}],"limiters":[...],"routes":[...]}}
```

A real-socket proxy run was also verified with curl: route `/svc/` → `http://127.0.0.1:8117`
(echo upstream) answered `200` with `X-Cache: MISS` then `HIT` (latency 4349 µs → 43 µs); an
unreachable route `/dead/` → `http://127.0.0.1:8199` answered `502` twice and then `503` with
`Retry-After: 3`, with `/api/stats` showing the `/dead/` breaker `open`, `upstream_errors: 2`,
`breaker_open: 2`.

`gateway.json` fields (object form; a bare JSON route array is also accepted):

- top-level: `secret` (JWT HS256 secret), optional `issuer`, `audience`, `leeway_s`,
  `require_exp`, `cache_max_bytes` (8 MiB), `cache_max_entries` (4096), `limit_keys` (4096).
- per route: `prefix`, `upstream` (`http://host:port` or `local://echo`), `strip_prefix`,
  `auth`, `limit_rps` (token-bucket capacity and refill/s; 0 disables), `cache_ttl_ms` (GET cache
  TTL; 0 disables), `breaker`, `failure_threshold` (5), `cooldown_ms` (5000).

Auth header: `Authorization: Bearer <compact HS256 JWS>`; claims `exp` required by default,
`nbf`/`iat` checked when present, optional `iss`/`aud` pinning via config. `sub` becomes the rate
limit principal.

## Architecture

```
                 ┌──────────────────────────── one Blood binary ────────────────────────────┐
  client ──HTTP──► http.App  Gateway (server.blood)                                         │
                 │   ├─ GET /            → web_ui.blood (inline dark dashboard)            │
                 │   ├─ /api/stats /api/routes /api/health /api/cache/clear               │
                 │   ├─ /api/echo        → local echo (or pipeline if a route matches)     │
                 │   └─ * catch-all      → run_pipeline (gateway.blood)                    │
                 │                         1 route long-prefix match (RouterBuilder ids)   │
                 │                         2 JWT HS256 verify (jwt.blood; SHA-256+HMAC)     │
                 │                         3 token-bucket limit (ratelimit.blood)          │
                 │                         4 cache GET → HIT reply (cache.blood)            │
                 │                         5 single-flight Wait/Leader (singleflight.blood)│
                 │                         6 circuit breaker allow/probe (breaker.blood)  │
                 │                         7 proxy: local://echo or http.Client.execute ──┼──► upstream
                 │                         8 finish: breaker bookkeeping, cache store,    │
                 │                           metrics record (metrics.blood)                │
                 └────────────────────────────────────────────────────────────────────────┘
```

Sources: `sha256.blood`, `jwt.blood`, `ratelimit.blood`, `cache.blood`, `singleflight.blood`,
`breaker.blood`, `metrics.blood` (pure engines, no effects); `gateway.blood` (pipeline state
machine + admin JSON); `server.blood` (`http.App` layer, proxy, echo); `web_ui.blood` (dashboard);
`main.blood` (CLI); `server_tests.blood` (HTTP tests). `bench/` holds `bench.py`, `baseline.py`,
`loadgen.py`, `e2e.py`, `echo_server.py`, `echo_server.js` and the recorded JSON results.
`docs/ARCHITECTURE.md` has the deeper design notes.

## Benchmarks

Measured on this host: **AMD EPYC Processor (with IBPB) · 8 CPUs · Linux 6.8.0-163-generic ·
Python 3.14.9 · node v26.15.1**.

### 1. In-process pipeline: Blood vs same-pipeline Python (`bench/bench.py`)

Command: `python3 bench/bench.py --runs 3 --n 200000` (binary built with
`blood build blood_api.main -o bloodapi`). Workload: 200,000 GETs cycling over 64 keys through
route match → HS256 JWT verify → token bucket → LRU+TTL cache → single-flight/breaker →
stub upstream → metrics; no sockets. Python baseline (`bench/baseline.py`) performs the same
stages with stdlib `hmac`/`base64`/`json`, dicts and `OrderedDict`. Medians of 3 runs:

| metric | Blood | Python baseline | Blood speedup |
|---|---:|---:|---:|
| Throughput | 190,012 req/s | 45,248 req/s | 4.20x |
| Elapsed (N=200000) | 1052.6 ms | 4420.1 ms | 4.20x |
| p50 latency | 5,000 ns | 16,181 ns | 3.24x |
| p95 latency | 7,000 ns | 36,991 ns | 5.28x |
| p99 latency | 23,000 ns | 94,482 ns | 4.11x |
| Cache hit ratio | 0.99968 | 0.99968 | = |

Methodology notes: Blood percentiles are log-linear histogram bucket upper bounds; Python
percentiles are nearest-rank over exact per-request samples. Raw runs and host info are in
`bench/results.json`.

### 2. End-to-end sockets: Blood gateway vs Node echo (`bench/e2e.py`)

Command: `python3 bench/e2e.py --runs 3 --n 5000`. Blood gateway (`./bloodapi serve --port 8114
--config bench/gateway_e2e.json`) proxies `/e2e/*` through a real loopback `http.Client` call to
the Python echo upstream `bench/echo_server.py` on 8117; the Node baseline is `bench/echo_server.js`
(`node:http`) on 8116. Same keep-alive load generator (`bench/loadgen.py`, `http.client`),
N=5000 per run, medians of 3:

| case | Blood gateway (proxy → python echo) | Node echo (direct) | Blood speedup |
|---|---:|---:|---:|
| 1 thread, N=5000 | 231 req/s · p50 2,570 µs · p99 31,448 µs | 588 req/s · p50 916 µs · p99 11,955 µs | 0.39x **(Blood loses)** |
| 8 threads, N=5000 | 378 req/s · p50 13,216 µs · p99 127,099 µs | 1,104 req/s · p50 4,350 µs · p99 49,125 µs | 0.34x **(Blood loses)** |

Why Blood loses here: the comparison is a full gateway (pipeline + metrics + an extra proxy hop to
the Python upstream) against a bare Node echo server, on a host whose loopback HTTP is slow
(Python's own `http.server` echo served only ~1,061 req/s sequentially in an ad-hoc check). The
in-process number above shows Blood's engine is fast; the end-to-end gap is HTTP-server and
proxy overhead. Raw runs in `bench/e2e_results.json`. **Not run:** the brief's N=20,000 variant
(too slow on this host) and a Node-proxied-to-same-upstream equal-work variant.

## Tests

`blood test` runs the 54 tests in the engine modules and `server_tests.blood`: RFC 6234/4231
SHA-256 and HMAC vectors, base64url and JWT cases (valid, expired, nbf, bad signature, bad alg,
bad base64, issuer/audience), token-bucket refill/burst/retry-after/GC/eviction, cache LRU order,
TTL expiry, byte budget, single-flight Wait→HIT, breaker transitions under a fake clock,
histogram bucket/percentile checks, config decode (object + array forms), and HTTP tests via
`http.call` + `http.Client.Stub`: dashboard/health/routes/stats, 401 missing/bad token, 200
MISS→HIT with `X-Cache`, 429 + `Retry-After`, breaker 503 after 5xx, 502 transport failure,
404 unknown route, `/api/echo`, cache clear, dashboard content.

## Roadmap

1. Real-socket throughput work: keep-alive upstream pooling tuning, fewer copies in the proxy
   path, and an equal-work Node-proxy end-to-end benchmark at N=20,000.
2. TLS: inbound HTTPS and HTTPS upstreams (`tls` backend, SNI/certs from config).
3. Admin API auth, config reload (`POST /api/config/reload`), and per-route method/header rules.
4. Cache/metrics persistence, cache invalidation by tag/prefix, response streaming.
5. Histogram: finer buckets below 1 µs and Prometheus text exposition alongside JSON stats.
6. More HTTP-layer tests for breaker half-open recovery and single-flight under concurrent
   `http.call` tasks.

## Blood fleet

Part of the [BloodWorks](https://github.com/tarunag10/BloodWorks) Blood fleet — hub README, [catalog](https://github.com/tarunag10/BloodWorks/blob/main/catalog.json) and the generated [verification ledger](https://github.com/tarunag10/BloodWorks/blob/main/docs/FLEET_VERIFICATION.md).

<details>
<summary>All 30 Blood repositories</summary>

- [BloodWorks](https://github.com/tarunag10/BloodWorks) — hub: catalog, ledger, shared packages
- [Blood-AI-Switchboard](https://github.com/tarunag10/Blood-AI-Switchboard)
- [BloodAPI](https://github.com/tarunag10/BloodAPI)
- [BloodAgentOS](https://github.com/tarunag10/BloodAgentOS)
- [BloodBenchmark](https://github.com/tarunag10/BloodBenchmark)
- [BloodBrowser](https://github.com/tarunag10/BloodBrowser)
- [BloodBuild](https://github.com/tarunag10/BloodBuild)
- [BloodCache](https://github.com/tarunag10/BloodCache)
- [BloodCode](https://github.com/tarunag10/BloodCode)
- [BloodContextForge](https://github.com/tarunag10/BloodContextForge)
- [BloodContract](https://github.com/tarunag10/BloodContract)
- [BloodDB](https://github.com/tarunag10/BloodDB)
- [BloodDeploy](https://github.com/tarunag10/BloodDeploy)
- [BloodDocument](https://github.com/tarunag10/BloodDocument)
- [BloodDrive](https://github.com/tarunag10/BloodDrive)
- [BloodEvidence](https://github.com/tarunag10/BloodEvidence)
- [BloodFlow](https://github.com/tarunag10/BloodFlow)
- [BloodGit](https://github.com/tarunag10/BloodGit)
- [BloodInference](https://github.com/tarunag10/BloodInference)
- [BloodLegalLint](https://github.com/tarunag10/BloodLegalLint)
- [BloodObserve](https://github.com/tarunag10/BloodObserve)
- [BloodQueue](https://github.com/tarunag10/BloodQueue)
- [BloodReason](https://github.com/tarunag10/BloodReason)
- [BloodRegulatory](https://github.com/tarunag10/BloodRegulatory)
- [BloodResearch](https://github.com/tarunag10/BloodResearch)
- [BloodStudio](https://github.com/tarunag10/BloodStudio)
- [BloodTerminal](https://github.com/tarunag10/BloodTerminal)
- [BloodTest](https://github.com/tarunag10/BloodTest)
- [BloodTransaction](https://github.com/tarunag10/BloodTransaction)
- [BloodVector](https://github.com/tarunag10/BloodVector)

</details>


## Landing page and Vercel deployment

`site/index.html` is a self-contained static landing page for this project (inline CSS/JS, one
`screenshot.png`, no external fonts or CDNs). `vercel.json` at the repo root points at it.

**Vercel dashboard:** import this repository → Framework Preset **Other** → Root Directory `./` →
Build Command *(leave empty)* → Output Directory `site` → Deploy. The page is served at `/`.

**Vercel CLI:**

```sh
npm i -g vercel
vercel login
vercel --prod
```

**From CI or another agent with a token** (never commit the token):

```sh
VERCEL_TOKEN="$VERCEL_TOKEN" npx vercel --prod --yes
```
