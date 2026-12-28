"""
Reads the numbers the monitor records. Every function returns None for what it can't read (not
a Pi, no Wi-Fi, a tool missing), so the monitor works on any Linux machine with what's there.
"""

import os
import re
import shutil
import socket
import struct
import subprocess


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


# ------------------------------------------------------------------ the Pi
def pi_temp_c():
    raw = _read("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(int(raw) / 1000, 1)
    except (TypeError, ValueError):
        return None


def throttled():
    """The vcgencmd get_throttled bits as an int, or None (not a Pi / no access)."""
    if not shutil.which("vcgencmd"):
        return None
    out = _run(["vcgencmd", "get_throttled"], timeout=3)
    m = re.search(r"0x([0-9a-fA-F]+)", out or "")
    return int(m.group(1), 16) if m else None


THROTTLE_BITS = {0: "under-voltage", 1: "CPU frequency capped", 2: "throttled", 3: "soft temperature limit"}


def describe_throttled(value):
    """(now, since boot): lists of problems from the get_throttled bits."""
    if not value:
        return [], []
    now = [t for b, t in THROTTLE_BITS.items() if value & (1 << b)]
    past = [t for b, t in THROTTLE_BITS.items() if value & (1 << (b + 16))]
    return now, past


def cpu_mhz():
    raw = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    try:
        return round(int(raw) / 1000)
    except (TypeError, ValueError):
        return None


def load1():
    try:
        return round(os.getloadavg()[0], 2)
    except OSError:
        return None


def mem_available_mb():
    m = re.search(r"MemAvailable:\s+(\d+) kB", _read("/proc/meminfo") or "")
    return round(int(m.group(1)) / 1024) if m else None


def disk_free_gb(path):
    path = str(path)
    while not os.path.exists(path) and path not in ("/", ""):
        path = os.path.dirname(path)
    try:
        return round(shutil.disk_usage(path or "/").free / 1e9, 2)
    except OSError:
        return None


# ------------------------------------------------------------------ network
def wireless_interfaces():
    try:
        return sorted(n for n in os.listdir("/sys/class/net") if os.path.isdir(f"/sys/class/net/{n}/wireless"))
    except OSError:
        return []


def default_route():
    """(interface, gateway IP) of the default route, or (None, None)."""
    for line in (_read("/proc/net/route") or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) > 2 and parts[1] == "00000000" and parts[2] != "00000000":
            try:
                return parts[0], socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
            except (ValueError, OSError):
                pass
    return None, None


def iface_bytes(iface):
    """(tx bytes, rx bytes) so far on an interface."""
    try:
        return (int(_read(f"/sys/class/net/{iface}/statistics/tx_bytes")),
                int(_read(f"/sys/class/net/{iface}/statistics/rx_bytes")))
    except (TypeError, ValueError):
        return None, None


def wifi_link(iface):
    """{connected, ssid, signal_dbm, tx_mbit, rx_mbit, freq_mhz} from `iw dev <iface> link`."""
    if not shutil.which("iw"):
        return {}
    out = _run(["iw", "dev", iface, "link"], timeout=3)
    if out is None:
        return {}
    if "Not connected" in out:
        return {"connected": False}

    def num(pattern):
        m = re.search(pattern, out)
        return float(m.group(1)) if m else None
    ssid = re.search(r"SSID: (.*)", out)
    return {"connected": True, "ssid": ssid.group(1).strip() if ssid else None,
            "signal_dbm": num(r"signal:\s*(-?\d+)"), "tx_mbit": num(r"tx bitrate:\s*([\d.]+)"),
            "rx_mbit": num(r"rx bitrate:\s*([\d.]+)"), "freq_mhz": num(r"freq:\s*([\d.]+)")}


def wifi_counters(iface):
    """(tx retries, tx failed) so far, from `iw dev <iface> station dump` (the access point)."""
    if not shutil.which("iw"):
        return None, None
    out = _run(["iw", "dev", iface, "station", "dump"], timeout=3) or ""
    r = re.search(r"tx retries:\s*(\d+)", out)
    f = re.search(r"tx failed:\s*(\d+)", out)
    return (int(r.group(1)) if r else None), (int(f.group(1)) if f else None)


def wifi_power_save(iface):
    if not shutil.which("iw"):
        return None
    m = re.search(r"Power save:\s*(\w+)", _run(["iw", "dev", iface, "get", "power_save"], timeout=3) or "")
    return m.group(1).lower() if m else None


def ping(target, size=1400, count=5):
    """(loss %, average round trip ms) for `count` pings of `size` bytes. Large pings catch a link
    that passes small packets but loses big ones (fast pings, slow transfers)."""
    if not target or not shutil.which("ping"):
        return None, None
    try:
        # ping exits non-zero when packets are lost: read its summary whatever the exit code
        out = subprocess.run(["ping", "-n", "-q", "-c", str(count), "-i", "0.2", "-W", "1", "-s", str(size), target],
                             capture_output=True, text=True, timeout=count * 0.2 + 5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    loss = re.search(r"([\d.]+)% packet loss", out or "")
    rtt = re.search(r"= [\d.]+/([\d.]+)/", out or "")
    return (float(loss.group(1)) if loss else None), (float(rtt.group(1)) if rtt else None)


# ------------------------------------------------------------------ this server process
def process_stats():
    """{threads, rss_mb, fds, connections} of the campi server process (this process)."""
    status = _read("/proc/self/status") or ""
    th = re.search(r"Threads:\s+(\d+)", status)
    rss = re.search(r"VmRSS:\s+(\d+) kB", status)
    inodes = set()
    try:
        fds = os.listdir("/proc/self/fd")
        for fd in fds:
            try:
                link = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
    except OSError:
        fds = []
    connections = 0
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        for line in (_read(table) or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) > 9 and parts[3] == "01" and parts[9] in inodes:     # 01 = established
                connections += 1
    return {"threads": int(th.group(1)) if th else None, "rss_mb": round(int(rss.group(1)) / 1024) if rss else None,
            "fds": len(fds), "connections": connections}


# ------------------------------------------------------------------ helper processes
def helper_memory():
    """{ffmpeg_mb, mediamtx_mb}: resident memory of the ffmpeg processes this server started (the
    stream encoder) and of MediaMTX, in MB. None when not running. Both run for days when
    streaming, so a slow leak in either shows up here long before it causes trouble."""
    me = os.getpid()
    ffmpeg = mediamtx = None
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return {"ffmpeg_mb": None, "mediamtx_mb": None}
    for pid in pids:
        status = _read(f"/proc/{pid}/status")
        if not status:
            continue
        name = re.search(r"^Name:\s+(\S+)", status, re.MULTILINE)
        ppid = re.search(r"^PPid:\s+(\d+)", status, re.MULTILINE)
        rss = re.search(r"^VmRSS:\s+(\d+) kB", status, re.MULTILINE)
        if not (name and rss):
            continue
        mb = int(rss.group(1)) / 1024
        if name.group(1) == "ffmpeg" and ppid and int(ppid.group(1)) == me:
            ffmpeg = (ffmpeg or 0) + mb
        elif name.group(1) == "mediamtx":
            mediamtx = (mediamtx or 0) + mb
    return {"ffmpeg_mb": None if ffmpeg is None else round(ffmpeg),
            "mediamtx_mb": None if mediamtx is None else round(mediamtx)}
