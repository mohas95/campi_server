"""Helpers for pipelines: fit requested output sizes to what each camera sensor can produce.

A size that one sensor supports can be impossible for another on the same device (e.g. an
OAK-D Pro's colour camera does 1920x1080, its 1280x800 stereo cameras don't), and depthai
then refuses to start the whole pipeline ("No available sensor config available for
requested output configurations").
"""


def sensor_max_size(device, socket):
    """(width, height) of the sensor on `socket`, or None if the device can't tell."""
    try:
        for feature in device.getConnectedCameraFeatures():
            if feature.socket == socket:
                return int(feature.width), int(feature.height)
    except Exception as e:
        print(f"[pipeline] could not read camera features: {e}")
    return None


def fit_size(requested, max_size, align=16):
    """Scale `requested` (w, h) down to fit within `max_size`, keeping its aspect ratio.
    Width is rounded down to a multiple of `align` (stereo/ISP friendly), height to even."""
    w, h = int(requested[0]), int(requested[1])
    if not max_size:
        return w, h
    mw, mh = max_size
    if w <= mw and h <= mh:
        return w, h
    scale = min(mw / w, mh / h)
    nw = max(align, int(w * scale) // align * align)
    nh = max(2, int(h * scale) // 2 * 2)
    return nw, nh


def fit_to_sensor(device, socket, requested, label=""):
    """Requested size, scaled down if the sensor can't produce it (logged)."""
    size = fit_size(requested, sensor_max_size(device, socket))
    if tuple(size) != tuple(int(x) for x in requested):
        print(f"[pipeline] {label or socket}: {requested[0]}x{requested[1]} is larger than the sensor; "
              f"using {size[0]}x{size[1]}")
    return size
