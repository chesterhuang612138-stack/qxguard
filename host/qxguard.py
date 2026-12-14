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
    directly by a judge, including a pure-SVG response-time histogram
    (start latency + execution) with the deadline drawn as a
    reference line — bars to its right are deadline misses;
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


def _nice_bin_width(raw):
    """Round a bin width up to 1/2/5 x 10^n so axis labels stay readable."""
    if raw <= 1:
        return 1
    magnitude = 10 ** math.floor(math.log10(raw))
    for step in (1, 2, 5, 10):
        if raw <= step * magnitude:
            return step * magnitude
    return 10 * magnitude  # unreachable; keeps linters honest


def histogram(values, deadline_us, target_bins=16):
    """Response-time histogram with the deadline inside the axis.

    `values` are response times (start_latency_us + exec_us) — the
    quantity the deadline actually constrains, so a reference line at
    `deadline_us` splits on-time periods (left) from misses (right).

    The axis extends to cover the deadline and the p99 response, but
    not the single worst outlier: a one-shot stall (e.g. 200 ms
    against a 10 ms deadline) would otherwise squash every normal
    bar into the first pixel. Values at or beyond the axis end land
    in `overflow_count` instead, so bins + overflow always sum to
    the number of periods and nothing is silently dropped.
    """
    if not values:
        return {"metric": "response_us",
                "definition": "start_latency_us + exec_us",
                "deadline_us": deadline_us, "bin_width_us": 1,
                "axis_max_us": 0, "overflow_count": 0,
                "beyond_deadline": 0, "bins": []}
    ordered = sorted(values)
    # 1.1x so the deadline line is not glued to the right edge when
    # every response is comfortably inside it (the margin is the
    # point of the picture in that case).
    target_max = max(deadline_us * 1.1, percentile(ordered, 99), 1)
    width = _nice_bin_width(target_max / target_bins)
    n_bins = max(1, math.ceil(target_max / width))
    # Keep the p99 value itself on-axis: when it lands exactly on
    # the axis end (e.g. a tidy 16,000 µs overrun cluster) it would
    # otherwise fall into overflow with the true outliers.
    while n_bins * width <= percentile(ordered, 99):
        n_bins += 1
    axis_max = n_bins * width
    counts = [0] * n_bins
    overflow = 0
    for value in values:
        if value >= axis_max:
            overflow += 1
        else:
            counts[int(value // width)] += 1
    return {
        "metric": "response_us",
        "definition": "start_latency_us + exec_us",
        "deadline_us": deadline_us,
        "bin_width_us": width,
        "axis_max_us": axis_max,
        "overflow_count": overflow,
        "beyond_deadline": sum(1 for v in values if v > deadline_us),
        "bins": [{"lo_us": i * width, "hi_us": (i + 1) * width,
                  "count": counts[i]} for i in range(n_bins)],
    }


def _stats_entry(recs):
    lat = sorted(r["start_latency_us"] for r in recs)
    exe = sorted(r["exec_us"] for r in recs)
    misses = sum(1 for r in recs if r["missed"])
    # All tasks share one deadline in the target program; if a log
    # ever mixes deadlines, the largest is the reference line and
    # per-period `missed` flags remain the source of truth.
    deadline_us = max(r["deadline_us"] for r in recs)
    resp = sorted(r["start_latency_us"] + r["exec_us"] for r in recs)
    return {
        "periods": len(recs),
        "misses": misses,
        "miss_rate": misses / len(recs),
        "deadline_us": deadline_us,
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
        "response_us": {
            "p50": percentile(resp, 50),
            "p99": percentile(resp, 99),
            "max": resp[-1],
        },
        "histogram": histogram(resp, deadline_us),
        "injected_overruns": sum(
            1 for r in recs if r.get("injected_overrun")),
    }


def task_stats(periods):
    """Per-task stats dict keyed by task id, plus an 'overall' entry."""
    by_task = {}
    for rec in periods:
        by_task.setdefault(rec["task"], []).append(rec)
    out = {task_id: _stats_entry(by_task[task_id])
           for task_id in sorted(by_task)}
    out["overall"] = _stats_entry(periods)
    out["overall"]["stalls"] = sum(
        1 for r in periods if r.get("stalled"))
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

def render_histogram_svg(hist):
    """Pure-SVG bar chart of the response-time histogram.

    No JavaScript and no external assets, like the rest of the
    report, so the file works opened straight from disk. Bars are
    blue inside the deadline, amber for the bin the deadline falls
    in (that bin mixes on-time and missed periods), red beyond it.
    The overflow bar, when present, is drawn separately to the
    right of a gap: those periods are off the axis on purpose (see
    histogram()), not missing.
    """
    bins = hist["bins"]
    if not bins:
        return ""
    width, height = 920, 330
    left, right, top, bottom = 58, 812, 34, 272
    plot_w, plot_h = right - left, bottom - top
    axis_max = hist["axis_max_us"]
    deadline = hist["deadline_us"]
    overflow = hist["overflow_count"]
    peak = max([b["count"] for b in bins] + [overflow, 1])

    def x_of(us):
        return left + plot_w * us / axis_max

    def y_of(count):
        return bottom - plot_h * count / peak

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="Response-time histogram, deadline '
        f'{deadline:,} microseconds">'
        f"<title>Response-time histogram (start latency + execution), "
        f"deadline {deadline:,} µs</title>"
    ]
    # Horizontal gridlines with count labels (0, 1/2 peak, peak).
    for frac in (0.0, 0.5, 1.0):
        count = round(peak * frac)
        y = y_of(count)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" '
            f'stroke="#ccc" stroke-width="1"/>'
            f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="12" fill="#444">{count:,}</text>')
    # Bars. A 1px inset keeps adjacent bars visually separate.
    for b in bins:
        if b["hi_us"] <= deadline:
            fill = "#2e6fb7"
        elif b["lo_us"] >= deadline:
            fill = "#b00020"
        else:
            fill = "#e08a00"
        x0, x1 = x_of(b["lo_us"]), x_of(b["hi_us"])
        y = y_of(b["count"])
        parts.append(
            f'<rect x="{x0 + 0.5:.1f}" y="{y:.1f}" '
            f'width="{max(1.0, x1 - x0 - 1):.1f}" '
            f'height="{bottom - y:.1f}" fill="{fill}">'
            f'<title>{b["lo_us"]:,}–{b["hi_us"]:,} µs: '
            f'{b["count"]:,} periods</title></rect>')
        if b["count"]:
            parts.append(
                f'<text x="{(x0 + x1) / 2:.1f}" y="{y - 4:.1f}" '
                f'text-anchor="middle" font-size="11" fill="#333">'
                f'{b["count"]:,}</text>')
    # Deadline reference line: the whole point of the chart. A
    # period misses exactly when its response time crosses it.
    dx = x_of(deadline)
    anchor = "end" if dx > right - 150 else "start"
    label_x = dx - 6 if anchor == "end" else dx + 6
    parts.append(
        f'<line x1="{dx:.1f}" y1="{top - 8}" x2="{dx:.1f}" '
        f'y2="{bottom}" stroke="#b00020" stroke-width="2" '
        f'stroke-dasharray="6 4"/>'
        f'<text x="{label_x:.1f}" y="{top - 14}" '
        f'text-anchor="{anchor}" font-size="13" font-weight="700" '
        f'fill="#b00020">deadline {deadline:,} µs</text>')
    # Overflow bar, separated by a gap so it cannot be read as the
    # next bin on the axis.
    if overflow:
        ox, ow = right + 26, 44
        y = y_of(overflow)
        parts.append(
            f'<rect x="{ox}" y="{y:.1f}" width="{ow}" '
            f'height="{bottom - y:.1f}" fill="#b00020" opacity="0.55">'
            f'<title>&ge;{axis_max:,} µs: {overflow:,} periods '
            f'(off-axis)</title></rect>'
            f'<text x="{ox + ow / 2:.0f}" y="{y - 4:.1f}" '
            f'text-anchor="middle" font-size="11" fill="#333">'
            f'{overflow:,}</text>'
            f'<text x="{ox + ow / 2:.0f}" y="{bottom + 18}" '
            f'text-anchor="middle" font-size="12" fill="#444">'
            f'&ge;{axis_max:,}</text>')
    # X tick labels: every bin edge that keeps labels uncrowded.
    step = 1 if len(bins) <= 10 else 2
    for i, b in enumerate(bins):
        if i % step:
            continue
        parts.append(
            f'<text x="{x_of(b["lo_us"]):.1f}" y="{bottom + 18}" '
            f'text-anchor="middle" font-size="12" fill="#444">'
            f'{b["lo_us"]:,}</text>')
    parts.append(
        f'<text x="{right}" y="{bottom + 18}" text-anchor="middle" '
        f'font-size="12" fill="#444">{axis_max:,}</text>'
        f'<text x="{(left + right) / 2:.0f}" y="{bottom + 42}" '
        f'text-anchor="middle" font-size="13" fill="#333">'
        f'response time = start latency + execution (µs)</text>'
        f'<text x="16" y="{(top + bottom) / 2:.0f}" '
        f'text-anchor="middle" font-size="13" fill="#333" '
        f'transform="rotate(-90 16 {(top + bottom) / 2:.0f})">'
        f'periods</text></svg>')
    return "".join(parts)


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
    hist = overall["histogram"]
    overflow_note = (
        f" The pale bar at the right counts {hist['overflow_count']} "
        f"period(s) at or beyond {hist['axis_max_us']:,} µs, kept "
        "off-axis so one stall cannot squash the rest of the chart; "
        "they are included in every statistic in this report."
        if hist["overflow_count"] else "")
    # Only claim an amber bin when the deadline actually falls
    # inside one; on a bin edge the split is already exact.
    amber_note = (
        "The amber bin is the one the deadline falls inside, so it "
        "mixes on-time and missed periods; the table below has the "
        "exact miss count. "
        if any(b["lo_us"] < hist["deadline_us"] < b["hi_us"]
               for b in hist["bins"]) else "")
    histogram_html = (
        "<h2>Response-time histogram</h2>"
        + render_histogram_svg(hist)
        + f"<p>Each bar counts periods by response time (start "
          f"latency + execution), in {hist['bin_width_us']:,} µs bins. "
          f"The dashed red line is the deadline "
          f"({hist['deadline_us']:,} µs): periods left of it finished "
          f"on time, periods right of it missed — "
          f"{hist['beyond_deadline']} of {overall['periods']} here. "
          f"{amber_note}{overflow_note.strip()}</p>")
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
{histogram_html}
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
