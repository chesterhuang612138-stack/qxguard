#!/usr/bin/env python3
"""qxguard — host tool for the QXGuard QNX 8.0 deadline monitor.

Part of QXGuard (QNX Global Hackathon 2026, Developer Tooling & Host Tools).

What it does
------------
Reads the JSONL log produced by the QNX target program
(target/qnx_deadline_guard.c) and:

  * computes per-task and overall jitter statistics — start-latency
    p50 / p95 / p99 / max, execution-time p95 / max, deadline-miss
    count and miss rate, watchdog trips;
  * gives a PASS / FAIL verdict against configurable thresholds
    (exit code 0 = pass, 1 = fail, 2 = usage/log error), so it can
    gate a CI pipeline that builds for QNX;
  * renders a self-contained HTML report (no JavaScript, no external
    assets) that can be attached to a Devpost submission or opened
    directly by a judge;
  * `simulate` generates a synthetic log (useful for testing this tool
    and for CI without running the target binary);
  * `check-qnx` verifies the local QNX SDP 8.0 toolchain setup
    (qcc, QNX_TARGET/QNX_HOST env vars, buildfile presence) and
    reports what is missing — the "did I set up QNX correctly?"
    check every new QNX developer runs on day one.

Only the Python standard library is used: no installs needed.

Usage:
  python3 host/qxguard.py analyze LOG.jsonl [--html report.html]
                               [--json stats.json]
                               [--max-miss-rate 0.01]
                               [--max-p99-latency-us 5000]
  python3 host/qxguard.py simulate --out LOG.jsonl [--tasks 3]
                               [--periods 500] [--miss-rate 0.02]
  python3 host/qxguard.py check-qnx

License: MIT. Author: Chester Huang (chesterhuang612138-stack).
"""

import argparse
import html
import json
import math
import os
import random
import shutil
import statistics
import sys
from pathlib import Path

VERSION = "1.0.0"


# ---------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------

def parse_log(path):
    """Return (header, periods, watchdog_events). Raises on bad input."""
    header = {}
    periods = []   # list of dicts
    watchdogs = []  # list of dicts
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
            if not isinstance(rec, dict):
                raise ValueError(
                    f"{path}:{lineno}: record is not a JSON object")
            event = rec.get("event")
            if event == "start":
                header = rec
            elif event == "period":
                for key in ("task", "start_latency_us", "exec_us",
                            "deadline_us", "missed"):
                    if key not in rec:
                        raise ValueError(
                            f"{path}:{lineno}: period record missing {key!r}")
                # Type-check now so a malformed log fails with a clear
                # message instead of a TypeError deep in the statistics.
                for key in ("task", "start_latency_us", "exec_us",
                            "deadline_us"):
                    value = rec[key]
                    if isinstance(value, bool) or \
                            not isinstance(value, (int, float)):
                        raise ValueError(
                            f"{path}:{lineno}: {key!r} must be a number, "
                            f"got {value!r}")
                if rec["task"] < 0 or rec["start_latency_us"] < 0 or \
                        rec["exec_us"] < 0 or rec["deadline_us"] <= 0:
                    raise ValueError(
                        f"{path}:{lineno}: negative task/latency/exec or "
                        "non-positive deadline")
                if not isinstance(rec["missed"], bool):
                    raise ValueError(
                        f"{path}:{lineno}: 'missed' must be true/false")
                periods.append(rec)
            elif event == "watchdog":
                watchdogs.append(rec)
            # unknown events are ignored for forward compatibility
    if not periods:
        raise ValueError(f"{path}: no period records found")
    return header, periods, watchdogs


# ---------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------

def percentile(sorted_values, pct):
    """Nearest-rank percentile; pct in [0, 100]."""
    if not sorted_values:
        return 0
    rank = math.ceil(pct / 100.0 * len(sorted_values))
    return sorted_values[max(0, min(rank, len(sorted_values)) - 1)]


