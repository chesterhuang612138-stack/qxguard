# QXGuard — prove your QNX real-time guarantee

[![CI](https://github.com/chesterhuang612138-stack/qxguard/actions/workflows/ci.yml/badge.svg)](https://github.com/chesterhuang612138-stack/qxguard/actions/workflows/ci.yml)
**QNX Global Hackathon 2026 · Developer Tooling & Host Tools · MIT**

On a robot, a medical device, or a car, a late task is not a slow frame —
it is an accident. QNX is chosen because it promises your code runs
*exactly when*. QXGuard is the tool that measures that promise on the
target, catches it the moment it stops being true, and turns the result
into a PASS/FAIL verdict a team can gate a release on.

One command, ten seconds, no QNX install needed to see the full pipeline:

```sh
make host-demo
```

![make host-demo: 593 periods, 22 deadline misses caught, watchdog trips, VERDICT PASS](screenshots/01-host-demo.png)

That run is real output, not a mock-up: 3 periodic tasks, a 10 ms
deadline inside a 50 ms period, deliberate 4× overruns every 25th period
and one task that stalls on purpose. The monitor caught all 22 misses,
the watchdog tripped on the stalled task, and the host tool still passed
the run against a 5% miss-rate gate — then failed it, exit code 1, when
the gate was tightened to 0.1%. A monitor that only ever reports zero is
not evidence; QXGuard injects the faults so you can watch it catch them.

## Who it is for

Real-time systems engineers shipping on QNX 8.0 — robotics, medical
devices, automotive and industrial control — who today answer "did we
meet our deadlines?" with a logic analyser, a spreadsheet, or hope.
QXGuard gives them a small, hackable, dependency-free loop:

1. **Target monitor** (`target/qnx_deadline_guard.c`, C11) — runs N
   periodic tasks on QNX 8.0, logs every period's start latency,
   execution time and deadline misses as JSONL, and fires a watchdog
   safe-state trigger if any task goes silent for more than 2× its
   period. With `--fifo` the workers request `SCHED_FIFO` real-time
   scheduling; on QNX, timestamps come from `ClockCycles()`.
2. **Host tool** (`host/qxguard.py`, Python 3 stdlib only) — turns the
   log into jitter statistics (latency p50/p95/p99/max, execution
   p95/max, miss rate, watchdog trips), a CI-gateable PASS/FAIL verdict
   (exit 0/1), a stats JSON, and a self-contained HTML report.
   `check-qnx` verifies a local QNX SDP 8.0 setup; `simulate` makes
   synthetic logs for CI without hardware.

![HTML report with summary cards and per-task jitter table](screenshots/03-report.png)

## Quick start

```sh
make host-demo   # build + 10 s run + analysis + demo/report.html
make test        # 13 unit tests + C smoke test with fault injection
```

Step by step, or with your own timing:

```sh
make host
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 \
    --duration-s 10 --work-us 4000 --overrun-every 25 \
    --stall-task 0 --stall-period 101 --stall-ms 200 \
    --log demo/deadline_log.jsonl
python3 host/qxguard.py analyze demo/deadline_log.jsonl \
    --html demo/report.html --json demo/stats.json \
    --max-miss-rate 0.05 --max-p99-latency-us 60000
echo $?          # 0 = PASS, 1 = FAIL — drop this into CI as-is
```

Other commands:

```sh
python3 host/qxguard.py check-qnx        # is my QNX SDP 8.0 set up?
python3 host/qxguard.py simulate --out demo/sim.jsonl
python3 host/qxguard.py analyze demo/sim.jsonl --html demo/sim.html
./qnx_deadline_guard --help              # all target options
```

## Run it on QNX 8.0 (shortest verification path)

Full guide: [`qnx/README_QNX.md`](qnx/README_QNX.md). Short version:

1. Get QNX SDP 8.0 free via
   [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere)
   (non-commercial licence) and `source qnxsdp-env.sh`.
2. `python3 host/qxguard.py check-qnx` — confirms `qcc`, `$QNX_TARGET`,
   `$QNX_HOST` and the per-arch target directories.
3. `make -f target/Makefile.qnx` — cross-compiles the *same* C source
   with `qcc` (`aarch64le` default for Raspberry Pi 5 / QEMU;
   `QNX_ARCH=x86_64` for QEMU x86_64). If the SDP env is not sourced,
   the makefile stops with instructions instead of a bare error.
4. On the target (QEMU is enough):
   `./qnx_deadline_guard --tasks 3 --period-ms 20 --duration-s 30 --fifo --log /tmp/deadline_log.jsonl`
   The log header records `"platform": "qnx8.0"` and every period
   carries `cycles` / `cycles_per_sec` from `ClockCycles()`.
5. Copy the log back and analyse it exactly as above.
   `qnx/buildfile` shows how to pack the binary into a QNX boot image
   with `mkifs`.

## How this maps to the brief (evidence of QNX use)

| Brief requirement | Where it is in this repo |
|---|---|
| Targets QNX 8.0 | `target/qnx_deadline_guard.c` — `ClockCycles()` timestamps (`#ifdef __QNX__`, `sys/neutrino.h`, `sys/syspage.h`), `ThreadCtl(_NTO_TCTL_IO)`, `--fifo` `SCHED_FIFO` workers; `target/Makefile.qnx` qcc cross build; `qnx/buildfile` mkifs snippet |
| Host tool supporting QNX development | `host/qxguard.py` — log analyser, CI gate, HTML report, `check-qnx` SDP check, `simulate` |
| Public repo, open-source licence, build & run instructions | MIT `LICENSE`; this README; `qnx/README_QNX.md`; GitHub Actions CI (`.github/workflows/ci.yml`) builds with `-Werror`, runs tests and the end-to-end demo on every push |
| QNX version / target / toolchain stated | QNX SDP 8.0, QEMU / Raspberry Pi 5 (`aarch64le`, `x86_64`), `qcc` — see above |
| Demo video (< 3 min, public) | Linked from the Devpost submission; storyboard in `docs/DEMO_SCRIPT.md` |
| One category | Developer Tooling & Host Tools (also entered for Best use of QNX-specific Technologies) |

## What the numbers mean

- **Start latency** — actual wake time vs. scheduled release. This is
  the number that separates a real-time OS from a general-purpose one.
- **Deadline miss** — latency + execution > deadline. The deadline can
  be tighter than the period (`--deadline-ms 10` inside a 50 ms period),
  as in a real control loop that must finish early in its slice.
- **Watchdog trip** — a task silent for > 2 periods; in production this
  is where you engage brakes, hold last-safe-output, or raise an alarm.
  `--stall-task/--stall-period/--stall-ms` simulates a hung task so the
  trip can be demonstrated on demand.
- **Injected overruns** — every Nth period does 4× work on purpose.
  They are labelled in the log (`injected_overrun`, `stalled`), so a
  reviewer can tell deliberate faults from real ones.
- Demo thresholds (`--max-miss-rate 0.05`,
  `--max-p99-latency-us 60000`) are deliberately loose for a loaded
  Linux host. On a QNX target with `--fifo`, tighten them, e.g.
  `--max-miss-rate 0.001 --max-p99-latency-us 500`.

## Project layout

```
target/qnx_deadline_guard.c   target monitor (C11, QNX 8.0 + POSIX host)
target/Makefile.qnx           qcc cross build for QNX SDP 8.0
host/qxguard.py               host analyser / CI gate / SDP check
qnx/buildfile                 mkifs system-image snippet
qnx/README_QNX.md             QNX 8.0 build & run instructions
demo/run_demo.sh              one-command demo (same as make host-demo)
demo/report.html              HTML report from the demo run above
demo/host-demo-output.txt     captured demo output (the screenshot's source)
screenshots/                  gallery images (real captured output)
docs/DEMO_SCRIPT.md           demo video storyboard
tests/                        13 Python unit tests + C smoke test
.github/workflows/ci.yml      CI: -Werror build, tests, end-to-end demo
LICENSE                       MIT
```

## Tech used

C11 + POSIX threads (`SCHED_FIFO`, `clock_nanosleep` absolute-time
waits — no drift accumulation), QNX Neutrino APIs (`ClockCycles()`,
`ThreadCtl`, qcc toolchain, mkifs buildfile), Python 3 standard library
only. No dependencies to install on either side; the log is plain JSONL
and the report is plain HTML, so nothing here locks a team in.

## Limitations (honest)

- The QNX-only paths (`ClockCycles`, `ThreadCtl`, `SCHED_FIFO` at
  real-time priority on target) are written against documented QNX
  APIs and isolated behind `#ifdef __QNX__`, but they have not yet been
  executed on a QNX target or QEMU: this repo was developed and tested
  on a Linux host, where the POSIX fallback runs instead. The
  15-minute path in `qnx/README_QNX.md` is how to verify them under
  QNX Everywhere; the log's `platform` field makes it impossible to
  mistake a host log for a QNX one.
- Jitter numbers from the host build measure a loaded laptop, not QNX.
  They demonstrate the pipeline end to end; they say nothing about
  QNX's determinism, and the report says so on its face.
- The watchdog's safe-state action is currently "log the event and
  count the trip" — wiring it to real actuators is board-specific and
  left to the integrator, by design. The native QNX pulse-timer form
  of the watchdog is documented in `qnx/README_QNX.md`.

## Author

Chester Huang — GitHub: `chesterhuang612138-stack`. Built December 2026
for the QNX Global Hackathon (submission period Nov 2 – Dec 15, 2026).
License: MIT.
