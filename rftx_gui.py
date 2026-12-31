"""Qt front end shared by the serial client and the offline workbench."""
import logging
from pathlib import Path
import sys

from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QTabWidget, QVBoxLayout, QWidget,
)

from RFTX_FLASHER import BMWFlasher, SESSION_DEFAULT
from simulator import FAULTS, SimulatedFlasher
from tune_matcher import TuneMatcher

logger = logging.getLogger("RFTX.GUI")

STYLE = """
QMainWindow, QWidget { background: #101820; color: #e8eff5; font-size: 14px; }
QLabel { background: transparent; }
QLabel#brand { font-size: 23px; font-weight: bold; letter-spacing: 2px; }
QLabel#title { font-size: 21px; font-weight: bold; }
QLabel#subtle { color: #a6b7c8; }
QLabel#mode { background: #163f3e; color: #78f2d3; padding: 7px 13px; border-radius: 5px; font-weight: bold; }
QLabel#hardware { background: #4c391f; color: #ffce82; padding: 7px 13px; border-radius: 5px; font-weight: bold; }
QLabel#reading { font-size: 18px; background: #1b2b39; padding: 13px; border-radius: 5px; }
QTabWidget::pane { border: 1px solid #2c3e4c; border-radius: 8px; }
QTabBar::tab { padding: 13px 16px; color: #afbfcd; border-bottom: 3px solid transparent; }
QTabBar::tab:selected { color: #6de8cc; border-bottom: 3px solid #50d6b6; }
QTabBar::tab:hover { background: #1b2b39; }
QPushButton, QComboBox {
    background: #233746; border: 1px solid #415768; border-radius: 5px;
    padding: 9px 16px; min-height: 18px;
}
QComboBox { min-width: 115px; padding-right: 28px; }
QComboBox QAbstractItemView { background: #203343; selection-background-color: #38657a; }
QPushButton { font-weight: bold; }
QPushButton:hover, QComboBox:hover { border-color: #72e2cd; background: #2a4656; }
QPushButton#primary { color: #102630; background: #62e2c3; border-color: #62e2c3; }
QPushButton#primary:hover { background: #8cf4da; }
QPushButton:disabled, QPushButton#primary:disabled { background: #192630; border-color: #293845; color: #8598a7; }
QComboBox:disabled { color: #b4c3ce; }
QPlainTextEdit { border: 1px solid #334552; border-radius: 5px; padding: 12px; background: #162430; }
QProgressBar { border: 0; border-radius: 3px; background: #344756; }
QProgressBar::chunk { background: #62e2c3; border-radius: 3px; }
"""

PIDS = {0x0C: "Engine speed", 0x0D: "Vehicle speed", 0x0F: "Intake temperature",
        0x10: "Air flow", 0x11: "Throttle position", 0x0B: "Manifold pressure"}
FIELDS = {"VIN": "vin", "ECU ID": "ecu_id", "ECU Type": "ecu_type", "Protocol": "protocol",
          "Software Version": "sw_version", "Hardware Version": "hw_version",
          "Bootloader Mode": "in_bootloader"}
OPERATIONS = {
    "connect": "Connecting and reading ECU information",
    "disconnect": "Disconnecting",
    "session_test": "Testing programming session entry and return to default",
    "backup": "Saving backup",
    "flash": "Writing and verifying image",
    "read_dtcs": "Reading trouble codes",
    "clear_dtcs": "Clearing trouble codes",
    "reset": "Resetting ECU",
    "live": "Sampling live data",
}


