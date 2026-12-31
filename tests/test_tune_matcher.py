import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from tune_matcher import TuneMatcher


class TuneMatcherTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name) / "tunes"
        self.matcher = TuneMatcher(self.directory)
        self.addCleanup(self.matcher.cleanup)

    def package(self, name, members, manifest=None):
        self.directory.mkdir(exist_ok=True)
        with ZipFile(self.directory / name, "w") as archive:
            for member in members:
                archive.writestr(member, b"SIM")
            if manifest is not None:
                archive.writestr("tune_info.json", manifest)

    def matches(self):
        return self.matcher.find_matching_tunes("SIM123", "MSD80-N54", "SW42")

    def test_missing_optional_directory(self):
        self.assertEqual(self.matches(), [])
        self.assertFalse(self.directory.exists())

    def test_filename_match_needs_a_known_identifier(self):
        self.package("local.ZIP", ["unknown.bin", "tune.bin", "MSD80/Stage 1.BIN", "SW42.bin"])
        for missing in ("", "  ", None, "Unknown"):
            with self.subTest(missing=missing):
                self.assertEqual(self.matcher.find_matching_tunes("", missing, missing), [])
        matches = self.matches()
        self.assertEqual([(m["bin_file"], m["match_confidence"]) for m in matches],
                         [("SW42.bin", 85), ("Stage 1.BIN", 80)])
        self.assertEqual(Path(matches[0]["full_path"]).read_bytes(), b"SIM")

    def test_manifest_scopes_and_conflicts_override_filename_hints(self):
        info = {"tunes": [
            {"ecu_id": "MSD80-N54", "bin_files": ["test.bin"], "paths": ["one"]},
            {"ecu_id": "MSD80-N54", "sw_version": "SW09", "bin_files": ["MSD80.bin"]},
            {"vin_pattern": "^SIM", "bin_files": ["two/vin.bin"]},
        ]}
        self.package("scoped.zip", ["one/test.bin", "two/test.bin", "one/unrelated.bin",
                                    "MSD80.bin", "two/vin.bin"], json.dumps(info))
        self.assertEqual([(m["relative_path"], m["bin_file"], m["match_confidence"])
                          for m in self.matches()], [("one", "test.bin", 100), ("two", "vin.bin", 90)])

    def test_rescan_reloads_replaced_archive(self):
        self.package("local.zip", ["MSD80.bin"])
        self.assertEqual(len(self.matches()), 1)
        self.package("local.zip", ["unrelated.bin"])
        self.assertEqual(self.matches(), [])

    def test_bad_packages_and_invalid_definitions_do_not_stop_scan(self):
        self.package("invalid.zip", ["MSD80.bin"], b"{")
        self.package("shape.zip", ["SW42.bin"], '{"tunes": null}')
        (self.directory / "corrupt.zip").write_bytes(b"invalid")
        info = {"tunes": [None, {"vin_pattern": "["}, {"ecu_type": "MSD80", "paths": None},
                          {"engine_code": "N54", "bin_files": ["valid.bin"]}]}
        self.package("valid.zip", ["valid.bin", "other.bin"], json.dumps(info))
        with self.assertLogs("RFTX.TuneMatcher", level="WARNING"):
            self.assertEqual([m["bin_file"] for m in self.matches()], ["valid.bin"])
