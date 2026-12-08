"""
The server's own process and the machine: who it runs as, whether it may use sudo, which systemd
service it is, and restarting it. Used by the Settings page (restart button, install scripts).
"""

import os
import shutil
import subprocess
import threading
import time

from campi_version import __version__

STARTED = time.time()                 # when this server process started (changes on every restart)
SUDO_CACHE = 30.0                     # s
RESTART_DELAY = 1.0                   # s: lets the HTTP response go out before the restart

_sudo = (None, 0.0)


def current_user():
    try:
        import pwd
        return pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        return None


def passwordless_sudo(fresh=False):
    """True if this process can run `sudo -n ...` (no password prompt)."""
    global _sudo
    ok, when = _sudo
    if ok is not None and not fresh and time.monotonic() - when < SUDO_CACHE:
        return ok
    ok = False
    if shutil.which("sudo"):
        try:
            ok = subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0
        except Exception:
            ok = False
    _sudo = (ok, time.monotonic())
    return ok


def systemd_unit():
    """The systemd service running this server (e.g. "campi.service"), or None when it was
    started some other way (a terminal, an IDE)."""
    if not os.environ.get("INVOCATION_ID"):          # systemd sets this for the services it starts
        return None
    try:
        with open("/proc/self/cgroup") as f:
            for line in f:
                last = line.strip().split(":", 2)[-1].rstrip("/").rsplit("/", 1)[-1]
                if last.endswith(".service") and not last.startswith("user@"):
                    return last
    except OSError:
        pass
    return None


def restart_capability(fresh=False):
    """Can the Settings page restart the server? {"allowed", "reason", "unit", "command"}."""
    unit = systemd_unit()
    if unit is None:
        return {"allowed": False, "unit": None, "command": None,
                "reason": "the server isn't running as a systemd service (started by hand?): "
                          "stop it and start it again where you started it"}
    if os.geteuid() == 0:
        command = ["systemctl", "restart", "--no-block", unit]
    elif passwordless_sudo(fresh):
        command = ["sudo", "-n", "systemctl", "restart", "--no-block", unit]
    else:
        return {"allowed": False, "unit": unit, "command": None,
                "reason": f"the server's user ({current_user()}) can't use sudo without a password: "
                          f"run `sudo systemctl restart {unit}` on the Pi"}
    return {"allowed": True, "unit": unit, "command": command, "reason": f"systemctl restart {unit}"}


def restart_service(command):
    """Ask systemd to restart us, after a short delay (in the background)."""
    def run():
        time.sleep(RESTART_DELAY)
        print(f"Restart requested from the Settings page: {' '.join(command)}", flush=True)
        # --no-block: systemd queues the restart and returns; it then stops this process (normal
        # SIGTERM shutdown: camera and plugins stopped) and starts the service again
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    threading.Thread(target=run, daemon=True, name="restart").start()


def reboot_capability(fresh=False):
    """Can the Settings page restart the whole Pi? Needs root or passwordless sudo."""
    if os.geteuid() == 0:
        return {"allowed": True, "command": ["systemctl", "reboot"], "reason": "systemctl reboot"}
    if passwordless_sudo(fresh):
        return {"allowed": True, "command": ["sudo", "-n", "systemctl", "reboot"], "reason": "sudo systemctl reboot"}
    return {"allowed": False, "command": None,
            "reason": f"the server's user ({current_user()}) can't use sudo without a password: "
                      "run `sudo reboot` on the Pi"}


def reboot(command):
    """Restart the machine, after a short delay (in the background)."""
    def run():
        time.sleep(RESTART_DELAY)
        print(f"Reboot requested from the Settings page: {' '.join(command)}", flush=True)
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    threading.Thread(target=run, daemon=True, name="reboot").start()


def system_uptime():
    try:
        with open("/proc/uptime") as f:
            return round(float(f.read().split()[0]))
    except (OSError, ValueError):
        return None


def info():
    unit = systemd_unit()
    return {"version": __version__, "started": STARTED, "uptime_s": round(time.time() - STARTED), "pid": os.getpid(),
            "user": current_user(), "unit": unit, "system_uptime_s": system_uptime()}
