"""
Reads a Facebook Page's live video comments for the chat overlay, with Facebook's official Live
Video API: the Page's current live video (/{page}/live_videos), then its comments as they're posted
(live_comments, a stream of server-sent events).

Needs a Page access token (the facebook_chat_token secret); see docs/STREAMING.md for getting one.
"""
import json
import time

import requests

from .chat import ChatError, ChatSource

GRAPH = "https://graph.facebook.com/v25.0"
STREAM = "https://streaming-graph.facebook.com"
RECHECK_LIVE = 300.0          # s: look for a newer live video this often while reading


def comment_event(data):
    """A chat event from one live_comments event."""
    who = data.get("from") or {}
    return ("add", {"id": data.get("id"), "author": who.get("name") or "Facebook user",
                    "author_id": who.get("id") or data.get("id"), "text": data.get("message") or "",
                    "amount": None, "owner": False})


class FacebookChat(ChatSource):
    """Follows the live video comments of a Page. config: (page ID or name, Page access token)."""

    platform = "facebook"

    def __init__(self, log=print, session=None):
        super().__init__(log)
        self._session = session or requests.Session()

    def _graph(self, path, **params):
        r = self._session.get(f"{GRAPH}/{path}", params=params, timeout=15)
        try:
            data = r.json()
        except ValueError:
            r.raise_for_status()
            raise
        if "error" in data:
            err = data["error"]
            hint = " (the Page access token has expired or lacks permissions)" if err.get("code") in (190, 200, 10) else ""
            raise ChatError(f"Facebook: {err.get('message', err)}{hint}")
        r.raise_for_status()
        return data

    def _live_video(self, page, token):
        data = self._graph(f"{page}/live_videos", broadcast_status='["LIVE"]', fields="id,status",
                           access_token=token)
        live = [v for v in data.get("data") or [] if v.get("status", "LIVE") == "LIVE"]
        if not live:
            raise ChatError(f"the Page {page} has no live video right now")
        return live[0]["id"]

    def _read(self, config):
        page, token = config
        if not page:
            raise ChatError("set chat_facebook_page (the Page's ID or name)")
        if not token:
            raise ChatError("set the facebook_chat_token secret (a Page access token, see the streaming guide)")
        self._set(state="finding the live video", error=None, where=page)
        video = self._live_video(page, token)
        self._set(state="connecting", where=video)
        r = self._session.get(f"{STREAM}/{video}/live_comments", stream=True, timeout=(15, 90),
                              params={"access_token": token, "comment_rate": "ten_per_second",
                                      "fields": "from{name,id},message,id"})
        self._closing(r)
        if r.status_code != 200:
            raise ChatError(f"Facebook refused the comment stream (HTTP {r.status_code})")
        self._set(state="reading", where=video, error=None)
        self.log(f"chat overlay (Facebook): reading the comments of live video {video}")
        checked = time.monotonic()
        for line in r.iter_lines(decode_unicode=True):
            if self._changed(config):
                return
            if line and line.startswith("data:"):
                try:
                    self._apply([comment_event(json.loads(line[5:].strip()))])
                except ValueError:
                    pass
            if time.monotonic() - checked > RECHECK_LIVE:
                checked = time.monotonic()
                if self._live_video(page, token) != video:
                    self.log("chat overlay (Facebook): the Page has a new live video, switching to it")
                    return
        raise ChatError("Facebook ended the comment stream")
