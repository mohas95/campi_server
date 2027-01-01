# Changes

All notable changes to this project are recorded here, newest first.

## v1.2.1 — 2027-01-01

### Changed
- **Publishing: several reconnect times a day.** `daily_restart` takes a list of times, e.g. `04:00, 16:00` to reconnect twice a day, for streams that get stuck after many hours (on YouTube, long streams can stall around the 12-hour mark). Minutes work too (`03:30`); `off` still turns it off, and a saved single time keeps working. Invalid times are rejected with a clear message. The panel lists each one as "planned reconnect at HH:MM".

## v1.2.0 — 2027-01-01

**Overlays on the video: the song that's playing, and the YouTube, Twitch, Kick and Facebook chats combined, with emotes and your own colours.** Drawn into the picture. Also: settings groups fold in the web page. Upgrade: `git pull && sudo bash scripts/install.sh --with-streaming` (installs the overlay fonts and Pillow, then restarts campi).

### Added
- **Publishing: overlays on the video.** The song that's playing (`overlay_song`) and the YouTube live chat (`overlay_chat`), each in a corner of your choice, drawn into the picture so they show on every destination and in YouTube's archive. Overlay settings apply at once, without restarting the stream. Cheap: each box is drawn only when its text changes, then blended into each frame.
- **The chat overlay needs no Google sign-in or API quota.** It reads the public live chat the way YouTube's chat page does (unofficial, so a change on YouTube's side can stop it; the stream carries on and the panel says why). Which chat: the stream's link or video ID (`chat_video`), or your channel (`chat_channel`), whose live video is found by itself and followed to a new broadcast. Messages fade after `chat_seconds`, Super Chats are highlighted, deleted messages disappear, links are shown as `[link]` and `chat_blocked_words` leaves messages out, since what's drawn stays in the archive. Emoji with a colour emoji font (`fonts-noto-color-emoji`).
- **The chat overlay combines YouTube, Twitch, Kick and Facebook**, each message marked YT / TW / K / FB in the platform's colour when more than one is shown (`chat_labels`). Twitch: its official chat server with an anonymous read-only login (`chat_twitch`: the channel). Kick: its public chat feed, unofficial (`chat_kick`: the channel, or its chatroom number when Cloudflare blocks the lookup). Facebook: the official Live Video API's live comments of a Page's live video (`chat_facebook_page`, and a Page access token in the new `facebook_chat_token` secret). Bits are highlighted like Super Chats; deleted messages and those of banned or timed-out users disappear. Every platform's chat runs on its own and recovers by itself; the panel shows a status line for each.
- **Emotes in the chat overlay**: YouTube channel emotes, Twitch and Kick emotes are drawn as pictures (`chat_emotes`), downloaded once in the background and only from the platforms' own image servers; the emote's name shows until the picture is there. At most 300 pictures are kept, 96 pixels at most, so about 10 MB of memory.
- **The overlays' look**: colour and opacity of the song box and of the chat boxes (`song_box_color`, `song_box_opacity`, `chat_box_color`, `chat_box_opacity`; opacity 0: text only), the text colour (`overlay_text_color`) and names in a colour per viewer or the text colour (`chat_name_colors`). The overlay settings are now in three groups: Overlays, Overlay chats, Overlay look.
- **Web page: settings groups fold.** Click a group's heading in a plugin panel to fold it; a folded group shows how many settings it has, or on / off for a platform. The publish panel's Microphone and Music sections fold too. Remembered in the browser. Plugins can fold sections of their own panel with `campi.foldable(...)`.
- **Settings: `pattern` and colours.** A `string` setting can have a `pattern` (a regular expression, with `pattern_hint` as the message), and `"format": "color"` for a checked `#rrggbb` colour with a colour picker (docs/PIPELINES.md, docs/PLUGINS.md).
- A small websocket client (`plugins/publish/wsclient.py`) for Kick's chat feed, so nothing more needs installing. Tests: `tests/test_chats.py` (against local stand-ins for the platforms' servers).
- Pillow (in `requirements.txt`) draws the overlays' text; shown as a requirement when an overlay is on. The publish plugin's installer (`plugins/publish/install.sh`, also **Install / update** in Settings → Plugins) now installs Pillow into campi's venv and the fonts the overlays use: DejaVu Sans and Noto Color Emoji.
- Installer: `scripts/install.sh --with-streaming` now runs the publish plugin's installer *before* restarting campi, so campi starts with what it installed (the overlay fonts were only picked up at the next restart). The updating guide mentions `--with-streaming` for publish users.
- Guide: [Streaming → Overlays](https://github.com/mohas95/campi_server/blob/main/docs/STREAMING.md#overlays). Tests: `tests/test_overlays.py`.

## v1.1.1 — 2026-12-29

**Sound with the hardware encoder.** With `encoder=hardware` (or `auto` on a Pi 4) and the microphone on, the stream's sound cut in and out or went missing on YouTube, while the software encoder was fine. Fixed. Upgrade: `git pull && sudo systemctl restart campi`.

### Fixed
- **Publishing: microphone sound lost with the hardware encoder.** ffmpeg's `-shortest` option held the sound back until the video had caught up. The hardware encoder keeps frames a little longer than the software one, and together with the microphone's level meter that held the microphone up until its buffer overflowed (`ALSA buffer xrun` in ffmpeg's messages), and that stretch of sound was lost. campi no longer uses `-shortest`. To stop publishing it now ends the video and sends ffmpeg Ctrl-C (SIGINT), which still closes the stream properly.
- **Publishing: ffmpeg can't outlive campi.** Without `-shortest`, ffmpeg no longer stops by itself when campi's video stops, so it's now started under `setpriv --pdeathsig` (util-linux, part of Raspberry Pi OS): if campi's process dies without stopping it (a crash, or gunicorn replacing a stuck worker), the kernel stops ffmpeg, instead of it going on streaming sound and holding the microphone. Without `setpriv`, ffmpeg starts as before.
- Tests: the new way of stopping ffmpeg, and the parent-death guard (`tests/test_stream_reliability.py`).

## v1.1.0 — 2026-12-28

**Hardware video encoding on the Pi 4.** Publishing now uses the Pi's hardware H.264 encoder when it has one, so streaming takes much less CPU and the Pi runs cooler. Nothing else changes: the camera, its frames and the HTTP API are untouched. Upgrade: `git pull && sudo systemctl restart campi`. To keep encoding in software as before, set the publish plugin's `encoder` to `software`.

### Added
- **Publishing: the Pi 4's hardware H.264 encoder.** A new `encoder` setting: `auto` (the default: the hardware encoder when this Pi has a working one, otherwise software), `software` (libx264, as before) or `hardware` (always the hardware encoder; an error on a Pi without one, never a silent switch to software). The hardware encoder takes most of the encoding work off the processor, so the Pi runs cooler and keeps up more easily. campi detects it once: the codec chip (`bcm2835-codec-encode`), ffmpeg's `h264_v4l2m2m`, and a 3-second test encode that checks the keyframes and repeated stream settings YouTube needs. Up to 1080p at 30 fps. With `auto`, if the hardware encoder fails while publishing, campi switches to software and keeps streaming. The panel shows the encoder in use and, for software, why. Guide: [Streaming → Why H.264 and why ffmpeg](https://github.com/mohas95/campi_server/blob/main/docs/STREAMING.md#why-h264-and-why-ffmpeg).
- [What you need](https://github.com/mohas95/campi_server/blob/main/docs/getting-started/hardware.md#for-streaming-optional): which Raspberry Pis have the hardware encoder.
- Tests: `tests/test_encoder.py`.

### Changed
- On a Pi 4, publishing now uses the hardware encoder by default (`encoder=auto`). Set `encoder` to `software` for the previous behaviour.

## v1.0.4 — 2026-12-28

**24/7 streams that stay watchable.** A YouTube stream running for a day or more could get stuck on the buffering wheel while Studio said "Excellent connection" and campi said everything was fine. The cause: after each short upload stall (a Wi-Fi reconnect or band switch), the video lost the stalled seconds while the music and microphone did not, so the sound drifted further ahead of the picture with every stall. Fixed, plus a watchdog and an optional daily reconnect. Nothing to do when upgrading: the new settings have safe defaults and there are no new dependencies. Upgrade: `git pull && sudo systemctl restart campi`.

### Fixed
- **Publishing: picture and sound no longer drift apart after upload stalls.** Frames held up by a stall now go out as soon as the upload moves again, instead of being skipped, so the video never loses time against the sound.

### Added
- **Publishing: watchdog** (`watchdog`, on by default). Restarts the broadcast (a 2-3 s gap) when the stream falls more than 5 s behind real time, when ffmpeg takes no frames for 20 s, or when ffmpeg's memory grows past `watchdog_memory_mb` (800 MB). The first restart is immediate; repeated ones soon after starting back off like a crash. The panel shows how far behind real time the stream is, ffmpeg's memory, and the watchdog restarts with their reason.
- **Publishing: daily reconnect** (`daily_restart`, off by default): reconnect once a day at a chosen hour, as a safety net for streams that run for days.
- **Monitor: memory of the stream's ffmpeg and of MediaMTX** (new columns `ffmpeg_rss_mb`, `mediamtx_rss_mb`, and two charts). Logs from older versions get the new columns the first time they're written to.
- [Streaming → 24/7 streams](https://github.com/mohas95/campi_server/blob/main/docs/STREAMING.md#247-streams): what can go wrong on long streams, YouTube's Auto-stop, Wi-Fi band switching and heat. A troubleshooting entry for "buffering while Studio says Excellent".
- Tests: `tests/test_stream_reliability.py`.

## v1.0.3 — 2026-12-16

**Automatic tests, releases and a documentation site.** Every change is now tested automatically, including the installer on fresh ARM and x86 machines; releases are published by pushing a tag; and the documentation is a website with one version per release. Two fixes to the monitor plugin. Nothing to do when upgrading: no new settings or dependencies. Upgrade: `git pull && sudo bash scripts/install.sh`.

### Added
- **Automatic tests** (`tests/`, run with `python -m pytest tests`): the web pages and the HTTP API with no camera and with a **fake webcam** (`tests/fake_camera.py`), so no hardware is needed: configuring a camera, PNG and raw frames, `/capture` as npz and zip, keeping the running camera when a change is rejected, the built-in plugins and their settings, and the timelapse plugin saving files. They also check that `campi_version.py` and `CITATION.cff` agree.
- **GitHub workflows** (`.github/workflows/`, explained in [RELEASING.md](https://github.com/mohas95/campi_server/blob/main/RELEASING.md)):
  - `tests.yml`, on every push and pull request: lint (ruff, shellcheck, the plugin panels' JavaScript), the tests on Python 3.10 and 3.13 on 64-bit ARM and x86, and `scripts/install.sh --with-streaming` on fresh ARM and x86 machines (the services must run, campi must answer, an update and `--uninstall` must work);
  - `release.yml`: pushing a tag `vX.Y.Z` checks it against `campi_version.py` and `CITATION.cff`, runs all the tests, and publishes the GitHub release with this file's section as its notes;
  - `docs.yml`: builds the documentation site and publishes it.
- **Documentation site** at [mohas95.github.io/campi_server](https://mohas95.github.io/campi_server/), built from `docs/` with Material for MkDocs, with one version per release (`latest` = the newest, `dev` = `main`). New pages: what you need (supported Pis, OS, cameras), first steps, updating, a plugins overview, and one page per plugin listing every setting, generated from the plugin's code (`scripts/gen_plugin_docs.py`). Screenshots in the guides.
- [RELEASING.md](https://github.com/mohas95/campi_server/blob/main/RELEASING.md) for maintainers: versions, the automatic tests, releasing, the documentation site.

### Fixed
- **Monitor:** stopping it while it was taking a sample (switching it off, restarting campi or the Pi) waited 15 s for nothing: the stop request was lost and it waited for the next sample.
- **Monitor:** `ping_target` couldn't be left empty, although its description says empty turns the ping test off.

### Changed
- **A new icon** (the leaf in braces) in the browser tab, for the web page and the documentation site. campi had none before. Files: `static/favicon.ico` (16, 32 and 48 px), `static/icon-192.png`, `static/apple-touch-icon.png` (for a phone's home screen).
- `plugins/publish/install.sh` uses `GITHUB_TOKEN`, if set, to look up MediaMTX on the GitHub API (it allows few anonymous requests from shared addresses, such as CI machines).
- Links in `CHANGES.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CLA.md` and `PLUGIN-EXCEPTION.md` are full GitHub addresses, so they also work on the release pages and the documentation site.
- Three tiny code-quality fixes found by the new lint (an unused-import marker, two needless f-strings); no change in behaviour.

### Documentation
- PLUGINS.md said two plugins ship with campi, and listed three; publish's line still said YouTube only.
- README: a **demo video** ([YouTube](https://youtu.be/qfro373zMkI)): a small thumbnail that opens the video, at the end of "Why campi?", and a "▶ Demo video" link in the navigation row. It replaces the commented-out placeholder for a screenshot.

## v1.0.2 — 2026-12-09

**Licence and documentation.** campi stays GPL v3, now with a **plugin exception**: plugins and pipelines that use campi only through its APIs may use any licence, including closed and commercial ones. Contributions now come with a Contributor License Agreement. The README is a new front page, and the reference material moved into guides. Nothing changed in how campi runs: no new settings, no new dependencies, nothing to do when upgrading.

### Licence
- **campi Plugin Exception** ([PLUGIN-EXCEPTION.md](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md)): campi stays under the GNU GPL v3 (now stated as "or later"), with an additional permission. Plugins and pipelines that use campi only through its plugin and pipeline APIs (`campi_plugin.py`, `camera/pipeline_definition.py`, `panel.js` with `window.campi`, the `campi.plugins` entry point, the HTTP API) may be distributed under **any licence**, including closed and commercial ones. campi itself, and any modified version of it, stays GPL. `LICENSE` is unchanged, so GitHub still detects GPL-3.0.
- The **examples in the docs** (the example plugin and pipelines) are also under MIT-0, so they can be copied into a plugin under any licence.
- **[Contributor License Agreement](https://github.com/mohas95/campi_server/blob/main/CLA.md)** for contributions to this repository: contributors keep their copyright and give the maintainer a licence to use their work under any terms, with a commitment that it always stays available under campi's open-source licence. Agreed to with a checkbox in the pull request template. CONTRIBUTING.md explains it in plain words.
- `campi_plugin.py` and `camera/pipeline_definition.py` start with a short licence notice.
- **[CITATION.cff](https://github.com/mohas95/campi_server/blob/main/CITATION.cff)**: GitHub shows a "Cite this repository" button with a ready-made citation.
- README: the licence badge and section describe the exception.

### Documentation
- **A new README** that works as the project's front page: what campi is and who it's for, badges, a quick start, the features at a glance, a diagram of how it fits together, code examples, the plugins, a guide index, the roadmap, and how to contribute.
- The reference material from the old README moved, unchanged, into three new guides:
  - [docs/INSTALL.md](https://github.com/mohas95/campi_server/blob/main/docs/INSTALL.md): the installer, manual install, passwordless sudo, configuration files, running the server and the service, restarting from the web page;
  - [docs/API.md](https://github.com/mohas95/campi_server/blob/main/docs/API.md): every endpoint, the data API, the server and plugin endpoints, the example clients;
  - [docs/CAMERAS.md](https://github.com/mohas95/campi_server/blob/main/docs/CAMERAS.md): supported webcam formats, the `rgbd` and `yolo coco` pipelines, pipeline settings, health and reconnect.
  - Links in PLUGINS.md and PIPELINES.md now point to these guides. Old links to sections of the README (e.g. `README.md#configuration-files`) no longer jump to the section.
- **[CONTRIBUTING.md](https://github.com/mohas95/campi_server/blob/main/CONTRIBUTING.md):** ways to help, reporting bugs, getting set up, the project layout, what matters when changing campi, pull requests.
- **[SECURITY.md](https://github.com/mohas95/campi_server/blob/main/SECURITY.md):** what campi protects and what it doesn't (there's no login yet), how to keep a Pi safe, and how to report a vulnerability privately.
- **GitHub forms** in `.github/`: bug report and feature request forms, links to the docs and to private security reports, and a pull request template.

## v1.0.1 — 2026-12-08

**Microphone sound for publishing.** The stream's sound can now be live from a USB microphone (or a webcam's), alone or with the music playlist underneath. Upgrade: `git pull && sudo bash scripts/install.sh` (the installer adds campi's user to the `audio` group, which microphones need).

#### Added
- **Microphone** as the stream's sound (publish plugin 1.1, `plugins/publish/mic.py`). `audio` has two new choices: `microphone`, and `microphone + music` (the playlist mixed underneath).
  - Works with USB microphones, USB sound cards and webcams with a built-in microphone (ALSA capture devices, found in `/proc/asound`; no extra packages).
  - They're named `plughw:CARD=<id>,DEV=<n>`, which stays the same across USB ports and restarts and accepts any format the device delivers. `mic_device` = `auto` picks the first one; any other ALSA name is used as is.
  - New settings under **Sound**:
    - `mic_device`;
    - `mic_volume` (0-400 %);
    - `mic_delay_ms` (0-2000, to line the sound up with the picture);
    - `mic_noise_reduction` (`highpass` 80 Hz + `afftdn`).
  - The panel has a **Microphone** box. It lists the microphones found, with **Test** (records 2 s and gives the peak level with `mic_volume` applied, plus a verdict) and **Use this one**. While publishing it shows a **live level meter**, and the state line shows `🎤 -20 dB`.
  - **Unplugging doesn't stop the stream.** It goes on with music or silence (`🎤 missing`), checks every 5 s, and switches back once the microphone is there again. With `auto`, it moves to the next microphone. None of this counts as a failure, so there's no backoff.
  - A **Microphone** requirement (optional) shows in the panel's heads-up box when the microphone is missing, or when campi's user isn't in the `audio` group (with the command to fix it).
  - New endpoints: `GET /plugins/publish/mics` and `POST /plugins/publish/mic/test` (`409` busy or not allowed, `404` not plugged in). `status.audio` gains `mic` (device, name, `level_db`) and `mic_problem`.
- `scripts/install.sh` adds the service user to the `audio` group (as well as `video`).

#### Changed
- `music_to_media_server` now covers all sound (music and/or microphone).
- ffmpeg's log is read with level tags (`-loglevel level+warning`, or `level+info` when the microphone's level meter needs it). Only warnings and errors are kept as error text, so failure messages are unchanged.

## v1.0.0 — 2026-12-08

The first stable release. Everything below this section, from 0.0.1 through the numbered entries (1) to (24) of 2026-12-07 and 2026-12-08, is part of 1.0.0. From now on, changes are recorded under version numbers ([semantic versioning](https://semver.org); see [README → Versioning](https://github.com/mohas95/campi_server/blob/main/README.md#-versioning)).

**Highlights**
- **Cameras:** USB (V4L2) webcams and Luxonis OAK (DepthAI v3) cameras. Automatic reconnect, no stale frames, and the camera is restored after a reboot.
- **Pipelines** on OAK cameras: RGB + depth in millimetres, YOLO detection, and your own ([docs/PIPELINES.md](https://github.com/mohas95/campi_server/blob/main/docs/PIPELINES.md)). Settings are generated in the web page, with profiles and live settings.
- **Data API:** live MJPEG, lossless PNG, raw arrays, synchronised captures and live groups of matched frames and data.
- **Plugins** ([docs/PLUGINS.md](https://github.com/mohas95/campi_server/blob/main/docs/PLUGINS.md)): a versioned API (`API_VERSION = 1`), loaded from `plugins/`, `custom_plugins/` or pip. A Settings page activates and orders them, checks requirements and runs install scripts. Panels on the main page fold away.
  - **publish:** H.264 to MediaMTX (OBS / VLC / browsers) and YouTube, Twitch, Facebook, Kick or any RTMP / SRT server, several at once from one encode, with a looping music playlist ([docs/STREAMING.md](https://github.com/mohas95/campi_server/blob/main/docs/STREAMING.md)).
  - **timelapse:** scheduled captures with clean-up by age, size and free space.
  - **monitor:** frame rate, network, Wi-Fi, Pi health and campi's resources every minute, with charts, daily CSV logs, warnings, and Wi-Fi restart and recovery.
- **Install and run:** `scripts/install.sh` sets up the dependencies, the camera permissions, a systemd service, and turns Wi-Fi power saving off. Settings has Wi-Fi setup and buttons to restart campi or the Pi.
- The version is shown on Settings → Server and in `GET /server` (`campi_version.py`).

**Known limitations**
- **No login yet.** Anyone who can reach port 5000 can view the cameras and use every setting, including Wi-Fi, reboot and running plugin install scripts as root (when passwordless sudo is on). Run campi only on a network you trust. Authentication is planned.
- MediaMTX (OBS / VLC / browser viewing) has no password by default.
- H.264 encoding is done in software on the Pi; hardware encoding on OAK cameras is planned.

## 2026-12-08 (24) — plugin order, folding panels

### Added
- **Plugin order.** Settings → Plugins has ▲ ▼ on each card. The main page shows the plugin panels in that order.
  - Saved on the Pi in `plugins.json` (`"order"`, next to `"active"`), so every browser sees the same order. Plugins not in the list (new ones) go at the end, in the order they were found. A plugin that's missing for a while (e.g. uninstalled) keeps its place for when it comes back.
  - `POST /plugins/<name>/move {"position": n}` (0 = first, clamped to the list; `400` if not a number), which returns the reordered list. `GET /plugins`, `POST /plugins/rescan` and the `plugins` summary in `/current_config` use this order.
- **Folding panels** on the main page: click a panel's title to fold it to one line, and again to unfold. Works for every plugin panel and the pipeline settings panel.
  - A folded plugin panel still shows its state and summary on the title line (e.g. `running · big-ping loss 0%`), or "not set up yet". The pipeline panel shows whether it's running.
  - Remembered per browser (local storage key `campi.collapsed`), so a phone and a laptop can differ. A broken stored value is ignored.
  - Folding only hides the panel: the plugin keeps running and the panel keeps updating.

### Changed
- `move` is now a reserved first path part for plugin endpoints (a plugin can't define `/plugins/<name>/move`). No built-in plugin used it.

## 2026-12-08 (23) — monitor plugin, restart the Pi, Wi-Fi power saving off

Background: after about 17 hours, every stream became very slow for other machines (about 1 Mbit/s, even for a single download), while on the Pi itself everything stayed fast. Restarting campi didn't help; rebooting the Pi did. The cause is below campi (the Pi's networking), so this release adds a way to see such problems as they build up, and to recover without walking to the Pi.

### Added
- **Monitor plugin** (`plugins/monitor/`), built in and on by default. Every minute (`interval_s`) it records:
  - camera: the frame rate actually delivered by the selected stream (from frame counters), status, reconnects;
  - network: sent/received Mbit/s, loss and round trip of five 1400-byte pings to the router (catches links that pass small packets but lose large ones), Wi-Fi signal, link speed, retried and failed packets, power saving;
  - Pi: temperature, `vcgencmd get_throttled` flags, CPU clock, load, free memory and disk;
  - campi: threads, memory, open files, established connections.

  Around the recording:
  - **Logs:** a daily CSV in `data/monitor/`, kept `keep_days` (14). The last 48 h are reloaded at start, so charts survive restarts.
  - **Panel:** current values; charts over 1, 6, 24 or 48 h; events; and warnings for throttling, heat (80 °C or more), large-ping loss (20 % or more), a weak signal, power saving on, a frame rate below 60 % of its usual value, and low disk or memory.
  - **Restart Wi-Fi now:** `nmcli radio wifi off/on`, answered first and then done in the background.
  - **Optional automatic Wi-Fi recovery** (off by default): after `recover_after` samples with at least `recover_loss_pct` % loss, with a cooldown.
  - **Endpoints:** `GET /plugins/monitor/history`, `GET /plugins/monitor/logs`, `GET /plugins/monitor/logs/<day>.csv`, `POST /plugins/monitor/restart-wifi`.
- Settings → Server → **Restart the Pi** (`POST /server/reboot`: `systemctl reboot`, with `sudo -n` unless root). It asks to confirm, then waits up to 5 minutes for campi to answer again and reloads. It's disabled, with the reason, without passwordless sudo. The tab also shows the Pi's uptime.
- `scripts/install.sh` turns **Wi-Fi power saving off** permanently (`/etc/NetworkManager/conf.d/campi-wifi-powersave.conf`, `wifi.powersave = 2`) and right away on every wireless interface. `--uninstall` removes it. It also installs `iw` and `iputils-ping`.
- Plugin API (still version 1, additions only):
  - `PluginDefinition.default_enabled`;
  - `ctx.camera_info()` now includes `frame_counts` (frames per stream so far) and `instance`.
- `GET /server` includes `reboot` (allowed, reason) and `system_uptime_s`.

## 2026-12-08 (22) — music as the stream's sound

### Added
- **Music playlist** for the publish plugin (`plugins/publish/music.py`), played as the stream's sound instead of silence.
  - Upload from the Publishing panel's new **Music** section (MP3, M4A/AAC, FLAC, WAV, OGG, Opus; several at once; up to 300 MB each).
  - Each file is converted once to FLAC 48 kHz stereo in `data/publish/music/`. Unreadable files are refused at upload with the reason.
  - The panel lists tracks with their lengths, with ▲ ▼ to reorder, ✕ (confirm) to delete, ▶ to listen in the browser, and the total length.
  - **Loops forever:** after the last track it starts again from the first, with no gap (ffmpeg concat demuxer + `-stream_loop -1`, read in real time).
  - Settings under **Sound**: `audio` (`silent` / `music`), `music_order` (`in order` / `shuffle`, a new shuffle each start), `music_volume` (0-100 %), `music_to_media_server` (also send the sound to OBS / VLC / HLS; off by default).
  - Changing the playlist while publishing restarts the encoder at once. This doesn't count as a failure and has no backoff.
  - `status.audio` gives the mode, track count, total length and `now_playing` (name, position, track number). The summary shows ♪ and the track name, and the panel highlights the playing track.
  - With `audio` = `music` but no tracks, it falls back to silence and the panel warns.
  - Endpoints: `GET/POST /plugins/publish/music`, `DELETE /plugins/publish/music/<id>`, `POST /plugins/publish/music/<id>/move`, `GET /plugins/publish/music/<id>/audio`.
- docs/STREAMING.md "Music" section (how to, looping, who hears it, copyright, API). README feature line.

## 2026-12-08 (21) — stream to several platforms: YouTube, Twitch, Facebook, Kick, custom

### Added
- **Publishing to several streaming platforms at once**, from one encode, so there's no extra CPU per platform.
  - Sections for **YouTube, Twitch, Facebook, Kick** and **Custom RTMP / SRT**, each with `<platform>_enabled`, `<platform>_url` (the platform's default ingest server) and a secret `<platform>_key`.
  - Default servers:
    - Twitch: `rtmp://ingest.global-contribute.live-video.net/app` (global ingest);
    - Facebook: `rtmps://live-api-s.facebook.com:443/rtmp/`;
    - Kick: `rtmps://fa723fc1b171.global-contribute.live-video.net/app`.
  - Custom accepts `rtmp://`, `rtmps://` or `srt://`, with an optional key appended as `/<key>`. SRT is sent as MPEG-TS.
  - Each destination has its own state in the panel, and a failing one is retried without interrupting the others (as before for local / YouTube).
  - A missing key gives an error naming the platform and where to find the key.
- `status.warnings` in the publish plugin: a bitrate above a platform's limit (Twitch 6000 kbps, Kick 8000 kbps), and the total upload needed when several platforms are on.
- Plugin settings panel (all plugins):
  - `"group_switch": True` on a bool setting makes it its group's on/off switch: the rest of the group, secrets included, is hidden while it's off;
  - a plugin's `status.warnings` is shown in the heads-up box.

### Changed
- Silent audio is now AAC at **48 kHz** (was 44.1 kHz), which Twitch's guidelines ask for and the other platforms accept.
- Stream keys are hidden in status URLs for every platform. `mask_url` now parses the URL: it hides the last path part, the query string, and a password.
- Plugin panels: each secret is shown at the end of its own group instead of all secrets after the settings.
- Publish panel: destination states are hidden while stopped (they were stale).
- Existing YouTube settings and key keep their names (`youtube_enabled`, `youtube_url`, `youtube_key`), so nothing needs to be re-entered.
- docs/STREAMING.md: platform table (default servers, where the keys are, limits), settings for all platforms, upload bandwidth. README and docs/PLUGINS.md (`group_switch`, `warnings`) updated.

## 2026-12-08 (20) — install script

### Added
- **`scripts/install.sh`**: one command to install campi and run it as a service. Safe to run again: later runs update everything and restart campi (`git pull && sudo bash scripts/install.sh`).
  1. apt: `python3-venv`, `v4l-utils`, `git`, `curl`, and OpenCV's libraries: `libgl1`, plus `libglib2.0-0t64` on Debian 13 or `libglib2.0-0` on Debian 12.
  2. `venv/` created as the service user, `pip install --upgrade -r requirements.txt`, then an import check that stops with the real error if something is missing.
  3. The OAK udev rule (`/etc/udev/rules.d/80-movidius.rules`), so a normal user can open OAK cameras, and the `video` group for webcams.
  4. `/etc/systemd/system/campi.service`, generated for the actual folder, user and port.
     - `Environment=` lines from an existing one are kept, and an existing port is kept unless `--port` is given.
     - An enabled `campi_systemlvl.service` is disabled.
     - The service is enabled and restarted.
  5. Checks: whether the user has passwordless sudo (needed by Wi-Fi, restart and plugin installs from the page), and that the server answers.
  - Options: `--with-streaming` (runs `plugins/publish/install.sh`), `--port`, `--user`, `--no-service`, `--uninstall` (removes the service and udev rule, keeps code, venv, config and data).

### Changed
- README: new "Quick install" section (clone, run the script, open the page). The manual steps are kept under "Manual install", now with the OAK udev rule.
- **Removed `campi.service` and `campi_systemlvl.service` from the repository.** The install script generates the service file, so they were redundant and hard-coded `User=pi` and `/home/pi/campi_server`. The system-wide apt setup is dropped: `depthai` needs pip anyway. The README "Run as a service" section now shows the service file inline for manual setups and explains upgrading from the old files.
- README: a "Quick start" right under the introduction (clone, run the script, open the page, how to update), and the installer listed under Features → Reliability.
- "Passwordless sudo" explained in the README: Raspberry Pi OS 6.2 (April 2026) turned it off by default on new installations; how to turn it on (raspi-config / Control Centre, or a sudoers file).

## 2026-12-08 (19) — restart campi from the Settings page

### Added
- Settings → **Server** tab: when the server started (uptime), its systemd service and user, and a **Restart campi** button.
  - Confirm first, then the page shows "Restarting… N s", waits until a new server process answers, and reloads.
  - Use it after updating a plugin's code or Python packages. A shortcut link is on the Plugins tab.
- `system.py`: the current user, passwordless-sudo check (shared with plugin installs), which systemd service the server is, and the restart itself.
  - The service is read from `/proc/self/cgroup`, so it works for `campi.service` and `campi_systemlvl.service` alike.
  - The restart runs `systemctl restart --no-block <unit>` (with `sudo -n` unless root) about a second after the response is sent. systemd then stops the server normally (camera and plugins shut down) and starts it again.
- `GET /server`: `started` (changes on every restart), `uptime_s`, `pid`, `user`, `unit`, `restart` (allowed, reason).
- `POST /server/restart`: `202`, or `409` with the reason when the server isn't a systemd service or can't use sudo without a password.

### Changed
- docs/PLUGINS.md: how pip plugins are installed (site-packages, not `custom_plugins/`), updated, removed and developed (`pip install -e`); restart from Settings. README: "Restarting from the web page".

## 2026-12-07 (18) — Settings page: plugin management and Wi-Fi

### Fixed
- **`plugins/publish/install.sh` stopped with "this ffmpeg has no libx264 encoder" even though ffmpeg had it.** `ffmpeg -encoders | grep -q libx264`: `grep -q` stops reading at the first match, ffmpeg then gets SIGPIPE (exit 141), and `set -o pipefail` turned that into a failure. The script now captures ffmpeg's output first and checks it afterwards (same for the version line). The server's own ffmpeg check was not affected.

### Added
- **Settings page** (`/settings`, ⚙ link on the main page) with two tabs.
  - **Plugins:** a card per plugin with its version, source, active/running state, requirements (✓ / ✗ with the fix) and load errors.
    - **Activate / Deactivate:** show or hide the plugin on the main page, immediately and without a restart.
    - **Install buttons** for the plugin's install script, with a confirmation step and the script's output shown live.
    - **Look for new plugins.**
  - **Wi-Fi:** the existing Wi-Fi setup, moved from the main page and laid out as a form; messages (e.g. "SSID is required") are now shown.
- **Active / inactive plugins** (separate from on/off).
  - Inactive plugins are only read (name, requirements, install script): never created, started or given endpoints, and hidden from the main page; their settings are kept. Deactivating a running plugin stops it.
  - Built-in plugins start active. Plugins you add (`custom_plugins/`, pip) start inactive.
  - Stored in `config/plugins.json`.
  - Endpoints `POST /plugins/<name>/activate|deactivate`. Using an inactive plugin gives `409`.
- **Install scripts from the web page.**
  - `PluginDefinition.install_script` (a bash script inside the plugin's folder) and `install_actions` (button label → arguments). The publish plugin offers *Install / update*, *Install ffmpeg only* and *Remove MediaMTX*.
  - `POST /plugins/<name>/install {"action": ...}` → `202` and a job. `GET /plugins/<name>/install` returns its state, exit code and output (colour codes removed, last 3000 lines).
  - Scripts run as root with `sudo -n` (or directly when the server is root); one at a time, 30-minute limit. Requirements are re-checked when one finishes.
  - `GET /plugins` → `web_install` says whether installing from the page works here, and why not. `CAMPI_WEB_INSTALL=0` turns it off.
- **Rescan:** `POST /plugins/rescan` finds plugin folders and pip packages added since the server started, and retries plugins that failed to load.

### Changed
- Plugin endpoints are dispatched by the server (`/plugins/<name>/<path>`), so they appear and disappear with activation. For plugins, `register_routes(bp)` keeps the same `@bp.route(rule, methods=[...])` usage. Reserved first path parts: `start`, `stop`, `install`, `activate`, `deactivate`, `panel.js`.
- Main page: panels only for active plugins, a note with a link to Settings when none are active, and the "not set up" box links to the install buttons in Settings. Wi-Fi moved to Settings.
- `/configure_wifi` returns to `/settings#wifi` instead of the main page.
- `plugins/publish/install.sh` sets `DEBIAN_FRONTEND=noninteractive`.
- `.gitignore`: `config/plugins.json`.
- docs/PLUGINS.md (Settings page, install scripts, sudo, activation), docs/STREAMING.md (installing from the page) and README updated.

## 2026-12-07 (17) — plugins; publishing becomes a plugin; timelapse plugin

### Added
- **Plugin system**, so features built on the camera's output can be added without changing the server, and shared.
  - `campi_plugin.py`: the public, versioned plugin API (`API_VERSION = 1`).
    - `PluginDefinition` and the `Plugin` base class (`start`, `stop`, `status`, `settings_changed`, `register_routes`).
    - `Frame` / `Capture` (camera data), `Unavailable`.
    - Requirement checks: `Binary`, `PythonPackage`, `TCPService`, or your own `Requirement`.
  - `plugin_manager.py`:
    - Discovery in `plugins/` (built in), `custom_plugins/` (yours, git-ignored), and pip packages with an entry point in `campi.plugins`. The first plugin with a name wins.
    - Load errors (import failure, duplicate name, newer API, bad definition) are listed per plugin and don't affect the rest.
    - Settings are validated with the pipeline-param rules. `"live"` settings apply without a restart; other changes restart the plugin.
    - Secrets are stored mode 600 and never returned. An `"env"` variable can override a secret.
    - Requirements are checked (cached 3 s): a missing required one blocks switching on (`409`); an optional one gives a warning.
    - On/off is remembered and restored at boot, and plugins are stopped cleanly at shutdown.
  - Each plugin gets a context (`ctx`): `settings`, `secrets`, `config_dir`, `data_dir`, `log()`, `requirements()`, `camera_info()`, `latest_frame()`, `capture()`. Plugins never touch the camera object, so camera changes don't break them.
  - Endpoints: `GET /plugins`, `GET/POST /plugins/<name>`, `POST /plugins/<name>/start|stop`, `GET /plugins/<name>/panel.js`, plus each plugin's own routes under `/plugins/<name>/`.
  - Web page: one generic panel per plugin, built from its settings spec. It has a setup box (what's missing, the install command) or a heads-up for optional requirements, the state and summary, the settings (secrets as password fields, stream-name suggestions), and Save / Start / Stop. A plugin can add a `panel.js` (`campi.registerPanel(name, {render(el, info)})`) for its own status. Plugins that failed to load show their error.
  - `paths.py`: `DATA_DIR` (`data/`, or `CAMPI_DATA_DIR`) for files plugins produce, `BUILTIN_PLUGINS_DIR`, `CUSTOM_PLUGINS_DIR`.
  - `docs/PLUGINS.md`: using plugins, the timelapse plugin, writing a plugin (complete tested example), API reference, sharing with pip, safety.
- **Timelapse plugin** (`plugins/timelapse/`):
  - Saves a capture every `interval_s`: the chosen streams (PNG, depth stays 16-bit; or JPEG), data outputs and metadata with calibration, in `data/timelapse/<day>/`.
  - Clean-up by `keep_days` and `max_size_gb`; it only deletes its own files.
  - Pauses when free disk space is below `min_free_gb`, and skips captures while the camera reconnects.
  - All settings apply without a restart.
  - Endpoints `latest` (JPEG preview), `sets` (recent captures), `files/<day>/<file>` (download). Its panel shows the latest images and disk use.
- `/capture`'s logic split into `capture_request()` / `capture_metadata()`, shared with plugins (`ctx.capture()`).

### Changed
- **Publishing is now the built-in `publish` plugin** (`plugins/publish/`); `publisher.py` moved to `plugins/publish/publisher.py`. Behaviour is unchanged.
  - The install script and service moved: `scripts/install_streaming.sh` → `plugins/publish/install.sh`, `scripts/mediamtx.service` → `plugins/publish/mediamtx.service`.
  - Its requirements (ffmpeg with libx264; MediaMTX installed / running) are now plugin requirements.
  - Endpoints are `/plugins/publish...`. `/publish`, `/publish/start` and `/publish/stop` still work, with the status fields also at the top level as before.
  - Settings moved to `config/plugins/publish/` (`settings.json`, `secrets.json`). Existing `config/publish.json` and `config/secrets.json` are moved there automatically on first start.
- `/current_config`: the `publish` summary is replaced by `plugins` (`{name: {enabled, running, state}}`).
- `.gitignore`: `config/plugins/`, `data/`; `custom_plugins/` has its own `.gitignore` like `custom_pipelines/`.
- README and docs/STREAMING.md updated for the plugin layout.

## 2026-12-07 (16) — publishing panel shows what's installed

### Changed
- **The Publishing panel no longer pretends streaming works when it isn't installed.** Before, with no ffmpeg, it showed all settings, an enabled Start button and viewer links, and only failed after you pressed Start.
  - Nothing installed: a setup box lists what's missing (ffmpeg, MediaMTX) with the command to run. Settings are hidden behind "show the settings anyway", and Start is disabled.
  - ffmpeg installed, MediaMTX not installed or not running: a heads-up with the install or `systemctl start` command. Viewer links are hidden until the media server is reachable. YouTube-only still works.
  - The panel updates by itself within a few seconds of installing; campi doesn't need a restart.
- The server checks the requirements: `ffmpeg` on the PATH with the libx264 encoder, and the media server (MediaMTX installed; a TCP connection to `local_url`). Results are cached for 3 s.
- `GET /publish` includes `requirements` (`ffmpeg`, `media_server`, `ready`, `problems`, `warnings`, `install`).
- `POST /publish/start` (or `/publish` with `"enabled": true`) returns `409` with what's missing when ffmpeg isn't installed, and publishing stays off. Before, it switched on and sat in an error state.
- Installer and docs: no `systemctl restart campi` step after installing; commands shown as `sudo bash scripts/install_streaming.sh` (works even if the file lost its executable bit).

## 2026-12-07 (15) — streaming to OBS, VLC, browsers and YouTube

### Added
- **Publisher** (`publisher.py`): sends one camera stream as H.264 video to a media server (MediaMTX) and/or YouTube Live.
  - A background thread takes the latest frame of the chosen stream (`source_stream`, default: the camera's selected stream), scales it to the output size with black bars if needed, and feeds ffmpeg at a constant frame rate.
  - ffmpeg encodes once (libx264 `ultrafast`/`zerolatency`, keyframe every 2 s, CBR) and sends to every destination through its `tee` output. YouTube also gets the silent AAC track it requires.
  - Placeholder picture while the camera is missing, reconnecting or being reconfigured; the broadcast is not interrupted.
  - ffmpeg restarted with backoff (2 s to 60 s). A failed destination (MediaMTX down, wrong key) is reported on its own while the others continue, and retried after 30 s.
  - Settings in `publish.json`; on/off state remembered, so publishing resumes after a reboot.
- **YouTube stream key handling**: stored in `secrets.json` (mode 600, git-ignored), never returned by the API or page, masked in status (`.../live2/********`), sent over RTMPS. `CAMPI_YOUTUBE_KEY` environment variable overrides it.
- Endpoints `GET/POST /publish`, `POST /publish/start`, `POST /publish/stop`. Viewer URLs (RTSP / WebRTC / HLS) are included for the default MediaMTX setup. `/current_config` has a short `publish` summary.
- Web page **Publishing** panel: settings generated from the spec (stream suggestions from the current pipeline), password field for the key, Save / Start / Stop, live state of each destination, viewer links.
- `scripts/install_streaming.sh`: installs ffmpeg (apt) and the latest MediaMTX for the Pi's CPU (checksum verified), as the `mediamtx` systemd service (`scripts/mediamtx.service`; unprivileged, restarts on failure, starts on boot). Never overwrites an existing MediaMTX config. Options `--ffmpeg-only`, `--uninstall`, `MEDIAMTX_VERSION=`.
- `docs/STREAMING.md`: how it works, install, OBS / VLC / browser / YouTube steps, CPU cost, failure behaviour, security notes, troubleshooting.
- Pipeline/settings spec: new `string` setting type (text field in the web page; with `allow_empty`, `max_length`, `schemes` for URLs, `forbidden_chars`).

### Changed
- `.gitignore`: `config/publish.json`, `config/secrets.json`.
- README: streaming feature, install step, endpoints section, config files; roadmap item "RTSP / H.264" replaced by "hardware H.264 on OAK cameras".

## 2026-12-07 (14) — README overview

### Changed
- README introduction rewritten to describe the server as it is now: webcams and OAK cameras, pipelines, the data API, and reliability for unattended rigs.
- "In the project pipeline" updated. Computer-vision outputs are done (pipelines, `rgbd`, `yolo coco`); the open items are authentication, lighter per-viewer video, live camera controls, and RTSP / H.264.
- Features list reorganised (cameras, images and data, pipelines and settings, reliability, web page, clients), with links to the detailed sections. Added a contents line.
- Requirements list updated (DepthAI v3, `v4l-utils`, internet on first YOLO start).

## 2026-12-07 (13) — absolute config paths, CAMPI_CONFIG_DIR

### Fixed
- **The server only worked when started from the repository folder.** `app.py` and `camera/pipelines/__init__.py` looked for `config/` in the current directory. Started anywhere else (e.g. `python3 ~/campi_server/app.py` from the home folder), it crashed at startup with `FileNotFoundError: config/custom_pipelines.default.json`, and a camera configured from such a run could be saved in the wrong place. All paths are now absolute.

### Added
- `paths.py`: one place for the server's paths. `BASE_DIR` is the repository folder; `CONFIG_DIR`, `CAMERA_CONFIG_PATH`, `CUSTOM_PIPELINES_CONFIG` and `DEFAULT_PIPELINES_CONFIG` are derived from it.
- `CAMPI_CONFIG_DIR` environment variable: keep `last_camera_config.json` and `custom_pipelines.json` in another folder (created if missing; `~` allowed). The built-in pipeline list is always read from the repository. Both service files have it as a commented-out `Environment=` line.
- The pipeline loader puts the repository folder on Python's import path, so pipelines in `custom_pipelines/` import from any working directory.
- Startup log line `Configuration folder: …`.
- README "Configuration files" section; `docs/PIPELINES.md` notes where `custom_pipelines.json` lives.

### Removed
- Unused `CUSTOM_PIPELINE_DIR` in `camera/pipelines/__init__.py`.

## 2026-12-07 (12) — docs: repository name, service setup

### Changed
- The repository is now `campi_server`. The README clone command (`https://github.com/mohas95/campi_server.git`) and the paths in `campi.service` and `campi_systemlvl.service` (`/home/pi/campi_server`) are updated.
- README "Running the Server" rewritten:
  - development and Gunicorn commands use the venv;
  - the stale inline service example is replaced by instructions for installing the repository's own service files, with a table of which one to use;
  - adds `journalctl` / `systemctl` commands.
- README "Installation" now starts with cloning the repository.

### Removed
- `camera/pipelines/SpatialDepth.py` (never loaded; superseded by `rgbd`), `test/client_video_feed.py` (duplicate of `test/client.py`), `assets/Plan.xopp`.
- Unused code: `allCam.all_cam_output_meta`, unused imports in `app.py`, commented-out blocks in `camera/pipelines/__init__.py` and `allCam.py`.

## 2026-12-07 (11) — YOLO pipeline

### Added
- **`yolo coco` pipeline** (`camera/pipelines/yolo.py`): COCO object detection running on the OAK. It follows Luxonis' DepthAI v3 detection-network example (`DetectionNetwork.build(camera, NNModelDescription("yolov6-nano"), fps)`, `passthrough` and `out` queues, `getClasses()`).
  - Streams `rgb` (the exact frame analysed) and `annotated` (boxes drawn).
  - Data `detections` (label, label_id, confidence, normalised box; `[]` when nothing is found).
  - Sync group `det` = rgb + detections, paired by sequence number.
  - Settings `model`, `fps`, `confidence_threshold`.
  - Listed in `config/custom_pipelines.default.json`.
  - The model is downloaded from the Luxonis model zoo on first start (internet needed once).

### Changed
- Discovery (`/devices`) no longer builds pipelines whose `outputs` is a fixed dict: their stream names are known without opening the device. This avoids slow builds (e.g. a model download) when the web page loads.

## 2026-12-07 (10) — data in sync groups, live matched sets

### Added
- **Sync groups can include data outputs**, e.g. `sync_groups={"det": ["rgb", "detections"]}`. Members returned in the same transform call form one *matched set*: a frame together with the data computed from that frame.
- **`/capture` accepts data names** (`?streams=rgb,detections`). Data values from the same moment go in `metadata["data"]`, and images in the file as before. A data-only capture is just the metadata.
- **`GET /groups`**: each group's members (images / data), measured rate and set count.
- **`GET /groups/<group>/live`**: live `multipart/mixed` stream of matched sets. Per set:
  - a JSON part with `seq`, times and data;
  - then one part per image (`?format=jpg|png|raw`, `?range=` for depth).

  Every part carries a `Content-Length`. Encodes are shared between viewers, and the stream survives reconnects (status parts, then sets resume on the same connection).
- `PipelineDefinition.data_outputs`: optional description of non-image outputs, shown in `/streams` and `/pipelines`.
- `test/live_client.py`: reads the live stream, prints each set, and `--show` displays it with detections drawn (lists of `{box, label, confidence}` with normalised boxes).
- `docs/PIPELINES.md`: data members in sync groups, `data_outputs`, and the "return the data key even when empty" rule.

### Unchanged
- Image-only sync groups, `/data`, video, webcams (no groups: `/groups` is `{}`), and all existing pipelines.

## 2026-12-07 (9) — pipeline guide

### Added
- `docs/PIPELINES.md`: how to write DepthAI pipelines. It covers:
  - a quick start (file in `custom_pipelines/`, registration in `config/custom_pipelines.json`);
  - how the server calls `build_fn` and the transform (discovery, start, loop, reconnect);
  - the contracts for `build_fn`, the transform return value, `outputs`, `sync_groups`, `params` and `profiles`;
  - two complete examples (a synchronised stereo pair; a brightness monitor with a data output and a setting used in the transform);
  - testing steps, and rules and pitfalls.

  All code in the guide was run against the server: loaded from the config, configured through the API, frames, `/capture`, `/data` and profiles.
- README links to the guide.

## 2026-12-07 (8) — sensor-size fitting, rollback on failed changes

### Fixed
- **`allCam` with size 1920x1080 failed to start on an OAK-D Pro** ("No available sensor config available for requested output configurations"). The size applies to every camera module, and the 1280×800 stereo cameras can't produce 1920×1080. Each module's output size is now fitted to its sensor (new `camera/pipelines/sensor_utils.py`, using `device.getConnectedCameraFeatures()`): scaled down with the aspect ratio kept and logged. For example, 1920×1080 gives 1920×1080 on the colour camera and 1280×720 on the stereo cameras. `rgbd` does the same for `rgb_size`, for OAK models with a 1280×800 colour sensor.
- **A configuration or settings change that failed on the device left no camera running.** The old camera was already stopped. `/configure` and `POST /pipeline/params` now restart the previous configuration when the new one fails to start, and return `"rolled_back": true`. The web page reports "previous settings restored" (Apply settings) or "The previous camera configuration was restored" (Configure).

## 2026-12-07 (7) — pipeline settings

### Added
- **Pipeline settings.** A `PipelineDefinition` can declare `params`, `profiles` and `default_profile`. Each param declares:
  - type (`int`, `float`, `bool`, `choice`, `size`), default, limits/choices, description and group;
  - `live` if it applies without a restart.

  Values are validated and type-converted, and passed to `build_fn`; sizes arrive as `(w, h)` tuples.
- `GET /pipelines`, `GET /pipelines/<name>`: every pipeline's settings, profiles and sync groups (with `param_order`, since Flask sorts JSON keys).
- `/configure` accepts `params` and `profile` for DepthAI cameras. They are validated *before* the running camera is stopped, so a bad value no longer leaves you with no camera.
- `GET`/`POST /pipeline/params`: read or change the running pipeline's settings. Unspecified settings keep their current value. Changes to `live` settings apply instantly; anything else restarts the pipeline with the same device and stream.
- `/current_config` shows `params` and the matching `profile` (`null` = custom). The effective values are saved with the camera configuration and restored after a restart or crash.
- **Web page settings panel**, generated from the declarations:
  - grouped inputs with descriptions and ranges;
  - a profile dropdown (shows *(custom)* once edited) and "Reset to profile";
  - "Apply settings" for the running pipeline (reports *applied instantly* or *pipeline restarted*);
  - the settings are also sent with Configure.
- `rgbd` settings and profiles:
  - `near` (default; 400p + extended disparity, ~20 cm minimum, display 150–1000 mm) and `far` (800p + subpixel, ~70 cm minimum, display 500–6000 mm);
  - new `subpixel` and `mono_resolution` settings;
  - the display range (`depth_display_min_mm` / `depth_display_max_mm`) is live.
- `allCam` settings: `size`, `fps`.
- `?range=min,max` or `?range=auto` on `jpg` frames and on `/streams/<name>/video` and `/video_feed`: per-request depth colour scale.

### Fixed
- The `rgbd` depth preview looked like it couldn't see past 1 m: its colour scale stopped at 1000 mm, so everything further was the same dark blue. The real values were never clamped. The scale is now adjustable (live setting, `far` profile, `?range=`), and the `far` profile also improves depth at range.

### Changed
- `PipelineDefinition.build(pipeline, device, params)` takes the resolved settings; `default_build_params` still works for pipelines without declared settings.
- A saved configuration with invalid settings is reported once at startup ("saved configuration is invalid: …") instead of being retried forever.

## 2026-12-07 (6) — data API and RGB + depth pipeline

### Added
- **General data API.** The endpoints describe the shape of the data; use cases live in pipelines.
  - `GET /streams`: streams with metadata, sync groups, default stream, health.
  - `GET /streams/<name>/frame?format=png|raw|jpg|npy` and `GET /streams/<name>/video`.
  - `GET /capture?streams=…&format=npz|zip`: several streams from the same moment plus metadata (timestamps, device timestamps, camera, calibration) in one file.
  - `GET /calibration`: per-stream intrinsics at the stream's resolution, distortion and stereo baseline (DepthAI); `404` for webcams.
  - `GET /data`, `GET /data/<name>`: a pipeline's non-image outputs. Pipelines could always return `data`, but the server never exposed it before.
  - `default` works as a stream name for every camera.
- **`rgbd` pipeline** (`camera/pipelines/rgbd.py`): colour 1280×960 plus depth in mm (uint16), aligned pixel-for-pixel and synchronised, following Luxonis' DepthAI v3 depth-align example (extended disparity, `inputAlignTo` on RVC2, `ImageAlign` on RVC4). It is in `config/custom_pipelines.default.json`. Minimum distance is about 20 cm.
- `PipelineDefinition` gains `outputs` (per-stream metadata: kind, dtype, units, range, aligned_to, calibration, …) and `sync_groups`. The transform can also return device `timestamps`. Existing pipelines keep working: `get_output_meta` is derived from `outputs`, and `output_meta_fn` remains as a fallback.
- `camera/display.py`: shared conversion of any frame to a viewable image. Depth is colour-coded on the stream's *fixed* range (no flicker), and 0 = black. Used for `jpg` and MJPEG, including `/video_feed` on a depth stream.
- `test/capture_client.py`: example client (streams, capture with retries on `503`, saves PNG and metadata, prints depth and intrinsics).

### Changed
- Webcams appear in the data API as one stream, `image`. Their capture, reconnect and format handling are unchanged.
- `allCam` describes its streams (one colour stream per camera module, with calibration socket).
- `DepthAICamera` reads the device calibration once per open, keeps the latest frames of each sync group together, and clears groups and data on failure, so a crashed camera never returns stale captures.
- The old endpoints are unchanged and accept `?stream=default`.

## 2026-12-07 (5) — H.264 webcams

### Fixed
- **Selecting H.264 on a webcam gave an endless error loop.** OpenCV's V4L2 backend can't decode compressed video streams. Every read failed with `reshape: The total number of matrix elements is not divisible...`, logged about 20 times a second, and the camera reconnected with the same setting forever.
  - `/devices` no longer offers H.264, H.265/HEVC, VP8/VP9 or MPEG. They are listed separately under `unsupported_formats`.
  - `/configure` rejects them with a `400` that suggests MJPG.
  - A saved configuration using one of them is not restored at startup; the server asks for manual configuration.
  - `V4l2Camera` reads a few frames before `/configure` succeeds, so any other undecodable format also fails with a `400` immediately.
  - If frames have *never* decoded since the device was opened, the camera stops with the new `health.status = "error"` instead of reconnecting forever. Decode errors on a camera that was already working are still treated as a temporary failure, which reconnects.
  - A read error is logged once per streak instead of on every read.
- `/video_feed` ends the stream when the camera is in `error` (nothing will arrive), instead of showing "reconnecting".

## 2026-12-07 (4) — fix crash on OAK unplug, restore saved camera at startup

### Fixed
- **Unplugging an OAK crashed the whole server** (segmentation fault in `dai::DeviceBase::closeImpl` → `DeviceGate::getState`). depthai v3's built-in automatic reconnect ran in its own thread and closed the device at the same moment as our reconnect. `camera/__init__.py` now sets `DEPTHAI_RECONNECT_TIMEOUT=0` (depthai's documented switch) before depthai is imported, so our reconnect is the only one. `app.py` imports `camera` first to guarantee the order.
- `DepthAICamera` no longer calls `close()` on a device that depthai's watchdog has already closed (checks `isClosed()`).

### Added
- **Saved camera restored in the background at startup, with retries.** Before, if the saved camera wasn't connected when the server started (Pi rebooted, OAK still booting, server restarted after a crash), the server printed "Previous camera configuration invalid" and ran with no camera until someone configured it by hand. Now it keeps checking (2 s, slowing to 30 s) and starts the camera when it appears. Frame endpoints return `503` with `"waiting for saved camera <id> to appear"` while it waits. A manual `/configure` cancels the wait. If the device is present but no longer supports the saved settings, the server stops waiting and asks for manual configuration.
- `RestartSec=5` in both service files, so systemd brings the server back 5 s after a crash.

## 2026-12-07 (3) — requirements

### Changed
- `requirements.txt` now lists only the packages the code uses directly, without version pins: `flask`, `gunicorn`, `numpy`, `opencv-python`, `depthai`, `requests`. pip pulls in Flask's own dependencies (Werkzeug, Jinja2, click, ...) automatically.
- Removed `eventlet` (never used) and its dependencies `dnspython` and `greenlet`.
- Added `requests`, which the clients in `test/` need.

## 2026-12-07 (2) — automatic reconnect

### Added
- **Automatic reconnect for crashed or stalled cameras** (DepthAI and V4L2). A camera counts as failed if the device raises an error, or sends no frame for 5 s (15 s after opening). It then closes the device and reopens it with the same settings, waiting 1, 2, 4 ... up to 30 s between attempts, until it works again. Before, a crashed camera stayed dead until someone pressed Apply in the web page or restarted the service. Shared logic and timings are in the new `camera/health.py`.
- **Stale frames are never served.** Before, `/raw_frame` and `/lossless_frame` kept returning the last frame from before a crash, with a `200`, indefinitely. A capture client could log the same old image against new poses and sensor readings. Now a failed camera drops its frames, and these endpoints return `503` with `"camera reconnecting (last error: ...)"`. A single DepthAI stream that stops while others continue is handled the same way.
- `X-Timestamp` header (capture time, Unix seconds) on `/raw_frame` and `/lossless_frame`.
- `health` block in `/current_config`: `status`, `last_frame_age_s`, `last_error`, `last_error_time`, `reconnect_count`, `consecutive_failures`.
- `/video_feed` stays open while the camera reconnects. It shows a "camera reconnecting..." frame once a second, then resumes real frames on the same connection.
- Web UI shows the camera status (`ok`, `reconnecting: <error>`, reconnect count) and refreshes it every 5 s.
- Both camera classes have `get_latest(stream)` → `(frame, capture_time)`, plus `health()` and `is_healthy()`.

### Changed
- `allCam` transform: if *every* queue fails (the device is gone), it raises so the camera reconnects. Before, it printed an error for every queue about a thousand times a second.
- `DepthAICamera` reads device details (product name, board, camera modules) once per open, so `/current_config` no longer queries the device and works while it is reconnecting.
- Frame sequence numbers keep increasing across reconnects, so open streams continue correctly.
- `stop()` waits up to 20 s for a DepthAI worker that is in the middle of opening the device, and a worker that finishes opening after a stop closes the device again. A camera that is being reconfigured during a reconnect is never left open.
- The change log file is renamed `changes.md` → `CHANGES.md`.

## 2026-12-07 (1) — bug fixes and stream performance

### Fixed
- `/configure` without a valid `type` returned `{"status": "ok"}`, did nothing, and overwrote the saved startup configuration. It now returns `400` and saves nothing. The README example, which had no `type` field, is corrected.
- A failed `/configure` (device can't be opened, unknown pipeline) left a stopped camera in place: `/video_feed` returned nothing forever and the client got an HTML 500 page. Now no camera is left running, the saved configuration is untouched, and the client gets a JSON error (`400` for a bad request, `500` if the camera won't start).
- Two `/configure` requests at the same time could both open the device ("device already in use" or a leaked handle). A dedicated lock now covers the whole reconfigure; a second request gets `409`.
- DepthAI devices were opened up to three times at startup, and once more on every `/devices` call, just to list stream names. Stream names are now cached per device after the first look.
- `get_pipelineinfo` built every pipeline into one `dai.Pipeline`, so two pipelines using the same camera socket could fail together and stop the server from starting. Each pipeline is now built separately; a pipeline that fails is logged and skipped, and so is a device that can't be opened.
- `DepthAICamera` left the device open if building or starting the pipeline failed. It now closes it.
- `V4l2Camera` didn't check that the device opened, so a bad device ran a reader thread that never produced frames. It now raises an error, which `/configure` reports. `stop()` no longer waits forever for a stuck reader thread (2 s timeout).
- `/raw_frame` crashed on single-channel frames (e.g. depth) because it assumed 3 channels. It now sends `X-Channels: 1`, and `test/client.py` reshapes accordingly.
- `test/client.py`: `cv2.destroyAllWindows("video feed")` raised an error; it is now `cv2.destroyWindow("video feed")`.
- README: the minimum Python is 3.10, not 3.9 (`Callable | None` in `pipeline_definition.py` fails on 3.9). Fixed the `guinicorn` typo.

### Changed
- **Video streaming is paced to the camera.** `/video_feed` used to resend the latest frame in a tight loop, re-encoding it every time for DepthAI. With a 20 fps test camera, one viewer got about 1.9 million duplicate frames in 2 s and a CPU core stayed at 100%. Each frame now gets a sequence number, and streams wait (on a `threading.Condition`) for a new one. Result: 41 frames in 2 s, near-zero idle CPU.
- **One JPEG encode per frame, shared by all viewers.** It is done on demand, so `V4l2Camera` no longer encodes frames nobody is watching. Each DepthAI stream has its own sequence number and cache.
- **Streams end when the camera is reconfigured** (the web page already reconnects), and after 10 s without frames. Before, a stream on a dead camera held a server thread forever.
- `/video_feed?stream=<name>` with an unknown DepthAI stream returns `404` listing the available streams. Before, it hung.
- `/configure` checks that `output_stream` exists in the chosen pipeline.
- "No camera" responses are now `503` with `{"error": ...}`. Before, they were `200` with `{"status": ...}`, which clients could mistake for a frame. Clients that check the status code now see the failure.
- Both camera classes share one interface: `wait_new_frame()`, `get_jpg_frame(stream)`, `get_raw_frame(stream)` and `stream_names()`. `app.py` no longer branches on camera type for frames.
- `initialize_cameras()` is now the single place that creates cameras (used at startup and by `/configure`). It validates input and raises `ValueError` for bad configurations.
- Gunicorn `--threads` raised from 4 to 16 in both service files and the README. Each MJPEG viewer holds a thread, so 4 viewers used to block every other request.
- Web UI: shows an alert when `/configure` fails, and shows the error in the "Current" line when no camera is running.
- `python -m camera.depthai_camera <device_id>` takes the device ID as an argument instead of a hard-coded serial number.
- README: documented `?stream=`, error codes, the DepthAI `/configure` body, single-channel raw frames, and gunicorn worker/thread sizing. The change log moved here.

## 0.0.1
- Start integration with DepthAI cameras.
- Access control to prevent pipeline breaking or conflicting stream access.
- Fixes to initialization protocol.
- Custom pipeline builder integrations for DepthAI cameras.
- Change device identifier to `device_id` rather than `device`.
