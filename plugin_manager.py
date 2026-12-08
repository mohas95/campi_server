"""
Loads and runs plugins (see campi_plugin.py for the plugin side, docs/PLUGINS.md for the guide).

Where plugins come from, in this order (the first plugin with a given name wins):
    plugins/<name>/ or plugins/<name>.py                 built in
    custom_plugins/<name>/ or custom_plugins/<name>.py   your own (git-ignored)
    installed Python packages with an entry point in the group "campi.plugins"

Each needs a module-level PLUGIN = PluginDefinition(...). A plugin that fails to load is listed
with its error; the server and the other plugins keep running.

Per plugin, in <config folder>/plugins/<name>/:
    settings.json   {"enabled": bool, "settings": {...}}
    secrets.json    secrets, readable only by the server's user (mode 600)
Files it produces go in <data folder>/<name>/ (paths.py: DATA_DIR, CAMPI_DATA_DIR).

Endpoints (registered by register()):
    GET  /plugins                    all plugins, short form
    GET  /plugins/<name>             settings, spec, secrets set?, requirements, status
    POST /plugins/<name>             {"settings": {...}, "secrets": {...}, "enabled": bool}
                                     400 invalid (nothing changed), 409 can't switch on (missing
                                     requirement)
    POST /plugins/<name>/start|stop
    GET  /plugins/<name>/panel.js    the plugin's status script for the web page (if it has one)
    ...  /plugins/<name>/<route>     the plugin's own endpoints
"""

import importlib
import importlib.metadata
import json
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

from campi_plugin import API_VERSION, Check, PluginDefinition, Plugin
from camera.pipeline_definition import PARAM_TYPES, coerce_param

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
RESERVED_ROUTES = ("start", "stop", "panel.js")
REQUIREMENTS_CACHE = 3.0         # s
ENTRY_POINT_GROUP = "campi.plugins"


class NotReady(Exception):
    """A plugin can't be switched on: a required requirement is missing."""

    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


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


class PluginRecord:
    def __init__(self, name, source):
        self.name = name
        self.source = source                 # "built-in", "custom", "pip: <distribution>"
        self.definition = None
        self.error = None                    # load error (the plugin isn't usable)
        self.start_error = None              # last start() failure
        self.instance = None
        self.ctx = None
        self.enabled = False
        self.running = False
        self.settings = {}
        self.secrets = {}
        self.config_dir = None
        self.data_dir = None
        self.lock = threading.RLock()
        self.req_cache = (None, 0.0, None)   # (report, time, settings snapshot)


