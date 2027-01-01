# Plugins

Plugins add features that work with the camera's output: publishing a stream, recording a
timelapse, uploading captures, reacting to detections... **Pipelines** decide what runs on the
camera ([PIPELINES.md](PIPELINES.md)). **Plugins** decide what the server does with what comes
out.

Three plugins ship with campi:

| Plugin      | What it does | Guide |
|-------------|--------------|-------|
| `publish`   | One stream as H.264 to OBS / VLC / browsers (via MediaMTX) and to YouTube, Twitch, Facebook, Kick or any RTMP / SRT server | [STREAMING.md](STREAMING.md) |
| `timelapse` | Saves the selected streams, data and metadata every N seconds, with clean-up | [below](#the-timelapse-plugin) |
| `monitor`   | Records the camera's frame rate, the network, the Pi's health and campi's resources every minute, with charts and daily logs | [below](#the-monitor-plugin) |

**Contents:** [Using plugins](#using-plugins) · [The timelapse plugin](#the-timelapse-plugin) ·
[The monitor plugin](#the-monitor-plugin) ·
[Writing a plugin](#writing-a-plugin) · [Reference](#reference) ·
[Sharing a plugin (pip)](#sharing-a-plugin-pip) · [Rules and safety](#rules-and-safety)

---
## Using plugins

### Settings page: managing plugins
Open **⚙ Settings** (top right of the main page, or `http://<pi>:5000/settings`) and go to the
**Plugins** tab. It lists every plugin found, with:

![Settings → Plugins: each plugin with its state, what it needs, and its install buttons](assets/screenshots/settings-plugins.png)

- **Active / inactive.** Active plugins have a panel on the main page and can be started there.
  Inactive plugins are hidden, never run, and their endpoints are off; their settings are kept.
  **Activate** and **Deactivate** take effect immediately. Deactivating a running plugin stops it.
  Built-in plugins start active. Plugins you add (`custom_plugins/`, pip) start **inactive**, so
  nothing new runs until you decide.
- **▲ ▼** (top right of each card): the order of the panels on the main page. It's saved on the
  Pi (`plugins.json`), so every browser sees the same order. New plugins go at the end.
- **Requirements**: what the plugin needs outside Python (✓ found, ✗ missing), with the fix.
- **Install buttons**, if the plugin has an install script (e.g. publish: *Install / update*,
  *Install ffmpeg only*, *Remove MediaMTX*). After a confirmation it runs the script as root and
  shows its output live. The requirements are re-checked as soon as it finishes. See
  [Install scripts from the web page](#install-scripts-from-the-web-page).
- **Look for new plugins**: picks up a plugin folder you just added, or a package you just
  pip-installed, without restarting the server. It also retries plugins that failed to load, so
  you can fix one and try again.
- Plugins that failed to load, with their error.

The **Wi-Fi** tab (`/settings#wifi`) is where the Wi-Fi setup is now. Joining a network restarts
the Pi, as before.

The **Server** tab (`/settings#server`) has **Restart campi**, for after updating a plugin (see
[INSTALL.md](INSTALL.md#restarting-from-the-web-page)).

### Main page: using a plugin
Every active plugin gets a panel on the main page. The panel is generated from the plugin's settings,
the same way pipeline settings are. It shows:
- the plugin's **state** and a one-line summary;
- a **setup box** instead of the settings when something it needs isn't installed. The box says
  what's missing and links to Settings to install it (or gives the command to run). Start is
  disabled until then, and the box goes away by itself once it's installed;
- a **heads-up** for optional things that are missing (e.g. MediaMTX for publishing);
- its own status display, if the plugin has one (destination states and viewer links for
  publishing, latest images for timelapse);
- **Save settings**, **Start** (saves, then starts) and **Stop**.

Click a panel's title (▾) to **fold** it to one line (▸) that still shows its state and summary,
e.g. `running · 12 fps · big-ping loss 0%`. Click again to unfold. The pipeline settings panel
folds the same way. Which panels are folded is remembered in each browser (local storage), so a
phone and a laptop can differ. Folded plugins keep running; folding only hides the panel.

On/off is remembered: a plugin that was running starts again after a reboot.

### Install scripts from the web page
Programs like ffmpeg need root to install. The server runs install scripts with `sudo -n` (no
password prompt), as the Wi-Fi and reboot features already do. The Plugins tab says whether it
works on your Pi; if it doesn't, it shows the command to run in a terminal instead. Fresh installs
of Raspberry Pi OS 6.2 or later have passwordless sudo off by default: see
[Passwordless sudo](INSTALL.md#passwordless-sudo) to turn it on.

- Only the script the plugin declares can run, only with the arguments of its buttons, and only
  one install at a time. The output is kept (last 3000 lines) until the next run. Scripts are
  stopped after 30 minutes.
- Only plugin scripts **inside the plugin's own folder** are run.
- To turn this off, add `Environment=CAMPI_WEB_INSTALL=0` to `/etc/systemd/system/campi.service`
  and restart campi. The page then shows the commands to run yourself.
- If your user needs a password for sudo, you can allow just the install scripts without one:
  ```bash
  echo 'pi ALL=(root) NOPASSWD: /bin/bash /home/pi/campi_server/plugins/publish/install.sh *' | sudo tee /etc/sudoers.d/campi-install
  sudo chmod 440 /etc/sudoers.d/campi-install
  ```

### API
| Endpoint | Method | |
|---|---|---|
| `/plugins` | GET | all plugins: name, title, source, version, active, loaded, enabled, running, state, ready, error; plus `web_install` (can install scripts run from the web page, and why not) |
| `/plugins/rescan` | POST | look for new plugins (and retry failed ones); returns `new` |
| `/plugins/<name>/activate`, `/plugins/<name>/deactivate` | POST | show / hide the plugin (create it and its endpoints / stop and remove them) |
| `/plugins/<name>/move` | POST | `{"position": n}`: move it in the display order (0 = first; past the end = last) → the reordered list. `400` if `position` isn't a number |
| `/plugins/<name>/install` | POST | `{"action": "Install / update"}`: run the plugin's install script → `202` with the job. `409` if another install is running or installing from the web is off |
| `/plugins/<name>/install` | GET | the last install run: `state` (running, succeeded, failed), `exit_code`, `log` |
| `/plugins/<name>` | GET | everything about one plugin: `settings`, `settings_spec`, `secrets_set` (secrets are never returned), `requirements`, `status`, ... |
| `/plugins/<name>` | POST | `{"settings": {...}, "secrets": {...}, "enabled": true/false}`, any part. Invalid → `400` and nothing changes. Inactive plugin, or switching on while a required program is missing → `409` (with `requirements`) |
| `/plugins/<name>/start`, `/plugins/<name>/stop` | POST | switch on / off |
| `/plugins/<name>/...` | | the plugin's own endpoints (e.g. `/plugins/timelapse/latest`) |

```bash
curl http://<pi>:5000/plugins
curl -X POST http://<pi>:5000/plugins/timelapse -H 'Content-Type: application/json' \
     -d '{"settings": {"streams": "rgb,depth", "interval_s": 600}, "enabled": true}'
```
`/current_config` includes a short `plugins` summary (enabled, running, state of each).

### Where things are stored
| What | Where |
|---|---|
| which plugins are active, and their order | `<config folder>/plugins.json` |
| settings and on/off | `<config folder>/plugins/<name>/settings.json` |
| secrets (keys, passwords) | `<config folder>/plugins/<name>/secrets.json`: readable only by the server's user (mode 600), never returned by the API |
| files a plugin produces | `<data folder>/<name>/`: `data/` in the repository, or `$CAMPI_DATA_DIR` |

The config folder is `config/` or `$CAMPI_CONFIG_DIR` ([INSTALL.md](INSTALL.md#configuration-files)).
All of these are git-ignored. On an SD card, consider pointing `CAMPI_DATA_DIR` at a USB drive
for long timelapses:
```ini
Environment=CAMPI_DATA_DIR=/media/pi/usbdrive/campi_data
```

---
## The timelapse plugin

Saves a capture every `interval_s` seconds, e.g. to follow plant growth over weeks. Each capture
is like `GET /capture`: the chosen streams from the same moment (synchronised when they're in a
sync group), data outputs such as detections, and metadata with lens calibration.

![The Timelapse panel: its state, what's on disk, the latest capture and the settings](assets/screenshots/timelapse-panel.png)

| Setting | Default | |
|---|---|---|
| `streams` | `default` | streams and/or data outputs, comma-separated, e.g. `rgb,depth` or `rgb,detections` |
| `format` | `png` | `png`: lossless, depth stays 16-bit millimetres (for measuring). `jpg`: small, depth colour-coded (for viewing) |
| `interval_s` | `300` | seconds between captures |
| `keep_days` | `0` | delete captures older than this; `0` = keep all |
| `max_size_gb` | `0` | delete the oldest captures beyond this total; `0` = no limit |
| `min_free_gb` | `1` | don't save while the disk has less free space than this (the state shows "paused") |

All settings apply immediately, without a restart. Changing the interval moves the next capture
to one new interval after the last one.

Files:
```
data/timelapse/
    2026-12-07/
        143000_rgb.png      one image per stream
        143000_depth.png
        143000.json         capture time, camera, stream descriptions, data, calibration, file names
```
Clean-up only touches files with these names, so anything else you put in the folder stays.
If the camera is reconnecting, that capture is skipped (state "waiting for camera") and the next
one happens on schedule.

Endpoints:
| Endpoint | |
|---|---|
| `GET /plugins/timelapse/latest?stream=rgb` | JPEG preview of the latest capture (depth colour-coded) |
| `GET /plugins/timelapse/sets?limit=50` | the latest capture sets, newest first, with their file names |
| `GET /plugins/timelapse/files/<day>/<file>` | download one saved file |

Downloading the newest set from another computer:
```python
import requests
base = "http://<pi>:5000/plugins/timelapse"
latest = requests.get(f"{base}/sets", params={"limit": 1}).json()["sets"][0]
for f in latest["files"]:
    open(f.replace("/", "_"), "wb").write(requests.get(f"{base}/files/{f}").content)
```

---
## The monitor plugin

Records how things are doing every minute, so problems that build up over hours (a network
that gets slow after a day, a camera losing frames, heat, a process that grows) show up as a
line on a chart instead of a guess. It's on by default.

![The Monitor panel: the latest values, six hours of charts, and the settings](assets/screenshots/monitor-panel.png)

**What it records:**
| Group | Values |
|---|---|
| Camera | **frame rate actually delivered** by the selected stream (average since the last sample), status, reconnects |
| Network | **sending / receiving** (Mbit/s), **large-ping loss and time** to your router, Wi-Fi signal, link speed, **retried / failed packets**, power saving |
| Pi | temperature, **throttling flags** (power supply / heat), CPU clock, load, free memory and disk |
| campi | threads, memory, open files, open connections, and the memory of the stream's **ffmpeg** and of **MediaMTX** |

**The large-ping test** sends five 1400-byte pings to your router each sample. A link that passes
small packets but loses large ones (fast `ping`, slow downloads) shows up here as loss, even
though a normal ping looks fine.

**The panel** shows:
- the current values;
- charts over 1, 6, 24 or 48 hours;
- warnings when something looks wrong: throttling, heat, weak signal, power saving on, large-ping
  loss, a frame rate well below its usual value, or disk or memory nearly full;
- recent events;
- a **Restart Wi-Fi now** button: the radio goes off and on (needs passwordless sudo).

**Logs:** one CSV per day in `data/monitor/`, downloadable from the panel ("daily logs") or
`GET /plugins/monitor/logs`. They're kept for `keep_days` (14). The last 48 hours are reloaded at
start, so the charts survive a restart or reboot, which is often exactly when you want to see
what happened before.

**Automatic Wi-Fi recovery** (off by default): when at least `recover_loss_pct` % of the large
pings fail for `recover_after` samples in a row, it turns the Wi-Fi off and on, at most once per
`recover_cooldown_min`. Turn it on once the logs show that a Wi-Fi restart fixes your problem.
Each restart is listed under events and in the log.

| Setting | Default | |
|---|---|---|
| `interval_s` | `60` | seconds between samples |
| `keep_days` | `14` | how long logs are kept |
| `wifi_interface` | `auto` | the Wi-Fi interface (auto: the first one) |
| `ping_target` | `gateway` | your router, another host or IP, or empty for no ping test |
| `ping_size` | `1400` | bytes per ping |
| `wifi_auto_recover`, `recover_loss_pct`, `recover_after`, `recover_cooldown_min` | off, 50, 3, 30 | automatic Wi-Fi restart |

**Finding a slowdown:**
- **Camera frame rate drops, network looks normal:** it's the camera or USB (check its
  reconnects and the throttling flags).
- **Camera frame rate normal, viewers stutter, and sending, large-ping loss or retried packets
  get worse:** it's the network.
- **Something in campi keeps growing** (threads, memory, connections): tell me, it's a campi bug.
- **ffmpeg's or MediaMTX's memory keeps growing:** the publish plugin's watchdog restarts ffmpeg
  past `watchdog_memory_mb`; for MediaMTX, `sudo systemctl restart mediamtx`, and tell me.
- **Free memory falls while campi, ffmpeg and MediaMTX stay flat:** something outside campi
  (`ps -eo pid,rss,cmd --sort=-rss | head`).

Logs from an older version get the new columns the first time they're written to; their old
rows stay as they were, with those columns empty.

---
## Writing a plugin

### 1. Create the plugin
A folder in `custom_plugins/` (git-ignored, like `custom_pipelines/`), with an `__init__.py`
that defines `PLUGIN`. A single file such as `custom_plugins/hello.py` works too. This example
logs the average brightness of a stream at a set interval:

`custom_plugins/brightness_log/__init__.py` (this example, like all examples in this guide, is
under [MIT-0](https://spdx.org/licenses/MIT-0.html): copy it freely, under any licence. Your
plugin can use any licence too: see the [plugin exception](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md)):
```python
import threading
from campi_plugin import Plugin, PluginDefinition, Unavailable


class BrightnessLog(Plugin):
    def __init__(self, ctx):
        super().__init__(ctx)
        self._stop = threading.Event()
        self._thread = None
        self.last = None

    def start(self):                    # return quickly: work happens in a thread
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):                     # return when it has stopped
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        while not self._stop.is_set():
            s = self.ctx.settings       # read each time: settings can change while running
            try:
                frame = self.ctx.latest_frame(s["stream"])
                self.last = float(frame.display().mean())
                self.ctx.log(f"{frame.stream}: brightness {self.last:.1f}")
            except Unavailable as e:    # no camera, reconnecting, unknown stream
                self.last = None
                self.ctx.log(f"skipped: {e}")
            self._stop.wait(s["interval_s"])

    def status(self, host):
        return {"summary": f"last brightness {self.last:.1f}" if self.last is not None else "no reading yet"}

    def register_routes(self, bp):      # optional: endpoints under /plugins/brightness_log/
        @bp.route("/value")
        def value():
            return {"brightness": self.last}


PLUGIN = PluginDefinition(
    name="brightness_log",
    title="Brightness log",
    description="Logs the average brightness of a stream.",
    version="0.1",
    create=BrightnessLog,
    settings={
        "stream": {"type": "string", "default": "default", "suggest": "streams",
                   "description": "stream to measure"},
        "interval_s": {"type": "int", "default": 10, "min": 1, "max": 3600, "live": True,
                       "description": "seconds between readings"},
    },
)
```

### 2. Load and activate it
On the Settings page, press **Look for new plugins**: "Brightness log" appears, inactive. Press
**Activate**. Its panel is now on the main page, and `GET /plugins/brightness_log/value` works.
If it fails to load, the Settings page shows why; fix it and press **Look for new plugins** again.
The rest of the server keeps running. (Restarting the server also finds it.)

**Changing the code** of a loaded plugin needs a server restart, because Python doesn't reload
modules that are already imported: Settings → **Server** → **Restart campi** (or
`sudo systemctl restart campi`).

---
## Reference

### `PluginDefinition`
| Field | |
|---|---|
| `name` | id used in URLs and folder names: lowercase letters, digits, `_`, `-` |
| `create` | `create(ctx) -> Plugin`, usually the class itself |
| `title`, `description`, `version`, `docs` | shown in the panel |
| `api_version` | the plugin API it was written for (default: the current one) |
| `settings` | `{name: spec}`, same format as pipeline params: `type` (`int`, `float`, `bool`, `choice`, `size`, `string`), `default`, `min`/`max`, `choices`, `description`, `group`; for strings `allow_empty`, `max_length`, `schemes`, `forbidden_chars`, `pattern` (with `pattern_hint`) and `"format": "color"` (a colour picker, `#rrggbb`). Each `group` becomes a heading in the panel that folds with a click. Plus: `"live": True` (applied by `settings_changed` without a restart), `"suggest": "streams"` (the page suggests the camera's stream names) and, on a `bool`, `"group_switch": True` (the group's on/off switch: the page hides the rest of the group, including its secrets, while it's off) |
| `settings_order` | display order (default: declaration order) |
| `secrets` | `{name: spec}` for keys and passwords: stored mode 600, never returned (only `secrets_set`). Extra key `"env"`: an environment variable that overrides the stored value |
| `requirements` | `[Requirement]`: see below |
| `install_script` | path of a bash script in the plugin folder that installs the requirements (run as root from the Settings page; see below) |
| `install_actions` | `{button label: [script arguments]}`, e.g. `{"Install / update": [], "Remove": ["--uninstall"]}`. Default `{"Install": []}` |
| `install` | the command shown to run it by hand. Default: `sudo bash <path to install_script>` |
| `panel` | a JavaScript file (relative to the plugin folder) that draws the plugin's status |
| `default_enabled` | switch the plugin on the first time it's activated (until the user switches it off). For light, always-useful plugins such as monitoring. Default `False` |

### `Plugin` (your class)
| Method | Called |
|---|---|
| `__init__(ctx)` | when the plugin is activated (at startup for active plugins). Don't start work here |
| `start()` | when switched on, and at boot if it was on. Return quickly (start a thread). An exception is shown as the plugin's error |
| `stop()` | when switched off or deactivated, before a restart, at server shutdown. Return when stopped |
| `status(host)` | every few seconds while the page is open: keep it cheap. Return a JSON-able dict; conventional keys `state`, `summary`, `last_error`, and `warnings` (a list of short texts about the current settings, shown in the panel's heads-up box). `host` is the address the client used (for links) |
| `settings_changed(names)` | after settings marked `live` changed while running. Any other change, or a secret change, restarts the plugin (`stop()` then `start()`) |
| `register_routes(bp)` | when activated: add endpoints with `@bp.route(rule, methods=[...])` (Flask-style rules like `/files/<day>/<name>`), served at `/plugins/<name>/...` while the plugin is active. Views run in a normal Flask request (`request`, `jsonify`, `send_file`, `abort`). First path parts `start`, `stop`, `install`, `activate`, `deactivate`, `move`, `panel.js` are taken |

### The context: `self.ctx`
This is everything a plugin can use from the server. Anything else is internal and may change.

| | |
|---|---|
| `ctx.name` | the plugin's name |
| `ctx.settings`, `ctx.secrets` | current values (validated), as a fresh dict each time |
| `ctx.config_dir` | the plugin's config folder (small files) |
| `ctx.data_dir` | the plugin's data folder (files it produces; create it when needed) |
| `ctx.log(message)` | a line in the server log, prefixed `[plugin <name>]` |
| `ctx.requirements(fresh=False)` | the requirements report (`ready`, `items`, `problems`, `warnings`) |
| `ctx.camera_info()` | `None`, or `{type, device_id, pipeline, health, default_stream, streams, data_outputs, sync_groups, frame_counts, instance}`. `frame_counts` is frames received so far per stream; two readings give the delivered frame rate. It only increases while `instance` stays the same |
| `ctx.latest_frame(stream="default")` | a `Frame`: `.image` (as delivered: uint8 BGR/grey, or uint16 depth in mm), `.stream`, `.time` (Unix s), `.meta`, `.camera`, `.key` (changes exactly when the frame does), `.display()` (8-bit BGR for viewing/video) |
| `ctx.capture(streams=None)` | a `Capture`, like `GET /capture`: `.frames`, `.data`, `.metadata` (times, camera, stream descriptions, calibration), `.display(stream)`. Default: the first sync group |

`latest_frame` and `capture` raise `Unavailable` (with the reason as its text) when there's no
camera, it's reconnecting, or the stream doesn't exist. Skip and try again later.

### Requirements
System software the plugin needs, checked every few seconds and shown in the panel:
```python
from campi_plugin import Binary, PythonPackage, TCPService, Requirement, Check

requirements=[
    Binary("ffmpeg", description="video encoder", hint="sudo apt install ffmpeg"),
    PythonPackage("boto3", required=False),                   # optional: a warning if missing
    TCPService("MQTT broker", address=lambda s: s["broker"],  # "host:port" or a URL; None = not used
               hint="sudo systemctl start mosquitto"),
]
```
- `required=True` (default): the plugin can't be switched on while it's missing (`409`).
- `required=False`: a "heads-up" in the panel.
- `Binary(..., verify=fn)`: `fn(path) -> (ok, detail)` checks more, e.g. that ffmpeg has H.264.
- Your own: subclass `Requirement` and return `Check(ok, detail, hint, needed)` from
  `check(settings)`. See `MediaServer` in `plugins/publish/__init__.py`.

If your plugin needs system packages or services, ship an install script and set
`install_script="install.sh"`. The Settings page offers its `install_actions` as buttons and runs it
as root. Write it so that it:
- can be run again safely (an upgrade is just another run);
- never asks questions: `export DEBIAN_FRONTEND=noninteractive`, `apt-get install -y`;
- prints what it's doing (users see the output) and exits non-zero on failure (`set -e`);
- checks downloads (checksums).

`plugins/publish/install.sh` is an example, including a systemd service and `--uninstall`.

### Status in the web page (`panel.js`)
Without a `panel`, the page shows `status.state` and `status.summary`. For more, write a script:
```javascript
// custom_plugins/brightness_log/panel.js; set panel="panel.js" in the definition
campi.registerPanel("brightness_log", {
    render(el, info) {            // every 3 s; info = GET /plugins/brightness_log
        el.innerHTML = `<b>${campi.escapeHtml(info.status.summary)}</b>`;
    },
});
```
`el` is your area of the panel; the settings and buttons are drawn for you. Escape anything you
insert (`campi.escapeHtml`). To make a section of your area fold like the settings groups, call
`campi.foldable(headingElement, bodyElement, "<plugin>:section:<name>")`: clicking the heading
shows or hides the body, remembered in the browser.

---
## Sharing a plugin (pip)

**Choose any licence.** campi is GPL v3, but its [plugin exception](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md) lets a
plugin that uses campi only through `campi_plugin` (and its `panel.js` through `window.campi`) be
distributed under any licence: MIT, Apache, GPL, or closed and commercial. What isn't covered:
copying code from campi itself (including the built-in plugins) into yours, which makes your
plugin a modified campi under the GPL. The examples in this guide are MIT-0, so copying those is
fine.

To share a plugin, publish it as a normal Python package that declares an entry point in the
group `campi.plugins`:

```
campi-brightness-log/
    pyproject.toml
    campi_brightness_log/
        __init__.py      # PLUGIN = PluginDefinition(...)
        panel.js
```
```toml
[project]
name = "campi-brightness-log"
version = "0.1.0"
dependencies = []                 # not campi itself: the server provides campi_plugin

[project.entry-points."campi.plugins"]
brightness_log = "campi_brightness_log:PLUGIN"

[tool.setuptools.package-data]
campi_brightness_log = ["panel.js"]
```
Users install it into the server's environment, then press **Look for new plugins** and
**Activate** on the Settings page:
```bash
/home/pi/campi_server/venv/bin/pip install campi-brightness-log     # or: pip install git+https://github.com/you/campi-brightness-log
```
`GET /plugins` shows it with `"source": "pip: campi-brightness-log"`. Name packages
`campi-<something>` so they're easy to find.

pip installs into the venv's `site-packages` (not into `custom_plugins/`); campi finds the package
through its entry point. To **update**: `venv/bin/pip install -U campi-brightness-log`, then
Settings → Server → **Restart campi**. To **remove**: deactivate it, `venv/bin/pip uninstall
campi-brightness-log`, and restart. Its settings stay in `config/plugins/<name>/` until you delete
them. While developing, `venv/bin/pip install -e ~/campi-brightness-log` links your source folder
instead of copying it.

---
## Rules and safety

**Load order and errors.** Plugins are searched in `plugins/` (built-in), then `custom_plugins/`,
then installed packages. The first plugin with a given name wins; a later one is listed with an
error. A plugin that fails to import, or whose `create()` fails, is listed with the error, and
nothing else is affected. Inactive plugins are still imported (to show their name, requirements
and install script), but never created or started.

**API versions.** `campi_plugin.API_VERSION` (currently 1) changes only when the plugin API
changes incompatibly. A plugin that needs a newer API than the server has isn't loaded, and its
error says to update campi. Only use `campi_plugin` and `self.ctx`; everything else in the server
can change in any release.

**Be a good neighbour.**
- Work in your own thread.
- Never block in `status()` or the routes.
- Don't modify frames you're given; copy them first.
- Stop promptly in `stop()`.
- Check `Unavailable` rather than assuming a camera.
- Keep files inside `ctx.data_dir`.

**Plugins are trusted code.**
- A plugin runs inside the server with the same permissions as the server: it can read files,
  run programs and use the network.
- Its `panel.js` runs in the web page.
- There's no sandbox, so only install plugins whose source you trust, as with any pip package.
- The server has no login yet, so anyone who can reach port 5000 can change plugin settings
  (but can't read secrets), activate plugins, and run their install scripts as root. They can't
  run anything else, but keep the Pi on a trusted network, or set `CAMPI_WEB_INSTALL=0`.
