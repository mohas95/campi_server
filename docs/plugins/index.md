# Plugins

Plugins add features on top of the camera, each with its own panel on the main page, its own
settings and endpoints, and an on/off switch. They only talk to the camera through campi's plugin
API, so a plugin can't take the camera down, and campi updates don't break plugins.

| Plugin | What it does | Reference | Guide |
|---|---|---|---|
| **Publishing** (`publish`) | H.264 to OBS, VLC and browsers (through MediaMTX), and live on YouTube, Twitch, Facebook, Kick or any RTMP / SRT server, with music or a microphone, and overlays of the song and the platforms' combined chat | [Settings](publish.md) | [Streaming](../STREAMING.md) |
| **Timelapse** (`timelapse`) | Saves the chosen streams, data and calibration every N seconds, and cleans up by age, size and free space | [Settings](timelapse.md) | [Timelapse](../PLUGINS.md#the-timelapse-plugin) |
| **Monitor** (`monitor`) | Records the frame rate, network, Wi-Fi and the Pi's health every minute: charts, daily CSV logs, warnings, optional Wi-Fi recovery | [Settings](monitor.md) | [Monitor](../PLUGINS.md#the-monitor-plugin) |

The **Settings** pages list every setting with its default and limits, what each plugin needs,
and how to install it. They're generated from the plugins' own code, so they always match the
version you're reading.

## Managing plugins

On **⚙ Settings → Plugins**:

- **Activate** a plugin to give it a panel on the main page; **Deactivate** hides it (its
  settings are kept).
- **▲ ▼** set the order of the panels.
- Each card lists what the plugin **needs** (ffmpeg, MediaMTX...), whether it's there, and the
  command that installs it. Buttons run the plugin's install script, with its output shown live.
- **Look for new plugins** picks up a plugin you added.

Then, in the plugin's panel on the main page: its settings, **Save settings**, **Start** and
**Stop**. A plugin that was running starts again after a restart or a reboot.

The full guide: [Using plugins](../PLUGINS.md#using-plugins).

## Adding plugins

- **Your own:** put its folder in `custom_plugins/` and press **Look for new plugins**. Writing
  one takes a few lines: [Writing a plugin](../PLUGINS.md#writing-a-plugin).
- **Someone else's**, shared on PyPI: install it into campi's Python environment
  (`venv/bin/pip install campi-...`) and press **Look for new plugins**.

Only add plugins you trust: they run with campi's permissions. Plugins can use any licence,
including closed ones, thanks to campi's [plugin exception](../project/license.md).
