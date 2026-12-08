"""
Example client for /groups/<group>/live: every matched set of a sync group (images + data from
the same moment), as it happens.

    python test/live_client.py                          # first sync group, print each set
    python test/live_client.py --group det --show       # show the image with detections drawn
    python test/live_client.py --format png --count 10  # lossless (uint16 depth stays 16-bit)

Detections are drawn if a data value is a list of dicts with a "box" of normalised
[xmin, ymin, xmax, ymax] (0..1, like depthai's ImgDetection), and optionally "label" and
"confidence".
"""

import argparse
import json
import time

import cv2
import numpy as np
import requests

SERVER_URL = "http://campi.local:5000"
BOUNDARY = b"--campi-set\r\n"


def iter_parts(resp):
    """(headers, body) for each part of the multipart stream. Parts carry Content-Length,
    so bodies are read exactly (no scanning of binary data for the boundary)."""
    chunks = resp.iter_content(chunk_size=65536)
    buf = b""

    def more():
        nonlocal buf
        try:
            buf += next(chunks)
            return True
        except StopIteration:
            return False

    while True:
        while (i := buf.find(BOUNDARY)) < 0:
            if not more():
                return
        buf = buf[i + len(BOUNDARY):]
        while b"\r\n\r\n" not in buf:
            if not more():
                return
        head, buf = buf.split(b"\r\n\r\n", 1)
        headers = dict(line.split(": ", 1) for line in head.decode().split("\r\n") if ": " in line)
        n = int(headers["Content-Length"])
        while len(buf) < n:
            if not more():
                return
        body, buf = buf[:n], buf[n:]
        yield headers, body


def decode_image(headers, body):
    if headers["Content-Type"] == "application/octet-stream":       # raw
        h, w, c = int(headers["X-Height"]), int(headers["X-Width"]), int(headers["X-Channels"])
        arr = np.frombuffer(body, np.dtype(headers["X-Dtype"]))
        return arr.reshape((h, w) if c == 1 else (h, w, c))
    return cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_UNCHANGED)


def iter_sets(server=SERVER_URL, group=None, fmt="jpg", timeout=30):
    """Yields ("set", info, {stream: image}) for each matched set, and ("status", info, None)
    while the camera is reconnecting. info["data"] holds the data from the same moment."""
    if group is None:
        groups = requests.get(f"{server}/groups", timeout=5).json()
        if not groups:
            raise RuntimeError("the running pipeline has no sync groups")
        group = next(iter(groups))
    with requests.get(f"{server}/groups/{group}/live", params={"format": fmt},
                      stream=True, timeout=timeout) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"{resp.status_code}: {resp.json().get('error')}")
        current, images = None, {}
        for headers, body in iter_parts(resp):
            part = headers.get("X-Part")
            if part == "status":
                yield "status", json.loads(body), None
            elif part == "set":
                current, images = json.loads(body), {}
                if not current["images"]:
                    yield "set", current, {}
            elif part == "image" and current is not None and int(headers["X-Seq"]) == current["seq"]:
                images[headers["X-Stream"]] = decode_image(headers, body)
                if len(images) == len(current["images"]):
                    yield "set", current, images


def draw_detections(image, data):
    """Draw every list of {"box": [x1, y1, x2, y2] normalised, "label", "confidence"}."""
    out = image if image.ndim == 3 else cv2.cvtColor(cv2.convertScaleAbs(image, alpha=255 / max(image.max(), 1)), cv2.COLOR_GRAY2BGR)
    out = out.copy()
    h, w = out.shape[:2]
    for value in data.values():
        if not isinstance(value, list):
            continue
        for det in value:
            if not isinstance(det, dict) or "box" not in det:
                continue
            x1, y1, x2, y2 = det["box"]
            p1, p2 = (int(x1 * w), int(y1 * h)), (int(x2 * w), int(y2 * h))
            cv2.rectangle(out, p1, p2, (0, 255, 0), 2)
            text = f"{det.get('label', '')} {det.get('confidence', 0):.2f}".strip()
            cv2.putText(out, text, (p1[0], max(12, p1[1] - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1, cv2.LINE_AA)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=SERVER_URL)
    ap.add_argument("--group", default=None, help="sync group (default: the first one)")
    ap.add_argument("--format", default="jpg", choices=["jpg", "png", "raw"])
    ap.add_argument("--count", type=int, default=0, help="stop after N sets (0 = run until Ctrl-C)")
    ap.add_argument("--show", action="store_true", help="show the first image with detections drawn")
    args = ap.parse_args()

    n, t0 = 0, time.monotonic()
    try:
        for kind, info, images in iter_sets(args.server, args.group, args.format):
            if kind == "status":
                print(f"camera {info['status']} - waiting")
                continue
            n += 1
            data_summary = {k: (f"{len(v)} items" if isinstance(v, list) else v) for k, v in info["data"].items()}
            shapes = {k: tuple(v.shape) for k, v in images.items()}
            print(f"set {info['seq']}: images {shapes} data {data_summary} "
                  f"({n / max(time.monotonic() - t0, 1e-6):.1f} sets/s)")
            if args.show and images:
                cv2.imshow(f"{info['group']} (live)", draw_detections(next(iter(images.values())), info["data"]))
                if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                    break
            if args.count and n >= args.count:
                break
    except KeyboardInterrupt:
        pass
    finally:
        if args.show:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
