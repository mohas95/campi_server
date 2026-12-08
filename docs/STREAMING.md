# Streaming: OBS, VLC, browsers, YouTube, Twitch and more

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
| go live on YouTube, Twitch, Facebook or Kick straight from the Pi | that platform's section in the Publishing panel |
| stream to several platforms at once    | turn on several sections: one encode feeds them all |
| stream to another service or your own server | the **Custom RTMP / SRT** section          |
| have music instead of silence          | upload tracks in the panel's **Music** section, set `audio` to `music` |
| get frames/data into your own code     | the data API (`/streams`, `/capture`, `/groups`) |

## How it fits together

```
camera ─▶ campi (latest frame of the chosen stream)
             │
             ├─▶ /video, /streams, /capture, /groups ...   (unchanged)
             │
             └─▶ publisher thread ─▶ ffmpeg (libx264, encodes once)
                                        ├─▶ MediaMTX  rtsp://127.0.0.1:8554/campi ─▶ OBS, VLC, browsers
                                        ├─▶ YouTube   rtmps://a.rtmp.youtube.com/live2/<key>
                                        ├─▶ Twitch    rtmp://ingest.global-contribute.live-video.net/app/<key>
                                        ├─▶ Facebook, Kick ...
                                        └─▶ Custom    any rtmp:// rtmps:// srt:// server
```

- **The publisher** (`plugins/publish/publisher.py`) is a background thread in the campi server. It reads the
  latest frame of one stream the same way a `/video` viewer does, so nothing else is affected. It
  scales the frame to the output size (adding black bars if the shape differs) and writes raw
  frames to ffmpeg at a **constant** frame rate. If the camera is slower, it repeats frames.