def task_stats(periods):
    """Per-task stats dict keyed by task id, plus an 'overall' entry."""
    by_task = {}
    for rec in periods:
        by_task.setdefault(rec["task"], []).append(rec)
    out = {}
    for task_id in sorted(by_task):
        recs = by_task[task_id]
        lat = sorted(r["start_latency_us"] for r in recs)
        exe = sorted(r["exec_us"] for r in recs)
        misses = sum(1 for r in recs if r["missed"])
        out[task_id] = {
            "periods": len(recs),
            "misses": misses,
            "miss_rate": misses / len(recs),
            "latency_us": {
                "p50": percentile(lat, 50),
                "p95": percentile(lat, 95),
                "p99": percentile(lat, 99),
                "max": lat[-1],
                "mean": round(statistics.fmean(lat), 1),
            },
            "exec_us": {
                "p50": percentile(exe, 50),
                "p95": percentile(exe, 95),
                "p99": percentile(exe, 99),
                "max": exe[-1],
                "mean": round(statistics.fmean(exe), 1),
            },
            "injected_overruns": sum(
                1 for r in recs if r.get("injected_overrun")),
        }
    all_lat = sorted(r["start_latency_us"] for r in periods)
    all_exe = sorted(r["exec_us"] for r in periods)
    all_misses = sum(1 for r in periods if r["missed"])
    out["overall"] = {
        "periods": len(periods),
        "misses": all_misses,
        "miss_rate": all_misses / len(periods),
        "latency_us": {
            "p50": percentile(all_lat, 50),
            "p95": percentile(all_lat, 95),
            "p99": percentile(all_lat, 99),
            "max": all_lat[-1],
            "mean": round(statistics.fmean(all_lat), 1),
        },
        "exec_us": {
            "p50": percentile(all_exe, 50),
            "p95": percentile(all_exe, 95),
            "p99": percentile(all_exe, 99),
            "max": all_exe[-1],
            "mean": round(statistics.fmean(all_exe), 1),
        },
        "injected_overruns": sum(
            1 for r in periods if r.get("injected_overrun")),
        "stalls": sum(1 for r in periods if r.get("stalled")),
    }
    return out


def verdict(stats, max_miss_rate, max_p99_latency_us):
    """(passed: bool, reasons: list[str])"""
    reasons = []
    overall = stats["overall"]
    if overall["miss_rate"] > max_miss_rate:
        reasons.append(
            f"miss rate {overall['miss_rate']:.2%} exceeds "
            f"limit {max_miss_rate:.2%}")
    if overall["latency_us"]["p99"] > max_p99_latency_us:
        reasons.append(
            f"p99 start latency {overall['latency_us']['p99']} us exceeds "
            f"limit {max_p99_latency_us} us")
    return (not reasons), reasons


# ---------------------------------------------------------------------
# HTML report (self-contained, no JS, no external assets)
# ---------------------------------------------------------------------

def render_html(header, stats, watchdogs, passed, reasons, log_name,
                thresholds=None):
    def row(task_id, s):
        lat, exe = s["latency_us"], s["exec_us"]
        return (
            f"<tr><td>{task_id}</td><td>{s['periods']}</td>"
            f"<td>{s['misses']}</td><td>{s['miss_rate']:.2%}</td>"
            f"<td>{lat['p50']}</td><td>{lat['p95']}</td>"
            f"<td>{lat['p99']}</td><td>{lat['max']}</td>"
            f"<td>{exe['p95']}</td><td>{exe['max']}</td>"
            f"<td>{s.get('injected_overruns', 0)}</td></tr>"
        )

    task_rows = "".join(
        row(t, s) for t, s in stats.items() if t != "overall")
    overall = stats["overall"]
    platform = html.escape(str(header.get("platform", "unknown")))
    verdict_html = (
        '<p class="pass">PASS — all thresholds met</p>' if passed else
        '<p class="fail">FAIL — ' + html.escape("; ".join(reasons)) + "</p>")
    if thresholds:
        verdict_html += (
            f"<p class=\"meta\">Gate: miss rate &le; "
            f"{thresholds[0]:.2%} and p99 start latency &le; "
            f"{thresholds[1]} µs (exit code 0 = pass, 1 = fail).</p>")
    wd = (f"<p>Watchdog trips: {len(watchdogs)} "
          f"(silent-task safe-state triggers).</p>" if watchdogs else
          "<p>Watchdog trips: 0.</p>")
    cards = "".join(
        f'<div class="card"><div class="num">{value}</div>'
        f'<div class="label">{label}</div></div>'
        for value, label in [
            (overall["periods"], "periods measured"),
            (overall["misses"], "deadline misses caught"),
            (f"{overall['miss_rate']:.2%}", "miss rate"),
            (f"{overall['latency_us']['p99']} µs", "p99 start latency"),
            (len(watchdogs), "watchdog trips"),
        ])
    host_note = ""
    if header.get("platform") == "posix-host":
        host_note = ("<p>This log came from the Linux/macOS host build, so "
                     "the jitter numbers measure that host, not QNX. The "
                     "same source builds for QNX 8.0 with qcc "
                     "(ClockCycles timestamps, --fifo SCHED_FIFO); see "
                     "qnx/README_QNX.md.</p>")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>QXGuard deadline report — {html.escape(log_name)}</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:960px;margin:2em auto;
