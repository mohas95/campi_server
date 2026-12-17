# HTTP API

Everything the web page does is also available over HTTP, for `curl`, Python or any other client. This page covers the camera endpoints, the data API, and the server and plugin endpoints. Plugins add their own endpoints under `/plugins/<name>/`: see [PLUGINS.md](PLUGINS.md) and [STREAMING.md](STREAMING.md).

**Contents:** [Errors](#errors) · [Selecting a stream](#selecting-a-depthai-stream) · [Video](#1-live-video-stream) · [PNG](#2-png-snapshot-lossless) · [Raw](#3-raw-frame-numpy-buffer) · [Current configuration](#4-current-configuration) · [Devices](#5-list-devices) · [Configure](#6-configure-camera) · [Data API](#data-api) · [`/capture`](#capture) · [Live groups](#groupsgrouplive) · [Server](#server) · [Plugins](#plugins) · [Clients](#example-clients)

## Errors

Errors are returned as JSON, `{"error": "..."}`, with a matching HTTP status:

| Status | Meaning |
|---|---|
| `400` | Bad request (e.g. invalid `/configure` body) |
| `404` | Unknown `stream` name |
| `409` | Another `/configure` is still running |
| `500` | The camera could not be started, or a frame could not be encoded |
| `503` | No camera is configured, the camera is reconnecting, or it has no current frame |

## Selecting a DepthAI stream

A DepthAI pipeline can output several image streams (one per camera module, depth, ...). The frame endpoints below accept an optional `?stream=<name>`; without it, they use the `output_stream` chosen in `/configure`. The stream names for each pipeline are listed by `/devices`, and the running pipeline's names by `/current_config` (`output_streams`). V4L2 cameras have a single stream and ignore `?stream=`.

## 1. Live Video Stream
```bash
GET /video_feed
GET /video_feed?stream=<name>
```
- Returns MJPEG stream (multipart/x-mixed-replace)
- Usable directly in <img> tags or OpenCV clients
- Each new camera frame is sent once (the stream runs at the camera's frame rate, never faster). All viewers share one JPEG encode per frame.
- While the camera is reconnecting, the stream stays open and shows a "camera reconnecting..." frame once a second; real frames resume by themselves when the camera is back.
- The stream ends when the camera is reconfigured (reconnect to get the new camera), or after 10 s without frames from a healthy camera (e.g. a stream that never produces frames).

## 2. PNG Snapshot (Lossless)
```bash
GET /lossless_frame
GET /lossless_frame?stream=<name>
```
- Returns a single lossless PNG-encoded frame
- Content-Type: image/png
- Good for one-off snapshots or analysis
- `X-Timestamp` header: when the frame was captured (Unix seconds)


## 3. Raw Frame (NumPy buffer)
```bash
GET /raw_frame
GET /raw_frame?stream=<name>
```
- Returns the raw frame bytes (application/octet-stream): BGR for colour frames, or a single channel (e.g. `uint16` depth)
- Metadata in response headers:
    - X-Height → image height
    - X-Width → image width
    - X-Channels → number of channels (3 for BGR, 1 for single-channel frames)
    - X-Dtype → NumPy dtype (e.g., uint8, uint16)
    - X-Timestamp → capture time of the frame (Unix seconds, e.g. `1796674996.920007`)

Client can reconstruct with:
``` python
dtype = np.dtype(resp.headers["X-Dtype"])
h, w, c = (int(resp.headers[k]) for k in ("X-Height", "X-Width", "X-Channels"))
shape = (h, w) if c == 1 else (h, w, c)
frame = np.frombuffer(resp.content, dtype=dtype).reshape(shape)
```

## 4. Current Configuration
```bash
GET /current_config
```
- returns (V4L2 camera)
```json
{
  "type": "v4l2",
  "device_id": "/dev/video0",
  "codec": "MJPG",
  "width": 1280,
  "height": 720,
  "fps": 30
}
```
- for a DepthAI camera: `type`, `device_id`, `device`, `board`, `cam_modules`, `pipeline`, `output_streams` and `selected_stream`
- both include `health` (see [Camera health and automatic reconnect](CAMERAS.md#camera-health-and-automatic-reconnect)):
```json
"health": {
  "status": "ok",
  "last_frame_age_s": 0.03,
  "last_error": "pipeline error: X_LINK_ERROR ...",
  "last_error_time": 1796674990.1,
  "reconnect_count": 1,
  "consecutive_failures": 0
}
```

## 5. List Devices
```bash
GET /devices
```
- Returns all available devices: codecs, resolutions and FPS for V4L2 cameras, pipelines and their stream names for DepthAI cameras.
- Only formats the server can decode are listed under `formats`. Compressed video-stream formats the camera also offers (H.264, H.265, ...) are listed by name under `unsupported_formats`; see [Supported V4L2 formats](CAMERAS.md#supported-v4l2-formats).
- DepthAI stream names are found by opening the device once; they are then cached until the server restarts.
- Example response:

```json
{
  "/dev/video0": {
    "type": "v4l2",
    "device": "C922_Pro_Stream_Webcam",
    "formats": [
      {
        "codec": "MJPG",
        "desc": "Motion-JPEG",
        "resolutions": [
          {"resolution": "1920x1080", "fps": [30.0]},
          {"resolution": "1280x720", "fps": [30.0]}
        ]
      }
    ]
  },
  "19443010313BFB4800": {
    "type": "depthai",
    "device": "DepthAICam",
    "pipelines": {
      "all cam modules pipeline": ["CameraBoardSocket.CAM_A", "CameraBoardSocket.CAM_B", "CameraBoardSocket.CAM_C"]
    }
  }
}
```

## 6. Configure Camera
```bash
POST /configure
```
- Stops the current camera and starts the one described in the body
- Content-Type: application/json
- `type` (`"v4l2"` or `"depthai"`) and `device_id` are required
- A V4L2 `codec` that can't be decoded (e.g. `H264`) returns `400`. So does any format whose first frames fail to decode: the server reads a few frames before confirming.

V4L2 camera:
```json
{
  "type": "v4l2",
  "device_id": "/dev/video0",
  "codec": "MJPG",
  "resolution": "1280x720",
  "fps": 30
}
```

DepthAI camera (`pipeline` and `output_stream` are names from `/devices`; without `pipeline`, the all-cameras pipeline is used):
```json
{
  "type": "depthai",
  "device_id": "19443010313BFB4800",
  "pipeline": "all cam modules pipeline",
  "output_stream": "CameraBoardSocket.CAM_A"
}
```

- Returns `{"status": "ok"}` on success; the configuration is then saved and reloaded at the next start.
- On failure, returns `400` (invalid body, unknown pipeline, stream or setting) or `500` (camera could not be started) with an `error` message, and the saved configuration is not changed:
  - Problems that can be found without touching the hardware (wrong type, unknown pipeline, invalid settings) are rejected **before** the running camera is stopped.
  - If the new camera fails to start, the server **restarts the previous configuration** and reports `"rolled_back": true` (`false` if there was no previous camera, or it couldn't be restarted).
- Returns `409` if another configuration change is still in progress.


## Data API

General endpoints that work the same for every camera and pipeline. They describe the *shape* of the data; a use case lives in a pipeline (see [PIPELINES.md](PIPELINES.md)), not in the server. The endpoints above (`/video_feed`, `/raw_frame`, `/lossless_frame`) keep working as before.

| Endpoint | Returns |
|---|---|
| `GET /streams` | The running camera's streams with metadata, its sync groups, the default stream and health |
| `GET /streams/<name>/frame?format=png\|raw\|jpg\|npy` | Latest frame of one stream (default `png`). `X-Timestamp` and `X-Stream` headers; `raw` adds `X-Height`, `X-Width`, `X-Channels`, `X-Dtype` |
| `GET /streams/<name>/video` | Live MJPEG stream of one stream |
| `GET /pipelines`, `GET /pipelines/<name>` | Available DepthAI pipelines with their settings and profiles |
| `GET`/`POST /pipeline/params` | The running pipeline's settings; change them (see [CAMERAS.md → Pipeline settings](CAMERAS.md#pipeline-settings)) |
| `GET /capture?streams=a,b&format=npz\|zip` | Several outputs (image streams and/or data) from the same moment, plus metadata, in one file |
| `GET /groups` | Sync groups of the running pipeline: members (images / data), rate |
| `GET /groups/<group>/live?format=jpg\|png\|raw` | Live stream of matched sets: each frame together with its own data (e.g. detections) |
| `GET /calibration` | Lens calibration per stream (intrinsics at the stream's resolution, distortion, stereo baseline); `404` for cameras without calibration |
| `GET /data`, `GET /data/<name>` | Latest non-image outputs as JSON: `{"value": ..., "time": unix seconds}` |

`<name>` can be `default`: the stream selected in `/configure` for DepthAI, or the only stream (`image`) for a webcam. Unknown streams return `404` with the available names.

**Display range.** `jpg` frames and `/video` (also `/video_feed`) accept `?range=min,max` (e.g. `?range=200,5000`) or `?range=auto` (fit each frame) to override a depth stream's colour scale for that request only.

**Formats.** `png` is lossless, and 16-bit data (depth in mm) stays 16-bit. `raw` is the bytes plus shape headers. `npy` is a NumPy file. `jpg` is for viewing only: depth is colour-coded on the stream's fixed `range` (near = red, far = blue, no data = black), and `/video` does the same.

**Stream metadata** (from `/streams`, and repeated per stream in each capture):

| Key | Meaning |
|---|---|
| `kind` | `color`, `mono`, `depth`, … |
| `dtype`, `channels`, `width`, `height` | Array layout |
| `units` | e.g. `mm` for depth |
| `range` | Expected value range, used to colour-code for display |
| `aligned_to` | The stream this one is pixel-aligned with |
| `calibration` | The camera socket whose calibration applies (e.g. `CAM_A`) |
| `undistorted` | `true` if lens distortion is already removed |

### `/capture`

```bash
curl -o cap.npz "http://campi.local:5000/capture?streams=rgb,depth"
curl -o cap.zip "http://campi.local:5000/capture?streams=rgb,depth&format=zip"
```
- Without `streams`: the pipeline's first sync group (`rgb,depth` for `rgbd`), or the default stream (a webcam's `image`).
- `streams` can name data outputs too (e.g. `?streams=rgb,detections`). Their values from the same moment go in `metadata["data"]`.
- `synchronized: true` means all frames come from one moment, because the streams belong to one sync group (or there is only one stream). Streams from different groups are returned with `synchronized: false` and their own timestamps. The `X-Synchronized` header says the same.
- **npz**: one array per stream plus `metadata`, a JSON string. Load without pickle:
  ```python
  z = np.load(io.BytesIO(resp.content), allow_pickle=False)
  meta = json.loads(str(z["metadata"]))
  rgb, depth = z["rgb"], z["depth"]          # depth: uint16, mm
  ```
- **zip**: `<stream>.png` per stream (16-bit PNG for depth; read with `cv2.IMREAD_UNCHANGED`) plus `metadata.json`.
- Metadata: `capture_time`, `capture_seq`, `synchronized`, `sync_group`, `camera` (type, device, pipeline), per-stream metadata with `shape`, `dtype`, `timestamp` and `device_timestamp`, and `calibration`.
- `503` while the camera is reconnecting or has no current frame. Retry after a short delay, and don't record anything without a `200`.

<a id="groupsgrouplive"></a>

### `/groups/<group>/live`

A continuous `multipart/mixed` stream (boundary `campi-set`), one *matched set* at a time, at the group's rate (e.g. the detector's rate). Each set is:
1. a JSON part (`X-Part: set`): `{"group", "seq", "time", "device_timestamps", "data": {...}, "images": [...]}`;
2. one part per image (`X-Part: image`, `X-Stream`, `X-Seq`), as JPEG (default), PNG or raw (`?format=`; PNG and raw keep 16-bit depth).

Every part has a `Content-Length`. While the camera reconnects, a JSON status part (`X-Part: status`) is sent once a second and sets resume on the same connection. Each viewer holds one server thread, like video. `python test/live_client.py --show` displays the sets with detections drawn.


## Server

| Endpoint | Method | |
|---|---|---|
| `/server` | GET | version, start time, uptime, the Pi's uptime, service name, whether restart / reboot are possible |
| `/server/restart` | POST | restart campi (`202`; `409` with the reason when it isn't possible) |
| `/server/reboot` | POST | reboot the Pi (same rules) |

Details: [INSTALL.md → Restarting from the web page](INSTALL.md#restarting-from-the-web-page).

## Plugins

**Full guide: [PLUGINS.md](PLUGINS.md).**

| Endpoint | Method | |
|---|---|---|
| `/plugins` | GET | all plugins: name, source, active, enabled, running, state, ready, load error |
| `/plugins/<name>/activate`, `/deactivate` | POST | show / hide on the main page (no restart) |
| `/plugins/<name>/move` | POST | `{"position": 0}`: where its panel goes on the main page (0 = first). `/plugins` lists plugins in this order |
| `/plugins/<name>/install` | POST / GET | run the plugin's install script (`{"action": "..."}`) / its output and result |
| `/plugins/rescan` | POST | find plugins added since the server started |
| `/plugins/<name>` | GET | settings, spec, requirements, status; secrets only as "set or not" |
| `/plugins/<name>` | POST | `{"settings": {...}, "secrets": {...}, "enabled": true}`, any part. `400` invalid (nothing changes), `409` inactive or a required program is missing |
| `/plugins/<name>/start`, `/stop` | POST | switch on / off (remembered across restarts) |
| `/plugins/<name>/...` | | the plugin's own endpoints, e.g. `/plugins/timelapse/latest?stream=rgb` |

Install scripts run from the Settings page as root via `sudo -n` (like the Wi-Fi and reboot features). Set `Environment=CAMPI_WEB_INSTALL=0` in `/etc/systemd/system/campi.service` to turn that off; the page then shows the commands to run yourself.

## Example clients

- `test/capture_client.py`: lists streams, captures with retries, saves PNGs and metadata, prints the depth and intrinsics.
- `test/live_client.py`: live matched sets from `/groups/<group>/live`, with detections drawn (`--show`).
- `test/client.py`: the classic endpoints (`/video_feed`, `/raw_frame`, `/lossless_frame`).
