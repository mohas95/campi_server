import depthai as dai
import threading
import time
import cv2

from camera.pipelines.allCam import ALL_CAM_PIPELINE
from camera.health import HealthMixin, FRAME_TIMEOUT, STATUS_OK, STATUS_STOPPED


JPEG_QUALITY = 95
STOP_JOIN_TIMEOUT = 20.0    # opening an OAK can take a while; wait for the worker to notice stop


class DepthAICamera(HealthMixin):
    """
    DepthAI (OAK) camera running one pipeline, read in a background thread.

    A pipeline can output several image streams. Each stream has its own sequence number,
    so wait_new_frame() lets a client block until that stream has a newer frame.
    JPEG encoding happens on demand, once per frame per stream, shared by all viewers.

    If the device crashes or stops sending frames, the camera drops its last frames (so they
    are never served as current) and reopens the same device with the same pipeline, with
    backoff, until it works again. See camera/health.py.
    """

    def __init__(self, device_id=None, pipeline_builder = ALL_CAM_PIPELINE):

        self.device_id = device_id
        self.device_info = None
        self.device = None
        self.pipeline_builder = None
        self.pipeline = None
        self.queues = {}
        self.latest_frames ={}
        self.latest_data = {}
        self.frame_seq = {}                 # stream name -> sequence number of latest frame
        self.frame_time = {}                # stream name -> time.time() the frame arrived
        self._jpg_cache = {}                # stream name -> (seq, jpeg bytes)
        self._device_details = {}           # read once per open, so get_config never touches a dead device

        self.thread = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.new_frame = threading.Condition(self.lock)
        self._encode_lock = threading.Lock()
        self._hw_lock = threading.Lock()    # open/close of the device never overlap
        self._health_init()

        self.configure(device_id, pipeline_builder)


    # ------------------------------------------------------------------ config / info
    def get_config(self):
        with self.lock:
            if self.status == STATUS_STOPPED:
                raise RuntimeError("camera is stopped")
            out = {"device_id":self.device_id,
                   **self._device_details,
                   "pipeline":self.pipeline_builder.name,
                   "output_streams": self._stream_names_locked(),
                   }
        out["health"] = self.health()
        return out


    def stream_names(self):
        """Image streams the pipeline outputs (known even while reconnecting)."""
        with self.lock:
            return self._stream_names_locked()

    def _stream_names_locked(self):
        if self.pipeline_builder is None or not self._stream_list:
            return []
        return list(self._stream_list)


    # ------------------------------------------------------------------ device lifecycle
    def configure(self,device_id=None, pipeline_builder=None):
        """Open the device and start reading. Raises if the first open fails (nothing is left
        running in that case); later failures are handled by reconnecting."""

        self.stop()

        self.device_id = device_id
        self.device_info = dai.DeviceInfo(device_id) if device_id else None
        self.pipeline_builder = pipeline_builder or ALL_CAM_PIPELINE
        self._stream_list = []

        with self.lock:
            self.latest_frames = {}
            self.latest_data = {}
            self.frame_seq = {}
            self.frame_time = {}
            self._jpg_cache = {}
        self._health_init()
        self.stop_event.clear()

        try:
            self._open()
        except Exception:
            # don't leave the device open (and unusable by anyone) if the pipeline fails
            self.stop()
            raise

        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _open(self):
        with self._hw_lock:
            self.device = dai.Device(self.device_info) if self.device_info else dai.Device()
            try:
                self.pipeline = dai.Pipeline(self.device)
                self.queues = self.pipeline_builder.build(self.pipeline, self.device)
                self.pipeline.start()
                details = self._read_device_details()
                meta = self.pipeline_builder.get_output_meta(self.queues) or {}
            except Exception:
                self._close_locked()
                raise
        with self.lock:
            self._device_details = details
            self._stream_list = list(meta.get("img_streams", []))
            self._health_opened()

    def _read_device_details(self):
        try:
            cam_modules = self.device.getConnectedCameras()
            eeprom = self.device.readCalibration2().getEepromData()
            return {"device": eeprom.productName or "depthai_device",
                    "board": eeprom.boardName,
                    "num_cam_modules": len(cam_modules),
                    "cam_modules": [str(cam) for cam in cam_modules]}
        except Exception as e:
            print(f"[{self._label()}] could not read device details: {e}")
            return {"device": "depthai_device"}

    def _close(self):
        with self._hw_lock:
            self._close_locked()

    def _close_locked(self):
        if self.pipeline:
            try:
                self.pipeline.stop()
            except Exception as e:
                print(f"[{self._label()}] pipeline stop: {e}")
            self.pipeline = None

        if self.device:
            try:
                # depthai's watchdog may already have closed a lost device; don't close twice
                is_closed = getattr(self.device, "isClosed", None)
                if not (is_closed and is_closed()):
                    self.device.close()
            except Exception as e:
                print(f"[{self._label()}] device close: {e}")
            self.device = None
        self.queues = {}


    # ------------------------------------------------------------------ worker thread
    def _run(self):
        """Read frames; on error or silence, drop the frames, close, wait, reopen. Repeat."""
        while not self.stop_event.is_set():

            if self.device is None:                         # reconnecting
                try:
                    self._open()
                except Exception as e:
                    if self._fail_and_wait(f"reopen failed: {e}"):
                        return
                    continue
                if self.stop_event.is_set():                 # stopped while we were opening
                    self._close()
                    return

            try:
                out = self.pipeline_builder.transform(self.queues)
            except Exception as e:
                if self._fail_and_wait(f"pipeline error: {e}"):
                    return
                continue

            frames = (out or {}).get("img_out", {})
            with self.lock:
                if frames:
                    now = time.time()
                    self.latest_frames.update(frames)
                    self.latest_data.update(out.get("data", {}))
                    for name in frames:
                        self.frame_seq[name] = self.frame_seq.get(name, 0) + 1
                        self.frame_time[name] = now
                    self._health_frame()
                    self.new_frame.notify_all()
                timed_out = not frames and self._health_timed_out()

            if timed_out:
                if self._fail_and_wait("no frames received"):
                    return
                continue

            self.stop_event.wait(0.001)

    def _fail_and_wait(self, error):
        """Drop frames, close the device and wait the backoff. Returns True if stopping."""
        with self.lock:
            delay = self._health_failure(error)
            self.latest_frames = {}
            self.frame_time = {}
            self._jpg_cache = {}
            self.new_frame.notify_all()          # waiting streams re-check (and see the status)
        self._close()
        return self.stop_event.wait(delay)


    # ------------------------------------------------------------------ frames
    def _resolve_stream(self, stream):
        """Caller must hold self.lock. None = the first stream that has produced a frame."""
        if stream is None:
            return next(iter(self.latest_frames), None)
        return stream

    def _fresh(self, name):
        """Caller must hold self.lock. A frame is served only if the camera is healthy and the
        frame is recent (a single stream can stall while the others keep running)."""
        t = self.frame_time.get(name)
        return self.status == STATUS_OK and t is not None and time.time() - t <= FRAME_TIMEOUT


    def wait_new_frame(self, last_seq=0, timeout=1.0, stream=None):
        """Block until `stream` has a frame newer than last_seq. Returns its sequence number,
        or None on timeout / when the camera is stopped. Sequence numbers keep increasing
        across reconnects."""
        with self.lock:
            def ready():
                if self.stop_event.is_set():
                    return True
                name = self._resolve_stream(stream)
                return name is not None and self.frame_seq.get(name, 0) > last_seq and name in self.latest_frames

            self.new_frame.wait_for(ready, timeout)
            if self.stop_event.is_set():
                return None
            name = self._resolve_stream(stream)
            if name not in self.latest_frames:
                return None
            seq = self.frame_seq.get(name, 0)
            return seq if seq > last_seq else None


    def get_jpg_frame(self, stream=None):
        with self.lock:
            name = self._resolve_stream(stream)
            if not self._fresh(name):
                return None
            frame = self.latest_frames.get(name)
            seq = self.frame_seq.get(name, 0)
            cached_seq, cached_jpg = self._jpg_cache.get(name, (None, None))

        if frame is None:
            return None
        if cached_seq == seq:
            return cached_jpg

        # one encode per frame even when several viewers ask at the same moment; encoding
        # happens outside self.lock so the reader thread is never blocked by it
        with self._encode_lock:
            with self.lock:
                cached_seq, cached_jpg = self._jpg_cache.get(name, (None, None))
            if cached_seq == seq:
                return cached_jpg
            ok, buffer = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            if not ok:
                return None
            jpg = buffer.tobytes()
            with self.lock:
                self._jpg_cache[name] = (seq, jpg)
        return jpg

    def get_latest(self, stream=None):
        """(frame copy, capture time as Unix seconds), or (None, None) if there is no
        current frame (camera reconnecting, or this stream has stalled)."""
        with self.lock:
            name = self._resolve_stream(stream)
            frame = self.latest_frames.get(name)
            if frame is None or not self._fresh(name):
                return None, None
            return frame.copy(), self.frame_time[name]

    def get_raw_frame(self,stream=None):
        return self.get_latest(stream)[0]


    # ------------------------------------------------------------------ shutdown
    def stop(self):
        self.stop_event.set()
        with self.lock:
            self.new_frame.notify_all()     # wake up any stream waiting for a frame

        if self.thread:
            self.thread.join(timeout=STOP_JOIN_TIMEOUT)
            if self.thread.is_alive():
                print(f"[{self._label()}] warning: worker thread did not stop within {STOP_JOIN_TIMEOUT:.0f} s")
            self.thread = None

        self._close()

        self.device_id = None
        with self.lock:
            self.status = STATUS_STOPPED
            self.latest_frames = {}
            self.frame_seq = {}
            self.frame_time = {}
            self._jpg_cache = {}



if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        sys.exit("usage: python -m camera.depthai_camera <device_id>")

    oakd = DepthAICamera(sys.argv[1])
    print(oakd.get_config())

    seq = 0
    while True:
        new_seq = oakd.wait_new_frame(seq, timeout=1.0)
        if new_seq is not None:
            seq = new_seq
            frame = oakd.get_raw_frame()
            if frame is not None:
                cv2.imshow("frame", frame)

        if cv2.waitKey(1) == ord("q"):
            break

    oakd.stop()
