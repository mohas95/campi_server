"""
Publisher: one camera stream as H.264 video to a media server (MediaMTX: RTSP / WebRTC / HLS for
OBS, VLC, browsers) and/or to YouTube (RTMPS). The plugin definition is in __init__.py; the guide
is docs/STREAMING.md.

How it works
    - A background thread takes the latest frame of the chosen stream (like a video viewer, so
      every other endpoint keeps working), scales it to a fixed output size, and writes it to
      ffmpeg at a constant frame rate.
    - ffmpeg encodes H.264 once and sends it to every
      enabled destination with its "tee" output (the encoder: libx264 in software, or the Pi 4's
      hardware encoder, see hwenc.py and the "encoder" setting), together with the sound: silence (platforms
      require an audio track), the music playlist, a microphone, or the microphone and music
      mixed. The local media server gets video only unless music_to_media_server is on.
    - A microphone that's missing doesn't stop the broadcast: it goes on with music or silence,
      and switches to the microphone by itself once it's plugged in.
    - While the camera is missing or reconnecting, a placeholder frame is sent instead, so the
      broadcast stays up and resumes by itself.
    - If ffmpeg exits, or a destination fails (e.g. MediaMTX not running, wrong stream key), it
      is restarted with backoff. The other destinations keep running in the meantime.
    - The video never loses time: after a stall (the upload blocked for a moment, e.g. while the
      Wi-Fi reconnects), frames are repeated to catch up, so it stays in step with the sound,
      which runs on real time (music, microphone). Losing those seconds instead used to push
      picture and sound further apart with each stall, until YouTube stopped playing the stream.
    - A watchdog restarts the broadcast (a gap of 2-3 s) if it falls more than a few seconds
      behind real time anyway, or if ffmpeg's memory grows past a limit; and, if asked, once a
      day at a set hour.
"""

import math
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from urllib.parse import urlsplit

import cv2
import numpy as np

from flask import jsonify, request, send_file

from campi_plugin import Plugin, Unavailable

from . import chat, hwenc, mic, overlay
from .music import MusicError, MusicLibrary

URL_FORBIDDEN = "|[]' \""      # would break ffmpeg's tee syntax

_TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d"      # 4:00, 04:00 ... 23:59

