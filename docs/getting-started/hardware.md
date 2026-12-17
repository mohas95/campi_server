# What you need

campi runs on a Raspberry Pi next to the camera, as a service that starts on boot. You use it
from a browser on any computer, tablet or phone on the same network, or from your own scripts.

!!! photo "Photo to add: a campi setup"
    A Raspberry Pi with a USB webcam, and one with an OAK camera, as they're typically mounted.
    Save as `docs/assets/photos/setup-webcam.jpg` and `docs/assets/photos/setup-oak.jpg`.

## The computer

| | Supported | Notes |
|---|---|---|
| **Computer** | **Raspberry Pi 5** (what campi is mostly tested on) | A Pi 4 should work too; if you try one, [say how it went](https://github.com/mohas95/campi_server/issues). Any other 64-bit computer with Debian or Ubuntu works, for example for development. |
| **Operating system** | **Raspberry Pi OS 64-bit**, Bookworm (Debian 12) or Trixie (Debian 13) | Any Debian-based Linux with `apt`. The installer is tested on Ubuntu 24.04, ARM and x86, every time the code changes. |
| **64-bit** | required | campi uses DepthAI v3, which is only published for 64-bit ARM (and x86). On a 32-bit system, `pip` would install an older DepthAI that campi can't use. |
| **Python** | 3.10 or later | The installer uses the system's Python (3.11 on Bookworm, 3.13 on Trixie). |
| **Network** | Ethernet or Wi-Fi | The installer turns Wi-Fi power saving off, because it causes stutter. Settings → Wi-Fi joins a network from the browser. |
| **Storage** | the SD card, or a USB drive for timelapses | Point `CAMPI_DATA_DIR` at a drive ([Configuration files](../INSTALL.md#configuration-files)). The timelapse plugin pauses before the disk fills up. |
| **Power** | the Pi's official power supply | An OAK camera takes its power from the Pi's USB port. The [monitor plugin](../plugins/monitor.md) shows when the Pi is throttled for lack of power or heat. |

## Cameras

campi runs one camera at a time: a USB webcam or an OAK camera.

| Camera | What works | Details |
|---|---|---|
| **USB webcams** (V4L2) | Any webcam that offers **MJPG** (most do; recommended) or an uncompressed format such as YUYV | Cameras that only send H.264 or H.265 can't be decoded and aren't offered. [USB webcams](../CAMERAS.md#supported-v4l2-formats) |
| **Luxonis OAK cameras** (DepthAI v3) | All camera modules, colour and aligned depth in millimetres on models with a stereo pair (OAK-D, OAK-D Pro), and YOLO object detection on the camera | Mostly tested with an **OAK-D Pro**. Other models: [say how it went](https://github.com/mohas95/campi_server/issues). [OAK cameras](../CAMERAS.md#oak-cameras) |

!!! photo "Photo to add: supported cameras"
    A typical USB webcam and an OAK-D Pro side by side. Save as `docs/assets/photos/cameras.jpg`.

Connect an OAK camera to a **USB 3** port (blue on a Raspberry Pi) with a cable that supports
USB 3: depth and high frame rates need the bandwidth.

## For streaming (optional)

- **Encoding is done by the Pi's processor.** The Pi 5 has no hardware H.264 encoder, so 720p at
  30 fps takes about a third of one core, and 1080p most of one
  ([why](../STREAMING.md#why-h264-and-why-ffmpeg)).
- **Upload bandwidth** for each streaming platform you send to: 2.5 to 6 Mbit/s each.
- **Sound** (optional): a USB microphone, a USB sound card, or a webcam's built-in microphone.

## Next

[Install campi](../INSTALL.md), then go through the [First steps](first-steps.md).