- **ffmpeg** encodes the frames to H.264 **once** and sends the result to every enabled
  destination (its `tee` output).
  - Streaming platforms also get a sound track (AAC, 48 kHz), because they require one: silence,
    or your music playlist ([Music](#music)).
  - The media server gets video only.
- **MediaMTX** is a small media server. campi publishes to it once, and it serves any number of
  viewers over RTSP, WebRTC and HLS. Without it, every viewer would need its own encoder on the
  Pi. With it, 10 OBS machines cost the Pi the same as one.
- **Streaming platforms** (YouTube, Twitch, Facebook, Kick, custom) each get their own copy of
  the same encoded stream, directly from ffmpeg. They don't need MediaMTX. Turning on more
  platforms costs **no extra CPU**, but each needs its own upload bandwidth (about
  `bitrate_kbps` + 128 kbps of audio).

### Why H.264 and why ffmpeg
OBS, VLC, browsers and streaming platforms all expect a compressed video stream. MJPEG (what `/video` serves)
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
| MediaMTX stopped                        | `local: failed`; the platforms keep going; local is retried every 30 s      |
| wrong key on one platform / no internet | that platform shows `failed`; the others keep going; it's retried every 30 s |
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
- `--ffmpeg-only` installs only ffmpeg, if you only stream to platforms (no OBS / VLC / browsers);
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
  your stream keys in advance) and Start is disabled. The box disappears by itself once ffmpeg is
  installed;
- the state (`stopped`, `starting`, `publishing`, `restarting`, `error`), each destination's
  state, and the frame rate actually sent;
- a **heads-up** when the media server is enabled but MediaMTX isn't installed or isn't running
  (with the command to fix it). Streaming platforms still work in that case;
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
| `<platform>_enabled` | off                             | stream to that platform: `youtube`, `twitch`, `facebook`, `kick` |
| `<platform>_url`  | the platform's server (below)      | its ingest server; the default is usually right |
| `<platform>_key`  | (empty)                            | your stream key: a secret, write-only (see below) |
| `custom_enabled`, `custom_url`, `custom_key` | off, empty | any other `rtmp://`, `rtmps://` or `srt://` server; the key (optional) is added as `/<key>` |

| `audio`           | `silent`                           | `silent`, or `music`: the playlist from the Music section ([Music](#music)) |
| `music_order`     | `in order`                         | or `shuffle` (a new order each time publishing starts) |
| `music_volume`    | `80`                               | music volume, 0-100 % |
| `music_to_media_server` | off                          | also send the sound to the media server (OBS / VLC / HLS) |

In the panel, each platform's section shows only its switch until you turn it on.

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
`status`: `state`, `outputs` (each destination's state, URL with the key hidden), `view` (viewer
URLs), `fps_actual`, and `warnings` (e.g. a bitrate above a platform's limit).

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

## Streaming platforms

For each platform: copy your **stream key** from its dashboard, paste it into that platform's
`<platform>_key` in the Publishing panel, tick `<platform>_enabled`, and press **Start**. You
can turn on several at once.

| Platform | Default server (`<platform>_url`) | Where the key is | Notes |
|---|---|---|---|
| YouTube | `rtmps://a.rtmp.youtube.com/live2` | YouTube Studio → Create → Go live → Stream | after 10-20 s the preview shows in YouTube Studio; press **Go live** there (or turn on auto-start). A new channel can take up to 24 h to be enabled for live streaming |
| Twitch | `rtmp://ingest.global-contribute.live-video.net/app` (Twitch's global ingest) | Creator Dashboard → Settings → Stream → Primary Stream key | **at most 6000 kbps**: the panel warns above that. You can pick a nearby server from Twitch's ingest list instead |
| Facebook | `rtmps://live-api-s.facebook.com:443/rtmp/` | Live Producer → Streaming software | if Live Producer shows a different server URL, paste that one |
| Kick | `rtmps://fa723fc1b171.global-contribute.live-video.net/app` | Creator Dashboard → Channel → Stream URL and Key | if your dashboard shows a different Stream URL, paste that one. At most 8000 kbps |
| Custom | (none) | your service | Restream, your own RTMP server, an SRT receiver... |

**Settings that suit every platform:**
- **What campi sends:** H.264, a keyframe every 2 s, constant bitrate, AAC audio at 48 kHz
  (silence or your music).
  This matches what YouTube, Twitch, Facebook and Kick ask for.
- **Bitrate:** 720p30 at 2500-4000 kbps is a safe choice. For 1080p30, use 4500-6000 kbps, and
  stay at 6000 or below if Twitch is on. Mind the CPU table above.
- **Upload speed:** it must comfortably exceed bitrate × number of platforms. The panel shows
  the total when more than one is on.

## Music

Instead of silence, the stream can carry a music playlist.

1. In the Publishing panel's **Music** section, choose one or more audio files and press
   **Upload**. MP3, M4A/AAC, FLAC, WAV, OGG and Opus all work.
   - Each file is converted once to FLAC, 48 kHz stereo (lossless, about 5-6 MB per minute) and
     stored in `data/publish/music/`.
   - A file that can't be read as audio is refused right away, with the reason.
   - Up to 300 MB per file.
2. Arrange the playlist: ▲ ▼ to reorder, ✕ (twice) to delete, ▶ to listen in the browser.
3. Under **Sound**, set `audio` to `music`. Optionally set `music_order` to `shuffle` and adjust
   `music_volume`.
4. Start (or keep) publishing. The panel shows **♪ the track that's playing** and highlights it
   in the list.

**The playlist loops.** After the last track it starts again from the first, forever, with no
gap between tracks or loops. With `shuffle`, the order is shuffled each time publishing starts,
and that order then repeats.

Uploading, deleting or reordering tracks while publishing with music restarts the encoder at
once, so the stream drops for a second or two, then plays the new playlist from its start. If
every track is deleted, the stream falls back to silence and the panel says so.

**Who hears it:** the streaming platforms. The media server (OBS, VLC, HLS) gets video only,
unless you turn on `music_to_media_server`. Browsers using the WebRTC link won't play this sound
(WebRTC uses a different audio codec), but the HLS link and VLC will.

**Copyright.** YouTube and Twitch detect copyrighted music automatically. Depending on the
platform, that can mute the stream or its recording, add a copyright claim, or give your channel
a strike. Use music you have the rights to stream: royalty-free libraries, YouTube's Audio
Library, or Creative Commons tracks whose licence allows it.

API (for scripts):
```bash
curl http://<pi>:5000/plugins/publish/music                                   # the playlist
curl -F file=@song1.mp3 -F file=@song2.flac http://<pi>:5000/plugins/publish/music   # upload
curl -X POST http://<pi>:5000/plugins/publish/music/<id>/move -H 'Content-Type: application/json' -d '{"position": 0}'
curl -X DELETE http://<pi>:5000/plugins/publish/music/<id>
```
`GET /plugins/publish` → `status.audio` has the mode, the number of tracks, the total length and
`now_playing` (name, position, track number).

### Stream keys are secrets
Anyone with one can broadcast on your channel. campi:
- stores them in `config/plugins/publish/secrets.json`, readable only by the user campi runs as
  (mode 600), and separate from the other settings. It is in `.gitignore`, so it is never
  committed. Settings from before publishing became a plugin (`config/publish.json`,
  `config/secrets.json`) are moved there automatically;
- **never returns them**: the API and page only say whether one is set. Status shows the URLs
  with the key hidden (`.../live2/********`);
- sends them encrypted to services that use **RTMPS** (YouTube, Facebook, Kick by default).
  Twitch's default server is plain RTMP, like OBS uses; if you want encryption there, try
  `rtmps://` with Twitch's server.

The YouTube key can also come from the environment variable `CAMPI_YOUTUBE_KEY` in the service.
It takes precedence over the file. To remove a saved key, save it empty through the API, e.g.
`curl -X POST http://<pi>:5000/plugins/publish -H 'Content-Type: application/json' -d '{"secrets": {"twitch_key": ""}}'`.

## Security notes (current state)
- campi's own page and API have **no login yet**. Anyone who can reach port 5000 can start/stop
  publishing and replace the stream keys, but cannot read them. This is on the to-do list with the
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
| `youtube: failed` / `twitch: failed` ... | wrong/expired key, wrong server URL, or no internet. The error text in the panel is ffmpeg's message. Retried every 30 s; the other destinations keep going |
| Twitch disconnects or the panel warns about bitrate | Twitch accepts at most 6000 kbps: lower `bitrate_kbps` |
| YouTube Studio says "no data" | the key belongs to a different stream; or the channel isn't enabled for live yet |
| OBS/VLC show nothing | is the state `publishing` and `local: ok`? Open `http://<pi>:8889/campi` to rule out OBS settings |
| `fps_actual` below the setting / choppy | the Pi can't keep up: lower `size`, keep `preset=ultrafast`, check `htop` |
| picture is grey "campi" | the camera is reconnecting, or `source_stream` names a stream the current pipeline doesn't have (the placeholder says which) |
| picture blocky | raise `bitrate_kbps` (and check your upload speed: it must cover every platform that's on) |

## Later options (not built)
- **Hardware encoding on the OAK camera** (its VideoEncoder node). This would bring near-zero Pi
  CPU, but it only works for the colour camera stream and needs pipeline changes.
- Several published streams at once (e.g. `campi_rgb` and `campi_depth`).
- Live sound from a USB microphone, as another `audio` choice.
