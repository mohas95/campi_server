---
hide:
  - navigation
---

# campi

**campi turns a Raspberry Pi and a USB webcam or Luxonis OAK camera into a reliable, scriptable
camera server.** Watch it live in the browser, get lossless and depth captures over a simple HTTP
API, stream to OBS, YouTube or Twitch, and extend it with plugins. It is built to run unattended
for weeks: a crashed or unplugged camera reconnects by itself, and after a power cut everything
comes back on its own.

<div class="video-embed">
  <iframe src="https://www.youtube-nocookie.com/embed/qfro373zMkI" title="campi demo video"
          loading="lazy" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen
          referrerpolicy="strict-origin-when-cross-origin"></iframe>
</div>

<div class="grid cards" markdown>

-   :material-rocket-launch-outline: **Get started**

    ---

    What you need, the one-command install, and your first camera in the browser.

    [:octicons-arrow-right-24: What you need](getting-started/hardware.md)

-   :material-camera-outline: **Cameras and pipelines**

    ---

    USB webcams, OAK cameras with colour and depth in millimetres, YOLO detection on the camera,
    and your own pipelines.

    [:octicons-arrow-right-24: Cameras](CAMERAS.md)

-   :material-api: **Use it from code**

    ---

    PNG snapshots, raw NumPy arrays, synchronised captures with metadata and calibration, live
    streams of matched frames and data.

    [:octicons-arrow-right-24: HTTP API](API.md)

-   :material-broadcast: **Streaming**

    ---

    H.264 to OBS, VLC and browsers, and live on YouTube, Twitch, Facebook or Kick, with music or a
    microphone, the Pi 4's hardware encoder, and overlays of the song playing and all the
    platforms' chats combined.

    [:octicons-arrow-right-24: Streaming](STREAMING.md)

-   :material-puzzle-outline: **Plugins**

    ---

    Timelapses, health monitoring, streaming, or whatever you write: each with its own panel,
    settings and endpoints.

    [:octicons-arrow-right-24: Plugins](plugins/index.md)

-   :material-wrench-outline: **Build on it**

    ---

    Write a pipeline or a plugin, run the tests, contribute.

    [:octicons-arrow-right-24: Developers](developers/index.md)

</div>

## How it fits together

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

The camera manager owns the camera and keeps it healthy. Everything else reads from it: the web
page, the API and the plugins. So a plugin, a viewer or a crashed script can never take the
camera down with it.

## Where to start

- **Setting up a Pi:** [What you need](getting-started/hardware.md), then
  [Install](INSTALL.md) and [First steps](getting-started/first-steps.md).
- **Getting frames into your code:** the [HTTP API](API.md). Ready-made Python clients are in
  the repository's [`test/`](https://github.com/mohas95/campi_server/tree/main/test) folder.
- **Going live:** [Streaming](STREAMING.md).
- **Adding a feature:** [Writing a plugin](PLUGINS.md#writing-a-plugin) or
  [writing a pipeline](PIPELINES.md).

!!! tip "Which version is this?"
    The menu next to the title switches between versions of this documentation. **latest** is
    the newest release, and matches a Pi updated to it; **dev (unreleased)** is the code on
    `main`, including changes not released yet. campi shows its own version on
    ⚙ Settings → Server.

campi is free software under the GNU GPL v3, with a plugin exception: plugins and pipelines can
use any licence ([Licence](project/license.md)). Created by Mohamed Debbagh
([@mohas95](https://github.com/mohas95)).
