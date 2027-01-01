"""
Live chat from the streaming platforms, combined into one list for the chat overlay.

Each platform has a reader (ytchat.py, twitchchat.py, kickchat.py, fbchat.py): a thread that
follows one chat, keeps the latest messages and recovers from errors by itself. ChatHub runs the
ones that are configured and merges their messages, oldest first, each marked with its platform.

A message is a dict: id, author, author_id, text (plain), parts (the text with emotes:
("text", str) / ("img", url, name)), amount (Super Chat / bits, or None), owner (the channel's
own messages), platform, seen (when campi got it).
"""
import re
import threading
import time
from collections import deque

BACKOFF = [5, 10, 30, 60, 120, 300]     # s after errors
KEEP = 50                               # messages kept per platform
PLATFORM_NAMES = {"youtube": "YouTube", "twitch": "Twitch", "kick": "Kick", "facebook": "Facebook"}
LINK = re.compile(r"(https?://|www\.)\S+|\b[\w-]+\.(com|net|org|io|gg|tv|ly|me|co)(/\S*)?\b", re.I)


def filter_message(msg, hide_links=True, blocked=()):
    """The message's parts to show (("text", str) / ("img", url, name)), or None to leave it out."""
    low = (msg.get("text", "") + " " + msg["author"]).lower()
    if any(w and w in low for w in blocked):
        return None
    parts = msg.get("parts") or [("text", msg.get("text", ""))]
    out = []
    for p in parts:
        if p[0] == "text":
            text = LINK.sub("[link]", p[1]) if hide_links else p[1]
            if text:
                out.append(("text", text))
        else:
            out.append(p)
    if out and out[0][0] == "text":
        out[0] = ("text", out[0][1].lstrip())
    if out and out[-1][0] == "text":
        out[-1] = ("text", out[-1][1].rstrip())
    out = [p for p in out if p[0] != "text" or p[1]]
    if not out and not msg.get("amount"):
        return None
    return out


class ChatError(Exception):
    """A problem to show as it is (not live, no such channel, ...)."""


class ChatSource:
    """Base for one platform's chat reader. Subclasses implement _read(config): connect and read
    until self._changed(config), calling self._apply(events) and self._set(state="reading", ...);
    raise ChatError (or any error) to try again later with a backoff."""

    platform = "?"

    def __init__(self, log=print):
        self.log = log
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._config = None
        self._closers = []                # connections to close when stopping or reconfiguring
        self._messages = deque(maxlen=KEEP)
        self._version = 0
        self._reading = False
        self.state = {"state": "off", "error": None, "since": None, "where": None}

    # -- control
    def configure(self, config):
        """Follow this chat (a platform-specific value), or stop with None."""
        if config is None:
            self.stop()
            return
        if config != self._config:
            self._config = config
            with self._lock:
                self._messages.clear()
                self._version += 1
            self._wake.set()
            self._close_connections()
        if not self._thread or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name=f"{self.platform}-chat")
            self._thread.start()

    def stop(self):
        self._config = None
        self._stop.set()
        self._wake.set()
        self._close_connections()
        with self._lock:
            self._messages.clear()
            self._version += 1
        self._set(state="off", error=None, where=None)

    def messages(self):
        """(version, [message dicts]) newest last."""
        with self._lock:
            return self._version, list(self._messages)

    def status(self):
        with self._lock:
            return dict(self.state, messages=len(self._messages))

    # -- for the readers
    def _set(self, **kw):
        with self._lock:
            if "state" in kw and kw["state"] != self.state.get("state"):
                kw.setdefault("since", time.time())
            if kw.get("state") == "reading":
                self._reading = True
            self.state.update(kw)

    def _changed(self, config):
        return self._stop.is_set() or self._config != config

    def _wait(self, s):
        """Sleep s seconds; True if woken early (stopped or reconfigured)."""
        self._wake.wait(s)
        woke = self._wake.is_set()
        self._wake.clear()
        return woke

    def _closing(self, conn):
        """Register a connection (anything with close()) to close on stop / reconfigure."""
        with self._lock:
            self._closers.append(conn)
        return conn

    def _close_connections(self):
        with self._lock:
            closers, self._closers = self._closers, []
        for c in closers:
            try:
                c.close()
            except Exception:
                pass

    def _apply(self, events):
        """events: ("add", message) / ("delete", id) / ("delete_author", author id) / ("clear", None)."""
        changed = False
        with self._lock:
            for kind, x in events:
                if kind == "add" and x.get("id") and all(m["id"] != x["id"] for m in self._messages):
                    self._messages.append(dict(x, platform=self.platform, seen=time.time()))
                    changed = True
                elif kind in ("delete", "delete_author", "clear"):
                    field = {"delete": "id", "delete_author": "author_id"}.get(kind)
                    keep = [m for m in self._messages if field and m.get(field) != x]
                    changed |= len(keep) != len(self._messages)
                    self._messages = deque(keep, maxlen=KEEP)
            if changed:
                self._version += 1

    def _read(self, config):
        raise NotImplementedError

    def _run(self):
        failures = 0
        name = PLATFORM_NAMES.get(self.platform, self.platform)
        while not self._stop.is_set():
            config = self._config
            if config is None:
                break
            self._wake.clear()
            self._reading = False
            try:
                self._read(config)
                failures = 0
            except Exception as e:                      # any failure: wait, then try again
                if self._stop.is_set():
                    break
                if self._changed(config):
                    continue
                failures = 0 if self._reading else failures + 1
                wait_s = BACKOFF[min(max(failures, 1) - 1, len(BACKOFF) - 1)]
                msg = str(e) if isinstance(e, ChatError) else f"{type(e).__name__}: {e}"
                if failures <= 1 or failures % 10 == 0:
                    self.log(f"chat overlay ({name}): {msg} (trying again in {wait_s} s)")
                self._set(state="waiting", error=msg)
                self._wait(wait_s)
            finally:
                self._close_connections()
        if self._config is None:
            self._set(state="off")


class ChatHub:
    """The readers of all platforms; messages() merges them."""

    def __init__(self, log=print, sources=None):
        if sources is None:
            from . import fbchat, kickchat, twitchchat, ytchat
            sources = {"youtube": ytchat.ChatReader(log), "twitch": twitchchat.TwitchChat(log),
                       "kick": kickchat.KickChat(log), "facebook": fbchat.FacebookChat(log)}
        self.sources = sources
        self._merged = (None, [])

    def configure(self, configs):
        """configs: {platform: config or None}. Platforms not named are stopped."""
        for name, src in self.sources.items():
            src.configure(configs.get(name))

    def stop(self):
        for src in self.sources.values():
            src.stop()

    def active(self):
        return [n for n, s in self.sources.items() if s._config is not None]

    def messages(self):
        """(version, [messages]) of all platforms, oldest first."""
        parts = {n: s.messages() for n, s in self.sources.items()}
        version = tuple(v for v, _ in parts.values())
        if version != self._merged[0]:
            merged = [m for _, msgs in parts.values() for m in msgs]
            merged.sort(key=lambda m: m.get("seen", 0))
            self._merged = (version, merged)
        return self._merged

    def status(self):
        return {n: s.status() for n, s in self.sources.items() if s._config is not None}