class FlasherThread(QThread):
    """Run one operation. The GUI consumes the result only after QThread.finished."""

    progress = pyqtSignal(int)

    def __init__(self, flasher, operation, **kwargs):
        super().__init__()
        self.flasher = flasher
        self.operation = operation
        self.kwargs = kwargs
        self.data = {}
        self.error = ""
        self.last_progress = -1

    def _progress(self, value):
        value = int(value)
        if value != self.last_progress:
            self.last_progress = value
            self.progress.emit(value)

    def run(self):
        try:
            self._execute()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            if self.operation == "connect":
                self.flasher.disconnect()

    def _execute(self):
        client = self.flasher
        op = self.operation
        if op == "connect":
            if not client.connect(self.kwargs["port"]):
                raise ConnectionError("No diagnostic response. Check the selected port or fault.")
            info = client.read_ecu_info()
            if not info.get("ecu_id"):
                raise ConnectionError("No ECU identity received")
            self.data["info"] = dict(info, protocol=client.protocol)
            self.data["tunes"] = self.kwargs["matcher"].find_matching_tunes(
                info.get("vin", ""), info["ecu_id"], info.get("sw_version", "")
            )
        elif op == "disconnect":
            client.disconnect()
        elif op == "session_test":
            if not client.test_programming_session():
                raise RuntimeError("Programming session was not confirmed")
        elif op == "backup":
            self.data["path"] = client.backup_ecu(self.kwargs["backup_path"], self._progress)
        elif op == "flash":
            if not client.flash_ecu(self.kwargs["flash_file"], self._progress):
                raise RuntimeError("Write failed")
        elif op in ("read_dtcs", "clear_dtcs"):
            if op == "clear_dtcs" and not client.clear_dtcs():
                raise RuntimeError("Failed to clear trouble codes")
            self.data["dtcs"] = client.read_dtcs()
        elif op == "reset":
            if not client.reset_ecu():
                raise RuntimeError("Reset was not acknowledged")
        elif op == "live":
            self.data["live"] = client.read_live_data()
            if not self.data["live"]:
                raise RuntimeError("No live data received")
        else:
            raise ValueError(f"Unknown operation: {op}")


