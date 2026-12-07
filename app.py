import camera    # must come first: turns off depthai's own reconnect before depthai is imported

import cv2
import numpy as np
import os, json, time,threading, gc, io, zipfile
from flask import Flask, Response, render_template,jsonify, request, flash, redirect, url_for
import subprocess
import depthai as dai

from utils import list_available_devices, load_config_file, save_camera_config, initialize_cameras, validate_camera_config, get_pipelineinfo, check_configuration

from camera.v4l2_camera import V4l2Camera, is_supported_codec
from camera.display import to_display
from camera.depthai_camera import DepthAICamera
from camera.pipelines import AVAILABLE_PIPELINES
import atexit, signal, sys

CONFIG_DIR = "config"
os.makedirs(CONFIG_DIR, exist_ok=True)
CAMERA_CONFIG_PATH = os.path.join(CONFIG_DIR, "last_camera_config.json")

app = Flask(__name__)
app.config["JSONIFY_PRETTYPRINT_REGULAR"] = True
app.secret_key = "supersecretkey" 

camera_lock = threading.Lock()      # guards selected_camera / ACTIVE_DEPTHAI_STREAMS (held briefly)
configure_lock = threading.Lock()   # held for a whole reconfigure, so two can't overlap

STREAM_WAIT_TIMEOUT = 1.0           # seconds a stream waits for a new frame before re-checking
STREAM_MAX_IDLE = 10.0              # end a stream after this long without frames (frees the thread)


