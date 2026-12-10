"""Stand-ins for the activation tests (relay\\tests and relay-pack\\tests): a throwaway RSA key made fresh on
each run, a signer, and a local fake of the /activate service on 127.0.0.1. Nothing here is a real key or PIN."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import math
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
GOOD_PIN = "246810"            # an old 6-digit PIN: they keep working
NEW_PIN = "ABCD2345"           # a new PIN as it is sent (8 capitals, no hyphen)
REFUSAL = "That PIN did not work. Ask the person who invited you for a new one."
INVITE = "test-invite"


def stamp(age_s: float = 0) -> str:
    """UTC ISO time the way JavaScript writes it, age_s seconds in the past."""
    when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_s)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z"

_SMALL = [p for p in range(3, 4000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


def _is_prime(n: int) -> bool:
    if any(n % p == 0 for p in _SMALL):
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d, r = d // 2, r + 1
    for _ in range(12):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int, e: int) -> int:
    while True:
        n = secrets.randbits(bits) | (3 << (bits - 2)) | 1  # top two bits set, so p*q has the full length
        if _is_prime(n) and math.gcd(n - 1, e) == 1:
            return n


class Key:
    """A throwaway test key. `public` is the shape of relay-pack\\activation_public.json."""

    def __init__(self, bits: int = 2048):
        e = 65537
        p = _prime(bits // 2, e)
        q = _prime(bits // 2, e)
        while q == p:
            q = _prime(bits // 2, e)
        self.n = p * q
        self.e = e
        self.d = pow(e, -1, (p - 1) * (q - 1))
        self.k = (self.n.bit_length() + 7) // 8
        self.public = {"n": format(self.n, "x"), "e": e}

    def sign_block(self, block: bytes) -> str:
        """Sign a raw encoded block (the tests use this to forge wrong padding)."""
        return base64.b64encode(pow(int.from_bytes(block, "big"), self.d, self.n).to_bytes(self.k, "big")).decode()

    def sign(self, payload: str) -> str:
        t = SHA256_PREFIX + hashlib.sha256(payload.encode("utf-8")).digest()
        return self.sign_block(b"\x00\x01" + b"\xff" * (self.k - len(t) - 3) + b"\x00" + t)

    def signed(self, body: dict) -> dict:
        payload = json.dumps(body, separators=(",", ":"))
        return {"payload": payload, "sig": self.sign(payload)}

    def receipt(self, pc: str, age_s: float = 0, **changes) -> dict:
        """An activation token dated age_s seconds ago (negative: in the future)."""
        return self.signed({"v": 1, "kind": "activation", "pc": pc, "invite": INVITE, "at": stamp(age_s), **changes})

    def check_reply(self, pc: str, nonce: str, state: str = "active", age_s: float = 0, **changes) -> dict:
        return self.signed({"v": 1, "kind": "check", "pc": pc, "invite": INVITE, "nonce": nonce, "state": state,
                            "at": stamp(age_s), **changes})


_KEYS: list[Key] = []


def key(index: int = 0) -> Key:
    """Cached throwaway keys, so each test run makes only as many as it needs."""
    while len(_KEYS) <= index:
        _KEYS.append(Key())
    return _KEYS[index]


class FakeService:
    """A local /activate and /check. GOOD_PIN gets a signed receipt; any other PIN is refused with plain words.
    /check answers with a signed reply carrying `state`. `reply` (pin, pc) and `check_reply` (request body) can be
    set to a function returning (status, body bytes or dict) to misbehave. `check_delay` makes /check slow."""

    def __init__(self, signing: Key):
        self.key = signing
        self.requests: list[dict] = []     # /activate only
        self.checks: list[dict] = []
        self.reply = None
        self.check_reply = None
        self.state = "active"
        self.check_delay = 0.0
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw)
                seen = {"path": self.path, "agent": self.headers.get("User-Agent"),
                        "type": self.headers.get("Content-Type"), "body": body}
                if self.path == "/check":
                    service.checks.append(seen)
                    time.sleep(service.check_delay)
                    if service.check_reply:
                        status, out = service.check_reply(body)
                    else:
                        status, out = 200, service.key.check_reply(body["pc"], body["nonce"], service.state,
                                                                   invite=body["invite"])
                    return self.answer(status, out)
                service.requests.append(seen)
                if service.reply:
                    status, out = service.reply(body.get("pin"), body.get("pc"))
                elif body.get("pin") in (GOOD_PIN, NEW_PIN):
                    status, out = 200, service.key.receipt(body.get("pc"))
                else:
                    status, out = 403, {"error": REFUSAL}
                self.answer(status, out)

            def answer(self, status, out):
                data = out if isinstance(out, bytes) else json.dumps(out).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:   # the caller gave up waiting
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/activate"
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()
        self._open = True

    def pins(self) -> list[str]:
        return [r["body"].get("pin") for r in self.requests]

    def close(self) -> None:
        if self._open:
            self._open = False
            self.httpd.shutdown()
            self.httpd.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
