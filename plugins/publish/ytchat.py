"""
Reads a YouTube live chat without signing in, for the chat overlay.

Unofficial: it reads the public chat the way YouTube's own chat page does (the page at
youtube.com/live_chat, then the same "get_live_chat" requests the page makes), not through the
YouTube Data API, so it needs no Google account or API quota. If YouTube changes how that page
works, this stops finding messages; the overlay then shows nothing and the panel says why.

Which video: a link or ID from the settings, or, when that's empty, the channel's current live
video (youtube.com/@handle/live). With two streams live on one channel, set the video: which one
/live picks is YouTube's choice.
"""
import json
import re
import threading
import time
from collections import deque

import requests

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"}
COOKIES = {"CONSENT": "YES+cb", "SOCS": "CAI"}     # skip the EU cookie-consent page
CHAT_PAGE = "https://www.youtube.com/live_chat?is_popout=1&v={}"
CHAT_API = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?prettyPrint=false"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MIN_WAIT, MAX_WAIT = 1.0, 10.0          # s between requests (YouTube says how long: timeoutMs)
RECHECK_LIVE = 300.0                    # s: with a channel, look for a newer live video this often
BACKOFF = [5, 10, 30, 60, 120, 300]     # s after errors
KEEP = 50                               # messages kept
LINK = re.compile(r"(https?://|www\.)\S+|\b[\w-]+\.(com|net|org|io|gg|tv|ly|me|co)(/\S*)?\b", re.I)


class ChatError(Exception):
    pass


# --------------------------------------------------------------------------- which video
def video_id_from(text):
    """A video ID from a link (watch?v=, youtu.be/, /live/, /shorts/, live_chat?v=) or an ID.
    None if there's none."""
    text = (text or "").strip()
    if VIDEO_ID.match(text):
        return text
    m = re.search(r"(?:[?&]v=|youtu\.be/|/live/|/shorts/|/embed/)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])", text)
    return m.group(1) if m else None


def channel_live_url(text):
    """The channel's /live page for "@handle", a channel link or a channel ID. None if it isn't one."""
    text = (text or "").strip().rstrip("/")
    if not text:
        return None
    if text.startswith("@"):
        return f"https://www.youtube.com/{text}/live"
    if re.match(r"^UC[A-Za-z0-9_-]{22}$", text):
        return f"https://www.youtube.com/channel/{text}/live"
    m = re.search(r"youtube\.com/(@[^/?#]+|channel/UC[A-Za-z0-9_-]{22}|c/[^/?#]+|user/[^/?#]+)", text)
    if m:
        return f"https://www.youtube.com/{m.group(1)}/live"
    return None


def live_video_from_page(html):
    """The video ID a channel's /live page points to if it's live now, else None."""
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"', html)
    if not m:
        return None
    if '"isLiveNow":true' not in html and '"isLive":true' not in html:
        return None          # the channel's latest or upcoming stream, not a live one
    return m.group(1)


# --------------------------------------------------------------------------- the chat page
def _find_json(html, name):
    """The JSON object assigned to `name` in a page's scripts (e.g. ytInitialData)."""
    m = re.search(r"(?:window\[\"%s\"\]|var %s|%s)\s*=\s*" % (name, name, name), html)
    if not m:
        return None
    start = html.find("{", m.end() - 1)
    try:
        obj, _ = json.JSONDecoder().raw_decode(html[start:])
        return obj
    except ValueError:
        return None


def parse_chat_page(html):
    """(client version, API key or None, (first continuation, wait), first actions) from the chat page.
    Raises ChatError when the page has no live chat (ended, not live, chat off)."""
    ver = re.search(r'"INNERTUBE_CONTEXT_CLIENT_VERSION":"([^"]+)"', html) or \
        re.search(r'"clientVersion":"([^"]+)"', html)
    key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
    data = _find_json(html, "ytInitialData")
    renderer = ((data or {}).get("contents") or {}).get("liveChatRenderer")
    if not renderer:
        raise ChatError("no live chat on this video (not live now, ended, or chat is off)")
    cont = continuation_of(renderer.get("continuations") or [])
    if not cont:
        raise ChatError("the live chat has ended")
    return (ver.group(1) if ver else "2.20241201.00.00", key.group(1) if key else None,
            cont, renderer.get("actions") or [])


