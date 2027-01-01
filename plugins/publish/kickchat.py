"""
Reads a Kick channel's chat for the chat overlay: Kick's public chat feed (a Pusher websocket, the
one kick.com's own chat uses). Unofficial, no account needed.

The feed is per chatroom, which has a number. campi looks it up from the channel name
(kick.com/api/v2/channels/<name>), but Cloudflare often blocks that lookup from programs; then put
the chatroom number in chat_kick instead (see docs/STREAMING.md). Kick also changes the feed's
app key now and then: CAMPI_KICK_PUSHER_KEY overrides the built-in one.
"""
import json
import os
import re
import time

import requests

from .chat import ChatError, ChatSource
from .wsclient import WebSocket

PUSHER_KEY = os.environ.get("CAMPI_KICK_PUSHER_KEY", "32cbd69e4b950bf97679")
PUSHER_URL = "wss://ws-us2.pusher.com/app/{}?protocol=7&client=js&version=8.4.0&flash=false"
CHANNEL_API = "https://kick.com/api/v2/channels/{}"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0.0.0 Safari/537.36", "Accept": "application/json"}
PING_EVERY = 60.0             # s of quiet before asking the server if it's still there
EMOTE = re.compile(r"\[emote:(\d+):([^\]]+)\]")
EMOTE_URL = "https://files.kick.com/emotes/{}/fullsize"


def emote_parts(content):
    """Message parts: text, and ("img", url, name) for each [emote:id:name]."""
    parts, pos = [], 0
    for m in EMOTE.finditer(content):
        if m.start() > pos:
            parts.append(("text", content[pos:m.start()]))
        parts.append(("img", EMOTE_URL.format(m.group(1)), m.group(2)))
        pos = m.end()
    if pos < len(content):
        parts.append(("text", content[pos:]))
    return parts


def parse_channel(text):
    """("id", number) for a chatroom number, ("slug", name) for a channel name or kick.com link."""
    text = (text or "").strip().rstrip("/")
    if text.isdigit():
        return "id", int(text)
    m = re.search(r"kick\.com/([A-Za-z0-9_-]+)", text)
    name = (m.group(1) if m else text.lstrip("@")).lower()
    if re.fullmatch(r"[a-z0-9_-]{2,40}", name):
        return "slug", name
    return None


def message_events(event, data):
    """Chat events from one Pusher event."""
    if event == "App\\Events\\ChatMessageEvent":
        sender = data.get("sender") or {}
        badges = ((sender.get("identity") or {}).get("badges") or [])
        return [("add", {"id": data.get("id"),
                         "author": sender.get("username") or "?",
                         "author_id": str(sender.get("id") or sender.get("username")),
                         "text": EMOTE.sub(r"\2", data.get("content") or ""),
                         "parts": emote_parts(data.get("content") or ""),
                         "amount": None,
                         "owner": any(b.get("type") == "broadcaster" for b in badges)})]
    if event == "App\\Events\\MessageDeletedEvent":
        return [("delete", (data.get("message") or {}).get("id"))]
    if event == "App\\Events\\UserBannedEvent":
        return [("delete_author", str((data.get("user") or {}).get("id")))]
    if event == "App\\Events\\ChatroomClearEvent":
        return [("clear", None)]
    return []


class KickChat(ChatSource):
    """Follows one Kick chatroom. config: the channel name, a kick.com link, or the chatroom number."""

    platform = "kick"
    connect = staticmethod(WebSocket)            # replaced in the tests

    def _chatroom(self, config):
        parsed = parse_channel(config)
        if not parsed:
            raise ChatError(f"chat_kick isn't a Kick channel name or chatroom number: {config!r}")
        kind, value = parsed
        if kind == "id":
            return value, f"chatroom {value}"
        self._set(state="looking up the chatroom", error=None, where=value)
        r = requests.get(CHANNEL_API.format(value), headers=HEADERS, timeout=15)
        if r.status_code in (403, 429, 503):
            raise ChatError(f"Kick blocked the lookup of {value}'s chatroom (Cloudflare): put the "
                            f"chatroom number in chat_kick instead (see the streaming guide)")
        if r.status_code == 404:
            raise ChatError(f"there's no Kick channel called {value}")
        r.raise_for_status()
        room = (r.json().get("chatroom") or {}).get("id")
        if not room:
            raise ChatError(f"Kick didn't say which chatroom {value} has")
        return int(room), value

    def _read(self, config):
        room, where = self._chatroom(config)
        self._set(state="connecting", error=None, where=where)
        ws = self._closing(self.connect(PUSHER_URL.format(PUSHER_KEY), timeout=15))
        channel = f"chatrooms.{room}.v2"
        last, pinged = time.monotonic(), False
        while not self._changed(config):
            raw = ws.recv(timeout=1.0)
            if raw is None:
                quiet = time.monotonic() - last
                if quiet > PING_EVERY and not pinged:
                    ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                    pinged = True
                elif quiet > PING_EVERY + 30:
                    raise ChatError("no answer from Kick's chat: reconnecting")
                continue
            last, pinged = time.monotonic(), False
            msg = json.loads(raw)
            event = msg.get("event")
            data = msg.get("data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    data = {}
            data = data or {}
            if event == "pusher:connection_established":
                ws.send(json.dumps({"event": "pusher:subscribe", "data": {"auth": "", "channel": channel}}))
            elif event == "pusher_internal:subscription_succeeded":
                self._set(state="reading", where=where, error=None)
                self.log(f"chat overlay (Kick): reading {where}")
            elif event == "pusher:ping":
                ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
            elif event == "pusher:error":
                raise ChatError(f"Kick's chat feed: {data.get('message') or data}"
                                " (if this keeps happening, Kick may have changed its app key)")
            else:
                self._apply(message_events(event, data))
