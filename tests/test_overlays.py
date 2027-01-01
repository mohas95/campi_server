"""
The publish plugin's overlays: the song that's playing and the YouTube live chat
(plugins/publish/overlay.py, ytchat.py). No network: YouTube's pages are faked.
"""
import json
import time

import numpy as np
import pytest

from plugins.publish import overlay, ytchat

VIDEO = "dQw4w9WgXcQ"

CHAT_PAGE = """<html><script>ytcfg.set({"INNERTUBE_API_KEY":"KEY123",
"INNERTUBE_CONTEXT_CLIENT_VERSION":"2.20261201.01.00"});</script>
<script>window["ytInitialData"] = %s;</script></html>""" % json.dumps({"contents": {"liveChatRenderer": {
    "continuations": [{"invalidationContinuationData": {"continuation": "TOKEN1", "timeoutMs": 50}}],
    "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
        "id": "m1", "authorName": {"simpleText": "Alice"}, "authorExternalChannelId": "UCalice",
        "message": {"runs": [{"text": "hello "}, {"emoji": {"emojiId": "🌱", "shortcuts": [":seedling:"]}}]},
        "timestampUsec": "1767225600000000"}}}}]}}})

RESPONSE = {"continuationContents": {"liveChatContinuation": {
    "continuations": [{"timedContinuationData": {"continuation": "TOKEN2", "timeoutMs": 50}}],
    "actions": [
        {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
            "id": "m2", "authorName": {"simpleText": "Bob"}, "authorExternalChannelId": "UCbob",
            "message": {"runs": [{"text": "see www.spam.example now"}]}}}}},
        {"addChatItemAction": {"item": {"liveChatPaidMessageRenderer": {
            "id": "m3", "authorName": {"simpleText": "Cara"}, "purchaseAmountText": {"simpleText": "$5.00"},
            "message": {"runs": [{"text": "great stream"}]}}}}},
        {"markChatItemAsDeletedAction": {"targetItemId": "m1"}},
    ]}}}

LIVE_PAGE = ('<link rel="canonical" href="https://www.youtube.com/watch?v=%s">'
             '<script>var ytInitialPlayerResponse = {"videoDetails":{"isLiveNow":true}};</script>' % VIDEO)


class FakeResponse:
    def __init__(self, text=None, data=None):
        self.text, self._data = text, data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, live_page=LIVE_PAGE):
        self.posts = []
        self.gets = 0
        self.live_page = live_page

    def get(self, url, **kw):
        if url.endswith("/live"):
            return FakeResponse(self.live_page)
        assert url == ytchat.CHAT_PAGE.format(VIDEO)
        self.gets += 1
        return FakeResponse(CHAT_PAGE)

    def post(self, url, json=None, **kw):
        self.posts.append((url, json))
        if len(self.posts) == 1:
            return FakeResponse(data=RESPONSE)
        return FakeResponse(data={"continuationContents": {"liveChatContinuation": {
            "continuations": [{"timedContinuationData": {"continuation": "TOKEN3", "timeoutMs": 50}}]}}})


@pytest.mark.parametrize("text", [VIDEO, f"https://www.youtube.com/watch?v={VIDEO}&t=3", f"https://youtu.be/{VIDEO}",
                                  f"https://www.youtube.com/live/{VIDEO}?si=x", f"youtube.com/live_chat?v={VIDEO}"])
def test_video_links_are_understood(text):
    assert ytchat.video_id_from(text) == VIDEO


def test_not_a_video():
    assert ytchat.video_id_from("hello there") is None
    assert ytchat.video_id_from("") is None


def test_channels_are_understood():
    assert ytchat.channel_live_url("@mohas95") == "https://www.youtube.com/@mohas95/live"
    assert ytchat.channel_live_url("https://www.youtube.com/@mohas95/streams") == "https://www.youtube.com/@mohas95/live"
    cid = "UC" + "a" * 22
    assert ytchat.channel_live_url(cid) == f"https://www.youtube.com/channel/{cid}/live"
    assert ytchat.channel_live_url("nonsense") is None


def test_live_video_of_a_channel():
    assert ytchat.live_video_from_page(LIVE_PAGE) == VIDEO
    assert ytchat.live_video_from_page(LIVE_PAGE.replace("isLiveNow\":true", "isLiveNow\":false")) is None


