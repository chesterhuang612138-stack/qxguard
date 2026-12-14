# QXGuard codelab — from zero to a QNX deadline verdict

**QNX Global Hackathon 2026 · Best Codelab/Tutorial entry · MIT**

This is a hands-on tutorial, not a feature list. You will build QXGuard,
run periodic tasks with deliberate faults, watch the monitor catch
deadline misses and trip a watchdog, turn the log into a CI-gateable
PASS/FAIL verdict, and then take the same source to a QNX 8.0 target
(QEMU is enough — no hardware required).

Time: about **15 minutes** for the host path (Steps 1–5), plus
**30–60 minutes** for the QNX path (Step 6), most of it installing
QNX SDP 8.0. Every step shows the command, the output to expect, and
what the output means. Exact timing numbers will differ on your
machine — that is the point of the tool — so expected outputs below
show the shape and the reference run, and call out which numbers are
supposed to move.

Demo video (87 s, public): <https://youtu.be/OX2ya7KMINc>
Project overview: [`../README.md`](../README.md) ·
QNX target guide: [`../qnx/README_QNX.md`](../qnx/README_QNX.md)

## What you will learn

- What start latency, execution time, a deadline miss and a watchdog
  trip mean for a periodic real-time task, and how they differ.
- How to prove a deadline monitor works by injecting faults on purpose
  (overruns and a hung task) instead of trusting a report of zero.
- How to read jitter statistics (p50/p95/p99/max) and a latency
  histogram, and how to choose PASS/FAIL thresholds for CI.
- How the same C source builds for a POSIX host and for QNX 8.0
  (`qcc`, `ClockCycles()`, `SCHED_FIFO`, a pulse-timer watchdog and a
  safe-state hook), and how to verify each QNX-specific path on target.

## Prerequisites

Host path (Steps 1–5):

- Linux or macOS with `gcc` or `clang`, `make`, and Python 3.
  No packages to install: the host tool uses only the Python standard
  library, and the target monitor is one C11 file.
- A clone of the repo:

```sh
git clone https://github.com/chesterhuang612138-stack/qxguard.git
cd qxguard
```

QNX path (Step 6), additionally:

- QNX SDP 8.0, free for non-commercial use via
  [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere).
- A QNX 8.0 target to run on: QEMU (x86_64 or aarch64) or a
  Raspberry Pi 5 (aarch64le). QEMU is sufficient.

> **Honest status, up front.** The host path is exercised by the test
> suite and CI on every push. The QNX-only code paths — `ClockCycles()`
> timestamps, `SCHED_FIFO` at real-time priority, the pulse-timer
> watchdog — are implemented against documented QNX APIs and isolated
> behind `#ifdef __QNX__`, but the author has not yet executed them on
> a QNX target or QEMU. Step 6 is therefore written as a verification
> path: if you run it, the checks at the end of the step tell you
> exactly what proves each QNX path is live. Host jitter numbers
> measure your laptop, never QNX; every log labels its platform
> (`posix-host`, `simulated`, or `qnx8.0`) so the two cannot be
> confused.

---

## Step 1 — Run the whole pipeline in one command (10 s)

```sh
make host-demo
```

This builds the target monitor with your host compiler, runs 3
periodic tasks for 10 seconds, analyses the log, and writes an HTML
report. The timing is chosen so the demo proves something:

- period 50 ms, but deadline **10 ms** — tighter than the period, as in
  a real control loop that must finish early in its slice;
- normal work is 4 ms, which fits the deadline;
- every 25th period does **4× work (16 ms)** on purpose — that must
  miss, and the monitor must catch it;
- task 0 **stalls once for 200 ms** — the watchdog must trip.

Expected output (reference run; your latency and miss counts will
vary with machine load):

```text
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 --duration-s 10 \
	--work-us 4000 --overrun-every 25 \
	--stall-task 0 --stall-period 101 --stall-ms 200 --log demo/deadline_log.jsonl
QXGuard target v1.0.0 — POSIX host build (same source builds for QNX 8.0 with qcc; see target/Makefile.qnx)
tasks=3 period=50 ms deadline=10 ms duration=10 s work=4000 us overrun-every=25 log=demo/deadline_log.jsonl

task   periods   misses   max-latency-us max-exec-us  watchdog-trips
0      195       8        3204           204072       2
1      199       7        5442           16000        0
2      199       7        4251           16000        0
TOTAL periods=593 misses=22 (3.71%) watchdog-trips=2
Log written to demo/deadline_log.jsonl — analyze it with: python3 host/qxguard.py analyze demo/deadline_log.jsonl
...
QXGuard report — demo/deadline_log.jsonl (platform: posix-host)
periods=593 misses=22 miss_rate=3.71% latency p50=75us p95=450us p99=2887us max=5442us injected_overruns=21 watchdog_trips=2
VERDICT: PASS
stats JSON: demo/stats.json
HTML report: demo/report.html
Demo done: demo/report.html  demo/stats.json
```

