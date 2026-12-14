# Running QXGuard on a real QNX 8.0 target
*(QNX SDP 8.0 via QNX Everywhere — free for non-commercial use)*

Step-by-step version with expected output and exercises:
[`../docs/TUTORIAL.md`](../docs/TUTORIAL.md) (Step 6). This file is
the reference for the QNX build/run path, the pulse-timer watchdog
and the safe-state hook.

> **Verification status.** The QNX-only paths described here —
> `ClockCycles()` timestamps, `SCHED_FIFO` at real-time priority,
> the pulse-timer watchdog — are implemented against documented QNX
> APIs behind `#ifdef __QNX__`, but have not yet been executed on a
> QNX target or QEMU by the author; development and tests ran on a
> Linux host using the POSIX fallbacks. Section 6 is the checklist
> that confirms each path on target. Until a `platform: "qnx8.0"`
> log is published, treat these as implemented-but-unverified on
> target, not as measured QNX results.

## 1. Get QNX SDP 8.0

1. Sign up at <https://qnx.software/en/developers/get-started/qnx-everywhere>
   (free, non-commercial licence; no payment required).
2. Install QNX SDP 8.0 and the QNX Developer Desktop.
3. Source the environment in every new shell:
   `source ~/qnx800/qnxsdp-env.sh` (adjust the path to your install).
4. Sanity-check from the repo root: `python3 host/qxguard.py check-qnx`
   — it reports whether `qcc`, `$QNX_TARGET` and `$QNX_HOST` are found.

## 2. Build the target binary

```sh
make -f target/Makefile.qnx            # default: aarch64le
QNX_ARCH=x86_64 make -f target/Makefile.qnx   # for QEMU x86_64
# binary lands in build-qnx/qnx_deadline_guard (a separate directory
# from the Linux host build on purpose — see target/Makefile.qnx)
```

This compiles the exact same `target/qnx_deadline_guard.c` that the
Linux host demo builds with gcc. On QNX the `__QNX__` branches are
active: timestamps come from `ClockCycles()`, `--fifo` workers request
`SCHED_FIFO`, `ThreadCtl(_NTO_TCTL_IO)` is attempted, and the watchdog
is driven by a pulse timer on a channel (Section 5) instead of the
portable monitor thread used on the host.

## 3. Run on QEMU or Raspberry Pi 5

No target hardware is required — QEMU works, per the hackathon brief.
Follow the QNX SDP 8.0 Quick Start Guide to boot a QNX image, then
either copy the binary over (`scp` / shared folder) or pack it into
the image with the snippet in `qnx/buildfile`:

```sh
# on the QNX target:
./qnx_deadline_guard --tasks 3 --period-ms 20 --duration-s 30 --fifo \
    --log /tmp/deadline_log.jsonl
```

Notes for a real-time result on QNX:

- Run as root (or with the appropriate abilities) so the `SCHED_FIFO`
  request succeeds; without it the program warns and continues with
  normal scheduling, and the log will show the higher jitter honestly.
- Keep the target otherwise idle while measuring: a loaded system
  measures the load, not the scheduler.
- First run: add fault injection (`--deadline-ms` tighter than the
  injected 4× work, plus `--stall-task/--stall-period/--stall-ms`)
  so you can watch misses being caught and the safe-state hook firing
  on QNX, exactly as in the host demo. Remove injection for a clean
  measurement run. Do this in QEMU or on a bench before the hook is
  connected to real actuators.

## 4. Analyse on the host

```sh
# copy the log back, then:
python3 host/qxguard.py analyze deadline_log.jsonl --html report.html
```

The HTML report is self-contained (no JS, no external assets) and
shows per-task latency p50/p95/p99/max, execution times, miss rate,
watchdog trips, a response-time histogram (start latency +
execution, deadline reference line, outlier overflow count) and a
PASS/FAIL verdict. For a
target run, gate tighter than the host demo, e.g.
`--max-miss-rate 0.001 --max-p99-latency-us 500`, and compare the
histogram's tail against your host run — that tail is the difference
the RTOS is for.

## 5. Pulse-timer watchdog and safe-state hook (QNX-native)

The watchdog design is shared across platforms — one heartbeat table
(last completion time per task), one rule (silent for more than
2× the period = trip), one safe-state hook, one logged event — and
only the wakeup mechanism differs:

- **On QNX**, the watchdog is woken by a **pulse timer on a channel**:
  a timer expiry delivers a pulse (QNX's lightweight, non-blocking
  IPC message) to a channel the watchdog thread blocks on. No
  polling, no signal-handler restrictions, and the wakeup priority
  is explicit.
- **On the POSIX host**, a portable monitor thread sleeps one period
  and scans the same table, so judges without a target run identical
  logic and produce identical log events.

The QNX form, in outline (the shipped source is the authority):

