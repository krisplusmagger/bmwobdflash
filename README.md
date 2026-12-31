# RFTX TUNING – BMW ECU Flasher

[中文版本对比](docs/COMPARISON.zh-CN.md) · [中文仿真操作指南](docs/SIMULATION.zh-CN.md)

RFTX includes a PyQt6 desktop, a serial client and an offline ECU workbench.
The simulator uses synthetic profiles for MSD80, MSD81, MEVD17.2, MG1 and MD1.
Passing these checks does not establish compatibility with any vehicle.

## Offline checks

Run these commands from the directory containing this version of `main.py`.
The headless checks work with Python 3.12+ and the standard library alone.

```bash
python main.py --self-test
python main.py --self-test --ecu MG1 --output test-results
python RFTX_FLASHER.py --simulate --ecu MSD80 --dtcs
```

The self-test exercises identification, a programming session check, live data, code clearing, backup, a simulated
write and a byte-for-byte restore. With `--output`, a new directory holds
the JSON report and synthetic images. An injected fault such as
`--self-test --fault verify` produces a failed result and exit code 1.

## Desktop setup

With uv, use `uv sync` followed by `uv run python main.py --simulate`.
Alternatively, install into a virtual environment with pip.

**Linux and macOS**

On Ubuntu with X11, Qt also needs the system library `libxcb-cursor0`.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -c requirements-lock.txt -e .
.venv/bin/rftx --simulate
```

**Windows PowerShell**

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -c requirements-lock.txt -e .
.venv\Scripts\rftx.exe --simulate
```

Check the **OFFLINE SIMULATION** badge. Pick a virtual ECU and scenario on Home,
then connect. A new connection creates a fresh session. In the Flash tab, use
the demo image or a tagged backup from the selected profile. The simulator
does not enumerate serial ports or use a vehicle. Launching without
`--simulate` or `--self-test` opens the original hardware mode.

After connecting, choose **Home → Test programming session**. A green badge
confirms the ECU acknowledged both entry and return to the default session.
The test never requests write authorization or changes flash memory. In hardware
mode, it prompts before changing diagnostic sessions. Only the simulated path
has been tested. Use **Session rejected** or **Session reply lost** in the
simulation scenario menu to exercise error reporting.

## Development

```bash
python -m unittest discover -s tests -v
python -m pip install -r requirements-dev.txt
python build.py
```

Tests use a headless Qt platform and skip GUI coverage if PyQt6 is absent.
The Linux build-test workflow runs the suite before packaging.

| Module | Role |
| --- | --- |
| `main.py` | Desktop entry point and scenario runner |
| `rftx_gui.py` | Qt controls, worker threads and live data |
| `RFTX_FLASHER.py` | Diagnostic client, shared image processing and single-operation CLI |
| `sim_port.py` | In-memory diagnostic peer for the project's CAN frame format |
| `simulator.py` | Offline profiles, memory model and failure injection |
| `tune_matcher.py` | Local ZIP package discovery and candidate ranking |

### Contributing

Contributions are welcome! To contribute:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'feat(Add amazing feature): Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

---

## Contact

- **Email**: rftxtuning@gmail.com
- **GitHub Issues**: [Report bugs or request features](https://github.com/RFTX-TUNING/RFTX_SOFTWARE/issues)

---

## License

This project is released as free software for the community.

**Our Mission**: To make tuning accessible and free for everyone.

This software is provided "as-is" without warranties. Use at your own risk. Always create backups before modifying your ECU.

---

**Made with ❤️ by RFTX TUNING Team**
