"""
A stand-in for a USB webcam, so campi can be tested (and demonstrated) without one.

FakeCapture replaces cv2.VideoCapture: it "opens" any device, accepts the usual settings and
returns a synthetic BGR image that changes with every frame. fake_devices() is what
utils.list_available_devices() returns for it.
"""
import time

import cv2
import numpy as np

FAKE_DEVICE = "/dev/video0"


def fake_devices(**_):
    fps = [30.0, 15.0]
    return {FAKE_DEVICE: {
        "device": "Test webcam", "type": "v4l2", "unsupported_formats": ["H264"],
        "formats": [
            {"codec": "MJPG", "desc": "Motion-JPEG", "resolutions": [
                {"resolution": "1280x720", "fps": fps}, {"resolution": "640x480", "fps": fps}]},
            {"codec": "YUYV", "desc": "YUYV 4:2:2", "resolutions": [
                {"resolution": "640x480", "fps": fps}]},
        ]}}


def scene(width, height, n):
    """A tray of seedlings under grow lights, with a moving marker so every frame differs."""
    img = np.zeros((height, width, 3), np.uint8)
    img[:] = (60, 72, 88)
    tray = (int(width * .08), int(height * .2), int(width * .92), int(height * .9))
    cv2.rectangle(img, tray[:2], tray[2:], (40, 48, 58), -1)
    rng = np.random.default_rng(7)
    cols, rows = 6, 3
    for r in range(rows):
        for c in range(cols):
            cx = int(tray[0] + (c + .5) * (tray[2] - tray[0]) / cols)
            cy = int(tray[1] + (r + .5) * (tray[3] - tray[1]) / rows)
            cv2.circle(img, (cx, cy), int(height * .09), (30, 38, 46), -1)
            size = height * (.03 + .05 * rng.random())
            for a in range(4):
                ang = a * np.pi / 2 + rng.random()
                tip = (int(cx + size * np.cos(ang)), int(cy + size * np.sin(ang)))
                cv2.ellipse(img, ((cx + tip[0]) // 2, (cy + tip[1]) // 2), (int(size * .55), int(size * .25)),
                            np.degrees(ang), 0, 360, (60, 170 + int(40 * rng.random()), 90), -1, cv2.LINE_AA)
    x = int((n * 4) % width)
    cv2.line(img, (x, 0), (x, int(height * .04)), (230, 230, 230), 3)
    return img


class FakeCapture:
    def __init__(self, device=None, api=None):
        self.device, self.opened, self.n = device, True, 0
        self.props = {cv2.CAP_PROP_FRAME_WIDTH: 640.0, cv2.CAP_PROP_FRAME_HEIGHT: 480.0,
                      cv2.CAP_PROP_FPS: 30.0,
                      cv2.CAP_PROP_FOURCC: float(cv2.VideoWriter_fourcc(*"MJPG"))}
        self._next = time.monotonic()

    def isOpened(self):
        return self.opened

    def set(self, prop, value):
        self.props[prop] = float(value)
        return True

    def get(self, prop):
        return self.props.get(prop, 0.0)

    def read(self):
        if not self.opened:
            return False, None
        self._next += 1 / max(self.props[cv2.CAP_PROP_FPS], 1)
        time.sleep(max(0.0, self._next - time.monotonic()))
        self.n += 1
        w, h = int(self.props[cv2.CAP_PROP_FRAME_WIDTH]), int(self.props[cv2.CAP_PROP_FRAME_HEIGHT])
        return True, scene(w, h, self.n)

    def release(self):
        self.opened = False


def install(monkeypatch_target=None):
    """Use the fake camera from now on (patches cv2.VideoCapture and the device list)."""
    import camera.v4l2_camera as v4l2
    import utils
    v4l2.cv2.VideoCapture = FakeCapture
    utils.list_available_devices = fake_devices
    import sys
    if "app" in sys.modules:
        sys.modules["app"].list_available_devices = fake_devices
