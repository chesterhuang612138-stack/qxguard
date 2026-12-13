# QXGuard — demo video storyboard (87 seconds)

The submitted video is `demo-video.mp4` in the author's working copy
(1920×1080, burned-in subtitles, no music, no third-party logos).
Terminal scenes are renders of real captured output
(`demo/host-demo-output.txt` and the analyser / `check-qnx` / test
runs), not mock-ups; the report scene is a screenshot of the actual
`demo/report.html`.

| Time | Scene | Subtitle |
|---|---|---|
| 0:00–0:06 | Hook: 593 periods, 22 misses caught, watchdog tripped, PASS | "On a robot or a medical device, a late task isn't a slow frame — it's an accident." |
| 0:06–0:15 | Architecture: QNX target → JSONL → host tool → verdict | "QNX guarantees your code runs exactly when. QXGuard measures that guarantee, end to end." |
| 0:15–0:23 | Terminal: `make host-demo` starts | "One command. Three periodic tasks, a 10 ms deadline, deliberate overruns, one hung task." |
| 0:23–0:34 | Terminal: full demo output, TOTAL + VERDICT | "Every injected miss caught. The watchdog tripped on the stalled task. Nothing reports a fake zero." |
| 0:34–0:41 | Terminal: `analyze` PASS, exit 0 | "The host tool turns the log into jitter statistics and a verdict you can gate CI on." |
| 0:41–0:48 | Same log, strict gate FAIL, exit 1 | "Same log, stricter gate: FAIL, exit code 1. The gate works both ways." |
| 0:48–0:58 | HTML report screenshot | "A self-contained HTML report: summary cards, per-task p50/p95/p99, misses, watchdog trips." |
| 0:58–1:09 | QNX path: ClockCycles / ThreadCtl / SCHED_FIFO, qcc build | "Same source on QNX: ClockCycles timestamps, SCHED_FIFO workers, qcc build, mkifs buildfile." |
| 1:09–1:20 | `check-qnx` + test suite | "Honest limit: the QNX-only paths are not yet run on a target. The repo says so, with the 15-minute path to verify." |
| 1:20–1:27 | End card: repo URL, MIT | "QXGuard. Prove your real-time guarantee. Thank you." |

Upload notes: YouTube, **Public** (the brief requires public, not
unlisted), title `QXGuard — prove your QNX real-time guarantee`,
under 3 minutes. After uploading, put the new URL in the Devpost form
(replacing any earlier video link).
