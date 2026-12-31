import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_cli(self, *args, script="main.py", expected=0):
        # Exclude site packages, including Qt, pyserial and the editable installation.
        process = subprocess.run(
            [sys.executable, "-S", str(ROOT / script), *args], cwd=self.folder,
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(process.returncode, expected, process.stderr)
        return process.stdout

    def test_full_bench_report_and_retained_images(self):
        report = json.loads(self.run_cli("--self-test", "--output", "runs"))
        folder = Path(report["artifacts"])
        self.assertEqual(json.loads((folder / "report.json").read_text()), report)
        self.assertEqual({r["ecu"] for r in report["results"]},
                         {"MSD80", "MSD81", "MEVD17.2", "MG1", "MD1"})
        for result in report["results"]:
            self.assertEqual(result["programming_session_test"], "passed")
            self.assertTrue(result["verified"] and result["restored"])
            name = result["ecu"]
            before = (folder / f"{name}-backup.sim.bin").read_bytes()
            self.assertEqual((folder / f"{name}-readback.sim.bin").read_bytes(), before)
            self.assertNotEqual((folder / f"{name}-demo.sim.bin").read_bytes(), before)

    def test_injected_failures_exit_nonzero_without_leftovers(self):
        for fault in ("timeout", "session-denied", "session-timeout", "short-read", "low-voltage", "verify"):
            with self.subTest(fault=fault):
                report = json.loads(self.run_cli("--self-test", "--ecu", "MG1", "--fault", fault, expected=1))
                result, = report["results"]
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_individual_commands(self):
        def run(*args, **kwargs):
            return self.run_cli("--simulate", "--ecu", "MSD80", *args, script="RFTX_FLASHER.py", **kwargs)

        self.assertIn("SIM-MSD80", run("--info"))
        self.assertIn("P0301", run("--dtcs"))
        self.assertIn("1800.0 RPM", run("--live-data"))
        self.assertIn("Backup completed", run("--backup", "test.sim.bin"))
        self.assertIn("Flash completed", run("--flash", "test.sim.bin"))
        run("--flash", "test.sim.bin", "--fault", "verify", expected=1)
        run("--info", "--port", "COM1", expected=2)

    def test_simulation_options_do_not_select_hardware_implicitly(self):
        self.run_cli("--fault", "none", expected=2)
        self.run_cli("--ecu", "MG1", "--info", script="RFTX_FLASHER.py", expected=2)
        self.run_cli("--fault", "none", "--dtcs", script="RFTX_FLASHER.py", expected=2)
        self.run_cli("--simulate", "--self-test", expected=2)
        self.assertEqual(list(self.folder.iterdir()), [])
