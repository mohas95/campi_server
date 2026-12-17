# First steps

After [installing](../INSTALL.md), campi runs as a service. This page takes you from an empty page
to a working camera, and shows where everything is.

## Open campi

In a browser on the same network, open **`http://<pi-address>:5000`**. The installer prints the
address at the end; `http://<hostname>.local:5000` usually works too (for example
`http://campi.local:5000` if the Pi is called `campi`).

## Choose the camera

Plug the camera in, then use the row of menus under the video:

![The camera menus: device, format, resolution and frame rate, and the Configure button](../assets/screenshots/camera-controls.png){ .screenshot }

1. **Device**: the cameras campi found, with their type: `[v4l2]` for a USB webcam,
   `[depthai]` for an OAK camera.
2. For a **webcam**: the format (choose **MJPG**), the resolution and the frame rate. For an
   **OAK camera**: the pipeline (what runs on the camera, see
   [Cameras and pipelines](../CAMERAS.md)) and the stream to show.
3. **Configure**.

The line above the video shows what's running, for example
`Current: /dev/video0, MJPG, 1280x720 @ 15fps [ok]`. The `[ok]` is the camera's health: it
changes to `reconnecting` if the camera crashes or is unplugged, and back by itself when it
returns.

For an OAK camera, a **Pipeline settings** panel appears under the menus: a **Profile** (a set of
presets, such as `near` and `far` for depth) and each setting. **Apply settings** changes the
running pipeline; settings that can't change live restart it in a few seconds.

campi remembers the camera. After a reboot or a power cut it opens the same one with the same
settings, and waits for it if it isn't plugged in yet.

!!! note "If something doesn't work"
    - **No device in the list:** check the camera is plugged in, then reload the page. For an OAK
      camera that was plugged in before installing, unplug it and plug it back in (the installer
      added a rule that lets campi open it).
    - **Configure fails:** the message says why, and campi goes back to the previous camera. A
      webcam format that can't be decoded (H.264) isn't offered; choose MJPG.
    - **The page doesn't open:** on the Pi, `systemctl status campi` and
      `journalctl -u campi -n 50` show whether campi is running and why not.

## The plugins

Under the camera, each active plugin has a panel: its state, its settings, and **Start** /
**Stop**. Click a panel's heading to fold it away.

![The Timelapse panel on the main page: state, latest captures and settings](../assets/screenshots/timelapse-panel.png){ .screenshot }

Three plugins come with campi:

- **Monitor** is on from the start: it records the frame rate, the network and the Pi's health
  every minute, with charts. Useful when something gets slower after a few days.
- **Timelapse** saves pictures every few minutes, for example to follow plant growth.
- **Publishing** streams to OBS, VLC, browsers, YouTube, Twitch and others. It needs ffmpeg and
  MediaMTX: the installer adds them with `--with-streaming`, or the plugin's card on the
  Settings page installs them.

More about each: [Plugins](../plugins/index.md).

## The Settings page

**⚙ Settings**, at the top right, has three tabs:

- **Plugins**: switch plugins on or off, set the order of their panels, see what each needs and
  install it.
- **Wi-Fi**: join a network (the Pi restarts to switch to it).
- **Server**: campi's version, how long it has been running, and buttons to **restart campi** or
  **restart the Pi**.

![Settings → Plugins: each plugin with its state, what it needs, and buttons to install it](../assets/screenshots/settings-plugins.png){ .screenshot }

Wi-Fi, the restart buttons and installing from the page need
[passwordless sudo](../INSTALL.md#passwordless-sudo); without it, those buttons say why they're
unavailable and everything else works.

## Get a picture from code

Everything the page does is also in the [HTTP API](../API.md). From any computer on the network:

```bash
curl -o frame.png http://campi.local:5000/streams/default/frame          # lossless snapshot
curl -o cap.npz  "http://campi.local:5000/capture"                       # synchronised set, with metadata
curl http://campi.local:5000/current_config                               # the camera and its health
```

!!! warning "campi has no login yet"
    Anyone who can reach port 5000 can view the camera and change every setting. Use campi on a
    network you trust: see [Security](../project/security.md).