padding:0 1em;color:#1a1a1a}}table{{border-collapse:collapse;width:100%}}
th,td{{border:1px solid #bbb;padding:.35em .6em;text-align:right}}
th{{background:#e8eef7}}th:first-child,td:first-child{{text-align:left}}
.pass{{color:#0a7a0a;font-weight:700;font-size:1.3em}}
.fail{{color:#b00020;font-weight:700;font-size:1.3em}}
code{{background:#f0f0f0;padding:0 .3em}}.meta{{color:#444}}
.cards{{display:flex;gap:.6em;flex-wrap:wrap;margin:1em 0}}
.card{{border:1px solid #bbb;border-radius:.5em;padding:.6em 1em;
min-width:8em;text-align:center}}
.num{{font-size:1.5em;font-weight:700}}.label{{color:#444;font-size:.85em}}
</style></head><body>
<h1>QXGuard — real-time deadline report</h1>
<p>Log: <code>{html.escape(log_name)}</code> &nbsp;·&nbsp;
Platform: <code>{platform}</code> &nbsp;·&nbsp;
QNX target: 8.0 &nbsp;·&nbsp; qxguard {VERSION}</p>
{verdict_html}
<div class="cards">{cards}</div>
{wd}
<table><thead><tr><th>task</th><th>periods</th><th>misses</th>
<th>miss rate</th><th>lat p50 µs</th><th>lat p95 µs</th>
<th>lat p99 µs</th><th>lat max µs</th><th>exec p95 µs</th>
<th>exec max µs</th><th>injected overruns</th></tr></thead><tbody>
{task_rows}
<tr><td><b>overall</b></td><td>{overall['periods']}</td>
<td>{overall['misses']}</td><td>{overall['miss_rate']:.2%}</td>
<td>{overall['latency_us']['p50']}</td>
<td>{overall['latency_us']['p95']}</td>
<td>{overall['latency_us']['p99']}</td>
<td>{overall['latency_us']['max']}</td>
<td>{overall['exec_us']['p95']}</td>
<td>{overall['exec_us']['max']}</td>
<td>{overall.get('injected_overruns', 0)}</td></tr>
</tbody></table>
<p>Start latency = actual wake time vs. scheduled release.
A period counts as missed when latency + execution exceeds its
deadline. Injected overruns (every Nth period, 4× work) and the
optional one-shot stall are deliberate faults: they prove the monitor
actually catches misses and trips the watchdog instead of reporting a
suspiciously perfect zero.</p>
{host_note}
<p>Generated by <code>qxguard.py analyze</code> ·
<a href="https://qnx.devpost.com/">QNX Global Hackathon 2026</a></p>
</body></html>
"""


# ---------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------

def cmd_analyze(args):
    if args.max_miss_rate < 0 or args.max_p99_latency_us < 0:
        print("error: thresholds must be >= 0", file=sys.stderr)
        return 2
    try:
        header, periods, watchdogs = parse_log(args.log)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    stats = task_stats(periods)
    passed, reasons = verdict(stats, args.max_miss_rate,
                              args.max_p99_latency_us)
    overall = stats["overall"]
    print(f"QXGuard report — {args.log} "
          f"(platform: {header.get('platform', 'unknown')})")
    print(f"periods={overall['periods']} misses={overall['misses']} "
          f"miss_rate={overall['miss_rate']:.2%} "
          f"latency p50={overall['latency_us']['p50']}us "
          f"p95={overall['latency_us']['p95']}us "
          f"p99={overall['latency_us']['p99']}us "
          f"max={overall['latency_us']['max']}us "
          f"injected_overruns={overall.get('injected_overruns', 0)} "
          f"watchdog_trips={len(watchdogs)}")
    print("VERDICT:", "PASS" if passed else
          "FAIL — " + "; ".join(reasons))
    try:
        if args.json:
            payload = {"header": header, "stats": stats,
                       "watchdog_trips": len(watchdogs),
                       "passed": passed, "reasons": reasons,
                       "thresholds": {
                           "max_miss_rate": args.max_miss_rate,
                           "max_p99_latency_us": args.max_p99_latency_us}}
            Path(args.json).write_text(json.dumps(payload, indent=2) + "\n",
                                       encoding="utf-8")
            print(f"stats JSON: {args.json}")
        if args.html:
            Path(args.html).write_text(
                render_html(header, stats, watchdogs, passed, reasons,
                            args.log,
                            thresholds=(args.max_miss_rate,
                                        args.max_p99_latency_us)),
                encoding="utf-8")
            print(f"HTML report: {args.html}")
    except OSError as exc:
        print(f"error: cannot write output: {exc}", file=sys.stderr)
        return 2
    return 0 if passed else 1


def cmd_simulate(args):
    if args.tasks < 1 or args.periods < 1 or \
            not 0.0 <= args.miss_rate <= 1.0:
        print("error: --tasks/--periods must be >= 1 and --miss-rate "
              "must be within [0, 1]", file=sys.stderr)
        return 2
    rng = random.Random(args.seed)
    period_ms = 20
    lines = [{"event": "start", "version": VERSION, "tasks": args.tasks,
              "period_ms": period_ms, "deadline_ms": period_ms,
              "work_us": 2000, "platform": "simulated"}]
    for task in range(args.tasks):
        for n in range(1, args.periods + 1):
            injected = (n % 25 == 0)
            lat = max(0, round(rng.gauss(120, 60)))
            exe = 2000 * 4 if injected else max(200, round(rng.gauss(2000, 150)))
            missed = rng.random() < args.miss_rate or (lat + exe > period_ms * 1000)
            lines.append({
                "event": "period", "task": task, "period": n,
                "start_latency_us": lat, "exec_us": exe,
                "deadline_us": period_ms * 1000, "missed": missed,
                "injected_overrun": injected})
    try:
        Path(args.out).write_text(
            "".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write {args.out}: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {len(lines) - 1} period records to {args.out}")
    return 0


def cmd_check_qnx(_args):
    print("QXGuard — QNX SDP 8.0 toolchain check")
    checks = []
    qcc = shutil.which("qcc")
    checks.append(("qcc compiler in PATH", bool(qcc), qcc or "not found"))
    for var in ("QNX_TARGET", "QNX_HOST"):
        val = os.environ.get(var)
        checks.append((f"${var} set", bool(val), val or "not set"))
    # Repo files are reported by relative path only — an absolute path
    # leaks the developer's home directory into screenshots and logs.
    repo = Path(__file__).resolve().parent.parent
    for rel in ("target/Makefile.qnx", "qnx/buildfile",
                "target/qnx_deadline_guard.c", "qnx/README_QNX.md"):
        checks.append((f"{rel} present", (repo / rel).exists(),
                       "in repo" if (repo / rel).exists() else "missing"))
    # If the SDP env is sourced, verify it points at a real install:
    # $QNX_HOST/usr/bin/qcc and the per-arch target directories the
    # cross build needs. This catches a stale qnxsdp-env.sh.
    qnx_host = os.environ.get("QNX_HOST")
    if qnx_host:
        qcc_in_host = Path(qnx_host) / "usr" / "bin" / "qcc"
        checks.append(("$QNX_HOST/usr/bin/qcc present",
                       qcc_in_host.exists(),
                       "found" if qcc_in_host.exists() else "not found"))
    qnx_target = os.environ.get("QNX_TARGET")
    if qnx_target:
        for arch in ("aarch64le", "x86_64"):
            checks.append((f"$QNX_TARGET/{arch} present",
                           (Path(qnx_target) / arch).is_dir(),
                           "found" if (Path(qnx_target) / arch).is_dir()
                           else "not found"))
    ok = True
    for name, passed, detail in checks:
        print(f"  [{'OK ' if passed else 'MISS'}] {name}: {detail}")
        ok = ok and passed
    if not ok:
        print("\nQNX toolchain not fully set up on this machine — expected "
              "on a plain Linux host. Get QNX SDP 8.0 free via QNX Everywhere "
              "(https://qnx.software/en/developers/get-started/qnx-everywhere), "
              "then source qnxsdp-env.sh and re-run this check.")
        print("The POSIX host build still works without it: make host-demo")
    return 0 if ok else 1


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="qxguard",
        description="Host tool for the QXGuard QNX 8.0 deadline monitor.")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="analyze a target JSONL log")
    p.add_argument("log", help="JSONL log from qnx_deadline_guard")
    p.add_argument("--html", help="write self-contained HTML report")
    p.add_argument("--json", help="write stats as JSON")
    p.add_argument("--max-miss-rate", type=float, default=0.01,
                   help="fail if overall miss rate exceeds this (default 0.01)")
    p.add_argument("--max-p99-latency-us", type=int, default=5000,
                   help="fail if overall p99 start latency exceeds this "
                        "in us (default 5000)")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("simulate", help="generate a synthetic log for testing")
    p.add_argument("--out", required=True)
    p.add_argument("--tasks", type=int, default=3)
    p.add_argument("--periods", type=int, default=500)
    p.add_argument("--miss-rate", type=float, default=0.02)
    p.add_argument("--seed", type=int, default=42)
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("check-qnx", help="check local QNX SDP 8.0 setup")
    p.set_defaults(func=cmd_check_qnx)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