def continuation_of(continuations):
    """(token, wait in s) from a continuations list, or None."""
    for c in continuations:
        for kind in ("invalidationContinuationData", "timedContinuationData", "reloadContinuationData",
                     "liveChatReplayContinuationData"):
            d = c.get(kind)
            if d and d.get("continuation"):
                return d["continuation"], int(d.get("timeoutMs") or 5000) / 1000.0
    return None


def _text(runs_holder):
    """Plain text of a {"runs": [...]} or {"simpleText": ...}; emoji as their first shortcut."""
    if not runs_holder:
        return ""
    if "simpleText" in runs_holder:
        return runs_holder["simpleText"]
    out = []
    for r in runs_holder.get("runs") or []:
        if "text" in r:
            out.append(r["text"])
        elif "emoji" in r:
            e = r["emoji"]
            if not e.get("isCustomEmoji") and e.get("emojiId") and len(e["emojiId"]) <= 8:
                out.append(e["emojiId"])                      # a Unicode emoji: itself
            else:
                sc = e.get("shortcuts") or []
                out.append(sc[0] if sc else "")
    return "".join(out)


def parse_actions(actions):
    """Chat events from a list of actions: ("add", message dict) / ("delete", id) /
    ("delete_author", channel id)."""
    events = []
    for a in actions:
        a = a.get("replayChatItemAction", {}).get("actions", [a])[0] if "replayChatItemAction" in a else a
        if "addChatItemAction" in a:
            item = a["addChatItemAction"].get("item") or {}
            for kind, paid in (("liveChatTextMessageRenderer", False), ("liveChatPaidMessageRenderer", True)):
                r = item.get(kind)
                if not r:
                    continue
                events.append(("add", {
                    "id": r.get("id"),
                    "author": _text(r.get("authorName")) or "?",
                    "author_id": r.get("authorExternalChannelId"),
                    "text": _text(r.get("message")),
                    "amount": _text(r.get("purchaseAmountText")) if paid else None,
                    "owner": any("OWNER" in str((b.get("liveChatAuthorBadgeRenderer") or {}).get("icon", {}))
                                 for b in r.get("authorBadges") or []),
                    "time": int(r.get("timestampUsec") or 0) / 1e6 or time.time(),
                }))
        elif "markChatItemAsDeletedAction" in a:
            events.append(("delete", a["markChatItemAsDeletedAction"].get("targetItemId")))
        elif "removeChatItemAction" in a:
            events.append(("delete", a["removeChatItemAction"].get("targetItemId")))
        elif "markChatItemsByAuthorAsDeletedAction" in a:
            events.append(("delete_author", a["markChatItemsByAuthorAsDeletedAction"].get("externalChannelId")))
        elif "removeChatItemByAuthorAction" in a:
            events.append(("delete_author", a["removeChatItemByAuthorAction"].get("externalChannelId")))
    return events


def parse_response(data):
    """(events, (next token, wait) or None) from a get_live_chat response."""
    c = ((data or {}).get("continuationContents") or {}).get("liveChatContinuation") or {}
    return parse_actions(c.get("actions") or []), continuation_of(c.get("continuations") or [])


def filter_message(msg, hide_links=True, blocked=()):
    """The message text to show, or None to leave it out."""
    text = msg["text"].strip()
    low = (text + " " + msg["author"]).lower()
    if any(w and w in low for w in blocked):
        return None
    if hide_links:
        text = LINK.sub("[link]", text)
    if not text and not msg.get("amount"):
        return None
    return text


