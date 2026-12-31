# BloodAPI architecture

## Layers

1. **Domain (`workflow.blood`)** — pure, capability-free functions and records.
   - `Item { status: u64, latency_ms: u64 }`, `Request { items: Vec<Item> }`, `Response { ...16 fields... }` with `@derive(std.Json)` so decode/encode are generated.
   - `plan(req: Request) -> Response`: validates in one pass, accumulating counts, `min_ms`/`max_ms`, `total_ms` (overflow-checked with `bloodworks.fits`) and a `latencies` vector. After the pass it rounds `avg_ms` and `error_rate_pct` half-up using quotient/remainder (no multiplication overflow), sorts the latencies and reads nearest-rank `p50_ms`/`p95_ms`.
   - `process_json(text) -> str fails { std.json.Bad }`: rejects text over 1 MiB with an encoded `bad("input too large")`, then decodes, plans, encodes.
   - Constants `MAX_ITEMS = 4096`, `MAX_INPUT_BYTES = 1048576`.
   - Error responses are constructed by `bad(message)` with all numeric fields zero, keeping the original strings (`invalid HTTP status`, `latency overflow`, `item limit`).
2. **CLI (`main.blood`)** — reads stdin up to `MAX_INPUT_BYTES + 1` bytes, calls `process_json`, writes the JSON to stdout. Exit codes: 0 success (including `ok:false` validation results), 1 `std.sys.IoError`, 2 `std.Malformed` / `std.json.Bad`.
3. **Desktop (`desktop/`)** — separate Blood package depending on `ui` (with FFI allowance) and `bloodworks`.
   - `kernel.blood` is an exact namespace-renamed snapshot of the domain prefix (everything before `pub fn bench_workflow`), verified by the desktop CI workflow.
   - `main.blood`: `Msg { Edit(str), Analyze, LoadSample, Clear }`, `State` with input + status + seven summary lines, `analyze_summary(input)` returning a `Summary`, and `draw`/`on` for the `ui.Scene`/`ui.View` API. Status line shows `Ready`, `Analysis complete: N samples`, `Invalid JSON`, `Input exceeds 1 MiB`, `Sample loaded`, or the domain error string.
4. **Evaluation (`evals/`)** — `eval.blood` declares `namespace blood_api` with `EvalCase`, `EvalReport`, `score_bps`, `threshold_ok`, `responses_equal`, `eval_main`, plus `namespace blood_api.eval_app { pub fn main() }` as the binary entry wrapper (Blood requires entries with `needs` to be `main`). `run.py` builds and asserts `pass_rate_bps >= 9000`.
5. **Fixtures (`tests/`)** — `cases.json` golden inputs/expected outputs exercised through the compiled `app` binary by `integration.py` (exact JSON equality), plus malformed inputs must exit 2.

## Statistics semantics

- `success` = count(200..=299); `errors` = count(status >= 400) (i.e. 4xx + 5xx).
- `info_1xx`, `redirect_3xx`, `client_error_4xx`, `server_error_5xx` partition statuses by class.
- `samples` = number of items processed; all zero when `ok` is false.
- `avg_ms` = half-up rounded `total_ms / samples`; `error_rate_pct` = half-up rounded `errors * 100 / samples`; both 0 for empty input.
- `p50_ms`/`p95_ms` = nearest-rank: `index = ceil(p * n / 100) - 1` on ascending sorted latencies; 0 for empty input.
- Overflow-safety: only `total_ms` can overflow; it is checked per item with `bloodworks.fits`. Rounded divisions use quotient/remainder so neither numerator amplification nor remainder doubling can overflow for `n <= 4096`.

## Benchmarks

`bench_workflow` exercises JSON decode/encode on a two-item payload; `bench_percentiles` builds 4096 items and runs `plan` (sorting + percentile selection) each step, mixing `p50_ms` and `p95_ms` with `black_box`.

## Dependencies

`bloodworks` core (Git, pinned rev) supplies `bloodworks.fits`. The desktop package additionally uses the sibling `ui` package with `allow_ffi: true` and the `blood_ui_live_relayout_cb` callback allowance.
