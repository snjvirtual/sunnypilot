"""snjvirtual/sunnypilot: the web-server clock fallback (http_time) and timed's loop around it."""
import datetime
import email.utils

import requests

from openpilot.common import http_time as ht

NOW = datetime.datetime(2026, 12, 4, 10, 0, 0)


def date_str(t):
  return email.utils.format_datetime(t.replace(tzinfo=datetime.UTC), usegmt=True)


class Resp:
  def __init__(self, t=None, header=True):
    self.headers = {"Date": date_str(t)} if t is not None and header else {}


def fake_get(table):
  """table: url -> datetime | None (no Date header) | Exception"""
  def get(url, **kwargs):
    v = table.get(url, requests.ConnectionError("down"))
    if isinstance(v, Exception):
      raise v
    assert kwargs["allow_redirects"] is False
    return Resp(v)
  return get


def test_https_time_is_taken_first():
  got = ht.fetch_time(get=fake_get({ht.HTTPS_URLS[0]: NOW}), now=lambda: NOW)
  assert got and got[1] == "https" and abs((got[0] - NOW).total_seconds()) < 2


def test_next_https_host_used_when_first_fails():
  got = ht.fetch_time(get=fake_get({ht.HTTPS_URLS[1]: NOW}), now=lambda: NOW)
  assert got and got[1] == "https"


def test_plain_http_needs_two_agreeing_hosts():
  one = fake_get({ht.HTTP_URLS[0]: NOW + datetime.timedelta(hours=5)})
  assert ht.fetch_time(get=one, now=lambda: NOW) is None
  two = fake_get({ht.HTTP_URLS[0]: NOW, ht.HTTP_URLS[1]: NOW + datetime.timedelta(seconds=2)})
  got = ht.fetch_time(get=two, now=lambda: NOW - datetime.timedelta(days=30))
  assert got and got[1] == "http"


def test_disagreeing_hosts_are_rejected():
  table = {ht.HTTP_URLS[0]: NOW, ht.HTTP_URLS[1]: NOW + datetime.timedelta(minutes=10),
           ht.HTTP_URLS[2]: NOW + datetime.timedelta(minutes=20)}
  assert ht.fetch_time(get=fake_get(table), now=lambda: NOW - datetime.timedelta(days=30)) is None


def test_plain_http_never_moves_the_clock_back():
  table = {ht.HTTP_URLS[0]: NOW, ht.HTTP_URLS[1]: NOW}
  assert ht.fetch_time(get=fake_get(table), now=lambda: NOW + datetime.timedelta(days=3)) is None


def test_out_of_range_and_garbage_are_ignored():
  old = {ht.HTTPS_URLS[0]: datetime.datetime(2001, 1, 1), ht.HTTP_URLS[0]: datetime.datetime(2001, 1, 1),
         ht.HTTP_URLS[1]: datetime.datetime(2001, 1, 1)}
  assert ht.fetch_time(get=fake_get(old), now=lambda: NOW) is None
  assert ht.fetch_time(get=fake_get({ht.HTTPS_URLS[0]: None}), now=lambda: NOW) is None  # no Date header
  assert ht.date_header("http://x", False, get=lambda *a, **k: (_ for _ in ()).throw(OSError("x"))) is None


def test_no_internet_returns_none():
  assert ht.fetch_time(get=fake_get({}), now=lambda: NOW) is None


def test_timed_loop_sets_clock_once_then_leaves_it(monkeypatch, tmp_path):
  monkeypatch.setattr(ht, "HTTP_TIME_FLAG", tmp_path / "flag")
  state = {"trusted": False, "fetches": 0, "applied": []}

  def fetch():
    state["fetches"] += 1
    return (NOW, "https") if state["fetches"] >= 3 else None  # two failed rounds, then internet

  delays = []

  def apply(t):
    state["applied"].append(t)
    state["trusted"] = True  # what the flag does in real life

  ht.http_time_loop(apply, fetch=fetch, sleep=delays.append, trusted=lambda: state["trusted"], rounds=6)
  assert state["applied"] == [NOW] and (tmp_path / "flag").exists()
  assert state["fetches"] == 3  # once trusted it stops asking
  assert delays[:3] == [30, 60, 120] and delays[3:] == [60, 60, 60]  # back-off while offline, calm afterwards


def test_timed_loop_does_nothing_when_ntp_already_synced():
  ht.http_time_loop(lambda t: None, fetch=lambda: (_ for _ in ()).throw(AssertionError("asked")), sleep=lambda s: None,
                    trusted=lambda: True, rounds=3)
