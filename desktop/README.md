# BloodAPI native desktop app

A small native Blood UI over the BloodAPI domain kernel. It validates and summarizes supplied HTTP response metadata; it makes no network requests.

## Features

- Header and short description.
- Editable JSON input field (pre-filled with a built-in 5-sample example).
- **Analyze** — validates the input and fills the summary panel; shows the domain error string on invalid status/overflow/too-large input, `Invalid JSON` on malformed input.
- **Load sample** — restores the built-in sample JSON.
- **Clear** — empties the input and resets the summary.
- Summary panel lines: success (2xx), errors (4xx/5xx), total latency, average, p50, p95, error rate and a status line.

## Kernel parity

`kernel.blood` is a namespace-renamed snapshot of the repository's `workflow.blood` up to `pub fn bench_workflow`. CI checks exact parity, so domain changes in the root must be mirrored here.

## Commands

```bash
blood pkg lock
blood check
blood lint
blood test
blood test --engine native
blood build api_desktop.main -o desktop-app
blood bench
```

## Limitations

Exploratory headless-tested UI prototype; no networking, no persistence, integer-only statistics.
