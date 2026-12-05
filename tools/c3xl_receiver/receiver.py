#!/usr/bin/env python3
# ruff: noqa: TID251  (wall-clock times: file ages, activity)
"""snjvirtual/sunnypilot: receives drives and logs from the C3XL over Tailscale (runs on the PC, tray icon with pause).

  python receiver.py                 # tray icon, listens on this PC's Tailscale address, saves to ~/c3xl_drives/from_device
  python receiver.py --no-tray       # console only (servers, tests)

Listens ONLY on the Tailscale address (or the one given with --bind); never on all interfaces unless --allow-any.
Paused: every request except /v1/ping answers 503 {"paused": true}; the device keeps its files and retries quietly.
Size limit: config.json "limit_gb" (tray: Set folder size limit...). When the drives folder reaches it, receiving pauses by itself
(the device is told "limit") and resumes when the limit is raised or space is freed.
The pause is saved in state.json (next to config.json) so it survives a reboot or a restart of this program.
Pairing key (optional): a line in <config dir>/key.txt, the same text in /data/params_extra/DriveUploadKey on the device.
Standard library; the tray icon needs `pip install pystray pillow` (without them it still works, console only).
"""
import argparse
import hmac
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from receiver_core import MAX_CHUNK, ProtocolError, Store, move_drives

VERSION = 1
DEFAULT_PORT = 8765


def config_dir() -> Path:
  base = os.environ.get("APPDATA")
  return Path(base) / "c3xl_receiver" if base else Path.home() / ".c3xl_receiver"


class State:
  """The pause switch, kept on disk. The file is looked at again whenever it changes, so the tray, a script or an edit
  by hand all take effect without restarting the receiver."""
  def __init__(self, path: Path):
    self.path = path
    self._paused = False
    self._stamp = None
    self._load()

  def _load(self) -> None:
    try:
      stamp = self.path.stat().st_mtime_ns
    except OSError:
      stamp = None
    if stamp == self._stamp:
      return
    self._stamp = stamp
    try:
      self._paused = bool(json.loads(self.path.read_text()).get("paused"))
    except (OSError, ValueError):
      self._paused = False

  @property
  def paused(self) -> bool:
    self._load()
    return self._paused

  def set_paused(self, value: bool) -> None:
    self.path.parent.mkdir(parents=True, exist_ok=True)
    tmp = self.path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"paused": bool(value)}))
    os.replace(tmp, self.path)
    self._stamp = None  # re-read what was just written
    self._load()


GB = 1024**3  # what Windows Explorer calls a GB


class Config:
  """config.json next to state.json: {"root": drives folder, "limit_gb": max size of that folder, 0 = no limit}.
  Re-read whenever the file changes (the tray, a script or an edit by hand all take effect without a restart)."""
  def __init__(self, path: Path, default_root: Path):
    self.path = path
    self.default_root = default_root
    self._data: dict = {}
    self._stamp = None
    self._load()

  def _load(self) -> None:
    try:
      stamp = self.path.stat().st_mtime_ns
    except OSError:
      stamp = None
    if stamp == self._stamp:
      return
    self._stamp = stamp
    try:
      data = json.loads(self.path.read_text(encoding="utf-8"))
      self._data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
      self._data = {}

  @property
  def root(self) -> Path:
    self._load()
    return Path(self._data["root"]) if isinstance(self._data.get("root"), str) and self._data["root"] else self.default_root

  @property
  def limit_gb(self) -> float:
    self._load()
    try:
      return max(0.0, float(self._data.get("limit_gb", 0) or 0))
    except (TypeError, ValueError):
      return 0.0

  def limit_bytes(self) -> int:
    return int(self.limit_gb * GB)

  def update(self, **values) -> None:
    self._load()
    data = {**self._data, **values}
    self.path.parent.mkdir(parents=True, exist_ok=True)
    tmp = self.path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, self.path)
    self._stamp = None
    self._load()