How to read it:

- **593 periods, 22 misses.** 21 of the misses are the injected 4×
  overruns (7 per task); the stall accounts for the rest. A monitor
  that only ever reports zero is not evidence — this one is shown
  catching faults you planted.
- **watchdog-trips=2.** Task 0 was silent for 200 ms, i.e. 4 periods.
  The watchdog fires once per silence window of more than 2 periods,
  so a 200 ms stall at a 50 ms period trips it twice. Each trip also
  invokes the safe-state hook (Step 4) and logs a `watchdog` event.
- **VERDICT: PASS** at a deliberately loose 5% miss-rate gate. The
  verdict is a policy decision, not a property of the log — Step 3
  fails the same log with a stricter gate. On a heavily loaded host
  the demo may print FAIL instead; that is the tool working, and the
  demo script says so rather than hiding it.

Open `demo/report.html` in a browser. It is self-contained (no
JavaScript, no external assets; the chart is pure SVG) and shows
summary cards, a per-task jitter table, and a **response-time
histogram** — the distribution of response times (start latency +
execution, the quantity the deadline actually constrains) across all
periods, with a reference line at the deadline splitting on-time
periods (left) from misses (right). The axis covers the deadline and
the p99 response; extreme outliers such as the 200 ms stall land in
an overflow count instead of squashing every normal bar into the
first pixel, so bins + overflow always sum to the period count and
nothing is silently dropped. Read the histogram by what sits right
of the deadline line and how far the tail reaches: shrinking that
tail is what you are paying QNX for. The same histogram data is in
`demo/stats.json` for programmatic checks. The report states on its
face that a `posix-host` log measures the host, not QNX.

**Checkpoint:** `demo/deadline_log.jsonl`, `demo/stats.json` and
`demo/report.html` exist, and the report shows non-zero misses and
watchdog trips. If misses are zero, see Troubleshooting.

## Step 2 — Read the log: one JSON object per period

The contract between target and host is plain JSONL — one JSON object
per line, append-only, no binary format to reverse-engineer:

```sh
head -3 demo/deadline_log.jsonl
grep '"event":"watchdog"' demo/deadline_log.jsonl
grep -m1 '"missed":true' demo/deadline_log.jsonl
```

You should see three record types:

```json
{"event":"start","version":"1.0.0","tasks":3,"period_ms":50,"deadline_ms":10,"work_us":4000,"platform":"posix-host"}
{"event":"period","task":0,"period":1,"start_latency_us":71,"exec_us":4000,"deadline_us":10000,"missed":false,"injected_overrun":false,"stalled":false}
{"event":"watchdog","task":0,"silent_us":148130,"action":"safe-state-triggered","safe_state_cmd":false}
```

- `start` — run configuration and, critically, `platform`. On QNX
  this reads `"qnx8.0"` and each `period` record additionally carries
  `cycles` / `cycles_per_sec` from `ClockCycles()`.
- `period` — `start_latency_us` is actual wake time minus scheduled
  release; `exec_us` is execution time; a period is `missed` when
  latency + execution exceeds `deadline_us`. Deliberate faults are
  labelled (`injected_overrun`, `stalled`) so a reviewer can always
  tell planted faults from real ones.
- `watchdog` — a task was silent for `silent_us`; `action` records
  that the safe state triggered, and `safe_state_cmd` says whether a
  safe-state command was configured (Step 4). When one is, a
  `safe_state_cmd` event follows with the command's exit status.

Because the log is self-describing, you can archive it with a release,
diff it in code review, or re-analyse an old run with new thresholds —
which is exactly what Step 3 does.

## Step 3 — Gate it in CI: PASS, then FAIL, on the same log