SPEC = {
    "source_stream": {"type": "string", "default": "default", "group": "Source", "suggest": "streams",
                      "description": "stream to publish; 'default' = the stream selected for the camera"},
    "size": {"type": "size", "default": "1280x720", "group": "Video",
             "choices": ["640x360", "854x480", "1280x720", "1920x1080"],
             "description": "output size; the stream is scaled (with black bars if the shape differs)"},
    "fps": {"type": "int", "default": 30, "min": 1, "max": 60, "group": "Video",
            "description": "output frames per second (constant; frames repeat if the camera is slower)"},
    "bitrate_kbps": {"type": "int", "default": 2500, "min": 200, "max": 20000, "group": "Video",
                     "description": "video bitrate: 720p30 about 2500-4000, 1080p30 about 4500-6000 (Twitch max 6000). "
                                    "Each streaming platform needs this much upload"},
    "encoder": {"type": "choice", "default": "auto", "choices": ["auto", "software", "hardware"], "group": "Video",
                "description": "auto: the Pi's hardware encoder if it has a working one (Pi 4, not Pi 5), else software. "
                               "software: libx264, more CPU, a slightly better picture. hardware: always the hardware "
                               "encoder (up to 1080p at 30 fps); an error if this Pi hasn't one"},
    "preset": {"type": "choice", "default": "ultrafast", "choices": ["ultrafast", "superfast", "veryfast"],
               "group": "Video",
               "description": "software encoder speed: ultrafast uses least CPU; slower presets look better at the "
                              "same bitrate (not used by the hardware encoder)"},
    "audio": {"type": "choice", "default": "silent", "group": "Sound",
              "choices": ["silent", "music", "microphone", "microphone + music"],
              "description": "the stream's sound: silence, the music playlist (upload tracks above; it loops), "
                             "a microphone, or the microphone with the music underneath"},
    "mic_device": {"type": "string", "default": "auto", "group": "Sound",
                   "description": "'auto' = the first microphone found; or pick one in the Microphone box above"},
    "mic_volume": {"type": "int", "default": 100, "min": 0, "max": 400, "group": "Sound",
                   "description": "microphone volume in percent (above 100 boosts a quiet microphone)"},
    "mic_delay_ms": {"type": "int", "default": 0, "min": 0, "max": 2000, "group": "Sound",
                     "description": "delay the microphone to match the video, if the sound is ahead of the picture"},
    "mic_noise_reduction": {"type": "bool", "default": False, "group": "Sound",
                            "description": "reduce steady background noise (fans, hum) and rumble; uses a little more CPU"},
    "music_order": {"type": "choice", "default": "in order", "choices": ["in order", "shuffle"], "group": "Sound",
                    "description": "play the playlist in its order, or shuffled (a new order each time publishing starts)"},
    "music_volume": {"type": "int", "default": 80, "min": 0, "max": 100, "group": "Sound",
                     "description": "music volume in percent (with the microphone, music under 30 keeps speech clear)"},
    "music_to_media_server": {"type": "bool", "default": False, "group": "Sound",
                              "description": "also send the sound (music and/or microphone) to the media server "
                                             "(OBS / VLC / HLS); otherwise only the streaming platforms get it"},
    "watchdog": {"type": "bool", "default": True, "group": "Reliability",
                 "description": "restart the broadcast (a gap of 2-3 s) if it falls more than 5 s behind real time, "
                                "if ffmpeg stops taking frames for 20 s, or if its memory grows past watchdog_memory_mb"},
    "watchdog_memory_mb": {"type": "int", "default": 800, "min": 100, "max": 8000, "group": "Reliability",
                           "description": "ffmpeg memory limit for the watchdog, in MB (it normally uses 100-300)"},
    "daily_restart": {"type": "string", "default": "off", "group": "Reliability", "max_length": 200,
                      "pattern": r"off|" + _TIME + r"(\s*,\s*" + _TIME + r")*",
                      "pattern_hint": "must be off, or times like 04:00 or 04:00, 16:00",
                      "description": "also reconnect at these times of day (the Pi's time), e.g. 04:00, or "
                                     "04:00, 16:00 for twice a day: a safety net for long streams; off: never"},
    # Overlays (overlay.py; chat.py and the platforms' chat readers): drawn into the picture, so
    # they show everywhere and in the platforms' archives. "live": changed without restarting.
    "overlay_song": {"type": "bool", "default": False, "group": "Overlays", "live": True,
                     "description": "show the song that's playing (with music)"},
    "song_position": {"type": "choice", "default": "bottom-left", "choices": overlay.POSITIONS,
                      "group": "Overlays", "live": True, "description": "where the song is shown"},
    "overlay_chat": {"type": "bool", "default": False, "group": "Overlays", "live": True,
                     "description": "show the live chat: the chats of all the platforms set below, combined"},
    "chat_position": {"type": "choice", "default": "bottom-right", "choices": overlay.POSITIONS,
                      "group": "Overlays", "live": True, "description": "where the chat is shown"},
    "chat_lines": {"type": "int", "default": 6, "min": 1, "max": 15, "group": "Overlays", "live": True,
                   "description": "messages shown at once (newest at the bottom)"},
    "chat_seconds": {"type": "int", "default": 120, "min": 0, "max": 3600, "group": "Overlays", "live": True,
                     "description": "seconds a message stays before fading out; 0: until newer ones push it out"},
    "chat_width": {"type": "int", "default": 32, "min": 15, "max": 60, "group": "Overlays", "live": True,
                   "description": "chat box width, % of the picture"},
    "overlay_size": {"type": "int", "default": 100, "min": 50, "max": 250, "group": "Overlays", "live": True,
                     "description": "text size, % (100: readable at 720p)"},
    "chat_video": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay chats", "live": True,
                   "forbidden_chars": " \"'<>", "max_length": 200,
                   "description": "YouTube: the live stream's link or video ID (no sign-in; read like YouTube's "
                                  "chat page, unofficial). Empty: chat_channel's live video"},
    "chat_channel": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay chats", "live": True,
                     "forbidden_chars": " \"'<>", "max_length": 200,
                     "description": "YouTube: your channel (@handle or link), used when chat_video is empty: "
                                    "its live video is found by itself, also after a new broadcast. With two "
                                    "streams live at once, set chat_video instead"},
    "chat_twitch": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay chats", "live": True,
                    "forbidden_chars": " \"'<>", "max_length": 200,
                    "description": "Twitch: the channel name or link (official chat server, no sign-in)"},
    "chat_kick": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay chats", "live": True,
                  "forbidden_chars": " \"'<>", "max_length": 200,
                  "description": "Kick: the channel name or link, or its chatroom number if the name lookup "
                                 "is blocked (public chat feed, unofficial, no sign-in)"},
    "chat_facebook_page": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay chats",
                           "live": True, "forbidden_chars": " \"'<>/", "max_length": 100,
                           "description": "Facebook: the Page's ID or username; its live video's comments are "
                                          "read with the facebook_chat_token secret (official API)"},
    "song_box_color": {"type": "string", "default": "#000000", "format": "color", "group": "Overlay look",
                       "live": True, "description": "the song box's colour"},
    "song_box_opacity": {"type": "int", "default": 60, "min": 0, "max": 100, "group": "Overlay look",
                         "live": True, "description": "the song box's opacity, % (0: text only)"},
    "chat_box_color": {"type": "string", "default": "#000000", "format": "color", "group": "Overlay look",
                       "live": True, "description": "the chat messages' box colour"},
    "chat_box_opacity": {"type": "int", "default": 60, "min": 0, "max": 100, "group": "Overlay look",
                         "live": True, "description": "the chat messages' box opacity, % (0: text only)"},
    "overlay_text_color": {"type": "string", "default": "#ffffff", "format": "color", "group": "Overlay look",
                           "live": True, "description": "colour of the song and the messages' text"},
    "chat_name_colors": {"type": "choice", "default": "per viewer", "choices": ["per viewer", "text colour"],
                         "group": "Overlay look", "live": True,
                         "description": "viewers' names: a colour each, or the text colour (yours stays gold)"},
    "chat_emotes": {"type": "bool", "default": True, "group": "Overlay look", "live": True,
                    "description": "show the platforms' emotes as pictures (off: their names)"},
    "chat_labels": {"type": "bool", "default": True, "group": "Overlay look", "live": True,
                    "description": "mark each message with its platform (when more than one chat is shown)"},
    "chat_hide_links": {"type": "bool", "default": True, "group": "Overlay look", "live": True,
                        "description": "show links in messages as [link] (what's drawn stays in the archive)"},
    "chat_blocked_words": {"type": "string", "default": "", "allow_empty": True, "group": "Overlay look",
                           "live": True, "max_length": 500,
                           "description": "comma-separated words: messages (or names) containing one aren't shown"},
    "local_enabled": {"type": "bool", "default": True, "group": "Media server",
                      "description": "publish to the local media server (MediaMTX) for OBS, VLC and browsers"},
    "local_url": {"type": "string", "default": "rtsp://127.0.0.1:8554/campi", "group": "Media server",
                  "schemes": ["rtsp", "rtsps", "rtmp", "rtmps", "srt"], "forbidden_chars": URL_FORBIDDEN,
                  "description": "where to publish; the last part is the stream name"},
}

# Streaming platforms. Each gets <name>_enabled, <name>_url (settings) and <name>_key (secret).
# The URL and key are joined as <url>/<key>, which is how these services expect them.
PLATFORMS = {
    "youtube": {"title": "YouTube", "url": "rtmps://a.rtmp.youtube.com/live2",
                "where": "YouTube Studio > Create > Go live > Stream", "env": "CAMPI_YOUTUBE_KEY"},
    "twitch": {"title": "Twitch", "url": "rtmp://ingest.global-contribute.live-video.net/app",
               "where": "Twitch Creator Dashboard > Settings > Stream > Primary Stream key", "max_kbps": 6000},
    "facebook": {"title": "Facebook", "url": "rtmps://live-api-s.facebook.com:443/rtmp/",
                 "where": "Facebook Live Producer > Streaming software"},
    "kick": {"title": "Kick", "url": "rtmps://fa723fc1b171.global-contribute.live-video.net/app",
             "where": "Kick Creator Dashboard > Channel > Stream URL and Key", "max_kbps": 8000},
}
CUSTOM_SCHEMES = ["rtmp", "rtmps", "srt"]

for _name, _p in PLATFORMS.items():
    SPEC[f"{_name}_enabled"] = {
        "type": "bool", "default": False, "group": _p["title"], "group_switch": True,
        "description": f"stream to {_p['title']} (needs the stream key)"}
    SPEC[f"{_name}_url"] = {
        "type": "string", "default": _p["url"], "group": _p["title"], "schemes": ["rtmp", "rtmps"],
        "forbidden_chars": URL_FORBIDDEN,
        "description": f"server URL ({_p['where']}); the default is usually right"}
SPEC["custom_enabled"] = {"type": "bool", "default": False, "group": "Custom RTMP / SRT", "group_switch": True,
                          "description": "stream to another server or service (Restream, your own server, ...)"}
