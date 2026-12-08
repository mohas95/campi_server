# Streaming: OBS, VLC, browsers and YouTube

campi can publish one camera stream as a normal H.264 video stream. This is separate from the
existing `/video` MJPEG view and from the data API. Those keep working at the same time.

Publishing is the built-in **`publish` plugin** (`plugins/publish/`): its panel, endpoints and
settings work like every plugin's ([PLUGINS.md](PLUGINS.md)).

| You want to...                         | Use                                              |
|----------------------------------------|--------------------------------------------------|
| add the camera as a source in OBS      | `rtsp://<pi>:8554/campi` (Media Source)          |
| watch it in VLC / ffplay               | `rtsp://<pi>:8554/campi`                         |
| watch it in a browser, low latency     | `http://<pi>:8889/campi` (WebRTC)                |
| watch it in a browser, any device      | `http://<pi>:8888/campi` (HLS, a few s delay)    |
| go live on YouTube straight from the Pi | YouTube settings in the Publishing panel        |
| get frames/data into your own code     | the data API (`/streams`, `/capture`, `/groups`) |

## How it fits together

```
camera ─▶ campi (latest frame of the chosen stream)
             │
             ├─▶ /video, /streams, /capture, /groups ...   (unchanged)
             │
             └─▶ publisher thread ─▶ ffmpeg (libx264, encodes once)
                                        ├─▶ MediaMTX  rtsp://127.0.0.1:8554/campi ─▶ OBS, VLC, browsers
                                        └─▶ YouTube   rtmps://a.rtmp.youtube.com/live2/<key>
```

- **The publisher** (`plugins/publish/publisher.py`) is a background thread in the campi server. It reads the
  latest frame of one stream the same way a `/video` viewer does, so nothing else is affected. It
  scales the frame to the output size (adding black bars if the shape differs) and writes raw
  frames to ffmpeg at a **constant** frame rate. If the camera is slower, it repeats frames.
- **ffmpeg** encodes the frames to H.264 **once** and sends the result to every enabled
  destination (its `tee` output).
  - YouTube also gets a silent audio track, because YouTube requires one.
  - The media server gets video only.
- **MediaMTX** is a small media server. campi publishes to it once, and it serves any number of
  viewers over RTSP, WebRTC and HLS. Without it, every viewer would need its own encoder on the
  Pi. With it, 10 OBS machines cost the Pi the same as one.
- **YouTube** gets its own copy directly from ffmpeg over RTMPS (encrypted). It does not need
  MediaMTX.

### Why H.264 and why ffmpeg
OBS, VLC, browsers and YouTube all expect a compressed video stream. MJPEG (what `/video` serves)
is just a series of JPEGs: it works in a browser tab but is huge, and most streaming tools don't
accept it. H.264 is the format everything understands.

The Raspberry Pi 5 has **no hardware H.264 encoder** (the Pi 4 had one; the Pi 5 dropped it), so
ffmpeg encodes in software with libx264, using the fastest settings (`ultrafast`, `zerolatency`).
Rough CPU cost on a Pi 5:

| Output     | CPU (of 4 cores)     |
|------------|----------------------|
| 640x360    | ~10-15% of one core  |
| 1280x720   | ~30-45% of one core  |
| 1920x1080  | ~60-90% of one core  |

720p30 at 2500 kbps (the default) is a good balance. Check yours with `htop` (look for `ffmpeg`).

### What happens when things go wrong
| Situation                               | What you see                                                                |
|-----------------------------------------|-----------------------------------------------------------------------------|
| camera unplugged / reconnecting         | the stream keeps going with a grey "campi" placeholder, then the camera returns by itself |
| you change the camera or pipeline       | placeholder for a few seconds, then the new picture (the stream is not interrupted) |
| MediaMTX stopped                        | `local: failed`; YouTube keeps going; local is retried every 30 s           |
| wrong YouTube key / no internet         | `youtube: failed`; local keeps going; YouTube is retried every 30 s         |
| ffmpeg crashes                          | restarted after 2, 5, 10, 20, 30, 60 s                                       |
| Pi reboots                              | publishing starts again by itself if it was on (MediaMTX starts on boot too) |
| ffmpeg not installed                    | the panel shows a setup box with the install command; Start is disabled    |

## Install (once, on the Pi)

