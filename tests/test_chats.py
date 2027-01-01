"""
The chat readers for the chat overlay (plugins/publish/chat.py, twitchchat.py, kickchat.py,
fbchat.py, wsclient.py), against local stand-ins for the platforms' servers: no network.
"""
import base64
import hashlib
import json
import re
import socket
import struct
import threading
import time

import pytest

from plugins.publish import chat, fbchat, kickchat, twitchchat, wsclient


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def listener():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    return srv, srv.getsockname()[1]


# ----------------------------------------------------------------------------- Twitch
TAGS = ("@badge-info=;badges=broadcaster/1;color=#FF0000;display-name=MoHas;id=abc-1;"
        "room-id=1;user-id=42;bits=100")


def test_twitch_lines_are_parsed():
    (kind, m), = twitchchat.events_of(f"{TAGS} :mohas!mohas@mohas.tmi.twitch.tv PRIVMSG #mohas :hello there")
    assert kind == "add" and m["author"] == "MoHas" and m["text"] == "hello there"
    assert m["owner"] is True and m["amount"] == "100 bits" and m["id"] == "abc-1"
    (_, me), = twitchchat.events_of("@id=x2;display-name=Bob :bob!b@b PRIVMSG #c :\x01ACTION waves\x01")
    assert me["text"] == "waves"
    assert twitchchat.events_of("@target-msg-id=abc-1 :tmi.twitch.tv CLEARMSG #c :hello") == [("delete", "abc-1")]
    assert twitchchat.events_of("@target-user-id=42 :tmi.twitch.tv CLEARCHAT #c :mohas") == [("delete_author", "42")]
    assert twitchchat.events_of(":tmi.twitch.tv CLEARCHAT #c") == [("clear", None)]


@pytest.mark.parametrize("text,name", [("MoHas95", "mohas95"), ("#mohas95", "mohas95"),
                                       ("https://www.twitch.tv/mohas95", "mohas95"), ("no way!", None)])
def test_twitch_channel_names(text, name):
    assert twitchchat.channel_name(text) == name


def test_twitch_reader_against_a_local_server(monkeypatch):
    srv, port = listener()
    monkeypatch.setattr(twitchchat, "HOST", "127.0.0.1")
    monkeypatch.setattr(twitchchat, "PORT", port)
    monkeypatch.setattr(twitchchat, "TLS", False)
    got = {}

    def server():
        c, _ = srv.accept()
        buf = b""
        while b"JOIN #mohas95\r\n" not in buf:
            buf += c.recv(4096)
        got["login"] = buf.decode()
        c.sendall(b":tmi.twitch.tv ROOMSTATE #mohas95\r\n")
        c.sendall(f"{TAGS} :mohas!m@m PRIVMSG #mohas95 :first\r\n".encode())
        c.sendall(b"@id=abc-2;display-name=Bob;user-id=7 :bob!b@b PRIVMSG #mohas95 :second\r\n")
        c.sendall(b"@target-msg-id=abc-1 :tmi.twitch.tv CLEARMSG #mohas95 :first\r\n")
        c.sendall(b"PING :tmi.twitch.tv\r\n")
        buf = b""
        while b"PONG" not in buf:
            buf += c.recv(4096)
        got["pong"] = buf.decode()
        time.sleep(1)
        c.close()

    threading.Thread(target=server, daemon=True).start()
    reader = twitchchat.TwitchChat(log=lambda m: None)
    reader.configure("https://twitch.tv/MoHas95")
    assert wait_for(lambda: "pong" in got)
    st = reader.status()
    _, msgs = reader.messages()
    reader.stop()
    srv.close()
    assert "NICK justinfan" in got["login"] and "CAP REQ :twitch.tv/tags twitch.tv/commands" in got["login"]
    assert got["pong"].startswith("PONG :tmi.twitch.tv")
    assert st["state"] == "reading" and st["where"] == "mohas95"
    assert [m["text"] for m in msgs] == ["second"] and msgs[0]["platform"] == "twitch"


# ----------------------------------------------------------------------------- websocket + Kick
class ServerSide:
    """The server end of a websocket, for tests."""

    def __init__(self, conn):
        self.c = conn
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(4096)
        key = re.search(rb"Sec-WebSocket-Key: (\S+)", req).group(1)
        accept = base64.b64encode(hashlib.sha1(key + wsclient.GUID).digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        self.request = req.decode()

    def send(self, text, opcode=0x1):
        data = text.encode() if isinstance(text, str) else text
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([n]) if n < 126 else (bytes([126]) + struct.pack(">H", n) if n < 65536
                                             else bytes([127]) + struct.pack(">Q", n))
        self.c.sendall(head + data)

    def recv(self):
        def read(k):
            out = b""
            while len(out) < k:
                out += self.c.recv(k - len(out))
            return out
        b1, b2 = read(2)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", read(8))[0]
        mask = read(4)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(read(n)))
        return b1 & 0x0F, payload