def test_the_chat_page_is_read():
    ver, key, (token, wait), actions = ytchat.parse_chat_page(CHAT_PAGE)
    assert (ver, key, token) == ("2.20261201.01.00", "KEY123", "TOKEN1")
    (kind, m), = ytchat.parse_actions(actions)
    assert kind == "add" and m["author"] == "Alice" and m["text"] == "hello 🌱"
    assert m["parts"] == [("text", "hello "), ("text", "🌱")]


def test_no_chat():
    with pytest.raises(ytchat.ChatError):
        ytchat.parse_chat_page("<html>no chat here</html>")


def test_messages_deletions_and_super_chats():
    events, nxt = ytchat.parse_response(RESPONSE)
    assert nxt == ("TOKEN2", 0.05)
    assert [e[0] for e in events] == ["add", "add", "delete"]
    assert events[1][1]["amount"] == "$5.00"


def test_filters():
    m = {"author": "Bob", "text": "see www.spam.example now"}
    assert ytchat.filter_message(m, hide_links=True) == [("text", "see [link] now")]
    assert ytchat.filter_message(m, hide_links=False) == [("text", "see www.spam.example now")]
    assert ytchat.filter_message(m, blocked=["spam"]) is None
    assert ytchat.filter_message({"author": "BadName", "text": "hi"}, blocked=["badname"]) is None


def test_the_reader_follows_a_chat(monkeypatch):
    monkeypatch.setattr(ytchat, "MIN_WAIT", 0.01)
    session = FakeSession()
    reader = ytchat.ChatReader(log=lambda m: None, session=session)
    reader.set_source(f"https://youtu.be/{VIDEO}", "")
    deadline = time.time() + 5
    while time.time() < deadline and len(session.posts) < 2:
        time.sleep(0.02)
    st = reader.status()
    _, messages = reader.messages()
    reader.stop()
    assert [m["id"] for m in messages] == ["m2", "m3"]             # m1 was deleted
    url, body = session.posts[0]
    assert "key=KEY123" in url and body["continuation"] == "TOKEN1"
    assert session.posts[1][1]["continuation"] == "TOKEN2"
    assert st["video"] == VIDEO and st["state"] == "reading"
    assert session.gets == 1                                        # connected once


def test_the_reader_finds_the_channels_live_video(monkeypatch):
    monkeypatch.setattr(ytchat, "MIN_WAIT", 0.01)
    session = FakeSession()
    reader = ytchat.ChatReader(log=lambda m: None, session=session)
    reader.set_source("", "@mohas95")
    deadline = time.time() + 5
    while time.time() < deadline and not session.posts:
        time.sleep(0.02)
    st = reader.status()
    reader.stop()
    assert session.posts and st["video"] == VIDEO


def test_a_channel_that_isnt_live_waits(monkeypatch):
    session = FakeSession(live_page="<html>offline</html>")
    reader = ytchat.ChatReader(log=lambda m: None, session=session)
    reader.set_source("", "@mohas95")
    deadline = time.time() + 5
    while time.time() < deadline and reader.status()["state"] != "waiting":
        time.sleep(0.02)
    st = reader.status()
    reader.stop()
    assert st["state"] == "waiting" and "isn't live" in st["error"]


# ----------------------------------------------------------------------------- drawing
needs_pillow = pytest.mark.skipif(not overlay.available(), reason="Pillow not installed")


def _msgs(now):
    return [({"id": "1", "author": "Alice", "seen": now - 5}, "Look at that new leaf!"),
            ({"id": "2", "author": "Bob", "seen": now - 1, "amount": "$5.00"}, "a longer message " * 6)]


@needs_pillow
def test_overlays_are_drawn_in_their_corners():
    frame = np.zeros((720, 1280, 3), np.uint8)
    ov = overlay.Overlay()
    ov.configure(song_position="bottom-left", chat_position="top-right", chat_lines=6, chat_seconds=60,
                 chat_width=32, scale=100)
    now = time.time()
    out = ov.compose(frame, "Artist - Song", _msgs(now), now)
    assert frame.max() == 0                                         # the original is untouched
    assert out[600:, :400].max() > 0 and out[:300, 860:].max() > 0  # song bottom-left, chat top-right
    assert out[:300, :400].max() == 0 and out[500:, 860:].max() == 0


