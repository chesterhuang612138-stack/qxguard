#!/bin/sh
# C smoke test: build the target binary and run it for 3 seconds.
# Run from the repo root:  sh tests/test_guard.sh   (or: make test)
set -e
cd "$(dirname "$0")/.."
make host >/dev/null
LOG=$(mktemp /tmp/qxguard-smoke-XXXXXX.jsonl)
./qnx_deadline_guard --tasks 2 --period-ms 50 --duration-s 3 \
    --work-us 1000 --overrun-every 10 --log "$LOG" > /tmp/qxguard-smoke.out
grep -q "TOTAL periods=" /tmp/qxguard-smoke.out
# 2 tasks x 3 s at 50 ms = ~120 periods nominal; allow for a loaded host
PERIODS=$(python3 -c "import json;print(sum(1 for l in open('$LOG') if json.loads(l).get('event')=='period'))")
echo "smoke: $PERIODS period records"
[ "$PERIODS" -ge 80 ] || { echo "smoke FAILED: too few periods"; exit 1; }
python3 host/qxguard.py analyze "$LOG" --max-miss-rate 1.0 \
    --max-p99-latency-us 1000000 >/dev/null
# Fault injection: a tighter deadline than the injected 4x overrun must
# produce real misses, and a one-shot stall must trip the watchdog.
./qnx_deadline_guard --tasks 2 --period-ms 50 --deadline-ms 10 \
    --duration-s 6 --work-us 4000 --overrun-every 10 \
    --stall-task 0 --stall-period 61 --stall-ms 200 \
    --log "$LOG" > /tmp/qxguard-smoke.out
grep -q '"event":"watchdog"' "$LOG" || { echo "smoke FAILED: no watchdog trip"; exit 1; }
MISSES=$(python3 -c "import json;print(sum(1 for l in open('$LOG') if json.loads(l).get('missed')))")
echo "smoke: fault-injection misses=$MISSES"
[ "$MISSES" -ge 5 ] || { echo "smoke FAILED: injected overruns not caught"; exit 1; }
# No safe-state command was configured above, so none may be logged.
if grep -q '"event":"safe_state_cmd"' "$LOG"; then
    echo "smoke FAILED: safe_state_cmd logged without --safe-state-cmd"; exit 1
fi
# Safe-state hook: a stall must trip the watchdog AND run the
# operator command exactly through system(); the marker file proves
# execution, the log event proves the exit status was recorded
# (exit 3 on purpose, so a hardcoded 0 would be caught).
./qnx_deadline_guard --help 2>&1 | grep -q -- "--safe-state-cmd" || {
    echo "smoke FAILED: --safe-state-cmd missing from --help"; exit 1; }
MARKER=$(mktemp /tmp/qxguard-safe-state-XXXXXX)
rm -f "$MARKER"
./qnx_deadline_guard --tasks 1 --period-ms 50 --deadline-ms 10 \
    --duration-s 3 --work-us 1000 --overrun-every 0 \
    --stall-task 0 --stall-period 21 --stall-ms 200 \
    --safe-state-cmd "touch $MARKER; exit 3" \
    --log "$LOG" > /tmp/qxguard-smoke.out
grep -q '"event":"watchdog"' "$LOG" || { echo "smoke FAILED: no watchdog trip (safe-state run)"; exit 1; }
[ -f "$MARKER" ] || { echo "smoke FAILED: safe-state command did not run"; exit 1; }
grep -q '"event":"safe_state_cmd","task":0,"result":"exited","exit_status":3' "$LOG" || {
    echo "smoke FAILED: safe_state_cmd exit status not logged"; exit 1; }
# The command text itself must never land in the log.
if grep -q "touch $MARKER" "$LOG"; then
    echo "smoke FAILED: safe-state command text leaked into log"; exit 1
fi
echo "smoke: safe-state hook OK"
rm -f "$LOG" "$MARKER" /tmp/qxguard-smoke.out
echo "smoke: OK"
