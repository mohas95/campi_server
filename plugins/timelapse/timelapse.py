"""Timelapse capture loop, retention and endpoints. See __init__.py for the overview."""

import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timedelta

import cv2
from flask import Response, abort, jsonify, request, send_from_directory

from campi_plugin import Plugin, Unavailable

SPEC = {
    "streams": {"type": "string", "default": "default", "group": "What to save", "live": True,
                "suggest": "streams", "max_length": 300, "forbidden_chars": "/\\",
                "description": "streams and/or data outputs, comma-separated (e.g. rgb,depth,detections); "
                               "'default' = the camera's selected stream"},
    "format": {"type": "choice", "default": "png", "choices": ["png", "jpg"], "group": "What to save", "live": True,
               "description": "png: lossless (16-bit depth kept, for measuring); jpg: small files, for viewing"},
    "interval_s": {"type": "int", "default": 300, "min": 1, "max": 86400, "group": "When", "live": True,
                   "description": "seconds between captures (300 = every 5 minutes)"},
    "keep_days": {"type": "int", "default": 0, "min": 0, "max": 3650, "group": "Clean-up", "live": True,
                  "description": "delete captures older than this many days; 0 = keep everything"},
    "max_size_gb": {"type": "float", "default": 0.0, "min": 0, "max": 100000, "group": "Clean-up", "live": True,
                    "description": "delete the oldest captures when the folder grows beyond this; 0 = no limit"},
    "min_free_gb": {"type": "float", "default": 1.0, "min": 0, "max": 10000, "group": "Clean-up", "live": True,
                    "description": "pause (don't save) while the disk has less free space than this"},
}

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILE_RE = re.compile(r"^(\d{6})(?:_.+)?\.(png|jpg|json)$")
CLEANUP_EVERY = 60.0            # s between clean-up passes (they scan the folder)
JPEG_QUALITY = 92


