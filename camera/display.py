"""Convert any stream frame into an 8-bit image for JPEG / MJPEG display.

Only used for viewing (`format=jpg`, `/video`). Raw, PNG and NPY outputs always carry the
real values (e.g. uint16 millimetres for depth).
"""

import cv2
import numpy as np


def colorize(values, lo, hi):
    """Map values in [lo, hi] onto the JET colour map; 0 (no measurement) becomes black.
    A fixed range means a given colour always means the same distance (no flicker)."""
    v = values.astype(np.float32)
    scaled = np.clip((v - lo) / max(hi - lo, 1e-6), 0, 1)
    # near = red, far = blue
    idx = (255 - scaled * 255).astype(np.uint8)
    out = cv2.applyColorMap(idx, cv2.COLORMAP_JET)
    out[values == 0] = 0
    return out


def to_display(frame, meta=None):
    """BGR uint8 (or grey uint8) image suitable for cv2.imencode('.jpg')."""
    meta = meta or {}
    if frame is None:
        return None
    if frame.dtype == np.uint8:
        return frame
    if frame.ndim == 2 or (frame.ndim == 3 and frame.shape[2] == 1):
        values = frame.reshape(frame.shape[:2])
        rng = meta.get("range")
        if rng:
            lo, hi = float(rng[0]), float(rng[1])
        else:
            valid = values[values > 0]
            if valid.size == 0:
                return np.zeros(values.shape + (3,), np.uint8)
            lo, hi = np.percentile(valid, [2, 98])
        return colorize(values, lo, hi)
    # other multi-channel types: scale to 8 bits
    return cv2.convertScaleAbs(frame, alpha=255.0 / max(float(frame.max()), 1.0))
