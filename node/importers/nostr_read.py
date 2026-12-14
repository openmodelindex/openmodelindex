"""A small read-only Nostr relay client (NIP-01 REQ, EVENT, EOSE, CLOSE) over WebSocket (RFC 6455).

Python standard library only. It exists because the importers must read a foreign relay without
any write path and with hard bounds, and because `nak req` silently dropped about two of every
five events of relay.nostrface.co in a test (the large ones), which would lose data unnoticed.

What it can send: the WebSocket handshake, ["REQ", ...], ["CLOSE", ...], pong and close frames.
It has no way to send EVENT, AUTH or COUNT: send() refuses every other message type. It never
authenticates. Every read is bounded by a per-message size, a per-subscription event count, a
socket timeout and an overall deadline.
"""

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import time
import urllib.parse

ALLOWED_SEND = ("REQ", "CLOSE")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_HANDSHAKE = 16 * 1024


class RelayError(Exception):
    """The relay could not be read (connection, protocol, limits or deadline)."""


def check_relay_url(url):
    """Reason the relay URL is refused, or None. Only wss:// with a host name, no credentials, no
    query or fragment."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return "not a URL"
    if u.scheme != "wss":
        return "only wss:// relays are read"
    if not u.hostname or u.username or u.password or u.query or u.fragment:
        return "relay URL needs a host and no credentials, query or fragment"
    try:
        port = u.port
    except ValueError:
        return "invalid port"
    if port not in (None, 443) and not (1024 <= port <= 65535):
        return "unusual port"
    return None


class Connection:
    """One read-only connection. Use as a context manager."""

    def __init__(self, url, timeout=20.0, deadline=None, max_message=128 * 1024, sock_factory=None):
        why = check_relay_url(url)
        if why:
            raise RelayError("refusing relay %s: %s" % (url[:120], why))
        self.url = url
        self.timeout = timeout
        self.deadline = deadline
        self.max_message = max_message
        self.bytes_read = 0
        self.byte_limit = None      # set by req(): checked on every read, also inside a large frame
        self.stop = None            # set by req(): a callable; true stops the read
        self._sock_factory = sock_factory
        self.sock = None
        self.buf = b""
        self._sub = 0

    # ------------------------------------------------ connection

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def _left(self):
        if self.deadline is None:
            return self.timeout
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise RelayError("time budget for reading the relay is used up")
        return min(self.timeout, left)

    def open(self):
        u = urllib.parse.urlsplit(self.url)
        host, port = u.hostname, u.port or 443
        path = (u.path or "/")
        try:
            if self._sock_factory is not None:
                self.sock = self._sock_factory(host, port, self._left())
            else:
                raw = socket.create_connection((host, port), timeout=self._left())
                self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n"
                   "User-Agent: omi-import-archive (read-only; metadata only)\r\n\r\n") % (path, host, key)
            self.sock.settimeout(self._left())
            self.sock.sendall(req.encode("ascii"))
            while b"\r\n\r\n" not in self.buf:
                if len(self.buf) > MAX_HANDSHAKE:
                    raise RelayError("handshake answer too long")
                self._recv()
        except (OSError, ssl.SSLError) as e:
            self.close()
            raise RelayError("cannot connect to %s: %s" % (self.url, e))
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        if not lines or " 101 " not in lines[0] + " ":
            self.close()
            raise RelayError("relay refused the WebSocket upgrade: %s" % lines[0][:120] if lines else "")
        hdr = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        want = base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")
        if hdr.get("sec-websocket-accept") != want:
            self.close()
            raise RelayError("relay sent a wrong Sec-WebSocket-Accept")

    def close(self):
        if self.sock is not None:
            try:
                self._frame(0x8, b"")
            except (OSError, RelayError):
                pass
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    # ------------------------------------------------ frames

    def _recv(self):
        # Short socket timeouts, so a stop request is seen within about a second even while waiting.
        waited = 0.0
        while True:
            if self.stop is not None and self.stop():
                raise RelayError("stop requested")
            step = min(1.0, self._left())
            self.sock.settimeout(step)
            try:
                d = self.sock.recv(65536)
                break
            except socket.timeout:
                waited += step
                if waited >= self.timeout:
                    raise RelayError("relay did not answer within %.0fs" % self.timeout)
            except (OSError, ssl.SSLError) as e:
                raise RelayError("connection error: %s" % e)
        if not d:
            raise RelayError("relay closed the connection")
        self.bytes_read += len(d)
        if self.byte_limit is not None and self.bytes_read > self.byte_limit:
            raise RelayError("byte budget of %d bytes for reading the relay is used up" % self.byte_limit)
        self.buf += d

    def _need(self, n):
        while len(self.buf) < n:
            self._recv()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _frame(self, opcode, data):
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x80 | opcode])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        try:
            self.sock.settimeout(self._left())
            self.sock.sendall(hdr + mask + masked)
        except (OSError, ssl.SSLError) as e:
            raise RelayError("connection error: %s" % e)

    def send(self, msg):
        """Send one Nostr client message. Only REQ and CLOSE exist here: this client cannot write."""
        if not isinstance(msg, list) or not msg or msg[0] not in ALLOWED_SEND:
            raise RelayError("this client only sends REQ and CLOSE")
        self._frame(0x1, json.dumps(msg, separators=(",", ":")).encode("utf-8"))

    def message(self):
        """The next text message (str). Answers pings, skips oversized messages (returns None)."""
        parts, size, skip, started = [], 0, False, False
        while True:
            if self.stop is not None and self.stop():
                raise RelayError("stop requested")
            b0, b1 = self._need(2)
            if b1 & 0x80:
                raise RelayError("relay sent a masked frame")
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._need(8))[0]
            op = b0 & 0x0F
            if op >= 0x8:                       # control frames: at most 125 bytes, never fragmented
                if n > 125:
                    raise RelayError("oversized control frame")
                data = self._need(n)
                if op == 0x8:
                    raise RelayError("relay closed the connection")
                if op == 0x9:
                    self._frame(0xA, data)
                continue
            if started and op != 0x0:
                raise RelayError("relay interleaved a new message into a fragmented one")
            if not started and op == 0x0:
                raise RelayError("relay sent a continuation frame without a message")
            started = True
            size += n
            if size > self.max_message:
                skip = True
            # Read (and drop) the payload in bounded pieces so an oversized message costs no memory.
            left = n
            while left:
                chunk = self._need(min(left, 1 << 20))
                left -= len(chunk)
                if not skip:
                    parts.append(chunk)
            if b0 & 0x80:
                if skip:
                    return None
                try:
                    return b"".join(parts).decode("utf-8")
                except UnicodeDecodeError:
                    raise RelayError("relay sent invalid UTF-8")

    def req(self, filt, max_events, max_bytes=None, stop=None):
        """Run one subscription to EOSE. Returns {"events": [(event text, parsed event)], "oversized": n,
        "over_cap": n, "notices": [...]}. The event text is the event object exactly as the relay
        serialized it. Events past max_events are read and dropped (counted in over_cap).
        max_bytes: a limit on bytes_read (the whole connection); past it, RelayError("byte budget ...").
        Kept memory is at most max_events x max_message. stop(): checked at every message; true raises
        RelayError("stop requested")."""
        self._sub += 1
        sub = "omi%d" % self._sub
        self.byte_limit = max_bytes
        self.stop = stop
        self.send(["REQ", sub, filt])
        out, oversized, over_cap, notices = [], 0, 0, []
        try:
            while True:
                text = self.message()
                if text is None:
                    oversized += 1
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    raise RelayError("relay sent invalid JSON")
                if not isinstance(msg, list) or not msg or not isinstance(msg[0], str):
                    raise RelayError("relay sent a malformed message")
                kind = msg[0]
                if kind == "EVENT" and len(msg) == 3 and msg[1] == sub:
                    if len(out) >= max_events:
                        over_cap += 1
                        continue
                    out.append((_event_text(text), msg[2]))
                elif kind == "EOSE" and len(msg) >= 2 and msg[1] == sub:
                    return {"events": out, "oversized": oversized, "over_cap": over_cap, "notices": notices}
                elif kind == "CLOSED" and len(msg) >= 2 and msg[1] == sub:
                    raise RelayError("relay closed the subscription: %s" % str(msg[2:3])[:200])
                elif kind == "NOTICE" and len(notices) < 5:
                    notices.append(str(msg[1:2])[:200])
                # AUTH challenges, OK and other subscriptions are ignored: this client never answers them.
        finally:
            try:
                self.send(["CLOSE", sub])
            except RelayError:
                pass


def _event_text(msg_text):
    """The third element of ["EVENT", sub, {...}] as the relay wrote it (no re-serialization)."""
    i = msg_text.find("{")
    j = msg_text.rfind("}")
    if i < 0 or j < i:
        return ""
    return msg_text[i:j + 1]
