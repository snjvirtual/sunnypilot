# C3XL drive receiver (PC side)

Receives drives and logs from the C3XL over Tailscale: in 4 MiB chunks, each checked (sha256) on arrival, the whole file
checked again before it gets its real name. A file with its real name is always complete and verified; partial files end in
`.part` and resume where they stopped.

- Tray icon: green = idle, blue = receiving, orange = paused. Left-click or menu: Pause / Resume receiving (kept across
  reboots), Open drives folder.
- While paused the device keeps everything and waits; nothing is lost.
- If the device's own deleter removes a drive that was only partly sent, the PC deletes that drive's partial files (after
  10 minutes) and keeps every complete, verified file.
- Size limit: tray > "Set folder size limit..." (GB, 0 = none; also `limit_gb` in `%APPDATA%\c3xl_receiver\config.json`, or
  `--limit-gb`). It counts everything in the drives folder, partial files included. At the limit receiving pauses by itself
  (tray icon red, the car shows PC: LIMIT), never goes over it, and resumes when the limit is raised or space is freed.
  The tray shows the current use: "Drives folder: 123.4 GB of 500.0 GB limit".
- Listens only on this PC's Tailscale address (port 8765). Optional pairing key: put a line in
  `%APPDATA%\c3xl_receiver\key.txt` and the same text in `/data/params_extra/DriveUploadKey` on the device.
- Device side: `/data/params_extra/DriveUploadHost` = `<this PC's Tailscale IP>:8765`. Drives are sent when parked;
  Settings > Device > Onroad Uploads also sends them while driving (slowly).

Default folder: `%USERPROFILE%\c3xl_drives\from_device` (new on purpose: it never mixes with an older manual backup in
`c3xl_drives\realdata`; a file that already exists under the same name and size counts as received without being re-checked).

Install: `powershell -ExecutionPolicy Bypass -File install_windows.ps1`  (remove: add `-Remove`).
Run by hand: `python receiver.py --no-tray` (console only).