```c
int chid = ChannelCreate(0);                       /* watchdog channel */
int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);

struct sigevent ev;
SIGEV_PULSE_INIT(&ev, coid, SIGEV_PULSE_PRIO_INHERIT,
                 _PULSE_CODE_MINAVAIL, 0);         /* pulse code */

timer_t timer;
timer_create(CLOCK_MONOTONIC, &ev, &timer);
struct itimerspec its = {
    .it_value    = { .tv_nsec = period_ns },       /* first expiry */
    .it_interval = { .tv_nsec = period_ns },       /* then every period */
};
timer_settime(timer, 0, &its, NULL);

/* Watchdog thread, once per period: */
struct _pulse pulse;
int rcvid = MsgReceive(chid, &pulse, sizeof pulse, NULL);
/* rcvid == 0 distinguishes a pulse from a client message */
/* ... scan the heartbeat table; for each task silent > 2 periods,
   invoke the safe-state hook and log the watchdog event ... */
```

At startup the watchdog prints
`watchdog: QNX pulse timer on channel N, period M ms`. If any setup
step fails, it warns and falls back to the portable monitor loop
rather than dying — a pulse problem degrades the watchdog instead
of removing it, and the warning plus the missing startup line make
the fallback impossible to miss in the verification checklist
(Section 6).

Why pulses, specifically on QNX:

- A pulse is delivered through the same channel/message machinery as
  the rest of a QNX system, so the watchdog composes with a
  supervisor process or resource manager instead of being a private
  polling loop.
- `SIGEV_PULSE_PRIO_INHERIT` makes the watchdog's effective priority
  explicit relative to the workers it supervises — a watchdog that
  can be starved by the tasks it watches is not a watchdog.
- The timer is on `CLOCK_MONOTONIC`, matching the workers'
  absolute-time release waits, so watchdog cadence and task periods
  share one time base with no drift between them.

### The safe-state hook

A trip is not just a log line. With `--safe-state-cmd CMD`, each
trip runs `CMD` (via `system()`, i.e. `/bin/sh -c`) once and logs
both the trip and the command's outcome:

```json
{"event":"watchdog","task":0,"silent_us":148130,"action":"safe-state-triggered","safe_state_cmd":true}
{"event":"safe_state_cmd","task":0,"result":"exited","exit_status":0}
```

For example `--safe-state-cmd 'touch /tmp/safe-state'`, or a script
that engages brakes, holds last-safe-output, drops torque, raises an
alarm or messages a supervisor. The command is operator-supplied on
the command line only — nothing in the log or from the network can
influence it — and its text is deliberately not written to the log
(it may contain paths or tokens); the exit status is the audit
trail. Without `--safe-state-cmd`, a trip still logs
`"action":"safe-state-triggered"` with `"safe_state_cmd":false` and
counts in the stats JSON and HTML report (watchdog-trip count, next
to the response-time histogram). What the command should do is
deliberately the integrator's job: only the integrator knows what
"safe" means for their hardware. Three rules for wiring it in:

1. **Short.** The command runs synchronously in the watchdog thread;
   a hung command delays the next watchdog check (the heartbeat is
   re-armed before and after it runs, so a slow command cannot cause
   an immediate re-trip for the same silence). Keep it fast, or
   background the slow part with `&`.
2. **Idempotent.** A long silence trips repeatedly — once per
   >2-period silence window, re-armed after each trip (a 200 ms
   stall at a 50 ms period trips twice) — so the command runs
   repeatedly. Entering the safe state twice must be harmless.
3. **Prove it with injection first.** Run
   `--stall-task/--stall-period/--stall-ms` with a harmless
   `--safe-state-cmd` in QEMU or on a bench and confirm it fires
   (`safe_state_cmd` events with exit status in the log, trip count
   in the report) before it is ever connected to real actuators.

## 6. On-target verification checklist

Run these after your first QNX run (fault injection on). Each item
confirms one QNX-specific path is actually live, rather than a
fallback silently covering for it:

- [ ] Log header reads `"platform":"qnx8.0"` — not `posix-host`.
- [ ] `period` records carry `cycles` / `cycles_per_sec`
      (`ClockCycles()` path live).
- [ ] No `SCHED_FIFO not available` warning in the target output
      (real-time scheduling actually granted; run as root if it
      appears).
- [ ] Startup prints `watchdog: QNX pulse timer on channel N, ...`
      with no fallback warning (pulse path live, not the portable
      loop).
- [ ] The stall run with `--safe-state-cmd` produces `watchdog`
      events with `"action":"safe-state-triggered"` plus
      `safe_state_cmd` events carrying the command's exit status,
      and the report's watchdog-trip count matches the log
      (safe-state hook live).
- [ ] Clean run (no injection, `--fifo`, idle target): p99 start
      latency and the report's latency-histogram tail are visibly
      tighter than your host run. If they are not, check target load
      and the `SCHED_FIFO` warning before doubting the scheduler —
      and remember QEMU timing is emulation, not silicon.

If any item fails, the log still tells the truth: the platform
header, the `cycles` fields and the labelled injected faults make it
impossible to mistake a host or fallback run for a verified QNX one.
