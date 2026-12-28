"""Monitor plugin: sampling loop, CSV log, history, warnings and optional Wi-Fi recovery."""

import csv
import os
import re
import statistics
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from flask import jsonify, request, send_from_directory

from campi_plugin import Plugin

from . import sampler as S

SPEC = {
    "interval_s": {"type": "int", "default": 60, "min": 10, "max": 3600, "live": True, "group": "Recording",
                   "description": "seconds between samples"},
    "keep_days": {"type": "int", "default": 14, "min": 1, "max": 365, "live": True, "group": "Recording",
                  "description": "delete log files older than this many days"},
    "wifi_interface": {"type": "string", "default": "auto", "live": True, "group": "Network", "max_length": 32,
                       "forbidden_chars": " /\\'\"|;&$`",
                       "description": "Wi-Fi interface to watch; auto = the first one found"},
    "ping_target": {"type": "string", "default": "gateway", "live": True, "group": "Network", "max_length": 253,
                    "allow_empty": True,
                    "forbidden_chars": " /\\'\"|;&$`",
                    "description": "where the large-packet test pings: 'gateway' (your router) or a host / IP; empty = off"},
    "ping_size": {"type": "int", "default": 1400, "min": 56, "max": 1472, "live": True, "group": "Network",
                  "description": "ping size in bytes (large, so a link losing big packets shows up)"},
    "wifi_auto_recover": {"type": "bool", "default": False, "live": True, "group": "Automatic Wi-Fi recovery",
                          "group_switch": True,
                          "description": "restart the Wi-Fi (radio off and on) when large pings keep failing. "
                                         "Needs passwordless sudo. Off until you know it helps"},
    "recover_loss_pct": {"type": "int", "default": 50, "min": 10, "max": 100, "live": True,
                         "group": "Automatic Wi-Fi recovery",
                         "description": "a sample is bad when at least this % of the large pings are lost"},
    "recover_after": {"type": "int", "default": 3, "min": 1, "max": 60, "live": True,
                      "group": "Automatic Wi-Fi recovery",
                      "description": "restart the Wi-Fi after this many bad samples in a row"},
    "recover_cooldown_min": {"type": "int", "default": 30, "min": 5, "max": 1440, "live": True,
                             "group": "Automatic Wi-Fi recovery",
                             "description": "wait at least this long between two Wi-Fi restarts"},
}

# the columns of the log (and of /history), in order
FIELDS = ["time", "camera_status", "camera_fps", "camera_reconnects",
          "wifi_signal_dbm", "wifi_link_mbit", "wifi_tx_retries", "wifi_tx_failed", "wifi_power_save",
          "net_tx_mbit", "net_rx_mbit", "ping_loss_pct", "ping_ms",
          "pi_temp_c", "pi_throttled", "pi_cpu_mhz", "pi_load", "pi_mem_avail_mb", "pi_disk_free_gb",
          "campi_threads", "campi_rss_mb", "campi_fds", "campi_connections",
          "ffmpeg_rss_mb", "mediamtx_rss_mb", "event"]