```sh
python3 host/qxguard.py analyze demo/deadline_log.jsonl \
    --html demo/report.html --json demo/stats.json \
    --max-miss-rate 0.05 --max-p99-latency-us 60000
echo "exit=$?"        # 0 = PASS

python3 host/qxguard.py analyze demo/deadline_log.jsonl \
    --max-miss-rate 0.001 --max-p99-latency-us 60000
echo "exit=$?"        # 1 = FAIL
```

Expected: the first command prints `VERDICT: PASS` and exits 0; the
second prints `VERDICT: FAIL — miss rate ... exceeds limit 0.10%` and
exits 1. Exit code 2 means a usage or log error (missing file,
malformed record), so CI can distinguish "timing regressed" from "the
pipeline broke".

Choosing thresholds:

- `--max-miss-rate` is a fraction (0.05 = 5%). The demo gate is loose
  because injected faults guarantee misses. For a real QNX target run
  without injection, start strict — e.g. `--max-miss-rate 0.001` —
  and loosen only with a written reason.
- `--max-p99-latency-us` gates the tail, not the average. p99 start
  latency is the number that separates a real-time OS from a
  general-purpose one; a good mean with a bad p99 is still a late
  control loop 1% of the time.
- Keep the stats JSON (`--json`) as a CI artefact: it carries the
  header, per-task and overall statistics, the thresholds used, and
  the verdict, so a failed gate is debuggable after the fact.

Drop the `analyze` command into any CI job as-is; the exit code is
the gate.

## Step 4 — Fault injection and the safe-state hook

Run the monitor yourself, first clean, then with each fault:

```sh
make host

# Clean run: 4 ms work, 10 ms deadline, no injection.
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 \
    --duration-s 5 --work-us 4000 --overrun-every 0 --log /tmp/clean.jsonl

# Overruns only: every 10th period does 16 ms of work.
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 \
    --duration-s 5 --work-us 4000 --overrun-every 10 --log /tmp/overrun.jsonl

# Stall only: task 1 hangs once for 300 ms at period 41.
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 \
    --duration-s 5 --work-us 4000 --overrun-every 0 \
    --stall-task 1 --stall-period 41 --stall-ms 300 --log /tmp/stall.jsonl
```

Expected: the clean run reports misses at or near zero (a loaded host
may add a few — those are real scheduling delays, and the log labels
them as not injected); the overrun run catches a miss on roughly
every 10th period of every task; the stall run trips the watchdog on
task 1 (a 300 ms silence at a 50 ms period is 6 periods, so expect
multiple trips, one per >2-period silence window).

**The safe-state hook.** A watchdog trip is not just a log line. With
`--safe-state-cmd CMD`, the watchdog also runs `CMD` (via `system()`,
i.e. `/bin/sh -c`) once per trip and logs a `safe_state_cmd` event
with its exit status, so the safe-state action is real and auditable
instead of a comment. Try it with a harmless command:

```sh
rm -f /tmp/safe-state
./qnx_deadline_guard --tasks 3 --period-ms 50 --deadline-ms 10 \
    --duration-s 5 --work-us 4000 --overrun-every 0 \
    --stall-task 1 --stall-period 41 --stall-ms 300 \
    --safe-state-cmd 'touch /tmp/safe-state' --log /tmp/stall.jsonl
ls -l /tmp/safe-state                 # created by the watchdog
grep safe_state /tmp/stall.jsonl      # watchdog + safe_state_cmd events
```

Expected: the file exists, and the log shows `watchdog` events with
`"safe_state_cmd":true` followed by `safe_state_cmd` events with
`"result":"exited","exit_status":0`. In production `CMD` is a script
that engages brakes, holds last-safe-output, drops torque or raises
an alarm. The command is operator-supplied on the command line only —
nothing in the log or from the network can influence it — and its
text is deliberately not written to the log (it may contain paths or
tokens); the exit status is the audit trail. Without
`--safe-state-cmd`, a trip still logs
`"action":"safe-state-triggered"` and counts in the report. Three
rules for your command:

1. **Short.** It runs synchronously in the watchdog thread; a hung
   command delays the next watchdog check. Keep it fast, or
   background the slow part with `&`.
2. **Idempotent.** A long silence trips the watchdog repeatedly (once
   per silence window), so the command runs repeatedly. Entering the
   safe state twice must be harmless.
3. **Test it with injection first.** Prove it fires with
   `--stall-task` on a bench or in QEMU, as above, before it is ever
   connected to real actuators.

Full option list: `./qnx_deadline_guard --help`. Invalid values
(non-numeric, out of range, a stall without a task) are rejected with
exit code 2 rather than silently defaulted.