def label(text, style="subtle"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(style)
    return widget


def button(text, callback, *, primary=False):
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(callback)
    return widget


def text_area(placeholder):
    widget = QPlainTextEdit()
    widget.setReadOnly(True)
    widget.setPlaceholderText(placeholder)
    return widget


def row(layout, *widgets):
    line = QHBoxLayout()
    line.setSpacing(12)
    for widget in widgets:
        if widget is None:
            line.addStretch()
        else:
            line.addWidget(widget)
    layout.addLayout(line)


def readings(layout, names):
    grid = QGridLayout()
    grid.setHorizontalSpacing(24)
    grid.setVerticalSpacing(8)
    values = {}
    for index, name in enumerate(names):
        y, x = divmod(index, 2)
        grid.addWidget(label(name), y * 2, x)
        values[name] = label("—", "reading")
        values[name].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(values[name], y * 2 + 1, x)
        grid.setColumnStretch(x, 1)
    layout.addLayout(grid)
    return values


class RFTXMainWindow(QMainWindow):
    def __init__(self, flasher=None):
        super().__init__()
        self.flasher = flasher if flasher is not None else BMWFlasher()
        self.simulation = isinstance(self.flasher, SimulatedFlasher)
        self.tune_matcher = TuneMatcher(tunes_directory="tunes")
        self.thread = None
        self.selected_file = None
        self.ecu_info = {}
        self.last_available_ports = self.flasher.find_available_ports()
        self.init_ui()
        self.port_monitor_timer = QTimer(self)
        self.port_monitor_timer.timeout.connect(self.check_port_changes)
        if not self.simulation:
            self.port_monitor_timer.start(2000)
        self.live_timer = QTimer(self)
        self.live_timer.setInterval(1000)
        self.live_timer.timeout.connect(self.sample_live)
        self.auto_live.toggled.connect(self.toggle_live)
        self.tabs.currentChanged.connect(self.on_tab_changed)
        self.update_controls()

    def _tab(self, name, title, description=None, *, action=None):
        panel = QWidget()
        self.tabs.addTab(panel, name)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(16)
        if action is None:
            layout.addWidget(label(title, "title"))
        else:
            row(layout, label(title, "title"), None, action)
        if description:
            detail = label(description)
            detail.setWordWrap(True)
            layout.addWidget(detail)
        return layout

    def init_ui(self):
        sim = self.simulation
        mode = "OFFLINE SIMULATION" if sim else "SERIAL HARDWARE"
        self.setWindowTitle(f"RFTX TUNING  ·  {mode}")
        self.resize(980, 740)
        self.setStyleSheet(STYLE)
        center = QWidget()
        self.setCentralWidget(center)
        layout = QVBoxLayout(center)
        layout.setContentsMargins(24, 21, 24, 18)
        layout.setSpacing(12)
        self.connection_label = label("Disconnected")
        self.session_badge = label("")
        self.session_badge.setAccessibleName("Programming session test result")
        self.set_session_result("idle")
        row(layout, label("RFTX", "brand"), label("ECU Workbench"), None,
            self.session_badge, self.connection_label, label(mode, "mode" if sim else "hardware"))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self.session_button = button("Test programming session", self.on_session_test_clicked)
        self.session_button.setToolTip(
            "Request a programming session, then return to the default session. "
            "Write authorization is not tested."
        )
        home = self._tab("Home", "Virtual ECU" if sim else "ECU connection",
                         "Each connection starts a fresh in-memory ECU. No serial ports are accessed."
                         if sim else "Select an adapter. Available ports refresh every two seconds.",
                         action=self.session_button)
        self.port_combo = QComboBox()
        self.port_combo.addItems(self.last_available_ports)
        if self.flasher.port_name:
            self.port_combo.setCurrentText(self.flasher.port_name)
        self.connect_button = button("Connect", self.on_connect_clicked, primary=True)
        if sim:
            self.fault_combo = QComboBox()
            for key, description in FAULTS.items():
                self.fault_combo.addItem(description, key)
            self.fault_combo.setCurrentIndex(self.fault_combo.findData(self.flasher.fault))
            row(home, label("Profile"), self.port_combo, label("Scenario"), self.fault_combo,
                None, self.connect_button)
        else:
            row(home, label("COM port"), self.port_combo, None, self.connect_button)
        home.addSpacing(4)
        self.ecu_info_labels = readings(home, [*FIELDS, "Voltage"] if sim else FIELDS)
        home.addStretch()

        flash = self._tab("Flash", "Simulate write / restore" if sim else "Flash ECU",
                          "Use a demo image or a backup from this profile. A failed write rolls back in memory."
                          if sim else "Matching suggestions are based on metadata and filenames only.")
        self.select_file_button = button("Select .bin file", self.on_select_file_clicked)
        self.flash_button = button("Write && verify" if sim else "Flash ECU", self.on_flash_clicked, primary=True)
        if sim:
            self.demo_button = button("Use demo image", self.on_demo_clicked)
            row(flash, self.demo_button, self.select_file_button, None, self.flash_button)
        else:
            row(flash, self.select_file_button, None, self.flash_button)
        self.selected_file_label = label("No file selected")
        self.selected_file_label.setWordWrap(True)
        flash.addWidget(self.selected_file_label)
        flash.addWidget(label("Local tune matches  ·  suggestions only"))
        self.tune_list = text_area("Connect to scan local tune packages.")
        flash.addWidget(self.tune_list)

        dtc = self._tab("DTC", "Diagnostic trouble codes")
        self.read_dtc_button = button("Read DTCs", self.on_read_dtc_clicked, primary=True)
        self.clear_dtc_button = button("Clear DTCs", self.on_clear_dtc_clicked)
        row(dtc, self.read_dtc_button, self.clear_dtc_button, None)
        self.dtc_list = text_area("Read DTCs to view codes and status bits.")
        dtc.addWidget(self.dtc_list)

        live = self._tab("Live data", "Live measurements")
        self.live_tab = live.parentWidget()
        self.live_button = button("Read sample", self.sample_live, primary=True)
        self.auto_live = QCheckBox("Refresh every second")
        row(live, self.live_button, self.auto_live, None)
        self.live_labels = readings(live, PIDS.values())
        live.addStretch()

        settings = self._tab("Backup && reset", "Save a backup",
                             "The full simulated image can be restored from the Flash tab."
                             if sim else "Choose a destination for the complete ECU image.")
        self.backup_button = button("Backup ECU", self.on_backup_clicked, primary=True)
        row(settings, self.backup_button, None)
        settings.addSpacing(20)
        settings.addWidget(label("Reset ECU", "title"))
        if sim:
            settings.addWidget(label("Restarts the live data sequence. Memory and cleared codes are retained."))
        self.reset_button = button("Reset ECU", self.on_reset_clicked)
        row(settings, self.reset_button, None)
        settings.addStretch()

        logs = self._tab("Logs", "Session log")
        self.log_text = text_area("Operations and results will appear here.")
        self.log_text.setMaximumBlockCount(500)
        logs.addWidget(self.log_text)
        help_tab = self._tab("Help", "RFTX TUNING  ·  v0.0.2")
        guide = text_area("")
        guide.setPlainText(
            ("OFFLINE SIMULATION\n\n"
             "1. Choose a profile and scenario on Home, then connect.\n"
             "2. Read and clear trouble codes on DTC. Sample the six live readings on Live data.\n"
             "3. Save a backup before using a demo image on Flash.\n"
             "4. Select the saved backup to restore the original virtual image.\n\n"
             "Disconnect to discard the session and switch profiles or faults.\n"
             "The simulator only accepts full, tagged RFTX images for the selected profile.\n"
             "Results do not establish vehicle compatibility." if sim else
             "SERIAL HARDWARE\n\n"
             "Use Home to select the serial adapter and connect.\n"
             "The DTC and Live data tabs provide diagnostic readings.\n"
             "Backup & reset contains image backup and device reset.\n"
             "Treat local tune matches as suggestions only. Hardware compatibility is unverified.\n\n"
             "For offline testing, launch with --simulate.") +
            "\n\nProgramming session test\n"
            "After connecting, choose Test programming session on Home. A pass confirms entry "
            "and a return to the default session. The test does not request write access or modify memory."
            "\n\nAbout RFTX TUNING\nBMW ECU diagnostics and tuning tools\nrftxtuning@gmail.com"
        )
        help_tab.addWidget(guide)

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)
        self.status_label = label("Choose a profile and connect." if sim else "Waiting for a serial connection.")
        self.status_label.setWordWrap(True)
        self.percent_label = label("")
        footer = QHBoxLayout()
        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.percent_label)
        layout.addLayout(footer)

    def check_port_changes(self):
        if self.thread or self.simulation:
            return
        ports = self.flasher.find_available_ports()
        if set(ports) == set(self.last_available_ports):
            return
        selected = self.port_combo.currentText()
        self.last_available_ports = ports
        self.port_combo.clear()
        self.port_combo.addItems(ports)
        if selected in ports:
            self.port_combo.setCurrentText(selected)
        elif self.flasher.connected:
            self.start_operation("disconnect")
        self.show_status(f"Available ports: {', '.join(ports) or 'none'}")
        self.update_controls()

    def show_status(self, message, error=False):
        self.status_label.setText(message)
        self.status_label.setStyleSheet("color: #ff9188;" if error else "color: #b6cfdb;")
        self.log_text.appendPlainText(("Error · " if error else "") + message)
        logger.log(logging.ERROR if error else logging.INFO, "%s", message)

    def set_session_result(self, state, detail=""):
        text, foreground, background = {
            "idle": ("Session not tested", "#afbfcd", "#233746"),
            "running": ("Testing session…", "#ffce82", "#4c391f"),
            "passed": ("Session test passed", "#78f2d3", "#163f3e"),
            "failed": ("Session test failed", "#ffaca6", "#50292d"),
        }[state]
        self.session_badge.setText(text)
        self.session_badge.setToolTip(detail)
        self.session_badge.setStyleSheet(
            f"color: {foreground}; background: {background}; "
            "padding: 7px 12px; border-radius: 5px; font-weight: bold;"
        )

    def update_controls(self):
        idle = self.thread is None
        connected = self.flasher.connected
        ready = idle and connected
        self.connect_button.setText("Disconnect" if connected else "Connect")
        self.connect_button.setEnabled(idle and (connected or bool(self.port_combo.currentText())))
        self.session_button.setEnabled(
            ready and self.flasher.session_type == SESSION_DEFAULT and not self.flasher.security_level
        )
        self.port_combo.setEnabled(idle and not connected)
        if self.simulation:
            self.fault_combo.setEnabled(idle and not connected)
            self.demo_button.setEnabled(ready)
        for widget in (self.reset_button, self.read_dtc_button, self.clear_dtc_button, self.live_button):
            widget.setEnabled(ready)
        self.auto_live.setEnabled(connected and (idle or self.thread.operation == "live"))
        image_ready = ready and bool(self.flasher.ecu_memory_map)
        self.backup_button.setEnabled(image_ready)
        self.select_file_button.setEnabled(image_ready)
        self.flash_button.setEnabled(image_ready and bool(self.selected_file))
        self.connection_label.setText(f"{self.flasher.port_name}  ·  {self.flasher.protocol}"
                                      if connected else "Disconnected")

    def start_operation(self, operation, **kwargs):
        if self.thread or (operation != "connect" and not self.flasher.connected):
            return
        if operation != "live":
            self.auto_live.setChecked(False)
        if operation == "session_test":
            self.set_session_result("running")
        elif operation in ("connect", "disconnect", "reset"):
            self.set_session_result("idle")
        self.thread = FlasherThread(self.flasher, operation, **kwargs)
        self.thread.finished.connect(self.on_operation_finished)
        if operation in ("backup", "flash"):
            self.set_progress(0)
            self.thread.progress.connect(self.set_progress)
        if not self.auto_live.isChecked():
            self.show_status(OPERATIONS[operation] + "…")
        self.update_controls()
        self.thread.start()

    def set_progress(self, percent):
        self.progress_bar.setValue(percent)
        self.percent_label.setText(f"{percent}%")

    def clear_connection_data(self):
        self.ecu_info = {}
        self.selected_file = None
        self.selected_file_label.setText("No file selected")
        self.tune_list.clear()
        self.dtc_list.clear()
        self.progress_bar.setValue(0)
        self.percent_label.clear()
        for field in [*self.ecu_info_labels.values(), *self.live_labels.values()]:
            field.setText("—")

    def on_operation_finished(self):
        worker = self.thread
        self.thread = None
        worker.deleteLater()
        op, data = worker.operation, worker.data
        if worker.error:
            self.auto_live.setChecked(False)
            if not self.flasher.connected:
                self.clear_connection_data()
            if op == "session_test":
                self.set_session_result("failed", worker.error)
            if op in ("read_dtcs", "clear_dtcs"):
                self.dtc_list.clear()
            if op == "live":
                for field in self.live_labels.values():
                    field.setText("—")
            self.show_status(worker.error, error=True)
        elif op == "connect":
            self.ecu_info = data["info"]
            for name, key in FIELDS.items():
                value = self.ecu_info.get(key, "Unknown")
                if isinstance(value, bool):
                    value = "Yes" if value else "No"
                self.ecu_info_labels[name].setText(str(value))
            if self.simulation:
                self.ecu_info_labels["Voltage"].setText(f"{self.flasher.battery_voltage:.1f} V")
            self.tune_list.setPlainText("\n".join(
                f"{t['tune_type']} ({t['match_confidence']}%)  ·  {t['full_path']}" for t in data["tunes"]
            ) or "No matching tunes found.")
            self.show_status(f"Connected to {self.ecu_info['ecu_id']} via {self.flasher.protocol}.")
        elif op == "disconnect":
            self.clear_connection_data()
            self.show_status("Disconnected.")
        elif op == "session_test":
            message = "Programming session accepted. Default session restored. Write access was not tested."
            self.set_session_result("passed", message)
            self.show_status(message)
        elif op in ("read_dtcs", "clear_dtcs"):
            codes = data["dtcs"]
            self.dtc_list.setPlainText("\n".join(
                f"{c['text']}    ·    Status  {c['status']:08b}" for c in codes
            ) or "No DTCs found.")
            self.show_status(f"{len(codes)} trouble code(s) reported.")
        elif op == "live":
            for pid, name in PIDS.items():
                item = data["live"].get(pid)
                reading = "—"
                if item:
                    value = item["value"]
                    text = f"{value:g}" if isinstance(value, (int, float)) else str(value)
                    reading = f"{text} {item['unit']}"
                self.live_labels[name].setText(reading)
            if not self.auto_live.isChecked():
                self.show_status("Live data updated.")
        elif op == "backup":
            self.show_status(f"Backup saved to {data['path']}")
        elif op == "flash":
            self.show_status("Image written and verified.")
        elif op == "reset":
            self.show_status("Reset acknowledged.")
        self.update_controls()

    def on_connect_clicked(self):
        if self.flasher.connected:
            self.start_operation("disconnect")
        else:
            if self.simulation:
                self.flasher.fault = self.fault_combo.currentData()
            self.start_operation("connect", port=self.port_combo.currentText(), matcher=self.tune_matcher)

    def on_session_test_clicked(self):
        if not self.session_button.isEnabled():
            return
        if not self.simulation and QMessageBox.warning(
            self, "Test programming session",
            "This changes the connected ECU’s diagnostic session and can interrupt normal operation. "
            "The test will request a return to the default session. No write access is requested. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.start_operation("session_test")

    def select_file(self, path):
        self.selected_file = None
        self.selected_file_label.setText("No file selected")
        try:
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError("Invalid or empty image")
            self.selected_file = str(path)
            self.selected_file_label.setText(f"Selected  ·  {path.name}")
        except (ValueError, OSError) as exc:
            self.show_status(str(exc), error=True)
        self.update_controls()

    def on_demo_clicked(self):
        path = Path(self.tune_matcher.temp_dir) / f"{self.flasher.ecu_type}-demo.sim.bin"
        try:
            path.write_bytes(self.flasher.demo_image())
        except OSError as exc:
            self.show_status(str(exc), error=True)
            return
        self.select_file(path)

    def on_select_file_clicked(self):
        file_name, _ = QFileDialog.getOpenFileName(self, "Select image", "", "Binary files (*.bin)")
        if file_name:
            self.select_file(Path(file_name))

    def on_flash_clicked(self):
        if not self.selected_file:
            return
        if not self.simulation and QMessageBox.warning(
            self, "Battery warning",
            "Ensure power is stable. Power loss during flashing can damage the ECU. Proceed?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
        ) != QMessageBox.StandardButton.Yes:
            return
        self.start_operation("flash", flash_file=self.selected_file)

    def on_backup_clicked(self):
        default = f"{self.flasher.ecu_type}-backup.sim.bin" if self.simulation else ""
        name, _ = QFileDialog.getSaveFileName(self, "Save backup", default, "Binary files (*.bin)")
        if name:
            self.start_operation("backup", backup_path=name)

    def on_read_dtc_clicked(self):
        self.start_operation("read_dtcs")

    def on_clear_dtc_clicked(self):
        self.start_operation("clear_dtcs")

    def on_reset_clicked(self):
        self.start_operation("reset")

    def sample_live(self):
        self.start_operation("live")

    def toggle_live(self, enabled):
        if enabled:
            self.live_timer.start()
            self.show_status("Refreshing live data every second.")
            self.sample_live()
        else:
            self.live_timer.stop()
            self.show_status("Live refresh paused.")

    def on_tab_changed(self, _):
        if self.tabs.currentWidget() is not self.live_tab:
            self.auto_live.setChecked(False)

    def closeEvent(self, event):
        self.auto_live.setChecked(False)
        if self.thread:
            self.show_status("Wait for the current operation to finish before closing.")
            event.ignore()
            return
        self.port_monitor_timer.stop()
        self.flasher.disconnect()
        self.tune_matcher.cleanup()
        event.accept()


if __name__ == "__main__":
    from main import main
    sys.exit(main())
