import json
import os
import requests

TEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(TEST_DIR, "../agnos.json")


from openpilot.common.test import OpenpilotTestCase
class TestAgnosUpdater(OpenpilotTestCase):

  def test_manifest(self):
    with open(MANIFEST) as f:
      m = json.load(f)

    for img in m:
      # snjvirtual C3XL: Mr-One's server labels some of its files application/octet-stream, so look at the file itself
      r = requests.get(img['url'], headers={"Range": "bytes=0-5"}, timeout=10, stream=True)
      r.raise_for_status()
      assert r.raw.read(6) == b"\xfd7zXZ\x00", img['name']
      if not img['sparse']:
        assert img['hash'] == img['hash_raw']