def test_websocket_client_basics():
    srv, port = listener()
    result = {}

    def server():
        c, _ = srv.accept()
        s = ServerSide(c)
        result["request"] = s.request
        s.send("small")
        s.send("x" * 300)                       # 16-bit length
        s.send("y" * 70000)                     # 64-bit length
        s.send(b"hi", opcode=0x9)               # ping: the client must answer pong
        result["frames"] = {s.recv(), s.recv()}  # the pong and the client's message, either order
        s.send(b"", opcode=0x8)

    threading.Thread(target=server, daemon=True).start()
    ws = wsclient.WebSocket(f"ws://127.0.0.1:{port}/app/key?protocol=7", timeout=5)
    assert ws.recv(2) == "small"
    assert ws.recv(2) == "x" * 300
    assert ws.recv(2) == "y" * 70000
    ws.send("hello server")
    with pytest.raises(wsclient.WebSocketError):
        ws.recv(2)
    ws.close()
    srv.close()
    assert "GET /app/key?protocol=7 HTTP/1.1" in result["request"]
    assert result["frames"] == {(0xA, b"hi"), (0x1, b"hello server")}


def test_kick_channels_and_events():
    assert kickchat.parse_channel("1220770") == ("id", 1220770)
    assert kickchat.parse_channel("https://kick.com/SomeStreamer") == ("slug", "somestreamer")
    assert kickchat.parse_channel("!!") is None
    data = {"id": "k1", "content": "hi [emote:37226:KEKW] there",
            "sender": {"id": 5, "username": "viewer", "identity": {"badges": [{"type": "broadcaster"}]}}}
    (kind, m), = kickchat.message_events("App\\Events\\ChatMessageEvent", data)
    assert m["text"] == "hi KEKW there" and m["owner"] is True and m["author_id"] == "5"
    assert kickchat.message_events("App\\Events\\MessageDeletedEvent", {"message": {"id": "k1"}}) == [("delete", "k1")]


def test_kick_reader_against_a_local_feed(monkeypatch):
    srv, port = listener()
    monkeypatch.setattr(kickchat, "PUSHER_URL", f"ws://127.0.0.1:{port}/app/{{}}?protocol=7")
    got = {}

    def server():
        c, _ = srv.accept()
        s = ServerSide(c)
        s.send(json.dumps({"event": "pusher:connection_established",
                           "data": json.dumps({"socket_id": "1.2", "activity_timeout": 120})}))
        got["subscribe"] = json.loads(s.recv()[1])
        s.send(json.dumps({"event": "pusher_internal:subscription_succeeded", "channel": "chatrooms.99.v2"}))
        for i in (1, 2):
            s.send(json.dumps({"event": "App\\Events\\ChatMessageEvent", "channel": "chatrooms.99.v2",
                               "data": json.dumps({"id": f"k{i}", "content": f"message {i}",
                                                   "sender": {"id": i, "username": f"user{i}"}})}))
        s.send(json.dumps({"event": "App\\Events\\MessageDeletedEvent",
                           "data": json.dumps({"id": "d", "message": {"id": "k1"}})}))
        s.send(json.dumps({"event": "pusher:ping", "data": {}}))
        got["pong"] = json.loads(s.recv()[1])
        time.sleep(1)

    threading.Thread(target=server, daemon=True).start()
    reader = kickchat.KickChat(log=lambda m: None)
    reader.configure("99")
    assert wait_for(lambda: "pong" in got)
    st = reader.status()
    _, msgs = reader.messages()
    reader.stop()
    srv.close()
    assert got["subscribe"] == {"event": "pusher:subscribe", "data": {"auth": "", "channel": "chatrooms.99.v2"}}
    assert got["pong"]["event"] == "pusher:pong"
    assert st["state"] == "reading"
    assert [m["text"] for m in msgs] == ["message 2"] and msgs[0]["platform"] == "kick"


# ----------------------------------------------------------------------------- Facebook
class FakeStream:
    status_code = 200

    def __init__(self, lines):
        self.lines = lines
        self.closed = False

    def iter_lines(self, decode_unicode=True):
        yield from self.lines
        while not self.closed:
            time.sleep(0.05)
            yield ": ping"

    def close(self):
        self.closed = True


class FakeGraph:
    def __init__(self, live=True, error=None):
        self.live, self.error, self.calls = live, error, []

    def get(self, url, params=None, stream=False, **kw):
        self.calls.append((url, params))
        if stream:
            return FakeStream(["data: " + json.dumps({"id": "c1", "message": "hello from facebook",
                                                      "from": {"id": "9", "name": "Jane"}})])
        data = {"error": self.error} if self.error else {"data": [{"id": "777", "status": "LIVE"}] if self.live else []}

        class R:
            status_code = 200

            def json(self):
                return data

            def raise_for_status(self):
                pass
        return R()


