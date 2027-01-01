# Installing and running campi

How to install campi on a Raspberry Pi (or any Debian-based Linux), where it keeps its configuration, and how to run it: by hand, with Gunicorn, or as a service that starts on boot.

**Contents:** [Quick install](#quick-install-recommended) · [Passwordless sudo](#passwordless-sudo) · [Manual install](#manual-install) · [Streaming](#streaming-optional) · [Configuration files](#configuration-files) · [Running the server](#running-the-server) · [Run as a service](#run-as-a-service-start-on-boot) · [Restarting from the web page](#restarting-from-the-web-page)

## Quick install (recommended)
On the Pi (Raspberry Pi OS, or any Debian-based Linux), as the user that should run campi:
```bash
cd ~
git clone https://github.com/mohas95/campi_server.git
cd campi_server
sudo bash scripts/install.sh                     # add --with-streaming for OBS / VLC / YouTube / Twitch
```
Then open `http://<pi-address>:5000`. The script prints the address at the end.

`scripts/install.sh` does everything, and is safe to run again:
1. **apt packages:** `python3-venv`, `v4l-utils`, `git`, `curl`, and the libraries OpenCV needs.
2. **Python:** creates `venv/` in the folder, as your user, and installs `requirements.txt`. Then
   checks that everything imports.
3. **Camera access and network:**
   - the udev rule that lets a normal user open OAK cameras (`/etc/udev/rules.d/80-movidius.rules`;
     replug an OAK that was already connected);
   - adds you to the `video` group for webcams and the `audio` group for microphones;
   - turns **Wi-Fi power saving off** permanently
     (`/etc/NetworkManager/conf.d/campi-wifi-powersave.conf`). It's on by default on Raspberry Pi OS,
     and it causes stutter and slow streams.
4. **The service:** writes `/etc/systemd/system/campi.service` for *this* folder, user and port,
   enables it (starts on boot) and starts it.
   - `Environment=` lines you added to an existing one are kept.
   - An enabled old `campi_systemlvl.service` is disabled, so two servers don't compete for the
     camera.
5. **Checks:** passwordless sudo (see [Passwordless sudo](#passwordless-sudo)), and that campi answers.

**Updating:** `git pull && sudo bash scripts/install.sh`. This upgrades the Python packages,
rewrites the service and restarts campi.

| Option | |
|---|---|
| `--with-streaming` | also run the publish plugin's installer (ffmpeg, MediaMTX, and the fonts and Pillow for the overlays), before campi is restarted. You can also do this later from Settings → Plugins |
| `--port N` | serve on another port. A later run without `--port` keeps the port |
| `--user NAME` | run campi as another user (default: the one who ran `sudo`) |
| `--no-service` | only install the dependencies |
| `--uninstall` | remove the service, the OAK udev rule and the Wi-Fi power saving setting. Keeps the code, `venv/`, config and data |


## Passwordless sudo
Wi-Fi setup, Settings → Server → Restart, and installing plugin
requirements from the web page all run `sudo -n` (no password prompt). Everything else works
without it; those buttons then explain why they're unavailable. The install script tells you
whether your user has it.
- **Raspberry Pi OS before 6.2, and older SD cards that were updated:** the first user has it
  already.
- **Fresh installs of Raspberry Pi OS 6.2 (April 2026) or later:** it's off by default. Turn it on
  in `sudo raspi-config` or in Control Centre → System on the desktop.
- **Any other Linux, or another user:** add a sudoers file. It gives that user root without a
  password, so only do this on a Pi you control:
  ```bash
  echo 'alice ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/010_alice-nopasswd
  sudo chmod 440 /etc/sudoers.d/010_alice-nopasswd
  ```

## Manual install
What the script does, by hand:

**Requirements**
- Python 3.10+
- Flask, Gunicorn, NumPy, OpenCV (`opencv-python`)
- DepthAI v3 (`depthai`) for OAK cameras
- `v4l-utils` (for listing USB camera formats)
- Internet on first start of the `yolo coco` pipeline (model download)

**Dependencies, in a virtual environment:**
```bash
sudo apt update
sudo apt install python3-venv v4l-utils libgl1
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="03e7", MODE="0666"' | sudo tee /etc/udev/rules.d/80-movidius.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```
`requirements.txt` is unpinned (flask, gunicorn, numpy, opencv-python, depthai, requests), so you get the latest compatible versions. `requests` is only needed for the clients in `test/`. The udev rule lets your user open OAK cameras without root. Use a virtual environment: `depthai` isn't packaged in apt.

Then set up the service by hand: see [Run as a service](#run-as-a-service-start-on-boot).

## Streaming (optional)
Only needed for publishing to OBS / VLC / browsers / YouTube / Twitch ...:
```bash
sudo bash plugins/publish/install.sh     # ffmpeg (apt) + MediaMTX (service)
```
Or from the web page: ⚙ Settings → Plugins → Publishing → **Install / update**.
No campi restart needed: the Publishing panel checks for them and updates by itself. Until they're installed, it shows what's missing and the command instead of the settings. See [STREAMING.md](STREAMING.md).

## Wi-Fi hotspot (optional)
- [Raspberry Pi auto hotspot script](https://www.raspberryconnect.com/projects/65-raspberrypi-hotspot-accesspoints/203-automated-switching-accesspoint-wifi-network) (Useful for connecting pi to network)

``` bash
cd
curl "https://www.raspberryconnect.com/images/scripts/AccessPopup.tar.gz" -o AccessPopup.tar.gz
tar -xvf ./AccessPopup.tar.gz
cd AccessPopup
sudo ./installconfig.sh
# Follow installer script prompts
```

## Configuration files

The server keeps its configuration in a **config folder**: `config/` inside the repository by default.

| File | Written by | Contents |
|---|---|---|
| `last_camera_config.json` | the server | The camera to restore at startup (device, pipeline, stream, settings) |
| `custom_pipelines.json` | you (optional) | Your pipeline list. When present it **replaces** the built-in list, so include the built-in pipelines you want too |
| `plugins.json` | the server | Which plugins are active (Settings page) |
| `plugins/<name>/settings.json` | the server | Each plugin's settings and on/off state |
| `plugins/<name>/secrets.json` | the server | A plugin's secrets (e.g. stream keys), readable only by the server's user (mode 600) |

All of these are git-ignored. The built-in list, `config/custom_pipelines.default.json`, is part of the code and always read from the repository.

All paths are absolute (see `paths.py`), so the server works whichever directory it's started from. The startup log shows `Configuration folder: …` and `Loading pipelines configuration found at: …`.

**Keeping the configuration outside the repository.** Set `CAMPI_CONFIG_DIR` to use another folder, created if missing; `~` is allowed. Your saved camera and pipeline list then survive deleting or re-cloning the code. In the service file (`/etc/systemd/system/campi.service`), uncomment or add:
```ini
Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi
```
then `sudo systemctl daemon-reload && sudo systemctl restart campi`. The install script keeps this line when you run it again.
Files the server produces (timelapse images) go in a separate **data folder**: `data/` in the repository, or `CAMPI_DATA_DIR` (e.g. a USB drive: `Environment=CAMPI_DATA_DIR=/media/pi/usbdrive/campi_data`).

If you move to a new folder, copy your existing `config/last_camera_config.json` (and `custom_pipelines.json`, if you have one) into it first. Your own pipeline code stays in the repository's `custom_pipelines/` folder.

## Running the server

All commands are run from the `campi_server` folder.

### Development mode (Flask's built-in server)
```bash
source venv/bin/activate
python3 app.py
```
Good for trying changes. Nothing restarts the server if it crashes, so use Gunicorn and systemd for real use.

### Production mode (Gunicorn), one-off run
```bash
venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --bind 0.0.0.0:5000 app:app
```
- **Always use `--workers 1`**: each worker would try to open the camera itself.
- **Threads = maximum simultaneous connections.** Every open video or live viewer holds one thread for as long as it is connected, so `--threads` must be larger than the number of viewers you expect, with room left over for the other requests. 16 is plenty for a few viewers on a Pi.

### Run as a service (start on boot)

**`scripts/install.sh` does this for you** ([Quick install](#quick-install-recommended)). It writes
`/etc/systemd/system/campi.service` for your folder, user and port, then enables and starts it.

The service waits for the network, gives USB cameras 5 s after boot, and restarts the server 5 s
after any crash (`Restart=always`, `RestartSec=5`).

**By hand**, create `/etc/systemd/system/campi.service` with this content. Replace `pi` and
`/home/pi/campi_server` with your user and folder:
```ini
[Unit]
Description=campi camera server
After=network-online.target
Wants=network-online.target

[Service]
User=pi
WorkingDirectory=/home/pi/campi_server
ExecStartPre=/bin/sleep 5
Environment=PYTHONUNBUFFERED=1
# Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi
ExecStart=/home/pi/campi_server/venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --capture-output --enable-stdio-inheritance --bind 0.0.0.0:5000 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
Then enable and start it:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now campi.service
```

Useful commands:
```bash
journalctl -u campi -f                 # follow the log
sudo systemctl restart campi           # after updating the code
sudo systemctl status campi
```
After editing `/etc/systemd/system/campi.service`, run `sudo systemctl daemon-reload` before
restarting. If you use the install script, it keeps your `Environment=` lines when it runs again.

**Upgrading from the old service files:** earlier versions had `campi.service` and
`campi_systemlvl.service` in the repository, copied to `/etc/systemd/system/` by hand. Running
`scripts/install.sh` replaces `campi.service` and disables `campi_systemlvl.service`. To also
delete the old file: `sudo rm -f /etc/systemd/system/campi_systemlvl.service && sudo systemctl daemon-reload`.

### Restarting from the web page
Settings → **Server** → **Restart campi** restarts the service (`systemctl restart`, through
passwordless `sudo` like the Wi-Fi feature) and reloads the page once it's back.
**Restart the Pi** on the same tab reboots the whole Raspberry Pi (`systemctl reboot`), for when
restarting campi isn't enough. The page waits up to 5 minutes for it to come back, then reloads.
API: `POST /server/reboot`. The camera and
running plugins come back by themselves. The button is disabled, with the reason, when the server
wasn't started by systemd (e.g. `python3 app.py`) or the user can't use sudo without a password.
API: `GET /server` (start time, uptime, service name, whether restart is possible) and
`POST /server/restart` (`202`; `409` with the reason when it isn't possible).
