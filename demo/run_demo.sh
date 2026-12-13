#!/bin/sh
# One-command demo: build, run the target monitor for 10 s, analyse.
# Run from the repo root:  sh demo/run_demo.sh   (or: make host-demo)
set -e
cd "$(dirname "$0")/.."
make host
./qnx_deadline_guard --tasks 3 --period-ms 50 --duration-s 10 \
    --work-us 500 --overrun-every 25 --log demo/deadline_log.jsonl
python3 host/qxguard.py analyze demo/deadline_log.jsonl \
    --html demo/report.html --json demo/stats.json \
    --max-miss-rate 0.05 --max-p99-latency-us 60000
echo "Open demo/report.html in a browser to see the result."
