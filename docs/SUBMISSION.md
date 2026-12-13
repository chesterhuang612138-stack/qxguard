# QXGuard — Devpost submission pack

Official page: https://qnx.devpost.com/ — verified 2026-12-06.
Deadline: **December 15, 2026, 2:00 PM Eastern Time**.
Free to enter — Official Rules: "NO PURCHASE OR PAYMENT NECESSARY."

## Submission text (paste into the Devpost form, in English)

**Project name:** QXGuard — a real-time deadline monitor for QNX 8.0

**Category:** Developer Tooling & Host Tools

**Tagline:** Prove your real-time guarantee: a deadline monitor +
host analyser that turns QNX timing into a CI-gateable verdict.

**Description (adapt freely):**
> QNX promises not just that your code runs, but exactly when. QXGuard
> is the tool that proves it — and catches it the moment it stops being
> true. A C target monitor runs N periodic SCHED_FIFO tasks on QNX 8.0,
> logs every period's start latency, execution time and deadline misses
> as JSONL, and a watchdog fires a safe-state trigger if any task goes
> silent. A Python host tool (stdlib only) turns the log into jitter
> statistics (p50/p95/p99/max), a PASS/FAIL verdict usable in CI, and a
> self-contained HTML report. The same source builds for QNX 8.0 with
> qcc (ClockCycles timestamps, qcc makefile, QNX buildfile included)
> and for a Linux/macOS host with gcc, so the full pipeline is
> reproducible without QNX hardware; QEMU is sufficient. Built for
> robots, medical devices and vehicles — anywhere a late task is an
> accident, not a slow frame.

**How it uses QNX (Evidence of QNX use — required by the brief):**
> - `target/qnx_deadline_guard.c`: real-time workers request
>   SCHED_FIFO; on QNX (`#ifdef __QNX__`) timestamps use
>   `ClockCycles()` (`sys/neutrino.h`) and the process attempts
>   `ThreadCtl(_NTO_TCTL_IO)`.
> - `target/Makefile.qnx`: qcc cross build for QNX SDP 8.0
>   (aarch64le default, x86_64 for QEMU).
> - `qnx/buildfile`: packs the binary into a QNX boot image.
> - `host/qxguard.py check-qnx`: verifies a local QNX SDP 8.0
>   toolchain install (qcc, $QNX_TARGET, $QNX_HOST).
> - The log's `start` record carries `"platform": "qnx8.0"` when built
>   for QNX. Full instructions: `qnx/README_QNX.md`.
> - Honest limitation (also in README): the QNX-only paths were written
>   against documented QNX APIs but executed on the Linux host build so
>   far; the repo states this plainly and gives the 15-minute path to
>   verify them under QNX Everywhere.

**Built with:** C11, POSIX threads, QNX Neutrino APIs, Python 3 (stdlib),
QNX SDP 8.0 / qcc, QEMU / Raspberry Pi 5 (target).

**Try it out (for judges):** `make host-demo` — 10 seconds, no QNX
install needed; opens `demo/report.html`. QNX path: `qnx/README_QNX.md`.

**Repo URL:** (Chester to fill in after pushing to GitHub — must be a
PUBLIC repo with the MIT LICENSE visible in the About section.)

**Demo video URL:** (Chester to fill in after recording per
`docs/DEMO_SCRIPT.md` and uploading to YouTube as Public.)

**Bonus prize fields:** Best use of QNX-specific Technologies — yes
(ClockCycles, SCHED_FIFO, qcc/buildfile). Best Codelab/Tutorial — no
(not submitted as a codelab).

## Checklist for Chester (only he can do these)

- [ ] 1. Create a **public** GitHub repo under `chesterhuang612138-stack`
  (e.g. `qxguard`), push the contents of `~/workspace/devpost-qnx/`
  (keep `LICENSE` at the top level so Devpost detects it).
- [ ] 2. Record the demo video following `docs/DEMO_SCRIPT.md`
  (< 3 min), upload to **YouTube as Public**, copy the URL.
- [ ] 3. (Optional but strongly recommended, ~15 min) Get free QNX SDP
  8.0 via QNX Everywhere, build with `make -f target/Makefile.qnx`,
  run once on QEMU, and add the real QNX log + report to the repo —
  this turns the honest limitation above into verified evidence.
  If skipped, the submission is still valid (host-tool category +
  POSIX-compatible code is explicitly eligible), just weaker.
- [ ] 4. On https://qnx.devpost.com/ click **Join Hackathon** (sign in
  with GitHub — free Devpost account), then **Enter a Submission** and
  fill in: description above, repo URL, YouTube URL, category
  "Developer Tooling & Host Tools", build/run instructions (QNX SDP
  8.0, QEMU/Raspberry Pi 5, qcc; host fallback gcc).
- [ ] 5. Submit **before Dec 15, 2026, 2:00 PM ET**. Judging is
  Jan 15–29, 2027; winners announced on or around Feb 4, 2027.

## What the agent did NOT do (by rule)

- No Devpost/GitHub/QNX account created, no login, no submission filed.
- No video recorded or uploaded; no video URL invented.
- No payment, deposit, or wallet interaction of any kind — entry is free.