def _make_placeholder_jpg(text="camera reconnecting...", size=(640, 360)):
    img = np.full((size[1], size[0], 3), 30, np.uint8)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 1.0, 2)
    cv2.putText(img, text, ((size[0] - tw) // 2, (size[1] + th) // 2),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (200, 200, 200), 2, cv2.LINE_AA)
    return cv2.imencode(".jpg", img)[1].tobytes()

RECONNECTING_JPG = _make_placeholder_jpg()

last_camera_config = load_config_file(CAMERA_CONFIG_PATH)

ACTIVE_DEPTHAI_STREAMS = {}
selected_camera = None

# --------------------------------------------------------------------------- startup
# The saved camera is restored in the background. If its device isn't there yet (unplugged,
# still booting after a power cut, or the server restarted after a crash), it keeps checking,
# so an unattended rig recovers by itself. A manual /configure cancels the wait.
RESTORE_RETRY_START = 2.0
RESTORE_RETRY_MAX = 30.0
restore_cancelled = threading.Event()
restore_state = {"pending": False, "device_id": None, "message": None}


def _restore_saved_camera(config):
    global selected_camera, ACTIVE_DEPTHAI_STREAMS
    dev_id = config.get("device_id")
    delay = RESTORE_RETRY_START
    announced = False

    while not restore_cancelled.is_set():
        if configure_lock.acquire(blocking=False):
            try:
                if restore_cancelled.is_set():
                    return
                available = list_available_devices()
                if dev_id not in available:
                    restore_state["message"] = f"waiting for saved camera {dev_id} to appear"
                    if not announced:
                        print(f"Saved camera {dev_id} not found - will keep checking (up to every "
                              f"{RESTORE_RETRY_MAX:.0f} s) until it appears or a camera is configured")
                        announced = True
                elif config.get("type") == "v4l2" and not is_supported_codec(config.get("codec")):
                    print(f"Saved camera uses codec {config.get('codec')}, which OpenCV can't decode; configure manually.")
                    restore_state.update(pending=False, message=f"saved codec {config.get('codec')} is not supported; configure manually")
                    return
                elif not validate_camera_config(config, available):
                    print(f"Saved camera configuration doesn't match device {dev_id}; configure manually.")
                    restore_state.update(pending=False, message="saved configuration is invalid; configure manually")
                    return
                else:
                    try:
                        cam, streams = initialize_cameras(config)
                    except ValueError as e:
                        print(f"Saved camera configuration is invalid ({e}); configure manually.")
                        restore_state.update(pending=False, message=f"saved configuration is invalid: {e}")
                        return
                    except Exception as e:
                        restore_state["message"] = f"could not start saved camera {dev_id}: {e}"
                        print(f"Could not start saved camera {dev_id}: {e} - retrying in {delay:g} s")
                    else:
                        with camera_lock:
                            selected_camera = cam
                            ACTIVE_DEPTHAI_STREAMS.update(streams)
                        global active_config
                        active_config = dict(config)
                        restore_state.update(pending=False, message=None)
                        print(f"Saved camera configuration loaded ({dev_id})")
                        return
            finally:
                configure_lock.release()

        restore_cancelled.wait(delay)
        delay = min(RESTORE_RETRY_MAX, delay * 2)


if last_camera_config.get("device_id") and last_camera_config.get("type") in ("v4l2", "depthai"):
    restore_state.update(pending=True, device_id=last_camera_config["device_id"],
                         message="restoring saved camera")
    threading.Thread(target=_restore_saved_camera, args=(last_camera_config,), daemon=True).start()
else:
    print("No saved camera configuration. Configure from the UI.")


def no_camera_response():
    if restore_state["pending"]:
        return jsonify({"error": restore_state["message"] or "restoring saved camera",
                        "restoring": True}), 503
    return jsonify({"error": "No camera is initialized"}), 503

@atexit.register
def cleanup():
    with camera_lock:
        if selected_camera:
            selected_camera.stop()

def handle_sigterm(signum, frame):
    with camera_lock:
        if selected_camera:
            selected_camera.stop()
    sys.exit(0)

signal.signal(signal.SIGTERM, handle_sigterm)

def resolve_stream(cam, stream, active_streams):
    """None or "default" means: the stream selected in /configure (DepthAI) or the camera's
    only stream (V4L2). Other names are returned unchanged."""
    if isinstance(cam, DepthAICamera):
        if stream in (None, "default"):
            return active_streams.get(cam.device_id, {}).get("selected_stream") or cam.default_stream()
        return stream
    if stream == "default" and cam is not None:
        return cam.default_stream()
    return stream


def parse_display_range(value):
    """?range=min,max or ?range=auto -> [min, max] / "auto" / None. Raises ValueError."""
    if value is None or value == "":
        return None
    if value.lower() == "auto":
        return "auto"
    lo, hi = (float(x) for x in value.split(","))
    if hi <= lo:
        raise ValueError("range max must be greater than min")
    return [lo, hi]


def generate_frames(stream = None, display_range=None):
    """
    MJPEG generator. Waits for each *new* frame instead of re-sending the latest one in a
    tight loop, so each viewer gets at most the camera's frame rate and idle CPU stays low.
    Ends when the camera is reconfigured or stopped (the web page reconnects after /configure).
    """
    with camera_lock:
        cam = selected_camera
        current_stream = resolve_stream(cam, stream, ACTIVE_DEPTHAI_STREAMS)
    if cam is None:
        return

    last_seq = 0
    last_frame_time = time.monotonic()
    try:
        while True:
            with camera_lock:
                if selected_camera is not cam:      # camera was reconfigured or stopped
                    return

            seq = cam.wait_new_frame(last_seq, timeout=STREAM_WAIT_TIMEOUT, stream=current_stream)
            if seq is None:
                status = cam.health()["status"]
                if status == "error":
                    return                              # permanent failure: nothing will come
                if status != "ok":
                    # camera is reconnecting: keep the stream open with a placeholder frame
                    # (once per timeout). Sending something also detects viewers that left.
                    # Real frames resume by themselves when the camera is back.
                    last_frame_time = time.monotonic()
                    yield(b'--frame\r\n'
                          b'Content-Type: image/jpeg\r\n\r\n' + RECONNECTING_JPG + b'\r\n')
                    continue
                # healthy camera but no frames on this stream: a disconnected viewer can only be
                # noticed when we send something, so give up instead of holding a thread forever
                if time.monotonic() - last_frame_time > STREAM_MAX_IDLE:
                    print("video stream: no frames for "
                          f"{STREAM_MAX_IDLE:.0f} s, closing stream")
                    return
                continue                            # timed out or stopping: re-check above
            last_seq = seq
            last_frame_time = time.monotonic()

            frame = cam.get_jpg_frame(stream=current_stream, display_range=display_range)
            if frame is None:
                continue

            yield(b'--frame\r\n'
                b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')

    except GeneratorExit:
        return
    except Exception as e:
        print(f"video stream error: {e}")
        return


def get_current_raw_frame(stream):
    """Returns (frame, capture_time, error_response). Either the frame or the error is None.
    Only current frames are returned: never the last frame of a camera that has failed."""
    with camera_lock:
        cam = selected_camera
        stream = resolve_stream(cam, stream, ACTIVE_DEPTHAI_STREAMS)

    if cam is None:
        return None, None, no_camera_response()

    frame, captured = cam.get_latest(stream=stream)
    if frame is None:
        health = cam.health()
        if health["status"] != "ok":
            msg = f"camera {health['status']}"
            if health["last_error"]:
                msg += f" (last error: {health['last_error']})"
        else:
            msg = "no current frame available"
        return None, None, (jsonify({"error": msg, "health": health}), 503)
    return frame, captured, None


def frame_headers(resp, captured):
    resp.headers["X-Timestamp"] = f"{captured:.6f}"     # capture time, Unix seconds
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route('/')
def index():
    return render_template("index.html")

@app.route('/video_feed')
def video_feed():

    stream = request.args.get("stream")
    try:
        display_range = parse_display_range(request.args.get("range"))
    except ValueError as e:
        return jsonify({"error": f"invalid range: {e}"}), 400

    with camera_lock:
        cam = selected_camera
    if isinstance(cam, DepthAICamera) and stream not in (None, "default") and stream not in cam.outputs():
        return jsonify({"error": f"unknown stream '{stream}'",
                        "available_streams": list(cam.outputs())}), 404
    if cam:
        return Response(generate_frames(stream, display_range),
                        mimetype='multipart/x-mixed-replace; boundary=frame',
                        headers={
                            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                            "Pragma": "no-cache"})
    else:
        return no_camera_response()

@app.route("/lossless_frame")
def lossless_frame():
    try:
        frame, captured, error = get_current_raw_frame(request.args.get("stream"))
        if error:
            return error

        ret, buf = cv2.imencode(".png", frame)

        if not ret:
            return jsonify({"error": "encoding failed"}), 500

        return frame_headers(Response(buf.tobytes(), mimetype="image/png"), captured)
    except Exception as e:
        print(e)
        return jsonify({"error":str(e)}), 500


@app.route("/raw_frame")
def raw_frame():
    try:
        frame, captured, error = get_current_raw_frame(request.args.get("stream"))
        if error:
            return error

        resp = frame_headers(Response(frame.tobytes(), mimetype="application/octet-stream"), captured)
        resp.headers["X-Height"] = str(frame.shape[0])
        resp.headers["X-Width"] = str(frame.shape[1])
        resp.headers["X-Channels"] = str(frame.shape[2] if frame.ndim == 3 else 1)
        resp.headers["X-Dtype"] = str(frame.dtype)

        return resp
    except Exception as e:
        print(e)
        return jsonify({"error":str(e)}), 500



# =========================================================================== data API
# General endpoints: they describe the shape of the data, not a use case. A use case is a
# pipeline (camera/pipelines/) declaring its streams, data and sync groups.

FRAME_FORMATS = ("png", "raw", "jpg", "npy")
CAPTURE_FORMATS = ("npz", "zip")


def current_camera():
    with camera_lock:
        return selected_camera, dict(ACTIVE_DEPTHAI_STREAMS)


def camera_info(cam):
    if isinstance(cam, DepthAICamera):
        return {"type": "depthai", "device_id": cam.device_id,
                "pipeline": cam.pipeline_builder.name if cam.pipeline_builder else None}
    return {"type": "v4l2", "device_id": cam.device}


def lookup_stream(cam, name, active):
    """(resolved name, metadata, None) or (None, None, error response)."""
    resolved = resolve_stream(cam, name, active)
    outputs = cam.outputs()
    if resolved not in outputs:
        return None, None, (jsonify({"error": f"unknown stream '{name}'",
                                     "available_streams": list(outputs) + ["default"]}), 404)
    return resolved, outputs[resolved], None


def camera_unavailable(cam, reason=None):
    health = cam.health()
    msg = reason or f"camera {health['status']}"
    if health["status"] != "ok" and health["last_error"]:
        msg += f" (last error: {health['last_error']})"
    return jsonify({"error": msg, "health": health}), 503


def encode_frame(frame, meta, fmt):
    """(body bytes, mimetype, extra headers)."""
    if fmt == "png":                                  # lossless; uint16 stays 16-bit
        ok, buf = cv2.imencode(".png", frame)
        if not ok:
            raise RuntimeError("PNG encoding failed")
        return buf.tobytes(), "image/png", {}
    if fmt == "jpg":                                  # for viewing: depth is colour-coded
        ok, buf = cv2.imencode(".jpg", to_display(frame, meta), [int(cv2.IMWRITE_JPEG_QUALITY), 95])
        if not ok:
            raise RuntimeError("JPEG encoding failed")
        return buf.tobytes(), "image/jpeg", {}
    if fmt == "npy":
        bio = io.BytesIO()
        np.save(bio, frame, allow_pickle=False)
        return bio.getvalue(), "application/octet-stream", {}
    # raw
    return frame.tobytes(), "application/octet-stream", {
        "X-Height": str(frame.shape[0]), "X-Width": str(frame.shape[1]),
        "X-Channels": str(frame.shape[2] if frame.ndim == 3 else 1), "X-Dtype": str(frame.dtype)}


@app.route("/streams")
def streams():
    cam, active = current_camera()
    if cam is None:
        return no_camera_response()
    return jsonify({"camera": camera_info(cam),
                    "default_stream": resolve_stream(cam, "default", active),
                    "streams": cam.outputs(),
                    "sync_groups": cam.sync_groups(),
                    "health": cam.health()})


@app.route("/streams/<name>/frame")
def stream_frame(name):
    fmt = request.args.get("format", "png").lower()
    if fmt not in FRAME_FORMATS:
        return jsonify({"error": f"format must be one of {', '.join(FRAME_FORMATS)}"}), 400
    cam, active = current_camera()
    if cam is None:
        return no_camera_response()
    stream, meta, error = lookup_stream(cam, name, active)
    if error:
        return error
    try:
        display_range = parse_display_range(request.args.get("range"))
    except ValueError as e:
        return jsonify({"error": f"invalid range: {e}"}), 400
    if display_range is not None:
        meta = {**meta, "range": None if display_range == "auto" else display_range}
    frame, captured = cam.get_latest(stream=stream)
    if frame is None:
        return camera_unavailable(cam, None if cam.health()["status"] != "ok" else f"no current frame for {stream}")
    try:
        body, mimetype, headers = encode_frame(frame, meta, fmt)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    resp = frame_headers(Response(body, mimetype=mimetype), captured)
    resp.headers["X-Stream"] = stream
    for k, v in headers.items():
        resp.headers[k] = v
    return resp


@app.route("/streams/<name>/video")
def stream_video(name):
    cam, active = current_camera()
    if cam is None:
        return no_camera_response()
    stream, _, error = lookup_stream(cam, name, active)
    if error:
        return error
    try:
        display_range = parse_display_range(request.args.get("range"))
    except ValueError as e:
        return jsonify({"error": f"invalid range: {e}"}), 400
    return Response(generate_frames(stream, display_range),
                    mimetype='multipart/x-mixed-replace; boundary=frame',
                    headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                             "Pragma": "no-cache"})


@app.route("/data")
def data_all():
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    return jsonify(cam.get_data())


@app.route("/data/<name>")
def data_one(name):
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    data = cam.get_data()
    if name not in data:
        return jsonify({"error": f"no data output '{name}'", "available": list(data)}), 404
    return jsonify(data[name])


@app.route("/calibration")
def calibration():
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    calib = cam.get_calibration()
    if calib is None:
        return jsonify({"error": "no calibration available for this camera"}), 404
    return jsonify(calib)


@app.route("/capture")
def capture():
    """
    Several streams from the same moment, with metadata, in one file.
      ?streams=rgb,depth   (default: the first sync group, or the default stream)
      ?format=npz|zip      (default npz)
    npz: one array per stream + "metadata" (a JSON string).
    zip: <stream>.png per stream (16-bit PNG for uint16) + metadata.json.
    """
    fmt = request.args.get("format", "npz").lower()
    if fmt not in CAPTURE_FORMATS:
        return jsonify({"error": f"format must be one of {', '.join(CAPTURE_FORMATS)}"}), 400
    cam, active = current_camera()
    if cam is None:
        return no_camera_response()

    requested = [s.strip() for s in request.args.get("streams", "").split(",") if s.strip()]
    if not requested:
        groups = cam.sync_groups()
        requested = list(next(iter(groups.values()))) if groups else ["default"]
    names = []
    for name in requested:
        stream, _, error = lookup_stream(cam, name, active)
        if error:
            return error
        if stream not in names:
            names.append(stream)

    cap, reason = cam.get_capture(names)
    if cap is None:
        return camera_unavailable(cam, reason if cam.health()["status"] == "ok" else None)

    outputs = cam.outputs()
    capture_time = max(cap["timestamps"].values())
    metadata = {
        "capture_time": capture_time,
        "capture_seq": cap["seq"],
        "synchronized": cap["synchronized"],
        "sync_group": cap["group"],
        "camera": camera_info(cam),
        "streams": {s: {**outputs.get(s, {}),
                        "shape": list(cap["frames"][s].shape),
                        "dtype": str(cap["frames"][s].dtype),
                        "timestamp": cap["timestamps"][s],
                        "device_timestamp": cap["device_timestamps"].get(s)}
                    for s in names},
        "calibration": cam.get_calibration(),
    }

    try:
        if fmt == "npz":
            bio = io.BytesIO()
            np.savez_compressed(bio, metadata=np.array(json.dumps(metadata)), **cap["frames"])
            body, mimetype, filename = bio.getvalue(), "application/octet-stream", "capture.npz"
        else:
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w") as zf:
                for s in names:
                    ok, buf = cv2.imencode(".png", cap["frames"][s])
                    if not ok:
                        raise RuntimeError(f"PNG encoding failed for {s}")
                    zf.writestr(f"{s}.png", buf.tobytes(), compress_type=zipfile.ZIP_STORED)
                zf.writestr("metadata.json", json.dumps(metadata, indent=2),
                            compress_type=zipfile.ZIP_DEFLATED)
            body, mimetype, filename = bio.getvalue(), "application/zip", "capture.zip"
    except Exception as e:
        print(f"capture failed: {e}")
        return jsonify({"error": str(e)}), 500

    resp = frame_headers(Response(body, mimetype=mimetype), capture_time)
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp.headers["X-Synchronized"] = "true" if cap["synchronized"] else "false"
    return resp


@app.route("/devices")
def devices():
    # global selected_camera, ACTIVE_DEPTHAI_STREAMS
    return jsonify(list_available_devices(active_depthai_cameras=ACTIVE_DEPTHAI_STREAMS))


active_config = {}      # the configuration the running camera was created from


def effective_config(data, cam):
    """The configuration to save: the request, with a DepthAI camera's resolved parameters,
    so a restart reproduces exactly what is running."""
    saved = dict(data)
    if isinstance(cam, DepthAICamera):
        saved["params"] = dict(cam.params)
        saved["profile"] = cam.pipeline_builder.matching_profile(cam.params)
        if saved["profile"] is None:
            saved.pop("profile")
    return saved


def apply_configuration(data, lock_held=False):
    """
    Switch to the camera described by `data`. Returns (json body, status). 400 for a bad
    configuration (checked before the running camera is touched), 500 if the camera can't be
    opened (no camera is left half-running; the saved configuration is unchanged).
    """
    global selected_camera, ACTIVE_DEPTHAI_STREAMS, active_config

    try:
        check_configuration(data)
    except ValueError as e:
        return {"error": str(e)}, 400

    if not lock_held and not configure_lock.acquire(blocking=False):
        return {"error": "another configuration change is in progress"}, 409

    restore_cancelled.set()                 # a manual choice wins over the saved camera
    restore_state.update(pending=False, message=None)

    try:
        # detach the old camera first: streams see the change and end, other requests get
        # "no camera" instead of a camera that is being torn down
        with camera_lock:
            old_camera = selected_camera
            selected_camera = None
            ACTIVE_DEPTHAI_STREAMS.clear()
        previous_config = dict(active_config) if old_camera else None

        if old_camera:
            old_camera.stop()
            gc.collect()
            time.sleep(1.0)     # let the device be released (an OAK reboots when closed)

        try:
            new_camera, new_streams = initialize_cameras(data)
        except Exception as e:
            status = 400 if isinstance(e, ValueError) else 500
            print(f"Could not start camera {data.get('device_id')}: {e}")
            body = {"error": str(e) if status == 400 else f"could not start camera: {e}"}
            body["rolled_back"] = _restore_previous(previous_config)
            return body, status

        with camera_lock:
            selected_camera = new_camera
            ACTIVE_DEPTHAI_STREAMS.update(new_streams)

        active_config = effective_config(data, new_camera)
        save_camera_config(CAMERA_CONFIG_PATH, active_config)
        return {"status": "ok"}, 200

    finally:
        if not lock_held:
            configure_lock.release()


def _restore_previous(previous_config):
    """After a failed switch, start the camera that was running before (caller holds
    configure_lock). Returns True if it is running again."""
    global selected_camera, ACTIVE_DEPTHAI_STREAMS
    if not previous_config:
        return False
    print(f"Restoring the previous camera configuration ({previous_config.get('device_id')})")
    time.sleep(1.0)
    try:
        cam, streams = initialize_cameras(previous_config)
    except Exception as e:
        print(f"Could not restore the previous camera: {e}")
        return False
    with camera_lock:
        selected_camera = cam
        ACTIVE_DEPTHAI_STREAMS.update(streams)
    return True


@app.route("/configure", methods=["POST"])
def configure():
    """
    Switch to the camera described by the JSON body:
      {"type": "v4l2", "device_id": "/dev/video0", "codec": "MJPG", "resolution": "1280x720", "fps": 30}
      {"type": "depthai", "device_id": "...", "pipeline": "rgbd", "output_stream": "rgb",
       "profile": "far", "params": {"fps": 15}}
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "request body must be a JSON object"}), 400
    body, status = apply_configuration(data)
    return jsonify(body), status


# =========================================================================== pipelines & params

@app.route("/pipelines")
def pipelines():
    """Every available DepthAI pipeline with its description, parameters and profiles."""
    return jsonify({name: p.describe() for name, p in AVAILABLE_PIPELINES.items()})


@app.route("/pipelines/<name>")
def pipeline_info(name):
    if name not in AVAILABLE_PIPELINES:
        return jsonify({"error": f"unknown pipeline '{name}'",
                        "available": list(AVAILABLE_PIPELINES)}), 404
    return jsonify(AVAILABLE_PIPELINES[name].describe())


@app.route("/pipeline/params", methods=["GET", "POST"])
def pipeline_params():
    """
    GET: the running pipeline's parameter values, matching profile and parameter spec.
    POST {"params": {...}, "profile": "far"}: change them. Values not given keep their current
    value (a profile is applied first, then explicit params). If only "live" parameters change
    they apply immediately; otherwise the pipeline restarts with the new values.
    """
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    if not isinstance(cam, DepthAICamera):
        return jsonify({"error": "the current camera has no pipeline parameters"}), 400
    builder = cam.pipeline_builder

    if request.method == "GET":
        return jsonify({"pipeline": builder.name, "params": dict(cam.params),
                        "profile": builder.matching_profile(cam.params),
                        "spec": builder.describe()})

    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("params", {}), dict):
        return jsonify({"error": "body must be a JSON object like {\"params\": {...}, \"profile\": ...}"}), 400
    try:
        resolved, _ = builder.resolve_params(body.get("params"), body.get("profile"), base=cam.params)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    changed = {k: v for k, v in resolved.items() if cam.params.get(k) != v}
    if not changed:
        return jsonify({"status": "ok", "applied": "unchanged", "params": dict(cam.params)})

    if set(changed) <= builder.live_params():
        if not configure_lock.acquire(blocking=False):
            return jsonify({"error": "another configuration change is in progress"}), 409
        try:
            cam.update_live_params(changed)
            global active_config
            active_config = effective_config(active_config, cam)
            save_camera_config(CAMERA_CONFIG_PATH, active_config)
        finally:
            configure_lock.release()
        return jsonify({"status": "ok", "applied": "live", "changed": changed, "params": dict(cam.params)})

    data = dict(active_config)
    data["params"] = resolved
    data.pop("profile", None)
    result, status = apply_configuration(data)
    if status != 200:
        return jsonify(result), status
    cam, _ = current_camera()
    return jsonify({"status": "ok", "applied": "restart", "changed": changed,
                    "params": dict(cam.params) if cam else resolved})


@app.route("/current_config")
def info():
    with camera_lock:
        cam = selected_camera
        active_streams = dict(ACTIVE_DEPTHAI_STREAMS)
    if cam:
        try:
            config = cam.get_config()
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        
        if isinstance(cam, DepthAICamera):

            dev_id = config.get("device_id")
            config["type"] = "depthai"
            config["selected_stream"] = active_streams.get(dev_id,{}).get("selected_stream")
        elif isinstance(cam, V4l2Camera):
            config["type"] = "v4l2"

        return config

    else:
        return no_camera_response()



########################### wifi configuration
def get_lan_ip():
    try:
        out = subprocess.check_output(["hostname", "-I"]).decode().strip()
        if out:
            return out.split()[0]
        
    except Exception:
        return None

@app.route("/ip")
def ip_route():
    ip = get_lan_ip()

    if not ip:
        return jsonify({"error": "could not determine IP address"}), 500
    return jsonify({"ip":ip})

@app.route("/restart", methods=["POST"])
def restart_pi():
    print("🔄 Restart requested!")
    subprocess.Popen(["sudo", "reboot"])
    return "Restarting...", 200

@app.route("/configure_wifi", methods=["POST"])
def configure_wifi():
    ssid = request.form.get("ssid")
    password = request.form.get("password")

    if not ssid:
        flash("⚠️ SSID is required.", "error")
        return redirect(url_for("index"))

    try:
        # Example using nmcli (you might adapt based on your setup)
        subprocess.run(["sudo", "nmcli", "dev", "wifi", "connect", ssid, "password", password], check=True)
        flash(f"✅ Connected to {ssid}. Restarting system...", "success")
    except subprocess.CalledProcessError as e:
        flash(f"❌ Failed to connect to {ssid}: {e}", "error")
        return redirect(url_for("index"))

    # ✅ Restart the Raspberry Pi
    subprocess.Popen(["sudo", "reboot"])

    return redirect(url_for("index"))


@app.route("/scan_wifi")
def scan_wifi():
    try:
        # Force a fresh scan first
        subprocess.call(["sudo", "nmcli", "dev", "wifi", "rescan"])

        time.sleep(2)  # Optional: slight delay to allow scan completion

        result = subprocess.check_output(["sudo", "nmcli", "-t", "-f", "SSID,SIGNAL", "dev", "wifi"]).decode()

        networks = []
        for line in result.strip().split("\n"):
            if line:
                parts = line.split(":")
                if len(parts) == 2:
                    ssid, signal = parts
                    if ssid:  # Avoid blank SSIDs
                        networks.append({"ssid": ssid, "signal": signal})
        return jsonify({"networks": networks})
    except Exception as e:
        print(f"⚠️ Wi-Fi scan failed: {e}")
        return jsonify({"networks": []})

@app.route("/current_wifi")
def current_wifi():
    try:
        result = subprocess.check_output(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]).decode()
        for line in result.strip().split("\n"):
            active, ssid = line.split(":")
            if active == "yes":
                return jsonify({"ssid": ssid})
        return jsonify({"ssid": None})
    except Exception as e:
        print(f"⚠️ Failed to get current Wi-Fi: {e}")
        return jsonify({"ssid": None})


if __name__=="__main__":
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=False)