## Step 5 — No hardware, no target: simulate and check-qnx

Two host commands round out the workflow:

```sh
# Synthetic log for CI or for developing analysis code:
python3 host/qxguard.py simulate --out /tmp/sim.jsonl \
    --tasks 3 --periods 500 --miss-rate 0.02
python3 host/qxguard.py analyze /tmp/sim.jsonl \
    --html /tmp/sim.html --max-miss-rate 0.05 --max-p99-latency-us 60000
echo "exit=$?"        # 0 = PASS (deterministic: fixed default seed)

# Is a QNX SDP 8.0 toolchain set up on this machine?
python3 host/qxguard.py check-qnx
echo "exit=$?"        # 1 on a plain host — expected, see below
```

Expected `simulate` output: `wrote 1500 period records`, then an
analysis with `platform: simulated`, a miss rate near (not exactly)
2%, and `VERDICT: PASS` at the 5% gate. Simulated logs are labelled
`simulated` in the header, like host logs are labelled `posix-host` —
synthetic data can never masquerade as a target measurement.

Expected `check-qnx` output on a machine without QNX: `[MISS]` lines
for `qcc`, `$QNX_TARGET` and `$QNX_HOST`, `[OK ]` lines for the repo
files, exit code 1, and instructions for getting SDP 8.0. That is the
correct result before Step 6; after Step 6 every line should read
`[OK ]`, including `$QNX_HOST/usr/bin/qcc` and the per-architecture
target directories, which catches a stale `qnxsdp-env.sh`.

Run the test suite at any point to confirm your checkout is healthy:

```sh
make test   # 13 Python unit tests + C smoke test with fault injection
```

## Step 6 — Take it to QNX 8.0 (QEMU or Raspberry Pi 5)

### 6.1 Install SDP 8.0 and verify the toolchain

1. Sign up for [QNX Everywhere](https://qnx.software/en/developers/get-started/qnx-everywhere)
   (free, non-commercial licence) and install QNX SDP 8.0.
2. Source the environment in every new shell (adjust the path):

   ```sh
   source ~/qnx800/qnxsdp-env.sh
   ```

3. Verify from the repo root:

   ```sh
   python3 host/qxguard.py check-qnx
   ```

   Expected: every check `[OK ]` and exit code 0. Any `[MISS]` line
   names exactly what is missing; the usual cause is a shell where
   `qnxsdp-env.sh` was not sourced.

### 6.2 Cross-compile the same source with qcc

```sh
make -f target/Makefile.qnx                    # aarch64le (Pi 5 / QEMU)
QNX_ARCH=x86_64 make -f target/Makefile.qnx    # x86_64 (QEMU)
```

Expected: `build-qnx/qnx_deadline_guard` is produced. The output
directory is separate from the host build on purpose, so `make` can
never mistake a host binary for a QNX one. If the SDP environment is
not sourced, the makefile stops with setup instructions instead of a
bare `qcc: No such file` error.

This compiles the exact source you ran in Steps 1–4. The
`#ifdef __QNX__` branches now activate: timestamps from
`ClockCycles()` (converted via `SYSPAGE_ENTRY(qtime)`),
`ThreadCtl(_NTO_TCTL_IO)`, `SCHED_FIFO` workers under `--fifo`, and
the watchdog driven by a **QNX pulse timer** (below) instead of the
portable monitor thread used on the host.

### 6.3 Run on the target

Boot a QNX 8.0 image in QEMU (or on a Raspberry Pi 5) following the
SDP Quick Start Guide, copy the binary over (`scp` or a shared
folder), or pack it into a boot image with the `mkifs` snippet in
[`../qnx/buildfile`](../qnx/buildfile). Then, on the target:

```sh
./qnx_deadline_guard --tasks 3 --period-ms 20 --duration-s 30 --fifo \
    --log /tmp/deadline_log.jsonl
```

Run as root (or with the appropriate abilities) so the `SCHED_FIFO`
request succeeds, and keep the target otherwise idle — a loaded
system measures the load, not the scheduler. Add the Step 4 fault
injection flags for a first run, so you can watch misses being caught
and the safe-state hook firing on QNX exactly as on the host; remove
them for a clean measurement run.

**The pulse-timer watchdog.** On QNX the watchdog does not poll or
sleep in a loop. It creates a channel (`ChannelCreate`), attaches a
connection to it (`ConnectAttach`), arms a timer whose expiry delivers
a pulse to that connection (`SIGEV_PULSE_INIT` + `timer_create` /
`timer_settime` on `CLOCK_MONOTONIC`), and blocks in `MsgReceive`
once per period (`rcvid == 0` distinguishes a pulse from a client
message) before scanning the same heartbeat table the host build
uses. Pulses are QNX's native lightweight IPC: no signal-handler
restrictions, and the watchdog's priority is explicit
(`SIGEV_PULSE_PRIO_INHERIT`). At startup it prints
`watchdog: QNX pulse timer on channel N, period M ms`; if pulse
setup ever fails, it warns and falls back to the portable monitor
loop rather than dying — a pulse problem degrades the watchdog
instead of removing it. The heartbeat table, the >2-period silence
rule, the safe-state hook and the logged events are identical on
both platforms — only the wakeup mechanism is QNX-native. Design
details: [`../qnx/README_QNX.md`](../qnx/README_QNX.md).

### 6.4 Analyse the target log — and verify the QNX paths

Copy the log back and analyse it exactly as in Step 3, with
target-appropriate gates:

```sh
python3 host/qxguard.py analyze deadline_log.jsonl \
    --html report.html --json stats.json \
    --max-miss-rate 0.001 --max-p99-latency-us 500
echo "exit=$?"
```

Before trusting the numbers, verify each QNX-specific path is live —
this checklist is also how the author will validate the first target
run, since (per the honest-status note) these paths are implemented
but not yet executed on a target by the author:

- [ ] Log header reads `"platform":"qnx8.0"` (not `posix-host`).
- [ ] `period` records carry `cycles` and `cycles_per_sec`
      (`ClockCycles()` path live).
- [ ] No `SCHED_FIFO not available` warning in the target output
      (real-time scheduling actually granted).
- [ ] Startup prints `watchdog: QNX pulse timer on channel N, ...`
      with no fallback warning (pulse-timer watchdog live, not the
      portable loop).
- [ ] A `--stall-task` run with `--safe-state-cmd` produces
      `watchdog` events with `"action":"safe-state-triggered"` and
      `safe_state_cmd` events with the command's exit status
      (safe-state hook live).
- [ ] The HTML report's response-time histogram tail and p99 are
      visibly tighter than your host run's — and if they are not, the
      target was loaded or `--fifo` was not granted; check those
      before doubting the scheduler.

## Step 7 — Adapt it to your own task

QXGuard's workload is simulated (`--work-us` of deterministic busy
work) so the timing behaviour is reproducible. To measure your own
loop, keep the structure and change the parameters first:

