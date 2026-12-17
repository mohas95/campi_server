import camera  # noqa: F401  (must come first: turns off depthai's own reconnect before depthai is imported)

import cv2
import numpy as np
import os, json, time,threading, gc, io, zipfile
from flask import Flask, Response, render_template,jsonify, request, flash, redirect, url_for
import subprocess

from utils import list_available_devices, load_config_file, save_camera_config, initialize_cameras, validate_camera_config, check_configuration

from camera.v4l2_camera import V4l2Camera, is_supported_codec
from camera.display import to_display
from camera.depthai_camera import DepthAICamera
from camera.pipelines import AVAILABLE_PIPELINES
from campi_plugin import Capture, Frame, Unavailable
from plugin_manager import PluginManager
import system
import atexit, signal, sys

from paths import (CONFIG_DIR, CAMERA_CONFIG_PATH, DATA_DIR,      # absolute; see paths.py
                   BASE_DIR, BUILTIN_PLUGINS_DIR, CUSTOM_PLUGINS_DIR)
os.makedirs(CONFIG_DIR, exist_ok=True)
print(f"Configuration folder: {CONFIG_DIR}")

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
plugins = None                      # the plugin manager, created at the end of this file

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
    if plugins is not None:
        plugins.shutdown()
    with camera_lock:
        if selected_camera:
            selected_camera.stop()

def handle_sigterm(signum, frame):
    if plugins is not None:
        plugins.shutdown()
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


def lookup_output(cam, name, active):
    """Like lookup_stream, but also accepts data output names (for /capture). Returns
    (resolved name, None) or (None, error response)."""
    if name not in (None, "default") and name in cam.output_names() and name not in cam.outputs():
        return name, None
    stream, _, error = lookup_stream(cam, name, active)
    if error:
        return None, (jsonify({"error": f"unknown stream or data output '{name}'",
                               "available": cam.output_names() + ["default"]}), 404)
    return stream, None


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
                    "data_outputs": cam.data_outputs(),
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


def capture_request(cam, requested):
    """The outputs a capture takes: the requested ones, else the first sync group, else default."""
    if requested:
        return requested
    groups = cam.sync_groups()
    return list(next(iter(groups.values()))) if groups else ["default"]


def capture_metadata(cam, cap, names):
    """(image stream names, metadata) for a capture from cam.get_capture(names)."""
    outputs = cam.outputs()
    image_names = [s for s in names if s in cap["frames"]]
    data_names = [s for s in names if s in cap.get("data", {})]
    metadata = {
        "capture_time": max(t for t in cap["timestamps"].values() if t is not None),
        "capture_seq": cap["seq"],
        "synchronized": cap["synchronized"],
        "sync_group": cap["group"],
        "camera": camera_info(cam),
        "streams": {s: {**outputs.get(s, {}),
                        "shape": list(cap["frames"][s].shape),
                        "dtype": str(cap["frames"][s].dtype),
                        "timestamp": cap["timestamps"][s],
                        "device_timestamp": cap["device_timestamps"].get(s)}
                    for s in image_names},
        "data": {s: cap["data"][s] for s in data_names},
        "calibration": cam.get_calibration(),
    }
    return image_names, metadata


@app.route("/capture")
def capture():
    """
    Several outputs from the same moment, with metadata, in one file.
      ?streams=rgb,depth,detections   image streams and/or data outputs
                                      (default: the first sync group, or the default stream)
      ?format=npz|zip                 (default npz)
    npz: one array per image stream + "metadata" (a JSON string).
    zip: <stream>.png per image stream (16-bit PNG for uint16) + metadata.json.
    Data outputs are in metadata["data"].
    """
    fmt = request.args.get("format", "npz").lower()
    if fmt not in CAPTURE_FORMATS:
        return jsonify({"error": f"format must be one of {', '.join(CAPTURE_FORMATS)}"}), 400
    cam, active = current_camera()
    if cam is None:
        return no_camera_response()

    requested = [s.strip() for s in request.args.get("streams", "").split(",") if s.strip()]
    names = []
    for name in capture_request(cam, requested):
        resolved, error = lookup_output(cam, name, active)
        if error:
            return error
        if resolved not in names:
            names.append(resolved)

    cap, reason = cam.get_capture(names)
    if cap is None:
        return camera_unavailable(cam, reason if cam.health()["status"] == "ok" else None)
    image_names, metadata = capture_metadata(cam, cap, names)
    capture_time = metadata["capture_time"]

    try:
        if fmt == "npz":
            bio = io.BytesIO()
            np.savez_compressed(bio, metadata=np.array(json.dumps(metadata)), **cap["frames"])
            body, mimetype, filename = bio.getvalue(), "application/octet-stream", "capture.npz"
        else:
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w") as zf:
                for s in image_names:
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


