import unittest

from RFTX_FLASHER import BMWFlasher, ISOTPHandler
from sim_port import SimulatedPort


IDENTITY = {
    "vin": "SIM00000000000001",
    "ecu_id": "SIM-MSD81",
    "sw_version": "SW-SIM-01",
    "hw_version": "HW-02",
}


class SimulatedPortTests(unittest.TestCase):
    def test_both_protocols_through_existing_diagnostic_client(self):
        for protocol in ("UDS", "KWP2000"):
            with self.subTest(protocol=protocol):
                port = SimulatedPort(protocol, IDENTITY)
                self.addCleanup(port.close)
                client = BMWFlasher()
                client.port = port
                client.isotp = ISOTPHandler(port)
                client.connected = client._initialize_communication()
                self.assertTrue(client.connected)
                self.assertEqual(client.protocol, protocol)
                if protocol == "KWP2000":
                    self.assertEqual(port.requests[-1], b"\x10\x81")
                info = client.read_ecu_info()
                self.assertFalse(info["in_bootloader"])
                self.assertEqual({key: info[key] for key in IDENTITY}, IDENTITY)
                codes = client.read_dtcs()
                self.assertEqual([(x["code"], x["status"]) for x in codes],
                                 [(0x0301, 8), (0x0171, 4)])
                self.assertEqual([x["text"] for x in codes], ["P0301", "P0171"])
                self.assertTrue(client.clear_dtcs())
                self.assertEqual(client.read_dtcs(), [])

                live = client.read_live_data()
                self.assertEqual({k: v["value"] for k, v in live.items()}, {
                    0x0C: 1800, 0x0D: 42, 0x0F: 25, 0x10: 12.5, 0x11: 20, 0x0B: 65,
                })
                self.assertNotEqual(client.read_live_data([0x0C])[0x0C], live[0x0C])
                self.assertEqual(client.read_live_data([0xFE]), {})
                self.assertEqual(client.isotp.send(b"\x11\x01"), b"\x51\x01")
                self.assertEqual(client.read_live_data(), live)
                self.assertEqual(client.read_dtcs(), [])
                self.assertEqual(port.timeout, 1.0)

    def test_multiframe_reply_waits_for_flow_control(self):
        port = SimulatedPort("UDS", IDENTITY)
        client = ISOTPHandler(port)
        client._send_can_frame(client.tx_id, b"\x03\x22\xf1\x90")
        first = client._receive_can_frame(client.rx_id)
        self.assertEqual(first[:5], b"\x10\x14\x62\xf1\x90")
        self.assertEqual(port.read(1), b"")
        client._send_can_frame(client.tx_id, b"\x30\x00\x00")
        second = client._receive_can_frame(client.rx_id)
        third = client._receive_can_frame(client.rx_id)
        self.assertEqual((second[0], third[0]), (0x21, 0x22))
        self.assertEqual(first[5:] + second[1:] + third[1:], IDENTITY["vin"].encode())
        self.assertEqual(port.requests, [b"\x22\xf1\x90"])

    def test_large_identity_wraps_sequence_and_preserves_length(self):
        identity = dict(IDENTITY, sw_version="XYZ" * 100)
        port = SimulatedPort("KWP2000", identity)
        self.assertEqual(ISOTPHandler(port).send(b"\x1a\x94"),
                         b"\x5a\x94" + identity["sw_version"].encode())
        self.assertEqual(port.read(1), b"")

    def test_unsupported_services_malformed_frames_and_closed_port(self):
        with self.assertRaises(ValueError):
            SimulatedPort("unknown", IDENTITY)
        port = SimulatedPort("UDS", IDENTITY)
        client = ISOTPHandler(port)
        self.assertEqual(client.send(b"\xff"), b"\x7f\xff\x11")
        self.assertEqual(client.send(b"\x22\xf4\xfe"), b"\x7f\x22\x31")
        for malformed in (b"", b"\x00\x00\x06\xf1\x08\x01", b"\x00\x00\x06\xf1\x01\x07"):
            with self.assertRaises(ValueError):
                port.write(malformed)
        port.close()
        self.assertFalse(port.is_open)
        with self.assertRaises(ConnectionError):
            port.read(1)
        with self.assertRaises(ConnectionError):
            client.send(b"\x3e\x00")

    def test_unknown_identity_never_selects_a_default_memory_map(self):
        for ecu_id in ("SIM-OTHER", "SIM-MG1-MD1"):
            with self.subTest(ecu_id=ecu_id):
                client = BMWFlasher()
                client.port = SimulatedPort("UDS", dict(IDENTITY, ecu_id=ecu_id))
                client.isotp = ISOTPHandler(client.port)
                client.connected = client._initialize_communication()
                self.assertEqual(client.read_ecu_info()["ecu_type"], "UNKNOWN")
                self.assertIsNone(client.ecu_memory_map)
                with self.assertRaisesRegex(RuntimeError, "memory map"):
                    client.backup_ecu()
                client.disconnect()
                self.assertIsNone(client.ecu_id)

    def test_incomplete_dtc_reply_is_not_an_empty_list(self):
        client = BMWFlasher()
        client.port = SimulatedPort("UDS", IDENTITY)
        client.isotp = ISOTPHandler(client.port)
        client.connected = client._initialize_communication()
        client.port._diagnose = lambda request: b"\x59\x02\xff\x01"
        with self.assertRaisesRegex(RuntimeError, "DTC"):
            client.read_dtcs()
        client.disconnect()