| Parameter | Meaning | Choosing it |
|---|---|---|
| `--tasks` | periodic workers (1–16) | one per real periodic activity |
| `--period-ms` | release period | your control-loop period |
| `--deadline-ms` | must finish within | ≤ period; tighter if the result is needed early in the slice |
| `--work-us` | simulated work per period | your measured worst-case execution time |
| `--overrun-every` | inject a 4× overrun every Kth period (0 = off) | on for demos/tests, off for measurement |
| `--stall-*` | one-shot hung task | watchdog / safe-state testing only |
| `--fifo` | request `SCHED_FIFO` | on target, as root; expect a warning and fallback without privilege |
| `--safe-state-cmd` | command run once per watchdog trip | a short, idempotent script that puts your machine in its safe state (Step 4) |
| `--duration-s` | run length | long enough for the tail: p99 needs ≥ a few hundred periods |

Then, in order of increasing commitment: (1) run clean on target and
set CI gates from the observed p99 with headroom; (2) wire the
safe-state hook to your board's safe output and test it with stall
injection on a bench; (3) replace the simulated work with your real
computation, keeping the absolute-time `clock_nanosleep` release
waits (they prevent drift accumulation) and the per-period JSONL
record. The log format is the stable interface — the host tool, the
histogram, the gates and this tutorial keep working unchanged.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `make host-demo` reports 0 misses | The deadline is not tighter than the injected work. The demo's 10 ms deadline vs. 16 ms injected work is what guarantees catches; if you changed `--work-us`/`--deadline-ms`, keep 4× work > deadline. Also confirm `--overrun-every` is not 0. |
| Demo verdict FAIL on your machine | A loaded host. The gate (5% / 60 ms p99) is loose but not infinite; re-run on an idle machine. A FAIL here is the monitor catching real scheduling delay, not a broken demo. |
| `warning: SCHED_FIFO not available (Operation not permitted)` | No privilege for real-time scheduling (non-root shell or container). The run continues with normal scheduling and honestly higher jitter. On QNX, run as root or grant the ability. |
| `qcc not found in PATH` from `make -f target/Makefile.qnx` | SDP environment not sourced in this shell: `source ~/qnx800/qnxsdp-env.sh`, then `python3 host/qxguard.py check-qnx`. |
| `check-qnx` shows `[MISS] $QNX_TARGET/aarch64le` (or `x86_64`) | The sourced env points at an install without that architecture, or is stale. Re-source the env from your SDP 8.0 install and re-check. |
| `error: ... no period records found` (exit 2) | The log is empty or truncated — usually the target binary could not open `--log` (check the path is writable on target, e.g. `/tmp/...`), or the run was killed before the first period. |
| `warning: deadline > period` | Legal, but misses can then only come from overruns spanning periods. For a control loop, set `--deadline-ms` ≤ `--period-ms`. |
| Watchdog trips immediately at startup | Should not happen: heartbeats are initialised to the first scheduled release. If you see it, check the log's `silent_us` and whether the machine was suspended (host sleep) mid-run. |
| Binary will not execute on target (`Exec format error` / similar) | Architecture mismatch: rebuild with the right `QNX_ARCH` (`aarch64le` for Pi 5, `x86_64` for QEMU x86_64) and copy `build-qnx/qnx_deadline_guard`, not the repo-root host binary. |
| Report histogram looks flat / tail is huge on QNX | Target was loaded, or `--fifo` was not granted (look for the warning). Re-run idle, as root, before drawing conclusions about QNX. |
| Python errors on `analyze` | Python 3 is required; no third-party packages are. A malformed log line fails with `file:line` in the message — inspect that line. |

