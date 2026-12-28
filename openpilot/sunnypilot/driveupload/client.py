"""snjvirtual/sunnypilot: the device side of the drive/log upload protocol (see tools/c3xl_receiver/receiver.py).

Talks to the PC receiver over Tailscale. The device's tailscaled runs in userspace-networking mode, so connections
go through its outbound HTTP proxy (tailscale_manager.OUTBOUND_PROXY). Every failure is one of a few kinds the
uploader reacts to; the pairing key (if any) is only ever sent in a header and never logged.
"""
import requests

CHUNK = 4 * 1024 * 1024


class UploadError(Exception):
  """kind: unreachable (network/PC down: wait and retry), paused (the PC's tray switch), auth, full (PC disk),
  rejected (the PC refused a chunk or the whole file's checksum: send again), bad (a protocol/client bug)."""
  def __init__(self, kind: str, message: str = ""):
    super().__init__(f"{kind}: {message}" if message else kind)
    self.kind = kind
    self.detail = message  # for paused: "user" (tray switch) or "limit" (the PC's drives folder reached its size limit)


class Client:
  def __init__(self, base_url: str, key: str = "", proxy: str = "", session=None, timeout: float = 30.0):
    self.base = base_url.rstrip("/")
    self.key = key
    self.timeout = timeout
    self.session = session or requests.Session()
    if session is None:
      self.session.trust_env = False  # no stray proxy variables: only the one we are given
      if proxy:
        self.session.proxies = {"http": proxy, "https": proxy}

  def _headers(self, extra: dict | None = None) -> dict:
    h = dict(extra or {})
    if self.key:
      h["X-C3XL-Key"] = self.key
    return h

  def _call(self, method: str, path: str, **kw) -> dict:
    try:
      r = self.session.request(method, self.base + path, headers=self._headers(kw.pop("headers", None)),
                               timeout=self.timeout, **kw)
    except (requests.RequestException, OSError) as e:
      raise UploadError("unreachable", type(e).__name__) from None  # never the URL or headers: no key in logs
    code = r.status_code
    if code == 200:
      try:
        return r.json()
      except ValueError:
        raise UploadError("bad", "not json") from None
    if code == 503:
      try:
        reason = str(r.json().get("reason", "user"))
      except (ValueError, AttributeError):
        reason = "user"
      raise UploadError("paused", reason)
    if code == 401:
      raise UploadError("auth", "the PC refused the pairing key")
    if code == 507:
      raise UploadError("full", "no space on the PC")
    if code in (409, 422):
      raise UploadError("rejected", f"HTTP {code}")
    if code >= 500:
      raise UploadError("unreachable", f"HTTP {code}")
    raise UploadError("bad", f"HTTP {code}")

  def ping(self) -> dict:
    return self._call("GET", "/v1/ping")

  def status(self, rel: str, size: int, chunk: int = CHUNK, sha_hex: str = "") -> dict:
    return self._call("POST", "/v1/status", json={"file": rel, "size": size, "chunk": chunk, "sha256": sha_hex})

  def put_chunk(self, rel: str, size: int, index: int, data: bytes, sha_hex: str, chunk: int = CHUNK) -> None:
    self._call("PUT", "/v1/chunk", params={"file": rel, "size": size, "chunk": chunk, "index": index}, data=data,
               headers={"X-SHA256": sha_hex, "Content-Type": "application/octet-stream"})

  def finish(self, rel: str, size: int, sha_hex: str, chunk: int = CHUNK) -> bool:
    return bool(self._call("POST", "/v1/finish", json={"file": rel, "size": size, "chunk": chunk, "sha256": sha_hex})
                .get("verified"))

  def inventory(self, segments: list[str]) -> list[str]:
    return list(self._call("POST", "/v1/inventory", json={"segments": segments}).get("removed", []))
