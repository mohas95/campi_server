# campi server

**Version 1.0.1** · [Change log](CHANGES.md) · [Releases](https://github.com/mohas95/campi_server/releases)

### Author: Mohamed Debbagh (mohas95)

A camera server for a Raspberry Pi (or any Linux/Debian machine) built on Flask and OpenCV. It runs **standard USB (V4L2) webcams** and **Luxonis OAK (DepthAI) cameras**, and serves their images and data over HTTP: live video, lossless snapshots, raw arrays, synchronised captures and live streams of matched frames and data. It can also publish a camera stream as H.264 video for OBS, VLC and browsers, and go live on YouTube, Twitch, Facebook or Kick, several at once. It's made for unattended scientific and computer-vision rigs. Cameras reconnect on their own after a crash, stale frames are never served, and the server restores its camera after a reboot.

On OAK cameras, work is described by **pipelines**: plug-in modules that define what runs on the camera and what comes out of it. RGB + depth (in millimetres) and YOLO object detection ship with the server, and you can add your own without changing the server ([docs/PIPELINES.md](docs/PIPELINES.md)).

What the server does with the camera's output is extended by **plugins**: publishing to OBS / VLC / YouTube / Twitch, timelapse recording and a health monitor ship with it, and you can write your own or install shared ones with pip ([docs/PLUGINS.md](docs/PLUGINS.md)).

#### Quick start
On a Raspberry Pi (or any Debian-based Linux), as the user that should run campi:
```bash
git clone https://github.com/mohas95/campi_server.git && cd campi_server
sudo bash scripts/install.sh       # dependencies + service that starts on boot; add --with-streaming for OBS / YouTube / Twitch
```
Then open `http://<pi-address>:5000`. To update later: `git pull && sudo bash scripts/install.sh`. Details: [Installation](#installation).

To install a specific release instead of the latest code, add `--branch v1.0.1` to `git clone` (or `git checkout v1.0.1` in an existing clone). The running version is shown on ⚙ Settings → Server.

#### In the project pipeline
- Authentication and restricted system access (reboot / Wi-Fi endpoints)
- Lighter per-viewer video (`?quality=`, `?fps=`, `?width=`) and more simultaneous viewers
- Live camera controls without a pipeline restart (exposure, focus, IR projector)
- Hardware H.264 encoding on OAK cameras (less Pi CPU for streaming)

**Contents:** [Features](#features) · [Installation](#installation) ([quick install](#quick-install-recommended)) · [Configuration files](#configuration-files) · [Running the Server](#running-the-server) · [API Endpoints](#api-endpoints) · [Data API](#data-api) · [RGB + depth](#rgb--depth-pipeline-rgbd) · [YOLO](#yolo-detection-pipeline-yolo-coco) · [Pipeline settings](#pipeline-settings) · [Writing a pipeline](#writing-a-pipeline) · [Plugins](#plugins) · [Streaming](#streaming-obs-vlc-browsers-youtube-twitch) · [V4L2 formats](#supported-v4l2-formats) · [Health and reconnect](#camera-health-and-automatic-reconnect) · [Change log](#change-log)

---
## Features

**Cameras**
- USB webcams (V4L2): choose codec, resolution and fps. Formats OpenCV can't decode (H.264, …) are hidden and rejected ([details](#supported-v4l2-formats)).
- OAK cameras (DepthAI v3), running one of the available pipelines:
  - `all cam modules pipeline`: one stream per camera module;
  - `rgbd`: colour plus aligned, synchronised depth in millimetres, with `near` / `far` profiles ([details](#rgb--depth-pipeline-rgbd));
  - `yolo coco`: COCO object detection running on the camera, each frame paired with its detections ([details](#yolo-detection-pipeline-yolo-coco)).
- Device discovery (`/devices`) and lens calibration from the OAK (`/calibration`).

**Images and data**
- Live MJPEG video of any stream (`/video_feed`, `/streams/<name>/video`), paced to the camera with one shared encode per frame.
- Single frames as lossless PNG (16-bit depth stays 16-bit), raw bytes, JPEG or NumPy (`/streams/<name>/frame`, `/raw_frame`, `/lossless_frame`), with capture timestamps.
- Synchronised captures of several streams and data outputs, with metadata and calibration, as npz or zip (`/capture`).
- Live streams of matched sets (e.g. each frame with its own detections) (`/groups/<group>/live`).
- Non-image outputs as JSON (`/data`).

**Pipelines and settings**
- Plug-in pipelines in `custom_pipelines/`, listed in a config file, with no server changes ([guide](docs/PIPELINES.md)).
- Pipeline settings with types, limits, profiles and live values. They're editable in the web page or through the API, validated before anything changes, and rolled back if the camera rejects them ([details](#pipeline-settings)).
- Output sizes fitted to each camera sensor automatically.

**Plugins** ([guide](docs/PLUGINS.md))
- Features built on the camera's output, each with its own panel, settings, secrets, endpoints and on/off state (restored after a reboot).
- From `plugins/` (built in), `custom_plugins/` (yours) or pip packages (entry point `campi.plugins`). A broken plugin is reported and doesn't affect the rest.
- A **Settings page** (⚙, `/settings`) to manage them: activate / deactivate (show or hide on the main page, no restart), set the order of their panels (▲ ▼), see their requirements, run their install scripts with live output, and pick up newly added plugins. Plugins you add start inactive.
- The main page shows what a plugin needs that isn't installed, with a link to install it.
- Built in: **publish** (below); **timelapse**, which saves the chosen streams, data and calibration every N seconds, with clean-up by age or size and a pause when the disk is nearly full; and **monitor**, which records the delivered frame rate, network health (throughput, large-packet loss, Wi-Fi retries and signal), the Pi's temperature and throttling, and campi's threads and memory every minute, with charts, warnings, daily CSV logs and an optional automatic Wi-Fi restart.

**Streaming** (the `publish` plugin, [guide](docs/STREAMING.md))
- Publish any stream as H.264 video to a media server (MediaMTX): `rtsp://<pi>:8554/campi` for OBS and VLC, WebRTC and HLS for browsers. Any number of viewers for one encode.
- Go live on YouTube, Twitch, Facebook, Kick or any RTMP / SRT server directly from the Pi, several at once from one encode (no extra CPU per platform), at the same time as the media server or on their own. Warns when a setting exceeds a platform's limit (e.g. Twitch's 6000 kbps).
- A music playlist as the stream's sound instead of silence: upload tracks in the panel (any common format), reorder, shuffle, volume; it loops forever and shows what's playing ([details](docs/STREAMING.md#music)).
- Live sound from a USB microphone or a webcam's microphone, alone or with the music underneath: a level test, a live level meter, volume, delay to match the picture, noise reduction; unplugging it doesn't stop the stream ([details](docs/STREAMING.md#microphone)).
- Keeps broadcasting through camera reconnects (placeholder picture), restarts itself, and retries a failed destination without interrupting the others. The stream key is stored privately and never returned.

**Reliability**
- Automatic reconnect when a camera crashes, stalls or is unplugged, with backoff. Stale frames are never served ([details](#camera-health-and-automatic-reconnect)).
- The saved camera is restored at startup, waiting for the device if it isn't connected yet.
- A failed configuration change restores the previous camera.
- Health status (`/current_config`), clear JSON errors with matching HTTP codes, and graceful shutdown.
- One-command install and update (`scripts/install.sh`): system packages, Python environment, camera and microphone permissions (OAK udev rule, `video` and `audio` groups) and the systemd service, generated for your folder, user and port ([details](#quick-install-recommended)).
- Runs as a systemd service with Gunicorn. Works from any directory, and the configuration can live outside the repository ([details](#configuration-files)).

**Web page**
- Device, codec, pipeline and stream selection; live video; camera status; a pipeline settings panel generated from each pipeline's settings; a panel per active plugin (settings, start/stop, status, setup help). Click a panel's title to fold it to one line that still shows its state; folded panels are remembered per browser. A Settings page with plugin management, Wi-Fi setup, and buttons to restart campi or the whole Pi.

**Clients**
- Works with browsers, `curl`, or Python. Examples: `test/capture_client.py` (captures), `test/live_client.py` (live matched sets, with detections drawn), `test/client.py` (classic endpoints).

---
## Installation

### Quick install (recommended)
On the Pi (Raspberry Pi OS, or any Debian-based Linux), as the user that should run campi:
```bash
cd ~
git clone https://github.com/mohas95/campi_server.git
cd campi_server
sudo bash scripts/install.sh                     # add --with-streaming for OBS / VLC / YouTube / Twitch
```
Then open `http://<pi-address>:5000`. The script prints the address at the end.

`scripts/install.sh` does everything, and is safe to run again:
1. **apt packages:** `python3-venv`, `v4l-utils`, `git`, `curl`, and the libraries OpenCV needs.
2. **Python:** creates `venv/` in the folder, as your user, and installs `requirements.txt`. Then
   checks that everything imports.
3. **Camera access and network:**
   - the udev rule that lets a normal user open OAK cameras (`/etc/udev/rules.d/80-movidius.rules`;
     replug an OAK that was already connected);
   - adds you to the `video` group for webcams and the `audio` group for microphones;
   - turns **Wi-Fi power saving off** permanently
     (`/etc/NetworkManager/conf.d/campi-wifi-powersave.conf`). It's on by default on Raspberry Pi OS,
     and it causes stutter and slow streams.
4. **The service:** writes `/etc/systemd/system/campi.service` for *this* folder, user and port,
   enables it (starts on boot) and starts it.
   - `Environment=` lines you added to an existing one are kept.
   - An enabled old `campi_systemlvl.service` is disabled, so two servers don't compete for the
     camera.
5. **Checks:** passwordless sudo (see below), and that campi answers.

**Updating:** `git pull && sudo bash scripts/install.sh`. This upgrades the Python packages,
rewrites the service and restarts campi.

| Option | |
|---|---|
| `--with-streaming` | also run the publish plugin's installer (ffmpeg + MediaMTX). You can also do this later from Settings → Plugins |
| `--port N` | serve on another port. A later run without `--port` keeps the port |
| `--user NAME` | run campi as another user (default: the one who ran `sudo`) |
| `--no-service` | only install the dependencies |
| `--uninstall` | remove the service, the OAK udev rule and the Wi-Fi power saving setting. Keeps the code, `venv/`, config and data |

**Passwordless sudo.** Wi-Fi setup, Settings → Server → Restart, and installing plugin
requirements from the web page all run `sudo -n` (no password prompt). Everything else works
without it; those buttons then explain why they're unavailable. The install script tells you
whether your user has it.
- **Raspberry Pi OS before 6.2, and older SD cards that were updated:** the first user has it
  already.
- **Fresh installs of Raspberry Pi OS 6.2 (April 2026) or later:** it's off by default. Turn it on
  in `sudo raspi-config` or in Control Centre → System on the desktop.
- **Any other Linux, or another user:** add a sudoers file. It gives that user root without a
  password, so only do this on a Pi you control:
  ```bash
  echo 'alice ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/010_alice-nopasswd
  sudo chmod 440 /etc/sudoers.d/010_alice-nopasswd
  ```

### Manual install
What the script does, by hand:

**Requirements**
- Python 3.10+
- Flask, Gunicorn, NumPy, OpenCV (`opencv-python`)
- DepthAI v3 (`depthai`) for OAK cameras
- `v4l-utils` (for listing USB camera formats)
- Internet on first start of the `yolo coco` pipeline (model download)

**Dependencies, in a virtual environment:**
```bash
sudo apt update
sudo apt install python3-venv v4l-utils libgl1
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="03e7", MODE="0666"' | sudo tee /etc/udev/rules.d/80-movidius.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```
`requirements.txt` is unpinned (flask, gunicorn, numpy, opencv-python, depthai, requests), so you get the latest compatible versions. `requests` is only needed for the clients in `test/`. The udev rule lets your user open OAK cameras without root. Use a virtual environment: `depthai` isn't packaged in apt.

Then set up the service by hand: see [Run as a service](#run-as-a-service-start-on-boot).

---

### Streaming (optional)
Only needed for publishing to OBS / VLC / browsers / YouTube / Twitch ...:
```bash
sudo bash plugins/publish/install.sh     # ffmpeg (apt) + MediaMTX (service)
```
Or from the web page: ⚙ Settings → Plugins → Publishing → **Install / update**.
No campi restart needed: the Publishing panel checks for them and updates by itself. Until they're installed, it shows what's missing and the command instead of the settings. See [docs/STREAMING.md](docs/STREAMING.md).

### Optional
- [Raspberry pi auto hotspot script](https://www.raspberryconnect.com/projects/65-raspberrypi-hotspot-accesspoints/203-automated-switching-accesspoint-wifi-network) (Useful for connecting pi to network)

``` bash
cd
curl "https://www.raspberryconnect.com/images/scripts/AccessPopup.tar.gz" -o AccessPopup.tar.gz
tar -xvf ./AccessPopup.tar.gz
cd AccessPopup
sudo ./installconfig.sh
# Follow installer script prompts
```

## Configuration files

The server keeps its configuration in a **config folder**: `config/` inside the repository by default.

| File | Written by | Contents |
|---|---|---|
| `last_camera_config.json` | the server | The camera to restore at startup (device, pipeline, stream, settings) |
| `custom_pipelines.json` | you (optional) | Your pipeline list. When present it **replaces** the built-in list, so include the built-in pipelines you want too |
| `plugins.json` | the server | Which plugins are active (Settings page) |
| `plugins/<name>/settings.json` | the server | Each plugin's settings and on/off state |
| `plugins/<name>/secrets.json` | the server | A plugin's secrets (e.g. stream keys), readable only by the server's user (mode 600) |

All of these are git-ignored. The built-in list, `config/custom_pipelines.default.json`, is part of the code and always read from the repository.

All paths are absolute (see `paths.py`), so the server works whichever directory it's started from. The startup log shows `Configuration folder: …` and `Loading pipelines configuration found at: …`.

**Keeping the configuration outside the repository.** Set `CAMPI_CONFIG_DIR` to use another folder, created if missing; `~` is allowed. Your saved camera and pipeline list then survive deleting or re-cloning the code. In the service file (`/etc/systemd/system/campi.service`), uncomment or add:
```ini
Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi
```
then `sudo systemctl daemon-reload && sudo systemctl restart campi`. The install script keeps this line when you run it again.
Files the server produces (timelapse images) go in a separate **data folder**: `data/` in the repository, or `CAMPI_DATA_DIR` (e.g. a USB drive: `Environment=CAMPI_DATA_DIR=/media/pi/usbdrive/campi_data`).

If you move to a new folder, copy your existing `config/last_camera_config.json` (and `custom_pipelines.json`, if you have one) into it first. Your own pipeline code stays in the repository's `custom_pipelines/` folder.

## Running the Server

All commands are run from the `campi_server` folder.

### Development mode (Flask's built-in server)
```bash
source venv/bin/activate
python3 app.py
```
Good for trying changes. Nothing restarts the server if it crashes, so use Gunicorn and systemd for real use.

### Production mode (Gunicorn), one-off run
```bash
venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --bind 0.0.0.0:5000 app:app
```
- **Always use `--workers 1`**: each worker would try to open the camera itself.
- **Threads = maximum simultaneous connections.** Every open video or live viewer holds one thread for as long as it is connected, so `--threads` must be larger than the number of viewers you expect, with room left over for the other requests. 16 is plenty for a few viewers on a Pi.

### Run as a service (start on boot)

**`scripts/install.sh` does this for you** ([Quick install](#quick-install-recommended)). It writes
`/etc/systemd/system/campi.service` for your folder, user and port, then enables and starts it.

The service waits for the network, gives USB cameras 5 s after boot, and restarts the server 5 s
after any crash (`Restart=always`, `RestartSec=5`).

**By hand**, create `/etc/systemd/system/campi.service` with this content. Replace `pi` and
`/home/pi/campi_server` with your user and folder:
```ini
[Unit]
Description=campi camera server
After=network-online.target
Wants=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/campi_server
ExecStartPre=/bin/sleep 5
Environment=PYTHONUNBUFFERED=1
# Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi
ExecStart=/home/pi/campi_server/venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --capture-output --enable-stdio-inheritance --bind 0.0.0.0:5000 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
Then enable and start it:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now campi.service
```

Useful commands:
```bash
journalctl -u campi -f                 # follow the log
sudo systemctl restart campi           # after updating the code
sudo systemctl status campi
```
After editing `/etc/systemd/system/campi.service`, run `sudo systemctl daemon-reload` before
restarting. If you use the install script, it keeps your `Environment=` lines when it runs again.

**Upgrading from the old service files:** earlier versions had `campi.service` and
`campi_systemlvl.service` in the repository, copied to `/etc/systemd/system/` by hand. Running
`scripts/install.sh` replaces `campi.service` and disables `campi_systemlvl.service`. To also
delete the old file: `sudo rm -f /etc/systemd/system/campi_systemlvl.service && sudo systemctl daemon-reload`.

### Restarting from the web page
Settings → **Server** → **Restart campi** restarts the service (`systemctl restart`, through
passwordless `sudo` like the Wi-Fi feature) and reloads the page once it's back.
**Restart the Pi** on the same tab reboots the whole Raspberry Pi (`systemctl reboot`), for when
restarting campi isn't enough. The page waits up to 5 minutes for it to come back, then reloads.
API: `POST /server/reboot`. The camera and
running plugins come back by themselves. The button is disabled, with the reason, when the server
wasn't started by systemd (e.g. `python3 app.py`) or the user can't use sudo without a password.
API: `GET /server` (start time, uptime, service name, whether restart is possible) and
`POST /server/restart` (`202`; `409` with the reason when it isn't possible).

---

## API Endpoints

Errors are returned as JSON, `{"error": "..."}`, with a matching HTTP status:

| Status | Meaning |
|---|---|
| `400` | Bad request (e.g. invalid `/configure` body) |
| `404` | Unknown `stream` name |
| `409` | Another `/configure` is still running |
| `500` | The camera could not be started, or a frame could not be encoded |
| `503` | No camera is configured, the camera is reconnecting, or it has no current frame |

### Selecting a DepthAI stream

A DepthAI pipeline can output several image streams (one per camera module, depth, ...). The frame endpoints below accept an optional `?stream=<name>`; without it, they use the `output_stream` chosen in `/configure`. The stream names for each pipeline are listed by `/devices`, and the running pipeline's names by `/current_config` (`output_streams`). V4L2 cameras have a single stream and ignore `?stream=`.

### 1. Live Video Stream
```bash
GET /video_feed
GET /video_feed?stream=<name>
```
- Returns MJPEG stream (multipart/x-mixed-replace)
- Usable directly in <img> tags or OpenCV clients
- Each new camera frame is sent once (the stream runs at the camera's frame rate, never faster). All viewers share one JPEG encode per frame.
- While the camera is reconnecting, the stream stays open and shows a "camera reconnecting..." frame once a second; real frames resume by themselves when the camera is back.
- The stream ends when the camera is reconfigured (reconnect to get the new camera), or after 10 s without frames from a healthy camera (e.g. a stream that never produces frames).

### 2. PNG Snapshot (Lossless)
```bash
GET /lossless_frame
GET /lossless_frame?stream=<name>
```
- Returns a single lossless PNG-encoded frame
- Content-Type: image/png
- Good for one-off snapshots or analysis
- `X-Timestamp` header: when the frame was captured (Unix seconds)


### 3. Raw Frame (NumPy buffer)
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

### 4. Current Configuration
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
- both include `health` (see [Camera health and automatic reconnect](#camera-health-and-automatic-reconnect)):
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

### 5. List Devices
```bash
GET /devices
```
- Returns all available devices: codecs, resolutions and FPS for V4L2 cameras, pipelines and their stream names for DepthAI cameras.
- Only formats the server can decode are listed under `formats`. Compressed video-stream formats the camera also offers (H.264, H.265, ...) are listed by name under `unsupported_formats`; see [Supported V4L2 formats](#supported-v4l2-formats).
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

### 6. Configure Camera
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



--- 

## Data API

General endpoints that work the same for every camera and pipeline. They describe the *shape* of the data; a use case lives in a pipeline (see [Writing a pipeline](#writing-a-pipeline)), not in the server. The endpoints above (`/video_feed`, `/raw_frame`, `/lossless_frame`) keep working as before.

| Endpoint | Returns |
|---|---|
| `GET /streams` | The running camera's streams with metadata, its sync groups, the default stream and health |
| `GET /streams/<name>/frame?format=png\|raw\|jpg\|npy` | Latest frame of one stream (default `png`). `X-Timestamp` and `X-Stream` headers; `raw` adds `X-Height`, `X-Width`, `X-Channels`, `X-Dtype` |
| `GET /streams/<name>/video` | Live MJPEG stream of one stream |
| `GET /pipelines`, `GET /pipelines/<name>` | Available DepthAI pipelines with their settings and profiles |
| `GET`/`POST /pipeline/params` | The running pipeline's settings; change them (see [Pipeline settings](#pipeline-settings)) |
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

### `/groups/<group>/live`

A continuous `multipart/mixed` stream (boundary `campi-set`), one *matched set* at a time, at the group's rate (e.g. the detector's rate). Each set is:
1. a JSON part (`X-Part: set`): `{"group", "seq", "time", "device_timestamps", "data": {...}, "images": [...]}`;
2. one part per image (`X-Part: image`, `X-Stream`, `X-Seq`), as JPEG (default), PNG or raw (`?format=`; PNG and raw keep 16-bit depth).

Every part has a `Content-Length`. While the camera reconnects, a JSON status part (`X-Part: status`) is sent once a second and sets resume on the same connection. Each viewer holds one server thread, like video. `python test/live_client.py --show` displays the sets with detections drawn.

`test/capture_client.py` is a complete example: it lists streams, captures with retries, saves PNGs and metadata, and prints the depth and intrinsics.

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
- It's listed in `config/custom_pipelines.default.json`. **If you have your own `custom_pipelines.json` (in the [config folder](#configuration-files)), add** `"RGBD_PIPELINE": "camera.pipelines.rgbd.RGBD_PIPELINE"` to it, since that file replaces the default list.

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

## Writing a pipeline

**Full guide: [docs/PIPELINES.md](docs/PIPELINES.md).** It covers a quick start, how the server uses a pipeline, every field, two complete tested examples, testing steps and common pitfalls. Summary:

A pipeline is a `PipelineDefinition` (see `camera/pipeline_definition.py`) in an importable module, listed in `custom_pipelines.json` in the [config folder](#configuration-files):

```python
MY_PIPELINE = PipelineDefinition(
    name="my pipeline",
    build_fn=build,                  # (pipeline, device, **params) -> output_queues
    runtime_transform_fn=transform,  # (output_queues) -> {"img_out": {...}, "data": {...}, "timestamps": {...}} or None
    outputs={"rgb": {"kind": "color", "dtype": "uint8", "calibration": "CAM_A"}},  # or a function(output_queues)
    sync_groups={"main": ["rgb"]},   # streams returned together by /capture
    params={                         # settings: web page form + /configure "params" + /pipeline/params
        "fps": {"type": "int", "default": 10, "min": 1, "max": 30, "description": "frames per second"},
        "size": {"type": "size", "default": "1280x800", "choices": ["640x400", "1280x800"]},
        "colour_max": {"type": "int", "default": 1000, "live": True, "group": "Display"},
    },
    profiles={"fast": {"fps": 30, "size": "640x400"}},
    default_profile=None,
)
```
- Parameter types: `int`, `float` (with `min`/`max`), `bool`, `choice` (`choices`), `size` (`"WxH"`, passed to `build_fn` as a `(w, h)` tuple). Values arrive in `build_fn` as keyword arguments.
- `live: True` means the setting only affects metadata (e.g. a display range) and is applied without restarting. An `outputs` function taking `(output_queues, params)` receives the current values.
- `img_out` frames appear as streams, and `data` values appear under `/data`.
- Streams of a sync group must be returned **in the same `transform` call** (e.g. read from one `dai.node.Sync` message group).
- No server changes are needed.

## Plugins

**Full guide: [docs/PLUGINS.md](docs/PLUGINS.md)**: using plugins, the timelapse plugin, writing one (a complete tested example), the API reference, sharing with pip, and safety.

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

A plugin is a folder in `custom_plugins/` with a `PLUGIN = PluginDefinition(...)` and a `Plugin` subclass with `start()`, `stop()` and `status()`. It uses the camera only through its context (`ctx.latest_frame()`, `ctx.capture()`, `ctx.settings`, `ctx.data_dir`, ...), so server changes don't break it. The API is versioned (`campi_plugin.API_VERSION`).

Install scripts run from the Settings page as root via `sudo -n` (like the Wi-Fi and reboot features). Set `Environment=CAMPI_WEB_INSTALL=0` in `/etc/systemd/system/campi.service` to turn that off; the page then shows the commands to run yourself.

## Streaming (OBS, VLC, browsers, YouTube, Twitch)

`/video` is MJPEG: fine in a browser tab, but streaming tools want H.264. The `publish` plugin encodes one stream (by default the camera's selected stream) to H.264 with ffmpeg and sends it to:
- **MediaMTX** on the Pi, which serves it to any number of viewers: `rtsp://<pi>:8554/campi` (OBS Media Source, VLC), `http://<pi>:8889/campi` (WebRTC in a browser), `http://<pi>:8888/campi` (HLS);
- **streaming platforms**: YouTube, Twitch, Facebook, Kick, or any custom RTMP / SRT server, each with its own stream key. Turn on as many as you like: they all share one encode, so only your upload bandwidth limits how many.

Install once with `sudo bash plugins/publish/install.sh` (the panel shows what's missing until then), then use the **Publishing** panel on the web page, or the [plugin endpoints](#plugins) at `/plugins/publish`. The older `/publish`, `/publish/start` and `/publish/stop` still work.

The Pi 5 encodes in software: 720p30 costs roughly a third of one CPU core. Everything else (video, captures, live groups) keeps working while publishing. Details, OBS and platform steps, security notes and troubleshooting: [docs/STREAMING.md](docs/STREAMING.md).

## Supported V4L2 formats

USB cameras are read with OpenCV's V4L2 backend, which decodes:
- **MJPG / JPEG**: each frame is a separate JPEG image. **Recommended.** Webcams offer it at their full resolutions and frame rates, and it's cheap for a Pi.
- **Uncompressed pixel formats** such as YUYV, UYVY, NV12, YU12 and GREY. Bandwidth-heavy, so usually limited to low resolutions or frame rates over USB.

It **can't** decode compressed *video-stream* formats: H.264, H.265/HEVC, VP8/VP9, MPEG. In those, most frames only describe changes from earlier frames, so they need a video decoder, which this backend doesn't have. The server hides these formats in `/devices` and rejects them in `/configure`. If a camera's frames still turn out to be undecodable (an unusual format), the camera stops with `health.status = "error"` instead of reconnecting forever.

## Camera health and automatic reconnect

OAK cameras (and USB cameras) can crash, stall or drop off USB. The server handles this without a restart:

1. **Detect.** A camera counts as failed if the device raises an error (e.g. `X_LINK_ERROR`), or if no frame arrives for 5 s (15 s right after opening, since an OAK boots slowly).
2. **Never serve stale frames.** On failure, the camera drops its last frames. `/raw_frame` and `/lossless_frame` return `503` with `"camera reconnecting (last error: ...)"` until it is back. Every frame they do return carries an `X-Timestamp` header, so clients can also check freshness themselves. A single DepthAI stream that stops while the others continue is treated the same way.
3. **Reconnect.** The device is closed and reopened with the same settings (same device ID and pipeline, or the same V4L2 device, codec, resolution and fps). If reopening fails, the camera waits 1 s, 2 s, 4 s, ... up to 30 s between attempts, and keeps trying until it works or the camera is reconfigured.
4. **Report.** `/current_config` → `health` shows `status` (`starting`, `ok`, `reconnecting`, or `error` for a failure retrying can't fix, such as undecodable frames), the age of the last frame, the last error and how many times the camera has reconnected. The web page shows the status and refreshes it every 5 s. The log gets one line per failure and one when the camera recovers.

**For capture clients:** treat `503` as "try again shortly" (retry with a delay), and don't record an image when you don't get a `200`. Optionally, compare `X-Timestamp` with the time of the request.

The timings live in `camera/health.py` (`FRAME_TIMEOUT`, `STARTUP_TIMEOUT`, `BACKOFF_START`, `BACKOFF_MAX`).

**Saved camera at startup.** The last working configuration (`last_camera_config.json` in the [config folder](#configuration-files)) is restored in the background when the server starts. If that camera isn't connected yet (unplugged, still booting after a power cut, or the server restarted after a crash), the server keeps checking (every 2 s, slowing to every 30 s) and starts it as soon as it appears. Meanwhile frame endpoints return `503` with `"waiting for saved camera <id> to appear"`. Configuring a camera manually cancels the wait.

**depthai's own reconnect is turned off.** depthai v3 has a built-in reconnect that races with this one: when an OAK is unplugged, both try to close the device at once and depthai crashes with a segmentation fault, killing the server. `camera/__init__.py` sets `DEPTHAI_RECONNECT_TIMEOUT=0` before depthai is imported. Keep `import camera` as the first import in `app.py`.

**If the process crashes anyway.** A crash inside a native driver (depthai's C++ code, for example) can't be caught by Python and ends the process. Run the server under Gunicorn and systemd rather than `python3 app.py`. Gunicorn starts a new worker when one dies, and systemd restarts the service (`Restart=always`, `RestartSec=5`). In both cases, the saved camera is restored as soon as the device is available.

## Change log

See [CHANGES.md](CHANGES.md).

### Versioning
campi uses [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`. A new **major** version can break existing setups, clients or plugins (the change log says what to do); a **minor** version adds features and keeps everything working; a **patch** only fixes bugs. The version is in `campi_version.py`, in `GET /server` (`"version"`) and on Settings → Server. Releases are git tags (`v1.0.1`) with notes on the [Releases page](https://github.com/mohas95/campi_server/releases).

The plugin API has its own number (`campi_plugin.API_VERSION`, now 1), which changes only when plugins have to be updated.
