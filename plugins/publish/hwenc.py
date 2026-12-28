"""
The Raspberry Pi's hardware H.264 encoder (Pi 4, Pi 3, Zero 2, CM4; the Pi 5 has none), used by
ffmpeg as h264_v4l2m2m.

Detection, done once and remembered until campi restarts:
    1. the chip: the kernel's codec driver makes a video device named "bcm2835-codec-encode"
       (usually /dev/video11). Not there: no hardware encoder on this Pi, nothing else is tried.
    2. ffmpeg: it has the h264_v4l2m2m encoder.
    3. a 3-second test encode, which must give a keyframe every second and the stream's settings
       (SPS/PPS) with each keyframe, as YouTube and late-joining viewers need. If the settings
       come only once, the test is repeated with ffmpeg's dump_extra filter, which copies them to
       every keyframe.
"""
import subprocess
import threading
from pathlib import Path

CODEC = "h264_v4l2m2m"
SYSFS = Path("/sys/class/video4linux")
CHIP_NAME = "bcm2835-codec-encode"
MAX_PIXEL_RATE = 1920 * 1080 * 30          # the encoder's limit: 1080p at 30 fps
REPEAT_HEADERS = ["-flags:v", "+global_header", "-bsf:v", "dump_extra=freq=keyframe"]

_lock = threading.Lock()
_result = None


def find_device(sysfs=None):
    """/dev/videoN of the hardware encoder, or None."""
    root = Path(sysfs) if sysfs else SYSFS
    try:
        for d in sorted(root.iterdir()):
            try:
                if (d / "name").read_text().strip() == CHIP_NAME:
                    return f"/dev/{d.name}"
            except OSError:
                continue
    except OSError:
        pass
    return None


def nal_counts(data):
    """(keyframes, SPS) in an Annex B H.264 stream."""
    idr = sps = 0
    i = data.find(b"\x00\x00\x01")
    while i != -1 and i + 3 < len(data):
        t = data[i + 3] & 0x1F
        idr += t == 5
        sps += t == 7
        i = data.find(b"\x00\x00\x01", i + 3)
    return idr, sps


def test_encode(ffmpeg="ffmpeg", codec=CODEC, extra=(), seconds=3, timeout=30):
    """Encode a test picture for a few seconds. Returns (ok, message)."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
           "-i", f"testsrc=size=1280x720:rate=10:duration={seconds}",
           "-c:v", codec, "-pix_fmt", "yuv420p", "-b:v", "2500k", "-g", "10", *extra, "-f", "h264", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return False, "ffmpeg isn't installed"
    except subprocess.TimeoutExpired:
        return False, "the test encode didn't finish"
    if out.returncode != 0 or not out.stdout:
        err = out.stderr.decode(errors="replace").strip().splitlines()
        if any("ermission denied" in line for line in err):
            return False, "no permission to use the encoder (add campi's user to the 'video' group)"
        return False, "the test encode failed: " + (err[-1] if err else f"exit code {out.returncode}")
    idr, sps = nal_counts(out.stdout)
    if idr < 2:
        return False, "the encoder ignores the keyframe interval (YouTube needs a keyframe every 2-4 s)"
    if sps < 2:
        return False, "headers once only"
    return True, "ok"


def has_codec(ffmpeg="ffmpeg", codec=CODEC):
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return f" {codec} " in out


def probe(ffmpeg="ffmpeg", sysfs=None, codec=CODEC):
    """{"available": bool, "device": str|None, "extra": [ffmpeg args], "reason": str}, worked out once."""
    global _result
    with _lock:
        if _result is not None:
            return dict(_result)
        device = find_device(sysfs)
        r = {"available": False, "device": device, "extra": [], "reason": ""}
        if not device:
            r["reason"] = "this Pi has no hardware H.264 encoder"
        elif not has_codec(ffmpeg, codec):
            r["reason"] = f"this ffmpeg has no {codec} encoder"
        else:
            ok, msg = test_encode(ffmpeg, codec)
            if not ok and msg == "headers once only":
                ok, msg = test_encode(ffmpeg, codec, REPEAT_HEADERS)
                r["extra"] = list(REPEAT_HEADERS)
                if not ok and msg == "headers once only":
                    msg = "the encoder sends the stream's settings only once (viewers joining later couldn't start)"
            r["available"], r["reason"] = ok, ("" if ok else msg)
        _result = r
        return dict(r)


def forget():
    """Detect again next time (tests; or after installing a driver)."""
    global _result
    with _lock:
        _result = None