NUMERIC = [f for f in FIELDS if f not in ("time", "camera_status", "wifi_power_save", "pi_throttled", "event")]
HISTORY_HOURS = 48              # kept in memory for charts (and reloaded from the logs at start)
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Monitor(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.history = deque(maxlen=20000)
        self._checked_logs = set()          # logs whose columns are known to be current
        self._prev = None                  # counters at the previous sample, for rates
        self._bad = 0                      # bad samples in a row (for recovery)
        self._last_recovery = 0.0
        self.events = deque(maxlen=50)
        self._state = {"state": "stopped", "last_error": None, "samples": 0}
        self._load_history()

    # ------------------------------------------------------------------ plugin API
    def start(self):
        self.stop()
        self._stop.clear()
        self._prev = None
        with self.lock:
            self._state.update(state="running", last_error=None)
        self._thread = threading.Thread(target=self._run, daemon=True, name="monitor")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=15)
        self._thread = None
        with self.lock:
            self._state["state"] = "stopped"

    def settings_changed(self, names):
        self._wake.set()

    def status(self, host):
        with self.lock:
            st = dict(self._state)
            latest = self.history[-1] if self.history else None
            events = list(self.events)
        st["latest"] = latest
        st["events"] = events[-10:]
        st["folder"] = str(self.ctx.data_dir)
        st["warnings"] = self._warnings(latest) if st["state"] != "stopped" else []
        if latest:
            parts = []
            if latest.get("camera_fps") is not None:
                parts.append(f"camera {latest['camera_fps']:g} fps")
            if latest.get("net_tx_mbit") is not None:
                parts.append(f"sending {latest['net_tx_mbit']:g} Mbit/s")
            if latest.get("ping_loss_pct") is not None:
                parts.append(f"big-ping loss {latest['ping_loss_pct']:g}%")
            if latest.get("pi_temp_c") is not None:
                parts.append(f"{latest['pi_temp_c']:g} °C")
            st["summary"] = ", ".join(parts)
        return st

    # ------------------------------------------------------------------ loop
    def _run(self):
        next_t = time.monotonic()
        while not self._stop.is_set():
            if time.monotonic() >= next_t:
                try:
                    row = self._sample()
                    self._record(row)
                    self._maybe_recover(row)
                    with self.lock:
                        self._state.update(state="running", last_error=None)
                        self._state["samples"] += 1
                except Exception as e:                       # keep monitoring whatever happens
                    self.ctx.log(f"sample failed: {e}")
                    with self.lock:
                        self._state["last_error"] = f"sample failed: {e}"
                next_t = time.monotonic() + self.ctx.settings["interval_s"]
            self._wake.clear()
            if self._stop.is_set():     # stop() during the sample: its wake-up was just cleared
                break
            self._wake.wait(max(0.05, next_t - time.monotonic()))
            if self._wake.is_set() and not self._stop.is_set():
                # settings changed: next sample one (new) interval after the last one
                next_t = min(next_t, time.monotonic() + self.ctx.settings["interval_s"])

    def _iface(self, s):
        name = s["wifi_interface"]
        if name and name != "auto":
            return name
        found = S.wireless_interfaces()
        return found[0] if found else None

    def _sample(self):
        s = self.ctx.settings
        now = time.time()
        mono = time.monotonic()
        row = dict.fromkeys(FIELDS)
        row["time"] = round(now, 1)

        # camera: delivered frame rate of the default stream since the last sample
        cam = self.ctx.camera_info()
        cam_key = None
        if cam:
            row["camera_status"] = cam["health"]["status"]
            row["camera_reconnects"] = cam["health"].get("reconnect_count")
            stream = cam.get("default_stream")
            count = (cam.get("frame_counts") or {}).get(stream)
            cam_key = (cam.get("instance"), stream, count)
        else:
            row["camera_status"] = "none"

        # network
        iface = self._iface(s)
        route_iface, gateway = S.default_route()
        traffic_iface = iface or route_iface
        tx, rx = S.iface_bytes(traffic_iface) if traffic_iface else (None, None)
        retries = failed = None
        if iface:
            link = S.wifi_link(iface)
            row["wifi_signal_dbm"] = link.get("signal_dbm")
            row["wifi_link_mbit"] = link.get("tx_mbit")
            row["wifi_power_save"] = S.wifi_power_save(iface)
            retries, failed = S.wifi_counters(iface)
        target = s["ping_target"]
        if target == "gateway":
            target = gateway
        if target:
            row["ping_loss_pct"], row["ping_ms"] = S.ping(target, s["ping_size"])

        # the Pi
        row["pi_temp_c"] = S.pi_temp_c()
        thr = S.throttled()
        row["pi_throttled"] = f"0x{thr:x}" if thr is not None else None
        row["pi_cpu_mhz"] = S.cpu_mhz()
        row["pi_load"] = S.load1()
        row["pi_mem_avail_mb"] = S.mem_available_mb()
        row["pi_disk_free_gb"] = S.disk_free_gb(self.ctx.data_dir)

        # this server
        p = S.process_stats()
        row["campi_threads"], row["campi_rss_mb"] = p["threads"], p["rss_mb"]
        h = S.helper_memory()
        row["ffmpeg_rss_mb"], row["mediamtx_rss_mb"] = h["ffmpeg_mb"], h["mediamtx_mb"]
        row["campi_fds"], row["campi_connections"] = p["fds"], p["connections"]

        # rates since the previous sample
        prev, self._prev = self._prev, {"mono": mono, "cam": cam_key, "tx": tx, "rx": rx,
                                        "retries": retries, "failed": failed, "iface": traffic_iface}
        if prev:
            dt = mono - prev["mono"]
            if dt > 0:
                if cam_key and prev["cam"] and cam_key[:2] == prev["cam"][:2] and \
                        None not in (cam_key[2], prev["cam"][2]) and cam_key[2] >= prev["cam"][2]:
                    row["camera_fps"] = round((cam_key[2] - prev["cam"][2]) / dt, 1)
                if prev["iface"] == traffic_iface and None not in (tx, prev["tx"]) and tx >= prev["tx"]:
                    row["net_tx_mbit"] = round((tx - prev["tx"]) * 8 / dt / 1e6, 2)
                    row["net_rx_mbit"] = round((rx - prev["rx"]) * 8 / dt / 1e6, 2)
                if None not in (retries, prev["retries"]) and retries >= prev["retries"]:
                    row["wifi_tx_retries"] = retries - prev["retries"]
                if None not in (failed, prev["failed"]) and failed >= prev["failed"]:
                    row["wifi_tx_failed"] = failed - prev["failed"]
        return row

    # ------------------------------------------------------------------ storage
    def _log_path(self, when):
        return self.ctx.data_dir / f"{datetime.fromtimestamp(when).strftime('%Y-%m-%d')}.csv"

    def _record(self, row):
        with self.lock:
            self.history.append(row)
            cutoff = time.time() - HISTORY_HOURS * 3600
            while self.history and self.history[0]["time"] < cutoff:
                self.history.popleft()
        path = self._log_path(row["time"])
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        if not new:
            self._upgrade_log(path)
        with open(path, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(FIELDS)
            w.writerow(["" if row[k] is None else row[k] for k in FIELDS])
        if new:                                    # a new day: clean up old logs
            self._cleanup()

    def _upgrade_log(self, path):
        """A log written by an older version (fewer columns) is rewritten once with today's columns,
        so its old and new rows stay readable together."""
        if path in self._checked_logs:
            return
        self._checked_logs.add(path)
        try:
            with open(path, newline="") as f:
                header = next(csv.reader(f), None)
                if header == FIELDS:
                    return
                f.seek(0)
                rows = list(csv.DictReader(f))
            tmp = path.with_suffix(".tmp")
            with open(tmp, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(FIELDS)
                for rec in rows:
                    w.writerow([rec.get(k) or "" for k in FIELDS])
            os.replace(tmp, path)
        except (OSError, csv.Error) as e:
            self.ctx.log(f"couldn't update the columns of {path.name}: {e}")

    def _cleanup(self):
        cutoff = (datetime.now() - timedelta(days=self.ctx.settings["keep_days"])).strftime("%Y-%m-%d")
        for f in self.ctx.data_dir.glob("*.csv"):
            if DAY_RE.match(f.stem) and f.stem < cutoff:
                try:
                    f.unlink()
                except OSError:
                    pass

    def _load_history(self):
        """Reload the last two days from the logs, so charts survive restarts and reboots."""
        cutoff = time.time() - HISTORY_HOURS * 3600
        days = [datetime.now() - timedelta(days=d) for d in (2, 1, 0)]
        for day in days:
            path = self.ctx.data_dir / f"{day.strftime('%Y-%m-%d')}.csv"
            try:
                with open(path, newline="") as f:
                    for rec in csv.DictReader(f):
                        row = {k: (rec.get(k) or None) for k in FIELDS}
                        try:
                            row["time"] = float(row["time"])
                        except (TypeError, ValueError):
                            continue
                        if row["time"] < cutoff:
                            continue
                        for k in NUMERIC:
                            if row[k] is not None:
                                try:
                                    row[k] = float(row[k])
                                except ValueError:
                                    row[k] = None
                        self.history.append(row)
            except FileNotFoundError:
                pass
            except Exception as e:
                self.ctx.log(f"couldn't read {path}: {e}")

    # ------------------------------------------------------------------ analysis
    def _warnings(self, latest):
        if not latest:
            return []
        w = []
        thr = latest.get("pi_throttled")
        if thr:
            now, past = S.describe_throttled(int(thr, 16))
            if now:
                w.append("The Pi is limited right now: " + ", ".join(now) + " (power supply or cooling)")
            elif past:
                w.append("Since the last boot the Pi has had: " + ", ".join(past) + " (power supply or cooling)")
        if (latest.get("pi_temp_c") or 0) >= 80:
            w.append(f"The Pi is hot ({latest['pi_temp_c']:g} °C): it slows itself down from about 80 °C")
        if latest.get("ping_loss_pct") is not None and latest["ping_loss_pct"] >= 20:
            w.append(f"{latest['ping_loss_pct']:g}% of large packets to the router are lost: "
                     "the network is struggling (streams will be slow or stutter)")
        if latest.get("wifi_signal_dbm") is not None and latest["wifi_signal_dbm"] <= -72:
            w.append(f"Weak Wi-Fi signal ({latest['wifi_signal_dbm']:g} dBm)")
        if latest.get("wifi_power_save") == "on":
            w.append("Wi-Fi power saving is on: it can make streams stutter "
                     "(scripts/install.sh turns it off, or: sudo iw dev wlan0 set power_save off)")
        if latest.get("pi_disk_free_gb") is not None and latest["pi_disk_free_gb"] < 1:
            w.append(f"Disk almost full ({latest['pi_disk_free_gb']:g} GB free)")
        if latest.get("pi_mem_avail_mb") is not None and latest["pi_mem_avail_mb"] < 300:
            w.append(f"Memory almost full ({latest['pi_mem_avail_mb']:g} MB available)")
        # the frame rate compared with the last few hours
        with self.lock:
            fps = [r["camera_fps"] for r in self.history if r.get("camera_fps") is not None]
        if len(fps) >= 10 and latest.get("camera_fps") is not None:
            usual = statistics.median(fps[-360:])
            if usual > 2 and latest["camera_fps"] < 0.6 * usual:
                w.append(f"The camera delivers {latest['camera_fps']:g} fps, well below its usual {usual:g} fps")
        return w

    # ------------------------------------------------------------------ recovery
    def _maybe_recover(self, row):
        s = self.ctx.settings
        bad = row.get("ping_loss_pct") is not None and row["ping_loss_pct"] >= s["recover_loss_pct"]
        self._bad = self._bad + 1 if bad else 0
        if not s["wifi_auto_recover"] or self._bad < s["recover_after"]:
            return
        if time.time() - self._last_recovery < s["recover_cooldown_min"] * 60:
            return
        self._last_recovery = time.time()
        self._bad = 0
        ok, detail = self.restart_wifi()
        self._event(f"Wi-Fi restarted automatically ({row['ping_loss_pct']:g}% large-ping loss): {detail}"
                    if ok else f"automatic Wi-Fi restart failed: {detail}")

    def restart_wifi(self):
        """Turn the Wi-Fi radio off and on (NetworkManager). (ok, detail)."""
        prefix = [] if os.geteuid() == 0 else ["sudo", "-n"]
        try:
            off = subprocess.run(prefix + ["nmcli", "radio", "wifi", "off"], capture_output=True, text=True, timeout=20)
            if off.returncode != 0:
                return False, (off.stderr or off.stdout).strip() or "nmcli failed"
            time.sleep(3)
            on = subprocess.run(prefix + ["nmcli", "radio", "wifi", "on"], capture_output=True, text=True, timeout=20)
            if on.returncode != 0:
                return False, (on.stderr or on.stdout).strip() or "nmcli failed"
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)
        self._prev = None                     # counters restart with the interface
        return True, "radio turned off and on"

    def _event(self, text):
        self.ctx.log(text)
        ev = {"time": round(time.time(), 1), "text": text}
        with self.lock:
            self.events.append(ev)
            if self.history:
                self.history[-1]["event"] = text

    # ------------------------------------------------------------------ endpoints
    def register_routes(self, bp):
        @bp.route("/history")
        def history():
            try:
                hours = float(request.args.get("hours", 24))
            except ValueError:
                return jsonify({"error": "hours must be a number"}), 400
            hours = max(0.1, min(HISTORY_HOURS, hours))
            cutoff = time.time() - hours * 3600
            with self.lock:
                rows = [r for r in self.history if r["time"] >= cutoff]
            return jsonify({"fields": FIELDS, "hours": hours, "rows": [[r.get(k) for k in FIELDS] for r in rows]})

        @bp.route("/logs")
        def logs():
            files = sorted((f for f in self.ctx.data_dir.glob("*.csv") if DAY_RE.match(f.stem)), reverse=True) \
                if self.ctx.data_dir.is_dir() else []
            return jsonify({"folder": str(self.ctx.data_dir),
                            "logs": [{"day": f.stem, "bytes": f.stat().st_size, "url": f"/plugins/monitor/logs/{f.name}"}
                                     for f in files]})

        @bp.route("/logs/<name>")
        def log_file(name):
            if not (name.endswith(".csv") and DAY_RE.match(name[:-4])):
                return jsonify({"error": "no such log"}), 404
            return send_from_directory(self.ctx.data_dir, name, as_attachment=True, mimetype="text/csv")

        @bp.route("/restart-wifi", methods=["POST"])
        def restart_wifi():
            # answer first: if the page is on Wi-Fi, the connection drops for a few seconds
            def go():
                time.sleep(1)
                ok, detail = self.restart_wifi()
                self._event(f"Wi-Fi restarted from the web page: {detail}" if ok else f"Wi-Fi restart failed: {detail}")
            threading.Thread(target=go, daemon=True, name="restart-wifi").start()
            return jsonify({"restarting": True}), 202