SPEC["custom_url"] = {"type": "string", "default": "", "allow_empty": True, "group": "Custom RTMP / SRT",
                      "schemes": CUSTOM_SCHEMES, "forbidden_chars": URL_FORBIDDEN,
                      "description": "server URL (rtmp://, rtmps:// or srt://). The key below is added as /<key>; "
                                     "leave the key empty if it's already in the URL"}

SECRETS_SPEC = {
    f"{_name}_key": {"type": "string", "default": "", "allow_empty": True,
                     "forbidden_chars": URL_FORBIDDEN + "/", "group": _p["title"],
                     "description": f"{_p['title']} stream key (write-only: never shown again)",
                     **({"env": _p["env"]} if _p.get("env") else {})}
    for _name, _p in PLATFORMS.items()
}
SECRETS_SPEC["facebook_chat_token"] = {
    "type": "string", "default": "", "allow_empty": True, "forbidden_chars": URL_FORBIDDEN + "/",
    "max_length": 1000, "group": "Overlay chats", "env": "CAMPI_FACEBOOK_CHAT_TOKEN",
    "description": "Facebook Page access token, for the chat overlay's Facebook comments "
                   "(write-only; see the streaming guide for getting one)"}
SECRETS_SPEC["custom_key"] = {"type": "string", "default": "", "allow_empty": True,
                              "forbidden_chars": URL_FORBIDDEN + "/", "group": "Custom RTMP / SRT",
                              "description": "stream key, if separate from the URL (write-only)"}

PLACEHOLDER_BG = (32, 32, 36)
RESTART_BACKOFF = (2, 5, 10, 20, 30, 60)       # seconds, per consecutive failure
# ffmpeg messages that mean the video encoder itself failed (not a destination or the sound)
ENCODER_ERROR = re.compile(r"v4l2|Could not open encoder|Error while opening encoder|Error initializing output stream"
                           r"|Unknown encoder|Error while encoding|Error submitting video frame", re.IGNORECASE)
LOG_LINE = re.compile(r"^(\[[^\]]+ @ 0x[0-9a-fA-F]+\] )?\[(\w+)\] (.*)$")
METER_LINE = re.compile(r"lavfi\.astats\.Overall\.Peak_level=(-?[\d.]+|-inf)")
MIC_RECHECK = 5.0                              # s between looks for a microphone that's missing
MIC_LEVEL_MAX_AGE = 3.0                        # s a level reading counts as current
STARTUP_GRACE = 3.0                            # s an ffmpeg run must survive to count as "publishing"
FAILED_OUTPUT_RETRY = 30.0                     # s the other destinations keep going before a failed one is retried
MAX_LAG = 5.0                                  # s behind real time before the watchdog restarts the broadcast
STUCK_AFTER = 20.0                             # s ffmpeg may refuse frames (hung upload) before it is killed
WATCHDOG_EVERY = 30.0                          # s between memory checks of ffmpeg
DAILY_RESTART_MIN_RUN = 120.0                  # s a run must last before the daily restart applies (no loops)


def scheme(url):
    return url.split("://", 1)[0].lower()


def mask_url(url):
    """The URL with stream keys hidden: a password, the query string, and the last path part
    (where services put the key: rtmp://server/app/<key>)."""
    try:
        u = urlsplit(url)
    except ValueError:
        return "********"
    netloc = u.netloc
    if u.password:
        netloc = netloc.replace(f":{u.password}@", ":********@")
    path = u.path
    head, _, tail = path.rstrip("/").rpartition("/")
    if tail and head:                       # at least /<app>/<key>: hide the key
        path = f"{head}/********"
    elif tail and not u.query:              # /<key> only
        path = "/********"
    query = "?********" if u.query else ""
    return f"{u.scheme}://{netloc}{path}{query}"


def viewing_urls(local_url, host):
    """For the default MediaMTX setup (publishing to rtsp://127.0.0.1:8554/<name>), the URLs
    other machines use to watch: RTSP (OBS, VLC), WebRTC and HLS (browsers)."""
    m = re.match(r"^rtsps?://(127\.0\.0\.1|localhost):8554/(.+)$", local_url or "")
    if not m or not host:
        return {}
    name = m.group(2)
    return {"rtsp": f"rtsp://{host}:8554/{name}", "webrtc": f"http://{host}:8889/{name}",
            "hls": f"http://{host}:8888/{name}"}


_GUARD = None


def parent_death_guard():
    """Arguments that start ffmpeg so the kernel stops it (SIGTERM, a clean stop) if campi's process
    dies without stopping it: a crash, or gunicorn replacing a stuck worker. Without -shortest,
    ffmpeg doesn't stop when its video input closes, so it would otherwise go on streaming sound
    (and keep the microphone) with campi gone. setpriv (util-linux) runs ffmpeg in its own place,
    same process id. [] if setpriv isn't there or can't do it."""
    global _GUARD
    if _GUARD is None:
        _GUARD = []
        if shutil.which("setpriv"):
            try:
                ok = subprocess.run(["setpriv", "--pdeathsig", "TERM", "--", "true"],
                                    capture_output=True, timeout=5).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            if ok:
                _GUARD = ["setpriv", "--pdeathsig", "TERM", "--"]
    return list(_GUARD)


OVERLAY_SETTINGS = {n for n, spec in SPEC.items() if spec.get("group") in ("Overlays", "Overlay chats", "Overlay look")}


