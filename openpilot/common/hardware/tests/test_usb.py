import tempfile
from pathlib import Path

from openpilot.common.hardware import usb


def make_device(root: Path, name: str, vendor: int, product: int) -> None:
  d = root / name
  d.mkdir()
  (d / "idVendor").write_text(f"{vendor:04x}\n")
  (d / "idProduct").write_text(f"{product:04x}\n")


class TestOtherUsbDevice:
  def setup_method(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = Path(self.tmp.name)
    self._orig = usb.USB_DEVICES_PATH
    usb.USB_DEVICES_PATH = self.root

  def teardown_method(self):
    usb.USB_DEVICES_PATH = self._orig
    self.tmp.cleanup()

  def test_only_root_hubs(self):
    make_device(self.root, "usb1", 0x1D6B, 0x0002)
    make_device(self.root, "usb2", 0x1D6B, 0x0003)
    assert not usb.other_usb_device_attached()  # nothing yet: a chestnut may still be on its way

  def test_phone(self):
    make_device(self.root, "usb1", 0x1D6B, 0x0002)
    make_device(self.root, "3-1", 0x18D1, 0x4EE7)  # Pixel, charging + debug
    assert usb.other_usb_device_attached()

  def test_chestnut(self):
    make_device(self.root, "3-1", 0xADD1, 0x0001)
    assert not usb.other_usb_device_attached()

  def test_chestnut_bootloader(self):
    make_device(self.root, "3-1", 0x174C, 0x2464)
    assert not usb.other_usb_device_attached()

  def test_chestnut_and_phone(self):
    make_device(self.root, "3-1", 0x18D1, 0x4EE7)
    make_device(self.root, "4-1", 0xADD1, 0x0001)
    assert not usb.other_usb_device_attached()  # the chestnut wins
