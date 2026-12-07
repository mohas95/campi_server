"""
Example client for the data API: list streams, take a synchronised capture, save it.

    python test/capture_client.py                       # default streams, npz
    python test/capture_client.py --streams rgb,depth --format zip --out captures/

Works with any camera: a webcam returns one "image" stream, the rgbd pipeline returns
"rgb" + "depth" (uint16 mm, aligned to rgb) plus calibration.
"""

import argparse
import io
import json
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import requests

SERVER_URL = "http://campi.local:5000"


def get_streams(server=SERVER_URL):
    r = requests.get(f"{server}/streams", timeout=5)
    r.raise_for_status()
    return r.json()


def capture(server=SERVER_URL, streams=None, fmt="npz", retries=5, retry_delay=2.0):
    """Returns (frames: {stream: np.ndarray}, metadata: dict).
    Retries on 503 (camera reconnecting / not ready); raises on other errors."""
    params = {"format": fmt}
    if streams:
        params["streams"] = ",".join(streams)

    for attempt in range(retries):
        r = requests.get(f"{server}/capture", params=params, timeout=30)
        if r.status_code == 503 and attempt < retries - 1:
            print(f"camera not ready ({r.json().get('error')}), retrying in {retry_delay} s")
            time.sleep(retry_delay)
            continue
        if r.status_code != 200:
            raise RuntimeError(f"capture failed ({r.status_code}): {r.json().get('error')}")
        break

    if fmt == "npz":
        z = np.load(io.BytesIO(r.content), allow_pickle=False)
        metadata = json.loads(str(z["metadata"]))
        frames = {name: z[name] for name in z.files if name != "metadata"}
    else:
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        metadata = json.loads(zf.read("metadata.json"))
        frames = {Path(n).stem: cv2.imdecode(np.frombuffer(zf.read(n), np.uint8), cv2.IMREAD_UNCHANGED)
                  for n in zf.namelist() if n.endswith(".png")}
    return frames, metadata


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=SERVER_URL)
    ap.add_argument("--streams", default=None, help="comma-separated, e.g. rgb,depth (default: server's choice)")
    ap.add_argument("--format", default="npz", choices=["npz", "zip"])
    ap.add_argument("--out", default="captures", help="folder to save PNGs + metadata into")
    args = ap.parse_args()

    info = get_streams(args.server)
    print(f"camera: {info['camera']}")
    for name, meta in info["streams"].items():
        print(f"  stream {name}: {meta.get('kind')} {meta.get('dtype')} {meta.get('units', '')}")
    print(f"  sync groups: {info['sync_groups']}")

    streams = args.streams.split(",") if args.streams else None
    frames, meta = capture(args.server, streams, args.format)
    print(f"captured {list(frames)} synchronized={meta['synchronized']} at {meta['capture_time']:.3f}")

    out = Path(args.out) / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    for name, frame in frames.items():
        cv2.imwrite(str(out / f"{name}.png"), frame)      # uint16 depth stays 16-bit
    (out / "metadata.json").write_text(json.dumps(meta, indent=2))
    print(f"saved to {out}/")

    if "depth" in frames:
        d = frames["depth"]
        valid = d[d > 0]
        h, w = d.shape
        print(f"depth: centre {d[h // 2, w // 2]} mm, valid pixels {100 * valid.size / d.size:.0f}%, "
              f"range {valid.min() if valid.size else 0}-{valid.max() if valid.size else 0} mm")
    calib = (meta.get("calibration") or {}).get("streams", {})
    for name, c in calib.items():
        if "fx" in c:
            print(f"intrinsics {name} ({c['width']}x{c['height']}): fx={c['fx']:.1f} fy={c['fy']:.1f} "
                  f"cx={c['cx']:.1f} cy={c['cy']:.1f}")


if __name__ == "__main__":
    main()
