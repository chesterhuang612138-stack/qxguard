# QXGuard — prove your QNX real-time guarantee

[![CI](https://github.com/chesterhuang612138-stack/qxguard/actions/workflows/ci.yml/badge.svg)](https://github.com/chesterhuang612138-stack/qxguard/actions/workflows/ci.yml)
**QNX Global Hackathon 2026 · Developer Tooling & Host Tools · MIT**
**Also entered for: Best use of QNX-specific Technologies · Best Codelab/Tutorial**
**Codelab: [`docs/TUTORIAL.md`](docs/TUTORIAL.md)** — a step-by-step
tutorial from zero to a QNX target verdict, with expected output,
troubleshooting and exercises. Demo video (87 s, public):
<https://youtu.be/OX2ya7KMINc>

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
   safe-state hook if any task goes silent for more than 2× its
   period. With `--fifo` the workers request `SCHED_FIFO` real-time
   scheduling; on QNX, timestamps come from `ClockCycles()` and the
   watchdog is driven by a native QNX pulse timer on a channel
   (the host build uses a portable monitor thread over the same
   heartbeat table, so behaviour and log format are identical).
2. **Host tool** (`host/qxguard.py`, Python 3 stdlib only) — turns the
   log into jitter statistics (latency p50/p95/p99/max, execution
   p95/max, miss rate, watchdog trips), a response-time histogram, a
   CI-gateable PASS/FAIL verdict (exit 0/1), a stats JSON, and a
   self-contained HTML report. `check-qnx` verifies a local QNX SDP
   8.0 setup; `simulate` makes synthetic logs for CI without hardware.

![HTML report with summary cards and per-task jitter table](screenshots/03-report.png)

## Architecture

```mermaid
flowchart LR
    subgraph target["QNX 8.0 target (or POSIX host build)"]
        W["N periodic workers<br/>absolute-time clock_nanosleep<br/>--fifo: SCHED_FIFO<br/>QNX: ClockCycles() timestamps"]
        HB["Heartbeat table<br/>last completion per task"]
        WD["Watchdog<br/>QNX: pulse timer on a channel<br/>ChannelCreate / SIGEV_PULSE_INIT<br/>MsgReceive<br/>Host: monitor thread (same table)"]
        HOOK["Safe-state hook<br/>--safe-state-cmd: run command per trip<br/>log exit status; default: log + count"]
        W -->|"heartbeat each period"| HB
        HB -->|"silent > 2x period"| WD
        WD --> HOOK
    end
    LOG["JSONL log<br/>start / period / watchdog records<br/>platform: qnx8.0 | posix-host | simulated"]
    subgraph host["Host (Python 3 stdlib only)"]
        AN["qxguard.py analyze<br/>p50/p95/p99/max, miss rate,<br/>watchdog trips, response-time histogram"]
        VERDICT["PASS / FAIL verdict<br/>exit 0 / 1 — CI gate"]
        REPORT["Self-contained HTML report<br/>+ stats JSON"]
        AN --> VERDICT
        AN --> REPORT
    end
    W -->|"one record per period"| LOG
    HOOK -->|"watchdog event"| LOG
    LOG --> AN
```

The contract between the two sides is the JSONL log and nothing else:
append-only, self-describing (the header records the platform and run
configuration), and re-analysable later under different thresholds.
Fault injection (4× overruns, a one-shot stall) lives in the target
monitor and is labelled in the log, so planted faults are never
confused with real ones.

## How it compares

QXGuard is deliberately small. It does not replace deep kernel
tracing or bench instrumentation; it covers the loop those tools
leave open — *did every period meet its deadline, and can CI prove
it on every build?*

| Approach | What it gives you | What it costs / misses |
|---|---|---|
| **QXGuard** (this repo) | Per-period latency/execution/miss records on target, watchdog + safe-state hook, jitter stats + response-time histogram, PASS/FAIL exit code for CI, fault injection to prove the monitor catches faults | Measures the tasks it runs (simulated workload until you wire in your own); no kernel-internal trace |
| QNX system profiling / trace tooling | Deep, kernel-level view of scheduling and IPC on target | Heavier setup and analysis; aimed at diagnosing *why*, not at a one-command deadline verdict a CI job can gate on |
| GPIO toggle + logic analyser / oscilloscope | Ground truth at the pin, independent of software clocks | Bench hardware, manual capture and eyeballing; no statistics, no CI gate, hard to run overnight or on every build |
| Timing `printf`s + spreadsheet | Zero new tooling | Printf perturbs the timing it measures, logs are unstructured, percentiles and verdicts are manual, nothing fails a build |
| Linux latency tools (e.g. cyclictest-style) | Mature wakeup-latency measurement on Linux | Measures Linux, not QNX; no QNX `ClockCycles`/pulse-timer path, no deadline-miss or watchdog semantics for your tasks |
| Hope / code review alone | Free | A real-time claim with no measurement and no injected fault is unfalsifiable — the failure mode QXGuard exists to remove |

## Quick start

New here? Follow the codelab in [`docs/TUTORIAL.md`](docs/TUTORIAL.md)
— it walks this quick start step by step with expected output, then
continues to a QNX 8.0 target. The short version:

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
   carries `cycles` / `cycles_per_sec` from `ClockCycles()`. On QNX
   the watchdog is woken by a pulse timer on a channel
   (`ChannelCreate` / `SIGEV_PULSE_INIT` / `MsgReceive`) rather
   than a polling thread, and a trip invokes the safe-state hook —
   see `qnx/README_QNX.md` for both, plus the on-target verification
   checklist.
5. Copy the log back and analyse it exactly as above.
   `qnx/buildfile` shows how to pack the binary into a QNX boot image
   with `mkifs`.

## How this maps to the brief (evidence of QNX use)

| Brief requirement | Where it is in this repo |
|---|---|
| Targets QNX 8.0 | `target/qnx_deadline_guard.c` — `ClockCycles()` timestamps (`#ifdef __QNX__`, `sys/neutrino.h`, `sys/syspage.h`), `ThreadCtl(_NTO_TCTL_IO)`, `--fifo` `SCHED_FIFO` workers, pulse-timer watchdog (`ChannelCreate` / `SIGEV_PULSE_INIT` / `MsgReceive`) with a safe-state hook; `target/Makefile.qnx` qcc cross build; `qnx/buildfile` mkifs snippet |
| Host tool supporting QNX development | `host/qxguard.py` — log analyser with response-time histogram, CI gate, HTML report, `check-qnx` SDP check, `simulate` |
| Public repo, open-source licence, build & run instructions | MIT `LICENSE`; this README; `docs/TUTORIAL.md`; `qnx/README_QNX.md`; GitHub Actions CI (`.github/workflows/ci.yml`) builds with `-Werror`, runs tests and the end-to-end demo on every push |
| QNX version / target / toolchain stated | QNX SDP 8.0, QEMU / Raspberry Pi 5 (`aarch64le`, `x86_64`), `qcc` — see above |
| Demo video (< 3 min, public) | https://youtu.be/OX2ya7KMINc (87 s, public); storyboard in `docs/DEMO_SCRIPT.md` |
| One category | Developer Tooling & Host Tools |
| Bonus: Best use of QNX-specific Technologies | Entered — `ClockCycles()`, `SCHED_FIFO`, `ThreadCtl`, pulse-timer watchdog, qcc/mkifs build path (see `qnx/README_QNX.md`) |
| Bonus: Best Codelab/Tutorial | Entered — [`docs/TUTORIAL.md`](docs/TUTORIAL.md): zero-to-QNX-target tutorial with expected output, troubleshooting and exercises |

## What the numbers mean

- **Start latency** — actual wake time vs. scheduled release. This is
  the number that separates a real-time OS from a general-purpose one.
- **Deadline miss** — latency + execution > deadline. The deadline can
  be tighter than the period (`--deadline-ms 10` inside a 50 ms period),
  as in a real control loop that must finish early in its slice.
- **Watchdog trip** — a task silent for > 2 periods. A trip invokes
  the safe-state hook (default: log the event and count it) — in
  production this is where you engage brakes, hold last-safe-output,
  or raise an alarm. `--stall-task/--stall-period/--stall-ms`
  simulates a hung task so the trip and the hook can be demonstrated
  on demand. On QNX the watchdog is woken by a pulse timer, not a
  polling thread.
- **Response-time histogram** — the HTML report (pure SVG, no JS) and
  the stats JSON show the distribution of response times (start
  latency + execution — the quantity the deadline constrains), with
  a reference line at the deadline: on-time periods left, misses
  right, extreme outliers in an overflow count rather than squashing
  the axis. Read what sits right of the line and how far the tail
  reaches; shrinking that tail is what QNX is for.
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
docs/TUTORIAL.md              codelab: zero to QNX target, with exercises
docs/DEMO_SCRIPT.md           demo video storyboard
tests/                        13 Python unit tests + C smoke test
.github/workflows/ci.yml      CI: -Werror build, tests, end-to-end demo
LICENSE                       MIT
```

## Tech used

C11 + POSIX threads (`SCHED_FIFO`, `clock_nanosleep` absolute-time
waits — no drift accumulation), QNX Neutrino APIs (`ClockCycles()`,
`ThreadCtl`, pulse timers on channels, qcc toolchain, mkifs
buildfile), Python 3 standard library only. No dependencies to
install on either side; the log is plain JSONL and the report is
plain HTML, so nothing here locks a team in.

## Limitations (honest)

- The QNX-only paths (`ClockCycles`, `ThreadCtl`, `SCHED_FIFO` at
  real-time priority on target, the pulse-timer watchdog) are
  implemented against documented QNX APIs and isolated behind
  `#ifdef __QNX__`, but they have not yet been executed on a QNX
  target or QEMU: this repo was developed and tested on a Linux host,
  where the POSIX fallbacks run instead. The verification path in
  `qnx/README_QNX.md` (and Step 6 of the codelab) is how to confirm
  each path under QNX Everywhere; the log's `platform` field makes it
  impossible to mistake a host log for a QNX one. Until that run is
  published, treat the QNX paths as implemented-but-unverified on
  target, not as measured results.
- Jitter numbers from the host build measure a loaded laptop, not QNX.
  They demonstrate the pipeline end to end; they say nothing about
  QNX's determinism, and the report says so on its face.
- Without `--safe-state-cmd`, a watchdog trip logs the event and
  counts it; with it, the watchdog runs your command once per trip
  and logs its exit status. What that command should do to real
  actuators is board-specific and left to the integrator, by design;
  it runs synchronously in the watchdog thread, so keep it short and
  idempotent.

## FAQ

**Do I need QNX hardware to try it?**
No. `make host-demo` runs the full pipeline on Linux/macOS in ten
seconds, and QEMU is sufficient for the QNX target path. A Raspberry
Pi 5 also works (`aarch64le`). Start with the
[codelab](docs/TUTORIAL.md).

**Do the host numbers say anything about QNX?**
No — they measure your laptop's scheduler, and the report says so.
Their job is to prove the pipeline (injection, catching, statistics,
histogram, verdict) end to end. QNX numbers come only from a log
whose header reads `"platform": "qnx8.0"`.

**Why inject faults on purpose? Isn't a clean zero the goal?**
A clean zero from a monitor you have never seen catch anything is
unfalsifiable. Injected overruns and a stall prove the catching
works; they are labelled in the log, and you turn them off
(`--overrun-every 0`, no `--stall-*`) for measurement runs.

**Why is the deadline (10 ms) tighter than the period (50 ms)?**
Because real control loops often need their result early in the
slice. It also makes the demo honest: 4 ms of normal work fits,
16 ms of injected work cannot, so misses are guaranteed to be
available for the monitor to catch.

**`SCHED_FIFO not available` — is something broken?**
No. Real-time scheduling needs privilege; without it the monitor
warns and continues with normal scheduling, and the log shows the
higher jitter honestly. On QNX, run as root or grant the ability.

**What does the watchdog actually do when it trips?**
It logs a `watchdog` event with `"action":"safe-state-triggered"`
and, if you passed `--safe-state-cmd CMD`, runs `CMD` once per trip
(via `system()`) and logs a `safe_state_cmd` event with its exit
status — e.g. `--safe-state-cmd 'touch /tmp/safe-state'`, or a script
that engages brakes, holds output or raises an alarm. The command is
operator-supplied on the command line only and its text is never
written to the log. Keep it short (it runs in the watchdog thread)
and idempotent — a long silence trips repeatedly, once per
>2-period silence window. Test it with `--stall-task` before
connecting actuators.

**Pulse timer vs. monitor thread — which runs where?**
On QNX, a pulse timer on a channel (`ChannelCreate`,
`ConnectAttach`, `SIGEV_PULSE_INIT`, `MsgReceive`) wakes the watchdog
once per period: QNX-native IPC, no polling, and startup prints
`watchdog: QNX pulse timer on channel N, ...` so you can confirm it
is live. If pulse setup fails it warns and falls back to the
portable monitor loop the host build uses. The silence rule, hook
and log events are identical either way.

**How do I read the response-time histogram?**
By the deadline line. Response time is start latency + execution;
bars left of the deadline reference line are on-time periods, bars
right of it are misses, and extreme outliers (the injected stall)
are counted as overflow instead of flattening the axis. Compare the
host histogram with a QNX `--fifo` run: how much mass sits right of
the line, and how far the tail reaches, is the difference you bought
the RTOS for. p99 gates the same tail numerically in CI.

**Can I gate CI on this?**
Yes — that is the design. `qxguard.py analyze` exits 0 (PASS),
1 (FAIL: a threshold was exceeded) or 2 (usage/log error), and
`--json` writes the full statistics and thresholds as a build
artefact. `simulate` provides synthetic logs for CI without hardware.

**Has it been verified on a real QNX target?**
Not yet by the author — see Limitations. The QNX paths are
implemented behind `#ifdef __QNX__`; `qnx/README_QNX.md` and codelab
Step 6 give the verification checklist (platform header, `cycles`
fields, no `SCHED_FIFO` warning, watchdog events under stall
injection). Publishing that first target log is the top roadmap item.

**What are the dependencies and licence?**
None to install: one C11 file on target, Python 3 standard library
on host. MIT licensed.

## Roadmap

Done:

- [x] Target monitor: periodic workers, absolute-time waits,
  per-period JSONL, fault injection (overruns + stall)
- [x] Watchdog with safe-state hook (default log/count;
  integrator-wired machine action)
- [x] QNX paths: `ClockCycles()` timestamps, `ThreadCtl`,
  `SCHED_FIFO` workers, pulse-timer watchdog, qcc makefile,
  mkifs buildfile, `check-qnx` SDP verification
- [x] Host tool: jitter statistics, response-time histogram, PASS/FAIL
  CI gate with exit codes, stats JSON, self-contained HTML report,
  `simulate`
- [x] Codelab tutorial (`docs/TUTORIAL.md`), demo video, CI
  (`-Werror` build, 13 unit tests, C smoke test, end-to-end demo)

Next:

- [ ] Run the QNX path under QNX Everywhere/QEMU (then Raspberry
  Pi 5), complete the verification checklist, and publish the real
  `platform: "qnx8.0"` log and report alongside the host demo
- [ ] Per-task periods/deadlines (today all tasks share one period
  and deadline), for mixed-rate control loops
- [ ] Long-run/soak mode: rotating logs and periodic summary records
  for overnight deadline evidence
- [ ] Export for trace viewers (e.g. Chrome Trace JSON) so QXGuard
  periods can be viewed next to system traces
- [ ] Example safe-state integrations (GPIO line, IPC message to a
  supervisor process) as reference code for the hook

## Author

Chester Huang — GitHub: `chesterhuang612138-stack`. Built December 2026
for the QNX Global Hackathon (submission period Nov 2 – Dec 15, 2026).
License: MIT.
