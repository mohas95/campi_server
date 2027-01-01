"""
A small websocket client (RFC 6455, text messages), standard library only: enough for reading a
chat feed (Kick's). Used instead of a package so the publish plugin needs nothing more installed.
"""
import base64
import hashlib
import os
import socket
import ssl
import struct
from urllib.parse import urlsplit

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketError(Exception):
    pass


class WebSocket:
    def __init__(self, url, timeout=15, headers=None):
        u = urlsplit(url)
        if u.scheme not in ("ws", "wss"):
            raise WebSocketError(f"not a websocket URL: {url}")
        port = u.port or (443 if u.scheme == "wss" else 80)
        raw = socket.create_connection((u.hostname, port), timeout=timeout)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) \
            if u.scheme == "wss" else raw
        self._buf = b""
        key = base64.b64encode(os.urandom(16))
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        host = u.hostname + (f":{u.port}" if u.port else "")
        extra = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key.decode()}\r\n"
                           f"Sec-WebSocket-Version: 13\r\n{extra}\r\n").encode())
        head = self._read_until(b"\r\n\r\n").decode("latin-1")
        status = head.split("\r\n", 1)[0]
        if " 101 " not in status + " ":
            raise WebSocketError(f"the server refused the websocket: {status}")
        accept = base64.b64encode(hashlib.sha1(key + GUID).digest()).decode()
        if f"sec-websocket-accept: {accept.lower()}" not in head.lower():
            raise WebSocketError("the server's websocket handshake didn't match")

    def _read_until(self, marker):
        while marker not in self._buf:
            data = self.sock.recv(4096)
            if not data:
                raise WebSocketError("connection closed during the handshake")
            self._buf += data
        head, _, self._buf = self._buf.partition(marker)
        return head

    def _read(self, n):
        while len(self._buf) < n:
            data = self.sock.recv(max(4096, n - len(self._buf)))
            if not data:
                raise WebSocketError("connection closed")
            self._buf += data
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(head + mask + masked)

    def send(self, text):
        self._send_frame(0x1, text.encode())

    def recv(self, timeout=None):
        """The next text message, or None if nothing came within `timeout` seconds."""
        self.sock.settimeout(timeout)
        parts = []
        while True:
            try:
                b1, b2 = self._read(2)
            except socket.timeout:
                if parts:
                    self.sock.settimeout(None)         # in the middle of a message: finish it
                    continue
                return None
            fin, opcode, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:                          # ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:                          # pong
                continue
            if opcode == 0x8:                          # close
                raise WebSocketError("the server closed the websocket")
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        self.sock.close()