**From the web page:** ⚙ Settings → Plugins → Publishing → **Install / update**. It runs the
script below as root and shows its output (see [PLUGINS.md](PLUGINS.md#install-scripts-from-the-web-page)
for how, and how to turn it off). **Or in a terminal:**

```bash
cd /home/pi/campi_server
sudo bash plugins/publish/install.sh
```
campi doesn't need a restart: it checks for ffmpeg and MediaMTX every few seconds.

The script:
1. installs **ffmpeg** with apt;
2. downloads the latest **MediaMTX** for the Pi's CPU from its GitHub releases and checks the
   SHA256 checksum against the one published in the release notes;
3. installs it to `/usr/local/bin/mediamtx` with its config at `/usr/local/etc/mediamtx.yml`.
   An existing config is never overwritten; the new default goes next to it as `.new`;
4. installs and starts the `mediamtx` systemd service. It starts on boot, restarts if it
   crashes, and runs as an unprivileged throw-away user;
5. prints the URLs to use.

Options:
- `--ffmpeg-only` installs only ffmpeg, for YouTube-only setups;
- `--uninstall` removes MediaMTX;
- `MEDIAMTX_VERSION=v1.21.3` installs a specific version.

Run it again any time to upgrade MediaMTX.

Useful commands:
```bash
systemctl status mediamtx          # is it running?
journalctl -u mediamtx -f          # its log (you'll see campi connect as a publisher, viewers come and go)
journalctl -u campi -f | grep publish   # campi's publisher messages
```

## Using it

### Web page
Open `http://<pi>:5000`. The **Publishing** panel shows:
- **if streaming isn't installed yet**: only a setup box saying what is missing (ffmpeg,
  MediaMTX) and the command to run. The settings are hidden (a link shows them, e.g. to enter
  your YouTube key in advance) and Start is disabled. The box disappears by itself once ffmpeg is
  installed;
- the state (`stopped`, `starting`, `publishing`, `restarting`, `error`), each destination's
  state, and the frame rate actually sent;
- a **heads-up** when the media server is enabled but MediaMTX isn't installed or isn't running
  (with the command to fix it). YouTube still works in that case;
- the links for viewers, only when MediaMTX is actually reachable;
- all settings. **Save settings** stores them. **Start publishing** saves and starts. **Stop**
  stops.

| Setting           | Default                            | Meaning |
|-------------------|------------------------------------|---------|
| `source_stream`   | `default`                          | which stream to publish; `default` follows the stream selected for the camera. You can also name one, e.g. `rgb` or `depth` (suggestions appear as you type) |
| `size`            | `1280x720`                         | output size (16:9; other shapes get black bars) |
| `fps`             | `30`                               | output frame rate |
| `bitrate_kbps`    | `2500`                             | video bitrate |
| `preset`          | `ultrafast`                        | encoder speed vs quality |
| `local_enabled`   | on                                 | publish to MediaMTX |
| `local_url`       | `rtsp://127.0.0.1:8554/campi`      | where; the last part (`campi`) is the stream name viewers use |
| `youtube_enabled` | off                                | publish to YouTube |
| `youtube_url`     | `rtmps://a.rtmp.youtube.com/live2` | YouTube's ingest server |
| `youtube_key`     | (empty)                            | your stream key: write-only, see below |

Changing settings while publishing restarts ffmpeg (a second or two of interruption).

