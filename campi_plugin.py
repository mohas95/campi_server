# campi: Copyright (C) Mohamed Debbagh and the campi contributors.
# Licensed under the GNU GPL v3 or later (LICENSE), with the campi Plugin Exception
# (PLUGIN-EXCEPTION.md): plugins and pipelines that use campi only through this interface
# may be distributed under any licence.
"""
campi plugin API (version 1): everything a plugin needs, in one module.

A plugin adds a feature to the server that works with the camera's output: publishing a stream,
recording a timelapse, uploading captures, reacting to detections... It doesn't change the
camera itself (that's what pipelines are for).

    from campi_plugin import PluginDefinition, Plugin, Binary

    class Hello(Plugin):
        def start(self):  ...          # start your work (a thread); return quickly
        def stop(self):   ...          # stop it; return when stopped
        def status(self, host):        # shown in the web page and GET /plugins/<name>
            return {"state": "running"}

    PLUGIN = PluginDefinition(name="hello", title="Hello", create=Hello,
                              settings={"interval_s": {"type": "int", "default": 5, "min": 1}})

The server finds plugins in three places (see docs/PLUGINS.md):
    plugins/<name>/          built in (part of campi)
    custom_plugins/<name>/   your own (git-ignored)
    pip packages             with an entry point in the group "campi.plugins"

Only use what this module and the context (`self.ctx`) offer. Server internals can change
between versions; this API only changes together with API_VERSION.
"""

import importlib.util
import shutil
import socket
from dataclasses import dataclass, field
from typing import Callable, Optional, Union
from urllib.parse import urlsplit

API_VERSION = 1

__all__ = ["API_VERSION", "PluginDefinition", "Plugin", "Unavailable", "Frame", "Capture",
           "Requirement", "Check", "Binary", "PythonPackage", "TCPService"]


# =========================================================================== definition
@dataclass
class PluginDefinition:
    """
    name          short id: lowercase letters, digits, '_' or '-'. Used in URLs (/plugins/<name>)
                  and folder names.
    create        create(ctx) -> Plugin instance. Usually the Plugin subclass itself.
    title         shown as the panel heading (default: name)
    description   one or two sentences, shown under the heading
    version       your plugin's version (free text)
    api_version   the plugin API it was written for (this module's API_VERSION)
    settings      {name: spec}: same format as pipeline params (docs/PIPELINES.md), plus
                    "live": True     the change is applied by settings_changed() without a
                                     restart (otherwise a running plugin is restarted)
                    "suggest": "streams"   the web page offers the camera's stream names
    settings_order  display order (default: declaration order)
    secrets       {name: spec} like settings, for passwords and keys: stored readable only by
                  the server's user, never returned by the API (only whether they're set).
                  Extra spec key "env": an environment variable that overrides the stored value.
    requirements  [Requirement]: system software the plugin needs (checked every few seconds,
                  shown in the web page; a plugin can't be switched on while a required one is
                  missing)
    install       the command that installs the requirements, shown to the user
                  (e.g. "sudo bash plugins/publish/install.sh"). Default: derived from
                  install_script.
    install_script  path (relative to the plugin folder) of a bash script that installs the
                  requirements. The Settings page can run it (as root, with sudo) and show its
                  output. It must be safe to run again, and must not ask questions.
    install_actions {button label: [script arguments]}: what the Settings page offers, e.g.
                  {"Install / update": [], "Remove": ["--uninstall"]}. Default: {"Install": []}
    panel         path to a JavaScript file that draws the plugin's status in the web page
                  (optional; without it a generic status line is shown)
    docs          link or path to the plugin's documentation (shown in the panel)
    default_enabled  switched on the first time it's activated (before the user ever switched it
                  on or off). For light, always-useful plugins such as monitoring.
    legacy_config {"settings": "old.json", "secrets": "old_secrets.json"}: files in the server's
                  config folder from before the plugin existed; moved into the plugin's folder
                  once (internal use; you won't need this)
    """
    name: str
    create: Callable
    title: str = ""
    description: str = ""
    version: str = ""
    api_version: int = API_VERSION
    settings: dict = field(default_factory=dict)
    settings_order: Optional[list] = None
    secrets: dict = field(default_factory=dict)
    requirements: list = field(default_factory=list)
    install: str = ""
    install_script: Union[str, None] = None
    install_actions: dict = field(default_factory=lambda: {"Install": []})
    panel: Union[str, None] = None
    docs: str = ""
    legacy_config: dict = field(default_factory=dict)
    default_enabled: bool = False


# =========================================================================== plugin base
class Plugin:
    """
    Base class. The server calls:
        start()                   when the plugin is switched on (and at boot if it was on)
        stop()                    when it's switched off, before a restart, and at shutdown
        status(host)              often (every few seconds while the page is open); keep it cheap.
                                  host: the server address the client used (for links).
                                  Return a JSON-serialisable dict. Conventional keys:
                                    state       short word: "running", "stopped", "error", ...
                                    last_error  text or None
                                    summary     one line for the generic status display
        settings_changed(names)   after settings marked "live" changed while running
        register_routes(bp)       when the plugin is activated: add endpoints with
                                  @bp.route(rule, methods=[...]) (like Flask's), served under
                                  /plugins/<name>/. The views run in a normal Flask request
                                  (request, jsonify, send_file, abort work). First path parts
                                  "start", "stop", "panel.js", "install", "activate" and
                                  "deactivate" are taken by the server.
    start() and stop() must return quickly: do the work in your own thread. Exceptions from
    start() are shown to the user as the plugin's error.
    """

    def __init__(self, ctx):
        self.ctx = ctx

    def start(self):
        raise NotImplementedError

    def stop(self):
        pass

    def status(self, host):
        return {}

    def settings_changed(self, names):
        pass

    def register_routes(self, bp):
        pass