class Timelapse(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._previews = {}                         # stream -> JPEG bytes of the latest capture
        self._usage = {"sets": 0, "files": 0, "bytes": 0, "oldest": None}
        self._status = {"state": "stopped", "last_error": None, "captures": 0, "skipped": 0,
                        "last_capture": None, "next_capture": None}

    # ------------------------------------------------------------------ plugin API
    def start(self):
        self.stop()
        self._stop.clear()
        with self.lock:
            self._status.update(state="starting", last_error=None, captures=0, skipped=0)
        self._thread = threading.Thread(target=self._run, daemon=True, name="timelapse")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self._thread = None
        with self.lock:
            self._status.update(state="stopped", next_capture=None)

    def settings_changed(self, names):
        # all settings are "live": the loop reads them on every pass; wake it to reschedule
        self._wake.set()

    def status(self, host):
        with self.lock:
            st = dict(self._status)
            st["on_disk"] = dict(self._usage)
            st["previews"] = sorted(self._previews)
        st["folder"] = str(self.ctx.data_dir)
        st["disk_free_gb"] = self._free_gb()
        if st["next_capture"]:
            st["next_capture_in_s"] = max(0, round(st["next_capture"] - time.time()))
        parts = [f"{st['captures']} saved"]
        if st["skipped"]:
            parts.append(f"{st['skipped']} skipped")
        if st["last_capture"]:
            parts.append("last " + datetime.fromtimestamp(st["last_capture"]["time"]).strftime("%H:%M:%S"))
        if st.get("next_capture_in_s") is not None and st["state"] in ("running", "waiting for camera"):
            parts.append(f"next in {st['next_capture_in_s']} s")
        st["summary"] = ", ".join(parts)
        return st

    # ------------------------------------------------------------------ loop
    def _run(self):
        self._cleanup()
        last_cleanup = time.monotonic()
        last = None                                   # when the previous capture was due
        while not self._stop.is_set():
            s = self.ctx.settings                     # read every pass: settings are live
            now = time.time()
            due = now if last is None else last + s["interval_s"]
            if now >= due:
                # stay on the schedule (no drift), unless we fell a whole interval behind
                last = due if last is not None and now - due < s["interval_s"] else now
                self._capture_once(s)
                continue
            if time.monotonic() - last_cleanup > CLEANUP_EVERY:
                self._cleanup()
                last_cleanup = time.monotonic()
            with self.lock:
                self._status["next_capture"] = due
            self._wake.clear()
            self._wake.wait(max(0.05, min(due - now, CLEANUP_EVERY)))   # woken early by settings_changed

    def _skip(self, state, reason):
        with self.lock:
            self._status["skipped"] += 1
            self._status["state"] = state
            self._status["last_error"] = reason

    def _free_gb(self):
        folder = self.ctx.data_dir
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            return round(shutil.disk_usage(folder).free / 1e9, 2)
        except OSError:
            return None

    def _capture_once(self, s):
        free = self._free_gb()
        if free is not None and free < s["min_free_gb"]:
            self._skip("paused: disk almost full", f"only {free} GB free (min_free_gb = {s['min_free_gb']})")
            return
        names = [n.strip() for n in s["streams"].split(",") if n.strip()] or ["default"]
        try:
            cap = self.ctx.capture(names)
        except Unavailable as e:
            self._skip("waiting for camera", str(e))
            return
        try:
            files = self._save(cap, s["format"])
        except Exception as e:
            self._skip("error", f"could not save: {e}")
            self.ctx.log(f"could not save: {e}")
            return
        with self.lock:
            self._status.update(state="running", last_error=None)
            self._status["captures"] += 1
            self._status["last_capture"] = {"time": cap.metadata["capture_time"], "files": files}
            self._usage["sets"] += 1
            self._usage["files"] += len(files)

    def _save(self, cap, fmt):
        when = datetime.fromtimestamp(cap.metadata["capture_time"])
        day_dir = self.ctx.data_dir / when.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        stem = when.strftime("%H%M%S")
        if (day_dir / f"{stem}.json").exists():          # two captures in one second
            raise RuntimeError("a capture with this time already exists (interval too short?)")
        files, size, previews = [], 0, {}
        for stream, image in cap.frames.items():
            view = cap.display(stream)
            ok, jpg = cv2.imencode(".jpg", view, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            if ok:
                previews[stream] = jpg.tobytes()
            if fmt == "png":
                ok, buf = cv2.imencode(".png", image)
            else:
                ok, buf = (True, jpg) if ok else (False, None)
            if not ok:
                raise RuntimeError(f"encoding {stream} failed")
            name = f"{stem}_{stream}.{fmt}"
            self._write(day_dir / name, buf.tobytes())
            files.append(f"{day_dir.name}/{name}")
            size += len(buf)
        meta = dict(cap.metadata)
        meta["files"] = {stream: f"{stem}_{stream}.{fmt}" for stream in cap.frames}
        body = json.dumps(meta, indent=2, default=str).encode()
        self._write(day_dir / f"{stem}.json", body)
        files.append(f"{day_dir.name}/{stem}.json")
        with self.lock:
            self._previews.update(previews)
            self._usage["bytes"] += size + len(body)
            if self._usage["oldest"] is None:
                self._usage["oldest"] = day_dir.name
        return files

    @staticmethod
    def _write(path, data):
        tmp = path.with_name(path.name + ".part")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)

    # ------------------------------------------------------------------ clean-up
    def _sets(self):
        """[(day, stem, [paths], bytes)], oldest first. Only files this plugin writes."""
        root = self.ctx.data_dir
        if not root.is_dir():
            return []
        sets = []
        for day in sorted(p for p in root.iterdir() if p.is_dir() and DAY_RE.match(p.name)):
            groups = {}
            for f in day.iterdir():
                m = FILE_RE.match(f.name)
                if m and f.is_file():
                    groups.setdefault(m.group(1), []).append(f)
            for stem in sorted(groups):
                paths = groups[stem]
                sets.append((day.name, stem, paths, sum(p.stat().st_size for p in paths)))
        return sets

    def _cleanup(self):
        s = self.ctx.settings
        try:
            sets = self._sets()
            removed = 0
            if s["keep_days"] > 0:
                cutoff = (datetime.now() - timedelta(days=s["keep_days"])).strftime("%Y-%m-%d")
                old = [x for x in sets if x[0] < cutoff]
                removed += self._delete(old)
                sets = [x for x in sets if x[0] >= cutoff]
            if s["max_size_gb"] > 0:
                limit = s["max_size_gb"] * 1e9
                total = sum(x[3] for x in sets)
                drop = []
                while sets and total > limit:
                    x = sets.pop(0)
                    total -= x[3]
                    drop.append(x)
                removed += self._delete(drop)
            if removed:
                self.ctx.log(f"clean-up: removed {removed} old capture(s)")
            with self.lock:
                self._usage = {"sets": len(sets), "files": sum(len(x[2]) for x in sets),
                               "bytes": sum(x[3] for x in sets), "oldest": sets[0][0] if sets else None}
        except Exception as e:
            self.ctx.log(f"clean-up failed: {e}")

    def _delete(self, sets):
        days = set()
        for day, _, paths, _ in sets:
            for p in paths:
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
            days.add(day)
        for day in days:
            d = self.ctx.data_dir / day
            try:
                d.rmdir()                       # only if empty
            except OSError:
                pass
        return len(sets)

    # ------------------------------------------------------------------ endpoints
    def register_routes(self, bp):
        @bp.route("/latest")
        def latest():
            with self.lock:
                previews = dict(self._previews)
            stream = request.args.get("stream") or (sorted(previews)[0] if previews else None)
            if stream not in previews:
                return jsonify({"error": "no capture yet" if not previews else f"no preview for '{stream}'",
                                "available": sorted(previews)}), 404
            return Response(previews[stream], mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

        @bp.route("/sets")
        def sets():
            try:
                limit = max(1, min(1000, int(request.args.get("limit", 50))))
            except ValueError:
                return jsonify({"error": "limit must be a number"}), 400
            out = []
            for day, stem, paths, size in reversed(self._sets()[-limit:]):
                out.append({"day": day, "time": stem, "bytes": size,
                            "files": sorted(f"{day}/{p.name}" for p in paths)})
            return jsonify({"folder": str(self.ctx.data_dir), "sets": out})

        @bp.route("/files/<day>/<name>")
        def files(day, name):
            if not DAY_RE.match(day) or not FILE_RE.match(name):
                abort(404)
            return send_from_directory(self.ctx.data_dir / day, name, as_attachment=True)
