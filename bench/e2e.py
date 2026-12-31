#!/usr/bin/env python3
"""End-to-end socket benchmark: Blood gateway (real HTTP proxy to a Python echo upstream)
vs a direct Node.js (node:http) echo server, driven by the same keep-alive load generator.

Usage (from repo root, after `blood build blood_api.main -o bloodapi`):
    python3 bench/e2e.py [--runs 3] [--n 20000]

Starts (and always stops by PID) on loopback:
  - python3 bench/echo_server.py 8117   (upstream behind the gateway)
  - node bench/echo_server.js 8116      (baseline echo server)
  - ./bloodapi serve --port 8114 --config bench/gateway_e2e.json
Then runs bench/loadgen.py against:
  - Blood:  http://127.0.0.1:8114/e2e/bulk?x=  (gateway -> proxy -> python echo upstream)
  - Node:   http://127.0.0.1:8116/bulk?x=      (node:http echo server, no proxy hop)
Sequential (1 thread) and 8 threads, N=20000 each, medians of --runs. Writes bench/e2e_results.json.
"""
import argparse
import json
import os
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = os.environ.get("NODE_BIN", "/home/tarun/.hermes/tools/node-26.15.1-linux-x64/bin/node")


def cpu_model():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def wait_port(port, timeout=8.0):
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def loadgen(port, path, n, threads):
    p = subprocess.run(
        [sys.executable, os.path.join(ROOT, "bench", "loadgen.py"),
         "--host", "127.0.0.1", "--port", str(port), "--path", path,
         "--n", str(n), "--threads", str(threads)],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    if p.returncode != 0:
        raise SystemExit(f"loadgen failed: {p.stderr}\n{p.stdout}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def med(runs, key):
    return statistics.median(r[key] for r in runs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--blood", default=os.path.join(ROOT, "bloodapi"))
    args = ap.parse_args()

    if not os.path.exists(args.blood):
        raise SystemExit(f"missing Blood binary {args.blood}; run: blood build blood_api.main -o bloodapi")
    if not os.path.exists(NODE):
        raise SystemExit(f"missing node at {NODE}; set NODE_BIN")

    procs = []
    try:
        procs.append(subprocess.Popen([sys.executable, os.path.join(ROOT, "bench", "echo_server.py"), "8117"]))
        procs.append(subprocess.Popen([NODE, os.path.join(ROOT, "bench", "echo_server.js"), "8116"]))
        procs.append(subprocess.Popen(
            [args.blood, "serve", "--port", "8114", "--config", os.path.join(ROOT, "bench", "gateway_e2e.json")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ))
        for port in (8116, 8117, 8114):
            if not wait_port(port):
                raise SystemExit(f"service on port {port} did not come up")

        # warm-up (fills keep-alive connections and JIT-ish caches)
        loadgen(8114, "/e2e/bulk?x=", 200, 1)
        loadgen(8116, "/bulk?x=", 200, 1)

        cases = []
        for threads in (1, 8):
            blood_runs = [loadgen(8114, "/e2e/bulk?x=", args.n, threads) for _ in range(args.runs)]
            node_runs = [loadgen(8116, "/bulk?x=", args.n, threads) for _ in range(args.runs)]
            b_rps = med(blood_runs, "req_per_s")
            n_rps = med(node_runs, "req_per_s")
            cases.append({
                "threads": threads,
                "n": args.n,
                "blood": {
                    "req_per_s": b_rps,
                    "p50_us": med(blood_runs, "p50_us"),
                    "p95_us": med(blood_runs, "p95_us"),
                    "p99_us": med(blood_runs, "p99_us"),
                    "errors": med(blood_runs, "errors"),
                    "raw": blood_runs,
                },
                "node": {
                    "req_per_s": n_rps,
                    "p50_us": med(node_runs, "p50_us"),
                    "p95_us": med(node_runs, "p95_us"),
                    "p99_us": med(node_runs, "p99_us"),
                    "errors": med(node_runs, "errors"),
                    "raw": node_runs,
                },
                "speedup_blood_over_node": b_rps / n_rps if n_rps > 0 else float("inf"),
            })
    finally:
        for p in procs:
            try:
                p.send_signal(signal.SIGTERM)
            except Exception:
                pass
        for p in procs:
            try:
                p.wait(timeout=3)
            except Exception:
                p.kill()

    host = f"{cpu_model()} · {os.cpu_count()} CPUs · {platform.system()} {platform.release()} · Python {platform.python_version()} · node {subprocess.run([NODE, '--version'], capture_output=True, text=True).stdout.strip()}"
    lines = [f"Host: {host}", "", "| case | Blood gateway (proxy -> python echo) | Node echo (direct) | Blood speedup |", "|---|---:|---:|---:|"]
    for c in cases:
        b = c["blood"]
        n = c["node"]
        label = f"{c['threads']} thread(s), N={c['n']}"
        sp = c["speedup_blood_over_node"]
        mark = " **(Blood loses)**" if sp < 1.0 else ""
        lines.append(
            f"| {label} | {b['req_per_s']:,.0f} req/s · p50 {b['p50_us']:.0f} µs · p99 {b['p99_us']:.0f} µs | "
            f"{n['req_per_s']:,.0f} req/s · p50 {n['p50_us']:.0f} µs · p99 {n['p99_us']:.0f} µs | {sp:.2f}x{mark} |"
        )
    lines.append("")
    lines.append(f"Medians of {args.runs} runs per case; Blood row includes the gateway pipeline + a real loopback proxy hop to the Python echo upstream, the Node row is a bare node:http echo server.")
    print("\n".join(lines))

    results = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "cpu_model": cpu_model(),
            "nproc": os.cpu_count(),
            "os": platform.platform(),
            "python": platform.python_version(),
            "node": subprocess.run([NODE, "--version"], capture_output=True, text=True).stdout.strip(),
        },
        "methodology": {
            "runs": args.runs,
            "n": args.n,
            "loadgen": "bench/loadgen.py — Python http.client, keep-alive, per-thread connections, sequential (1) and 8 threads",
            "blood_target": "http://127.0.0.1:8114/e2e/bulk?x=N -> ./bloodapi serve --config bench/gateway_e2e.json -> http://127.0.0.1:8117 (bench/echo_server.py)",
            "node_target": "http://127.0.0.1:8116/bulk?x=N -> bench/echo_server.js (node:http)",
            "fairness_note": "The Blood row includes routing, breaker check, metrics, HTTP proxy and the upstream loopback hop; the Node row is a bare echo server. This is a full-gateway vs bare-server comparison, not an equal-work comparison.",
        },
        "cases": cases,
    }
    out_path = os.path.join(ROOT, "bench", "e2e_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    print(f"wrote {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
