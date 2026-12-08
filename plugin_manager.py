"""
Loads, activates and runs plugins (see campi_plugin.py for the plugin side, docs/PLUGINS.md for
the guide).

Where plugins come from, in this order (the first plugin with a given name wins):
    plugins/<name>/ or plugins/<name>.py                 built in
    custom_plugins/<name>/ or custom_plugins/<name>.py   your own (git-ignored)
    installed Python packages with an entry point in the group "campi.plugins"

Each needs a module-level PLUGIN = PluginDefinition(...). A plugin that fails to load is listed
with its error; the server and the other plugins keep running.

Two separate switches per plugin:
    active     managed on the Settings page. An active plugin is created, gets its endpoints and
               a panel on the main page. Inactive plugins are only read (name, description,
               requirements, install script), so they can be installed first.
               Default: active for built-in plugins, inactive for the others.
               Stored in <config folder>/plugins.json.
    enabled    on/off (running), from its panel or POST /plugins/<name>/start|stop. Remembered,
               so a running plugin starts again after a reboot.

Per plugin, in <config folder>/plugins/<name>/:
    settings.json   {"enabled": bool, "settings": {...}}
    secrets.json    secrets, readable only by the server's user (mode 600)
Files it produces go in <data folder>/<name>/ (paths.py: DATA_DIR, CAMPI_DATA_DIR).

Endpoints (registered by register()):
    GET  /plugins                        all plugins (short form) + whether web installs work
    POST /plugins/rescan                 look for plugins added since the server started
    GET  /plugins/<name>                 settings, spec, secrets set?, requirements, status
    POST /plugins/<name>                 {"settings": {...}, "secrets": {...}, "enabled": bool}
                                         400 invalid (nothing changed), 409 can't (inactive, or a
                                         required requirement missing)
    POST /plugins/<name>/start|stop
    POST /plugins/<name>/activate|deactivate
    POST /plugins/<name>/move            {"position": n}: display order (0 = first)
    GET  /plugins/<name>/install         the last install run (output, exit code)
    POST /plugins/<name>/install         {"action": "<label>"}: run the plugin's install script
    GET  /plugins/<name>/panel.js        the plugin's status script for the web page
    ...  /plugins/<name>/<route>         the plugin's own endpoints (while active)
"""

import importlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

from flask import abort, jsonify, request, send_file
from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import Map, Rule

import system
from campi_plugin import API_VERSION, Check, PluginDefinition, Plugin
from camera.pipeline_definition import PARAM_TYPES, coerce_param

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
RESERVED_NAMES = ("rescan",)
RESERVED_ROUTES = ("start", "stop", "panel.js", "install", "activate", "deactivate", "move")
REQUIREMENTS_CACHE = 3.0         # s
ENTRY_POINT_GROUP = "campi.plugins"
WEB_INSTALL_ENV = "CAMPI_WEB_INSTALL"      # "0" turns off running install scripts from the web page
INSTALL_TIMEOUT = 1800           # s
CAPABILITY_CACHE = 30.0          # s
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class NotReady(Exception):
    """A plugin can't be switched on: a required requirement is missing."""

    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


class Conflict(Exception):
    """The request is valid but can't be done now (inactive plugin, install already running...)."""


class PluginContext:
    """What a plugin gets from the server (self.ctx). Part of the plugin API: see campi_plugin.py
    and docs/PLUGINS.md. Everything else in the server is internal."""

    def __init__(self, record, manager):
        self._rec = record
        self._manager = manager
        self.name = record.name
        self.config_dir = record.config_dir          # your settings live here; small files only
        self.data_dir = record.data_dir              # files you produce (created on first use)

    # settings ------------------------------------------------------------
    @property
    def settings(self):
        """Current settings (validated). Read again when you need them: they change."""
        return dict(self._rec.settings)

    @property
    def secrets(self):
        return dict(self._rec.secrets)

    def requirements(self, fresh=False):
        """The requirements report (see GET /plugins/<name> "requirements")."""
        return self._manager.requirements(self._rec, fresh=fresh)

    def log(self, message):
        print(f"[plugin {self.name}] {message}", flush=True)

    # camera --------------------------------------------------------------
    def camera_info(self):
        """None (no camera) or {type, device_id, pipeline, health, default_stream, streams,
        data_outputs, sync_groups}."""
        return self._manager.camera.info()

    def latest_frame(self, stream="default"):
        """The latest Frame of a stream ("default": the stream selected for the camera).
        Raises Unavailable (no camera, reconnecting, no such stream)."""
        return self._manager.camera.latest_frame(stream)

    def capture(self, streams=None):
        """A Capture of several outputs from the same moment, like GET /capture. streams: list of
        stream / data output names (default: the first sync group, or the default stream).
        Raises Unavailable."""
        return self._manager.camera.capture(streams)


