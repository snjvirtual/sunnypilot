"""Off the device the prebuilt (ARM) params/msgq libraries don't load: use tools/ui_svg_kit's stand-ins there."""
import ctypes
import sys
from pathlib import Path

try:
  ctypes.CDLL(str(Path(__file__).resolve().parents[3] / "common/libparams_c.so"))
except OSError:
  sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools/ui_svg_kit"))
  import stubs
  stubs.install()