def test_facebook_reader_reads_the_live_comments():
    graph = FakeGraph()
    reader = fbchat.FacebookChat(log=lambda m: None, session=graph)
    reader.configure(("mypage", "TOKEN"))
    assert wait_for(lambda: reader.messages()[1])
    st = reader.status()
    _, msgs = reader.messages()
    reader.stop()
    assert msgs[0]["author"] == "Jane" and msgs[0]["text"] == "hello from facebook"
    assert st["state"] == "reading" and st["where"] == "777"
    url, params = graph.calls[0]
    assert url.endswith("/mypage/live_videos") and params["access_token"] == "TOKEN"
    assert graph.calls[1][0] == "https://streaming-graph.facebook.com/777/live_comments"


@pytest.mark.parametrize("graph,config,expect", [
    (FakeGraph(live=False), ("mypage", "TOKEN"), "no live video"),
    (FakeGraph(error={"message": "Error validating access token", "code": 190}), ("mypage", "T"), "expired"),
    (FakeGraph(), ("mypage", ""), "facebook_chat_token"),
])
def test_facebook_problems_are_explained(graph, config, expect):
    reader = fbchat.FacebookChat(log=lambda m: None, session=graph)
    reader.configure(config)
    assert wait_for(lambda: reader.status()["state"] == "waiting")
    st = reader.status()
    reader.stop()
    assert expect in st["error"]


# ----------------------------------------------------------------------------- the hub
class FakeSource(chat.ChatSource):
    def __init__(self, platform):
        super().__init__(log=lambda m: None)
        self.platform = platform

    def _read(self, config):
        self._set(state="reading", where=config)
        while not self._changed(config):
            self._wait(0.05)


def test_the_hub_combines_the_platforms():
    hub = chat.ChatHub(sources={"youtube": FakeSource("youtube"), "twitch": FakeSource("twitch")})
    hub.configure({"youtube": "v", "twitch": "c"})
    yt, tw = hub.sources["youtube"], hub.sources["twitch"]
    yt._apply([("add", {"id": "1", "author": "a", "text": "first"})])
    time.sleep(0.01)
    tw._apply([("add", {"id": "2", "author": "b", "text": "second"})])
    time.sleep(0.01)
    yt._apply([("add", {"id": "3", "author": "c", "text": "third"})])
    v1, msgs = hub.messages()
    assert [(m["platform"], m["text"]) for m in msgs] == [("youtube", "first"), ("twitch", "second"), ("youtube", "third")]
    assert hub.messages()[0] == v1                                  # nothing new: same version
    assert wait_for(lambda: set(hub.status()) == {"youtube", "twitch"})
    hub.configure({"youtube": "v"})                                  # Twitch no longer set: stopped
    assert set(hub.status()) == {"youtube"}
    assert [m["platform"] for m in hub.messages()[1]] == ["youtube", "youtube"]
    hub.stop()
    assert hub.status() == {} and hub.messages()[1] == []


# ----------------------------------------------------------------------------- emotes
def test_twitch_emotes_become_pictures():
    (_, m), = twitchchat.events_of("@emotes=25:0-4,9-13;id=e1;display-name=A :a!a@a PRIVMSG #c :Kappa hi Kappa")
    url = twitchchat.EMOTE_URL.format("25")
    assert m["parts"] == [("img", url, "Kappa"), ("text", " hi "), ("img", url, "Kappa")]
    (_, m), = twitchchat.events_of("@emotes=;id=e2 :a!a@a PRIVMSG #c :plain")
    assert m["parts"] == [("text", "plain")]


def test_kick_emotes_become_pictures():
    data = {"id": "k9", "content": "hi [emote:37226:KEKW]", "sender": {"id": 1, "username": "u"}}
    (_, m), = kickchat.message_events("App\\Events\\ChatMessageEvent", data)
    assert m["text"] == "hi KEKW"
    assert m["parts"] == [("text", "hi "), ("img", "https://files.kick.com/emotes/37226/fullsize", "KEKW")]


def test_filtering_keeps_emotes():
    m = {"author": "a", "text": "see www.x.com Kappa",
         "parts": [("text", "see www.x.com "), ("img", "https://u", "Kappa")]}
    assert chat.filter_message(m) == [("text", "see [link] "), ("img", "https://u", "Kappa")]
    assert chat.filter_message({"author": "a", "text": "Kappa", "parts": [("img", "https://u", "Kappa")]}) \
        == [("img", "https://u", "Kappa")]
