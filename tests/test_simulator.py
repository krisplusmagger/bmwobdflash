import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from RFTX_FLASHER import BMWFlasher, ECU_MEMORY_MAPS, SESSION_DEFAULT, SESSION_PROGRAMMING, SIM_IMAGE_MAGIC
from simulator import PROFILES, SimulatedFlasher


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.original = self.directory / "original.bin"
        self.candidate = self.directory / "candidate.bin"
        self.current = self.directory / "current.bin"
        # Fail on any unintentional delegation to the physical backend.
        self.enterContext(patch.dict(sys.modules, {"serial": None, "serial.tools.list_ports": None}))
        for name in ("find_available_ports", "connect", "enter_programming_session", "security_access"):
            blocked = self.enterContext(patch.object(BMWFlasher, name, side_effect=AssertionError(name)))
            self.addCleanup(blocked.assert_not_called)

    def connect(self, ecu="MSD80", fault="none"):
        bench = SimulatedFlasher(ecu, fault)
        self.addCleanup(bench.disconnect)
        self.assertTrue(bench.connect())
        return bench

    def check_progress(self, values):
        self.assertGreater(len(values), 1)
        self.assertEqual(values, sorted(values))
        self.assertGreaterEqual(values[0], 0)
        self.assertEqual(values[-1], 100)
        self.assertLess(values[-2], 100)

    def test_session_round_trip_without_write_access_or_memory_changes(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                bench = self.connect(profile)
                before = bytes(bench._memory)
                bench.port.requests.clear()
                self.assertTrue(bench.test_programming_session())
                self.assertEqual(len(bench.port.requests), 2)
                self.assertFalse(bench.port.in_programming_session)
                self.assertEqual(bench.session_type, SESSION_DEFAULT)
                self.assertEqual(bench.security_level, 0)
                self.assertEqual(bench._memory, before)

    def test_session_test_does_not_connect_or_disturb_existing_session(self):
        with self.assertRaises(ConnectionError):
            SimulatedFlasher().test_programming_session()
        bench = self.connect()
        bench.port.requests.clear()
        bench.session_type = SESSION_PROGRAMMING
        with self.assertRaises(RuntimeError):
            bench.test_programming_session()
        self.assertEqual(bench.port.requests, [])

    def test_session_rejection_and_lost_acknowledgement(self):
        for profile in ("MSD80", "MEVD17.2"):
            for fault, error, count in (("session-denied", PermissionError, 1),
                                        ("session-timeout", TimeoutError, 2)):
                with self.subTest(profile=profile, fault=fault):
                    bench = self.connect(profile, fault=fault)
                    bench.port.requests.clear()
                    with self.assertRaises(error):
                        bench.test_programming_session()
                    self.assertEqual(len(bench.port.requests), count)
                    self.assertTrue(bench.connected)
                    self.assertFalse(bench.port.in_programming_session)
                    self.assertEqual(bench.session_type, SESSION_DEFAULT)

    def test_session_reply_must_match_requested_mode(self):
        bench = self.connect("MEVD17.2")
        for reply in (b"\x50", b"\x50\x01", b"\x51\x02"):
            with self.subTest(reply=reply), patch.object(
                bench.isotp, "send", side_effect=[reply, b"\x50\x01"]
            ):
                with self.assertRaisesRegex(RuntimeError, "mismatched"):
                    bench.test_programming_session()
                self.assertEqual(bench.session_type, SESSION_DEFAULT)

    def test_round_trip_all_profiles(self):
        self.assertCountEqual(PROFILES, ECU_MEMORY_MAPS)
        for profile in PROFILES:
            with self.subTest(profile=profile):
                bench = self.connect(profile)
                layout = ECU_MEMORY_MAPS[profile]
                self.assertEqual(bench.protocol, layout["protocol"])
                self.assertEqual(bench.read_ecu_info()["ecu_type"], profile)
                progress = []
                bench.backup_ecu(self.original, progress.append)
                self.check_progress(progress)
                original = self.original.read_bytes()
                self.assertEqual(len(original), layout["flash_size"])
                self.assertTrue(original.startswith(SIM_IMAGE_MAGIC))
                demo = bench.demo_image()
                self.assertNotEqual(demo, original)
                self.candidate.write_bytes(demo)

                for image in (self.candidate, self.original):
                    progress.clear()
                    self.assertTrue(bench.flash_ecu(image, progress.append))
                    self.check_progress(progress)
                    bench.backup_ecu(self.current)
                    self.assertEqual(self.current.read_bytes(), image.read_bytes())

    def test_rejects_wrong_profile_header_size_and_protected_changes(self):
        bench = self.connect("MSD80")
        bench.backup_ecu(self.original)
        valid = bench.demo_image()
        other = self.connect("MSD81").demo_image()
        self.assertEqual(len(other), len(valid))
        invalid = {
            "other profile": other,
            "no marker": b"!" + valid[1:],
            "empty": b"",
            "short": valid[:-1],
            "long": valid + b"\0",
            "protected": valid[:-1] + bytes([valid[-1] ^ 1]),
        }
        for case, payload in invalid.items():
            self.candidate.write_bytes(payload)
            with self.subTest(case=case), self.assertRaises(ValueError):
                bench.flash_ecu(self.candidate)
        bench.backup_ecu(self.current)
        self.assertEqual(self.current.read_bytes(), self.original.read_bytes())

    def test_backend_isolation(self):
        bench = self.connect()
        with self.assertRaises(ValueError):
            bench.connect("COM1")
        bench.backup_ecu(self.original)
        with self.assertRaises(ValueError):
            BMWFlasher().flash_ecu(self.original)

    def test_timeout_releases_connection(self):
        bench = SimulatedFlasher(fault="timeout")
        with self.assertLogs("RFTX", level="ERROR"):
            self.assertFalse(bench.connect())
        self.assertFalse(bench.connected)
        self.assertIsNone(bench.port)
        self.assertIsNone(bench.isotp)

    def test_closed_and_disconnected_bench_rejects_file_operations(self):
        bench = self.connect()
        bench.port.close()
        for state in ("closed", "disconnected"):
            if state == "disconnected":
                bench.disconnect()
            with self.subTest(state=state):
                with self.assertRaises(ConnectionError):
                    bench.backup_ecu(self.original)
                with self.assertRaises(ConnectionError):
                    bench.flash_ecu(self.candidate)
                with self.assertRaises(ConnectionError):
                    bench.demo_image()
        self.assertFalse(self.original.exists())

    def test_short_read_preserves_existing_backup_and_removes_temporary(self):
        bench = self.connect(fault="short-read")
        self.original.write_bytes(b"previous")
        with self.assertRaises(RuntimeError):
            bench.backup_ecu(self.original)
        self.assertEqual(self.original.read_bytes(), b"previous")
        self.assertEqual(list(self.directory.iterdir()), [self.original])

    def test_failed_flash_preserves_previous_image(self):
        for fault in ("low-voltage", "verify"):
            with self.subTest(fault=fault):
                bench = self.connect(fault=fault)
                bench.backup_ecu(self.original)
                self.candidate.write_bytes(bench.demo_image())
                progress = []
                with self.assertRaises(RuntimeError):
                    bench.flash_ecu(self.candidate, progress.append)
                self.assertEqual(bool(progress), fault == "verify")
                self.assertNotIn(100, progress)
                bench.backup_ecu(self.current)
                self.assertEqual(self.current.read_bytes(), self.original.read_bytes())
