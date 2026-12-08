import cv2
import threading
import time

from camera.health import HealthMixin, FRAME_TIMEOUT, STATUS_OK, STATUS_STOPPED


JPEG_QUALITY = 95

# Compressed *video stream* formats. OpenCV's V4L2 backend only converts single-image formats
# (MJPG/JPEG) and raw pixel formats (YUYV, NV12, GREY, ...); it can't decode these, and
# reading fails with e.g. "reshape: total number of matrix elements is not divisible".
UNSUPPORTED_CODECS = {"H264", "H265", "HEVC", "AVC1", "X264", "VP80", "VP90",
                      "MPEG", "MPG1", "MPG2", "MPG4", "M4S2", "H263", "XVID"}

# Consecutive read *errors* (not just "no frame yet") after which the format is considered
# undecodable and the camera stops instead of reconnecting forever
MAX_DECODE_ERRORS = 10


def is_supported_codec(codec):
    return not codec or codec.strip().upper() not in UNSUPPORTED_CODECS


class UnsupportedFormatError(ValueError):
    """The camera delivers frames OpenCV can't decode. A ValueError, so /configure returns 400."""


class V4l2Camera(HealthMixin):
    """
    USB / V4L2 camera read in a background thread.

    Every new frame gets a sequence number. Clients call wait_new_frame() to block until a
    frame newer than the one they already have arrives, so streams only send new frames.
    JPEG encoding happens on demand (only if someone asks) and once per frame, shared by
    all viewers.

    If the camera stops delivering frames (unplugged, driver error), its last frame is
    dropped and the device is reopened with the same settings, with backoff, until it works
    again. See camera/health.py.
    """

    def __init__(self, device="/dev/video0", codec = None, width= None, height = None, fps = None):
        self.thread = None
        self.cap = None
        self.device = device
        self.codec = self.width = self.height = self.fps = None
        self._requested = {}                # settings to reapply on reconnect
        self.frame_raw = None
        self.frame_time = None
        self.frame_seq = 0
        self._jpg_cache = (None, None)      # (seq, jpeg bytes)
        self.running = False
        self.lock = threading.Lock()
        self.new_frame = threading.Condition(self.lock)
        self._encode_lock = threading.Lock()
        self.stop_event = threading.Event()
        self._health_init()
        self.configure(device, codec, width, height, fps)


    # ------------------------------------------------------------------ worker thread
    def update(self):
        decode_errors = 0
        good_since_open = False         # has this open of the device produced a frame?
        while not self.stop_event.is_set():

            if self.cap is None:                            # reconnecting
                try:
                    self._open()
                except Exception as e:
                    if self._fail_and_wait(f"reopen failed: {e}"):
                        return
                    continue
                good_since_open = False

            try:
                ret, frame = self.cap.read()
            except Exception as e:
                decode_errors += 1
                if decode_errors == 1:
                    print(f"[{self._label()}] read error: {e}")
                if not good_since_open and decode_errors >= MAX_DECODE_ERRORS:
                    # data arrives but has never once been decodable since opening: the format
                    # is the problem, and reconnecting would give the same result
                    self._give_up(f"frames can't be decoded ({self.codec}): {e}")
                    return
                # a camera that was working: treat like "no frame" (timeout -> reconnect)
                ret, frame = False, None
            else:
                if ret:
                    decode_errors = 0
                    good_since_open = True

            if not ret:
                with self.lock:
                    timed_out = self._health_timed_out()
                if timed_out:
                    if self._fail_and_wait("no frames received"):
                        return
                    continue
                self.stop_event.wait(0.05)
                continue

            with self.lock:
                self.frame_raw = frame
                self.frame_time = time.time()
                self.frame_seq += 1
                self._health_frame()
                self.new_frame.notify_all()

    def _give_up(self, error):
        """Permanent failure: drop the frame, release the device, stop the worker."""
        with self.lock:
            self._health_fatal(error)
            self.frame_raw = None
            self.frame_time = None
            self._jpg_cache = (None, None)
            self.new_frame.notify_all()
            cap, self.cap = self.cap, None
        if cap is not None:
            cap.release()

    def _fail_and_wait(self, error):
        """Drop the frame, release the device and wait the backoff. Returns True if stopping."""
        with self.lock:
            delay = self._health_failure(error)
            self.frame_raw = None
            self.frame_time = None
            self._jpg_cache = (None, None)
            self.new_frame.notify_all()
            cap, self.cap = self.cap, None
        if cap is not None:
            cap.release()
        return self.stop_event.wait(delay)


    # ------------------------------------------------------------------ config / info
    def get_config(self):
        with self.lock:
            if self.status == STATUS_STOPPED:
                raise RuntimeError("camera is stopped")
            out = {
                "device_id": self.device,
                "codec": self.codec,
                "width": self.width,
                "height": self.height,
                "fps": self.fps
            }
        out["health"] = self.health()
        return out


    STREAM = "image"                    # a V4L2 camera has a single stream

    def stream_names(self):
        """Legacy: the old endpoints ignore ?stream= for V4L2 cameras."""
        return []

    def outputs(self):
        with self.lock:
            return {self.STREAM: {"kind": "color", "dtype": "uint8", "channels": 3,
                                  "width": int(self.width or 0), "height": int(self.height or 0),
                                  "codec": self.codec, "description": "camera image (BGR)"}}

    def sync_groups(self):
        return {}

    def default_stream(self):
        return self.STREAM

    def get_capture(self, streams):
        """Same interface as DepthAICamera.get_capture; the only stream is "image"."""
        unknown = [s for s in streams if s != self.STREAM]
        if unknown:
            return None, f"unknown stream {', '.join(unknown)}"
        frame, captured = self.get_latest()
        if frame is None:
            with self.lock:
                status = self.status
            return None, (f"camera {status}" if status != STATUS_OK else "no current frame")
        with self.lock:
            seq = self.frame_seq
        return {"frames": {self.STREAM: frame}, "data": {}, "timestamps": {self.STREAM: captured},
                "device_timestamps": {self.STREAM: None},
                "synchronized": True, "group": None, "seq": seq}, None

    def get_data(self):
        return {}

    def data_outputs(self):
        return {}

    def output_names(self):
        return [self.STREAM]

    def group_info(self):
        return {}

    def wait_new_group(self, group, last_seq=0, timeout=1.0):
        return None

    def get_group(self, group):
        return None

    def get_calibration(self):
        return None


    # ------------------------------------------------------------------ frames
    def _fresh(self):
        """Caller must hold self.lock."""
        return (self.status == STATUS_OK and self.frame_time is not None
                and time.time() - self.frame_time <= FRAME_TIMEOUT)

    def wait_new_frame(self, last_seq=0, timeout=1.0, stream=None):
        """Block until a frame newer than last_seq exists. Returns its sequence number,
        or None on timeout / when the camera is stopped. `stream` is ignored (single stream).
        Sequence numbers keep increasing across reconnects."""
        with self.lock:
            ready = lambda: (self.stop_event.is_set()
                             or (self.frame_raw is not None and self.frame_seq > last_seq))
            self.new_frame.wait_for(ready, timeout)
            if self.stop_event.is_set() or self.frame_raw is None or self.frame_seq <= last_seq:
                return None
            return self.frame_seq


    def get_jpg_frame(self, stream=None, display_range=None):
        with self.lock:
            if not self._fresh():
                return None
            frame, seq = self.frame_raw, self.frame_seq
            cached_seq, cached_jpg = self._jpg_cache
        if frame is None:
            return None
        if cached_seq == seq:
            return cached_jpg

        # one encode per frame even when several viewers ask at the same moment; encoding
        # happens outside self.lock so the reader thread is never blocked by it
        with self._encode_lock:
            with self.lock:
                cached_seq, cached_jpg = self._jpg_cache
            if cached_seq == seq:
                return cached_jpg
            ok, buffer = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            if not ok:
                return None
            jpg = buffer.tobytes()
            with self.lock:
                self._jpg_cache = (seq, jpg)
        return jpg

    def get_latest(self, stream=None):
        """(frame copy, capture time as Unix seconds), or (None, None) if there is no
        current frame (camera reconnecting or stalled)."""
        with self.lock:
            if self.frame_raw is None or not self._fresh():
                return None, None
            return self.frame_raw.copy(), self.frame_time

    def get_raw_frame(self, stream=None):
        return self.get_latest(stream)[0]


    # ------------------------------------------------------------------ device lifecycle
    def stop(self):
        self.stop_event.set()
        with self.lock:
            self.running = False
            self.new_frame.notify_all()      # wake up any stream waiting for a frame
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                print(f"[{self._label()}] warning: reader thread did not stop within 5 s")
            self.thread = None
        with self.lock:
            cap, self.cap = self.cap, None
            self.status = STATUS_STOPPED
            self.frame_raw = None
            self.frame_time = None
            self._jpg_cache = (None, None)
        if cap is not None:
            cap.release()

        print("Camera stopped and released")

    def _open(self):
        """Open the device with the requested settings. Raises if it can't be opened."""
        cap = cv2.VideoCapture(self.device, cv2.CAP_V4L2)
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"Could not open V4L2 device {self.device}")

        r = self._requested
        if r.get("codec"):
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*r["codec"]))
        if r.get("width"):
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, r["width"])
        if r.get("height"):
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, r["height"])
        if r.get("fps"):
            cap.set(cv2.CAP_PROP_FPS, r["fps"])

        fourcc = int(cap.get(cv2.CAP_PROP_FOURCC))
        with self.lock:
            self.cap = cap
            self.codec = "".join([chr((fourcc>>8*i) & 0xFF) for i in range(4)]) if fourcc else "unknown"
            self.width = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
            self.height = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
            self.fps = cap.get(cv2.CAP_PROP_FPS)
            self._health_opened()

    def _probe_decode(self, attempts=3):
        """Read a few frames now, so an undecodable format fails /configure immediately
        (instead of a camera that silently never produces images). "No frame yet" is fine:
        a slow camera is left to the reader thread."""
        error = None
        for _ in range(attempts):
            try:
                self.cap.read()
                return
            except Exception as e:
                error = e
        raise UnsupportedFormatError(
            f"camera opened, but its {self.codec} frames can't be decoded by OpenCV: {error}")

    def configure(self, device=None, codec = None, width = None, height = None, fps = None):
        """Open the device and start reading. Raises if the first open fails; later failures
        are handled by reconnecting."""

        if self.running or self.thread:
            self.stop()

        if device is not None:
            self.device = device
        if not is_supported_codec(codec):
            with self.lock:
                self.status = STATUS_STOPPED
            raise UnsupportedFormatError(
                f"codec {codec} is a compressed video stream that OpenCV's V4L2 backend can't "
                f"decode; use MJPG or an uncompressed format such as YUYV")
        self._requested = {"codec": codec, "width": width, "height": height, "fps": fps}
        with self.lock:
            self.frame_raw = None
            self.frame_time = None
            self._jpg_cache = (None, None)
        self._health_init()
        self.stop_event.clear()

        try:
            self._open()
            self._probe_decode()
        except Exception:
            with self.lock:
                self.status = STATUS_STOPPED
                cap, self.cap = self.cap, None
            if cap is not None:
                cap.release()
            raise

        print(f"Camera Device:{self.device} Active -> codec:{self.codec}, {self.width}x{self.height} @ {self.fps:.1f} fps")

        self.running =True
        self.thread = threading.Thread(target=self.update, daemon=True)
        self.thread.start()
