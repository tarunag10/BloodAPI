# Evals

Held-out evaluation harness for BloodAPI.

## Methodology

- **Golden cases**: `evals/cases.json` contains 17 held-out cases, each with an `id`, a raw JSON `input` string (fed to `process_json`) and the exact `expected` `Response` object. Cases cover status-class boundaries (100/199/200/300/399/500/599), mixed classes, error-rate and average rounding, nearest-rank p50/p95 for small and medium samples, latency overflow at `u64::MAX`, invalid statuses, zero latencies and a 4096-item capacity boundary.
- **Invariants checked per case**: the full `Response` is compared field-by-field (`responses_equal`): `ok`, `error`, class counters, `samples`, `total_ms`, `min_ms`, `max_ms`, `avg_ms`, `error_rate_pct`, `p50_ms`, `p95_ms`. Any decode failure is a failed case (sentinel error `"__decode_failed__"` never matches an expected case).
- **Score**: `pass_rate_bps = round(passed * 10000 / total)` in basis points (0 = 0). `failed_ids` lists the ids of failing cases.
- **Threshold**: the eval binary exits `0` only when `pass_rate_bps >= 9000` (90% pass rate); otherwise `1`. `evals/run.py` additionally asserts the threshold and that `passed + failed == total`.

## Files

- `eval.blood`: `namespace blood_api` — `EvalCase`, `EvalReport`, scorer helpers (`score_bps`, `threshold_ok`, `responses_equal`) and `pub fn eval_main() -> u8`. Also defines `namespace blood_api.eval_app` with `pub fn main()` because Blood requires a binary entry that uses capabilities to be named `main`.
- `eval_tests.blood`: unit tests for the scorer helpers (`blood test` picks them up).
- `cases.json`: held-out golden cases.
- `run.py`: builds the binary and runs it on `cases.json`.

## Commands

```bash
blood test                       # includes evals/eval_tests.blood
blood build blood_api.eval_app.main -o evals/eval_app
./evals/eval_app evals/cases.json
python3 evals/run.py             # builds, runs, asserts pass_rate_bps >= 9000
```
