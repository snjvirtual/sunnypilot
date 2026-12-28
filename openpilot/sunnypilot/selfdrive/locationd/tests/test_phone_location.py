"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json
import socket
import time

from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.locationd.phone_location import (MIN_DWELL, WINDOW_COMMA_BETTER, WINDOW_PHONE_BETTER, PhoneLocationServer,
                                                                     SourceSelector, monotonic_boot, parse_row)


def run(sel: SourceSelector, seconds: float, comma: float | None, phone: float | None, t0: float = 0.0, dt: float = 0.1) -> float:
  """Feed the selector `seconds` of constant accuracies (None = no fix); returns the end time."""
  t = t0
  while t < t0 + seconds:
    sel.update(t, comma is not None, comma or 0.0, phone is not None, phone or 0.0)
    t += dt
  return t


class TestParseRow(OpenpilotTestCase):
  def test_fused_row(self):
    fix = parse_row(json.dumps({"k": "fused", "lat": 25.03, "lon": 121.56, "hacc": 8.5, "spd": 3.2, "brg": 400.0, "bacc": 5.0}), 10.0)
    assert fix is not None
    assert fix.t == 10.0 and fix.horizontalAccuracy == 8.5 and fix.speed == 3.2
    assert fix.bearingDeg == 40.0 and fix.bearingAccuracyDeg == 5.0
    assert fix.speedAccuracy == 1.0  # missing -> a usable default (GpsFuser rejects 0)

  def test_rejects_junk(self):
    for line in ("", "not json", json.dumps({"k": "hb"}), json.dumps({"k": "fused", "lat": 91, "lon": 0, "hacc": 5}),
                 json.dumps({"k": "fused", "lat": 1, "lon": 1, "hacc": 0}), json.dumps({"k": "fused", "lat": 1, "lon": 1, "hacc": 5000}),
                 json.dumps({"k": "fused", "lat": "x", "lon": 1, "hacc": 5}), '{"k":"fused","lat":NaN,"lon":1,"hacc":5}'):
      assert parse_row(line, 0.0) is None, line


class TestSourceSelector(OpenpilotTestCase):
  def test_comma_by_default(self):
    sel = SourceSelector()
    run(sel, 90, comma=5.0, phone=None)
    assert sel.source == "comma"

  def test_phone_when_comma_has_no_fix(self):
    sel = SourceSelector()
    t = run(sel, 5, comma=5.0, phone=8.0)
    assert sel.source == "comma"           # phone is worse: stay
    run(sel, 1, comma=None, phone=8.0, t0=t)
    assert sel.source == "phone"           # immediately, no waiting for a window

  def test_no_phone_fix_means_comma_even_without_comma_fix(self):
    sel = SourceSelector()
    run(sel, 5, comma=None, phone=None)
    assert sel.source == "comma"

  def test_phone_must_be_better_for_a_full_minute(self):
    sel = SourceSelector()
    t = run(sel, WINDOW_PHONE_BETTER - 10, comma=6.0, phone=3.0)
    assert sel.source == "comma"           # only 50 s so far
    t = run(sel, 15, comma=6.0, phone=3.0, t0=t)
    assert sel.source == "phone"
    assert sel.reason == "phone more accurate for 1 min"

  def test_one_bad_minute_is_not_enough(self):
    sel = SourceSelector()
    t = run(sel, 40, comma=6.0, phone=3.0)
    t = run(sel, 30, comma=3.0, phone=6.0, t0=t)  # the phone got worse again
    assert sel.source == "comma"

  def test_back_to_comma_when_it_is_better_for_30_s(self):
    sel = SourceSelector()
    t = run(sel, 70, comma=6.0, phone=3.0)
    assert sel.source == "phone"
    t = run(sel, WINDOW_COMMA_BETTER + 5, comma=2.0, phone=3.0, t0=t)
    assert sel.source == "comma"

  def test_phone_dropout_returns_to_comma_at_once(self):
    sel = SourceSelector()
    t = run(sel, 70, comma=6.0, phone=3.0)
    assert sel.source == "phone"
    run(sel, 0.5, comma=6.0, phone=None, t0=t)
    assert sel.source == "comma"

  def test_comma_fix_back_after_dropout(self):
    sel = SourceSelector()
    t = run(sel, 5, comma=None, phone=9.0)
    assert sel.source == "phone"
    t = run(sel, MIN_DWELL + 1, comma=5.0, phone=9.0, t0=t)
    assert sel.source == "comma"

  def test_no_flapping(self):
    sel = SourceSelector()
    t, flips, last = 0.0, 0, "comma"
    for i in range(600):  # 60 s of noisy accuracy values, phone slightly better on average
      sel.update(t, True, 5.0 + (i % 7) * 0.3, True, 5.0 + (i % 5) * 0.3 - 0.4)
      if sel.source != last:
        flips, last = flips + 1, sel.source
      t += 0.1
    assert flips <= 1


class TestPhoneLocationServer(OpenpilotTestCase):
  def test_receives_fused_rows(self):
    srv = PhoneLocationServer(port=0)
    srv.start()
    try:
      assert srv.latest(monotonic_boot())[0] is None
      with socket.create_connection(("127.0.0.1", srv.port), timeout=2) as c:
        c.sendall(b'{"k":"hb"}\n' + json.dumps({"k": "fused", "lat": 25.0, "lon": 121.5, "hacc": 7.0}).encode() + b"\nbroken")
        for _ in range(50):
          fix, seq = srv.latest(monotonic_boot())
          if fix is not None:
            break
          time.sleep(0.02)
      assert fix is not None and seq == 1 and fix.horizontalAccuracy == 7.0
      assert srv.connected(monotonic_boot())
    finally:
      srv.close()
