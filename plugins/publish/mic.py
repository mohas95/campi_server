"""
Microphones for the publish plugin: finding them, checking access, testing the level, and the
ffmpeg input that captures from one.

Microphones are ALSA capture devices: a USB microphone, a USB sound card, or a webcam with a
built-in microphone. They're found in /proc/asound (no extra packages) and named
"plughw:CARD=<card id>,DEV=<n>": the card id stays the same when the microphone is plugged into
another port or the Pi restarts (card numbers can change), and "plughw" converts whatever the
device delivers (mono, 44.1 kHz, ...) into what ffmpeg asks for.

The mic_device setting is "auto" (the first microphone found), one of those names, or any other
ALSA device name (e.g. "hw:2,0", "default"), which is used as is.
"""

import os
import re
import subprocess
from pathlib import Path

ASOUND = Path("/proc/asound")
SND = Path("/dev/snd")

_CARD_RE = re.compile(r"^\s*(\d+)\s+\[(\S+)\s*\]:\s*(.*)$")
_PCM_RE = re.compile(r"^(\d+)-(\d+):\s*(.*?)\s*:")


class MicError(Exception):
    pass


def list_mics(asound=None):
    """[{device, name, card, id, pcm}] for every ALSA capture device, in card order."""
    asound = Path(asound or ASOUND)
    try:
        cards_txt = (asound / "cards").read_text()
        pcm_txt = (asound / "pcm").read_text()
    except OSError:
        return []
    cards = {}
    for line in cards_txt.splitlines():
        m = _CARD_RE.match(line)
        if m:
            desc = m.group(3)
            # " USB-Audio - USB PnP Sound Device": the part after the driver name
            name = desc.split(" - ", 1)[1].strip() if " - " in desc else desc.strip()
            cards[int(m.group(1))] = (m.group(2), name)
    mics = []
    for line in pcm_txt.splitlines():
        m = _PCM_RE.match(line)
        if not m or "capture" not in line:
            continue
        card, dev = int(m.group(1)), int(m.group(2))
        if card not in cards:
            continue
        card_id, name = cards[card]
        mics.append({"device": f"plughw:CARD={card_id},DEV={dev}", "name": name, "card": card,
                     "id": card_id, "pcm": m.group(3)})
    return mics


def _card_id(device):
    m = re.search(r"CARD=([^,]+)", device or "")
    return m.group(1) if m else None


def resolve(setting, asound=None):
    """(device, info) for the mic_device setting. info is the listed microphone (or None for an
    ALSA name that isn't in the list, used as is). Raises MicError when it isn't plugged in."""
    setting = (setting or "auto").strip()
    mics = list_mics(asound)
    if setting == "auto":
        if not mics:
            raise MicError("no microphone found (plug in a USB microphone, or a webcam with one)")
        return mics[0]["device"], mics[0]
    for m in mics:
        if setting == m["device"]:
            return setting, m
    card = _card_id(setting)
    if card is not None:
        found = [m for m in mics if m["id"] == card]
        if not found:
            raise MicError(f"microphone '{card}' isn't plugged in"
                           + (f" (found: {', '.join(m['id'] for m in mics)})" if mics else ""))
        return setting, found[0]
    return setting, None                     # "default", "hw:1,0", "pulse", ...: trust it


def can_open(info, snd=None):
    """(ok, detail): this process may open the microphone's sound device (the 'audio' group)."""
    if info is None:
        return True, ""
    snd = Path(snd or SND)
    ctl = snd / f"controlC{info['card']}"
    if not ctl.exists():
        return True, ""                      # can't tell (unusual /dev layout): let ffmpeg try
    if os.access(ctl, os.R_OK | os.W_OK):
        return True, ""
    return False, "campi's user isn't allowed to use sound devices (not in the 'audio' group)"


def input_args(device):
    """ffmpeg input options that capture from the microphone. A big queue, so a busy moment in
    the encoder doesn't drop sound."""
    return ["-f", "alsa", "-thread_queue_size", "1024", "-i", device]


def test_level(device, seconds=2.0, timeout=10):
    """Record `seconds` from the microphone and return {mean_db, max_db}. Raises MicError with
    ffmpeg's reason (busy, no permission, unplugged...)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *input_args(device), "-t", f"{seconds:g}",
           "-af", "volumedetect", "-f", "null", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise MicError("ffmpeg isn't installed")
    except subprocess.TimeoutExpired:
        raise MicError("the microphone didn't deliver any sound (timed out)")
    mean = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", out.stderr)
    peak = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", out.stderr)
    if out.returncode != 0 or not mean:
        lines = [l for l in out.stderr.splitlines() if l.strip()]
        reason = lines[-1] if lines else f"ffmpeg exited with {out.returncode}"
        if "busy" in reason.lower():
            reason = "the microphone is in use by another program (or by publishing)"
        elif "permission" in reason.lower():
            reason = "no permission to use the microphone (campi's user must be in the 'audio' group)"
        raise MicError(reason)
    num = lambda m: None if m.group(1) == "-inf" else float(m.group(1))
    return {"mean_db": num(mean), "max_db": num(peak) if peak else None}


def describe_level(max_db):
    """A short verdict for a peak level in dBFS."""
    if max_db is None or max_db < -60:
        return "silent: is the microphone muted or the wrong device?"
    if max_db < -35:
        return "very quiet: raise mic_volume or move the microphone closer"
    if max_db < -12:
        return "good"
    if max_db < -1:
        return "loud but fine"
    return "too loud (clipping): lower mic_volume"
