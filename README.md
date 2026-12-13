# QXGuard — a real-time deadline monitor for QNX 8.0

**QNX Global Hackathon 2026 · Category: Developer Tooling & Host Tools**
**Also eligible for: Best use of QNX-specific Technologies**

QNX promises not just that your code runs, but *exactly when*. QXGuard is
the tool that proves it — and catches it the moment it stops being true.

## What it is

A two-part system for safety-critical QNX applications (robots, medical
devices, vehicles):

1. **Target monitor** (`target/qnx_deadline_guard.c`, C, POSIX + QNX) —
   runs on QNX 8.0 and spawns N periodic real-time tasks (`SCHED_FIFO`)
   that wake every period, do a bounded unit of work, and record start
   latency, execution time, and deadline misses. A watchdog thread watches
   every task's heartbeat and fires a safe-state trigger if a task goes
   silent for more than 2× its period. Every period is logged as one JSON
   line. Deliberate overruns (every Nth period does 4× work) prove the
   monitor actually catches misses instead of reporting a suspiciously
   perfect zero.
2. **Host analyser** (`host/qxguard.py`, Python 3, stdlib only) — reads the
   target's JSONL log and produces jitter statistics (latency p50/p95/p99/
   max, execution p95/max, miss rate, watchdog trips), a PASS/FAIL verdict
   against configurable thresholds (exit code usable in CI), and a
   self-contained HTML report. It also has `simulate` (synthetic logs for
   testing/CI without hardware) and `check-qnx` (verifies your local QNX
   SDP 8.0 toolchain setup).

## Why QNX, why this

On Linux, a late task is a slow frame. On a surgical robot or a car, a
late task is an accident. QNX is chosen for exactly this guarantee — but
developers have no small, hackable tool that *measures* it end to end on
a real target and turns the result into a number a team can gate a
release on. QXGuard is that tool: 10 seconds from "run" to a verdict,
no target hardware beyond QEMU required, no vendor lock-in (the log is
plain JSONL, the report is plain HTML).

## How to run (2 minutes, no QNX install needed)

```sh
make host-demo
# builds the target binary with gcc, runs it for 10 s,
# analyses the log and writes demo/report.html + demo/stats.json
```

Or step by step:

```sh
make host
./qnx_deadline_guard --tasks 3 --period-ms 20 --duration-s 10 \
    --log demo/deadline_log.jsonl
python3 host/qxguard.py analyze demo/deadline_log.jsonl \
    --html demo/report.html --json demo/stats.json
```

Other host-tool commands:

```sh
python3 host/qxguard.py check-qnx        # is my QNX SDP 8.0 set up?
python3 host/qxguard.py simulate --out demo/sim.jsonl
python3 host/qxguard.py analyze demo/sim.jsonl --html demo/sim.html
make test                                # unit tests + C smoke test
```

## How to run on a real QNX 8.0 target

See [`qnx/README_QNX.md`](qnx/README_QNX.md). Short version:

1. Get QNX SDP 8.0 free via [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere)
   (non-commercial licence, no payment) and `source qnxsdp-env.sh`.
2. `make -f target/Makefile.qnx` (default `aarch64le`; `QNX_ARCH=x86_64`
   for QEMU x86_64) — this compiles the *same* source with `qcc`.
3. Run the binary on QEMU or a Raspberry Pi 5, copy the JSONL log back,
   and analyse it with `host/qxguard.py analyze` as above.
4. `qnx/buildfile` shows how to pack the binary into a QNX boot image.

## How this maps to the brief (evidence of QNX use)

| Brief requirement | Where it is in this repo |
|---|---|
| Runs on / targets QNX 8.0 | `target/qnx_deadline_guard.c` — `SCHED_FIFO` real-time tasks, `ClockCycles()` timestamps (`#ifdef __QNX__`, `sys/neutrino.h`), `ThreadCtl(_NTO_TCTL_IO)`; builds with `qcc` via `target/Makefile.qnx` |
| Host tool supporting QNX development | `host/qxguard.py` — log analyser + CI gate + `check-qnx` toolchain check |
| Public repo, open-source licence, build & run instructions | MIT `LICENSE`; this README; `qnx/README_QNX.md` |
| Build/run instructions with QNX version, target, toolchain | Above + `qnx/README_QNX.md` (QNX SDP 8.0, QEMU / Raspberry Pi 5, `qcc`) |
| Demo video (< 3 min, YouTube, public) | Script in `docs/DEMO_SCRIPT.md` — recorded by the author (see note below) |
| One category | Developer Tooling & Host Tools |

## What the numbers mean

- **Start latency** — actual wake time vs. scheduled release. This is the
  number that separates a real-time OS from a general-purpose one.
- **Deadline miss** — latency + execution > deadline (default: deadline =
  period). A miss means the task did not finish in its time slice.
- **Watchdog trip** — a task silent for > 2 periods; in production this is
  where you engage brakes / hold last-safe-output / raise an alarm.
- Thresholds in the demo (`--max-miss-rate 0.05`,
  `--max-p99-latency-us 60000`) are deliberately loose for a loaded Linux
  laptop (this VM's p99 wake latency alone is tens of milliseconds under
  load); on a QNX target with `SCHED_FIFO` they should be tightened to
  e.g. `--max-miss-rate 0.001 --max-p99-latency-us 500`.

## Project layout

```
target/qnx_deadline_guard.c   target monitor (C, QNX 8.0 + POSIX host)
target/Makefile.qnx           qcc cross build for QNX 8.0
host/qxguard.py               host analyser / CI gate / toolchain check
qnx/buildfile                 QNX system-image snippet
qnx/README_QNX.md             QNX 8.0 build & run instructions
demo/run_demo.sh              one-command demo
demo/report.html              HTML report produced by the demo
docs/DEMO_SCRIPT.md           < 3 min demo video script / storyboard
docs/SUBMISSION.md            Devpost submission text + checklist
tests/                        Python unit tests + C smoke test
LICENSE                       MIT
```

## Tech used

C11 + POSIX threads (`SCHED_FIFO`, `clock_nanosleep` absolute-time waits),
QNX Neutrino APIs (`ClockCycles()`, `ThreadCtl`, qcc toolchain), Python 3
standard library only (no dependencies to install).

## Limitations (honest)

- The QNX-specific paths (`ClockCycles`, `SCHED_FIFO` at real-time
  priority) are compiled and exercised only when built with `qcc` on a
  QNX SDP 8.0 install; this repo was developed and tested on a Linux host
  where the POSIX fallback runs instead. The `#ifdef __QNX__` blocks are
  small, isolated, and use only documented QNX APIs — but they have not
  been executed on a QNX target yet. If you have QNX Everywhere, the
  15-minute path in `qnx/README_QNX.md` verifies them.
- Jitter numbers from the Linux host build measure a loaded laptop, not
  QNX; they demonstrate the pipeline, not QNX's determinism. The demo
  report says so on its face.
- The watchdog's safe-state action is currently "log the event" — wiring
  it to real actuators (brakes, outputs) is board-specific and left to the
  integrator, by design.

## Author

Chester Huang — GitHub: `chesterhuang612138-stack`. Built December 2026
for the QNX Global Hackathon (submission period Nov 2 – Dec 15, 2026).
License: MIT.
