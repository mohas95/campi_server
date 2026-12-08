"""
Stream publisher: one camera stream as H.264 video to a media server (MediaMTX: RTSP / WebRTC /
HLS for OBS, VLC, browsers) and/or to YouTube (RTMPS).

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

Files (in the config folder, see paths.py)
    publish.json   settings (no secrets)
    secrets.json   the YouTube stream key, readable only by the server's user (mode 600)
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque

import cv2
import numpy as np

from camera.display import to_display
from camera.pipeline_definition import coerce_param
from paths import CONFIG_DIR

PUBLISH_CONFIG_PATH = CONFIG_DIR / "publish.json"
SECRETS_PATH = CONFIG_DIR / "secrets.json"

URL_FORBIDDEN = "|[]' \""      # would break ffmpeg's tee syntax

SPEC = {
    "source_stream": {"type": "string", "default": "default", "group": "Source",
                      "description": "stream to publish; 'default' = the stream selected for the camera"},
    "size": {"type": "size", "default": "1280x720", "group": "Video",
             "choices": ["640x360", "854x480", "1280x720", "1920x1080"],
             "description": "output size; the stream is scaled (with black bars if the shape differs)"},
    "fps": {"type": "int", "default": 30, "min": 1, "max": 60, "group": "Video",
            "description": "output frames per second (constant; frames repeat if the camera is slower)"},
    "bitrate_kbps": {"type": "int", "default": 2500, "min": 200, "max": 20000, "group": "Video",
                     "description": "video bitrate (YouTube 720p30: about 1500-4000)"},
    "preset": {"type": "choice", "default": "ultrafast", "choices": ["ultrafast", "superfast", "veryfast"],
               "group": "Video",
               "description": "encoder speed: ultrafast uses least CPU; slower presets look better at the same bitrate"},
    "local_enabled": {"type": "bool", "default": True, "group": "Media server",
                      "description": "publish to the local media server (MediaMTX) for OBS, VLC and browsers"},
    "local_url": {"type": "string", "default": "rtsp://127.0.0.1:8554/campi", "group": "Media server",
                  "schemes": ["rtsp", "rtsps", "rtmp", "rtmps", "srt"], "forbidden_chars": URL_FORBIDDEN,
                  "description": "where to publish; the last part is the stream name"},
    "youtube_enabled": {"type": "bool", "default": False, "group": "YouTube",
                        "description": "stream to YouTube Live (needs the stream key)"},
    "youtube_url": {"type": "string", "default": "rtmps://a.rtmp.youtube.com/live2", "group": "YouTube",
                    "schemes": ["rtmp", "rtmps"], "forbidden_chars": URL_FORBIDDEN,
                    "description": "YouTube ingestion URL (YouTube Studio > Go live > Stream URL)"},
}
SECRETS_SPEC = {
    "youtube_key": {"type": "string", "default": "", "allow_empty": True, "forbidden_chars": URL_FORBIDDEN + "/",
                    "description": "YouTube stream key (write-only: never shown again)"},
}

PLACEHOLDER_BG = (32, 32, 36)
RESTART_BACKOFF = (2, 5, 10, 20, 30, 60)       # seconds, per consecutive failure
STARTUP_GRACE = 3.0                            # s an ffmpeg run must survive to count as "publishing"
FAILED_OUTPUT_RETRY = 30.0                     # s the other destinations keep going before a failed one is retried


def scheme(url):
    return url.split("://", 1)[0].lower()


def mask_url(url):
    """Hide everything after the last '/' (stream keys)."""
    head, sep, tail = url.rpartition("/")
    return f"{head}/{'*' * 8}" if sep and tail else url


class Publisher:
    def __init__(self, camera_provider, stream_resolver):
        """
        camera_provider() -> (camera or None, active_streams); stream_resolver(cam, name, active)
        -> stream name ('default' resolved). Both come from app.py.
        """
        self._camera_provider = camera_provider
        self._resolve = stream_resolver
        self.lock = threading.Lock()
        self.settings = self._load_settings()
        self.secrets = self._load_secrets()
        self.enabled = bool(self._saved_enabled)
        self._thread = None
        self._stop = threading.Event()
        self._proc = None
        self._placeholders = {}
        self._last_src = (None, None, None)          # (camera id, stream, frame time) -> reuse conversion
        self._last_img = None
        self._status = {"state": "stopped", "since": time.time(), "last_error": None, "restarts": 0,
                        "frames_sent": 0, "fps_actual": None, "showing": None, "outputs": {}}

    # ------------------------------------------------------------------ settings
    def _load_settings(self):
        defaults = {k: s["default"] for k, s in SPEC.items()}
        self._saved_enabled = False
        try:
            data = json.loads(PUBLISH_CONFIG_PATH.read_text())
            self._saved_enabled = bool(data.get("enabled", False))
            for k, v in (data.get("settings") or {}).items():
                if k in SPEC:
                    defaults[k] = coerce_param(k, SPEC[k], v)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[publish] ignoring invalid {PUBLISH_CONFIG_PATH}: {e}")
        return defaults

    def _load_secrets(self):
        secrets = {"youtube_key": os.environ.get("CAMPI_YOUTUBE_KEY", "")}
        try:
            data = json.loads(SECRETS_PATH.read_text())
            if data.get("youtube_key") and not os.environ.get("CAMPI_YOUTUBE_KEY"):
                secrets["youtube_key"] = str(data["youtube_key"])
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[publish] ignoring invalid {SECRETS_PATH}: {e}")
        return secrets

    def _save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        PUBLISH_CONFIG_PATH.write_text(json.dumps({"enabled": self.enabled, "settings": self.settings}, indent=4))

    def _save_secrets(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SECRETS_PATH.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({k: v for k, v in self.secrets.items() if v}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, SECRETS_PATH)

    def describe(self):
        return {"settings": {k: dict(s) for k, s in SPEC.items()}, "secrets": {k: dict(s) for k, s in SECRETS_SPEC.items()},
                "order": list(SPEC)}

    def update(self, settings=None, secrets=None, enabled=None):
        """Validate and apply. Raises ValueError (nothing changed) for invalid values.
        A running publisher restarts with the new settings."""
        new_settings = dict(self.settings)
        errors = []
        for k, v in (settings or {}).items():
            if k not in SPEC:
                errors.append(f"unknown setting '{k}' (available: {', '.join(SPEC)})")
                continue
            try:
                new_settings[k] = coerce_param(k, SPEC[k], v)
            except ValueError as e:
                errors.append(str(e))
        new_secrets = dict(self.secrets)
        for k, v in (secrets or {}).items():
            if k not in SECRETS_SPEC:
                errors.append(f"unknown secret '{k}'")
                continue
            try:
                new_secrets[k] = coerce_param(k, SECRETS_SPEC[k], v)
            except ValueError as e:
                errors.append(str(e))
        if errors:
            raise ValueError("; ".join(errors))

        with self.lock:
            changed = new_settings != self.settings or new_secrets != self.secrets
            self.settings, self.secrets = new_settings, new_secrets
            if enabled is not None:
                self.enabled = bool(enabled)
            self._save()
            if secrets:
                self._save_secrets()
        if self.enabled and (changed or self._thread is None or not self._thread.is_alive()):
            self.restart()
        elif not self.enabled:
            self.stop_thread()
        return self.status()

    # ------------------------------------------------------------------ control
    def start(self):
        return self.update(enabled=True)

    def stop(self):
        return self.update(enabled=False)

    def restart(self):
        self.stop_thread()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="publisher")
        self._thread.start()

    def stop_thread(self):
        self._stop.set()
        self._kill_ffmpeg()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self._thread = None
        self._set_state("stopped")

    def shutdown(self):
        """Stop ffmpeg on server exit (keeps 'enabled', so it starts again on the next boot)."""
        self.stop_thread()

    # ------------------------------------------------------------------ status
    def _set_state(self, state, error=None):
        with self.lock:
            if self._status["state"] != state:
                self._status["since"] = time.time()
            self._status["state"] = state
            if error is not None:
                self._status["last_error"] = error

    def status(self):
        with self.lock:
            st = json.loads(json.dumps(self._status))
            st["enabled"] = self.enabled
            st["settings"] = dict(self.settings)
            st["youtube_key_set"] = bool(self.secrets.get("youtube_key"))
            st["ffmpeg"] = shutil.which("ffmpeg")
        return st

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
        cam, active = self._camera_provider()
        if cam is None:
            return self._placeholder(size, "no camera"), "placeholder: no camera"
        source = self.settings["source_stream"]
        stream = self._resolve(cam, source, active)
        outputs = cam.outputs()
        if stream not in outputs and outputs:
            return self._placeholder(size, f"stream '{source}' not available"), f"placeholder: no stream {source}"
        frame, captured = cam.get_latest(stream=stream)
        if frame is None:
            status = cam.health()["status"]
            text = "camera reconnecting..." if status == "reconnecting" else f"camera {status}"
            return self._placeholder(size, text), f"placeholder: {text}"
        key = (id(cam), stream, captured, size)
        if key == self._last_src and self._last_img is not None:
            return self._last_img, f"camera: {stream}"
        img = to_display(frame, outputs.get(stream, {}))
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        img = self._letterbox(img, size)
        self._last_src, self._last_img = key, img
        return img, f"camera: {stream}"

    # ------------------------------------------------------------------ ffmpeg
    def destinations(self):
        """[(name, url, ffmpeg tee options)] for the enabled destinations. Raises ValueError."""
        s = self.settings
        dests = []
        if s["local_enabled"]:
            dests.append(("local", s["local_url"]))
        if s["youtube_enabled"]:
            key = self.secrets.get("youtube_key")
            if not key:
                raise ValueError("YouTube is enabled but no stream key is set")
            dests.append(("youtube", s["youtube_url"].rstrip("/") + "/" + key))
        if not dests:
            raise ValueError("no destination enabled (enable the media server and/or YouTube)")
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
        s = self.settings
        w, h = (int(x) for x in s["size"].split("x"))
        fps = int(s["fps"])
        kbps = int(s["bitrate_kbps"])
        tee = "|".join(f"[{opts}]{url}" for _, url, opts in self.destinations())
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostats",
            # video: raw BGR frames from the publisher thread, constant frame rate
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
            # audio: silence (YouTube requires an audio track)
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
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
            if not shutil.which("ffmpeg"):
                self._set_state("error", "ffmpeg is not installed (sudo apt install ffmpeg)")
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
            print(f"[publish] restarting ffmpeg in {delay} s ({self._status['last_error']})")
            self._stop.wait(delay)
        self._kill_ffmpeg()

    def _run_once(self, dests, cmd):
        """One ffmpeg run. Returns True if it ran fine for a while (resets the backoff)."""
        size = tuple(int(x) for x in self.settings["size"].split("x"))
        fps = int(self.settings["fps"])
        names = [n for n, _, _ in dests]
        with self.lock:
            self._status["outputs"] = {n: {"url": mask_url(u) if n == "youtube" else u, "state": "starting", "error": None}
                                       for n, u, _ in dests}
            self._status["frames_sent"] = 0
        self._set_state("starting")
        print(f"[publish] starting: {', '.join(n + ' ' + (mask_url(u) if n == 'youtube' else u) for n, u, _ in dests)}")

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