class PluginManager:
    def __init__(self, camera, config_dir, data_dir, folders, entry_point_group=ENTRY_POINT_GROUP,
                 legacy_config_dir=None):
        """
        camera: the server's camera access (app.ServerCamera): info(), latest_frame(), capture()
        folders: [(path, package name, source label)] searched for plugins, in order
        """
        self.camera = camera
        self.config_dir = Path(config_dir) / "plugins"
        self.data_dir = Path(data_dir)
        self.legacy_config_dir = Path(legacy_config_dir or config_dir)
        self.records = {}
        self._extra = []                     # load errors without a usable name
        for path, package, label in folders:
            self._discover_folder(Path(path), package, label)
        self._discover_entry_points(entry_point_group)

    # ================================================================== discovery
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
            try:
                module = importlib.import_module(mod_name)
                definition = getattr(module, "PLUGIN", None)
                if definition is None:
                    raise ValueError(f"{mod_name} has no PLUGIN = PluginDefinition(...)")
                self._add(definition, label, base_dir=entry if entry.is_dir() else entry.parent)
            except Exception as e:
                self._load_error(entry.stem, label, e)

    def _discover_entry_points(self, group):
        try:
            eps = importlib.metadata.entry_points(group=group)
        except Exception as e:
            print(f"[plugins] could not list installed plugins: {e}")
            return
        for ep in eps:
            dist = getattr(getattr(ep, "dist", None), "name", None) or ep.value.split(":")[0]
            label = f"pip: {dist}"
            try:
                obj = ep.load()
                definition = getattr(obj, "PLUGIN", obj)          # module or the definition
                mod = sys.modules.get(ep.value.split(":")[0])
                base = Path(mod.__file__).parent if mod is not None and getattr(mod, "__file__", None) else None
                self._add(definition, label, base_dir=base)
            except Exception as e:
                self._load_error(ep.name, label, e)

    def _load_error(self, name, source, exc):
        detail = f"{type(exc).__name__}: {exc}"
        print(f"[plugins] could not load {name} ({source}): {detail}")
        if not isinstance(exc, (ValueError, TypeError)):        # our own checks explain themselves
            traceback.print_exc()
        key = name if NAME_RE.match(name or "") and name not in self.records else f"{name} ({source})"
        rec = PluginRecord(key, source)
        rec.error = detail
        self.records[key] = rec

    def _add(self, definition, source, base_dir=None):
        if not isinstance(definition, PluginDefinition):
            raise TypeError("PLUGIN must be a campi_plugin.PluginDefinition")
        name = definition.name
        if not NAME_RE.match(name or ""):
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
        if definition.panel:
            panel = Path(definition.panel)
            if not panel.is_absolute() and base_dir is not None:
                panel = Path(base_dir) / panel
            definition.panel = str(panel)

        rec = PluginRecord(name, source)
        rec.definition = definition
        rec.config_dir = self.config_dir / name
        rec.data_dir = self.data_dir / name
        self._migrate_legacy(rec)
        rec.enabled, rec.settings = self._load_settings(rec)
        rec.secrets = self._load_secrets(rec)
        rec.ctx = PluginContext(rec, self)
        self.records[name] = rec
        try:
            rec.instance = definition.create(rec.ctx)
            if not isinstance(rec.instance, Plugin):
                raise TypeError("create(ctx) must return a campi_plugin.Plugin")
        except Exception as e:
            rec.instance = None
            rec.error = f"could not create the plugin: {type(e).__name__}: {e}"
            print(f"[plugins] {name}: {rec.error}")
            traceback.print_exc()
            return
        print(f"[plugins] loaded {name} ({source})")

    # ================================================================== storage
    def _migrate_legacy(self, rec):
        for kind, filename in (rec.definition.legacy_config or {}).items():
            old = self.legacy_config_dir / filename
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
        enabled = False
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
                  "install": rec.definition.install}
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
        if rec.instance is None:
            raise RuntimeError(f"plugin '{rec.name}' isn't available: {rec.error}")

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
        if not rec.running:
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
        """At server start: start the plugins that were on."""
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
               "source": rec.source, "error": rec.error, "enabled": rec.enabled, "running": rec.running}
        if rec.instance is not None:
            out["state"] = self._status(rec, host).get("state")
            out["ready"] = self.requirements(rec)["ready"]
        return out

    def info(self, name, host=""):
        rec = self.get(name)
        out = self.summary(rec, host)
        if rec.instance is None:
            return out
        d = rec.definition
        out.update({
            "settings": rec.settings,
            "settings_spec": d.settings,
            "settings_order": d.settings_order or list(d.settings),
            "secrets_spec": {k: {kk: vv for kk, vv in s.items() if kk != "default"} for k, s in d.secrets.items()},
            "secrets_set": {k: bool(v) for k, v in rec.secrets.items()},
            "requirements": self.requirements(rec),
            "install": d.install,
            "docs": d.docs,
            "panel": f"/plugins/{rec.name}/panel.js" if d.panel else None,
            "status": self._status(rec, host),
        })
        return out

    def overview(self):
        """Short state of every usable plugin (for /current_config)."""
        return {r.name: {"enabled": r.enabled, "running": r.running, "state": self._status(r, "").get("state")}
                for r in self.records.values() if r.instance is not None}

    # ================================================================== HTTP
    def register(self, app):
        bp = Blueprint("plugins", __name__)
        mgr = self

        def host():
            return request.host.rsplit(":", 1)[0] if request.host else ""

        @bp.route("/plugins")
        def list_plugins():
            return jsonify({"api_version": API_VERSION,
                            "plugins": [mgr.summary(r, host()) for r in mgr.records.values()]})

        @bp.route("/plugins/<name>", methods=["GET", "POST"])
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

        @bp.route("/plugins/<name>/start", methods=["POST"])
        def plugin_start(name):
            if name not in mgr.records:
                abort(404)
            return mgr._http(lambda: mgr.start(name)) or jsonify(mgr.info(name, host()))

        @bp.route("/plugins/<name>/stop", methods=["POST"])
        def plugin_stop(name):
            if name not in mgr.records:
                abort(404)
            return mgr._http(lambda: mgr.stop(name)) or jsonify(mgr.info(name, host()))

        @bp.route("/plugins/<name>/panel.js")
        def plugin_panel(name):
            rec = mgr.records.get(name)
            if rec is None or rec.definition is None or not rec.definition.panel:
                abort(404)
            return send_file(rec.definition.panel, mimetype="text/javascript", max_age=0)

        app.register_blueprint(bp)

        # each plugin's own endpoints
        for rec in self.records.values():
            if rec.instance is None:
                continue
            pbp = Blueprint(f"plugin_{rec.name}".replace("-", "_"), rec.name)
            try:
                rec.instance.register_routes(pbp)
                app.register_blueprint(pbp, url_prefix=f"/plugins/{rec.name}")
            except Exception as e:
                rec.error = f"could not register its endpoints: {e}"
                rec.instance = None
                print(f"[plugins] {rec.name}: {rec.error}")
                traceback.print_exc()
                continue
            clashes = [rule.rule for rule in app.url_map.iter_rules()
                       if rule.endpoint.startswith(pbp.name + ".")
                       and rule.rule.rstrip("/").rsplit("/", 1)[-1] in RESERVED_ROUTES
                       and rule.rule.count("/") == 3]
            if clashes:
                print(f"[plugins] {rec.name}: these routes are hidden by the server's own: {clashes}")

    def _http(self, fn):
        """Run fn; return None or an error response."""
        try:
            fn()
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except NotReady as e:
            return jsonify({"error": str(e), "requirements": e.report}), 409
        except RuntimeError as e:
            return jsonify({"error": str(e)}), 409
        return None
