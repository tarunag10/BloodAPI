# Changelog

## v1.0.0 (2026-12-31)

- Toolchain pinned to Blood `0.0.28` (root + desktop packages, CI workflows and SHA-256).
- Domain completion: status-class counters (`info_1xx`, `redirect_3xx`, `client_error_4xx`, `server_error_5xx`), `samples`, latency `min_ms`/`max_ms`/`avg_ms`, `error_rate_pct`, nearest-rank `p50_ms`/`p95_ms`.
- Validation: item limit 4096, input text limit 1 MiB (`input too large`), status range 100..=599, overflow-safe total latency.
- `workflow_tests.blood`: 15 tests covering classification, boundaries, limits, percentiles, rounding and determinism.
- Desktop app: header, description, editable input, Analyze / Load sample / Clear buttons, summary panel lines and status line; 8 UI tests.
- Evaluation harness in `evals/` (17 held-out cases, scorer helpers, native eval binary, Python runner, 4 scorer tests).
- Benchmarks: added `bench_percentiles` alongside `bench_workflow`.
- Integration fixtures expanded to 14 cases; docs (`README.md`, `CONTRIBUTING.md`, `AGENTS.md`, `docs/ARCHITECTURE.md`), examples, `LICENSE`.

## v0.1.0

- Initial experimental BloodAPI CLI: `Item`/`Request`/`Response`, `plan`, `process_json`, 3 workflow tests, desktop prototype and integration fixtures.
