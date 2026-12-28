"""
Stand-ins for the device-only native modules (msgq IPC, params library), so the real UI code can be imported and
rendered on a PC by tools/ui_svg_kit. Never used on the device.
"""
import datetime
import json
import os
import re
import sys
import types
from enum import IntEnum, IntFlag
from pathlib import Path

BASEDIR = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).resolve().parent / "fake"


# ---------------------------------------------------------------- msgq

class _Sock:
  def __init__(self, *a, **k):
    pass

  def connect(self, *a, **k):
    return 0

  def setTimeout(self, *a):
    pass

  def receive(self, non_blocking=False):
    return None

  def send(self, *a):
    pass

  def all_readers_updated(self):
    return True


class _Poller:
  def registerSocket(self, s):
    pass

  def poll(self, timeout):
    return []


class _Handle:
  def __init__(self, *a, **k):
    self.enabled = False


def _install_msgq():
  ipc = types.ModuleType("msgq._ipc")
  ipc.Poller, ipc.SubSocket, ipc.PubSocket, ipc.SocketEventHandle = _Poller, _Sock, _Sock, _Handle
  ipc.MultiplePublishersError = type("MultiplePublishersError", (Exception,), {})
  ipc.IpcError = type("IpcError", (Exception,), {})
  for n in ("toggle_fake_events", "set_fake_prefix", "delete_fake_prefix", "wait_for_one_event"):
    setattr(ipc, n, lambda *a, **k: None)
  ipc.get_fake_prefix = lambda: ""
  sys.modules["msgq._ipc"] = ipc

  vipc = types.ModuleType("msgq.visionipc._visionipc")

  class VisionIpcClient:
    def __init__(self, *a, **k):
      self.connected = False
      self.num_buffers = 0
      self.width = self.height = self.stride = self.uv_offset = 0
      self.buffer_len = 0

    def connect(self, *a):
      return False

    def is_connected(self):
      return False

    def recv(self, *a):
      return None

    @staticmethod
    def available_streams(*a, **k):
      return set()

  class VisionIpcServer:
    def __init__(self, *a, **k):
      pass

    def __getattr__(self, item):
      return lambda *a, **k: None

  vipc.VisionIpcClient, vipc.VisionIpcServer = VisionIpcClient, VisionIpcServer
  vipc.VisionBuf = type("VisionBuf", (), {})
  vipc.get_endpoint_name = lambda *a: ""
  sys.modules["msgq.visionipc._visionipc"] = vipc


# ---------------------------------------------------------------- params

class ParamKeyFlag(IntFlag):
  PERSISTENT = 0x02
  CLEAR_ON_MANAGER_START = 0x04
  CLEAR_ON_ONROAD_TRANSITION = 0x08
  CLEAR_ON_OFFROAD_TRANSITION = 0x10
  DEVELOPMENT_ONLY = 0x40
  CLEAR_ON_IGNITION_ON = 0x80
  BACKUP = 0x100
  ALL = 0xFFFFFFFF


class ParamKeyType(IntEnum):
  STRING = 0
  BOOL = 1
  INT = 2
  FLOAT = 3
  TIME = 4
  JSON = 5
  BYTES = 6


KEYS: dict[str, tuple[ParamKeyType, int, str | None]] = {}
for m in re.finditer(r'\{"(\w+)",\s*\{([^,}]+),\s*(\w+)(?:,\s*"([^"]*)")?\}\}',
                     (BASEDIR / "openpilot/common/params_keys.h").read_text()):
  flags = 0
  for f in m.group(2).split("|"):
    f = f.strip()
    flags |= getattr(ParamKeyFlag, f, 0) if hasattr(ParamKeyFlag, f) else 0
  KEYS[m.group(1)] = (ParamKeyType[m.group(3)], flags, m.group(4))
# defaults written as C++ expressions
KEYS["LongitudinalPersonality"] = (ParamKeyType.INT, ParamKeyFlag.PERSISTENT, "1")  # STANDARD

STORE: dict[str, bytes] = {}


class UnknownKeyName(Exception):
  pass


def _to_py(t, v):
  if v is None:
    return None
  try:
    return {
      ParamKeyType.STRING: lambda x: x.decode(),
      ParamKeyType.BOOL: lambda x: x == b"1",
      ParamKeyType.INT: lambda x: int(x),
      ParamKeyType.FLOAT: lambda x: float(x),
      ParamKeyType.TIME: lambda x: datetime.datetime.fromisoformat(x.decode()),
      ParamKeyType.JSON: lambda x: json.loads(x),
      ParamKeyType.BYTES: lambda x: x,
    }[t](v)
  except (ValueError, TypeError):
    return None


def _to_bytes(v):
  if isinstance(v, bytes):
    return v
  if isinstance(v, bool):
    return b"1" if v else b"0"
  if isinstance(v, (dict, list)):
    return json.dumps(v).encode()
  if isinstance(v, datetime.datetime):
    return v.isoformat().encode()
  return str(v).encode()


class Params:
  def __init__(self, d=""):
    self.d = d

  def check_key(self, key):
    key = key.decode() if isinstance(key, bytes) else key
    if key not in KEYS:
      raise UnknownKeyName(key)
    return key

  def get_type(self, key):
    return KEYS[self.check_key(key)][0]

  def get(self, key, block=False, return_default=False):
    k = self.check_key(key)
    t, _, default = KEYS[k]
    v = STORE.get(k)
    if v is None:
      return _to_py(t, default.encode()) if (return_default and default is not None) else None
    return _to_py(t, v)

  def get_bool(self, key, block=False):
    k = self.check_key(key)
    v = STORE.get(k)
    if v is None:
      d = KEYS[k][2]
      return d == "1"
    return v == b"1"

  def put(self, key, dat, block=False):
    STORE[self.check_key(key)] = _to_bytes(dat)

  def put_bool(self, key, val, block=False):
    STORE[self.check_key(key)] = b"1" if val else b"0"

  put_nonblocking = put
  put_bool_nonblocking = put_bool

  def remove(self, key):
    STORE.pop(self.check_key(key), None)

  def clear_all(self, *a):
    STORE.clear()

  def get_param_path(self, key=""):
    return f"/tmp/ui_svg_kit_params/{key}"

  def all_keys(self, flag=ParamKeyFlag.ALL):
    return [k.encode() for k, (_, f, _) in KEYS.items() if flag == ParamKeyFlag.ALL or f & flag]

  def get_default_value(self, key):
    t, _, d = KEYS[self.check_key(key)]
    return _to_py(t, d.encode()) if d is not None else None

  def cpp2python(self, key, value):
    return _to_py(self.get_type(key), value)


def _install_params():
  m = types.ModuleType("openpilot.common.params")
  m.Params, m.ParamKeyFlag, m.ParamKeyType, m.UnknownKeyName = Params, ParamKeyFlag, ParamKeyType, UnknownKeyName
  sys.modules["openpilot.common.params"] = m


def install():
  sys.path.insert(0, str(FAKE))
  sys.path.insert(1, str(BASEDIR))
  os.environ.setdefault("C3XL", "1")
  _install_msgq()
  _install_params()
