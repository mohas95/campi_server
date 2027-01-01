"""
Reads a Twitch channel's chat for the chat overlay, with Twitch's official chat server (IRC over
TLS) and an anonymous read-only login ("justinfan" + a number): no account, token or quota.

Messages carry tags (display name, id, colour, badges, bits). A message deleted by a moderator
(CLEARMSG) or a user timed out or banned (CLEARCHAT) disappears from the overlay too.
"""
import random
import re
import socket
import ssl
import time

from .chat import ChatError, ChatSource

HOST, PORT, TLS = "irc.chat.twitch.tv", 6697, True     # module values so the tests can use a local server
IDLE = 360.0                  # s without any data (Twitch pings every ~5 minutes): reconnect
CHANNEL = re.compile(r"^[a-z0-9_]{3,25}$")


def channel_name(text):
    """A channel name from "name", "#name", "@name" or a twitch.tv link. None if it isn't one."""
    text = (text or "").strip().lower()
    m = re.search(r"twitch\.tv/([a-z0-9_]+)", text)
    name = m.group(1) if m else text.lstrip("#@")
    return name if CHANNEL.match(name) else None


def _unescape(v):
    return (v.replace("\\s", " ").replace("\\:", ";").replace("\\\\", "\\")
             .replace("\\r", "\r").replace("\\n", "\n"))


def parse_line(line):
    """(tags dict, prefix, command, params list, trailing text) of one IRC line."""
    tags = {}
    if line.startswith("@"):
        raw, _, line = line[1:].partition(" ")
        for kv in raw.split(";"):
            k, _, v = kv.partition("=")
            tags[k] = _unescape(v)
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    trailing = None
    if " :" in line:
        line, _, trailing = line.partition(" :")
    parts = line.split()
    return tags, prefix, (parts[0] if parts else ""), parts[1:], trailing


EMOTE_URL = "https://static-cdn.jtvnw.net/emoticons/v2/{}/default/dark/2.0"


def emote_parts(text, emotes_tag):
    """Message parts from the "emotes" tag ("25:0-4,12-16/1902:6-10": emote id, then character
    ranges in the message)."""
    spans = []
    for item in (emotes_tag or "").split("/"):
        eid, _, ranges = item.partition(":")
        for rng in ranges.split(","):
            a, _, b = rng.partition("-")
            if eid and a.isdigit() and b.isdigit():
                spans.append((int(a), int(b), eid))
    parts, pos = [], 0
    for a, b, eid in sorted(spans):
        if a < pos or b >= len(text):
            continue
        if a > pos:
            parts.append(("text", text[pos:a]))
        parts.append(("img", EMOTE_URL.format(eid), text[a:b + 1]))
        pos = b + 1
    if pos < len(text):
        parts.append(("text", text[pos:]))
    return parts


def events_of(line):
    """Chat events from one IRC line (see chat.ChatSource._apply)."""
    tags, prefix, cmd, params, text = parse_line(line)
    if cmd == "PRIVMSG" and text is not None:
        if text.startswith("\x01ACTION ") and text.endswith("\x01"):
            text = text[8:-1]                                   # /me
        user = prefix.split("!", 1)[0]
        badges = tags.get("badges", "")
        bits = tags.get("bits")
        return [("add", {"id": tags.get("id") or f"{user}:{time.time()}",
                         "author": tags.get("display-name") or user,
                         "author_id": tags.get("user-id") or user,
                         "text": text,
                         "parts": emote_parts(text, tags.get("emotes")),
                         "amount": f"{bits} bits" if bits else None,
                         "owner": "broadcaster/" in badges})]
    if cmd == "CLEARMSG" and tags.get("target-msg-id"):
        return [("delete", tags["target-msg-id"])]
    if cmd == "CLEARCHAT":
        if tags.get("target-user-id"):
            return [("delete_author", tags["target-user-id"])]
        return [("clear", None)]                                # the whole chat was cleared
    return []


class TwitchChat(ChatSource):
    """Follows one Twitch channel's chat. config: the channel name (or link)."""

    platform = "twitch"

    def _read(self, config):
        name = channel_name(config)
        if not name:
            raise ChatError(f"chat_twitch isn't a Twitch channel name: {config!r}")
        self._set(state="connecting", error=None, where=name)
        raw = socket.create_connection((HOST, PORT), timeout=15)
        sock = ssl.create_default_context().wrap_socket(raw, server_hostname=HOST) if TLS else raw
        self._closing(sock)
        sock.settimeout(1.0)
        nick = f"justinfan{random.randint(10000, 99999)}"
        sock.sendall(("CAP REQ :twitch.tv/tags twitch.tv/commands\r\n"
                      f"PASS SCHMOOPIIE\r\nNICK {nick}\r\nJOIN #{name}\r\n").encode())
        buf, last = b"", time.monotonic()
        while not self._changed(config):
            try:
                data = sock.recv(65536)
            except socket.timeout:
                if time.monotonic() - last > IDLE:
                    raise ChatError("no data from Twitch for a while: reconnecting")
                continue
            if not data:
                raise ChatError("Twitch closed the connection")
            last = time.monotonic()
            buf += data
            *lines, buf = buf.split(b"\r\n")
            for raw_line in lines:
                line = raw_line.decode("utf-8", "replace")
                if line.startswith("PING"):
                    sock.sendall(("PONG" + line[4:] + "\r\n").encode())
                    continue
                _, _, cmd, params, text = parse_line(line)
                if cmd in ("ROOMSTATE", "366"):                 # joined
                    if self.state.get("state") != "reading":
                        self._set(state="reading", where=name, error=None)
                        self.log(f"chat overlay (Twitch): reading #{name}")
                elif cmd == "RECONNECT":
                    raise ChatError("Twitch asked to reconnect")
                elif cmd == "NOTICE" and text and "suspended" in text.lower():
                    raise ChatError(f"#{name}: {text}")
                else:
                    self._apply(events_of(line))
