# QXGuard — demo video script (< 3 minutes)

> ⚠️ **This is a script / storyboard only. No video has been recorded
> and no video link exists yet.** Recording, uploading to YouTube
> (public) and pasting the link into the Devpost form must be done by
> Chester himself — the agent does not record or upload video and must
> not invent a video URL. Estimated recording time: ~30 minutes
> (one terminal take + one report take, no editing beyond trimming).
>
> Rules from the official brief: under 3 minutes; must show the project
> functioning on the device it was built for; no third-party trademarks
> or copyrighted music without permission (use no music at all).

## Setup before recording

- Terminal open in the repo root, font large enough to read at 1080p.
- Run `make clean && make host-demo` once off-camera so the build is
  warm and you know what the output looks like.
- `demo/report.html` open in a browser tab (second take).

## Shot list (total ≈ 2:30)

| Time | What the viewer sees | What you say (voiceover / on camera) |
|---|---|---|
| 0:00–0:20 | Terminal; `ls` of the repo; `README.md` headline. | "QXGuard is a real-time deadline monitor for QNX 8.0. On a robot or a medical device, a late task isn't a slow frame — it's an accident. QNX guarantees your code runs exactly when. QXGuard measures that guarantee." |
| 0:20–0:55 | `make host-demo` running live; the target binary's per-task table and TOTAL line appear. | "The target monitor spawns three periodic real-time tasks on a 50-millisecond period and logs every period as JSON. Every 25th period deliberately overruns, so you can see the monitor actually catch a miss." Point at the misses column. |
| 0:55–1:25 | `python3 host/qxguard.py analyze demo/deadline_log.jsonl --html demo/report.html`; the VERDICT line. | "The host tool turns the log into jitter statistics — latency p50, p95, p99, max, miss rate — and a pass/fail verdict you can gate CI on. Exit code zero is pass, one is fail." |
| 1:25–1:55 | Browser: `demo/report.html`, scroll the table slowly. | "Same numbers as a self-contained HTML report — no JavaScript, no external assets, openable by any judge. This is the Linux host build; on QNX the same source uses ClockCycles timestamps and SCHED_FIFO, built with qcc — the makefile and buildfile are in the repo." |
| 1:55–2:20 | `host/qxguard.py check-qnx` output; `target/Makefile.qnx` on screen briefly. | "There's also a toolchain check for new QNX developers, and a simulate command that makes synthetic logs for CI without hardware. The QNX 8.0 path is documented in qnx/README_QNX.md." |
| 2:20–2:30 | Terminal, repo root; GitHub URL on screen (once the repo is public). | "QXGuard — prove your real-time guarantee, in ten seconds. Code is on GitHub, MIT licensed. Thank you." |

## After recording

1. Upload to YouTube as **Public** (not Unlisted — the brief requires
   public), title e.g. `QXGuard — real-time deadline monitor for QNX 8.0`.
2. No music, no third-party logos in frame.
3. Copy the YouTube URL into the Devpost submission form (see
   `docs/SUBMISSION.md`).
4. Watch the uploaded video once through to confirm audio and that the
   terminal text is readable — judges are not required to watch beyond
   3 minutes, so keep it under 2:45.
