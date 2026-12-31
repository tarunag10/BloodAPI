# BloodAPI

Status: **complete v1.0.0**. Native Blood JSON CLI and desktop app that validate and summarize supplied HTTP response metadata (status codes and latencies). It performs **no HTTP requests** and uses no network access.

Part of [BloodWorks](https://github.com/tarunag10/BloodWorks). Toolchain: Blood `0.0.28`.

## What it does

Given a JSON array of response records `{ "status": <100..599>, "latency_ms": <u64> }`, BloodAPI validates each record and reports:

- `success`: count of 2xx responses (unchanged from v0.x)
- `errors`: count of 4xx and 5xx responses (unchanged from v0.x)
- `total_ms`: sum of latencies (overflow-safe, checked with `bloodworks.fits`)
- `samples`: number of items
- `info_1xx`, `redirect_3xx`, `client_error_4xx`, `server_error_5xx`: status-class counters
- `min_ms`, `max_ms`, `avg_ms`: integer latency bounds and rounded mean
- `error_rate_pct`: rounded percentage of `errors` out of `samples`
- `p50_ms`, `p95_ms`: nearest-rank percentiles on a sorted copy of the latencies

On validation failure the response is `{ "ok": false, "error": "<reason>", ...numeric fields zero }`. Error strings: `"invalid HTTP status"`, `"latency overflow"`, `"item limit"`, `"input too large"`.

## JSON contract

Input (stdin for the CLI):

```json
{"items":[{"status":200,"latency_ms":7},{"status":503,"latency_ms":9}]}
```

Output (stdout):

```json
{"ok":true,"error":"","success":1,"errors":1,"total_ms":16,"samples":2,"info_1xx":0,"redirect_3xx":0,"client_error_4xx":0,"server_error_5xx":1,"min_ms":7,"max_ms":9,"avg_ms":8,"error_rate_pct":50,"p50_ms":7,"p95_ms":9}
```

Example files: `examples/valid.json` and `examples/invalid.json`.

CLI exit codes: `0` valid input processed (including `ok: false` validation responses), `1` I/O failure, `2` malformed JSON or non-UTF-8 input.

## Limits

- `items` length: at most **4096**; a longer list returns `"item limit"`.
- Input text: at most **1 MiB** (1,048,576 bytes); larger input returns `"input too large"`.
- `status`: must be `100..=599`; otherwise `"invalid HTTP status"`.
- `latency_ms`: non-negative `u64`; the running total must not overflow `u64`, otherwise `"latency overflow"`.

## Quickstart

```bash
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build blood_api.main -o app
python3 tests/integration.py
blood bench
python3 evals/run.py
```

Run the CLI directly:

```bash
./app < examples/valid.json
```

## Desktop app

`desktop/` is a native Blood UI mirror of the domain kernel (`desktop/kernel.blood` is a namespace-renamed snapshot of the workflow logic, parity-checked in CI). It provides a header, description, editable JSON field, **Analyze**, **Load sample** and **Clear** buttons, and a summary panel with lines for success, errors, total latency, average, p50, p95, error rate and a status line.

```bash
cd desktop
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build api_desktop.main -o desktop-app
blood bench
```

## Architecture

- `workflow.blood`: `Item`, `Request`, `Response`, `plan`, `process_json`, benchmarks (`bench_workflow`, `bench_percentiles`).
- `main.blood`: stdin -> stdout JSON CLI with exit-code mapping.
- `workflow_tests.blood`: unit tests for classification, limits, percentiles, rounding, determinism.
- `desktop/`: UI app (`main.blood`), mirrored kernel (`kernel.blood`), UI tests (`desktop_tests.blood`).
- `evals/`: held-out evaluation harness (`eval.blood`, `eval_tests.blood`, `cases.json`, `run.py`, `README.md`).
- `tests/`: golden integration fixtures (`cases.json`, `integration.py`).
- `docs/ARCHITECTURE.md`: deeper design notes.

## Evaluation method

`evals/cases.json` holds held-out golden cases (17, including error paths, boundary statuses, rounding cases, latency overflow and a 4096-item capacity case). `evals/eval.blood` decodes each case, runs `process_json`, compares the decoded `Response` field-by-field, computes `pass_rate_bps` in basis points (rounded) and prints `{total, passed, failed, pass_rate_bps, failed_ids}`. The runner `python3 evals/run.py` builds the eval binary with `blood build blood_api.eval_app.main -o evals/eval_app` (Blood only allows a binary entry with capabilities to be named `main`; `eval_main` stays the public scorer entry and `eval_app.main` wraps it) and asserts `pass_rate_bps >= 9000`. See `evals/README.md`.

## Limitations

- Pure metadata validation and summarization only: no HTTP requests, no DNS, no sockets, no network.
- Percentiles are nearest-rank on a sorted copy, not interpolated.
- Integer-only statistics: `avg_ms` and `error_rate_pct` are rounded half-up; no floating point.
- Latency inputs must fit in `u64` milliseconds.
- The desktop app is a local prototype for headless-tested layout/interaction, not a production GUI.

## License

MIT, see `LICENSE`.