# =========================================================================== camera data
class Unavailable(Exception):
    """No frame / capture right now. str(e) says why: no camera, camera reconnecting, unknown
    stream, ... Usually temporary: try again later."""


@dataclass
class Frame:
    """The latest frame of one stream.
    image      as the camera delivers it: uint8 BGR / grey, or uint16 depth in millimetres
    stream     the stream's name ("default" resolved to the real name)
    time       capture time, Unix seconds
    meta       the stream's description (kind, units, range, ... as in GET /streams)
    camera     the camera's id (device id or /dev/videoN)
    key        changes exactly when the frame does: use it to skip work on repeated frames
    """
    image: object
    stream: str
    time: float
    meta: dict
    camera: str
    key: tuple
    _display: Callable = field(default=None, repr=False)

    def display(self):
        """8-bit BGR image for viewing or video (depth colour-coded with the stream's display
        range), like the server's own video stream."""
        return self._display(self.image, self.meta)


@dataclass
class Capture:
    """Several outputs from the same moment (like GET /capture).
    frames     {stream: image}
    data       {name: value} for data outputs (e.g. detections)
    metadata   {capture_time, synchronized, sync_group, camera, streams: {...}, data, calibration}
    """
    frames: dict
    data: dict
    metadata: dict
    _display: Callable = field(default=None, repr=False)

    def display(self, stream):
        """8-bit BGR image of one captured stream, for viewing (depth colour-coded)."""
        return self._display(self.frames[stream], self.metadata["streams"].get(stream, {}))


# =========================================================================== requirements
@dataclass
class Check:
    """Result of a requirement check.
    ok       True, False, or None (can't tell)
    detail   what was found ("installed at /usr/bin/ffmpeg", "not installed", ...)
    hint     the command (or short instruction) that fixes it, shown copyable
    needed   False if the current settings don't use this requirement (then it's not checked)
    """
    ok: Optional[bool]
    detail: str = ""
    hint: str = ""
    needed: bool = True


class Requirement:
    """Something the plugin needs outside Python. Subclass and implement check(settings).
    required=True: the plugin can't run without it (it can't be switched on).
    required=False: optional; a missing one is shown as a warning."""

    def __init__(self, name, description="", required=True, hint=""):
        self.name, self.description, self.required, self.hint = name, description, required, hint

    def check(self, settings) -> Check:
        raise NotImplementedError


class Binary(Requirement):
    """A program on the PATH. verify(path) -> (ok, detail) can check more (e.g. a codec)."""

    def __init__(self, name, description="", required=True, hint="", verify=None):
        super().__init__(name, description, required, hint)
        self.verify = verify

    def check(self, settings):
        path = shutil.which(self.name)
        if not path:
            return Check(False, "not installed", self.hint)
        if self.verify:
            ok, detail = self.verify(path)
            return Check(ok, detail, self.hint if ok is False else "")
        return Check(True, f"installed ({path})")


class PythonPackage(Requirement):
    """An importable Python module (e.g. "boto3"). hint: the pip command."""

    def __init__(self, module, description="", required=True, hint=""):
        super().__init__(module, description, required, hint or f"pip install {module}")
        self.module = module

    def check(self, settings):
        found = importlib.util.find_spec(self.module) is not None
        return Check(found, "installed" if found else "not installed", "" if found else self.hint)


class TCPService(Requirement):
    """A server that must accept connections, e.g. a media server or database.
    address(settings) -> "host:port" or a URL (scheme default ports for rtsp/rtmp/http(s)), or
    None when the current settings don't use it."""
    DEFAULT_PORTS = {"rtsp": 554, "rtsps": 322, "rtmp": 1935, "rtmps": 443, "http": 80, "https": 443}

    def __init__(self, name, address, description="", required=False, hint="", timeout=0.3):
        super().__init__(name, description, required, hint)
        self.address, self.timeout = address, timeout

    @classmethod
    def host_port(cls, value):
        if "://" in value:
            u = urlsplit(value)
            return u.hostname, u.port or cls.DEFAULT_PORTS.get(u.scheme.lower())
        host, _, port = value.rpartition(":")
        return host, int(port) if port.isdigit() else None

    def reachable(self, value):
        """(address text, True/False/None)."""
        try:
            host, port = self.host_port(value)
        except ValueError:
            return value, None
        if not host or not port:
            return value, None
        try:
            with socket.create_connection((host, port), timeout=self.timeout):
                return f"{host}:{port}", True
        except OSError:
            return f"{host}:{port}", False

    def check(self, settings):
        value = self.address(settings)
        if not value:
            return Check(None, "not used with the current settings", needed=False)
        where, ok = self.reachable(value)
        if ok is None:
            return Check(None, f"can't check {where}")
        return Check(ok, f"running at {where}" if ok else f"not reachable at {where}", "" if ok else self.hint)
