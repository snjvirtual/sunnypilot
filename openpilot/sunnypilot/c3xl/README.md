# C3XL layer (snjvirtual/sunnypilot `c3xl-sp-dev`)

Upstream sunnypilot `dev` (prebuilt for the comma 3X) on a Comma 3XL. Python and shell only: every native binary is
upstream's. Everything here is active only when `C3XL=1` (set by `launch_env.sh` when the devicetree says `comma tici`).

| What | Where | Why |
|---|---|---|
| Mr-One's AGNOS 20.2-c3xl | `common/hardware/comma/agnos.json`, `launch_env.sh` | upstream's AGNOS 20.6 doesn't boot this board |
| Board shown as a comma 3X (`tizi`) | `launch_chffrplus.sh` (bind mount over the devicetree model) | upstream's native programs only accept tizi/mici; Mr-One maps tici to tizi in `hardware.h` |
| No cabin camera | `DISABLE_DRIVER=1`, `selfdrived.py` | camerad skips it; selfdrived doesn't wait for its frames |
| Driver monitoring off (no driver camera, no wheel-touch nags) | `dm_stub.py`, `process_config.py` | as on Mr-One's branch, but selfdrived's process/comm checks stay on |
| No sunnylink, no comma connect, no mic | `process_config.py`, `registration.py` | not used; no modem for registration |
| Panda firmware gate | `panda_gate.py`, `pandad.py` | upstream firmware halts on a board it doesn't recognise: flashed only when allowed; rollback to Mr-One's firmware |
| Panda DFU timing, one amplifier try | `hardware.py`, `amplifier.py` | Mr-One's values for this board |
| GPS time trust, clock restore | `time_helpers.py`, `timed.py`, `pigeond.py`, `launch_env.sh` | no RTC: never tell the u-blox a guessed time |
| GPS on while parked | `process_config.py` (`ublox`) | a fix ready when the drive starts |
| Newer Python packages | `pydeps.py`, `launch_chffrplus.sh` | AGNOS 20.2's venv is older than 20.6's |
| Mr-One's panda start-up (blank-board bootstub provisioning, 15/60 s waits) | `panda_provision.py`, `pandad.py` | his flow for this SPI panda; a bootstub write is gated like any flash |
| Panda library handle cleanup | `panda/python/__init__.py`, `dfu.py` | Mr-One's fixes: SPI handles closed after listing / on failed connect |
| Buzzer on GPIO 42 | `beep.py` (off: `/data/params_extra/BeepDisabled`) | Mr-One: no speaker |
| Never auto-shutdown | `power_monitoring.py` | Mr-One; the panda reads the car battery as 0 V, and the car cuts power at engine-off |
| Boot thermal grace (20 s), TICI gate off | `hardwared.py` | Mr-One |
| 30 FPS UI | `launch_env.sh` | Mr-One: panel runs ~31.6 Hz |
| Headless AGNOS flasher fallback | `launch_chffrplus.sh` | Mr-One |
| Exited processes restarted | `system/manager/process.py` | Mr-One |
| u-blox power-on wait 1 s, text window exit fix | `pigeond.py`, `text_window.py` | Mr-One |
| Trial install with auto-revert | `trial.py`, `tools/c3xl_trial.sh`, `launch_chffrplus.sh` | a way back that needs nothing from the new install |

Tests: `PYTHONPATH=$PWD python -m pytest openpilot/sunnypilot/c3xl/tests openpilot/common/tests/test_time_trusted.py`