LIVE_BOUNDARY = "campi-set"


def _part(headers, body):
    """One part of a multipart/mixed response, with Content-Length so clients can read the
    body without scanning for the boundary."""
    head = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    return (f"--{LIVE_BOUNDARY}\r\n{head}Content-Length: {len(body)}\r\n\r\n").encode() + body + b"\r\n"


def generate_group_sets(cam, group, image_format, display_range):
    """
    Live stream of a sync group: for every matched set, one JSON part (seq, times, data, the
    images that follow) and then one part per image. While the camera reconnects, a JSON
    status part is sent once per timeout (keeps the connection open, detects viewers that left).
    Ends when the camera is reconfigured, fails permanently, or a healthy camera produces no
    set for STREAM_MAX_IDLE seconds.
    """
    last_seq = 0
    last_set_time = time.monotonic()
    try:
        while True:
            with camera_lock:
                if selected_camera is not cam:
                    return
            seq = cam.wait_new_group(group, last_seq, timeout=STREAM_WAIT_TIMEOUT)
            if seq is None:
                health = cam.health()
                if health["status"] == "error":
                    return
                if health["status"] != "ok":
                    last_set_time = time.monotonic()
                    status = {"group": group, "status": health["status"], "health": health}
                    yield _part({"Content-Type": "application/json", "X-Part": "status"},
                                json.dumps(status).encode())
                    continue
                if time.monotonic() - last_set_time > STREAM_MAX_IDLE:
                    print(f"group stream {group}: no sets for {STREAM_MAX_IDLE:.0f} s, closing")
                    return
                continue

            s = cam.get_group(group)
            if s is None or s["seq"] <= last_seq:
                continue
            last_seq = s["seq"]
            last_set_time = time.monotonic()

            images = []
            for name, frame in s["frames"].items():
                if image_format == "jpg":
                    body = cam.get_group_jpg(group, name, s["seq"], frame, display_range)
                    ctype = "image/jpeg"
                elif image_format == "png":
                    ok, buf = cv2.imencode(".png", frame)
                    body, ctype = (buf.tobytes() if ok else None), "image/png"
                else:                                               # raw
                    body, ctype = frame.tobytes(), "application/octet-stream"
                if body is None:
                    continue
                headers = {"Content-Type": ctype, "X-Part": "image", "X-Stream": name, "X-Seq": s["seq"]}
                if image_format == "raw":
                    headers.update({"X-Height": frame.shape[0], "X-Width": frame.shape[1],
                                    "X-Channels": frame.shape[2] if frame.ndim == 3 else 1,
                                    "X-Dtype": str(frame.dtype)})
                images.append((headers, body))

            info = {"group": group, "seq": s["seq"], "time": s["time"],
                    "device_timestamps": s["device_timestamps"], "data": s["data"],
                    "images": [h["X-Stream"] for h, _ in images]}
            yield _part({"Content-Type": "application/json", "X-Part": "set", "X-Seq": s["seq"]},
                        json.dumps(info).encode())
            for headers, body in images:
                yield _part(headers, body)

    except GeneratorExit:
        return
    except Exception as e:
        print(f"group stream error: {e}")
        return


@app.route("/groups")
def groups():
    """Sync groups of the running pipeline: members (images / data), rate, set count."""
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    return jsonify(cam.group_info())


