"""
Publish plugin: a camera stream as H.264 to OBS / VLC / browsers (via MediaMTX) and to streaming
platforms (YouTube, Twitch, Facebook, Kick, or any RTMP / SRT server), all from one encode.
Guide: docs/STREAMING.md. Code: publisher.py. System software: install.sh.
"""

import getpass
import os
import shutil
import subprocess

from campi_plugin import Binary, Check, PluginDefinition, PythonPackage, Requirement, TCPService

from . import mic
from .publisher import SECRETS_SPEC, SPEC, Publisher

INSTALL = "sudo bash plugins/publish/install.sh"
MEDIAMTX_BIN = "/usr/local/bin/mediamtx"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")

_x264_cache = {}


def has_libx264(ffmpeg):
    """(ok, detail): this ffmpeg can encode H.264. Checked once per ffmpeg path."""
    if ffmpeg not in _x264_cache:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=10).stdout
            _x264_cache[ffmpeg] = "libx264" in out
        except Exception as e:
            return None, f"installed ({ffmpeg}), but couldn't run it: {e}"
    if _x264_cache[ffmpeg]:
        return True, f"installed ({ffmpeg})"
    return False, f"installed ({ffmpeg}), but without the H.264 encoder (libx264)"


class MediaServer(TCPService):
    """MediaMTX, when publishing to the local media server is on. Says whether it's missing or
    just not running, because the fix differs."""

    def __init__(self):
        super().__init__("MediaMTX", address=lambda s: s["local_url"] if s["local_enabled"] else None,
                         description="media server for OBS / VLC / browsers; not needed for streaming platforms",
                         required=False, hint=INSTALL)

    def check(self, settings):
        if not settings["local_enabled"]:
            return Check(None, "not used (local_enabled is off)", needed=False)
        where, ok = self.reachable(settings["local_url"])
        if ok:
            return Check(True, f"running at {where}")
        host, _ = self.host_port(settings["local_url"])
        if host not in LOCAL_HOSTS:
            return Check(ok, f"can't reach {where}" if ok is False else f"can't check {where}")
        if not (shutil.which("mediamtx") or os.path.exists(MEDIAMTX_BIN)):
            return Check(False, "not installed, so OBS / VLC / browser viewing won't work", INSTALL)
        return Check(False, f"installed but not running at {where}", "sudo systemctl start mediamtx")


class Pillow(PythonPackage):
    """Pillow draws the overlays' text. Only needed when an overlay is on."""

    def __init__(self):
        super().__init__("PIL", description="draws the song / chat overlays", required=False,
                         hint=f"{INSTALL} (or venv/bin/pip install pillow), then restart campi")
        self.name = "Pillow"

    def check(self, settings):
        if not (settings["overlay_song"] or settings["overlay_chat"]):
            return Check(None, "not used (no overlay is on)", needed=False)
        return super().check(settings)


class Microphone(Requirement):
    """A microphone, when the sound uses one. Optional: without it the stream goes on with music
    or silence, and picks the microphone up once it's plugged in."""

    def __init__(self):
        super().__init__("Microphone", description="for audio = microphone", required=False)

    def check(self, settings):
        if settings["audio"] not in ("microphone", "microphone + music"):
            return Check(None, "not used (audio isn't set to a microphone)", needed=False)
        try:
            device, info = mic.resolve(settings["mic_device"])
        except mic.MicError as e:
            return Check(False, f"{e}: the stream goes on without it", "arecord -l")
        allowed, why = mic.can_open(info)
        if not allowed:
            try:
                user = getpass.getuser()
            except Exception:
                user = "<user>"
            return Check(False, why, f"sudo usermod -aG audio {user} && sudo systemctl restart campi")
        return Check(True, f"{info['name']} ({device})" if info else device)


PLUGIN = PluginDefinition(
    name="publish",
    title="Publishing (OBS / VLC / browsers / YouTube / Twitch ...)",
    description="Sends one stream as H.264 video to the media server and/or streaming platforms "
                "(YouTube, Twitch, Facebook, Kick, custom RTMP / SRT), all at once from one encode, "
                "with music and/or a microphone as its sound.",
    version="1.1",
    create=Publisher,
    settings=SPEC,
    secrets=SECRETS_SPEC,
    requirements=[
        Binary("ffmpeg", description="video encoder", hint=INSTALL, verify=has_libx264),
        MediaServer(),
        Microphone(),
        Pillow(),
    ],
    install=INSTALL,
    install_script="install.sh",
    install_actions={"Install / update": [], "Install ffmpeg only (platforms only)": ["--ffmpeg-only"],
                     "Remove MediaMTX": ["--uninstall"]},
    panel="panel.js",
    docs="docs/STREAMING.md",
    # settings from before publishing became a plugin (config/publish.json, config/secrets.json)
    legacy_config={"settings": "publish.json", "secrets": "secrets.json"},
)