## Exercises

1. **Find your gate.** Using the Step 1 log, binary-search
   `--max-miss-rate` between 0.001 and 0.05 for the smallest value
   that still passes. Check your answer against the miss rate printed
   by `analyze`. *(Hint: the verdict flips exactly at the observed
   rate.)*
2. **Predict, then measure.** Before running, predict the miss count
   for `--tasks 2 --period-ms 50 --deadline-ms 10 --duration-s 5
   --work-us 4000 --overrun-every 10`. Run it and explain any
   difference. *(Expected: 18 injected misses — about 99 periods per
   task in 5 s, so periods 10, 20, …, 90 overrun: 9 per task ×
   2 tasks — plus any host scheduling noise, labelled
   `injected_overrun:false`.)*
3. **Watchdog arithmetic.** A task stalls for 450 ms at a 50 ms
   period. How many watchdog trips do you expect, and why not exactly
   450 / 50? Run it with `--stall-ms 450` and compare. *(Hint: one
   trip per >2-period silence window, re-armed after each trip.)*
4. **Clean vs. injected.** Run Step 4's clean and overrun commands,
   analyse both, and compare the response-time histograms (note the deadline
   reference line and the overflow count). Which statistic
   moves most: p50, p99, or max? Why is p50 nearly unchanged?
5. **Simulate a regression.** Generate two simulated logs with
   `--miss-rate 0.005` and `--miss-rate 0.05`, gate both at
   `--max-miss-rate 0.01`, and confirm the exit codes differ. This is
   the CI pattern: same gate, one log passes, one fails the build.
6. **QNX verification (Step 6).** Run the target path in QEMU with
   fault injection, complete the 6.4 checklist, then run clean with
   `--fifo` and compare p99 latency and the histogram against your
   host run. Write down which differences you attribute to the OS and
   which to the environment (emulation, load, privilege).

## Wrap-up

You have run the full loop: periodic tasks measured on target,
faults injected and caught, a watchdog tripping a safe-state hook,
jitter statistics and a response-time histogram on the host, and a verdict
with an exit code CI can gate on — then taken the same source to
QNX 8.0 with `ClockCycles()` timestamps, `SCHED_FIFO` workers and a
pulse-timer watchdog. That loop is the product: QNX promises your
code runs exactly when; QXGuard is how you check, continuously,
that it still does.

Next steps: [`../README.md`](../README.md) (architecture, comparison
with alternatives, FAQ, roadmap) and
[`../qnx/README_QNX.md`](../qnx/README_QNX.md) (QNX build/run details,
pulse timer and safe-state hook). Issues and pull requests welcome —
MIT licensed.