class PluginRoutes:
    """What a plugin's register_routes(bp) receives: bp.route(rule, methods=[...]) like Flask.
    The server dispatches /plugins/<name>/<path> to these while the plugin is active, so plugins
    can be activated and deactivated without restarting the server."""

    def __init__(self, name):
        self.name = name
        self.map = Map(strict_slashes=False)
        self.views = {}

    def route(self, rule, methods=None, endpoint=None, **_options):
        def decorator(fn):
            path = "/" + rule.lstrip("/")
            first = path.strip("/").split("/")[0]
            if first in RESERVED_ROUTES:
                print(f"[plugins] {self.name}: route {rule} not added: '{first}' is used by the server")
                return fn
            ep = endpoint or fn.__name__
            while ep in self.views:
                ep += "_"
            self.map.add(Rule(path, endpoint=ep, methods=methods or ["GET"]))
            self.views[ep] = fn
            return fn
        return decorator

    def get(self, rule, **kw):
        return self.route(rule, methods=["GET"], **kw)

    def post(self, rule, **kw):
        return self.route(rule, methods=["POST"], **kw)

    def dispatch(self, path):
        adapter = self.map.bind("campi", url_scheme="http")
        endpoint, args = adapter.match("/" + path, method=request.method)
        return self.views[endpoint](**args)


class InstallJob:
    def __init__(self, plugin, action, command):
        self.plugin, self.action, self.command = plugin, action, command
        self.lines = deque(maxlen=3000)
        self.started, self.finished = time.time(), None
        self.exit_code = None
        self.state = "running"                  # running, succeeded, failed

    def as_dict(self):
        return {"plugin": self.plugin, "action": self.action, "command": " ".join(self.command),
                "state": self.state, "exit_code": self.exit_code, "started": self.started,
                "finished": self.finished, "log": list(self.lines)}


class PluginRecord:
    def __init__(self, name, source):
        self.name = name
        self.source = source                 # "built-in", "custom", "pip: <distribution>"
        self.module = None                   # where it was loaded from (to retry after a fix)
        self.definition = None
        self.base_dir = None
        self.error = None                    # load error: the plugin can't be used at all
        self.activate_error = None           # create() / register_routes() failed
        self.start_error = None              # last start() failure
        self.active = False                  # wanted on the main page (Settings)
        self.instance = None                 # exists while active
        self.routes = None
        self.ctx = None
        self.enabled = False                 # switched on (running)
        self.running = False
        self.settings = {}
        self.secrets = {}
        self.config_dir = None
        self.data_dir = None
        self.lock = threading.RLock()
        self.req_cache = (None, 0.0, None)   # (report, time, settings snapshot)
        self.last_install = None


