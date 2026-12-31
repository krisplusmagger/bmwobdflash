"""RFTX desktop launcher and headless simulation checks."""
import argparse
import json
import logging
from pathlib import Path
import sys
import tempfile

from simulator import DEFAULT_ECU, FAULTS, PROFILES, SimulatedFlasher


def run_scenario(ecu, fault, folder):
    """Run the same in-process session from identification through restore."""
    client = SimulatedFlasher(ecu, fault)
    backup = folder / f"{ecu}-backup.sim.bin"
    demo = folder / f"{ecu}-demo.sim.bin"
    check = folder / f"{ecu}-readback.sim.bin"
    try:
        if not client.connect():
            raise ConnectionError("No diagnostic response")
        info = client.read_ecu_info()
        if not client.test_programming_session():
            raise RuntimeError("Programming session test failed")
        codes = client.read_dtcs()
        live = client.read_live_data()
        if info.get("ecu_type") != ecu or len(live) != 6:
            raise RuntimeError("Incomplete identity or live data")
        if len(codes) != 2 or not client.clear_dtcs() or client.read_dtcs():
            raise RuntimeError("DTC read/clear check failed")

        client.backup_ecu(backup)
        demo.write_bytes(client.demo_image())
        if backup.read_bytes() == demo.read_bytes() or not client.flash_ecu(demo):
            raise RuntimeError("Demo write did not complete")
        client.backup_ecu(check)
        if check.read_bytes() != demo.read_bytes():
            raise RuntimeError("Demo read-back mismatch")
        if not client.flash_ecu(backup) or not client.reset_ecu():
            raise RuntimeError("Restore or reset failed")
        client.backup_ecu(check)
        if check.read_bytes() != backup.read_bytes():
            raise RuntimeError("Restored image differs from backup")
        return {
            "ecu": ecu, "protocol": client.protocol, "ok": True,
            "programming_session_test": "passed",
            "vin": info["vin"], "dtcs_cleared": len(codes), "live_pids": len(live),
            "image_bytes": backup.stat().st_size, "verified": True, "restored": True,
        }
    finally:
        client.disconnect()


def self_test(args):
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        if args.output:
            args.output.mkdir(exist_ok=True, parents=True)
            folder = Path(tempfile.mkdtemp(prefix="run-", dir=args.output))
        results = []
        for ecu in ([args.ecu] if args.ecu else PROFILES):
            try:
                results.append(run_scenario(ecu, args.fault, folder))
            except Exception as exc:
                results.append({"ecu": ecu, "ok": False, "error": str(exc)})
        report = {"mode": "simulation", "fault": args.fault, "results": results}
        if args.output:
            report["artifacts"] = str(folder.resolve())
            (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0 if all(r["ok"] for r in results) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="RFTX ECU desktop and offline simulation bench")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--simulate", action="store_true", help="open the desktop with virtual ECUs only")
    modes.add_argument("--self-test", action="store_true", help="run offline diagnostics, write and restore checks")
    parser.add_argument("--ecu", choices=PROFILES, help="select one virtual ECU (self-test defaults to all)")
    parser.add_argument("--fault", choices=FAULTS, help="inject a simulation failure")
    parser.add_argument("--output", type=Path, help="retain self-test images and JSON report under this directory")
    args = parser.parse_args(argv)
    if not (args.simulate or args.self_test) and (args.ecu or args.fault is not None):
        parser.error("--ecu and --fault require --simulate or --self-test")
    args.fault = args.fault or "none"
    if args.self_test:
        try:
            return self_test(args)
        except OSError as exc:
            parser.error(str(exc))
    if args.output:
        parser.error("--output requires --self-test")

    # Headless checks never import Qt or the serial driver.
    from PyQt6.QtWidgets import QApplication
    from rftx_gui import RFTXMainWindow

    # File logging belongs to the application, not to import-time initialization.
    if not args.simulate:
        try:
            logging.basicConfig(filename="RFTX.log", encoding="utf-8", level=logging.INFO,
                                format="%(asctime)s %(name)s %(levelname)s %(message)s")
        except OSError:
            logging.basicConfig(level=logging.INFO)
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    flasher = SimulatedFlasher(args.ecu or DEFAULT_ECU, args.fault) if args.simulate else None
    window = RFTXMainWindow(flasher=flasher)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
