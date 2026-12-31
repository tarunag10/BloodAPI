# BloodAPI architecture

BloodAPI is an HTTP edge gateway written in Blood 0.0.28. One binary contains pure engines, a
pipeline state machine, an `http.App` layer, an inline dashboard and a CLI.

## Modules

| file | kind | role |
|---|---|---|
| `sha256.blood` | pure | SHA-256, HMAC-SHA256, constant-time compare helpers; RFC vectors in tests |
| `jwt.blood` | pure | base64url (no padding), compact JWS parse, HS256 verify, claims checks (`alg`/`typ`/`exp`/`nbf`/`iat`/`iss`/`aud`), `jwt_sign`, `claims_json` |
| `ratelimit.blood` | pure + sync | per-key token buckets (capacity, refill/s, retry-after ms), LRU key eviction, idle GC; `SharedLimiter` mutex wrapper |
| `cache.blood` | pure | LRU + TTL cache keyed by `METHOD path?query`, byte-budgeted eviction, hits/misses/ratio counters |
| `singleflight.blood` | pure | `FlightTable`: Leader/Waiter roles, finish, stale cancellation, counters |
| `breaker.blood` | pure | closed/open/half-open breaker with injectable clock, failure threshold, cooldown, probe permits, counters |
| `metrics.blood` | pure | log-linear latency histogram (1 µs buckets to 512 µs, then log-linear), per-route counters, JSON snapshot with RPS and p50/p95/p99 µs |
| `gateway.blood` | pure pipeline | `GatewayConfig`/`RouteConfig` JSON decode (object or bare array), `GatewayState` with `begin` → `ProxyPlan`/`Reply`/`Wait`, `finish`, `poll_cache`, `stats_json`/`routes_json` |
| `server.blood` | effects | `http.App` layer `Gateway`: route table (one RouterBuilder id per endpoint), admin API, `/api/echo`, proxy catch-all via `http.Client`, `local://echo` synthetic upstream, `echo_outcome` |
| `web_ui.blood` | data | inline dark dashboard HTML/CSS/JS (no CDN); polls `/api/stats`, canvas sparkline, try-it panel |
| `main.blood` | CLI | `serve`, `bench`, `verify-jwt`, `token`, `help`; provides `std.sys.Host`, `std.tasks.PoolTasks`, `http.DnsLookup`, `tls.Disabled`, `http.Client.Reactor(allow_http, allow_private_ips)` |
| `server_tests.blood` | tests | HTTP-level tests through `http.call` + `http.Client.Stub` |

## Request pipeline (`GatewayState`)

`begin(InReq, now_ns, now_s)` returns one of:

- `Reply(OutResp)` — answered inside the pipeline (404, 401, 429, cache HIT, 503 breaker open).
- `Wait { cache_key, request_id, route }` — another request is the leader for this cacheable key;
  the server layer polls `poll_cache` (1 ms waits via `WaitFlag`, up to ~3 s) until the cache has
  the entry or the leader finished without caching.
- `Proxy(ProxyPlan)` — the server layer must call the upstream (or `local://echo`) and hand the
  `UpstreamOutcome` to `finish(plan, outcome, done_ns)`.

Order: `seq` request id → longest-prefix route match (404) → auth (only if `route.auth`; missing
token → `missing_token`, invalid → `jwt_*`) → token bucket per `prefix|principal` (429 +
`retry_after_ms`, `Retry-After = ms/1000 + 1`) → GET cache lookup when `cache_ttl_ms > 0`
(HIT returns cached status/body/CT) → single-flight `begin` when cacheable (Waiter) → breaker
`allow` when `route.breaker` (Rejected → 503 `breaker_open`, Probe sets `probe`) → `Proxy`.

`finish` records breaker success (`ok && status < 500`) or failure, notes upstream errors, releases
the flight, stores 200 responses in the cache when cacheable, records latency/bytes per route,
and returns an `OutResp` with `X-Cache` (`MISS` when cacheable else `BYPASS`).

The server holds `std.sync.Shared<std.sync.Mutex<GatewayState>>`; each pipeline transition runs
under `with_mutex`, and the upstream HTTP call runs outside the lock so slow upstreams do not
serialise unrelated routes.

## HTTP layer

`endpoints()` registers `/` (0), `/api/stats` (1), `/api/routes` (2), `POST /api/cache/clear` (3),
`/api/health` (4), then wildcard `GET/POST/PUT/DELETE/PATCH /*rest` (5..9). RouterBuilder requires
unique ids per registration (a duplicate-id `RouteConflict` makes the whole app fail to compile —
which surfaces as 500 from `http.call`); the handler groups ids 5..9 into the proxy branch.

- `GET /api/echo` (or `POST`) answers locally unless a configured route matches `/api/echo`, in
  which case it goes through the pipeline (used by the demo config and the dashboard try-it panel).
- `local://echo` upstream: `run_pipeline` skips `http.Client` and calls `echo_outcome(plan)`,
  echoing `method`, forwarded `path`, `query` and `body` as JSON.
- Real upstreams: `call_upstream` builds an `http.ClientRequest` (method, content-type, body bytes,
  2 s connect / 5 s headers / 15 s total timeout, 4 MiB cap), `http.Client.execute`, converts
  transport failures to `UpstreamOutcome{ok:false,status:502}` with `upstream_unreachable`.
- `http_response` maps `OutResp` to `http.Response.text` with `X-Cache`, `X-Request-Id`,
  `X-Route`, `X-Latency-Us`, optional `X-RateLimit-Remaining`/`Limit` and `Retry-After`.
- `main` provides `http.Client.Reactor` with `allow_http: true, allow_private_ips: true` (the
  fail-closed defaults reject plain `http://` and loopback) plus `tls.Disabled`.

## Concurrency and single-flight

- Engine tests cover the coalescing state machine deterministically: leader `begin` → second
  request gets `Wait` → `poll_cache` still Wait while in flight → leader `finish` caches → waiter
  `poll_cache` returns HIT. The HTTP layer polls with `WaitFlag.wait_timeout(1 ms)`.
- `GatewayState.gc(now_ns, idle_ns)` evicts idle limiter keys and cancels stale flights.

## Benchmarks

`bloodapi bench N` drives `GatewayState.begin/finish` directly over a synthetic `/api/` route:
64 keys cycling, one fixed HS256 JWT (`sub: bench`), 1,000,000 rps bucket, 60 s cache TTL,
closed breaker, stub upstream `200` JSON body. Per-request latency is observed in a fresh
`Histogram`. Output fields: `n`, `keys`, `elapsed_ns`, `elapsed_ms`, `req_per_s`, `p50_ns`,
`p95_ns`, `p99_ns`, `cache_hits`, `cache_misses`, `cache_hit_ratio`, `requests`.
`bench/baseline.py` mirrors the pipeline in Python. `bench/e2e.py` runs a real-socket comparison:
Blood gateway → `bench/echo_server.py` upstream vs `bench/echo_server.js` (node:http), driven by
`bench/loadgen.py`.

## Configuration

`GatewayConfig.decode` accepts either `{"secret": ..., "routes": [...]}` or a bare JSON array of
routes. Unknown fields are ignored; missing fields take defaults (`require_exp: true`,
cache 8 MiB / 4096 entries, limiter 4096 keys, breaker threshold 5, cooldown 5000 ms).
