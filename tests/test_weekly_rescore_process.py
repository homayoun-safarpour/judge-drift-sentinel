"""Execute the actual weekly entry point against offline CLI and fault stubs."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/weekly-rescore.sh"
EX = ROOT / "examples"
DRIFT = EX / "drifting"


class TestWeeklyRescoreProcess(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.bin = self.work / "bin"
        self.bin.mkdir()
        self.output = self.work / "output"
        self.env = {
            **os.environ,
            "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "PYTHONPATH": str(ROOT / "src"),
            "GITHUB_OUTPUT": str(self.output),
            "MODE": "check",
            "ANCHORS": str(EX / "anchors.jsonl"),
            "BASELINE": str(EX / "run_baseline.json"),
            "CURRENT": str(EX / "run_baseline.json"),
            "HISTORY_RUNS": f"{EX / 'run_baseline.json'} {EX / 'run_current_system.json'}",
        }
        self.write_executable("drift-sentinel",
                              f"exec {shlex.quote(sys.executable)} -m driftsentinel.cli \"$@\"")

    def write_executable(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
        path.chmod(0o700)

    def invoke(self, **overrides):
        self.output.unlink(missing_ok=True)
        proc = subprocess.run(
            ["bash", str(SCRIPT)], cwd=self.work, env={**self.env, **overrides},
            capture_output=True, text=True, check=False, timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def assert_route(self, receipt, raw, capture, routed, verdict):
        self.assertEqual(receipt, {
            "comparator_exit": str(raw), "capture_exit": str(capture),
            "exit_code": str(routed), "verdict": verdict,
        })

    def test_actual_pairwise_cli(self):
        for current, raw, verdict in (
            ("run_baseline.json", 0, "STABLE"),
            ("missing.json", 1, "ERROR"),
            ("run_current.json", 2, "JUDGE_DRIFT"),
            ("run_current_system.json", 3, "SYSTEM_CHANGE"),
        ):
            with self.subTest(current=current):
                self.assert_route(self.invoke(CURRENT=str(EX / current)), raw, 0, raw, verdict)

    def test_actual_history(self):
        baseline = EX / "run_baseline.json"
        for runs, raw, verdict in (
            (f"{baseline} {baseline}", 0, "STABLE"),
            (f"{baseline} {EX / 'run_current_system.json'}", 3, "SYSTEM_CHANGE"),
        ):
            with self.subTest(runs=runs):
                self.assert_route(self.invoke(MODE="history", HISTORY_RUNS=runs),
                                  raw, 0, raw, verdict)
        runs = " ".join(str(DRIFT / f"run_{i}.json") for i in (1, 2, 3))
        self.assert_route(self.invoke(MODE="history", ANCHORS=str(DRIFT / "anchors.jsonl"),
                                      HISTORY_RUNS=runs), 2, 0, 2, "JUDGE_DRIFT")

    def test_capture_failure_after_consuming_drift(self):
        self.write_executable("tee", 'cat > "$1"; exit 74')
        self.assert_route(self.invoke(CURRENT=str(EX / "run_current.json")),
                          2, 74, 1, "ERROR")

    def test_capture_failure_before_reading(self):
        self.write_executable("tee", "exit 74")
        receipt = self.invoke(CURRENT=str(EX / "run_current.json"))
        # The comparator may finish or see a broken pipe depending on scheduling.
        self.assertEqual(receipt["capture_exit"], "74")
        self.assertEqual(receipt["exit_code"], "1")
        self.assertEqual(receipt["verdict"], "ERROR")

    def test_actual_history_missing_file(self):
        runs = f"{EX / 'run_baseline.json'} {EX / 'missing.json'}"
        self.assert_route(self.invoke(MODE="history", HISTORY_RUNS=runs), 1, 0, 1, "ERROR")

    def test_unsupported_mode_fails_step(self):
        proc = subprocess.run(
            ["bash", str(SCRIPT)], cwd=self.work, env={**self.env, "MODE": "unknown"},
            capture_output=True, check=False, timeout=15,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.output.exists())

    def test_invalid_or_conflicting_receipts(self):
        invalid = [
            ("", 2, "check"), ("{", 2, "check"),
            ('{"exit_code":2,"verdict":"STABLE"}', 2, "check"),
            ('{"exit_code":2,"verdict":"JUDGE_DRIFT","verdict":"JUDGE_DRIFT"}', 2, "check"),
            ('{"exit_code":false,"verdict":"STABLE"}', 0, "check"),
            ('{"exit_code":0,"verdict":"STABLE","metric_delta":NaN}', 0, "check"),
            ('{"exit_code":3,"steps":[],"slow_decay":false}', 3, "history"),
            ('{"exit_code":2,"steps":[{"verdict":"STABLE"}],"slow_decay":"true"}', 2, "history"),
            ('{"exit_code":2,"steps":[{"verdict":"STABLE"}],"slow_decay":false}', 2, "history"),
            (
                '{"exit_code":3,"steps":[{"verdict":"JUDGE_DRIFT"}],"slow_decay":false}',
                3, "history",
            ),
            ('{"exit_code":42,"verdict":"UNKNOWN"}', 42, "check"),
        ]
        for payload, raw, mode in invalid:
            with self.subTest(payload=payload, raw=raw, mode=mode):
                self.write_executable("drift-sentinel",
                                      f"printf '%s' {shlex.quote(payload)}; exit {raw}")
                self.assert_route(self.invoke(MODE=mode), raw, 0, 1, "ERROR")

    def test_valid_history_slow_decay(self):
        payload = json.dumps({"exit_code": 2, "steps": [{"verdict": "STABLE"}],
                              "slow_decay": True})
        self.write_executable("drift-sentinel", f"printf '%s' {shlex.quote(payload)}; exit 2")
        self.assert_route(self.invoke(MODE="history"), 2, 0, 2, "JUDGE_DRIFT")

    def test_missing_output_destination_fails_step(self):
        proc = subprocess.run(["bash", str(SCRIPT)], cwd=self.work,
                              env={**self.env, "GITHUB_OUTPUT": str(self.work / "missing/out")},
                              capture_output=True, check=False, timeout=15)
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
