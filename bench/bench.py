#!/usr/bin/env python3
"""Runs BloodAPI's in-process pipeline benchmark against the Python same-pipeline baseline.

Usage (from repo root, after `blood build blood_api.main -o bloodapi`):
    python3 bench/bench.py [--runs 3] [--n 200000] [--blood ./bloodapi]

Prints a markdown table of medians over `--runs` runs and writes bench/results.json with
host info, raw runs, medians and speedups. Every number comes from a real run on this host.
"""
import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cpu_model():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def run_json(cmd):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr}\n{p.stdout}")
    line = p.stdout.strip().splitlines()[-1]
    try:
        return json.loads(line)
    except json.JSONDecodeError as e:
        raise SystemExit(f"bad JSON from {' '.join(cmd)}: {e}\n{line}")


def check(res, n):
    assert res["n"] == n, (res["n"], n)
    assert res["requests"] == n, (res["requests"], n)
    # 64 keys: first pass of 64 misses, the rest hits
    assert res["cache_hits"] + res["cache_misses"] == n, (res["cache_hits"], res["cache_misses"], n)
    assert res["cache_misses"] == min(64, n), res["cache_misses"]


def collect(runs, cmd, n):
    out = []
    for _ in range(runs):
        res = run_json(cmd)
        check(res, n)
        out.append(res)
    return out


def med(runs, key):
    return statistics.median(r[key] for r in runs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--n", type=int, default=200000)
    ap.add_argument("--blood", default=os.path.join(ROOT, "bloodapi"))
    args = ap.parse_args()
    n = args.n
    py = sys.executable

    blood_cmd = [args.blood, "bench", str(n)]
    py_cmd = [py, os.path.join(ROOT, "bench", "baseline.py"), str(n)]
    blood_runs = collect(args.runs, blood_cmd, n)
    py_runs = collect(args.runs, py_cmd, n)

    b_rps = med(blood_runs, "req_per_s")
    p_rps = med(py_runs, "req_per_s")
    speed = b_rps / p_rps if p_rps > 0 else float("inf")
    rows = [
        ("Throughput", f"{b_rps:,.0f} req/s", f"{p_rps:,.0f} req/s", f"{speed:.2f}x"),
        ("Elapsed (N={})".format(n), f"{med(blood_runs, 'elapsed_ms'):.1f} ms", f"{med(py_runs, 'elapsed_ms'):.1f} ms", f"{med(py_runs, 'elapsed_ms') / med(blood_runs, 'elapsed_ms'):.2f}x"),
        ("p50 latency", f"{med(blood_runs, 'p50_ns')} ns", f"{med(py_runs, 'p50_ns')} ns", f"{med(py_runs, 'p50_ns') / max(1, med(blood_runs, 'p50_ns')):.2f}x"),
        ("p95 latency", f"{med(blood_runs, 'p95_ns')} ns", f"{med(py_runs, 'p95_ns')} ns", f"{med(py_runs, 'p95_ns') / max(1, med(blood_runs, 'p95_ns')):.2f}x"),
        ("p99 latency", f"{med(blood_runs, 'p99_ns')} ns", f"{med(py_runs, 'p99_ns')} ns", f"{med(py_runs, 'p99_ns') / max(1, med(blood_runs, 'p99_ns')):.2f}x"),
        ("Cache hit ratio", f"{med(blood_runs, 'cache_hit_ratio'):.5f}", f"{med(py_runs, 'cache_hit_ratio'):.5f}", "="),
    ]

    lines = []
    host = f"{cpu_model()} · {os.cpu_count()} CPUs · {platform.system()} {platform.release()} · Python {platform.python_version()}"
    lines.append(f"Host: {host}")
    lines.append("")
    lines.append("| metric | Blood | Python baseline | Blood speedup |")
    lines.append("|---|---:|---:|---:|")
    for name, b, p, sp in rows:
        mark = " **(Blood loses)**" if sp != "=" and sp.endswith("x") and float(sp[:-1]) < 1.0 else ""
        lines.append(f"| {name} | {b} | {p} | {sp}{mark} |")
    lines.append("")
    lines.append(f"Medians of {args.runs} runs, N={n}, single-threaded in-process pipeline (no sockets); raw runs in bench/results.json.")
    print("\n".join(lines))

    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "cpu_model": cpu_model(),
            "nproc": os.cpu_count(),
            "os": platform.platform(),
            "python": platform.python_version(),
        },
        "methodology": {
            "runs": args.runs,
            "n": n,
            "keys": 64,
            "blood_command": " ".join(blood_cmd),
            "python_baseline": "bench/baseline.py — same pipeline in Python: longest-prefix route match, HS256 JWT verify (stdlib hmac + base64 + json), per-key token bucket, OrderedDict LRU+TTL cache, single-flight/breaker bookkeeping, latency recording; in-process loop, no sockets",
            "note": "Blood percentiles are log-linear histogram bucket upper bounds; Python percentiles are nearest-rank over exact per-request samples.",
        },
        "medians": {
            "blood": {
                "req_per_s": b_rps,
                "elapsed_ms": med(blood_runs, "elapsed_ms"),
                "p50_ns": med(blood_runs, "p50_ns"),
                "p95_ns": med(blood_runs, "p95_ns"),
                "p99_ns": med(blood_runs, "p99_ns"),
                "cache_hit_ratio": med(blood_runs, "cache_hit_ratio"),
            },
            "python": {
                "req_per_s": p_rps,
                "elapsed_ms": med(py_runs, "elapsed_ms"),
                "p50_ns": med(py_runs, "p50_ns"),
                "p95_ns": med(py_runs, "p95_ns"),
                "p99_ns": med(py_runs, "p99_ns"),
                "cache_hit_ratio": med(py_runs, "cache_hit_ratio"),
            },
            "speedup_blood_over_python": speed,
        },
        "raw": {"blood": blood_runs, "python": py_runs},
    }
    out_path = os.path.join(ROOT, "bench", "results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    print(f"wrote {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