### API
```bash
curl http://<pi>:5000/plugins/publish            # settings, requirements, status (state, outputs, view URLs); never the key
curl -X POST http://<pi>:5000/plugins/publish -H 'Content-Type: application/json' \
     -d '{"settings": {"size": "1920x1080", "bitrate_kbps": 4500}}'
curl -X POST http://<pi>:5000/plugins/publish -H 'Content-Type: application/json' \
     -d '{"secrets": {"youtube_key": "xxxx-xxxx-xxxx-xxxx-xxxx"}, "settings": {"youtube_enabled": true}, "enabled": true}'
curl -X POST http://<pi>:5000/plugins/publish/start
curl -X POST http://<pi>:5000/plugins/publish/stop
```
Invalid values give `400` with the reason, and nothing is changed. Turning publishing on while
ffmpeg is missing gives `409`, and it stays off. `requirements` says what's installed (`ffmpeg`,
`MediaMTX`), with `ready`, `problems` (blocking) and `warnings`. The publishing state is in
`status`: `state`, `outputs` (each destination's state), `view` (viewer URLs), `fps_actual`.

The older `/publish`, `/publish/start` and `/publish/stop` still work (same bodies, with the
status fields also at the top level of the response). Prefer `/plugins/publish`.

### OBS
1. Sources, **+**, **Media Source**, give it a name.
2. Untick **Local File**.
3. **Input**: `rtsp://<pi>:8554/campi`.
4. Optional: lower **Network Buffering** to 0-1 MB for less delay. Tick **Restart playback when
   source becomes active**.

Delay is typically 0.5-1 s. If you prefer, a **Browser Source** with
`http://<pi>:8889/campi` (WebRTC) also works and is often lower latency.

### VLC / ffplay
```bash
vlc rtsp://<pi>:8554/campi
ffplay -rtsp_transport tcp -fflags nobuffer rtsp://<pi>:8554/campi
```

### Browser
`http://<pi>:8889/campi` opens MediaMTX's WebRTC player (sub-second delay). `http://<pi>:8888/campi`
is HLS, which works everywhere, including old phones, but lags a few seconds.

## YouTube

1. In **YouTube Studio**: **Create, Go live, Stream** tab. The first time, YouTube may take up to
   24 h to enable live streaming on a new channel.
2. Copy the **Stream key**. Leave the **Stream URL** as is: `rtmps://a.rtmp.youtube.com/live2`
   is already the default. Using a persistent key (the default stream key) means you set it
   once.
3. In the campi Publishing panel: paste the key into `youtube_key`, tick `youtube_enabled`, and
   press **Start publishing**.
4. After 10-20 s YouTube Studio shows the preview and "Excellent/Good connection". Then press
   **Go live** in YouTube Studio. With "auto-start" on, it goes live by itself.

What campi sends matches YouTube's recommendations: H.264, a keyframe every 2 s, constant
bitrate, AAC audio (silent). For 1080p30 YouTube suggests 4500-9000 kbps (set `size` and
`bitrate_kbps`, mind the CPU table above). Your upload speed must comfortably exceed the
bitrate.

### The stream key is a secret
Anyone with it can broadcast on your channel. campi:
- stores it in `config/plugins/publish/secrets.json`, readable only by the user campi runs as
  (mode 600), and separate from the other settings. It is in `.gitignore`, so it is never
  committed. Settings from before publishing became a plugin (`config/publish.json`,
  `config/secrets.json`) are moved there automatically;
- **never returns it**: the API and page only say whether one is set. Status shows the URL as
  `.../live2/********`;
- sends it to YouTube over **RTMPS** (encrypted).

To set it without the web page, set the environment variable `CAMPI_YOUTUBE_KEY` in the service.
It takes precedence over the file. To remove the saved key, use the API:
`curl -X POST http://<pi>:5000/plugins/publish -H 'Content-Type: application/json' -d '{"secrets": {"youtube_key": ""}}'`.

## Security notes (current state)
- campi's own page and API have **no login yet**. Anyone who can reach port 5000 can start/stop
  publishing and replace the YouTube key, but cannot read it. This is on the to-do list with the
  other security work.
- MediaMTX by default lets anyone on the network **watch** and also **publish** to any path.
  On a trusted home/lab network that's fine. Otherwise, add users in
  `/usr/local/etc/mediamtx.yml` (`authInternalUsers`) and restart with
  `sudo systemctl restart mediamtx`. If you add a publish password, put it in `local_url`
  (`rtsp://user:pass@127.0.0.1:8554/campi`).
- Don't forward ports 8554/8889/8888/5000 to the internet.

## Troubleshooting
| Problem | Check |
|---------|-------|
| panel says "Streaming isn't set up" | Settings → Plugins → Publishing → Install / update (or `sudo bash plugins/publish/install.sh`); the panel updates within a few seconds |
| the install button failed | read its output on the Settings page; common causes: no internet, GitHub unreachable, apt locked by an update in progress (try again in a few minutes) |
| "MediaMTX is installed but not running" | `sudo systemctl start mediamtx`; if it stops again, `journalctl -u mediamtx -n 50` |
| `local: failed` (Connection refused) | MediaMTX isn't running: `systemctl status mediamtx`, `journalctl -u mediamtx -n 50` |
| `youtube: failed` | wrong/expired key, or no internet. The error text in the panel is ffmpeg's message. Retried every 30 s |
| YouTube Studio says "no data" | the key belongs to a different stream; or the channel isn't enabled for live yet |
| OBS/VLC show nothing | is the state `publishing` and `local: ok`? Open `http://<pi>:8889/campi` to rule out OBS settings |
| `fps_actual` below the setting / choppy | the Pi can't keep up: lower `size`, keep `preset=ultrafast`, check `htop` |
| picture is grey "campi" | the camera is reconnecting, or `source_stream` names a stream the current pipeline doesn't have (the placeholder says which) |
| picture blocky | raise `bitrate_kbps` (and check upload speed for YouTube) |

## Later options (not built)
- **Hardware encoding on the OAK camera** (its VideoEncoder node). This would bring near-zero Pi
  CPU, but it only works for the colour camera stream and needs pipeline changes.
- Several published streams at once (e.g. `campi_rgb` and `campi_depth`).
- Real audio (a USB microphone) instead of the silent track.
