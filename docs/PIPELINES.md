# Writing DepthAI pipelines

A **pipeline** is how you add a new use case for an OAK camera to campi_server: RGB + depth for the plant rig, a pair of synchronised stereo images, a detector, a brightness monitor. You describe *what runs on the camera* and *what comes out of it*. The server does the rest, and **you don't change any server code**.

What the server does for every pipeline:

- runs it in a background thread, and reconnects automatically if the camera crashes or is unplugged;
- serves each image output as a stream: `/streams/<name>/frame` (PNG, raw, JPEG, NumPy) and `/streams/<name>/video` (MJPEG);
- returns synchronised outputs (images and data) together through `/capture` (npz or zip, with metadata and calibration);
- streams every synchronised set live through `/groups/<group>/live`, e.g. each frame with its own detections;
- serves non-image outputs as JSON through `/data`;
- shows your settings in the web page and accepts them through `/configure` and `/pipeline/params`, with validation, profiles, live changes and rollback;
- saves the configuration and restores it after a restart.

**Licensing:** your pipeline can use any licence, open or closed, as long as it uses campi only
through `camera/pipeline_definition.py` ([plugin exception](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md)). The
examples in this guide are under [MIT-0](https://spdx.org/licenses/MIT-0.html): copy them freely.

Contents:
1. [Quick start](#1-quick-start)
2. [How the server uses a pipeline](#2-how-the-server-uses-a-pipeline)
3. [The parts of a pipeline](#3-the-parts-of-a-pipeline)
4. [Example: synchronised stereo pair](#4-example-synchronised-stereo-pair)
5. [Example: data output and settings in the transform](#5-example-data-output-and-settings-in-the-transform)
6. [Testing a pipeline](#6-testing-a-pipeline)
7. [Rules and pitfalls](#7-rules-and-pitfalls)

---

## 1. Quick start

**1. Create a file in `custom_pipelines/`**, for example `custom_pipelines/my_pipeline.py`. That folder is git-ignored, so your own pipelines stay out of the repository. (Pipelines that ship with the server live in `camera/pipelines/`.)

**2. Write a build function, a transform function, and a `PipelineDefinition`:**

```python
import depthai as dai

from camera.pipeline_definition import PipelineDefinition
from camera.pipelines.sensor_utils import fit_to_sensor


def build(pipeline, device, size=(1280, 800), fps=10):
    cam = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    size = fit_to_sensor(device, dai.CameraBoardSocket.CAM_A, size, label="rgb")
    return {"rgb": cam.requestOutput(size=size, fps=fps).createOutputQueue()}


def transform(output_queues):
    msg = output_queues["rgb"].tryGet()
    if msg is None:
        return None
    return {"img_out": {"rgb": msg.getCvFrame()}}


MY_PIPELINE = PipelineDefinition(
    name="my pipeline",
    description="colour camera only",
    build_fn=build,
    runtime_transform_fn=transform,
    outputs={"rgb": {"kind": "color", "dtype": "uint8", "channels": 3, "calibration": "CAM_A"}},
    params={
        "size": {"type": "size", "default": "1280x800", "choices": ["640x400", "1280x800"]},
        "fps": {"type": "int", "default": 10, "min": 1, "max": 30},
    },
)
```

**3. Register it in `config/custom_pipelines.json`.** That file is also git-ignored, and if you've set `CAMPI_CONFIG_DIR` it lives in that folder instead (see [INSTALL.md → Configuration files](INSTALL.md#configuration-files)). When it exists, it **replaces** the built-in list `config/custom_pipelines.default.json`, so keep the built-in pipelines in it too:

```json
{
    "ALL_CAM_PIPELINE": "camera.pipelines.allCam.ALL_CAM_PIPELINE",
    "RGBD_PIPELINE": "camera.pipelines.rgbd.RGBD_PIPELINE",
    "MY_PIPELINE": "custom_pipelines.my_pipeline.MY_PIPELINE"
}
```

Each value is `<module path>.<variable name>`. The keys are only labels: the pipeline is known by its `name` (`"my pipeline"`), which is what `/configure` and the web page use.

**4. Restart the server.** The log shows which list was read (`Loading pipelines configuration found at: …`), then `Pipeline loaded: my pipeline`. If it shows `Failed to load pipeline MY_PIPELINE`, the next line has the Python error.

**5. Use it.** In the web page, pick the OAK, then `my pipeline`, then a stream, then Configure. Or through the API:

```bash
curl -X POST http://campi.local:5000/configure -H 'Content-Type: application/json' \
  -d '{"type":"depthai","device_id":"<device id>","pipeline":"my pipeline","output_stream":"rgb"}'
```

---

## 2. How the server uses a pipeline

```
 discovery (/devices, once per device)     build_fn on an opened device (not started)
                                            -> outputs -> stream names for the web page

 /configure, Apply settings, restore       validate params -> open device
                                            -> build_fn(pipeline, device, **params)
                                            -> pipeline.start()
                                            -> read calibration, outputs

 camera thread (loop)                      runtime_transform_fn(output_queues)
                                            -> frames / data / timestamps stored
                                            -> served by /streams, /capture, /data, video

 crash / unplug / no frames for 5 s         close device, wait (1, 2, 4 ... 30 s),
                                            open again and build_fn again with the same params
```

What follows from this:
- `build_fn` runs **every time** the pipeline starts: on Configure, on every settings change that isn't live, and after every reconnect. It also runs once at discovery, **unless `outputs` is a fixed dict**: then the stream names are known without building. Use a fixed dict when you can, especially when building is slow (e.g. a network downloading its model). Keep `build_fn` free of side effects that matter beyond the pipeline.
- `runtime_transform_fn` runs in a **tight loop**, roughly every millisecond when there's nothing to read. It must return quickly, and return `None` when there's nothing new.
- If the transform raises an exception, the server treats it as a device failure and reconnects. Raise only when the device is really broken.

---

## 3. The parts of a pipeline

```python
PipelineDefinition(
    name="...",                  # unique; used by /configure, /pipelines and the web page
    description="...",           # shown in /pipelines
    build_fn=...,                # creates nodes on the device
    runtime_transform_fn=...,    # turns device output into frames / data
    outputs=...,                 # describes each image stream
    sync_groups={...},           # outputs (images and/or data) from the same moment
    data_outputs={...},          # optional description of non-image outputs
    params={...},                # settings
    profiles={...},              # named presets of settings
    default_profile=None,        # profile applied when none is given
)
```

### 3.1 `build_fn(pipeline, device, **params) -> output_queues`

- `pipeline` is a `dai.Pipeline` already bound to `device`. Create nodes with `pipeline.create(dai.node.X)`.
- `device` is the open `dai.Device`. Use it to ask about the hardware, such as `device.getConnectedCameras()` or `device.getPlatform()`.
- Each declared setting arrives as a **keyword argument**, already validated: `int`, `float` and `bool` as Python values, `size` as a `(width, height)` tuple, `choice` as the chosen value. Give every argument a default.
- Return a dict with everything the transform needs, usually output queues (`some_output.createOutputQueue()`). You can add other entries, such as a `"_settings"` dict holding values the transform or `outputs` need (see [section 5](#5-example-data-output-and-settings-in-the-transform)).
- **Don't call `pipeline.start()`**; the server does.
- Request output sizes through `fit_to_sensor(device, socket, size)` from `camera/pipelines/sensor_utils.py`. Sensors differ (an OAK-D Pro's stereo cameras are 1280×800, its colour camera is much larger), and asking a sensor for a size it can't produce stops the whole pipeline from starting.

### 3.2 `runtime_transform_fn(output_queues) -> dict | None`

Return `None` when nothing new arrived. Otherwise:

```python
{
    "img_out":    {"stream name": numpy_array, ...},     # images -> /streams, /capture, video
    "data":       {"name": json_serialisable, ...},      # optional -> /data
    "timestamps": {"stream name": seconds, ...},         # optional device timestamps
}
```

- Read with `queue.tryGet()`, which doesn't block. `queue.get()` would stall the camera thread, and with it the reconnect watchdog.
- **Images:** colour as BGR `uint8` (`msg.getCvFrame()`), single-channel as 2-D arrays. `uint16` is fine, e.g. depth in mm via `msg.getFrame()`. PNG and raw formats keep the real values, and JPEG/video colour-code single-channel data for viewing.
- **Data:** any JSON-serialisable value (numbers, strings, lists, dicts). `/data` returns the latest value of each name with the time it arrived.
- **Timestamps:** `msg.getTimestamp().total_seconds()`. They end up in `/capture` metadata as `device_timestamp`.
- A stream that only appears now and then is fine. Each stream keeps its own latest frame.

### 3.3 `outputs`: describe each image stream

Either a dict, or a function `outputs(output_queues)` or `outputs(output_queues, params)` that returns one. Use a function when the description depends on how the pipeline was built (actual sizes) or on settings (a display range).

```python
outputs={
    "rgb":   {"kind": "color", "dtype": "uint8", "channels": 3, "calibration": "CAM_A"},
    "depth": {"kind": "depth", "dtype": "uint16", "channels": 1, "units": "mm",
              "range": [150, 1000], "aligned_to": "rgb", "calibration": "CAM_A"},
}
```

| Key | Used for |
|---|---|
| `kind` | `color`, `mono`, `depth`, `disparity`, … Information for clients |
| `dtype`, `channels`, `width`, `height` | Information for clients |
| `units` | e.g. `mm` |
| `range` | `[min, max]` colour scale for JPEG/video of single-channel streams. Without it, each frame is scaled to its own values |
| `calibration` | Camera socket (`CAM_A`, `CAM_B`, …) whose calibration `/calibration` and `/capture` report for this stream, at the stream's resolution |
| `undistorted` | `true` if lens distortion is already removed (`requestOutput(..., enableUndistortion=True)`) |
| `aligned_to` | Stream this one is pixel-aligned with |
| `description` | Free text |

The stream names in `outputs` are what clients ask for, so every name in `img_out` should be in `outputs`. A stream missing from `outputs` can't be requested.

### 3.4 `sync_groups`: outputs from the same moment

```python
sync_groups={"rgbd": ["rgb", "depth"]}            # two images
sync_groups={"det": ["rgb", "detections"]}        # an image and a data output
```

Members can be image streams (`img_out`) **and data outputs** (`data`). A group's members returned in the **same transform call** form one *matched set*:

- `/capture?streams=rgb,detections` returns the frame plus the detections of that exact frame (`"synchronized": true`). Images go in the file, data in `metadata["data"]`. A client calling `/capture` without `streams` gets the first group.
- `/groups/<group>/live` streams every matched set as it happens: a JSON part (`seq`, `time`, `data`, image names), then one part per image. `test/live_client.py` reads it.
- `/groups` lists each group's members, split into images and data, and its current rate.

A set only exists when **all** members arrive in the same call. If your detector runs slower than the camera, return frames on every call, and the frame plus its `detections` together on the calls where the detector produced a result. The live stream then runs at the detector's rate, while `/streams/rgb/video` keeps the full camera rate. **Return the data key even when it's empty** (`"detections": []`), otherwise a frame with nothing detected doesn't form a set.

For this to mean anything, the group's members must really be from one moment. Use a `dai.node.Sync` (or a detection network's passthrough output, which is exactly the frame it analysed) and return one message group per call:

```python
sync = pipeline.create(dai.node.Sync)
sync.setSyncThreshold(timedelta(seconds=1 / (2 * fps)))    # half a frame period
rgb_out.link(sync.inputs["rgb"])
stereo.depth.link(sync.inputs["depth"])
queues = {"sync": sync.out.createOutputQueue()}
...
group = queues["sync"].tryGet()          # a MessageGroup
rgb, depth = group["rgb"], group["depth"]
```

If a group's members arrive in separate calls, `/capture` falls back to the latest value of each and says `"synchronized": false`.

### 3.4b `data_outputs`: describe non-image outputs (optional)

```python
data_outputs={"detections": {"description": "objects found by the network",
                             "format": "list of {label, confidence, box: [xmin, ymin, xmax, ymax] normalised 0..1}"}}
```

Shown in `/streams` (`data_outputs`) and `/pipelines`, so clients know what they'll receive. It can also be a function `(output_queues[, params])`. Data members of sync groups are listed even without a description. Lists of dicts with a normalised `box` (like depthai's `ImgDetection`) are drawn by `test/live_client.py --show`.

### 3.5 `params` and `profiles`: settings

```python
params={
    "fps":    {"type": "int", "default": 10, "min": 1, "max": 30, "group": "Image",
               "description": "frames per second"},
    "size":   {"type": "size", "default": "1280x800", "choices": ["640x400", "1280x800"]},
    "mode":   {"type": "choice", "default": "fast", "choices": ["fast", "accurate"]},
    "filter": {"type": "bool", "default": True},
    "gain":   {"type": "float", "default": 1.0, "min": 0.0, "max": 4.0},
    "display_max_mm": {"type": "int", "default": 1000, "live": True, "group": "Display"},
},
profiles={
    "quick":  {"fps": 30, "size": "640x400", "mode": "fast"},
    "detail": {"fps": 5, "size": "1280x800", "mode": "accurate"},
},
default_profile="quick",
```

| Spec key | Meaning |
|---|---|
| `type` | `int`, `float`, `bool`, `choice`, `size` (`"WxH"` in the API, a `(w, h)` tuple in `build_fn`), `string` |
| `default` | In API form, so sizes as `"1280x800"` |
| `min`, `max` | For `int`/`float` |
| `choices` | For `choice`/`size` (also allowed for `string`) |
| `allow_empty`, `max_length`, `schemes`, `forbidden_chars` | For `string`: allow `""` (default no), maximum length (default 500), allowed URL schemes (e.g. `["rtsp", "http"]`), characters to reject |
| `pattern`, `pattern_hint` | For `string`: a regular expression the whole value must match (an empty value is still allowed with `allow_empty`), and the error message when it doesn't |
| `format` | For `string`: `"color"` makes it a colour (`#rrggbb`, checked), shown with a colour picker |
| `description` | Shown next to the input in the web page |
| `group` | Heading in the web page; settings are grouped in declaration order |
| `live` | `true` if the setting only affects descriptions/display. It's applied without restarting the pipeline, and `outputs(output_queues, params)` receives the new value |

- Values are validated before anything is touched. A bad value returns `400` with the reason.
- A setting that changes how the device is built (size, fps, modes) must **not** be `live`. The server restarts the pipeline for those, and rolls back if the new settings fail to start.
- Profiles are partial: they set only the settings they list, and the others keep their defaults (or, with `/pipeline/params`, their current values).
- The web page builds its settings panel from this declaration, with a profile dropdown, inputs per type, and "live" tags.

---

## 4. Example: synchronised stereo pair

The two stereo cameras as separate streams, captured at the same moment. This is useful for your own stereo processing, or to check the stereo cameras' focus and exposure.

`custom_pipelines/stereo_pair.py`:

```python
from datetime import timedelta

import depthai as dai

from camera.pipeline_definition import PipelineDefinition
from camera.pipelines.sensor_utils import fit_to_sensor


def build_stereo_pair(pipeline, device, size=(640, 400), fps=15):
    # Sync pairs messages whose timestamps are within half a frame of each other
    sync = pipeline.create(dai.node.Sync)
    sync.setSyncThreshold(timedelta(seconds=1 / (2 * fps)))

    for name, socket in (("left", dai.CameraBoardSocket.CAM_B),
                         ("right", dai.CameraBoardSocket.CAM_C)):
        cam = pipeline.create(dai.node.Camera).build(socket)
        out_size = fit_to_sensor(device, socket, size, label=name)
        cam.requestOutput(size=out_size, fps=fps).link(sync.inputs[name])

    # return everything the transform needs; the pipeline is started by the server
    return {"sync": sync.out.createOutputQueue()}


def stereo_pair_transform(output_queues):
    group = output_queues["sync"].tryGet()      # never block: return None if nothing new
    if group is None:
        return None
    left, right = group["left"], group["right"]
    return {
        "img_out": {"left": left.getCvFrame(), "right": right.getCvFrame()},
        "timestamps": {"left": left.getTimestamp().total_seconds(),
                       "right": right.getTimestamp().total_seconds()},
    }


STEREO_PAIR_PIPELINE = PipelineDefinition(
    name="stereo pair",
    description="left + right stereo cameras, synchronised",
    build_fn=build_stereo_pair,
    runtime_transform_fn=stereo_pair_transform,
    outputs={
        "left":  {"kind": "mono", "dtype": "uint8", "calibration": "CAM_B"},
        "right": {"kind": "mono", "dtype": "uint8", "calibration": "CAM_C"},
    },
    sync_groups={"pair": ["left", "right"]},
    params={
        "size": {"type": "size", "default": "640x400", "choices": ["640x400", "1280x800"],
                 "description": "output size of each camera"},
        "fps": {"type": "int", "default": 15, "min": 1, "max": 60, "description": "frames per second"},
    },
)
```

Register it as `"STEREO_PAIR": "custom_pipelines.stereo_pair.STEREO_PAIR_PIPELINE"`. Then:

```bash
curl -o pair.npz "http://campi.local:5000/capture"                 # left + right, same moment
curl "http://campi.local:5000/calibration"                         # intrinsics for CAM_B and CAM_C
```

---

## 5. Example: data output and settings in the transform

A colour stream plus a measurement (mean brightness) as data. It also shows how a **setting reaches the transform**: settings are passed to `build_fn`, so put the values the transform needs in the returned dict.

`custom_pipelines/brightness_monitor.py`:

```python
import depthai as dai

from camera.pipeline_definition import PipelineDefinition
from camera.pipelines.sensor_utils import fit_to_sensor


def build_brightness(pipeline, device, size=(1280, 800), fps=10, dark_threshold=40):
    cam = pipeline.create(dai.node.Camera).build(dai.CameraBoardSocket.CAM_A)
    size = fit_to_sensor(device, dai.CameraBoardSocket.CAM_A, size, label="rgb")
    return {
        "rgb": cam.requestOutput(size=size, fps=fps).createOutputQueue(),
        # settings the transform / outputs need travel in the same dict (not a queue)
        "_settings": {"size": size, "dark_threshold": dark_threshold},
    }


def brightness_transform(output_queues):
    msg = output_queues["rgb"].tryGet()
    if msg is None:
        return None
    frame = msg.getCvFrame()
    mean = float(frame.mean())                    # keep host-side work cheap: this runs per frame
    threshold = output_queues["_settings"]["dark_threshold"]
    return {
        "img_out": {"rgb": frame},
        "data": {"brightness": round(mean, 1), "is_dark": mean < threshold},
    }


def brightness_outputs(output_queues, params=None):
    w, h = output_queues.get("_settings", {}).get("size", (1280, 800))
    return {"rgb": {"kind": "color", "dtype": "uint8", "channels": 3, "width": w, "height": h,
                    "calibration": "CAM_A"}}


BRIGHTNESS_PIPELINE = PipelineDefinition(
    name="brightness monitor",
    description="colour stream plus its mean brightness as data",
    build_fn=build_brightness,
    runtime_transform_fn=brightness_transform,
    outputs=brightness_outputs,
    params={
        "size": {"type": "size", "default": "1280x800", "choices": ["640x400", "1280x800", "1920x1080"]},
        "fps": {"type": "int", "default": 10, "min": 1, "max": 30},
        "dark_threshold": {"type": "int", "default": 40, "min": 0, "max": 255,
                           "description": "mean brightness below which is_dark is true"},
    },
    profiles={"low power": {"size": "640x400", "fps": 2}},
)
```

```bash
curl http://campi.local:5000/data
# {"brightness": {"time": 1796683000.1, "value": 87.4}, "is_dark": {"time": 1796683000.1, "value": false}}
curl -X POST http://campi.local:5000/pipeline/params -H 'Content-Type: application/json' \
  -d '{"profile": "low power"}'
```

Note how `outputs` is a function here: it reports the size the pipeline *actually* used, which may be smaller than requested if the sensor couldn't produce it.

For a detector whose results must stay matched to their frames, read `camera/pipelines/yolo.py`. It pairs the network's passthrough frames with its detections by sequence number, returns `"detections": []` when nothing is found, and declares `sync_groups={"det": ["rgb", "detections"]}`.

For a complete, larger example, read `camera/pipelines/rgbd.py`. It aligns depth to colour, syncs both, branches on RVC2/RVC4, uses profiles, and has a live display range that `outputs(output_queues, params)` picks up.

---

## 6. Testing a pipeline

1. **Does it load?** Restart the server and look for `Pipeline loaded: <name>`, then `curl http://campi.local:5000/pipelines/<name>`. That shows your settings exactly as the web page will use them.
2. **Does it build?** `curl http://campi.local:5000/devices`. Your pipeline should appear under the OAK with its stream names. An empty list means `build_fn` failed during discovery; the log has a `Could not inspect pipeline` line with the reason.
3. **Does it run?** Configure it (web page or `/configure`), then:
   - `curl http://campi.local:5000/current_config`: `health.status` should become `ok` within a few seconds;
   - open `/streams/<name>/video` in a browser;
   - `curl -o f.png http://campi.local:5000/streams/<name>/frame`.
4. **Captures and data:**
   - `python test/capture_client.py --server http://campi.local:5000` prints the streams and sync groups, captures, and saves PNGs and metadata;
   - `curl http://campi.local:5000/data`.
5. **Settings:** change each setting in the web page. Live settings should say *applied instantly*, others *pipeline restarted*. A setting the device can't handle should say *previous settings restored*, never leave the camera off.
6. **Failure handling:** unplug the camera while it runs. The log should show `camera failure #1 …`, and after plugging back in, `camera recovered …`.

If `build_fn` raises during Configure, the error is returned to the web page or API, and the previous camera is restored. If the transform raises while running, the log shows `pipeline error: …` and the camera reconnects. A transform that raises *every time* will reconnect forever, so check the log.

---

## 7. Rules and pitfalls

**Rules:**

- **Never block in the transform.** Use `tryGet()`, not `get()`, and no `sleep`, network calls or disk writes. Heavy per-frame work on the Pi slows every stream; do it on the device (depthai nodes) or in a client.
- **Return `None` when nothing is new.** Returning the same frame again makes streams send duplicates.
- **Raise only for real device failures.** Any exception from the transform triggers a reconnect.
- **Fit sizes to the sensor** with `fit_to_sensor`. A size one sensor can't produce stops the whole pipeline.
- **Don't start the pipeline** in `build_fn`, and **don't keep state in module globals**. `build_fn` runs again on every restart and reconnect; carry state in the returned dict.
- **Declare every stream in `outputs`** with the same name as in `img_out`.
- **Synchronised streams must be returned in one transform call**, from one `Sync` message group.
- **Give every `build_fn` argument a default**, and make declared `params` names match the argument names.
- **Keep non-queue entries (like `_settings`) only in pipelines with their own transform.** The built-in `allCam` transform treats every entry of the dict as a queue.

**Pitfalls:**

| Symptom | Likely cause |
|---|---|
| `Failed to load pipeline` at startup | Import error in your module, or wrong path in `custom_pipelines.json` |
| Built-in pipelines disappeared | Your `config/custom_pipelines.json` doesn't list them; it replaces the default list |
| Pipeline listed with no streams in `/devices` | `build_fn` failed at discovery; check the `Could not inspect pipeline` log line |
| `No available sensor config available for requested output configurations` | An output size or fps the sensor can't produce; use `fit_to_sensor` and check `fps` limits |
| `/capture` says `"synchronized": false` | The group's members came from different transform calls; use a `Sync` node |
| Live group stream stalls when nothing is detected | The data key is missing on those calls; return it empty (`[]`) |
| Camera reconnects in a loop | The transform raises every call; check the `pipeline error` lines in the log |
| `400 unknown parameter` | The setting isn't declared in `params`, or the name is misspelled |
| A setting change does nothing | It's in `params`, but `build_fn` doesn't use the argument (or it's marked `live` but only `outputs` reads it) |
| Depth/mono previews flicker | No `range` in the stream's `outputs`, so each frame is scaled to itself |

**Reference files:**
- `camera/pipeline_definition.py`: the `PipelineDefinition` class, parameter types and validation.
- `camera/pipelines/allCam.py`: one stream per camera module, with a dynamic `outputs` function.
- `camera/pipelines/rgbd.py`: RGB + aligned depth, sync, profiles, live settings.
- `camera/pipelines/yolo.py`: on-camera detection network; frames paired with their detections (a data member of a sync group), `data_outputs`, `[]` when nothing is found.
- `camera/pipelines/sensor_utils.py`: `fit_to_sensor`.
- `test/capture_client.py`: capture client example.
- `test/live_client.py`: live sync-group client example (frames with their own data).
