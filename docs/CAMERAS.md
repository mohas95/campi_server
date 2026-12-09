# Cameras and pipelines

What campi supports: USB webcams (V4L2) and Luxonis OAK cameras (DepthAI v3), the pipelines that ship with it, how pipeline settings work, and how campi keeps a camera running when it crashes or is unplugged. To write your own pipeline, see [PIPELINES.md](PIPELINES.md).

**Contents:** [USB webcams](#supported-v4l2-formats) · [RGB + depth](#rgb--depth-pipeline-rgbd) · [YOLO detection](#yolo-detection-pipeline-yolo-coco) · [Pipeline settings](#pipeline-settings) · [Health and reconnect](#camera-health-and-automatic-reconnect)

## OAK cameras

An OAK camera runs one **pipeline** at a time: a module that says what runs on the camera and what comes out of it. Built in:

| Pipeline | What it gives you |
|---|---|
| `all cam modules pipeline` | one stream per camera module (the default) |
| `rgbd` | colour plus aligned, synchronised depth in millimetres, with `near` / `far` profiles ([below](#rgb--depth-pipeline-rgbd)) |
| `yolo coco` | object detection running on the camera, each frame paired with its detections ([below](#yolo-detection-pipeline-yolo-coco)) |

Add your own without changing the server: [PIPELINES.md](PIPELINES.md).

## Supported V4L2 formats

USB cameras are read with OpenCV's V4L2 backend, which decodes:
- **MJPG / JPEG**: each frame is a separate JPEG image. **Recommended.** Webcams offer it at their full resolutions and frame rates, and it's cheap for a Pi.
- **Uncompressed pixel formats** such as YUYV, UYVY, NV12, YU12 and GREY. Bandwidth-heavy, so usually limited to low resolutions or frame rates over USB.

It **can't** decode compressed *video-stream* formats: H.264, H.265/HEVC, VP8/VP9, MPEG. In those, most frames only describe changes from earlier frames, so they need a video decoder, which this backend doesn't have. The server hides these formats in `/devices` and rejects them in `/configure`. If a camera's frames still turn out to be undecodable (an unusual format), the camera stops with `health.status = "error"` instead of reconnecting forever.

## RGB + depth pipeline (`rgbd`)

For OAK cameras with a stereo pair (OAK-D, OAK-D Pro). Select pipeline `rgbd` in the web page or in `/configure`.

| Stream | Content |
|---|---|
| `rgb` | Colour image (BGR uint8), 1280×960, undistorted |
| `depth` | Distance from the camera in **mm** (uint16), same size as `rgb` and **aligned pixel-for-pixel** to it. `0` = no measurement |

- Sync group `rgbd`: `/capture` returns both from the same moment, with the RGB camera's calibration. The aligned depth uses the same intrinsics as `rgb`.
- If `rgb_size` is larger than the colour sensor (some OAK models have a 1280×800 colour camera), it is scaled down to fit, keeping the aspect ratio, and the log says so.
- Built like Luxonis' DepthAI v3 depth-align example: stereo at 640×400 with extended disparity, depth aligned with `StereoDepth.inputAlignTo` (RVC2) or `ImageAlign` (RVC4), paired by a Sync node.
- **Minimum distance: about 20 cm** (OAK-D Pro at 400P with extended disparity). Anything closer to the camera returns 0. For plants on a board, keep the camera high enough that the tallest leaf stays beyond about 20 cm.
- **Profiles:**

  | Profile | Stereo | Min distance (OAK-D Pro) | Best for | Display range |
  |---|---|---|---|---|
  | `near` (default) | 640×400 + extended disparity | ~20 cm | the plant rig, close objects | 150–1000 mm |
  | `far` | 1280×800 + subpixel | ~70 cm | rooms, objects beyond ~1 m | 500–6000 mm |

- **Settings:** `rgb_size` (640x480 / 1280x960), `fps` (1–30), `mono_resolution` (400p / 800p), `extended_disparity`, `subpixel`, `left_right_check`, `ir_projector` (0–1, off by default; the OAK-D Pro's IR dot pattern helps depth on plain surfaces), `depth_display_min_mm` / `depth_display_max_mm` (live). See `GET /pipelines/rgbd` for limits and descriptions.
- It's listed in `config/custom_pipelines.default.json`. **If you have your own `custom_pipelines.json` (in the [config folder](INSTALL.md#configuration-files)), add** `"RGBD_PIPELINE": "camera.pipelines.rgbd.RGBD_PIPELINE"` to it, since that file replaces the default list.

## YOLO detection pipeline (`yolo coco`)

General-purpose object detection (the 80 COCO classes: person, car, cup, …) running **on the OAK** itself, following Luxonis' DepthAI v3 detection-network example. Select pipeline `yolo coco` in the web page; stream `annotated` shows the boxes.

| Output | Content |
|---|---|
| `rgb` (stream) | The exact frame the network analysed (the network's input size, e.g. 512×288) |
| `annotated` (stream) | `rgb` with the detections drawn, for viewing |
| `detections` (data) | `[{"label": "person", "label_id": 0, "confidence": 0.91, "box": [xmin, ymin, xmax, ymax]}, …]`, box normalised 0..1; `[]` when nothing is found |

- Sync group `det` = `rgb` + `detections`: each frame with its own detections.
  - `curl -o det.npz "http://campi.local:5000/capture?streams=rgb,detections"`: frame plus `metadata["data"]["detections"]`.
  - `python test/live_client.py --group det --show`: live, boxes drawn by the client.
- **The model is downloaded from the Luxonis model zoo the first time the pipeline starts**, so the Pi needs internet once. It's cached afterwards. Without internet on that first start, Configure fails with the download error and the previous camera is restored.
- Settings: `model` (`yolov6-nano`), `fps` (1–30, default 10), `confidence_threshold` (0.05–0.95, default 0.5).
- Frames and detections are paired by sequence number on the host. The live set rate equals the network's rate.

## Pipeline settings

DepthAI pipelines declare their settings: type, limits, default, description, and whether a change is **live**. They can also declare **profiles**, named presets such as `near` and `far`. The web page builds its settings panel from these declarations, and the same settings are available through the API.

**In the web page:** select an OAK and a pipeline. The *Pipeline settings* panel shows each setting with its description and range:
- Pick a **profile** to fill in its values, then adjust any setting (the profile shows *(custom)* once values differ).
- If the pipeline is running, **Apply settings** changes it straight away. Settings marked **live** (e.g. the depth display range) apply instantly. Others restart the pipeline, so the video pauses for a few seconds.
- For a pipeline that isn't running yet, the settings are used when you press **Configure**.

**Through the API:**
```bash
# what can be set
curl http://campi.local:5000/pipelines/rgbd

# start with a profile and some overrides
curl -X POST http://campi.local:5000/configure -H 'Content-Type: application/json' \
  -d '{"type":"depthai","device_id":"<id>","pipeline":"rgbd","output_stream":"depth","profile":"far","params":{"fps":15}}'

# change the running pipeline (unspecified settings keep their current values)
curl -X POST http://campi.local:5000/pipeline/params -H 'Content-Type: application/json' \
  -d '{"params":{"depth_display_max_mm":3000}}'          # live -> {"applied": "live"}
curl -X POST http://campi.local:5000/pipeline/params -H 'Content-Type: application/json' \
  -d '{"profile":"near"}'                                 # -> {"applied": "restart"}
```
- Order of precedence: declared defaults < current values (`/pipeline/params` only) < profile < explicit `params`.
- Invalid values (unknown setting, out of range, wrong type, unknown profile) return `400` with the reason, and the running camera is **not** touched.
- If valid settings still fail on the device (e.g. a mode the sensor can't produce), the previous settings are restarted automatically (`"rolled_back": true`), and the web page says "previous settings restored".
- `/current_config` and `GET /pipeline/params` show the values in effect and the matching profile (`null` = custom).
- The values in effect are saved with the camera configuration, so a restart (or an automatic restore after a crash) uses the same settings.
- Webcams have no pipeline settings. Their codec, resolution and fps are set in `/configure` as before.

## Camera health and automatic reconnect

OAK cameras (and USB cameras) can crash, stall or drop off USB. The server handles this without a restart:

1. **Detect.** A camera counts as failed if the device raises an error (e.g. `X_LINK_ERROR`), or if no frame arrives for 5 s (15 s right after opening, since an OAK boots slowly).
2. **Never serve stale frames.** On failure, the camera drops its last frames. `/raw_frame` and `/lossless_frame` return `503` with `"camera reconnecting (last error: ...)"` until it is back. Every frame they do return carries an `X-Timestamp` header, so clients can also check freshness themselves. A single DepthAI stream that stops while the others continue is treated the same way.
3. **Reconnect.** The device is closed and reopened with the same settings (same device ID and pipeline, or the same V4L2 device, codec, resolution and fps). If reopening fails, the camera waits 1 s, 2 s, 4 s, ... up to 30 s between attempts, and keeps trying until it works or the camera is reconfigured.
4. **Report.** `/current_config` → `health` shows `status` (`starting`, `ok`, `reconnecting`, or `error` for a failure retrying can't fix, such as undecodable frames), the age of the last frame, the last error and how many times the camera has reconnected. The web page shows the status and refreshes it every 5 s. The log gets one line per failure and one when the camera recovers.

**For capture clients:** treat `503` as "try again shortly" (retry with a delay), and don't record an image when you don't get a `200`. Optionally, compare `X-Timestamp` with the time of the request.

The timings live in `camera/health.py` (`FRAME_TIMEOUT`, `STARTUP_TIMEOUT`, `BACKOFF_START`, `BACKOFF_MAX`).

**Saved camera at startup.** The last working configuration (`last_camera_config.json` in the [config folder](INSTALL.md#configuration-files)) is restored in the background when the server starts. If that camera isn't connected yet (unplugged, still booting after a power cut, or the server restarted after a crash), the server keeps checking (every 2 s, slowing to every 30 s) and starts it as soon as it appears. Meanwhile frame endpoints return `503` with `"waiting for saved camera <id> to appear"`. Configuring a camera manually cancels the wait.

**depthai's own reconnect is turned off.** depthai v3 has a built-in reconnect that races with this one: when an OAK is unplugged, both try to close the device at once and depthai crashes with a segmentation fault, killing the server. `camera/__init__.py` sets `DEPTHAI_RECONNECT_TIMEOUT=0` before depthai is imported. Keep `import camera` as the first import in `app.py`.

**If the process crashes anyway.** A crash inside a native driver (depthai's C++ code, for example) can't be caught by Python and ends the process. Run the server under Gunicorn and systemd rather than `python3 app.py`. Gunicorn starts a new worker when one dies, and systemd restarts the service (`Restart=always`, `RestartSec=5`). In both cases, the saved camera is restored as soon as the device is available.