@app.route("/groups/<group>/live")
def group_live(group):
    """
    Live matched sets of a sync group (multipart/mixed; boundary "campi-set").
    Per set: a JSON part (X-Part: set) with seq, time, device_timestamps, data and the list of
    images, followed by one part per image (X-Part: image, X-Stream: name).
      ?format=jpg|png|raw   image encoding (default jpg; png/raw keep uint16 depth)
      ?range=min,max|auto   colour scale for jpg of depth-like images
    """
    fmt = request.args.get("format", "jpg").lower()
    if fmt not in ("jpg", "png", "raw"):
        return jsonify({"error": "format must be one of jpg, png, raw"}), 400
    try:
        display_range = parse_display_range(request.args.get("range"))
    except ValueError as e:
        return jsonify({"error": f"invalid range: {e}"}), 400
    cam, _ = current_camera()
    if cam is None:
        return no_camera_response()
    info = cam.group_info()
    if group not in info:
        return jsonify({"error": f"unknown sync group '{group}'", "available": list(info)}), 404
    return Response(generate_group_sets(cam, group, fmt, display_range),
                    mimetype=f"multipart/mixed; boundary={LIVE_BOUNDARY}",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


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
        
        config["plugins"] = plugins.overview()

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
    """Old endpoint (reboots the Pi); kept for existing scripts. Prefer POST /server/reboot."""
    print("🔄 Restart requested!")
    subprocess.Popen(["sudo", "reboot"])
    return "Restarting...", 200

@app.route("/settings")
def settings_page():
    """Settings: plugins (activate, install) and Wi-Fi."""
    return render_template("settings.html")


@app.route("/server")
def server_info():
    """This server process: when it started (changes on every restart), its systemd service, and
    whether the Settings page can restart it."""
    return jsonify({**system.info(), "restart": system.restart_capability(), "reboot": system.reboot_capability()})


@app.route("/server/restart", methods=["POST"])
def server_restart():
    """Restart the campi service (systemctl restart). 202: it restarts about a second later, and
    is back once the service has started again (GET /server "started" changes). 409: not possible
    here (not a systemd service, or no passwordless sudo), with the reason."""
    cap = system.restart_capability(fresh=True)
    if not cap["allowed"]:
        return jsonify({"error": f"can't restart from here: {cap['reason']}", "restart": cap}), 409
    system.restart_service(cap["command"])
    return jsonify({"restarting": True, "unit": cap["unit"], "started": system.STARTED}), 202


@app.route("/server/reboot", methods=["POST"])
def server_reboot():
    """Restart the whole Pi (systemctl reboot). 202: it goes down about a second later and is
    back after its normal boot time (GET /server "started" changes). 409 with the reason when
    not possible (no passwordless sudo)."""
    cap = system.reboot_capability(fresh=True)
    if not cap["allowed"]:
        return jsonify({"error": f"can't restart the Pi from here: {cap['reason']}", "reboot": cap}), 409
    system.reboot(cap["command"])
    return jsonify({"rebooting": True, "started": system.STARTED}), 202


@app.route("/configure_wifi", methods=["POST"])
def configure_wifi():
    ssid = request.form.get("ssid")
    password = request.form.get("password")

    if not ssid:
        flash("⚠️ SSID is required.", "error")
        return redirect(url_for("settings_page") + "#wifi")

    try:
        # Example using nmcli (you might adapt based on your setup)
        subprocess.run(["sudo", "nmcli", "dev", "wifi", "connect", ssid, "password", password], check=True)
        flash(f"✅ Connected to {ssid}. Restarting system...", "success")
    except subprocess.CalledProcessError as e:
        flash(f"❌ Failed to connect to {ssid}: {e}", "error")
        return redirect(url_for("settings_page") + "#wifi")

    # ✅ Restart the Raspberry Pi
    subprocess.Popen(["sudo", "reboot"])

    return redirect(url_for("settings_page") + "#wifi")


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


# =========================================================================== plugins
# Features built on the camera's output (publishing, timelapse, ...): see plugin_manager.py,
# campi_plugin.py and docs/PLUGINS.md.

def _camera_unavailable_reason(cam):
    health = cam.health()
    if health["status"] == "reconnecting":
        return "camera reconnecting..."
    if health["status"] == "starting":
        return "camera starting..."
    return f"camera {health['status']}" + (f" ({health['last_error']})" if health.get("last_error") else "")


class ServerCamera:
    """The camera, as plugins see it (through their context). Plugins never get the camera
    object itself, so the camera code can change without breaking them."""

    def info(self):
        cam, active = current_camera()
        if cam is None:
            return None
        default = resolve_stream(cam, "default", active)
        # frames received so far per stream (they only go up while this camera object lives;
        # "instance" changes when the camera is replaced): two readings give the delivered fps
        with cam.lock:
            seq = getattr(cam, "frame_seq", None)
            counts = dict(seq) if isinstance(seq, dict) else ({default: seq} if isinstance(seq, int) else {})
        return {**camera_info(cam), "health": cam.health(), "default_stream": default,
                "streams": cam.outputs(), "data_outputs": cam.data_outputs(), "sync_groups": cam.sync_groups(),
                "frame_counts": counts, "instance": id(cam)}

    def latest_frame(self, stream="default"):
        cam, active = current_camera()
        if cam is None:
            raise Unavailable(restore_state["message"] if restore_state["pending"] and restore_state["message"]
                              else "no camera")
        name = resolve_stream(cam, stream, active)
        outputs = cam.outputs()
        if outputs and name not in outputs:
            raise Unavailable(f"stream '{stream}' not available (available: {', '.join(outputs)})")
        frame, captured = cam.get_latest(stream=name)
        if frame is None:
            raise Unavailable(_camera_unavailable_reason(cam))
        info = camera_info(cam)
        return Frame(image=frame, stream=name, time=captured, meta=dict(outputs.get(name, {})),
                     camera=info["device_id"], key=(id(cam), name, captured), _display=to_display)

    def capture(self, streams=None):
        cam, active = current_camera()
        if cam is None:
            raise Unavailable("no camera")
        names = []
        for name in capture_request(cam, list(streams or [])):
            if name not in (None, "default") and name in cam.output_names() and name not in cam.outputs():
                resolved = name
            else:
                resolved = resolve_stream(cam, name, active)
                if resolved not in cam.outputs():
                    raise Unavailable(f"unknown stream or data output '{name}' "
                                      f"(available: {', '.join(cam.output_names())})")
            if resolved not in names:
                names.append(resolved)
        cap, reason = cam.get_capture(names)
        if cap is None:
            raise Unavailable(reason if cam.health()["status"] == "ok" and reason else _camera_unavailable_reason(cam))
        image_names, metadata = capture_metadata(cam, cap, names)
        return Capture(frames={s: cap["frames"][s] for s in image_names}, data=metadata["data"], metadata=metadata,
                       _display=to_display)


plugins = PluginManager(
    ServerCamera(), CONFIG_DIR, DATA_DIR,
    folders=[(BUILTIN_PLUGINS_DIR, "plugins", "built-in"), (CUSTOM_PLUGINS_DIR, "custom_plugins", "custom")],
    base_dir=BASE_DIR)
plugins.register(app)
plugins.start_enabled()


# The publish plugin's endpoints before it became a plugin: kept so existing scripts work.
# Same request bodies; the response is the plugin's (GET /plugins/publish), plus the status
# fields at the top level as before. Prefer /plugins/publish.
def _publish_alias(result):
    if isinstance(result, tuple):
        return result
    info = result.get_json()
    flat = {**info, **info.get("status", {})}
    flat["youtube_key_set"] = info.get("secrets_set", {}).get("youtube_key", False)
    return jsonify(flat)


@app.route("/publish", methods=["GET", "POST"])
def publish_alias():
    return _publish_alias(app.view_functions["plugin"]("publish"))


@app.route("/publish/start", methods=["POST"])
def publish_start_alias():
    return _publish_alias(app.view_functions["plugin_start"]("publish"))


@app.route("/publish/stop", methods=["POST"])
def publish_stop_alias():
    return _publish_alias(app.view_functions["plugin_stop"]("publish"))


if __name__=="__main__":
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=False)