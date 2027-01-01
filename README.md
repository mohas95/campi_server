<div align="center">

# CamPi

**Turn a Raspberry Pi and a USB webcam or Luxonis OAK camera into a reliable, scriptable camera server.**

Live video in the browser, lossless and depth captures over a simple HTTP API, and streaming to OBS, YouTube or Twitch, built to run unattended for weeks and easy to extend with plugins.

[![Release](https://img.shields.io/github/v/release/mohas95/campi_server?color=2ea44f)](https://github.com/mohas95/campi_server/releases)
[![Tests](https://github.com/mohas95/campi_server/actions/workflows/tests.yml/badge.svg)](https://github.com/mohas95/campi_server/actions/workflows/tests.yml)
[![Documentation](https://img.shields.io/badge/docs-mohas95.github.io%2Fcampi__server-3c73e9)](https://mohas95.github.io/campi_server/)
[![License: GPL v3 + plugin exception](https://img.shields.io/badge/license-GPL%20v3%20%2B%20plugin%20exception-blue)](#-license-and-credits)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](docs/INSTALL.md#manual-install)
[![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi-OS%20%7C%20Debian-C51A4A?logo=raspberrypi&logoColor=white)](docs/INSTALL.md)
[![OAK cameras](https://img.shields.io/badge/Luxonis%20OAK-DepthAI%20v3-6f42c1)](docs/CAMERAS.md)
[![Plugin API v1](https://img.shields.io/badge/plugin%20API-v1-orange)](docs/PLUGINS.md)

[▶ Demo video](https://youtu.be/qfro373zMkI) · [📖 Documentation](https://mohas95.github.io/campi_server/) · [Quick start](#-quick-start) · [Platforms](#-supported-platforms) · [Features](#-features) · [How it works](#-how-it-works) · [Docs](#-documentation) · [Plugins](#-plugins) · [Contributing](#-contributing)

</div>

---

## Why campi?

You have a Pi and a camera, and you want to **see it, record from it and use its frames in your own code** without babysitting it. campi gives you:

- **A web page** to pick the camera, the format and the pipeline, watch it live and change settings.
- **An HTTP API** that hands your scripts exactly what they need: a PNG, a raw NumPy array, 16-bit depth in millimetres, or a synchronised set of frames with their metadata.
- **Reliability for unattended rigs.** A crashed or unplugged camera reconnects by itself, stale frames are never served, a 24/7 livestream keeps picture and sound in step and restarts itself if it gets stuck, and after a power cut everything comes back on its own.
- **Plugins** for everything else: streaming, timelapses, health monitoring, or whatever you write.

It's made for lab and field setups (plant and animal experiments, timelapses, a livestream of a garden or a hive), and it's just as happy on a desk.

**See it in action:**

<a href="https://youtu.be/qfro373zMkI" title="Watch the campi demo on YouTube"><img src="https://img.youtube.com/vi/qfro373zMkI/maxresdefault.jpg" alt="campi demo video: click to watch on YouTube" width="360"></a>

## 🚀 Quick start

On a Raspberry Pi (or any Debian-based Linux), as the user that should run campi:

```bash
git clone https://github.com/mohas95/campi_server.git && cd campi_server
sudo bash scripts/install.sh            # add --with-streaming for OBS / YouTube / Twitch
```

Open **`http://<pi-address>:5000`**, pick your camera and press **Configure**. That's it: campi now starts on boot.

- **Update:** `git pull && sudo bash scripts/install.sh`
- **A specific release:** add `--branch v1.2.1` to `git clone`
- **Everything the installer does, manual install, running without the service:** [docs/INSTALL.md](docs/INSTALL.md)

## 💻 Supported platforms

| | |
|---|---|
| **Computer** | **Raspberry Pi 5** (what campi is mostly tested on). A Pi 4 should work too: [tell us](https://github.com/mohas95/campi_server/issues) how it goes. Any 64-bit Debian or Ubuntu computer works, for example for development. |
| **Operating system** | **Raspberry Pi OS 64-bit**, Bookworm (Debian 12) or Trixie (Debian 13), or another Debian-based Linux. The installer is tested on Ubuntu 24.04, ARM and x86, on every change. |
| **32-bit** | Not supported: campi uses DepthAI v3, which is only published for 64-bit. |
| **Python** | 3.10 or later. The installer uses the system's (3.11 on Bookworm, 3.13 on Trixie). |
| **USB webcams** | Any webcam with **MJPG** (recommended) or an uncompressed format such as YUYV. Cameras that only send H.264 or H.265 can't be decoded. |
| **OAK cameras** | Luxonis OAK cameras with DepthAI v3, mostly tested with an **OAK-D Pro**. Depth needs a model with a stereo pair (OAK-D, OAK-D Pro). Connect it to a USB 3 port. |
| **Streaming** | H.264 is encoded by the Pi's hardware encoder where there is one (Pi 4), otherwise by the processor (the Pi 5 has no hardware encoder): 720p at 30 fps takes about a third of one core. |

Details, including power, storage and network: [What you need](https://mohas95.github.io/campi_server/latest/getting-started/hardware/).

## 🧩 Features

<table>
<tr>
<td width="50%" valign="top">

**📸 Cameras**
- USB webcams (V4L2): pick codec, resolution and fps
- Luxonis OAK cameras (DepthAI v3) running **pipelines**:
  - every camera module
  - colour + aligned **depth in mm** (`rgbd`)
  - **YOLO object detection** on the camera (`yolo coco`)
  - your own, without touching the server
- Pipeline settings and profiles in the page or the API, applied live where possible

</td>
<td width="50%" valign="top">

**🔌 Data API**
- Live MJPEG of any stream, one shared encode for all viewers
- Single frames as lossless PNG (16-bit depth stays 16-bit), raw bytes, JPEG or `.npy`
- **Synchronised captures** of several streams plus data, metadata and calibration (`.npz` / `.zip`)
- Live streams of matched sets, e.g. each frame with its own detections
- Clear JSON errors and HTTP codes your scripts can rely on

</td>
</tr>
<tr>
<td valign="top">

**📡 Streaming** (publish plugin)
- H.264 to **OBS, VLC and browsers** (RTSP, WebRTC, HLS) through MediaMTX
- Go live on **YouTube, Twitch, Facebook, Kick** or any RTMP / SRT server, several at once from one encode
- Sound: a looping **music playlist**, a **USB microphone**, or both
- **Overlays** on the video: the song that's playing, and the **YouTube, Twitch, Kick and Facebook chats combined**
- Uses the **Pi 4's hardware H.264 encoder** when there is one, software otherwise
- Keeps broadcasting through camera reconnects; stream keys stay private

</td>
<td valign="top">

**🛡️ Built to run unattended**
- Automatic reconnect with backoff when a camera crashes, stalls or is unplugged
- The last camera is restored after a reboot, waiting for it if needed
- A failed change rolls back to the previous camera
- **Monitor** plugin: frame rate, Wi-Fi, network, temperature and throttling, with charts and CSV logs
- One-command installer, systemd service, restart campi or the Pi from the page

</td>
</tr>
</table>

## 🛠 How it works

```mermaid
flowchart LR
    subgraph cams [Cameras]
        W[USB webcam<br/>V4L2]
        O[OAK camera<br/>DepthAI pipelines]
    end
    subgraph campi [campi on the Pi]
        C[Camera manager<br/>health + reconnect]
        A[Web page + HTTP API]
        subgraph plugins [Plugins]
            PUB[publish]
            T[timelapse]
            MON[monitor]
        end
    end
    W --> C
    O --> C
    C --> A
    C --> plugins
    A --> B[Browser]
    A --> S[Your scripts<br/>curl, Python]
    PUB --> M[MediaMTX] --> V[OBS, VLC, browsers]
    PUB --> YT[YouTube, Twitch, ...]
    T --> D[(images on disk)]
    MON --> L[(charts, CSV logs)]
```

The camera manager owns the camera and keeps it healthy. Everything else reads from it: the web page, the API, and the plugins. That's why a plugin, a viewer or a crashed script can never take the camera down with it.

## 🐍 Use it from code

```bash
curl -o frame.png http://campi.local:5000/streams/default/frame           # lossless snapshot
curl -o cap.npz  "http://campi.local:5000/capture?streams=rgb,depth"       # synchronised set
curl http://campi.local:5000/current_config                                # camera + health
```

```python
import io, json, numpy as np, requests

r = requests.get("http://campi.local:5000/capture?streams=rgb,depth")
z = np.load(io.BytesIO(r.content), allow_pickle=False)
rgb, depth = z["rgb"], z["depth"]              # depth: uint16, millimetres, aligned to rgb
meta = json.loads(str(z["metadata"]))          # timestamps, calibration, camera
```

Every endpoint: [docs/API.md](docs/API.md). Ready-made clients are in [`test/`](test/).

## 🔌 Plugins

Plugins add features on top of the camera, each with its own panel, settings, endpoints and on/off switch. Manage them on the **⚙ Settings** page: activate, reorder, check what they need and install it from the browser.

| Plugin | What it does |
|---|---|
| **publish** | H.264 streaming to OBS / VLC / browsers and YouTube, Twitch, Facebook, Kick, custom servers, with music and microphone sound · [guide](docs/STREAMING.md) |
| **timelapse** | saves chosen streams, data and calibration every N seconds, with clean-up by age, size and free space · [guide](docs/PLUGINS.md#the-timelapse-plugin) |
| **monitor** | samples frame rate, network, Wi-Fi and Pi health every minute: charts, warnings, daily CSV logs, optional Wi-Fi auto-recovery · [guide](docs/PLUGINS.md#the-monitor-plugin) |

**Write your own** in a few lines. Drop a folder into `custom_plugins/`, or share it on PyPI:

```python
from campi_plugin import Plugin, PluginDefinition

class Hello(Plugin):
    def start(self): ...                       # start your work (in a thread)
    def stop(self): ...                        # and stop it
    def status(self, host):
        return {"summary": "all good"}         # shown in the plugin's panel

PLUGIN = PluginDefinition(name="hello", title="Hello", create=Hello,
                          settings={"interval_s": {"type": "int", "default": 10, "min": 1}})
```

Plugins only talk to the camera through a small, versioned API (`ctx.latest_frame()`, `ctx.capture()`, `ctx.settings`...), so server updates don't break them. A complete, tested example and the full reference: [docs/PLUGINS.md](docs/PLUGINS.md).

## 📚 Documentation

The full documentation is at **[mohas95.github.io/campi_server](https://mohas95.github.io/campi_server/)**: these guides, plus
what you need, first steps, updating, every plugin setting, and one version of the docs per
release. The guides, if you're reading on GitHub:

| Guide | What's in it |
|---|---|
| [**Install and run**](docs/INSTALL.md) | the installer, manual install, passwordless sudo, configuration files, running as a service |
| [**Cameras and pipelines**](docs/CAMERAS.md) | supported webcams, the built-in OAK pipelines, pipeline settings, health and reconnect |
| [**HTTP API**](docs/API.md) | every endpoint, with examples |
| [**Writing a pipeline**](docs/PIPELINES.md) | run your own code on an OAK camera |
| [**Plugins**](docs/PLUGINS.md) | using, writing and sharing plugins; timelapse and monitor |
| [**Streaming**](docs/STREAMING.md) | OBS, VLC, browsers, YouTube, Twitch, music, microphone |
| [**Change log**](CHANGES.md) | what changed in each version |
| [**Releasing**](RELEASING.md) | releasing a version, the automatic tests and the documentation site (maintainers) |

## 🗺 Roadmap

- [ ] **Login and access control** (today campi trusts its network: see [SECURITY.md](SECURITY.md))
- [ ] Hardware H.264 encoding on OAK cameras (much less Pi CPU when streaming)
- [ ] Lighter per-viewer video (`?quality=`, `?fps=`, `?width=`) for more simultaneous viewers
- [ ] Live camera controls without a restart (exposure, focus, IR projector)
- [ ] Several published streams at once (e.g. colour and depth)

Ideas and votes are welcome in [Issues](https://github.com/mohas95/campi_server/issues).

## 🤝 Contributing

Contributions of every size are welcome: a bug report from your hardware, a docs fix, a new pipeline or a plugin. Especially useful right now:

- **Testing on other hardware:** Raspberry Pi 4, other OAK models, other webcams. Tell us what works.
- **Plugins:** motion detection, MQTT / Home Assistant, cloud upload, notifications...
- **Pipelines:** other models and camera setups for OAK cameras.

Read [CONTRIBUTING.md](CONTRIBUTING.md) to get set up. If campi is useful to you, a ⭐ helps other people find it.

## 🔢 Versioning

campi uses [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`. A **major** version can break existing setups, clients or plugins (the change log says what to do), a **minor** version adds features and keeps everything working, and a **patch** only fixes bugs. The running version is on ⚙ Settings → Server and in `GET /server`. Releases are git tags (`v1.0.2`) with notes on the [Releases page](https://github.com/mohas95/campi_server/releases). The plugin API has its own number (`campi_plugin.API_VERSION`, now 1), which only changes when plugins have to be updated.

## 📄 License and credits

campi is free software under the [GNU GPL v3](LICENSE) (or later), with a **[plugin exception](PLUGIN-EXCEPTION.md)**:

- **campi itself stays open.** Anyone who distributes a modified campi must share its source under the GPL.
- **Plugins and pipelines can use any licence**, open or closed, free or paid, as long as they work with campi only through its plugin and pipeline APIs.
- **The examples in the docs** are also under [MIT-0](https://spdx.org/licenses/MIT-0.html): copy them freely as the start of your own plugin.

If you use campi in research, GitHub's **"Cite this repository"** button (from [CITATION.cff](CITATION.cff)) gives you a ready-made citation.

Created by **Mohamed Debbagh** ([@mohas95](https://github.com/mohas95)).

Built on [Flask](https://flask.palletsprojects.com), [OpenCV](https://opencv.org), [Luxonis DepthAI](https://github.com/luxonis/depthai-core), [FFmpeg](https://ffmpeg.org) and [MediaMTX](https://github.com/bluenviron/mediamtx). Thank you to their authors.
