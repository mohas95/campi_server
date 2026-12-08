import depthai as dai
import threading
import time
from collections import deque
import cv2

from camera.pipelines.allCam import ALL_CAM_PIPELINE
from camera.health import HealthMixin, FRAME_TIMEOUT, STATUS_OK, STATUS_STOPPED
from camera.display import to_display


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

    def __init__(self, device_id=None, pipeline_builder = ALL_CAM_PIPELINE, params=None, profile=None):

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
        self.frame_device_ts = {}           # stream name -> device timestamp (s), if the pipeline gives one
        self.latest_groups = {}             # sync group -> {"seq", "time", "frames", "data", "device_timestamps"}
        self.group_seq = {}                 # sync group -> number of matched sets so far
        self._group_times = {}              # sync group -> recent set times (for the rate)
        self._group_jpg_cache = {}          # (group, stream) -> (group seq, jpeg bytes)
        self._data_outputs = {}             # data name -> metadata
        self.data_time = {}                 # data name -> time.time() it arrived
        self._device_details = {}           # read once per open, so get_config never touches a dead device
        self._outputs = {}                  # stream -> metadata, from the pipeline definition
        self._calibration = None            # dai.CalibrationHandler, read once per open
        self._stream_list = []
        self.params = {}                    # effective pipeline parameters (API form)
        self.profile = None

        self.thread = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.new_frame = threading.Condition(self.lock)
        self._encode_lock = threading.Lock()
        self._hw_lock = threading.Lock()    # open/close of the device never overlap
        self._health_init()

        self.configure(device_id, pipeline_builder, params, profile)


    # ------------------------------------------------------------------ config / info
    def get_config(self):
        with self.lock:
            if self.status == STATUS_STOPPED:
                raise RuntimeError("camera is stopped")
            out = {"device_id":self.device_id,
                   **self._device_details,
                   "pipeline":self.pipeline_builder.name,
                   "output_streams": self._stream_names_locked(),
                   "params": dict(self.params),
                   "profile": self.pipeline_builder.matching_profile(self.params),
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

    def outputs(self):
        """{stream: metadata} as declared by the pipeline."""
        with self.lock:
            return {name: dict(meta) for name, meta in self._outputs.items()}

    def sync_groups(self):
        if self.pipeline_builder is None:
            return {}
        return {g: list(m) for g, m in (self.pipeline_builder.sync_groups or {}).items()}

    def default_stream(self):
        names = self.stream_names()
        return names[0] if names else None

    def update_live_params(self, values):
        """Apply parameters marked "live" (display/metadata only) without restarting the
        pipeline. `values` must already be validated (resolve_params)."""
        live = self.pipeline_builder.live_params()
        unexpected = [k for k in values if k not in live]
        if unexpected:
            raise ValueError(f"not live parameters: {', '.join(unexpected)}")
        with self.lock:
            self.params.update(values)
            if self.queues:
                self._outputs = self.pipeline_builder.get_outputs(self.queues, self.params)
            self._jpg_cache = {}                # previews must use the new display settings


    # ------------------------------------------------------------------ device lifecycle
    def configure(self,device_id=None, pipeline_builder=None, params=None, profile=None):
        """Open the device and start reading. Raises ValueError for invalid parameters and
        other exceptions if the first open fails (nothing is left running in either case);
        later failures are handled by reconnecting."""

        builder = pipeline_builder or ALL_CAM_PIPELINE
        resolved, used_profile = builder.resolve_params(params, profile)   # validate first

        self.stop()

        self.device_id = device_id
        self.device_info = dai.DeviceInfo(device_id) if device_id else None
        self.pipeline_builder = builder
        self.params, self.profile = resolved, used_profile
        self._stream_list = []

        with self.lock:
            self.latest_frames = {}
            self.latest_data = {}
            self.frame_seq = {}
            self.frame_time = {}
            self._jpg_cache = {}
            self.frame_device_ts = {}
            self.latest_groups = {}
            self.data_time = {}
            self.group_seq = {}
            self._group_times = {}
            self._group_jpg_cache = {}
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
                self.queues = self.pipeline_builder.build(self.pipeline, self.device, self.params)
                self.pipeline.start()
                details = self._read_device_details()
                outputs = self.pipeline_builder.get_outputs(self.queues, self.params)
                data_outputs = self.pipeline_builder.get_data_outputs(self.queues, self.params)
                try:
                    calibration = self.device.readCalibration()
                except Exception as e:
                    print(f"[{self._label()}] could not read calibration: {e}")
                    calibration = None
            except Exception:
                self._close_locked()
                raise
        with self.lock:
            self._device_details = details
            self._outputs = outputs
            self._data_outputs = data_outputs
            self._stream_list = list(outputs)
            self._calibration = calibration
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
            data = (out or {}).get("data", {})
            with self.lock:
                now = time.time()
                if data:
                    self.latest_data.update(data)
                    for name in data:
                        self.data_time[name] = now
                device_ts = (out or {}).get("timestamps", {}) or {}
                if frames:
                    self.latest_frames.update(frames)
                    for name in frames:
                        self.frame_seq[name] = self.frame_seq.get(name, 0) + 1
                        self.frame_time[name] = now
                        if name in device_ts:
                            self.frame_device_ts[name] = device_ts[name]
                if frames or data:
                    # members of a sync group (images and/or data) that arrived in this same
                    # call form one matched set
                    for group, members in (self.pipeline_builder.sync_groups or {}).items():
                        if members and all(m in frames or m in data for m in members):
                            seq = self.group_seq.get(group, 0) + 1
                            self.group_seq[group] = seq
                            self._group_times.setdefault(group, deque(maxlen=20)).append(now)
                            self.latest_groups[group] = {
                                "seq": seq, "time": now,
                                "frames": {m: frames[m] for m in members if m in frames},
                                "data": {m: data[m] for m in members if m in data and m not in frames},
                                "device_timestamps": {m: device_ts.get(m) for m in members if m in frames}}
                if frames:
                    self._health_frame()
                if frames or data:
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
            self.latest_groups = {}
            self.latest_data = {}
            self.data_time = {}
            self._group_jpg_cache = {}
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


    def get_jpg_frame(self, stream=None, display_range=None):
        """JPEG of the latest frame. display_range overrides the stream's colour range for
        depth-like streams: [min, max], or "auto" (fit each frame). Overrides aren't cached."""
        with self.lock:
            name = self._resolve_stream(stream)
            if not self._fresh(name):
                return None
            frame = self.latest_frames.get(name)
            seq = self.frame_seq.get(name, 0)
            cached_seq, cached_jpg = self._jpg_cache.get(name, (None, None))
            meta = dict(self._outputs.get(name, {}))

        if frame is None:
            return None
        if display_range is not None:
            meta["range"] = None if display_range == "auto" else list(display_range)
            ok, buffer = cv2.imencode('.jpg', to_display(frame, meta), [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            return buffer.tobytes() if ok else None
        if cached_seq == seq:
            return cached_jpg

        # one encode per frame even when several viewers ask at the same moment; encoding
        # happens outside self.lock so the reader thread is never blocked by it
        with self._encode_lock:
            with self.lock:
                cached_seq, cached_jpg = self._jpg_cache.get(name, (None, None))
            if cached_seq == seq:
                return cached_jpg
            meta = self._outputs.get(name, {})
            ok, buffer = cv2.imencode('.jpg', to_display(frame, meta), [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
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

    def get_capture(self, streams):
        """
        One capture of several outputs (image streams and/or data names). If all requested
        outputs belong to one sync group, they come from the same moment (synchronized=True).
        Otherwise each image stream's latest frame and each data name's latest value is used
        (synchronized=False). Returns (capture, None) or (None, reason).
        capture = {"frames": {stream: array}, "data": {name: value}, "timestamps": {...},
                   "device_timestamps": {...}, "synchronized": bool, "group": name|None, "seq": n}
        """
        with self.lock:
            if self.status != STATUS_OK:
                return None, f"camera {self.status}"
            images = [s for s in streams if s in self._outputs]
            data_names = [s for s in streams if s not in self._outputs]
            now = time.time()
            for group, members in (self.pipeline_builder.sync_groups or {}).items():
                g = self.latest_groups.get(group)
                if set(streams) <= set(members) and g and now - g["time"] <= FRAME_TIMEOUT:
                    return {"frames": {s: g["frames"][s].copy() for s in images},
                            "data": {s: g["data"].get(s) for s in data_names},
                            "timestamps": {s: g["time"] for s in streams},
                            "device_timestamps": {s: g["device_timestamps"].get(s) for s in images},
                            "synchronized": True, "group": group, "seq": g["seq"]}, None

            missing = [s for s in images if s not in self.latest_frames or not self._fresh(s)]
            missing += [s for s in data_names if s not in self.latest_data]
            if missing:
                return None, f"no current value for {', '.join(missing)}"
            return {"frames": {s: self.latest_frames[s].copy() for s in images},
                    "data": {s: self.latest_data[s] for s in data_names},
                    "timestamps": {**{s: self.frame_time[s] for s in images},
                                   **{s: self.data_time.get(s) for s in data_names}},
                    "device_timestamps": {s: self.frame_device_ts.get(s) for s in images},
                    "synchronized": len(streams) == 1, "group": None,
                    "seq": max([self.frame_seq.get(s, 0) for s in images] or [0])}, None

    # ------------------------------------------------------------------ sync groups (live)
    def data_outputs(self):
        with self.lock:
            return {name: dict(meta) for name, meta in self._data_outputs.items()}

    def output_names(self):
        """Every name /capture and groups accept: image streams and data outputs."""
        with self.lock:
            return list(self._outputs) + [n for n in self._data_outputs if n not in self._outputs]

    def group_info(self):
        """{group: {"members", "images", "data", "rate_hz", "seq"}}"""
        groups = self.sync_groups()
        with self.lock:
            info = {}
            for group, members in groups.items():
                times = list(self._group_times.get(group, ()))
                rate = (len(times) - 1) / (times[-1] - times[0]) if len(times) > 1 and times[-1] > times[0] else None
                info[group] = {"members": members,
                               "images": [m for m in members if m in self._outputs],
                               "data": [m for m in members if m not in self._outputs],
                               "rate_hz": round(rate, 2) if rate else None,
                               "seq": self.group_seq.get(group, 0)}
            return info

    def wait_new_group(self, group, last_seq=0, timeout=1.0):
        """Block until `group` has a matched set newer than last_seq. Returns its sequence
        number, or None on timeout / when the camera is stopped or failed."""
        with self.lock:
            ready = lambda: (self.stop_event.is_set() or
                             (group in self.latest_groups and self.latest_groups[group]["seq"] > last_seq))
            self.new_frame.wait_for(ready, timeout)
            g = self.latest_groups.get(group)
            if self.stop_event.is_set() or g is None or g["seq"] <= last_seq:
                return None
            return g["seq"]

    def get_group(self, group):
        """Latest matched set of `group` (frames are shared, not copied: don't modify them)."""
        with self.lock:
            g = self.latest_groups.get(group)
            if g is None or self.status != STATUS_OK:
                return None
            return {"seq": g["seq"], "time": g["time"], "frames": dict(g["frames"]),
                    "data": dict(g["data"]), "device_timestamps": dict(g["device_timestamps"])}

    def get_group_jpg(self, group, stream, seq, frame, display_range=None):
        """JPEG of one image of a matched set, encoded once per set for all viewers."""
        with self.lock:
            meta = dict(self._outputs.get(stream, {}))
        if display_range is not None:
            meta["range"] = None if display_range == "auto" else list(display_range)
            ok, buf = cv2.imencode('.jpg', to_display(frame, meta), [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            return buf.tobytes() if ok else None
        key = (group, stream)
        with self._encode_lock:
            with self.lock:
                cached_seq, cached = self._group_jpg_cache.get(key, (None, None))
            if cached_seq == seq:
                return cached
            ok, buf = cv2.imencode('.jpg', to_display(frame, meta), [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY])
            if not ok:
                return None
            jpg = buf.tobytes()
            with self.lock:
                self._group_jpg_cache[key] = (seq, jpg)
            return jpg

    def get_data(self):
        """Latest non-image outputs: {name: {"value": ..., "time": unix seconds}}."""
        with self.lock:
            if self.status != STATUS_OK:
                return {}
            return {name: {"value": value, "time": self.data_time.get(name)}
                    for name, value in self.latest_data.items()}

    def get_calibration(self):
        """Lens calibration for each stream that names a camera socket, at the stream's
        resolution. None if the device has no calibration."""
        with self.lock:
            calib = self._calibration
            outputs = {n: dict(m) for n, m in self._outputs.items()}
            shapes = {n: f.shape[:2] for n, f in self.latest_frames.items()}
        if calib is None:
            return None

        result = {"device_id": self.device_id, "streams": {}}
        try:
            result["stereo_baseline_cm"] = float(calib.getBaselineDistance())
        except Exception:
            pass
        for name, meta in outputs.items():
            socket_name = meta.get("calibration")
            if not socket_name:
                continue
            h, w = shapes.get(name, (meta.get("height"), meta.get("width")))
            if not w or not h:
                continue
            try:
                socket = getattr(dai.CameraBoardSocket, socket_name)
                K = [list(map(float, row)) for row in calib.getCameraIntrinsics(socket, int(w), int(h))]
                dist = [float(x) for x in calib.getDistortionCoefficients(socket)]
            except Exception as e:
                result["streams"][name] = {"error": f"no calibration for {socket_name}: {e}"}
                continue
            result["streams"][name] = {
                "socket": socket_name, "width": int(w), "height": int(h),
                "intrinsics": K, "fx": K[0][0], "fy": K[1][1], "cx": K[0][2], "cy": K[1][2],
                "distortion": dist,
                # undistorted outputs no longer need the distortion coefficients
                "distortion_applies": not meta.get("undistorted", False),
            }
        return result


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
            self.latest_groups = {}
            self.latest_data = {}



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