def make_handler(store: Store, state: State, key: str, log):
  class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, fmt, *args):  # quiet: one line per finished file is logged below
      pass

    def _send(self, status: int, body: dict) -> None:
      data = json.dumps(body).encode()
      self.send_response(status)
      self.send_header("Content-Type", "application/json")
      self.send_header("Content-Length", str(len(data)))
      if self.close_connection:  # tell the client, or its next request goes into a socket we are about to close
        self.send_header("Connection", "close")
      self.end_headers()
      self.wfile.write(data)

    def _json_body(self) -> dict:
      n = int(self.headers.get("Content-Length", "0"))
      if not 0 <= n <= 1_000_000:
        raise ProtocolError(413, "body too large")
      try:
        return json.loads(self.rfile.read(n) or b"{}")
      except ValueError:
        raise ProtocolError(400, "bad json") from None

    def _check(self, allow_when_paused: bool = False) -> None:
      if key and not hmac.compare_digest(self.headers.get("X-C3XL-Key", ""), key):
        raise ProtocolError(401, "bad key")
      if state.paused and not allow_when_paused:
        raise ProtocolError(503, "paused")

    def _dispatch(self, fn) -> None:
      try:
        fn()
      except ProtocolError as e:
        # an unread request body would be taken for the next request: drop the connection
        self.close_connection = True
        body = {"error": e.message}
        if e.status == 503:
          body = {"paused": True, "reason": "limit" if e.message == "limit" else "user"}
        self._send(e.status, body)
      except (ValueError, KeyError, TypeError):
        self.close_connection = True
        self._send(400, {"error": "bad request"})
      except OSError as e:
        log(f"storage error: {e}")
        self.close_connection = True
        self._send(500, {"error": "storage error"})

    def do_GET(self):
      def run():
        if urlparse(self.path).path != "/v1/ping":
          raise ProtocolError(404, "not found")
        self._check(allow_when_paused=True)
        hit = store.limit_hit()
        self._send(200, {"ok": True, "v": VERSION, "paused": state.paused or hit,
                         "reason": "user" if state.paused else ("limit" if hit else ""),
                         "free": store.free_bytes(), "used": store.used_bytes(), "limit": store.limit()})
      self._dispatch(run)

    def do_POST(self):
      def run():
        path = urlparse(self.path).path
        self._check()
        body = self._json_body()
        if path == "/v1/status":
          self._send(200, store.status(body["file"], int(body["size"]), int(body["chunk"]), str(body.get("sha256", ""))))
        elif path == "/v1/finish":
          ok = store.finish(body["file"], int(body["size"]), int(body["chunk"]), str(body["sha256"]))
          log(f"{'received' if ok else 'REJECTED (checksum)'} {body['file']}")
          self._send(200, {"verified": ok})
        elif path == "/v1/inventory":
          removed = store.inventory([str(s) for s in body["segments"]])
          if removed:
            log(f"removed {len(removed)} partial files of drives the device no longer has")
          self._send(200, {"removed": removed})
        else:
          raise ProtocolError(404, "not found")
      self._dispatch(run)

    def do_PUT(self):
      def run():
        u = urlparse(self.path)
        if u.path != "/v1/chunk":
          raise ProtocolError(404, "not found")
        self._check()
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        n = int(self.headers.get("Content-Length", "-1"))
        if not 0 <= n <= MAX_CHUNK:
          raise ProtocolError(413, "chunk too large")
        data = self.rfile.read(n)
        if len(data) != n:
          raise ProtocolError(400, "short body")
        store.put_chunk(q["file"], int(q["size"]), int(q["chunk"]), int(q["index"]), data, self.headers.get("X-SHA256", ""))
        self._send(200, {"ok": True})
      self._dispatch(run)

  return Handler


def tailscale_ip() -> str:
  for exe in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
    try:
      out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10).stdout.split()
      if out:
        return out[0]
    except (OSError, subprocess.SubprocessError):
      continue
  return ""


