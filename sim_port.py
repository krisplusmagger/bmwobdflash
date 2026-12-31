"""In-memory diagnostic peer for the CAN envelope used by ISOTPHandler."""

import struct


_HEADER = struct.Struct(">IB")
_REQUEST_ID = 0x6F1
_RESPONSE_ID = 0x6F9
_IDENTIFIERS = {
    "UDS": {0x90: "vin", 0x8A: "ecu_id", 0x89: "sw_version", 0x91: "hw_version"},
    "KWP2000": {0x90: "vin", 0x92: "ecu_id", 0x94: "sw_version", 0x93: "hw_version"},
}
_LIVE_DATA = {
    0x0D: bytes([42]),                   # km/h
    0x0F: bytes([25 + 40]),              # intake air, °C + 40
    0x10: (1250).to_bytes(2, "big"),     # 12.5 g/s
    0x11: bytes([51]),                   # 20% throttle
    0x0B: bytes([65]),                   # kPa
}


class SimulatedPort:
    """Accept single-frame requests and queue single- or multi-frame replies.

    Reads are immediate. An empty queue models a timeout without sleeping.
    """

    def __init__(self, protocol: str, identity: dict, *, silent=False, session_fault=None):
        if protocol not in _IDENTIFIERS:
            raise ValueError(f"Unknown simulation protocol {protocol!r}")
        self.protocol = protocol
        self.silent = silent
        self.session_fault = session_fault
        self.in_programming_session = False
        self._session_started = False
        self.is_open = True
        self.timeout = 1.0
        self.requests: list[bytes] = []
        self._rx = bytearray()
        self._pending = b""
        self._sample = 0
        self._identifiers = {
            code: identity[key].encode("ascii")
            for code, key in _IDENTIFIERS[protocol].items()
        }
        # Exercise both layouts accepted by BMWFlasher.read_dtcs().
        self._dtcs = (bytes.fromhex("00 03 01 08 00 01 71 04") if protocol == "UDS"
                      else bytes.fromhex("08 03 01 04 01 71"))

    def close(self):
        self.is_open = False
        self._rx.clear()
        self._pending = b""

    def _check_open(self):
        if not self.is_open:
            raise ConnectionError("Simulation port is closed")

    def flush(self):
        self._check_open()

    def read(self, n: int) -> bytes:
        self._check_open()
        if n < 0:
            raise ValueError("Negative read size")
        data = bytes(self._rx[:n])
        del self._rx[:n]
        return data

    def write(self, frame: bytes) -> int:
        self._check_open()
        if len(frame) < _HEADER.size:
            raise ValueError("Missing CAN header")
        address, length = _HEADER.unpack_from(frame)
        data = frame[_HEADER.size:]
        if address != _REQUEST_ID or not 1 <= length <= 8 or len(data) != length:
            raise ValueError("Invalid simulated CAN request")

        if data[:3] == b"\x30\x00\x00" and self._pending:
            # The client requests all remaining frames in a single block.
            for seq, start in enumerate(range(0, len(self._pending), 7), 1):
                self._queue(bytes([0x20 | (seq & 15)]) + self._pending[start:start + 7])
            self._pending = b""
        elif 1 <= data[0] < length:
            request = bytes(data[1:1 + data[0]])
            self.requests.append(request)
            del self.requests[:-256]
            if not self.silent:
                reply = self._diagnose(request)
                if reply is not None:
                    self._reply(reply)
        else:
            raise ValueError("Invalid or unsupported simulated ISO-TP frame")
        return len(frame)

    def _queue(self, data: bytes):
        self._rx.extend(_HEADER.pack(_RESPONSE_ID, 8) + data.ljust(8, b"\0"))

    def _reply(self, payload: bytes):
        self._pending = b""
        size = len(payload)
        if size <= 7:
            self._queue(bytes([size]) + payload)
        elif size <= 0xFFF:
            self._queue((0x1000 | size).to_bytes(2, "big") + payload[:6])
            self._pending = payload[6:]
        else:
            raise ValueError("Simulated response exceeds ISO-TP frame limit")

    def _diagnose(self, request: bytes) -> bytes | None:
        uds = self.protocol == "UDS"
        service = request[0]
        positive = bytes([service | 0x40]) + request[1:]
        # Both probes use the same tester-present message. Require the
        # protocol-specific session probe for KWP to exercise fallback.
        if request == (b"\x10\x01" if uds else b"\x10\x81"):
            self._session_started = True
            self.in_programming_session = False
            return positive
        if request == (b"\x10\x02" if uds else b"\x10\x85"):
            if self.session_fault == "session-denied":
                return b"\x7f\x10\x22"
            self.in_programming_session = True
            if self.session_fault == "session-timeout":
                return None  # Session changed, but the acknowledgement was lost.
            return positive
        if (uds or self._session_started) and request == b"\x3e\x00":
            return positive
        if request == b"\x11\x01":
            self._sample = 0
            self.in_programming_session = False
            return positive
        if request == b"\x14\xff\xff\xff":
            self._dtcs = b""
            return b"\x54"
        if uds and request == b"\x19\x02\xff":
            return b"\x59\x02\xff" + self._dtcs
        if not uds and request == b"\x18\x00":
            return b"\x58\x00" + self._dtcs
        if not uds and request == b"\x21\x01":
            return positive + b"\x00"  # normal operating mode

        identifier = request[-1]
        if request[:-1] == (b"\x22\xf1" if uds else b"\x1a"):
            value = self._identifiers.get(identifier)
        elif request[:-1] == (b"\x22\xf4" if uds else b"\x21"):
            if identifier == 0x0C:
                rpm = (1800, 1940, 2110, 2020)[self._sample % 4]
                self._sample += 1
                value = (4 * rpm).to_bytes(2, "big")
            else:
                value = _LIVE_DATA.get(identifier)
        else:
            return bytes([0x7F, service, 0x11])
        if value is None:
            return bytes([0x7F, service, 0x31])
        return positive + value