# --------------------------------------------------------------------------- the reader
class ChatReader:
    """A thread that follows one live chat. messages() gives the current ones, newest last."""

    def __init__(self, log=print, session=None):
        self.log = log
        self._session = session or requests.Session()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._source = ("", "")
        self._messages = deque(maxlen=KEEP)
        self._version = 0                 # bumped when the messages change
        self.state = {"state": "off", "video": None, "error": None, "messages": 0, "since": None}

    # -- control
    def set_source(self, video, channel):
        """Follow this video (link/ID) or, if empty, this channel's live video. Starts the thread."""
        src = ((video or "").strip(), (channel or "").strip())
        if src != self._source:
            self._source = src
            with self._lock:
                self._messages.clear()
                self._version += 1
            self._wake.set()
        if not self._thread or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="youtube-chat")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        self._set(state="off", video=None, error=None)

    def messages(self):
        """(version, [message dicts]) newest last."""
        with self._lock:
            return self._version, list(self._messages)

    def _set(self, **kw):
        with self._lock:
            if "state" in kw and kw["state"] != self.state.get("state"):
                kw.setdefault("since", time.time())
            self.state.update(kw)

    def status(self):
        with self._lock:
            return dict(self.state, messages=len(self._messages))

    # -- network
    def _get(self, url):
        r = self._session.get(url, headers=HEADERS, cookies=COOKIES, timeout=15)
        r.raise_for_status()
        return r.text

    def _post(self, url, body):
        r = self._session.post(url, json=body, headers=HEADERS, cookies=COOKIES, timeout=15)
        r.raise_for_status()
        return r.json()

    def _find_video(self):
        video, channel = self._source
        if video:
            vid = video_id_from(video)
            if not vid:
                raise ChatError(f"chat_video isn't a YouTube link or video ID: {video!r}")
            return vid
        url = channel_live_url(channel)
        if not url:
            raise ChatError("set chat_video (the stream's link) or chat_channel (@handle)"
                            if not channel else f"chat_channel isn't a channel: {channel!r}")
        vid = live_video_from_page(self._get(url))
        if not vid:
            raise ChatError(f"{channel} isn't live right now")
        return vid

    # -- loop
    def _wait(self, s):
        self._wake.wait(s)
        woke = self._wake.is_set()
        self._wake.clear()
        return woke

    def _apply(self, events):
        changed = False
        with self._lock:
            for kind, x in events:
                if kind == "add" and x.get("id") and all(m["id"] != x["id"] for m in self._messages):
                    self._messages.append(dict(x, seen=time.time()))
                    changed = True
                elif kind == "delete":
                    keep = [m for m in self._messages if m["id"] != x]
                    changed |= len(keep) != len(self._messages)
                    self._messages = deque(keep, maxlen=KEEP)
                elif kind == "delete_author":
                    keep = [m for m in self._messages if m.get("author_id") != x]
                    changed |= len(keep) != len(self._messages)
                    self._messages = deque(keep, maxlen=KEEP)
            if changed:
                self._version += 1

    def _run(self):
        failures = 0
        while not self._stop.is_set():
            source = self._source
            self._wake.clear()                  # changes from here on wake the waits below
            try:
                self._set(state="finding the live video", error=None)
                vid = self._find_video()
                self._set(state="connecting", video=vid)
                ver, key, (token, wait), first = parse_chat_page(self._get(CHAT_PAGE.format(vid)))
                self._apply(parse_actions(first))
                self._set(state="reading", video=vid, error=None)
                self.log(f"chat overlay: reading the live chat of {vid}")
                failures = 0
                checked = time.monotonic()
                url = CHAT_API + (f"&key={key}" if key else "")
                body = {"context": {"client": {"clientName": "WEB", "clientVersion": ver, "hl": "en"}}}
                while not self._stop.is_set() and self._source == source:
                    if self._wait(min(MAX_WAIT, max(MIN_WAIT, wait))):
                        break                                      # stopped, or the source changed
                    events, nxt = parse_response(self._post(url, dict(body, continuation=token)))
                    self._apply(events)
                    if not nxt:
                        raise ChatError("the live chat has ended")
                    token, wait = nxt
                    if not source[0] and time.monotonic() - checked > RECHECK_LIVE:
                        checked = time.monotonic()                 # a channel: still the same live video?
                        if self._find_video() != vid:
                            self.log("chat overlay: the channel has a new live video, switching to it")
                            break
            except (ChatError, requests.RequestException, ValueError, KeyError, TypeError) as e:
                if self._stop.is_set():
                    break
                failures += 1
                wait_s = BACKOFF[min(failures - 1, len(BACKOFF) - 1)]
                msg = str(e) if isinstance(e, ChatError) else f"{type(e).__name__}: {e}"
                if failures == 1 or failures % 10 == 0:
                    self.log(f"chat overlay: {msg} (trying again in {wait_s} s)")
                self._set(state="waiting", error=msg)
                self._wait(wait_s)
        self._set(state="off")
