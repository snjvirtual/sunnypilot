"""
snjvirtual C3XL: the device id at boot, without the comma account code.

The manager needs the id before it starts anything. Upstream's register() (openpilot/system/athena/registration.py) loads the
web and encryption libraries for it, about 40% of the manager's own loading time, but the C3XL has no modem and uses no comma
account: a known id is kept, anything else is "unregistered". Both rules are the same as register()'s C3XL branch.
"""
import os
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

UNREGISTERED_DONGLE_ID = "UnregisteredDevice"
KEYS = ("id_rsa", "id_ecdsa")


def has_key_pair() -> bool:
  comma = Path(Paths.persist_root()) / "comma"
  return any((comma / key).is_file() and (comma / f"{key}.pub").is_file() for key in KEYS)


def c3xl_dongle_id(params: Params) -> str:
  dongle_id = params.get("DongleId")
  stored = Path(Paths.persist_root()) / "comma" / "dongle_id"
  if dongle_id is None and stored.is_file():
    dongle_id = stored.read_text().strip()
  if not has_key_pair():
    cloudlog.warning("missing public key")
    dongle_id = None
  dongle_id = dongle_id or UNREGISTERED_DONGLE_ID
  if params.get("DongleId") != dongle_id:
    params.put("DongleId", dongle_id, block=True)
  return dongle_id


def register(show_spinner: bool = False) -> str | None:
  if os.environ.get("C3XL") == "1":
    return c3xl_dongle_id(Params())
  from openpilot.system.athena.registration import register as upstream_register
  return upstream_register(show_spinner=show_spinner)
