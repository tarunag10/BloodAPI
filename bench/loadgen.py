#!/usr/bin/env python3
"""Fair HTTP load generator (keep-alive, per-thread connections) for the end-to-end benchmark.

Usage: python3 bench/loadgen.py --host 127.0.0.1 --port 8114 --path "/e2e/bulk?x=" --n 20000 --threads 8
Prints one JSON line: requests, errors, elapsed_ms, req_per_s, p50_us, p95_us, p99_us.
"""
import argparse
import http.client
import json
import threading
import time


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    idx = int((p / 100.0) * (len(sorted_vals) - 1) + 0.5)
    if idx >= len(sorted_vals):
        idx = len(sorted_vals) - 1
    return sorted_vals[idx]


def worker(host, port, path, n, out, idx):
    conn = http.client.HTTPConnection(host, port, timeout=15)
    lat = []
    errors = 0
    for i in range(n):
        t0 = time.perf_counter_ns()
        try:
            conn.request("GET", f"{path}{i}", headers={"Connection": "keep-alive"})
            resp = conn.getresponse()
            resp.read()
            if resp.status != 200:
                errors += 1
        except Exception:
            errors += 1
            try:
                conn.close()
            except Exception:
                pass
            conn = http.client.HTTPConnection(host, port, timeout=15)
        lat.append(time.perf_counter_ns() - t0)
    try:
        conn.close()
    except Exception:
        pass
    out[idx] = (lat, errors)


def run(host, port, path, n, threads):
    per = n // threads
    out = [None] * threads
    th = [threading.Thread(target=worker, args=(host, port, path, per, out, i)) for i in range(threads)]
    t0 = time.perf_counter_ns()
    for t in th:
        t.start()
    for t in th:
        t.join()
    elapsed = time.perf_counter_ns() - t0
    lat = []
    errors = 0
    for l, e in out:
        lat.extend(l)
        errors += e
    lat.sort()
    n_done = len(lat)
    s = elapsed / 1e9
    return {
        "requests": n_done,
        "errors": errors,
        "threads": threads,
        "elapsed_ms": elapsed / 1e6,
        "req_per_s": n_done / s if s > 0 else 0.0,
        "p50_us": percentile(lat, 50) / 1000.0,
        "p95_us": percentile(lat, 95) / 1000.0,
        "p99_us": percentile(lat, 99) / 1000.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--path", default="/e2e/bulk?x=")
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--threads", type=int, default=1)
    args = ap.parse_args()
    print(json.dumps(run(args.host, args.port, args.path, args.n, args.threads)))


if __name__ == "__main__":
    main()
