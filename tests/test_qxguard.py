"""Unit tests for host/qxguard.py — run with `make test` or
`python3 -m unittest discover -s tests -v` from the repo root."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "host"))
import qxguard  # noqa: E402


def write_log(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records),
                    encoding="utf-8")


def period(task, n, lat, exe, deadline=20000, missed=False):
    return {"event": "period", "task": task, "period": n,
            "start_latency_us": lat, "exec_us": exe,
            "deadline_us": deadline, "missed": missed,
            "injected_overrun": False}


class TestPercentile(unittest.TestCase):
    def test_nearest_rank(self):
        vals = sorted(range(1, 101))
        self.assertEqual(qxguard.percentile(vals, 50), 50)
        self.assertEqual(qxguard.percentile(vals, 95), 95)
        self.assertEqual(qxguard.percentile(vals, 99), 99)
        self.assertEqual(qxguard.percentile(vals, 100), 100)

    def test_empty(self):
        self.assertEqual(qxguard.percentile([], 95), 0)


class TestParseLog(unittest.TestCase):
    def test_round_trip_and_stats(self):
        recs = [{"event": "start", "version": "1.0.0", "tasks": 1,
                 "period_ms": 20, "deadline_ms": 20, "work_us": 2000,
                 "platform": "posix-host"}]
        recs += [period(0, i, lat=100 + i, exe=2000) for i in range(10)]
        recs.append(period(0, 11, lat=100, exe=30000, missed=True))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "log.jsonl"
            write_log(p, recs)
            header, periods, watchdogs = qxguard.parse_log(str(p))
            self.assertEqual(header["platform"], "posix-host")
            self.assertEqual(len(periods), 11)
            stats = qxguard.task_stats(periods)
            self.assertEqual(stats[0]["periods"], 11)
            self.assertEqual(stats[0]["misses"], 1)
            self.assertAlmostEqual(stats["overall"]["miss_rate"], 1 / 11)
            self.assertEqual(stats[0]["latency_us"]["max"], 109)

    def test_bad_json_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.jsonl"
            p.write_text("{not json\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                qxguard.parse_log(str(p))

    def test_non_object_record_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.jsonl"
            p.write_text("[1, 2, 3]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                qxguard.parse_log(str(p))

    def test_wrong_field_types_rejected(self):
        rec = period(0, 1, lat="fast", exe=2000)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.jsonl"
            write_log(p, [rec])
            with self.assertRaises(ValueError):
                qxguard.parse_log(str(p))

    def test_no_periods_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "empty.jsonl"
            p.write_text('{"event":"start"}\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                qxguard.parse_log(str(p))


class TestHistogram(unittest.TestCase):
    def test_bins_plus_overflow_cover_every_period(self):
        # Normal 4 ms, injected-overrun 16 ms, one 204 ms stall,
        # against a 10 ms deadline (the host-demo shape).
        values = [4000] * 500 + [16000] * 24 + [204000]
        hist = qxguard.histogram(values, deadline_us=10000)
        total = sum(b["count"] for b in hist["bins"]) \
            + hist["overflow_count"]
        self.assertEqual(total, len(values))
        # The overrun cluster stays on-axis; only the stall is
        # overflow, so the chart cannot hide the misses it exists
        # to show.
        self.assertEqual(hist["overflow_count"], 1)
        self.assertGreater(hist["axis_max_us"], 16000)
        self.assertEqual(hist["beyond_deadline"], 25)
        self.assertEqual(hist["deadline_us"], 10000)
        # Bins are contiguous and start at zero.
        self.assertEqual(hist["bins"][0]["lo_us"], 0)
        for prev, cur in zip(hist["bins"], hist["bins"][1:]):
            self.assertEqual(prev["hi_us"], cur["lo_us"])
            self.assertEqual(cur["hi_us"] - cur["lo_us"],
                             hist["bin_width_us"])

    def test_all_inside_deadline_still_shows_deadline(self):
        hist = qxguard.histogram([2100] * 100, deadline_us=20000)
        self.assertEqual(hist["beyond_deadline"], 0)
        self.assertEqual(hist["overflow_count"], 0)
        # Axis reaches past the deadline so the reference line and
        # the safety margin are both visible.
        self.assertGreater(hist["axis_max_us"], 20000)

    def test_empty_and_single_value(self):
        self.assertEqual(qxguard.histogram([], 10000)["bins"], [])
        hist = qxguard.histogram([500], deadline_us=10000)
        self.assertEqual(
            sum(b["count"] for b in hist["bins"])
            + hist["overflow_count"], 1)

    def test_stats_carry_histogram_per_task_and_overall(self):
        recs = [period(0, i, lat=100, exe=4000, deadline=10000)
                for i in range(10)]
        recs += [period(1, i, lat=100, exe=16000, deadline=10000,
                        missed=True) for i in range(2)]
        stats = qxguard.task_stats(recs)
        for key in (0, 1, "overall"):
            hist = stats[key]["histogram"]
            self.assertEqual(hist["metric"], "response_us")
            self.assertEqual(
                sum(b["count"] for b in hist["bins"])
                + hist["overflow_count"], stats[key]["periods"])
        self.assertEqual(stats["overall"]["histogram"]
                         ["beyond_deadline"], 2)
        self.assertEqual(stats["overall"]["response_us"]["max"], 16100)


class TestVerdict(unittest.TestCase):
    def test_pass_and_fail(self):
        stats = {"overall": {"miss_rate": 0.0,
                             "latency_us": {"p99": 100}}}
        passed, _ = qxguard.verdict(stats, 0.01, 5000)
        self.assertTrue(passed)
        stats["overall"]["miss_rate"] = 0.05
        passed, reasons = qxguard.verdict(stats, 0.01, 5000)
        self.assertFalse(passed)
        self.assertIn("miss rate", reasons[0])


class TestCli(unittest.TestCase):
    def run_qxguard(self, *argv):
        return subprocess.run(
            [sys.executable, str(REPO / "host" / "qxguard.py"), *argv],
            capture_output=True, text=True, cwd=REPO)

    def test_simulate_then_analyze(self):
        with tempfile.TemporaryDirectory() as td:
            log = str(Path(td) / "sim.jsonl")
            r = self.run_qxguard("simulate", "--out", log,
                                 "--tasks", "2", "--periods", "100")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_qxguard("analyze", log, "--max-miss-rate", "1.0",
                                 "--max-p99-latency-us", "100000")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("VERDICT: PASS", r.stdout)

    def test_analyze_strict_thresholds_fails(self):
        with tempfile.TemporaryDirectory() as td:
            log = str(Path(td) / "sim.jsonl")
            self.run_qxguard("simulate", "--out", log,
                             "--tasks", "1", "--periods", "50",
                             "--miss-rate", "0.5")
            r = self.run_qxguard("analyze", log, "--max-miss-rate", "0.001")
            self.assertEqual(r.returncode, 1)
            self.assertIn("VERDICT: FAIL", r.stdout)

    def test_simulate_rejects_bad_args(self):
        r = self.run_qxguard("simulate", "--out", "/tmp/x.jsonl",
                             "--tasks", "0")
        self.assertEqual(r.returncode, 2)
        r = self.run_qxguard("simulate", "--out", "/tmp/x.jsonl",
                             "--miss-rate", "1.5")
        self.assertEqual(r.returncode, 2)

    def test_check_qnx_no_absolute_repo_path(self):
        r = self.run_qxguard("check-qnx")
        self.assertNotIn(str(REPO), r.stdout)
        self.assertIn("target/Makefile.qnx present", r.stdout)

    def test_html_report_written(self):
        with tempfile.TemporaryDirectory() as td:
            log = str(Path(td) / "sim.jsonl")
            out = str(Path(td) / "report.html")
            stats_json = str(Path(td) / "stats.json")
            self.run_qxguard("simulate", "--out", log)
            r = self.run_qxguard("analyze", log, "--html", out,
                                 "--json", stats_json,
                                 "--max-miss-rate", "1.0",
                                 "--max-p99-latency-us", "100000")
            self.assertEqual(r.returncode, 0, r.stderr)
            text = Path(out).read_text(encoding="utf-8")
            self.assertIn("QXGuard", text)
            self.assertIn("overall", text)
            # Histogram: pure SVG, deadline reference line labelled,
            # and still no JavaScript anywhere in the report.
            self.assertIn("<svg", text)
            self.assertIn("Response-time histogram", text)
            self.assertIn("deadline 20,000 µs", text)
            self.assertIn("dashed red line is the deadline", text)
            self.assertNotIn("<script", text)
            # Stats JSON carries the same histogram data.
            payload = json.loads(
                Path(stats_json).read_text(encoding="utf-8"))
            hist = payload["stats"]["overall"]["histogram"]
            self.assertEqual(hist["deadline_us"], 20000)
            self.assertEqual(
                sum(b["count"] for b in hist["bins"])
                + hist["overflow_count"],
                payload["stats"]["overall"]["periods"])


if __name__ == "__main__":
    unittest.main()