class PluginManager:
    def __init__(self, camera, config_dir, data_dir, folders, entry_point_group=ENTRY_POINT_GROUP,
                 base_dir=None):
        """
        camera: the server's camera access (app.ServerCamera): info(), latest_frame(), capture()
        folders: [(path, package name, source label)] searched for plugins, in order
        """
        self.camera = camera
        self.server_config_dir = Path(config_dir)
        self.config_dir = self.server_config_dir / "plugins"
        self.active_path = self.server_config_dir / "plugins.json"
        self.data_dir = Path(data_dir)
        self.base_dir = Path(base_dir) if base_dir else None
        self.folders = folders
        self.entry_point_group = entry_point_group
        self.records = {}
        self._seen = set()                   # module names / entry points already looked at
        self._install_lock = threading.Lock()
        self._job = None
        self._capability = (None, 0.0)
        self._active_config = self._load_active()
        self._discover()
        for rec in list(self.records.values()):
            if rec.active and rec.definition is not None:
                self._activate(rec, save=False)

    # ================================================================== discovery
    def _discover(self):
        for path, package, label in self.folders:
            self._discover_folder(Path(path), package, label)
        self._discover_entry_points(self.entry_point_group)

    def rescan(self):
        """Look for plugins added since the server started (a new folder in custom_plugins/, a
        pip install) and retry the ones that failed to load. Returns the new names."""
        importlib.invalidate_caches()
        before = set(self.records)
        before_ok = {r.module for r in self.records.values() if r.definition is not None and r.module}
        for name, rec in list(self.records.items()):
            if rec.definition is None and rec.module:          # failed before: try again
                self._seen.discard(rec.module)
                sys.modules.pop(rec.module, None)
                del self.records[name]
        self._discover()
        # new = not there before, or loaded now after failing before
        new = [n for n, r in self.records.items()
               if n not in before or (r.definition is not None and r.module and r.module not in before_ok)]
        for n in new:
            rec = self.records[n]
            if rec.active and rec.definition is not None:
                self._activate(rec, save=False)
        return new

    def _discover_folder(self, folder, package, label):
        if not folder.is_dir():
            return
        parent = str(folder.parent)
        if parent not in sys.path:
            sys.path.insert(0, parent)
        for entry in sorted(folder.iterdir()):
            if entry.name.startswith(("_", ".")):
                continue
            if entry.is_dir() and (entry / "__init__.py").exists():
                mod_name = f"{package}.{entry.name}"
            elif entry.suffix == ".py":
                mod_name = f"{package}.{entry.stem}"
            else:
                continue
            if mod_name in self._seen:
                continue
            self._seen.add(mod_name)
            try:
                module = importlib.import_module(mod_name)
                definition = getattr(module, "PLUGIN", None)
                if definition is None:
                    raise ValueError(f"{mod_name} has no PLUGIN = PluginDefinition(...)")
                self._add(definition, label, base_dir=entry if entry.is_dir() else entry.parent, module=mod_name)
            except Exception as e:
                self._load_error(entry.stem, label, e, mod_name)

    def _discover_entry_points(self, group):
        try:
            eps = importlib.metadata.entry_points(group=group)
        except Exception as e:
            print(f"[plugins] could not list installed plugins: {e}")
            return
        for ep in eps:
            key = f"ep:{ep.name}={ep.value}"
            if key in self._seen:
                continue
            self._seen.add(key)
            dist = getattr(getattr(ep, "dist", None), "name", None) or ep.value.split(":")[0]
            label = f"pip: {dist}"
            try:
                obj = ep.load()
                definition = getattr(obj, "PLUGIN", obj)          # module or the definition
                mod = sys.modules.get(ep.value.split(":")[0])
                base = Path(mod.__file__).parent if mod is not None and getattr(mod, "__file__", None) else None
                self._add(definition, label, base_dir=base, module=None)
            except Exception as e:
                self._load_error(ep.name, label, e, key)

    def _load_error(self, name, source, exc, module):
        detail = f"{type(exc).__name__}: {exc}"
        print(f"[plugins] could not load {name} ({source}): {detail}")
        if not isinstance(exc, (ValueError, TypeError)):        # our own checks explain themselves
            traceback.print_exc()
        key = name if NAME_RE.match(name or "") and name not in self.records else f"{name} ({source})"
        rec = PluginRecord(key, source)
        rec.error = detail
        rec.module = module
        self.records[key] = rec

    def _add(self, definition, source, base_dir=None, module=None):
        if not isinstance(definition, PluginDefinition):
            raise TypeError("PLUGIN must be a campi_plugin.PluginDefinition")
        name = definition.name
        if not NAME_RE.match(name or "") or name in RESERVED_NAMES:
            raise ValueError(f"invalid plugin name {name!r}: use lowercase letters, digits, '_' or '-'")
        if name in self.records:
            first = self.records[name]
            raise ValueError(f"a plugin named '{name}' is already loaded (from {first.source})")
        if definition.api_version > API_VERSION:
            raise ValueError(f"needs plugin API {definition.api_version}; this server provides {API_VERSION}"
                             " (update campi)")
        for kind, specs in (("setting", definition.settings), ("secret", definition.secrets)):
            for key, spec in specs.items():
                if spec.get("type") not in PARAM_TYPES:
                    raise ValueError(f"{kind} '{key}': type must be one of {', '.join(PARAM_TYPES)}")
                coerce_param(key, spec, spec.get("default", "" if spec.get("type") == "string" else None))
        for label, args in (definition.install_actions or {}).items():
            if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
                raise ValueError(f"install action '{label}': arguments must be a list of strings")
        if definition.panel and base_dir is not None and not Path(definition.panel).is_absolute():
            definition.panel = str(Path(base_dir) / definition.panel)

        rec = PluginRecord(name, source)
        rec.definition = definition
        rec.module = module
        rec.base_dir = Path(base_dir) if base_dir is not None else None
        rec.config_dir = self.config_dir / name
        rec.data_dir = self.data_dir / name
        self._migrate_legacy(rec)
        rec.enabled, rec.settings = self._load_settings(rec)
        rec.secrets = self._load_secrets(rec)
        rec.ctx = PluginContext(rec, self)
        rec.active = self._active_config.get(name, source == "built-in")
        self.records[name] = rec
        print(f"[plugins] found {name} ({source}){'' if rec.active else ', inactive'}")

    # ================================================================== activation
    def _load_active(self):
        """{name: active} from plugins.json (also reads the saved display order)."""
        self._order = []
        try:
            data = json.loads(self.active_path.read_text())
            self._order = [n for n in data.get("order", []) if isinstance(n, str)]
            return {k: bool(v) for k, v in data.get("active", {}).items()}
        except FileNotFoundError:
            return {}
        except Exception as e:
            print(f"[plugins] ignoring invalid {self.active_path}: {e}")
            return {}

    def _save_active(self):
        self._active_config.update({n: r.active for n, r in self.records.items() if r.definition is not None})
        self.server_config_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.active_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"active": self._active_config, "order": self._order}, indent=4))
        os.replace(tmp, self.active_path)

    # ================================================================== display order
    def ordered(self):
        """The plugins in display order: the saved order first, then the others as found."""
        known = [n for n in self._order if n in self.records]
        return [self.records[n] for n in known] + [r for n, r in self.records.items() if n not in known]

    def move(self, name, position):
        """Move a plugin to `position` (0 = first) in the display order."""
        self.get(name)
        if not isinstance(position, int) or isinstance(position, bool):
            raise ValueError("'position' must be a number")
        names = [r.name for r in self.ordered()]
        names.remove(name)
        names.insert(max(0, min(len(names), position)), name)
        # keep the order of plugins that aren't installed now, so they come back where they were
        self._order = names + [n for n in self._order if n not in names]
        self._save_active()

    def _activate(self, rec, save=True):
        """Create the plugin and its endpoints. Doesn't start it (that's 'enabled')."""
        with rec.lock:
            rec.active = True
            if save:
                self._save_active()
            if rec.instance is not None:
                return
            try:
                instance = rec.definition.create(rec.ctx)
                if not isinstance(instance, Plugin):
                    raise TypeError("create(ctx) must return a campi_plugin.Plugin")
                routes = PluginRoutes(rec.name)
                instance.register_routes(routes)
            except Exception as e:
                rec.activate_error = f"could not create the plugin: {type(e).__name__}: {e}"
                print(f"[plugins] {rec.name}: {rec.activate_error}")
                traceback.print_exc()
                return
            rec.instance, rec.routes, rec.activate_error = instance, routes, None
            print(f"[plugins] activated {rec.name}")

    def activate(self, name):
        rec = self.get(name)
        if rec.definition is None:
            raise Conflict(f"plugin '{name}' couldn't be loaded: {rec.error}")
        self._activate(rec)
        if rec.instance is None:
            raise Conflict(rec.activate_error)

    def deactivate(self, name):
        """Stop it, remove its endpoints and panel. Its settings are kept."""
        rec = self.get(name)
        if rec.definition is None:
            raise Conflict(f"plugin '{name}' couldn't be loaded: {rec.error}")
        with rec.lock:
            self._stop(rec)
            if rec.enabled:
                rec.enabled = False
                self._save(rec)
            rec.instance = rec.routes = None
            rec.active, rec.activate_error, rec.start_error = False, None, None
            self._save_active()
        print(f"[plugins] deactivated {name}")

    # ================================================================== storage
    def _migrate_legacy(self, rec):
        for kind, filename in (rec.definition.legacy_config or {}).items():
            old = self.server_config_dir / filename
            new = rec.config_dir / f"{kind}.json"
            if old.exists() and not new.exists():
                rec.config_dir.mkdir(parents=True, exist_ok=True)
                os.replace(old, new)
                if kind == "secrets":
                    os.chmod(new, 0o600)
                print(f"[plugins] {rec.name}: moved {old} to {new}")

    def _load_settings(self, rec):
        spec = rec.definition.settings
        values = {k: coerce_param(k, s, s["default"]) for k, s in spec.items()}
        enabled = bool(rec.definition.default_enabled)       # until the user decides
        path = rec.config_dir / "settings.json"
        try:
            data = json.loads(path.read_text())
            enabled = bool(data.get("enabled", False))
            for k, v in (data.get("settings") or {}).items():
                if k in spec:
                    try:
                        values[k] = coerce_param(k, spec[k], v)
                    except ValueError as e:
                        print(f"[plugins] {rec.name}: ignoring saved {k}: {e}")
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[plugins] {rec.name}: ignoring invalid {path}: {e}")
        return enabled, values

    def _load_secrets(self, rec):
        values = {k: "" for k in rec.definition.secrets}
        path = rec.config_dir / "secrets.json"
        try:
            data = json.loads(path.read_text())
            for k in values:
                if data.get(k):
                    values[k] = str(data[k])
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[plugins] {rec.name}: ignoring invalid {path}: {e}")
        for k, spec in rec.definition.secrets.items():
            if spec.get("env") and os.environ.get(spec["env"]):
                values[k] = os.environ[spec["env"]]
        return values

    def _save(self, rec):
        rec.config_dir.mkdir(parents=True, exist_ok=True)
        path = rec.config_dir / "settings.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"enabled": rec.enabled, "settings": rec.settings}, indent=4))
        os.replace(tmp, path)

    def _save_secrets(self, rec):
        rec.config_dir.mkdir(parents=True, exist_ok=True)
        path = rec.config_dir / "secrets.json"
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            # values that come from an environment variable aren't written to disk
            json.dump({k: v for k, v in rec.secrets.items()
                       if v and not os.environ.get(rec.definition.secrets[k].get("env") or "\0")}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    # ================================================================== requirements
    def requirements(self, rec, settings=None, fresh=False):
        snapshot = dict(settings if settings is not None else rec.settings)
        report, when, cached_for = rec.req_cache
        if not fresh and report and cached_for == snapshot and time.monotonic() - when < REQUIREMENTS_CACHE:
            return report
        items, problems, warnings = [], [], []
        for req in rec.definition.requirements:
            try:
                c = req.check(snapshot)
            except Exception as e:
                c = Check(None, f"check failed: {e}")
            items.append({"name": req.name, "description": req.description, "required": req.required,
                          "needed": c.needed, "ok": c.ok, "detail": c.detail, "hint": c.hint})
            if c.needed and c.ok is False:
                text = f"{req.name}: {c.detail}" + (f" (fix: {c.hint})" if c.hint else "")
                (problems if req.required else warnings).append(text)
        report = {"ready": not problems, "items": items, "problems": problems, "warnings": warnings,
                  "install": self.install_command(rec)}
        if settings is None:
            rec.req_cache = (report, time.monotonic(), snapshot)
        return report

    # ================================================================== control
    def get(self, name):
        rec = self.records.get(name)
        if rec is None:
            raise KeyError(name)
        return rec

    def _usable(self, rec):
        if rec.definition is None:
            raise Conflict(f"plugin '{rec.name}' couldn't be loaded: {rec.error}")
        if not rec.active:
            raise Conflict(f"plugin '{rec.name}' is not active: activate it on the Settings page")
        if rec.instance is None:
            raise Conflict(f"plugin '{rec.name}' isn't available: {rec.activate_error}")

    def _start(self, rec):
        try:
            rec.instance.start()
            rec.running, rec.start_error = True, None
        except Exception as e:
            rec.running = False
            rec.start_error = f"{type(e).__name__}: {e}"
            print(f"[plugins] {rec.name}: start failed: {rec.start_error}")
            traceback.print_exc()

    def _stop(self, rec):
        if not rec.running or rec.instance is None:
            rec.running = False
            return
        try:
            rec.instance.stop()
        except Exception as e:
            print(f"[plugins] {rec.name}: stop failed: {e}")
            traceback.print_exc()
        rec.running = False

    def update(self, name, settings=None, secrets=None, enabled=None):
        """Validate and apply. ValueError: invalid (nothing changed). NotReady: can't switch on."""
        rec = self.get(name)
        self._usable(rec)
        d = rec.definition
        errors = []
        new_settings = dict(rec.settings)
        for k, v in (settings or {}).items():
            if k not in d.settings:
                errors.append(f"unknown setting '{k}' (available: {', '.join(d.settings) or 'none'})")
                continue
            try:
                new_settings[k] = coerce_param(k, d.settings[k], v)
            except ValueError as e:
                errors.append(str(e))
        new_secrets = dict(rec.secrets)
        for k, v in (secrets or {}).items():
            if k not in d.secrets:
                errors.append(f"unknown secret '{k}'")
                continue
            try:
                new_secrets[k] = coerce_param(k, d.secrets[k], v)
            except ValueError as e:
                errors.append(str(e))
        if enabled is not None and not isinstance(enabled, bool):
            errors.append("'enabled' must be true or false")
        if errors:
            raise ValueError("; ".join(errors))

        with rec.lock:
            turning_on = enabled is True or (enabled is None and rec.enabled)
            if enabled is True:
                report = self.requirements(rec, settings=new_settings)
                if not report["ready"]:
                    raise NotReady(f"{d.title or d.name} can't run on this machine yet: "
                                   + "; ".join(report["problems"]), report)
            changed = [k for k in new_settings if new_settings[k] != rec.settings.get(k)]
            secrets_changed = new_secrets != rec.secrets
            rec.settings, rec.secrets = new_settings, new_secrets
            if enabled is not None:
                rec.enabled = enabled
            self._save(rec)
            if secrets:
                self._save_secrets(rec)
            rec.req_cache = (None, 0.0, None)

            if not rec.enabled:
                self._stop(rec)
            elif not rec.running and turning_on:
                self._start(rec)
            elif changed or secrets_changed:
                if not secrets_changed and all(d.settings[k].get("live") for k in changed):
                    try:
                        rec.instance.settings_changed(changed)
                    except Exception as e:
                        print(f"[plugins] {name}: settings_changed failed ({e}); restarting")
                        self._stop(rec)
                        self._start(rec)
                else:
                    self._stop(rec)
                    self._start(rec)

    def start(self, name):
        self.update(name, enabled=True)

    def stop(self, name):
        self.update(name, enabled=False)

    def start_enabled(self):
        """At server start: start the active plugins that were on."""
        for rec in self.records.values():
            if rec.instance is not None and rec.enabled:
                print(f"[plugins] {rec.name} was on before the restart: starting it")
                with rec.lock:
                    self._start(rec)

    def shutdown(self):
        """Stop running plugins (they stay 'enabled', so they start again next time)."""
        for rec in self.records.values():
            if rec.instance is not None:
                with rec.lock:
                    self._stop(rec)

    # ================================================================== install scripts
    def install_script(self, rec):
        d = rec.definition
        if d is None or not d.install_script or rec.base_dir is None:
            return None
        script = (rec.base_dir / d.install_script).resolve()
        if not script.is_file() or rec.base_dir.resolve() not in script.parents:
            return None
        return script

    def install_command(self, rec):
        """The command shown to the user (to run it themselves)."""
        if rec.definition is None:
            return ""
        if rec.definition.install:
            return rec.definition.install
        script = self.install_script(rec)
        if script is None:
            return ""
        shown = script
        if self.base_dir is not None:
            try:
                shown = script.relative_to(self.base_dir.resolve())
            except ValueError:
                pass
        return f"sudo bash {shown}"

    def install_capability(self, fresh=False):
        """Can the web page run install scripts? They need root: the server runs them with
        `sudo -n` (no password prompt), or directly when it runs as root."""
        cap, when = self._capability
        if cap and not fresh and time.monotonic() - when < CAPABILITY_CACHE:
            return cap
        user = system.current_user()
        if os.environ.get(WEB_INSTALL_ENV, "1").strip().lower() in ("0", "false", "no", "off"):
            cap = {"allowed": False, "reason": f"turned off on this server ({WEB_INSTALL_ENV}=0)", "hint": ""}
        elif os.geteuid() == 0:
            cap = {"allowed": True, "as_root": True, "reason": "the server runs as root", "hint": ""}
        elif not shutil.which("sudo"):
            cap = {"allowed": False, "reason": "sudo isn't installed", "hint": "run the install command on the Pi yourself"}
        else:
            if system.passwordless_sudo(fresh):
                cap = {"allowed": True, "as_root": False, "reason": f"via sudo (user {user})", "hint": ""}
            else:
                cap = {"allowed": False,
                       "reason": f"the server's user ({user}) can't use sudo without a password",
                       "hint": "run the install command on the Pi yourself, or allow it (see docs/PLUGINS.md)"}
        cap["user"] = user
        self._capability = (cap, time.monotonic())
        return cap

    def install(self, name, action):
        """Run the plugin's install script with the arguments of `action` (a label from
        install_actions). Returns the job; output is collected in the background."""
        rec = self.get(name)
        d = rec.definition
        if d is None:
            raise Conflict(f"plugin '{name}' couldn't be loaded: {rec.error}")
        script = self.install_script(rec)
        if script is None:
            raise Conflict(f"plugin '{name}' has no install script")
        actions = d.install_actions or {"Install": []}
        if action not in actions:
            raise ValueError(f"unknown install action {action!r} (available: {', '.join(actions)})")
        cap = self.install_capability(fresh=True)
        if not cap["allowed"]:
            raise Conflict(f"can't run install scripts from the web page: {cap['reason']}. "
                           f"Run it on the Pi instead: {self.install_command(rec)}")
        with self._install_lock:
            if self._job is not None and self._job.state == "running":
                raise Conflict(f"another install is running ({self._job.plugin}: {self._job.action})")
            command = ([] if cap.get("as_root") else ["sudo", "-n"]) + ["/bin/bash", str(script), *actions[action]]
            job = InstallJob(name, action, command)
            self._job = rec.last_install = job
        threading.Thread(target=self._run_install, args=(job,), daemon=True, name=f"install-{name}").start()
        return job

    def _run_install(self, job):
        print(f"[plugins] {job.plugin}: running {' '.join(job.command)}")
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        try:
            proc = subprocess.Popen(job.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, env=env, cwd=str(self.base_dir or "/"))
        except Exception as e:
            job.lines.append(f"could not run it: {e}")
            job.state, job.exit_code, job.finished = "failed", None, time.time()
            return
        timer = threading.Timer(INSTALL_TIMEOUT, proc.kill)
        timer.start()
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = ANSI_RE.sub("", raw.decode(errors="replace").rstrip("\n")).split("\r")[-1]
                job.lines.append(line)
            job.exit_code = proc.wait()
        finally:
            timer.cancel()
        job.finished = time.time()
        job.state = "succeeded" if job.exit_code == 0 else "failed"
        if job.exit_code == -9:
            job.lines.append(f"stopped: took longer than {INSTALL_TIMEOUT // 60} minutes")
        print(f"[plugins] {job.plugin}: install {job.state} (exit code {job.exit_code})")
        for rec in self.records.values():                     # re-check requirements now
            rec.req_cache = (None, 0.0, None)

    # ================================================================== reporting
    def _status(self, rec, host):
        try:
            st = rec.instance.status(host) or {}
        except Exception as e:
            st = {"state": "error", "last_error": f"status failed: {e}"}
        if rec.start_error and not rec.running:
            st = {**st, "state": "error", "last_error": f"could not start: {rec.start_error}"}
        st.setdefault("state", "running" if rec.running else "stopped")
        return st

    def summary(self, rec, host=""):
        d = rec.definition
        out = {"name": rec.name, "title": (d.title if d else "") or rec.name,
               "description": d.description if d else "", "version": d.version if d else "",
               "source": rec.source, "error": rec.error or rec.activate_error,
               "active": rec.active, "loaded": rec.instance is not None,
               "enabled": rec.enabled, "running": rec.running}
        if d is not None:
            out["ready"] = self.requirements(rec)["ready"]
        if rec.instance is not None:
            out["state"] = self._status(rec, host).get("state")
        return out

    def info(self, name, host=""):
        rec = self.get(name)
        out = self.summary(rec, host)
        d = rec.definition
        if d is None:
            return out
        out.update({
            "requirements": self.requirements(rec),
            "install": self.install_command(rec),
            "install_actions": list(d.install_actions or {}) if self.install_script(rec) else [],
            "install_job": rec.last_install.as_dict() if rec.last_install else None,
            "docs": d.docs,
        })
        if rec.instance is None:
            return out
        out.update({
            "settings": rec.settings,
            "settings_spec": d.settings,
            "settings_order": d.settings_order or list(d.settings),
            "secrets_spec": {k: {kk: vv for kk, vv in s.items() if kk != "default"} for k, s in d.secrets.items()},
            "secrets_set": {k: bool(v) for k, v in rec.secrets.items()},
            "panel": f"/plugins/{rec.name}/panel.js" if d.panel else None,
            "status": self._status(rec, host),
        })
        return out

    def overview(self):
        """Short state of every active plugin (for /current_config)."""
        return {r.name: {"enabled": r.enabled, "running": r.running, "state": self._status(r, "").get("state")}
                for r in self.ordered() if r.instance is not None}

    # ================================================================== HTTP
    def register(self, app):
        mgr = self

        def host():
            return request.host.rsplit(":", 1)[0] if request.host else ""

        def known(name):
            if name not in mgr.records:
                abort(404)

        @app.route("/plugins")
        def list_plugins():
            return jsonify({"api_version": API_VERSION, "web_install": mgr.install_capability(),
                            "plugins": [mgr.summary(r, host()) for r in mgr.ordered()]})

        @app.route("/plugins/rescan", methods=["POST"])
        def rescan_plugins():
            new = mgr.rescan()
            return jsonify({"new": new, "plugins": [mgr.summary(r, host()) for r in mgr.ordered()]})

        @app.route("/plugins/<name>", methods=["GET", "POST"])
        def plugin(name):
            if name not in mgr.records:
                return jsonify({"error": f"unknown plugin '{name}'", "available": list(mgr.records)}), 404
            if request.method == "POST":
                body = request.get_json(silent=True)
                if not isinstance(body, dict):
                    return jsonify({"error": "body must be a JSON object"}), 400
                for key in ("settings", "secrets"):
                    if body.get(key) is not None and not isinstance(body[key], dict):
                        return jsonify({"error": f"'{key}' must be a JSON object"}), 400
                error = mgr._http(lambda: mgr.update(name, body.get("settings"), body.get("secrets"),
                                                     body.get("enabled")))
                if error:
                    return error
            return jsonify(mgr.info(name, host()))

        @app.route("/plugins/<name>/start", methods=["POST"])
        def plugin_start(name):
            known(name)
            return mgr._http(lambda: mgr.start(name)) or jsonify(mgr.info(name, host()))

        @app.route("/plugins/<name>/stop", methods=["POST"])
        def plugin_stop(name):
            known(name)
            return mgr._http(lambda: mgr.stop(name)) or jsonify(mgr.info(name, host()))

        @app.route("/plugins/<name>/activate", methods=["POST"])
        def plugin_activate(name):
            known(name)
            return mgr._http(lambda: mgr.activate(name)) or jsonify(mgr.info(name, host()))

        @app.route("/plugins/<name>/deactivate", methods=["POST"])
        def plugin_deactivate(name):
            known(name)
            return mgr._http(lambda: mgr.deactivate(name)) or jsonify(mgr.info(name, host()))

        @app.route("/plugins/<name>/install", methods=["GET", "POST"])
        def plugin_install(name):
            known(name)
            rec = mgr.records[name]
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
                error = mgr._http(lambda: mgr.install(name, body.get("action")))
                if error:
                    return error
                return jsonify({"job": rec.last_install.as_dict()}), 202
            return jsonify({"job": rec.last_install.as_dict() if rec.last_install else None,
                            "web_install": mgr.install_capability()})

        @app.route("/plugins/<name>/move", methods=["POST"])
        def plugin_move(name):
            known(name)
            body = request.get_json(silent=True) or {}
            return mgr._http(lambda: mgr.move(name, body.get("position"))) or \
                jsonify({"plugins": [mgr.summary(r, host()) for r in mgr.ordered()]})

        @app.route("/plugins/<name>/panel.js")
        def plugin_panel(name):
            rec = mgr.records.get(name)
            if rec is None or rec.definition is None or not rec.definition.panel:
                abort(404)
            return send_file(rec.definition.panel, mimetype="text/javascript", max_age=0)

        # each active plugin's own endpoints
        @app.route("/plugins/<name>/<path:sub>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
        def plugin_route(name, sub):
            rec = mgr.records.get(name)
            routes = rec.routes if rec is not None and rec.instance is not None else None
            if routes is None:
                return jsonify({"error": f"no plugin '{name}' is active"}), 404
            try:
                return routes.dispatch(sub)
            except NotFound:
                return jsonify({"error": f"plugin '{name}' has no endpoint /{sub}"}), 404
            except MethodNotAllowed:
                return jsonify({"error": f"method {request.method} not allowed here"}), 405

    def _http(self, fn):
        """Run fn; return None or an error response."""
        try:
            fn()
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except NotReady as e:
            return jsonify({"error": str(e), "requirements": e.report}), 409
        except Conflict as e:
            return jsonify({"error": str(e)}), 409
        return None