@needs_pillow
def test_composing_is_cached_per_frame():
    frame = np.zeros((360, 640, 3), np.uint8)
    ov = overlay.Overlay()
    ov.configure(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=60,
                 chat_width=32, scale=100)
    now = time.time()
    a = ov.compose(frame, "Song", _msgs(now), now)
    assert ov.compose(frame, "Song", _msgs(now), now) is a           # same frame, nothing new: reused
    b = ov.compose(frame.copy(), "Song", _msgs(now), now)             # a new frame: drawn again
    assert b is not a and np.array_equal(a, b)
    assert ov.compose(frame, "Other song", _msgs(now), now) is not a  # new song: drawn again


@needs_pillow
def test_messages_fade_and_go():
    frame = np.zeros((360, 640, 3), np.uint8)
    ov = overlay.Overlay()
    ov.configure(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=10,
                 chat_width=32, scale=100)
    now = time.time()
    msg = [({"id": "1", "author": "Alice", "seen": now}, "hello")]
    full = int(ov.compose(frame, None, msg, now).sum())
    fading = int(ov.compose(frame, None, msg, now + 9.5).sum())
    gone = ov.compose(frame, None, msg, now + 11)
    assert full > fading > 0 and gone is frame


@needs_pillow
def test_nothing_to_show_returns_the_frame():
    frame = np.zeros((360, 640, 3), np.uint8)
    ov = overlay.Overlay()
    ov.configure(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=60,
                 chat_width=32, scale=100)
    assert ov.compose(frame, None, []) is frame


# ----------------------------------------------------------------------------- in the publisher
@needs_pillow
def test_the_publisher_draws_the_overlays(client, app_module, monkeypatch):
    pub = app_module.plugins.records["publish"].instance
    monkeypatch.setattr(pub._chat, "configure", lambda configs: None)      # no real chat readers
    client.post("/plugins/publish", json={"settings": {"overlay_song": True, "overlay_chat": True,
                                                       "chat_video": VIDEO, "audio": "music"}})
    monkeypatch.setattr(pub, "_song_now", lambda: "Artist - Song")
    now = time.time()
    monkeypatch.setattr(pub._chat, "messages", lambda: (7, [
        {"id": "a", "author": "Alice", "text": "hi www.x.com", "seen": now},
        {"id": "b", "author": "Troll", "text": "badword here", "seen": now}]))
    client.post("/plugins/publish", json={"settings": {"chat_blocked_words": "badword"}})
    pub._overlay_cache.update(chat_v=None, song_t=0)
    frame = np.zeros((720, 1280, 3), np.uint8)
    out = pub._with_overlays(frame)
    assert out is not frame and out.max() > 0 and frame.max() == 0
    assert [m["id"] for m, _ in pub._overlay_cache["chat"]] == ["a"]        # the blocked one isn't shown
    assert pub._overlay_cache["chat"][0][1] == [("text", "hi [link]")]
    st = client.get("/plugins/publish").get_json()["status"]
    assert st["overlays"]["song"] is True
    client.post("/plugins/publish", json={"settings": {"overlay_song": False, "overlay_chat": False,
                                                       "chat_blocked_words": "", "chat_video": ""}})
    assert pub._with_overlays(frame) is frame


def test_a_broken_overlay_never_stops_the_stream(client, app_module, monkeypatch):
    pub = app_module.plugins.records["publish"].instance
    client.post("/plugins/publish", json={"settings": {"overlay_song": True}})
    monkeypatch.setattr(overlay, "available", lambda: True)
    monkeypatch.setattr(pub, "_song_now", lambda: 1 / 0)
    pub._overlay_cache.update(song_t=0, broken=False)
    frame = np.zeros((90, 160, 3), np.uint8)
    assert pub._with_overlays(frame) is frame
    assert pub._overlay_cache["broken"] is True
    client.post("/plugins/publish", json={"settings": {"overlay_song": False}})
    pub._overlay_cache["broken"] = False


def test_youtube_channel_emotes_become_pictures():
    msg = {"runs": [{"text": "hi "}, {"emoji": {"emojiId": "UCx/abc", "isCustomEmoji": True, "shortcuts": [":wave:"],
                                                "image": {"thumbnails": [{"url": "https://yt3.ggpht.com/a=w24"},
                                                                         {"url": "https://yt3.ggpht.com/a=w48"}]}}}]}
    assert ytchat._parts(msg) == [("text", "hi "), ("img", "https://yt3.ggpht.com/a=w48", ":wave:")]


# ----------------------------------------------------------------------------- look
def _png(colour):
    import io
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGBA", (40, 40), colour).save(b, "PNG")
    return b.getvalue()


