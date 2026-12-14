# QXGuard — top-level Makefile (host build & demo)
#
#   make host       build the target binary for the Linux/macOS host (gcc)
#   make host-demo  build + run 10 s + analyse + HTML report (demo/)
#   make test       run the Python unit tests + C smoke test
#   make check-qnx  check the local QNX SDP 8.0 toolchain setup
#   make clean      remove build artefacts
#
# The QNX 8.0 cross build lives in target/Makefile.qnx (qcc) and is
# NOT run here — this machine has no QNX SDP installed, which is
# expected. See qnx/README_QNX.md.

CC      ?= gcc
CFLAGS  ?= -O2 -Wall -Wextra -std=c11
BIN      = qnx_deadline_guard
SRC      = target/qnx_deadline_guard.c
DEMO_DIR = demo
LOG      = $(DEMO_DIR)/deadline_log.jsonl

.PHONY: host host-demo test check-qnx clean

host: $(BIN)

$(BIN): $(SRC)
	$(CC) $(CFLAGS) -o $@ $(SRC) -pthread

host-demo: host
	@# Deadline (10 ms) is tighter than the period (50 ms), as in a real
	@# control loop: normal 4 ms work fits, the injected 4x overrun
	@# (16 ms) does not, and one task stalls once so the watchdog trips.
	@# The demo therefore shows real misses being caught, not a zero.
	./$(BIN) --tasks 3 --period-ms 50 --deadline-ms 10 --duration-s 10 \
		--work-us 4000 --overrun-every 25 \
		--stall-task 0 --stall-period 101 --stall-ms 200 --log $(LOG)
	@# The analyser's exit code is the CI gate (0 = pass). The demo
	@# itself tolerates a FAIL on a loaded laptop — a FAIL here is
	@# the tool working, not the demo breaking; see README.
	python3 host/qxguard.py analyze $(LOG) \
		--html $(DEMO_DIR)/report.html --json $(DEMO_DIR)/stats.json \
		--max-miss-rate 0.05 --max-p99-latency-us 60000 || \
		echo "note: verdict FAIL on this host — the monitor caught real scheduling delays (see README 'What the numbers mean')"
	@echo "Demo done: $(DEMO_DIR)/report.html  $(DEMO_DIR)/stats.json"

test: host
	python3 -m unittest discover -s tests -v
	sh ./tests/test_guard.sh

check-qnx:
	python3 host/qxguard.py check-qnx || true

clean:
	rm -f $(BIN) $(LOG) $(DEMO_DIR)/report.html $(DEMO_DIR)/stats.json
	rm -rf tests/__pycache__ host/__pycache__