def serve(root: Path, bind: str, port: int, state: State, key: str = "", log=print, min_free: int = 2 * 1024**3,
          abandon_grace_s: float = 600.0, limit_bytes=lambda: 0):
  store = Store(root, min_free=min_free, abandon_grace_s=abandon_grace_s, limit_bytes=limit_bytes)
  server = ThreadingHTTPServer((bind, port), make_handler(store, state, key, log))
  server.daemon_threads = True
  return server, store


# ---- tray icon -----------------------------------------------------------------------------------------------------
DEFAULT_ROOT = Path.home() / "c3xl_drives" / "from_device"


def ask_folder_and_move(current: Path):
  """Shows the folder picker and the move question in their own process (tkinter needs its own main thread).
  Returns {"folder": str, "move": bool} or None when cancelled."""
  helper = Path(__file__).resolve().parent / "folder_dialog.py"
  out = subprocess.run([sys.executable, str(helper), str(current)], capture_output=True, text=True, timeout=600)
  try:
    return json.loads(out.stdout.strip().splitlines()[-1])
  except (ValueError, IndexError):
    return None


def ask_limit(current_gb: float):
  """The size-limit question in its own process. Returns the new limit in GB (0 = none), or None when cancelled."""
  helper = Path(__file__).resolve().parent / "limit_dialog.py"
  out = subprocess.run([sys.executable, str(helper), str(current_gb)], capture_output=True, text=True, timeout=600)
  try:
    value = json.loads(out.stdout.strip().splitlines()[-1])
    return None if value is None else max(0.0, float(value))
  except (ValueError, IndexError, TypeError):
    return None


