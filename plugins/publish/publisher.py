"""
Publisher: one camera stream as H.264 video to a media server (MediaMTX: RTSP / WebRTC / HLS for
OBS, VLC, browsers) and/or to YouTube (RTMPS). The plugin definition is in __init__.py; the guide
is docs/STREAMING.md.

How it works
    - A background thread takes the latest frame of the chosen stream (like a video viewer, so
      every other endpoint keeps working), scales it to a fixed output size, and writes it to
      ffmpeg at a constant frame rate.
    - ffmpeg encodes H.264 once (libx264; the Pi 5 has no hardware encoder) and sends it to every
      enabled destination with its "tee" output. YouTube also gets the silent audio track it
      requires; the local media server gets video only.
    - While the camera is missing or reconnecting, a placeholder frame is sent instead, so the
      broadcast stays up and resumes by itself.
    - If ffmpeg exits, or a destination fails (e.g. MediaMTX not running, wrong stream key), it
      is restarted with backoff. The other destinations keep running in the meantime.
"""

import re
import subprocess
import threading
import time
from collections import deque
from urllib.parse import urlsplit

import cv2
import numpy as np

from campi_plugin import Plugin, Unavailable

URL_FORBIDDEN = "|[]' \""      # would break ffmpeg's tee syntax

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
    "preset": {"type": "choice", "default": "ultrafast", "choices": ["ultrafast", "superfast", "veryfast"],
               "group": "Video",
               "description": "encoder speed: ultrafast uses least CPU; slower presets look better at the same bitrate"},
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
SECRETS_SPEC["custom_key"] = {"type": "string", "default": "", "allow_empty": True,
                              "forbidden_chars": URL_FORBIDDEN + "/", "group": "Custom RTMP / SRT",
                              "description": "stream key, if separate from the URL (write-only)"}

PLACEHOLDER_BG = (32, 32, 36)
RESTART_BACKOFF = (2, 5, 10, 20, 30, 60)       # seconds, per consecutive failure
STARTUP_GRACE = 3.0                            # s an ffmpeg run must survive to count as "publishing"
FAILED_OUTPUT_RETRY = 30.0                     # s the other destinations keep going before a failed one is retried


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
        self._status = {"state": "stopped", "since": time.time(), "last_error": None, "restarts": 0,
                        "frames_sent": 0, "fps_actual": None, "showing": None, "outputs": {}}

    # ------------------------------------------------------------------ plugin API
    def start(self):
        self.stop()
        self._stop.clear()
        with self.lock:
            self._status.update(last_error=None, outputs={}, fps_actual=None, showing=None)
        self._thread = threading.Thread(target=self._run, daemon=True, name="publisher")
        self._thread.start()

    def stop(self):
        self._stop.set()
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
        st["warnings"] = warnings
        return st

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
                opts = "f=rtsp:rtsp_transport=tcp:select=v"          # media server: video only
            elif sch in ("rtmp", "rtmps"):
                opts = "f=flv"                                        # YouTube: video + silent audio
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
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostats",
            # video: raw BGR frames from the publisher thread, constant frame rate
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
            # audio: silence (YouTube requires an audio track)
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", s["preset"], "-tune", "zerolatency", "-pix_fmt", "yuv420p",
            "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k",
            "-g", str(2 * fps), "-keyint_min", str(2 * fps), "-sc_threshold", "0",   # keyframe every 2 s
            "-c:a", "aac", "-b:a", "128k",
            # the silent audio never ends: stop when the video does, so closing stdin ends
            # ffmpeg cleanly (outputs flushed, a proper end of stream sent to YouTube)
            "-shortest",
            "-f", "tee", tee,
        ]

    def _kill_ffmpeg(self):
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
            except Exception:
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

            ok = self._run_once(dests, cmd)
            if self._stop.is_set():
                break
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

        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        stderr_lines = deque(maxlen=30)
        failed = {}

        def read_stderr(proc):
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode(errors="replace").rstrip()
                stderr_lines.append(line)
                m = re.search(r"Slave muxer #(\d+) failed: (.*?)(, continuing with.*)?$", line)
                if m and int(m.group(1)) < len(names):
                    failed[names[int(m.group(1))]] = m.group(2)
        threading.Thread(target=read_stderr, args=(self._proc,), daemon=True).start()

        started = time.monotonic()
        period = 1.0 / fps
        next_t = started
        sent, window = 0, deque(maxlen=fps * 2)
        healthy = False
        while not self._stop.is_set():
            proc = self._proc
            if proc is None or proc.poll() is not None:
                break
            img, showing = self.next_frame(size)
            try:
                proc.stdin.write(img.tobytes())
            except (BrokenPipeError, ValueError, OSError):
                break
            sent += 1
            now = time.monotonic()
            window.append(now)
            if failed:
                with self.lock:
                    for n, err in failed.items():
                        self._status["outputs"][n].update(state="failed", error=err)
            elapsed = now - started
            if not healthy and elapsed > STARTUP_GRACE:
                healthy = True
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
            next_t += period
            delay = next_t - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            elif delay < -1.0:
                next_t = time.monotonic()                  # fell behind: don't try to catch up

        ran_for = time.monotonic() - started
        self._kill_ffmpeg()
        if self._stop.is_set():
            return True
        detail = "; ".join(f"{n}: {e}" for n, e in failed.items()) or (stderr_lines[-1] if stderr_lines else "ffmpeg exited")
        self._set_state("retrying", detail)
        return ran_for > 60 and not failed
