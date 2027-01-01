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
| talk over the stream (live sound)      | plug in a USB microphone, set `audio` to `microphone` or `microphone + music` ([Microphone](#microphone)) |
| get frames/data into your own code     | the data API (`/streams`, `/capture`, `/groups`) |

## How it fits together

```
camera ─▶ campi (latest frame of the chosen stream)
             │
             ├─▶ /video, /streams, /capture, /groups ...   (unchanged)
             │
             └─▶ publisher thread ─▶ ffmpeg (H.264, encodes once)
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
    your music playlist ([Music](#music)), a microphone ([Microphone](#microphone)), or the
    microphone with music underneath.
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

**Which encoder** (the `encoder` setting):
- **`auto`** (default): the Pi's **hardware H.264 encoder** when it has a working one (Pi 4, Pi 3,
  Zero 2, Compute Module 4), otherwise software. The Pi 5 has no hardware encoder.
- **`software`**: ffmpeg encodes with libx264 on the processor, with the fastest settings
  (`ultrafast`, `zerolatency`). A slightly better picture at the same bitrate, much more CPU.
- **`hardware`**: always the hardware encoder. On a Pi without one, the panel shows an error and
  the stream doesn't start, so you never run on software thinking it's hardware.

The panel shows the encoder in use, e.g. `encoder: hardware (h264_v4l2m2m on /dev/video11)`, or
`software (libx264, preset ultrafast; this Pi has no hardware H.264 encoder)`.

**How the hardware encoder is detected** (once, when publishing first starts; remembered until
campi restarts):
1. the chip: the kernel's codec driver makes a video device named `bcm2835-codec-encode`
   (usually `/dev/video11`); without it, campi uses software straight away;
2. ffmpeg has the `h264_v4l2m2m` encoder;
3. a 3-second test encode, which must give a keyframe every second and repeat the stream's
   settings (SPS/PPS) with every keyframe, as YouTube and viewers who join later need. If the
   settings come only once, campi adds them with ffmpeg's `dump_extra` filter and tests again.

To check by hand on the Pi:
```bash
grep -l bcm2835-codec-encode /sys/class/video4linux/*/name      # the chip
ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc=size=1280x720:rate=30 -t 1 \
       -c:v h264_v4l2m2m -b:v 2500k -f null - && echo works        # the whole chain
```

**Limits of the hardware encoder:** up to 1080p at 30 fps (with `auto`, larger settings use
software; with `hardware`, they're an error). `preset` doesn't apply to it. If it fails while
publishing with `auto`, campi switches to software, keeps streaming and logs why; it tries the
hardware again the next time publishing is started. With `hardware`, a failure is retried like
any other ffmpeg error. campi's user must be in the `video` group (the installer does this).

**Software encoding** cost, roughly, on a Pi 5:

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
| upload stalls briefly (Wi-Fi hiccup)    | the frames held up go out at once afterwards, so picture and sound stay in step |
| the stream falls > 5 s behind, ffmpeg hangs, or its memory grows too large | the **watchdog** restarts the broadcast (a 2-3 s gap); see [24/7 streams](#247-streams) |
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

![The Publishing panel: state and viewer links, microphone and music, then the settings](assets/screenshots/publish-panel.png)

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
| `encoder`         | `auto`                             | `auto` (hardware if this Pi has it, else software), `software` (libx264) or `hardware` ([which encoder](#why-h264-and-why-ffmpeg)) |
| `preset`          | `ultrafast`                        | software encoder speed vs quality (not used by the hardware encoder) |
| `local_enabled`   | on                                 | publish to MediaMTX |
| `local_url`       | `rtsp://127.0.0.1:8554/campi`      | where; the last part (`campi`) is the stream name viewers use |
| `<platform>_enabled` | off                             | stream to that platform: `youtube`, `twitch`, `facebook`, `kick` |
| `<platform>_url`  | the platform's server (below)      | its ingest server; the default is usually right |
| `<platform>_key`  | (empty)                            | your stream key: a secret, write-only (see below) |
| `custom_enabled`, `custom_url`, `custom_key` | off, empty | any other `rtmp://`, `rtmps://` or `srt://` server; the key (optional) is added as `/<key>` |

| `audio`           | `silent`                           | `silent`, `music` (the playlist, [Music](#music)), `microphone`, or `microphone + music` ([Microphone](#microphone)) |
| `mic_device`      | `auto`                             | `auto` (the first microphone found) or one from the Microphone box, e.g. `plughw:CARD=C920,DEV=0` |
| `mic_volume`      | `100`                              | microphone volume, 0-400 % (above 100 boosts a quiet microphone) |
| `mic_delay_ms`    | `0`                                | delay the microphone (0-2000 ms) if the sound is ahead of the picture |
| `mic_noise_reduction` | off                            | reduce steady background noise (fans, hum) and rumble |
| `music_order`     | `in order`                         | or `shuffle` (a new order each time publishing starts) |
| `music_volume`    | `80`                               | music volume, 0-100 % (under a microphone, 15-30 keeps speech clear) |
| `music_to_media_server` | off                          | also send the sound (music and/or microphone) to the media server (OBS / VLC / HLS) |
| `watchdog`        | on                                 | restart the broadcast if it falls > 5 s behind, hangs, or ffmpeg's memory grows ([24/7 streams](#247-streams)) |
| `watchdog_memory_mb` | `800`                           | ffmpeg memory limit for the watchdog |
| `daily_restart`   | `off`                              | reconnect at these times of day, e.g. `04:00`, or `04:00, 16:00` for twice a day |

In the panel, each platform's section shows only its switch until you turn it on.

Changing settings while publishing restarts ffmpeg (a second or two of interruption), except the
[overlay](#overlays) settings, which apply at once.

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
  (silence, music, or the microphone).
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

## Microphone

The stream's sound can be live from a microphone: a USB microphone, a USB sound card with a
microphone plugged in, or a webcam with a built-in microphone (most have one).

1. Plug it into the Pi. The Publishing panel's **Microphone** box lists the microphones it finds
   (press **look again** after plugging one in). 🎤 marks the one in use.
2. Press **Test** next to one and speak: it records 2 seconds and shows how loud it is with the
   current `mic_volume` (*good*, *very quiet*, *too loud*...). If you have several, press **Use
   this one** on the right one (this sets `mic_device`). With one microphone, `auto` is fine.
3. Under **Sound**, set `audio` to `microphone`, or to `microphone + music` to have the playlist
   playing underneath (set `music_volume` to about 15-30 so speech stays clear).
4. Start (or keep) publishing. While publishing, the box shows the microphone's **live level**,
   and the state line shows `🎤 -20 dB`. Speech should peak around -20 to -6 dB: raise
   `mic_volume` if it stays below -35, lower it if the bar turns red.

**If the microphone is unplugged** while publishing, the stream goes on without it (music or
silence) and the panel says `🎤 missing`. When it's plugged back in, it's picked up again within
about 5 seconds. Each switch drops the stream for a second or two. This doesn't count as a
failure, so there's no waiting between retries.

**Sound ahead of the picture?** The camera's picture arrives a little late (processing and
encoding), while the microphone is almost instant. If lips move after you hear the words, set
`mic_delay_ms` to about 100-300 and adjust by watching the stream.

**Background noise** (fans, a pump, mains hum): turn on `mic_noise_reduction`. It removes steady
noise and rumble below 80 Hz, and uses a little more CPU.

**Who hears it:** like music, the streaming platforms. The media server gets it too if
`music_to_media_server` is on (the name is older than the microphone; it covers all sound).

**Notes**
- A microphone can be used by one program at a time. While publishing uses it, **Test** for
  that microphone says so; the live level in the panel replaces it.
- campi's user must be in the `audio` group to use microphones. `scripts/install.sh` does that;
  otherwise the panel shows the command (`sudo usermod -aG audio <user>`, then restart campi).
- Microphones are named by their card id (`plughw:CARD=<id>,DEV=0`), which stays the same when
  you use another USB port or the Pi restarts. Any other ALSA device name also works in
  `mic_device` (e.g. `hw:2,0`), used as is.
- To list microphones on the Pi yourself: `arecord -l`.

API:
```bash
curl http://<pi>:5000/plugins/publish/mics                       # microphones found, and the one selected
curl -X POST http://<pi>:5000/plugins/publish/mic/test -H 'Content-Type: application/json' -d '{}'
     # 2-second level test of the selected microphone (or {"device": "plughw:CARD=C920,DEV=0"});
     # 409 if it's in use or not allowed, 404 if it isn't plugged in
```
`GET /plugins/publish` → `status.audio` has `mode`, and while publishing `mic` (device, name,
`level_db`: the peak over the last 0.25 s) or `mic_problem` (why it's not used).

## Stream keys are secrets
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

## Overlays
campi can draw two things onto the published video:
- **The song that's playing** (`overlay_song`), e.g. `♪ Anno Domini Beats - Remember`: the music
  file's name without its extension. Name your files "Artist - Title" for a tidy overlay.
- **The live chat** (`overlay_chat`) of **YouTube, Twitch, Kick and Facebook, combined** in one
  box: the newest messages, each fading out after `chat_seconds`. When more than one platform's chat
  is shown, each message has a small **YT / TW / K / FB** label in the platform's colour
  (`chat_labels`). Super Chats and Twitch bits are highlighted with their amount, and your own
  messages have a gold name. A message deleted by you or a moderator disappears from the overlay
  too, and so do the messages of someone banned or timed out.

They're drawn into the picture itself, so they show on every destination and stay in the
platforms' archives. campi encodes the video once for all destinations, so every platform shows the
same combined chat: viewers on YouTube see the Twitch messages too, marked as such. (A separate
overlay per platform would need a separate encode per platform, more than a Pi can do reliably.)
Changing an overlay setting applies at once, without restarting the stream. Each box is drawn once
when its text changes and then blended into each frame; a new 720p frame costs about 1 ms on a fast
computer, a few ms on a Pi 4.

**Which chats.** Each platform's chat is shown when its setting is filled in. A stream key can't
tell campi where the chat is, so say it:

| Platform | Setting | How it's read | Sign-in |
|---|---|---|---|
| YouTube | `chat_video`: the stream's link or video ID, or `chat_channel`: `@handle` | the public chat, read the way YouTube's own chat page does (unofficial) | none |
| Twitch | `chat_twitch`: the channel name or link | Twitch's official chat server, read-only anonymous login | none |
| Kick | `chat_kick`: the channel name or link, or its chatroom number | Kick's public chat feed, the one kick.com's chat uses (unofficial) | none |
| Facebook | `chat_facebook_page`: the Page's ID or username, plus the `facebook_chat_token` secret | the official Live Video API (the Page's live video, then its live comments) | a Page access token |

*Unofficial* means a change on that platform's side can stop it working: the panel then says why
for that platform, the other chats carry on, and so does the stream.

- **YouTube:** with `chat_video` empty and `chat_channel` set, campi finds the channel's live video
  by itself and follows you to a new broadcast (it checks every 5 minutes). With two streams live on
  the channel at once, YouTube decides which one that is: set `chat_video` instead. A new broadcast
  has a new video ID, so update `chat_video` then.
- **Kick:** campi looks up the channel's chatroom number at kick.com, but Kick's Cloudflare
  protection often blocks that from programs (the panel says so). Then put the **chatroom number**
  in `chat_kick` instead: open `https://kick.com/api/v2/channels/<your channel>` in a browser and
  find `"chatroom":{"id":` followed by the number. If Kick changes its chat feed's key, campi can be
  pointed at the new one with `Environment=CAMPI_KICK_PUSHER_KEY=...` in the service (the key is in
  the `ws-us2.pusher.com/app/<key>` address in a browser's network tab on kick.com).
- **Facebook:** works for live videos on a **Page** (not a personal profile). It needs a Page access
  token, which stays on the Pi like the stream keys. Meta changes these screens often, but roughly:
  1. At [developers.facebook.com](https://developers.facebook.com), create an app (any type that
     offers Facebook Login or the Pages API), as the Page's admin.
  2. In the **Graph API Explorer**, pick the app, then **Get Page Access Token**, and allow
     `pages_show_list`, `pages_read_engagement` and `pages_read_user_content`.
  3. That token expires within hours. To make one that doesn't: in the **Access Token Debugger**,
     extend the *user* token to a long-lived one, then in the Graph API Explorer with that token ask
     for `me/accounts`: the `access_token` listed there for your Page doesn't expire.
  4. Put it in the `facebook_chat_token` secret, and the Page's ID (also in `me/accounts`) in
     `chat_facebook_page`. Changing the secret restarts publishing (a couple of seconds).

  If the token stops working (changed password, removed permission), the panel says
  `the Page access token has expired or lacks permissions`: make a new one the same way.

The panel shows a line per platform: `chat, Twitch: reading mohas95 (12 messages)`, or `waiting`
with the reason (not live yet, chat off, blocked lookup, token problem).

**What gets drawn stays in the archive.** YouTube keeps the video with the overlay in it, even if a
message is deleted later. `chat_hide_links` (on by default) shows links as `[link]`, and
`chat_blocked_words` leaves out messages, or names, containing any of the words you list (commas
between them). Live moderation still works as usual in YouTube Studio.

**Needs:** Pillow for the text, DejaVu Sans, and the Noto Color Emoji font for emoji. The publish
plugin's installer puts in all three (`sudo bash plugins/publish/install.sh`, or **Install / update**
in Settings → Plugins); restart campi afterwards. Without the emoji font, emoji are left out of the
messages.

**Emotes** are drawn as pictures: YouTube channel emotes, Twitch emotes and Kick emotes (Unicode
emoji use the emoji font). campi downloads each picture once, in the background, and only from the
platforms' own image servers (Twitch's `static-cdn.jtvnw.net`, Kick's `files.kick.com`, YouTube's
`ggpht.com` / `googleusercontent.com`); until it's there, the emote's name is shown. Animated emotes
show their first frame. At most 300 pictures are kept in memory (about 10 MB), the least recently
used forgotten first; after a restart they're downloaded again as they're used. With `chat_emotes`
off, emotes are shown by name.

**The look:** the song box and the chat boxes each have a colour and an opacity (`0`: no box, text
only), and the text has a colour; names get a colour per viewer, or the text colour
(`chat_name_colors`). Your own messages keep a gold name, and Super Chats and bits keep their blue
box so they stand out. Colours are picked with a colour picker in the panel (`#rrggbb` in the API).

In the panel the overlay settings are in three groups: **Overlays** (what's shown and where),
**Overlay chats** (the platforms) and **Overlay look**. Click a group's heading to fold it.

| Setting | Default | |
|---|---|---|
| **Overlays** | | |
| `overlay_song` | off | show the song that's playing |
| `song_position` | `bottom-left` | its corner |
| `overlay_chat` | off | show the live chat, all platforms below combined |
| `chat_position` | `bottom-right` | its corner; the song stacks above or below it when they share one |
| `chat_lines` | `6` | messages shown at once |
| `chat_seconds` | `120` | seconds a message stays; `0`: until newer ones push it out |
| `chat_width` | `32` | chat box width, % of the picture |
| `overlay_size` | `100` | text size, % |
| **Overlay chats** | | |
| `chat_video` | empty | YouTube: the stream's link or video ID |
| `chat_channel` | empty | YouTube: your channel, when `chat_video` is empty |
| `chat_twitch` | empty | Twitch: the channel name or link |
| `chat_kick` | empty | Kick: the channel name or link, or its chatroom number |
| `chat_facebook_page` | empty | Facebook: the Page's ID or username |
| `facebook_chat_token` (secret) | not set | Facebook: a Page access token |
| **Overlay look** | | |
| `song_box_color`, `song_box_opacity` | `#000000`, `60` | the song box |
| `chat_box_color`, `chat_box_opacity` | `#000000`, `60` | the messages' boxes |
| `overlay_text_color` | `#ffffff` | the song's and messages' text |
| `chat_name_colors` | `per viewer` | or `text colour` |
| `chat_emotes` | on | emotes as pictures (off: their names) |
| `chat_labels` | on | a YT / TW / K / FB label on each message, when more than one chat is shown |
| `chat_hide_links` | on | links shown as `[link]` |
| `chat_blocked_words` | empty | leave out messages containing these words |

## 24/7 streams
A stream that runs for days meets problems a one-hour stream never does: Wi-Fi reconnects,
roaming between the 2.4 and 5 GHz bands, the router's daily lease renewal, a slow leak in a
driver. Each one stalls the upload for a few seconds.

**Picture and sound stay in step.** The video is timed by counting frames, while the music and
the microphone run on the Pi's clock. Before v1.0.4, after a stall campi skipped ahead and lost those
seconds from the video only, so the sound drifted a little further ahead of the picture with
every stall. After a day of stalls YouTube could no longer play the stream: viewers saw the
buffering wheel while Studio still said "Excellent connection", because the data kept arriving.
Now the frames held up by a stall are sent as soon as the upload moves again, so the video
never loses time.

**The watchdog** (Settings: `watchdog`, on by default) restarts the broadcast, with a gap of
2-3 s, when:
- the stream is more than 5 s behind real time (a long stall that can't be caught up);
- ffmpeg takes no frames for 20 s (a hung upload);
- ffmpeg's memory grows past `watchdog_memory_mb` (800 MB; it normally uses 100-300).

A first restart is immediate. If it keeps firing soon after starting, it backs off like a crash
(2, 5, 10 ... 60 s). The panel shows how far behind real time the stream is, ffmpeg's memory, and
the watchdog restarts with their reason; the log has each one.

**Planned reconnects** (`daily_restart`, off by default): reconnects at the times of day you list,
in the Pi's time: `04:00` once a day when nobody watches, or `04:00, 16:00` twice a day (times
like `03:30` work too). A safety net for streams that get stuck after many hours. YouTube treats
streams over 12 hours differently (it only archives shorter ones), so if yours stalls around the
12-hour mark, two reconnects 12 hours apart are worth trying. Each time fires once a day, within 5
minutes after it, and never in a run that started less than 2 minutes before; the panel lists it
with the watchdog's restarts, as "planned reconnect at 04:00".

**On YouTube:** in the stream's settings in Studio, turn off **Auto-stop** (or "Enable
auto-stop"), so YouTube keeps the same broadcast open across a short reconnect instead of
ending it. YouTube cuts a single broadcast into a new video after 12 hours of archive, but the
live stream itself keeps going.

**On the Pi:** the monitor plugin's log shows Wi-Fi band switches, upload dips, heat and memory
over time. If the Wi-Fi changes band often, connect the Pi to a single band (a 2.4 GHz-only
SSID, or Ethernet). If the Pi throttles from heat during the day, add a heatsink or fan, or
lower `fps` or `size`.

## Troubleshooting
| Problem | Check |
|---------|-------|
| panel says "Streaming isn't set up" | Settings → Plugins → Publishing → Install / update (or `sudo bash plugins/publish/install.sh`); the panel updates within a few seconds |
| the install button failed | read its output on the Settings page; common causes: no internet, GitHub unreachable, apt locked by an update in progress (try again in a few minutes) |
| "MediaMTX is installed but not running" | `sudo systemctl start mediamtx`; if it stops again, `journalctl -u mediamtx -n 50` |
| `local: failed` (Connection refused) | MediaMTX isn't running: `systemctl status mediamtx`, `journalctl -u mediamtx -n 50` |
| `youtube: failed` / `twitch: failed` ... | wrong/expired key, wrong server URL, or no internet. The error text in the panel is ffmpeg's message. Retried every 30 s; the other destinations keep going |
| Twitch disconnects or the panel warns about bitrate | Twitch accepts at most 6000 kbps: lower `bitrate_kbps` |
| YouTube shows buffering after a day or so, Studio says "Excellent" | update campi (sound drifted ahead of the picture after Wi-Fi stalls, fixed in v1.0.4); keep `watchdog` on; turn off Auto-stop in Studio; see [24/7 streams](#247-streams) |
| YouTube Studio says "no data" | the key belongs to a different stream; or the channel isn't enabled for live yet |
| OBS/VLC show nothing | is the state `publishing` and `local: ok`? Open `http://<pi>:8889/campi` to rule out OBS settings |
| `fps_actual` below the setting / choppy | the Pi can't keep up: on a Pi 4 use `encoder=auto` or `hardware`; otherwise lower `size`, keep `preset=ultrafast`, check `htop` |
| `encoder: software (...)` on a Pi 4 | the reason is in brackets. "no hardware H.264 encoder": the codec driver isn't loaded (`grep -l bcm2835-codec-encode /sys/class/video4linux/*/name` finds nothing; check `dtoverlay`/kernel). "no permission": add campi's user to the `video` group and restart campi. "the hardware encoder failed: ...": ffmpeg's message; Start publishing again to retry |
| sound cuts in and out with the hardware encoder (ffmpeg says `ALSA buffer xrun`) | fixed in v1.1.1: update campi. The microphone's sound was held back too long and its buffer overflowed |
| the chat overlay says `waiting: ... isn't live right now` | `chat_channel` has no live video yet (it checks again after a while), or the stream is unlisted or private: set `chat_video` to the stream's link |
| the chat overlay shows another stream's chat | two streams are live on your YouTube channel and `chat_channel` picked the other one: set `chat_video` |
| `chat, Kick: waiting: Kick blocked the lookup ...` | Cloudflare blocked the channel-name lookup: put the chatroom number in `chat_kick` ([how](#overlays)) |
| `chat, Facebook: waiting: ... expired or lacks permissions` | make a new Page access token ([how](#overlays)) and put it in `facebook_chat_token` |
| `chat, Facebook: waiting: ... has no live video right now` | the Page isn't live yet (it checks again), or you're streaming to a personal profile: only Pages are supported |
| one platform's chat stopped, the panel shows an error | for YouTube and Kick, the platform may have changed how its chat works (they're read unofficially). The other chats and the stream carry on; tell me the error |
| emotes shown as their names | the picture is still downloading (a moment), the Pi can't reach the platform's image server, or `chat_emotes` is off |
| emoji missing from chat messages in the overlay | the emoji font isn't installed: `sudo bash plugins/publish/install.sh` (or `sudo apt install fonts-noto-color-emoji`), then restart campi |
| `encoder=hardware` and an error | this Pi has no working hardware encoder (the error says why), or the size and frame rate are above 1080p30: use `auto` or `software` |
| picture is grey "campi" | the camera is reconnecting, or `source_stream` names a stream the current pipeline doesn't have (the placeholder says which) |
| picture blocky | raise `bitrate_kbps` (and check your upload speed: it must cover every platform that's on) |
| no microphone in the list | `arecord -l` on the Pi: if it's missing there too, try another USB port or cable. Then **look again** in the panel |
| microphone test: "no permission" | `sudo usermod -aG audio <user>`, then Settings → Server → Restart campi (or re-run `scripts/install.sh`) |
| microphone test: "silent" | wrong microphone (try **Test** on the others), or it's muted: `alsamixer` on the Pi, F4 for capture, pick the card with F6 |
| the panel says `🎤 missing` while publishing | the microphone was unplugged or failed; it's picked up again when it's back |

## Later options (not built)
- **Hardware encoding on the OAK camera** (its VideoEncoder node). This would bring near-zero Pi
  CPU, but it only works for the colour camera stream and needs pipeline changes.
- Several published streams at once (e.g. `campi_rgb` and `campi_depth`).