def run_tray(server, store: Store, state: State, root: Path, bind: str, port: int, cfg: Config) -> bool:
  try:
    import pystray
    from PIL import Image, ImageDraw
  except ImportError:
    return False

  def icon_image(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((6, 6, 58, 58), fill=color)
    return img

  colors = {"idle": (46, 160, 67, 255), "receiving": (47, 129, 247, 255), "paused": (219, 137, 18, 255),
            "limit": (201, 34, 49, 255)}

  def status() -> str:
    if state.paused:
      return "paused"
    if store.limit_hit():
      return "limit"
    return "receiving" if time.time() - store.last_activity < 15 else "idle"

  def gb(n: float) -> str:
    return f"{n / GB:.1f} GB"

  def usage() -> str:
    lim = store.limit()
    return f"Drives folder: {gb(store.used_bytes())}" + (f" of {gb(lim)} limit" if lim else " (no size limit)")

  def label() -> str:
    s = store.stats()
    word = {"limit": "paused, folder size limit reached"}.get(status(), status())
    return f"C3XL receiver: {word}, {s['complete_files']} files received, {s['partial_files']} in progress. {usage()}"

  def toggle(icon, item):
    state.set_paused(not state.paused)
    refresh(icon)

  def refresh(icon):
    icon.icon = icon_image(colors[status()])
    icon.title = label()
    icon.update_menu()

  def open_folder(icon, item):
    if hasattr(os, "startfile"):
      os.startfile(str(store.root))  # type: ignore[attr-defined]
    else:
      subprocess.Popen(["xdg-open", str(store.root)])

  def change_folder(icon, item):
    was_paused = state.paused
    state.set_paused(True)                      # refuse new chunks while the folder changes
    time.sleep(3)                               # let a chunk that is being written finish
    try:
      choice = ask_folder_and_move(store.root)
      if choice and choice.get("folder"):
        new = Path(choice["folder"])
        old = store.root
        if new.resolve() != old.resolve():
          if choice.get("move"):
            moved, skipped = move_drives(old, new)
            print(f"moved {moved} drive entries from {old} to {new}; skipped (already there): {skipped}")
          store.set_root(new)
          cfg.update(root=str(new))
          print(f"drives folder is now {new}")
    finally:
      state.set_paused(was_paused)
      refresh(icon)

  def set_limit(icon, item):
    value = ask_limit(round(cfg.limit_gb, 2))
    if value is not None:
      cfg.update(limit_gb=value)
      print(f"drives folder size limit is now {'none' if not value else f'{value} GB'}")
    refresh(icon)

  def quit_(icon, item):
    icon.stop()
    threading.Thread(target=server.shutdown, daemon=True).start()

  menu = pystray.Menu(
    pystray.MenuItem(lambda item: label(), None, enabled=False),
    pystray.MenuItem(lambda item: "Resume receiving" if state.paused else "Pause receiving", toggle, default=True),
    pystray.MenuItem("Open drives folder", open_folder),
    pystray.MenuItem("Change drives folder...", change_folder),
    pystray.MenuItem(lambda item: usage(), None, enabled=False),
    pystray.MenuItem("Set folder size limit...", set_limit),
    pystray.MenuItem(lambda item: f"Listening on {bind}:{port}", None, enabled=False),
    pystray.MenuItem("Quit", quit_),
  )
  icon = pystray.Icon("c3xl_receiver", icon_image(colors[status()]), label(), menu)

  def ticker():
    while True:
      time.sleep(3)
      try:
        refresh(icon)
      except Exception:
        pass
  threading.Thread(target=ticker, daemon=True).start()
  threading.Thread(target=server.serve_forever, daemon=True).start()
  icon.run()
  return True


def main() -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--root", default="", help="drives folder (default: the one in config.json, else the from_device folder in your profile)")
  ap.add_argument("--bind", default="", help="address to listen on (default: this PC's Tailscale address)")
  ap.add_argument("--port", type=int, default=DEFAULT_PORT)
  ap.add_argument("--config-dir", default="")
  ap.add_argument("--no-tray", action="store_true")
  ap.add_argument("--allow-any", action="store_true", help="allow listening on all interfaces (not recommended)")
  ap.add_argument("--min-free-gb", type=float, default=2.0)
  ap.add_argument("--limit-gb", type=float, default=None, help="max size of the drives folder in GB (0 = none); default: config.json")
  ap.add_argument("--abandon-grace-s", type=float, default=600.0, help="age of partial files of vanished drives before they are removed")
  args = ap.parse_args()

  cdir = Path(args.config_dir) if args.config_dir else config_dir()
  state = State(cdir / "state.json")
  key = ""
  try:
    key = (cdir / "key.txt").read_text().strip()
  except OSError:
    pass
  bind = args.bind or tailscale_ip()
  if not bind:
    print("No Tailscale address found (is Tailscale running?). Use --bind to choose one.", file=sys.stderr)
    return 2
  if bind in ("0.0.0.0", "::") and not args.allow_any:
    print("Refusing to listen on all interfaces; use the Tailscale address (or --allow-any).", file=sys.stderr)
    return 2

  cfg = Config(cdir / "config.json", DEFAULT_ROOT)
  root = Path(args.root) if args.root else cfg.root
  limit_bytes = (lambda: int(args.limit_gb * GB)) if args.limit_gb is not None else cfg.limit_bytes
  server, store = serve(root, bind, args.port, state, key, min_free=int(args.min_free_gb * GB),
                        abandon_grace_s=args.abandon_grace_s, limit_bytes=limit_bytes)
  limit_text = f"size limit {limit_bytes() / GB:.1f} GB" if limit_bytes() else "no size limit"
  print(f"C3XL receiver on {bind}:{args.port} -> {root} (paused: {state.paused}, key: {'yes' if key else 'no'}, {limit_text})")
  if not args.no_tray and run_tray(server, store, state, root, bind, args.port, cfg):
    return 0
  if not args.no_tray:
    print("pystray/pillow not installed: running without the tray icon (pip install pystray pillow)")
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass
  return 0


if __name__ == "__main__":
  sys.exit(main())