class Publisher(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._proc = None
        self._placeholders = {}
        self._last_key = None                     # frame key + size -> reuse the conversion
        self._last_img = None
        self.music = MusicLibrary(ctx.data_dir / "music", ctx.log)
        self._reload = threading.Event()        # restart ffmpeg now (playlist changed, watchdog), no backoff
        self._reload_reason = "the sound changed"
        self._by_watchdog = False
        self._last_daily = None                  # (date, time) of the last planned reconnect
        self._hw_failed = None                   # with encoder=auto: why the hardware encoder was given up
        self._encoder_kind = None                # "hardware" or "software", the run in progress
        self._audio = {"mode": "silent", "tracks": [], "started": None, "mic": None, "mic_problem": None,
                       "wants_mic": False}
        self._mic_level = None                    # (peak dB, time) from the running ffmpeg
        self._overlay = overlay.Overlay()
        self._chat = chat.ChatHub(log=ctx.log)
        self._overlay_cache = {"song_t": 0.0, "song": None, "chat_v": None, "chat": [], "broken": False}
        self._status = {"state": "stopped", "since": time.time(), "last_error": None, "restarts": 0,
                        "frames_sent": 0, "fps_actual": None, "showing": None, "outputs": {},
                        "lag_s": None, "ffmpeg_mem_mb": None, "encoder": None,
                        "watchdog": {"restarts": 0, "last_reason": None, "last_time": None}}

    # ------------------------------------------------------------------ plugin API
    def start(self):
        self.stop()
        self._stop.clear()
        self._reload.clear()
        self._hw_failed = None                   # (re)starting tries the hardware encoder again
        with self.lock:
            self._status.update(last_error=None, outputs={}, fps_actual=None, showing=None, lag_s=None,
                                ffmpeg_mem_mb=None)
        self._thread = threading.Thread(target=self._run, daemon=True, name="publisher")
        self._thread.start()
        self._configure_overlays()

    def settings_changed(self, names):
        if any(n in OVERLAY_SETTINGS for n in names):
            self._configure_overlays()

    def stop(self):
        self._stop.set()
        self._chat.stop()
        self._kill_ffmpeg()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self._thread = None
        self._set_state("stopped")

    def status(self, host):
        with self.lock:
            st = {k: (dict(v) if isinstance(v, dict) else v) for k, v in self._status.items()}
            st["outputs"] = {n: dict(o) for n, o in self._status["outputs"].items()}
        s = self.ctx.settings
        if s["local_enabled"]:
            st["view"] = viewing_urls(s["local_url"], host)
        if st["state"] == "publishing":
            st["summary"] = f"{st['fps_actual'] or '?'} fps, {st['showing'] or ''}"
            if (st.get("lag_s") or 0) >= 1:
                st["summary"] += f", {st['lag_s']:.0f} s behind"
        # things that will probably go wrong with the current settings
        warnings = []
        online = [n for n in PLATFORMS if s[f"{n}_enabled"]] + (["custom"] if s["custom_enabled"] else [])
        for n in online:
            limit = PLATFORMS.get(n, {}).get("max_kbps")
            if limit and s["bitrate_kbps"] > limit:
                warnings.append(f"{PLATFORMS[n]['title']} accepts at most {limit} kbps: lower bitrate_kbps "
                                f"(now {s['bitrate_kbps']})")
        if len(online) > 1:
            warnings.append(f"{len(online)} streaming platforms need about "
                            f"{len(online) * (s['bitrate_kbps'] + 128) / 1000:.1f} Mbit/s of upload together")
        if s["audio"] in ("music", "microphone + music") and not self.music.tracks():
            warnings.append(f"Sound is set to {s['audio']}, but no music is uploaded"
                            + (": sending silence" if s["audio"] == "music" else ""))
        if (s["overlay_song"] or s["overlay_chat"]) and not overlay.available():
            warnings.append("Overlays need Pillow: venv/bin/pip install pillow, then restart campi")
        if s["overlay_song"] and "music" not in s["audio"]:
            warnings.append(f"The song overlay shows nothing: sound is set to {s['audio']}")
        if s["overlay_chat"] and not self._chat_configs():
            warnings.append("The chat overlay has no chat to show: set chat_video or chat_channel (YouTube), "
                            "chat_twitch, chat_kick or chat_facebook_page")
        st["warnings"] = warnings
        st["overlays"] = {"song": s["overlay_song"], "chat": self._chat.status() if s["overlay_chat"] else None,
                          "broken": self._overlay_cache["broken"]}
        st["audio"] = self._audio_status()
        if st["state"] == "publishing" and st["audio"].get("now_playing"):
            st["summary"] += f", ♪ {st['audio']['now_playing']['name']}"
        if st["state"] == "publishing" and st["audio"].get("mic"):
            lvl = st["audio"]["mic"].get("level_db")
            st["summary"] += ", 🎤" + (f" {lvl:.0f} dB" if lvl is not None else "")
        elif st["state"] == "publishing" and st["audio"].get("mic_problem"):
            st["summary"] += ", 🎤 missing"
        return st

    def _audio_status(self):
        with self.lock:
            a = dict(self._audio)
        out = {"mode": a["mode"]}
        if a.get("mic"):
            out["mic"] = dict(a["mic"])
            level = self._mic_level
            if level and time.time() - level[1] < MIC_LEVEL_MAX_AGE:
                out["mic"]["level_db"] = level[0]
        if a.get("mic_problem"):
            out["mic_problem"] = a["mic_problem"]
        if "music" in a["mode"] and a["tracks"]:
            total = sum(t.get("duration") or 0 for t in a["tracks"])
            out.update(tracks=len(a["tracks"]), total_s=round(total, 1),
                       order=[t["id"] for t in a["tracks"]])
            if a["started"] and total > 0:
                # the playlist plays in real time from when ffmpeg started, then loops
                pos = (time.time() - a["started"]) % total
                for i, t in enumerate(a["tracks"]):
                    d = t.get("duration") or 0
                    if pos < d:
                        out["now_playing"] = {"id": t["id"], "name": t["name"], "index": i,
                                              "position_s": round(pos, 1), "duration": d}
                        break
                    pos -= d
        return out

    # ------------------------------------------------------------------ status
    def _set_state(self, state, error=None):
        with self.lock:
            if self._status["state"] != state:
                self._status["since"] = time.time()
            self._status["state"] = state
            if error is not None:
                self._status["last_error"] = error

    # ------------------------------------------------------------------ frames
    def _placeholder(self, size, text):
        key = (size, text)
        if key not in self._placeholders:
            w, h = size
            img = np.full((h, w, 3), PLACEHOLDER_BG, np.uint8)
            scale = max(0.5, w / 1280)
            for i, line in enumerate(["campi", text]):
                (tw, th), _ = cv2.getTextSize(line, cv2.FONT_HERSHEY_SIMPLEX, scale * (1.4 if i == 0 else 0.9), 2)
                y = h // 2 + (int(-th * 1.2) if i == 0 else int(th * 1.6))
                cv2.putText(img, line, ((w - tw) // 2, y), cv2.FONT_HERSHEY_SIMPLEX, scale * (1.4 if i == 0 else 0.9),
                            (210, 210, 210), 2, cv2.LINE_AA)
            self._placeholders[key] = img
        return self._placeholders[key]

    @staticmethod
    def _letterbox(img, size):
        w, h = size
        ih, iw = img.shape[:2]
        s = min(w / iw, h / ih)
        nw, nh = max(1, int(round(iw * s))), max(1, int(round(ih * s)))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        if (nw, nh) == (w, h):
            return resized
        out = np.zeros((h, w, 3), np.uint8)
        x0, y0 = (w - nw) // 2, (h - nh) // 2
        out[y0:y0 + nh, x0:x0 + nw] = resized
        return out

    def next_frame(self, size):
        """(BGR image of exactly `size`, what it shows)."""
        source = self.ctx.settings["source_stream"]
        try:
            frame = self.ctx.latest_frame(source)
        except Unavailable as e:
            text = str(e)
            return self._placeholder(size, text), f"placeholder: {text}"
        key = (frame.key, size)
        if key == self._last_key and self._last_img is not None:
            return self._last_img, f"camera: {frame.stream}"
        img = frame.display()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        img = self._letterbox(img, size)
        self._last_key, self._last_img = key, img
        return img, f"camera: {frame.stream}"

    # ------------------------------------------------------------------ ffmpeg
    def destinations(self):
        """[(name, url, ffmpeg tee options)] for the enabled destinations. Raises ValueError."""
        s = self.ctx.settings
        dests = []
        if s["local_enabled"]:
            dests.append(("local", s["local_url"]))
        for name, p in PLATFORMS.items():
            if not s[f"{name}_enabled"]:
                continue
            key = self.ctx.secrets.get(f"{name}_key")
            if not key:
                raise ValueError(f"{p['title']} is enabled but no stream key is set ({p['where']})")
            dests.append((name, s[f"{name}_url"].rstrip("/") + "/" + key))
        if s["custom_enabled"]:
            url = s["custom_url"]
            if not url:
                raise ValueError("Custom RTMP / SRT is enabled but has no server URL")
            key = self.ctx.secrets.get("custom_key")
            dests.append(("custom", url.rstrip("/") + "/" + key if key else url))
        if not dests:
            raise ValueError("no destination enabled (enable the media server and/or a streaming platform)")
        result = []
        for name, url in dests:
            sch = scheme(url)
            if sch in ("rtsp", "rtsps"):
                # media server: video only, unless the sound should go there too
                opts = "f=rtsp:rtsp_transport=tcp" + ("" if s["music_to_media_server"] else ":select=v")
            elif sch in ("rtmp", "rtmps"):
                opts = "f=flv"                                        # platforms: video + sound
            else:                                                     # srt
                opts = "f=mpegts"
            result.append((name, url, opts + ":onfail=ignore"))
        return result

    def build_command(self):
        s = self.ctx.settings
        w, h = (int(x) for x in s["size"].split("x"))
        fps = int(s["fps"])
        kbps = int(s["bitrate_kbps"])
        tee = "|".join(f"[{opts}]{url}" for _, url, opts in self.destinations())
        video_args = self._video_encoder(s, w, h, fps, kbps)
        audio_in, audio_map = self._audio_input(s)
        return [
            # each log line tagged with its level; info only when the microphone's level meter
            # needs it (its readings are info lines, see _run_once)
            "ffmpeg", "-hide_banner", "-loglevel", "level+" + ("info" if "-filter_complex" in audio_map else "warning"),
            "-nostats",
            # video: raw BGR frames from the publisher thread, constant frame rate
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
            # audio: silence (platforms require a track), the music playlist (looped forever),
            # the microphone, or both mixed
            *audio_in,
            "-map", "0:v", *audio_map, "-ar", "48000", "-ac", "2",
            *video_args,
            "-c:a", "aac", "-b:a", "128k",
            # No -shortest: it makes ffmpeg hold the sound back until the video has caught up, and
            # with the Pi's hardware encoder (which keeps frames longer) together with the
            # microphone's level meter, that held the microphone up until its buffer overflowed
            # ("ALSA buffer xrun": sound lost). The sound never ends by itself, so _kill_ffmpeg
            # stops ffmpeg with Ctrl-C (SIGINT) instead, which still ends the stream cleanly.
            "-f", "tee", tee,
        ]

    def _video_encoder(self, s, w, h, fps, kbps):
        """ffmpeg's video encoder arguments, by the "encoder" setting; remembers the choice for status.
        A keyframe every 2 s either way (YouTube wants 2-4 s). Raises ValueError (shown in the panel,
        tried again every few seconds) when encoder=hardware can't be used."""
        want = s["encoder"]
        too_big = w * h * fps > hwenc.MAX_PIXEL_RATE
        hw, why_not = None, None
        if want != "software":
            hw = hwenc.probe()
            if want == "hardware":
                if not hw["available"]:
                    raise ValueError(f"hardware encoder: {hw['reason']} (set encoder to auto or software)")
                if too_big:
                    raise ValueError("the hardware encoder handles up to 1080p at 30 fps: lower size or fps, "
                                     "or set encoder to software")
            elif self._hw_failed:
                why_not = f"the hardware encoder failed: {self._hw_failed}"
            elif not hw["available"]:
                why_not = hw["reason"]
            elif too_big:
                why_not = "the hardware encoder handles up to 1080p at 30 fps"
        if hw is not None and why_not is None:
            kind, detail = "hardware", f"{hwenc.CODEC} on {hw['device']}"
            args = ["-c:v", hwenc.CODEC, "-pix_fmt", "yuv420p", "-b:v", f"{kbps}k", "-g", str(2 * fps), *hw["extra"]]
        else:
            kind, detail = "software", f"libx264, preset {s['preset']}" + (f" ({why_not})" if why_not else "")
            args = ["-c:v", "libx264", "-preset", s["preset"], "-tune", "zerolatency", "-pix_fmt", "yuv420p",
                    "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k",
                    "-g", str(2 * fps), "-keyint_min", str(2 * fps), "-sc_threshold", "0"]
        self._encoder_kind = kind
        with self.lock:
            self._status["encoder"] = {"kind": kind, "detail": detail}
        return args

    def _audio_input(self, s):
        """(ffmpeg input args, map/filter args) for the sound, and remember what plays (for status).
        Input 0 is the video; the sound inputs follow."""
        wants_mic = s["audio"] in ("microphone", "microphone + music")
        wants_music = s["audio"] in ("music", "microphone + music")
        playlist, tracks = (None, [])
        if wants_music:
            playlist, tracks = self.music.write_playlist(shuffle=s["music_order"] == "shuffle")
        device, mic_info, problem = None, None, None
        if wants_mic:
            try:
                device, info = mic.resolve(s["mic_device"])
                allowed, why = mic.can_open(info)
                if not allowed:
                    raise mic.MicError(why)
                mic_info = {"device": device, "name": info["name"] if info else device}
            except mic.MicError as e:
                device, problem = None, str(e)
                self.ctx.log(f"microphone: {problem}; going on without it")
        parts = (["microphone"] if device else []) + (["music"] if playlist else [])
        with self.lock:
            self._audio = {"mode": " + ".join(parts) or "silent", "tracks": tracks, "started": None,
                           "mic": mic_info, "mic_problem": problem, "wants_mic": wants_mic}
            self._mic_level = None

        if not parts:
            return ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"], ["-map", "1:a"]
        music_in = ["-re",                                  # read at real speed, in step with the camera
                    "-stream_loop", "-1",                   # after the last track, start again from the first
                    "-f", "concat", "-safe", "0", "-i", str(playlist)] if playlist else []
        if not device:                                      # music only, as before
            return music_in, ["-map", "1:a", "-af", f"volume={s['music_volume'] / 100:.2f},aresample=async=1"]

        # microphone (input 1), cleaned up, delayed and turned up; a copy feeds the level meter,
        # which ffmpeg logs every 0.25 s (read by _run_once; ametadata's file= output is buffered
        # until ffmpeg exits, so the log is the only live way out)
        stereo = "aresample=48000:async=1,aformat=sample_rates=48000:channel_layouts=stereo"
        chain = [stereo]
        if s["mic_noise_reduction"]:
            chain += ["highpass=f=80", "afftdn=nf=-25"]
        if s["mic_delay_ms"]:
            chain.append(f"adelay=delays={int(s['mic_delay_ms'])}:all=1")
        chain.append(f"volume={s['mic_volume'] / 100:.2f}")
        graph = [f"[1:a]{','.join(chain)},asplit=2[mic][meter]",
                 "[meter]asetnsamples=n=12000:p=0,"
                 "astats=metadata=1:reset=1:measure_overall=Peak_level:measure_perchannel=none,"
                 "ametadata=mode=print:key=lavfi.astats.Overall.Peak_level,anullsink"]
        if playlist:                                        # music (input 2) under the microphone
            graph += [f"[2:a]volume={s['music_volume'] / 100:.2f},{stereo}[music]",
                      "[mic][music]amix=inputs=2:duration=first:normalize=0[aout]"]
        else:
            graph.append("[mic]anull[aout]")
        return mic.input_args(device) + music_in, ["-filter_complex", ";".join(graph), "-map", "[aout]"]

    def _mic_changed(self):
        """True when publishing should restart because the microphone changed: one that was
        missing is plugged in, the one in use is gone, or (with "auto") another one is now first."""
        with self.lock:
            a = dict(self._audio)
        if not a.get("wants_mic"):
            return False
        try:
            now = mic.resolve(self.ctx.settings["mic_device"])[0]
        except mic.MicError:
            now = None
        return now != (a["mic"]["device"] if a.get("mic") else None)

    # ------------------------------------------------------------------ overlays
    def _chat_configs(self):
        """{platform: reader config} for the chats that are set (see chat.py)."""
        s = self.ctx.settings
        out = {}
        if s["chat_video"] or s["chat_channel"]:
            out["youtube"] = (s["chat_video"], s["chat_channel"])
        if s["chat_twitch"]:
            out["twitch"] = s["chat_twitch"]
        if s["chat_kick"]:
            out["kick"] = s["chat_kick"]
        if s["chat_facebook_page"]:
            out["facebook"] = (s["chat_facebook_page"], self.ctx.secrets.get("facebook_chat_token") or "")
        return out

    def _configure_overlays(self):
        s = self.ctx.settings
        configs = self._chat_configs() if s["overlay_chat"] else {}
        self._overlay.configure(song_position=s["song_position"], chat_position=s["chat_position"],
                                chat_lines=s["chat_lines"], chat_seconds=s["chat_seconds"],
                                chat_width=s["chat_width"], scale=s["overlay_size"],
                                labels=s["chat_labels"] and len(configs) > 1,
                                song_box=(s["song_box_color"], s["song_box_opacity"]),
                                chat_box=(s["chat_box_color"], s["chat_box_opacity"]),
                                text_color=s["overlay_text_color"],
                                name_colors=s["chat_name_colors"], emotes=s["chat_emotes"])
        self._overlay_cache.update(chat_v=None, broken=False)
        if configs and not self._stop.is_set():
            self._chat.configure(configs)
        else:
            self._chat.stop()

    def _song_now(self):
        """The name of the song playing (no file extension), or None."""
        playing = self._audio_status().get("now_playing")
        if not playing:
            return None
        name = playing["name"]
        return name.rsplit(".", 1)[0] if "." in name[-6:] else name

    def _with_overlays(self, img):
        """img with the song / chat drawn on it (img itself is never changed)."""
        s = self.ctx.settings
        c = self._overlay_cache
        if not (s["overlay_song"] or s["overlay_chat"]) or c["broken"] or not overlay.available():
            return img
        try:
            now = time.time()
            if s["overlay_song"]:
                if now - c["song_t"] > 0.5:
                    c["song_t"], c["song"] = now, self._song_now()
            else:
                c["song"] = None
            shown_chat = []
            if s["overlay_chat"]:
                version, messages = self._chat.messages()
                if version != c["chat_v"]:
                    blocked = [w.strip().lower() for w in s["chat_blocked_words"].split(",") if w.strip()]
                    shown = []
                    for m in messages:
                        text = chat.filter_message(m, s["chat_hide_links"], blocked)
                        if text is not None:
                            shown.append((m, text))
                    c["chat_v"], c["chat"] = version, shown
                shown_chat = c["chat"]
            return self._overlay.compose(img, c["song"], shown_chat, now)
        except Exception as e:                  # an overlay problem must never stop the stream
            c["broken"] = True
            self.ctx.log(f"overlays: turned off after an error: {type(e).__name__}: {e}")
            return img

    def reload(self, reason="the sound changed"):
        """Restart ffmpeg now (e.g. the playlist changed), if publishing."""
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            self._reload_reason = reason
            self._reload.set()
            self._kill_ffmpeg()

    def _ffmpeg_memory_mb(self):
        """Resident memory of the running ffmpeg, in MB (None if not running or unknown)."""
        proc = self._proc
        if proc is None:
            return None
        try:
            with open(f"/proc/{proc.pid}/status") as f:
                m = re.search(r"VmRSS:\s+(\d+) kB", f.read())
            return round(int(m.group(1)) / 1024) if m else None
        except OSError:
            return None

    def _watchdog_restart(self, reason):
        """A planned restart: logged, counted, and immediate (no backoff unless it keeps happening)."""
        self.ctx.log(f"watchdog: {reason}: restarting the broadcast")
        self._by_watchdog = True
        with self.lock:
            w = self._status["watchdog"]
            w.update(restarts=w["restarts"] + 1, last_reason=reason, last_time=time.time())
        self._reload_reason = reason
        self._reload.set()

    def restart_times(self):
        """[(hour, minute)] of daily_restart, in order."""
        value = self.ctx.settings["daily_restart"].strip()
        if value in ("", "off"):
            return []
        times = set()
        for part in value.split(","):
            h, _, m = part.strip().partition(":")
            times.add((int(h), int(m)))
        return sorted(times)

    def _daily_restart_due(self, ran_for):
        """The daily_restart time that is due now, as "HH:MM", or None. Each time fires once a day,
        within 5 minutes after it (the Pi's local time), and only in a run that lasted 2 minutes."""
        if ran_for < DAILY_RESTART_MIN_RUN:
            return None
        now = time.localtime()
        today = time.strftime("%Y-%m-%d", now)
        minute_of_day = now.tm_hour * 60 + now.tm_min
        for h, m in self.restart_times():
            at = h * 60 + m
            if 0 <= minute_of_day - at < 5 and self._last_daily != (today, (h, m)):
                self._last_daily = (today, (h, m))
                return f"{h:02d}:{m:02d}"
        return None

    # ------------------------------------------------------------------ endpoints
    def _uses_music(self):
        return self.ctx.settings["audio"] in ("music", "microphone + music")

    def register_routes(self, bp):
        @bp.route("/mics")
        def mics():
            """The microphones found, and which one the mic_device setting picks."""
            found = mic.list_mics()
            out = {"mics": found, "setting": self.ctx.settings["mic_device"]}
            try:
                device, info = mic.resolve(self.ctx.settings["mic_device"])
                allowed, why = mic.can_open(info)
                out["selected"] = device
                if not allowed:
                    out["problem"] = why
            except mic.MicError as e:
                out["selected"], out["problem"] = None, str(e)
            return jsonify(out)

        @bp.route("/mic/test", methods=["POST"])
        def mic_test():
            """Record 2 s from a microphone ({"device": ...}, default: the mic_device setting) and
            say how loud it is, with mic_volume applied."""
            body = request.get_json(silent=True) or {}
            setting = body.get("device") or self.ctx.settings["mic_device"]
            if not isinstance(setting, str):
                return jsonify({"error": "'device' must be a string"}), 400
            try:
                device, info = mic.resolve(setting)
            except mic.MicError as e:
                return jsonify({"error": str(e)}), 404
            with self.lock:
                in_use = self._audio.get("mic") if self._proc is not None else None
            if in_use and in_use["device"] == device:
                return jsonify({"error": "this microphone is in use by publishing: its live level is shown "
                                         "in the panel"}), 409
            allowed, why = mic.can_open(info)
            if not allowed:
                return jsonify({"error": why}), 409
            try:
                level = mic.test_level(device)
            except mic.MicError as e:
                return jsonify({"error": str(e)}), 409
            gain_db = 20 * math.log10(self.ctx.settings["mic_volume"] / 100) if self.ctx.settings["mic_volume"] else None
            peak = level["max_db"]
            streamed = None if peak is None or gain_db is None else round(peak + gain_db, 1)
            return jsonify({"device": device, "name": info["name"] if info else device, **level,
                            "streamed_max_db": streamed, "mic_volume": self.ctx.settings["mic_volume"],
                            "verdict": mic.describe_level(streamed)})

        def answer(fn):
            try:
                result = fn()
            except MusicError as e:
                return jsonify({"error": str(e)}), e.status
            return jsonify({**self.music.summary(), **(result or {})})

        @bp.route("/music", methods=["GET", "POST"])
        def music():
            if request.method == "GET":
                return answer(lambda: None)
            files = request.files.getlist("file")
            if not files:
                return jsonify({"error": "send the audio file(s) as multipart form field 'file'"}), 400
            added, errors = [], []
            for f in files:
                try:
                    added.append(self.music.add(f))
                except MusicError as e:
                    errors.append(str(e))
            if added and self._uses_music():
                self.reload()
            if not added:
                return jsonify({"error": "; ".join(errors)}), 422 if errors else 400
            return jsonify({**self.music.summary(), "added": added, "errors": errors})

        @bp.route("/music/<track_id>", methods=["DELETE"])
        def music_delete(track_id):
            def go():
                self.music.remove(track_id)
                if self._uses_music():
                    self.reload()
            return answer(go)

        @bp.route("/music/<track_id>/move", methods=["POST"])
        def music_move(track_id):
            body = request.get_json(silent=True) or {}

            def go():
                self.music.move(track_id, body.get("position"))
                if self._uses_music() and self.ctx.settings["music_order"] == "in order":
                    self.reload()
            return answer(go)

        @bp.route("/music/<track_id>/audio")
        def music_audio(track_id):
            path = self.music.path(track_id)
            if not all(c in "0123456789abcdef" for c in track_id) or not path.is_file():
                return jsonify({"error": f"no track '{track_id}'"}), 404
            return send_file(path, mimetype="audio/flac", conditional=True)

    def _kill_ffmpeg(self):
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            # End of the video, then Ctrl-C: ffmpeg stops reading, flushes its encoders and closes
            # its outputs properly (the platforms see a clean end of stream). The sound inputs never
            # end, so closing stdin alone doesn't stop it. Killed if it hasn't stopped in 3 s.
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.send_signal(signal.SIGINT)
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    def _run(self):
        failures = 0
        while not self._stop.is_set():
            req = self.ctx.requirements(fresh=True)
            if not req["ready"]:
                self._set_state("error", req["problems"][0])      # checked again every 10 s
                self._stop.wait(10)
                continue
            try:
                dests = self.destinations()
                cmd = self.build_command()
            except ValueError as e:
                self._set_state("error", str(e))
                self._stop.wait(5)
                continue

            run_start = time.monotonic()
            ok = self._run_once(dests, cmd)
            if self._stop.is_set():
                break
            if self._reload.is_set():                 # sound changed, or a watchdog restart: right away
                self._reload.clear()
                self.ctx.log(f"restarting ffmpeg ({self._reload_reason})")
                self._reload_reason = "the sound changed"
                if self._by_watchdog and time.monotonic() - run_start < 60:
                    # The first watchdog restart is immediate. If it keeps firing soon after
                    # starting, back off like a failure instead of restarting in a tight loop.
                    failures += 1
                    if failures > 1:
                        self._set_state("retrying")
                        self._stop.wait(RESTART_BACKOFF[min(failures, len(RESTART_BACKOFF) - 1)])
                elif self._by_watchdog:
                    failures = 0
                self._by_watchdog = False
                continue
            failures = 0 if ok else failures + 1
            delay = RESTART_BACKOFF[min(failures, len(RESTART_BACKOFF) - 1)]
            with self.lock:
                self._status["restarts"] += 1
            self._set_state("retrying")
            self.ctx.log(f"restarting ffmpeg in {delay} s ({self._status['last_error']})")
            self._stop.wait(delay)
        self._kill_ffmpeg()

    def _run_once(self, dests, cmd):
        """One ffmpeg run. Returns True if it ran fine for a while (resets the backoff)."""
        s = self.ctx.settings
        size = tuple(int(x) for x in s["size"].split("x"))
        fps = int(s["fps"])
        names = [n for n, _, _ in dests]
        with self.lock:
            self._status["outputs"] = {n: {"url": mask_url(u) if n != "local" else u, "state": "starting", "error": None}
                                       for n, u, _ in dests}
            self._status["frames_sent"] = 0
        self._set_state("starting")
        self.ctx.log(f"starting: {', '.join(n + ' ' + (mask_url(u) if n != 'local' else u) for n, u, _ in dests)}")

        self._proc = subprocess.Popen(parent_death_guard() + cmd, stdin=subprocess.PIPE,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with self.lock:
            self._audio["started"] = time.time()          # the playlist starts playing now
        stderr_lines = deque(maxlen=30)
        failed = {}

        def read_stderr(proc):
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode(errors="replace").rstrip()
                # "[tee @ 0x..] [error] Slave muxer..." -> level "error", text without the level tag
                m = LOG_LINE.match(line)
                level, line = (m.group(2), (m.group(1) or "") + m.group(3)) if m else ("", line)
                if level in ("info", "verbose", "debug", "trace"):
                    meter = METER_LINE.search(line)                          # the microphone's level meter
                    if meter:
                        v = meter.group(1)
                        try:
                            self._mic_level = (-120.0 if v == "-inf" else max(-120.0, round(float(v), 1)), time.time())
                        except ValueError:
                            pass
                    continue                                                 # startup banners etc.: not errors
                if not line.strip():
                    continue
                stderr_lines.append(line)
                m = re.search(r"Slave muxer #(\d+) failed: (.*?)(, continuing with.*)?$", line)
                if m and int(m.group(1)) < len(names):
                    failed[names[int(m.group(1))]] = m.group(2)
        reader = threading.Thread(target=read_stderr, args=(self._proc,), daemon=True)
        reader.start()

        started = time.monotonic()
        next_mic_check = started + MIC_RECHECK
        next_watch = started + WATCHDOG_EVERY
        last_write = [started]
        up = [False]                  # ffmpeg took frames for STARTUP_GRACE s: its outputs are connected

        def guard(proc):
            """If the upload hangs completely, writing a frame blocks for good and the loop below
            never gets to check anything: kill ffmpeg so the broadcast restarts."""
            while proc.poll() is None and not self._stop.is_set():
                if self._stop.wait(1.0):
                    return
                stuck = time.monotonic() - last_write[0]
                if up[0] and stuck > STUCK_AFTER and self.ctx.settings["watchdog"] and proc.poll() is None:
                    self._watchdog_restart(f"ffmpeg took no frames for {stuck:.0f} s")
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return
        threading.Thread(target=guard, args=(self._proc,), daemon=True, name="publisher-guard").start()
        period = 1.0 / fps
        next_t = started
        sent, window = 0, deque(maxlen=fps * 2)
        healthy = False
        while not self._stop.is_set():
            proc = self._proc
            if proc is None or proc.poll() is not None or self._reload.is_set():
                break
            img, showing = self.next_frame(size)
            img = self._with_overlays(img)
            try:
                proc.stdin.write(img.tobytes())
            except (BrokenPipeError, ValueError, OSError):
                break
            last_write[0] = time.monotonic()
            sent += 1
            now = time.monotonic()
            window.append(now)
            if failed:
                with self.lock:
                    for n, err in failed.items():
                        self._status["outputs"][n].update(state="failed", error=err)
            elapsed = now - started
            if not healthy and elapsed > STARTUP_GRACE:
                healthy = up[0] = True
                with self.lock:
                    for n in names:
                        if n not in failed:
                            self._status["outputs"][n]["state"] = "ok"
                self._set_state("publishing" if len(failed) < len(names) else "retrying")
            if sent % fps == 0:
                with self.lock:
                    self._status["frames_sent"] = sent
                    self._status["showing"] = showing
                    if len(window) > 1:
                        self._status["fps_actual"] = round((len(window) - 1) / (window[-1] - window[0]), 1)
            # a destination failed: keep the others going a while, then restart to retry it
            if failed and elapsed > FAILED_OUTPUT_RETRY:
                break
            # the microphone was plugged in (or unplugged): restart with the new sound right away
            if now >= next_mic_check:
                next_mic_check = now + MIC_RECHECK
                if self._mic_changed():
                    self.ctx.log("the microphone was plugged in or unplugged: restarting with the new sound")
                    self._reload_reason = "the microphone changed"
                    self._reload.set()
                    break
            # watchdog: ffmpeg's memory, and the daily reconnect
            if now >= next_watch:
                next_watch = now + WATCHDOG_EVERY
                mem = self._ffmpeg_memory_mb()
                with self.lock:
                    self._status["ffmpeg_mem_mb"] = mem
                if s["watchdog"] and mem is not None and mem > s["watchdog_memory_mb"]:
                    self._watchdog_restart(f"ffmpeg uses {mem} MB (limit {s['watchdog_memory_mb']} MB)")
                    break
                due = self._daily_restart_due(elapsed)
                if due:
                    self._watchdog_restart(f"planned reconnect at {due}")
                    break
            # Keep the video in step with real time. If writing was held up (the upload stalled,
            # e.g. while the Wi-Fi reconnected), don't skip ahead: the next frames go out at once,
            # repeated, until the video has caught up. Skipping would lose those seconds from the
            # video only, while the sound (music, microphone) runs on, so picture and sound would
            # drift apart a little more with every stall.
            next_t += period
            lag = time.monotonic() - next_t
            if sent % fps == 0:
                with self.lock:
                    self._status["lag_s"] = round(max(0.0, lag), 1)
            if lag < 0:
                self._stop.wait(-lag)
            elif lag > MAX_LAG and s["watchdog"] and healthy:
                self._watchdog_restart(f"the stream fell {lag:.0f} s behind real time")
                break

        ran_for = time.monotonic() - started
        self._kill_ffmpeg()
        reader.join(timeout=2)                 # its last lines (and meter readings) are in
        self._mic_level = None
        if not self._stop.is_set() and not self._reload.is_set() and self._mic_changed():
            # ffmpeg stopped because the microphone was unplugged: go on without it, no backoff
            self.ctx.log("the microphone was unplugged: going on without it")
            self._reload_reason = "the microphone was unplugged"
            self._reload.set()
        with self.lock:
            self._audio["started"] = None
        if self._stop.is_set() or self._reload.is_set():
            return True
        if self._encoder_kind == "hardware" and self.ctx.settings["encoder"] == "auto":
            bad = next((line for line in reversed(stderr_lines) if ENCODER_ERROR.search(line)), None)
            if bad:
                # auto: give up the hardware encoder until publishing is started again, keep streaming
                bad = re.sub(r"^\[[^\]]+ @ 0x[0-9a-fA-F]+\] ", "", bad)
                self._hw_failed = bad
                self.ctx.log(f"the hardware encoder failed ({bad}): switching to the software encoder")
                self._reload_reason = "switching to the software encoder"
                self._reload.set()
                return True
        detail = "; ".join(f"{n}: {e}" for n, e in failed.items()) or (stderr_lines[-1] if stderr_lines else "ffmpeg exited")
        self._set_state("retrying", detail)
        return ran_for > 60 and not failed
