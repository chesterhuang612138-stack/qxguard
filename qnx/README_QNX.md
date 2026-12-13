# Running QXGuard on a real QNX 8.0 target
*(QNX SDP 8.0 via QNX Everywhere — free for non-commercial use)*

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
Linux host demo builds with gcc. On QNX the `__QNX__` branch is active:
timestamps come from `ClockCycles()`, `--fifo` workers request `SCHED_FIFO`,
and `ThreadCtl(_NTO_TCTL_IO)` is attempted.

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

## 4. Analyse on the host

```sh
# copy the log back, then:
python3 host/qxguard.py analyze deadline_log.jsonl --html report.html
```

The HTML report is self-contained (no JS, no external assets) and
shows per-task latency p50/p95/p99/max, execution times, miss rate,
watchdog trips and a PASS/FAIL verdict.

## 5. Native QNX watchdog variant (documented, not required)

The shipped watchdog is a portable monitor thread over a shared
heartbeat table, so it behaves identically on QNX and on the host.
The native QNX form of the same design is a pulse timer on a channel:

```c
int chid = ChannelCreate(0);
struct sigevent ev;
SIGEV_PULSE_INIT(&ev, chid, SIGEV_PULSE_PRIO_INHERIT, 1, 0);
timer_t timer; struct itimerspec its = { .it_value.tv_nsec = period_ns, ... };
timer_create(CLOCK_MONOTONIC, &ev, &timer);
timer_settime(timer, 0, &its, NULL);
/* watchdog thread: MsgReceivePulse(chid, ...) once per period,
   then scans the same heartbeat table. */
```

We kept the portable thread in the submitted source so judges can
build and run the full pipeline without a QNX target, and the QNX
evidence (ClockCycles timestamps, SCHED_FIFO, qcc makefile, buildfile)
is in the repo and in the log's `platform: "qnx8.0"` header.
