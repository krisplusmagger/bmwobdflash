"""Offline RFTX bench. Only diagnostic requests use the virtual CAN link.

Flash operations exercise the application's file, sector and verification
logic against a private bytearray. There is no hardware transport fallback.
"""
from pathlib import Path

from RFTX_FLASHER import BMWFlasher, ECU_MEMORY_MAPS, ISOTPHandler, SIM_IMAGE_MAGIC
from sim_port import SimulatedPort

DEFAULT_ECU = "MEVD17.2"
PROFILES = tuple(ECU_MEMORY_MAPS)
FAULTS = {
    "none": "Normal",
    "timeout": "No diagnostic response",
    "session-denied": "Session rejected",
    "session-timeout": "Session reply lost",
    "low-voltage": "Low voltage · write blocked",
    "short-read": "Incomplete memory read",
    "verify": "Read-back mismatch",
}


class SimulatedFlasher(BMWFlasher):
    """A fresh, deterministic virtual ECU is created on every connection."""

    def __init__(self, ecu=DEFAULT_ECU, fault="none"):
        if ecu not in PROFILES or fault not in FAULTS:
            raise ValueError("Unknown simulation profile or fault")
        super().__init__(f"SIM:{ecu}")
        self.fault = fault
        self._memory = bytearray()

    def find_available_ports(self):
        return [f"SIM:{name}" for name in PROFILES]

    def connect(self, port_name=None):
        port_name = port_name or self.port_name
        if port_name not in self.find_available_ports() or self.fault not in FAULTS:
            raise ValueError("Offline mode accepts only simulated ECUs and known faults")
        if self.connected:
            self.disconnect()
        self.port_name = port_name
        profile = port_name.removeprefix("SIM:")
        layout = ECU_MEMORY_MAPS[profile]
        identity = {
            "vin": f"SIM{PROFILES.index(profile) + 1:014d}",
            "ecu_id": f"SIM-{profile}",
            "sw_version": "SIM-SW-01",
            "hw_version": "SIM-HW-01",
        }
        self.port = SimulatedPort(layout["protocol"], identity, silent=self.fault == "timeout",
                                  session_fault=self.fault)
        self.isotp = ISOTPHandler(self.port)
        if not self._initialize_communication():
            self.disconnect()
            return False

        self.connected = True
        self.ecu_type = profile
        self.ecu_memory_map = layout
        self.battery_voltage = 10.5 if self.fault == "low-voltage" else 13.5
        self._memory = bytearray(range(256)) * (layout["flash_size"] // 256)
        self._header = SIM_IMAGE_MAGIC + profile.encode("ascii") + b"\0"
        self._memory[:len(self._header)] = self._header
        return True

    def disconnect(self, *, restore_session=True):
        super().disconnect(restore_session=restore_session)
        self._memory = bytearray()

    def _require_connection(self):
        if not self.connected or not self.port.is_open:
            raise ConnectionError("Connect to a simulated ECU first")

    def _region(self, address, size, *, writable=False):
        layout = self.ecu_memory_map
        start = address - layout["flash_start"]
        if size <= 0 or start < 0 or start + size > len(self._memory):
            raise ValueError("Simulated memory access out of bounds")
        if writable and not any(
            not sector["protected"] and sector["start"] <= address
            and address + size <= sector["start"] + sector["size"]
            for sector in layout["sectors"]
        ):
            raise ValueError("Cannot change a protected sector")
        return slice(start, start + size)

    def _read_memory(self, address, size):
        block = self._memory[self._region(address, size)]
        return block[:-1] if self.fault == "short-read" else block

    def _erase_memory_sector(self, address, size):
        self._memory[self._region(address, size, writable=True)] = b"\xff" * size
        return True

    def _write_memory(self, address, data):
        region = self._region(address, len(data), writable=True)
        self._memory[region] = data
        if self.fault == "verify":
            self._memory[region.start] ^= 1
        return True

    def backup_ecu(self, backup_path=None, progress_callback=None):
        self._require_connection()
        return self._backup_image(backup_path or f"{self.ecu_type}.sim.bin", progress_callback)

    def demo_image(self):
        """Produce a synthetic test input that differs only in writable areas."""
        self._require_connection()
        demo = self._memory.copy()
        for sector in self.ecu_memory_map["sectors"]:
            if not sector["protected"]:
                region = self._region(sector["start"], sector["size"], writable=True)
                demo[region] = b"\xa5" * sector["size"]
        return bytes(demo)

    def flash_ecu(self, flash_file, progress_callback=None):
        self._require_connection()
        if self.battery_voltage < 12:
            raise RuntimeError("Simulated low voltage, write blocked")
        with Path(flash_file).open("rb") as source:
            data = source.read(len(self._memory) + 1)
        if len(data) != len(self._memory) or not data.startswith(self._header):
            raise ValueError(f"Expected a full RFTX simulation image for {self.ecu_type}")
        for sector in self.ecu_memory_map["sectors"]:
            if sector["protected"]:
                region = self._region(sector["start"], sector["size"])
                if data[region] != self._memory[region]:
                    raise ValueError("Image changes a protected sector")

        # Transactional rollback is a simulation feature only.
        previous = self._memory.copy()
        try:
            return self._flash_image(data, progress_callback)
        except Exception:
            self._memory = previous
            raise
