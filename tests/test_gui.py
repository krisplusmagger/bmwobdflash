"""Run actual Qt worker threads without a display, serial adapter or file dialogs."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from RFTX_FLASHER import BMWFlasher, SESSION_DEFAULT
from simulator import SimulatedFlasher

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    import PyQt6
except ModuleNotFoundError:
    PyQt6 = None
else:
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
    from PyQt6.QtTest import QTest
    from rftx_gui import RFTXMainWindow


@unittest.skipIf(PyQt6 is None, "Install PyQt6 to run the GUI tests")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("find_available_ports", "connect"):
            guard = self.enterContext(patch.object(BMWFlasher, name, side_effect=AssertionError(name)))
            self.addCleanup(guard.assert_not_called)
        self.window = RFTXMainWindow(SimulatedFlasher("MSD81"))
        self.window.tune_matcher.tunes_directory = self.temp / "tunes"
        self.window.show()
        self.addCleanup(self.window.close)

    def wait_until_idle(self):
        for _ in range(500):
            QTest.qWait(10)
            if self.window.thread is None:
                return
        self.fail("GUI operation timed out")

    def click(self, button):
        self.assertTrue(button.isEnabled())
        button.click()
        self.wait_until_idle()

    def test_session_badge_lifecycle_and_busy_lock(self):
        w = self.window
        self.assertFalse(w.session_button.isEnabled())
        self.click(w.connect_button)
        self.assertIn("not tested", w.session_badge.text())
        w.session_button.click()
        self.assertIn("Testing", w.session_badge.text())
        self.assertFalse(w.session_button.isEnabled())
        self.assertFalse(w.backup_button.isEnabled())
        self.wait_until_idle()
        self.assertEqual(w.session_badge.text(), "Session test passed")
        self.assertIn("Default session restored", w.status_label.text())
        self.assertIn("Write access was not tested", w.log_text.toPlainText())
        w.tabs.setCurrentIndex(1)
        self.assertTrue(w.session_badge.isVisible())
        self.click(w.reset_button)
        self.assertIn("not tested", w.session_badge.text())
        self.click(w.session_button)
        self.click(w.connect_button)
        self.assertFalse(w.session_button.isEnabled())
        self.assertIn("not tested", w.session_badge.text())

    def test_hardware_prompt_cancel_sends_no_request(self):
        client = Mock(spec=BMWFlasher())
        client.find_available_ports.return_value = ["test adapter"]
        client.port_name = "test adapter"
        client.connected = True
        client.protocol = "UDS"
        client.session_type = SESSION_DEFAULT
        client.security_level = 0
        window = RFTXMainWindow(client)
        self.addCleanup(window.close)
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No) as prompt:
            window.session_button.click()
            prompt.assert_called_once()
        client.test_programming_session.assert_not_called()
        self.assertIsNone(window.thread)
        self.assertIn("not tested", window.session_badge.text())

    def test_session_failure_replaces_previous_success(self):
        w = self.window
        w.port_combo.setCurrentText("SIM:MEVD17.2")
        self.click(w.connect_button)
        self.click(w.session_button)
        w.flasher.port.session_fault = "session-denied"
        self.click(w.session_button)
        self.assertEqual(w.session_badge.text(), "Session test failed")
        self.assertIn("rejected", w.status_label.text())
        self.assertTrue(w.session_button.isEnabled())
        w.flasher.port.session_fault = "session-timeout"
        self.click(w.session_button)
        self.assertEqual(w.session_badge.text(), "Session test failed")
        self.assertIn("No response", w.status_label.text())

    def test_unconfirmed_default_session_disconnects_and_clears_stale_data(self):
        w = self.window
        w.port_combo.setCurrentText("SIM:MEVD17.2")
        self.click(w.connect_button)
        port = w.flasher.port
        with patch.object(w.flasher.isotp, "send", side_effect=[b"\x50\x02", None]) as send:
            self.click(w.session_button)
            self.assertEqual(send.call_count, 2)
        self.assertFalse(port.is_open)
        self.assertFalse(w.flasher.connected)
        self.assertFalse(w.session_button.isEnabled())
        self.assertFalse(w.backup_button.isEnabled())
        self.assertEqual(w.ecu_info, {})
        self.assertIn("failed", w.session_badge.text())
        self.assertIn("Default session unconfirmed", w.status_label.text())
        self.click(w.connect_button)
        self.assertIn("not tested", w.session_badge.text())
        self.assertTrue(w.session_button.isEnabled())

    def test_virtual_connection_diagnostics_and_sampling(self):
        w = self.window
        self.assertFalse(w.port_monitor_timer.isActive())
        self.assertFalse(w.backup_button.isEnabled())
        self.click(w.connect_button)
        self.assertEqual(w.ecu_info_labels["Protocol"].text(), "KWP2000")
        self.assertIn("No matching", w.tune_list.toPlainText())
        self.assertFalse(w.port_combo.isEnabled())
        self.click(w.read_dtc_button)
        self.assertIn("P0301", w.dtc_list.toPlainText())
        self.click(w.clear_dtc_button)
        self.assertIn("No DTCs", w.dtc_list.toPlainText())
        w.tabs.setCurrentWidget(w.live_tab)
        self.click(w.live_button)
        self.assertEqual(w.live_labels["Engine speed"].text(), "1800 RPM")
        w.auto_live.setChecked(True)
        self.wait_until_idle()
        self.assertTrue(w.live_timer.isActive())
        self.assertEqual(w.live_labels["Engine speed"].text(), "1940 RPM")
        w.tabs.setCurrentIndex(0)
        self.assertFalse(w.live_timer.isActive())
        self.click(w.reset_button)
        self.click(w.connect_button)
        self.assertFalse(w.flasher.connected)
        self.assertFalse(w.live_button.isEnabled())
        self.assertEqual(w.ecu_info, {})
        self.assertFalse(w.dtc_list.toPlainText())

    def test_backup_write_restore_and_operation_lock(self):
        w = self.window
        self.click(w.connect_button)
        backup = self.temp / "backup.sim.bin"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(backup), "")):
            w.backup_button.click()
            self.assertFalse(w.connect_button.isEnabled())
            self.assertFalse(w.close())
            self.wait_until_idle()
        self.assertEqual(w.progress_bar.value(), 100)
        self.click(w.demo_button)
        self.click(w.flash_button)
        self.assertEqual(w.progress_bar.value(), 100)
        self.assertIn("verified", w.status_label.text())
        self.assertNotEqual(backup.read_bytes(), w.flasher.demo_image())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(backup), "")):
            self.click(w.select_file_button)
        self.click(w.flash_button)
        check = self.temp / "after.bin"
        w.flasher.backup_ecu(check)
        self.assertEqual(backup.read_bytes(), check.read_bytes())

    def test_failure_recovery_and_no_false_success(self):
        w = self.window
        w.fault_combo.setCurrentIndex(w.fault_combo.findData("timeout"))
        self.click(w.connect_button)
        self.assertFalse(w.flasher.connected)
        self.assertIn("No diagnostic response", w.status_label.text())
        w.fault_combo.setCurrentIndex(w.fault_combo.findData("verify"))
        self.click(w.connect_button)
        self.click(w.demo_button)
        self.click(w.flash_button)
        self.assertIn("verification failed", w.status_label.text())
        self.assertLess(w.progress_bar.value(), 100)
        with patch.object(w.flasher, "flash_ecu", return_value=False):
            self.click(w.flash_button)
        self.assertIn("Write failed", w.status_label.text())
        with patch.object(w.flasher.isotp, "send", return_value=None):
            self.click(w.read_dtc_button)
        self.assertIn("Failed to read DTCs", w.status_label.text())
        self.assertNotIn("No DTCs", w.dtc_list.toPlainText())