@needs_pillow
def test_emotes_are_fetched_then_drawn(monkeypatch):
    cache = overlay.EmoteCache(fetch=lambda url: _png((255, 0, 0, 255)))
    monkeypatch.setattr(overlay, "EMOTES", cache)
    url = "https://static-cdn.jtvnw.net/emoticons/v2/25/default/dark/2.0"
    assert cache.get(url, 20) is None                                # not here yet: fetched in the background
    assert wait_until(lambda: cache.get(url, 20) is not None)
    assert cache.get(url, 20).size == (20, 20)
    assert cache.get("https://evil.example/x.png", 20) is None and not cache._pending   # other hosts: never fetched
    frame = np.zeros((360, 640, 3), np.uint8)
    ov = overlay.Overlay()
    ov.configure(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=0,
                 chat_width=40, scale=100, emotes=True)
    out = ov.compose(frame, None, [({"id": "1", "author": "a", "seen": time.time()}, [("img", url, "Kappa")])])
    assert (out[..., 2] > 200).any()                                  # the red emote is in the picture
    ov.configure(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=0,
                 chat_width=40, scale=100, emotes=False)
    out = ov.compose(frame, None, [({"id": "1", "author": "a", "seen": time.time()}, [("img", url, "Kappa")])])
    assert not ((out[..., 2] > 200) & (out[..., 0] < 50) & (out[..., 1] < 50)).any()   # off: its name instead


def wait_until(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@needs_pillow
def test_colours_and_opacity():
    frame = np.zeros((360, 640, 3), np.uint8)
    ov = overlay.Overlay()
    base = dict(song_position="bottom-left", chat_position="bottom-right", chat_lines=6, chat_seconds=0,
                chat_width=40, scale=100)
    ov.configure(**base, song_box=("#0000ff", 100))
    out = ov.compose(frame, "Song")
    assert (out[..., 0] == 255).any() and out[..., 2].max() <= 255       # a blue box (BGR)
    ov.configure(**base, song_box=("#0000ff", 0), text_color="#ff0000")
    out = ov.compose(frame, "Song")
    assert not (out[..., 0] > 200).any() and (out[..., 2] > 200).any()   # no box; red text


def test_colour_settings_are_checked(client):
    ok = client.post("/plugins/publish", json={"settings": {"chat_box_color": "#1E90ff", "chat_box_opacity": 40}})
    assert ok.status_code == 200
    for bad in ("red", "#fff", "1e90ff"):
        r = client.post("/plugins/publish", json={"settings": {"chat_box_color": bad}})
        assert r.status_code == 400 and "colour" in r.get_json()["error"]
    assert client.post("/plugins/publish", json={"settings": {"chat_box_opacity": 101}}).status_code == 400
    client.post("/plugins/publish", json={"settings": {"chat_box_color": "#000000", "chat_box_opacity": 60}})


def test_a_pattern_is_checked():
    from camera.pipeline_definition import coerce_param
    spec = {"type": "string", "default": "", "allow_empty": True, "pattern": r"[a-z]+", "pattern_hint": "letters only"}
    assert coerce_param("x", spec, "abc") == "abc" and coerce_param("x", spec, "") == ""
    with pytest.raises(ValueError, match="letters only"):
        coerce_param("x", spec, "abc1")


@needs_pillow
def test_the_emote_cache_stays_small(monkeypatch):
    import io
    from PIL import Image
    def big(url):
        b = io.BytesIO()
        Image.new("RGBA", (1000, 500), (255, 0, 0, 255)).save(b, "PNG")
        return b.getvalue()
    monkeypatch.setattr(overlay, "EMOTE_KEEP", 3)
    cache = overlay.EmoteCache(fetch=big)
    urls = [f"https://files.kick.com/emotes/{i}/fullsize" for i in range(5)]
    for u in urls[:3]:
        cache.get(u, 20)
    assert wait_until(lambda: all(cache.get(u, 20) is not None for u in urls[:3]))
    assert max(cache._img[urls[0]].size) <= overlay.EMOTE_MAX_SIDE               # stored small
    cache.get(urls[0], 20)                                                      # used again: kept longest
    for u in urls[3:]:
        cache.get(u, 20)
    assert wait_until(lambda: all(cache.get(u, 20) is not None for u in urls[3:]))
    assert len(cache._img) == 3 and urls[0] in cache._img and urls[1] not in cache._img
