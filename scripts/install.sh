#!/usr/bin/env bash
# Installs campi and runs it as a service that starts on boot. Safe to run again: the first run
# installs, later runs update (Python packages, the service) and restart campi.
#
# Usage (on the Pi, from the campi_server folder):
#   sudo bash scripts/install.sh                   install / update, enable and start the service
#   sudo bash scripts/install.sh --with-streaming  also run the publish plugin's installer: ffmpeg,
#                                                  MediaMTX, the overlay fonts and Pillow
#   sudo bash scripts/install.sh --no-service      only install the dependencies
#   sudo bash scripts/install.sh --port 8080       serve on another port (default: 5000, or the
#                                                  port of the existing install)
#   sudo bash scripts/install.sh --user alice      run campi as this user (default: who ran sudo)
#   sudo bash scripts/install.sh --uninstall       remove the service, the OAK udev rule and the
#                                                  Wi-Fi setting (keeps the code, venv, config and data)
#
# What it does:
#   1. apt: python3-venv, v4l-utils, git, curl, iw + ping (monitor plugin), and the libraries OpenCV needs
#   2. venv/ in this folder (created as the service user) + pip install -r requirements.txt
#   3. OAK cameras: udev rule so a normal user can open them; webcams and microphones: the 'video' and 'audio' groups;
#      Wi-Fi power saving off (it causes stutter and slow streams on Raspberry Pis)
#   4. /etc/systemd/system/campi.service for this folder, user and port (keeps Environment= lines
#      you added to an existing one), enabled and (re)started
#   5. checks: passwordless sudo (Wi-Fi, restart button, plugin installs need it) and that the
#      server answers
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
SERVICE=campi.service
OLD_SERVICE=campi_systemlvl.service
# overridable for testing only
UNIT_DIR="${CAMPI_UNIT_DIR:-/etc/systemd/system}"
UDEV_RULE="${CAMPI_UDEV_RULE:-/etc/udev/rules.d/80-movidius.rules}"
UDEV_LINE='SUBSYSTEM=="usb", ATTRS{idVendor}=="03e7", MODE="0666"'
NM_CONF="${CAMPI_NM_CONF:-/etc/NetworkManager/conf.d/campi-wifi-powersave.conf}"
START_TIMEOUT="${CAMPI_START_TIMEOUT:-90}"

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWarning: %s\033[0m\n' "$*"; }
die()  { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

as_user() {     # run a command as the service user, in the repo folder
    if [ "$RUN_USER" = "$(id -un)" ]; then (cd "$REPO" && "$@"); else (cd "$REPO" && sudo -u "$RUN_USER" -H -- "$@"); fi
}

# ------------------------------------------------------------------ options
MODE=install; STREAMING=0; WITH_SERVICE=1; PORT=""; RUN_USER="${SUDO_USER:-}"
while [ $# -gt 0 ]; do
    case "$1" in
        --with-streaming) STREAMING=1 ;;
        --no-service)     WITH_SERVICE=0 ;;
        --uninstall)      MODE=uninstall ;;
        --port)           [ $# -ge 2 ] || die "--port needs a number"; PORT="$2"; shift ;;
        --user)           [ $# -ge 2 ] || die "--user needs a name"; RUN_USER="$2"; shift ;;
        -h|--help)        sed -n '2,23p' "$0"; exit 0 ;;
        *) die "unknown option '$1' (see --help)" ;;
    esac
    shift
done

[ "$(id -u)" -eq 0 ] || die "run with sudo: sudo bash scripts/install.sh"
if [ -z "$PORT" ]; then           # keep the port of an existing install, else 5000
    PORT="$(grep -oE -- '--bind [0-9.]+:[0-9]+' "$UNIT_DIR/$SERVICE" 2>/dev/null | head -n1 | cut -d: -f2 || true)"
    PORT="${PORT:-5000}"
fi
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "invalid port '$PORT'"
[ -f "$REPO/app.py" ] && [ -f "$REPO/requirements.txt" ] || die "can't find app.py and requirements.txt in $REPO"

# ------------------------------------------------------------------ uninstall
if [ "$MODE" = uninstall ]; then
    say "Removing the campi service"
    systemctl disable --now "$SERVICE" 2>/dev/null || true
    rm -f "$UNIT_DIR/$SERVICE"
    systemctl daemon-reload
    if [ -f "$UDEV_RULE" ]; then
        rm -f "$UDEV_RULE"
        udevadm control --reload-rules || true
        echo "Removed the OAK udev rule ($UDEV_RULE)."
    fi
    if [ -f "$NM_CONF" ]; then
        rm -f "$NM_CONF"
        systemctl reload NetworkManager 2>/dev/null || true
        echo "Removed the Wi-Fi power saving setting ($NM_CONF); it applies from the next reconnect/reboot."
    fi
    echo "Kept: the code, venv/, your config and data. Delete the folder to remove everything:"
    echo "  rm -rf $REPO"
    exit 0
fi

[ -n "$RUN_USER" ] && [ "$RUN_USER" != root ] \
    || die "which user should run campi? Run the script with sudo from that user, or pass --user NAME"
id "$RUN_USER" >/dev/null 2>&1 || die "user '$RUN_USER' doesn't exist"
REPO_OWNER="$(stat -c %U "$REPO")"
[ "$REPO_OWNER" = "$RUN_USER" ] || warn "$REPO belongs to $REPO_OWNER, but campi will run as $RUN_USER: it must be able to write config/ and data/ there"

echo "campi folder: $REPO"
echo "runs as:      $RUN_USER"
echo "port:         $PORT"

# ------------------------------------------------------------------ 1. system packages
say "Installing system packages (apt)"
apt-get update
apt-get install -y python3 python3-venv python3-pip v4l-utils git curl ca-certificates libgl1 iw iputils-ping
# OpenCV also needs GLib; the package was renamed in Debian 13 (trixie)
apt-get install -y libglib2.0-0t64 2>/dev/null || apt-get install -y libglib2.0-0

# ------------------------------------------------------------------ 2. python environment
say "Python environment (venv/)"
if [ ! -x "$REPO/venv/bin/python" ]; then
    as_user python3 -m venv venv
    echo "created venv/"
else
    echo "using the existing venv/"
fi
as_user venv/bin/pip install --upgrade pip
as_user venv/bin/pip install --upgrade -r requirements.txt
check="$(as_user venv/bin/python -c 'import flask, gunicorn, numpy, cv2, depthai; print(f"OK: numpy {numpy.__version__}, opencv {cv2.__version__}, depthai {depthai.__version__}")' 2>&1)" \
    || die "the Python packages don't import:"$'\n'"$check"
echo "$check"

# ------------------------------------------------------------------ 3. camera access
say "Camera access"
if [ -f "$UDEV_RULE" ] && grep -qF 'ATTRS{idVendor}=="03e7"' "$UDEV_RULE"; then
    echo "OAK udev rule already present ($UDEV_RULE)"
else
    mkdir -p "$(dirname "$UDEV_RULE")"
    echo "$UDEV_LINE" > "$UDEV_RULE"
    udevadm control --reload-rules
    udevadm trigger
    echo "added the OAK udev rule ($UDEV_RULE): unplug and replug an OAK that is already connected"
fi
groups_now=" $(id -nG "$RUN_USER") "
for grp in video audio; do
    what=$([ "$grp" = video ] && echo "webcams" || echo "microphones, for streaming with sound")
    if [[ "$groups_now" == *" $grp "* ]]; then
        echo "$RUN_USER is in the '$grp' group ($what)"
    else
        usermod -aG "$grp" "$RUN_USER"
        echo "added $RUN_USER to the '$grp' group ($what)"
    fi
done

# Wi-Fi power saving: on by default on Raspberry Pi OS; it makes the radio doze between packets,
# which causes stutter and slow transfers when streaming. Turn it off for good (NetworkManager:
# 2 = disabled) and right now on every wireless interface.
say "Wi-Fi power saving"
if command -v nmcli >/dev/null 2>&1 || [ -d "$(dirname "$NM_CONF")" ]; then
    mkdir -p "$(dirname "$NM_CONF")"
    printf '# Written by campi scripts/install.sh: Wi-Fi power saving off (2 = disabled)\n[connection]\nwifi.powersave = 2\n' > "$NM_CONF"
    systemctl reload NetworkManager 2>/dev/null || true
    echo "turned off permanently ($NM_CONF)"
else
    warn "NetworkManager not found: Wi-Fi power saving not changed"
fi
for dev in /sys/class/net/*; do
    [ -d "$dev/wireless" ] || continue
    iface="$(basename "$dev")"
    if command -v iw >/dev/null 2>&1 && iw dev "$iface" set power_save off 2>/dev/null; then
        echo "$iface: power saving off now"
    fi
done

# ------------------------------------------------------------------ streaming (optional)
# before the service is (re)started, so campi starts with what it installs (e.g. the overlay fonts)
if [ "$STREAMING" = 1 ]; then
    say "Streaming (publish plugin: ffmpeg + MediaMTX, overlay fonts + Pillow)"
    bash "$REPO/plugins/publish/install.sh"
fi

# ------------------------------------------------------------------ 4. service
if [ "$WITH_SERVICE" = 1 ]; then
    say "Service ($SERVICE)"
    # keep Environment= lines you added (CAMPI_CONFIG_DIR, CAMPI_DATA_DIR, CAMPI_WEB_INSTALL, ...)
    extra_env=""
    if [ -f "$UNIT_DIR/$SERVICE" ]; then
        extra_env="$(grep -E '^[[:space:]]*Environment=' "$UNIT_DIR/$SERVICE" | grep -v 'PYTHONUNBUFFERED' || true)"
        [ -z "$extra_env" ] || echo "keeping your settings from the existing service file:"$'\n'"$extra_env"
    fi
    if systemctl is-enabled "$OLD_SERVICE" >/dev/null 2>&1; then
        echo "disabling the old $OLD_SERVICE (both would use the camera and port $PORT)"
        systemctl disable --now "$OLD_SERVICE" || true
    fi
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_DIR/$SERVICE" <<EOF
# Written by scripts/install.sh: run it again to update this file (Environment= lines are kept).
[Unit]
Description=campi camera server
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$REPO
# give USB cameras a moment after boot
ExecStartPre=/bin/sleep 5
Environment=PYTHONUNBUFFERED=1
# Optional settings (see README "Configuration files"), e.g.:
# Environment=CAMPI_CONFIG_DIR=/home/$RUN_USER/.config/campi
# Environment=CAMPI_DATA_DIR=/media/$RUN_USER/usbdrive/campi_data
# Environment=CAMPI_WEB_INSTALL=0
${extra_env}
ExecStart=$REPO/venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --capture-output --enable-stdio-inheritance --bind 0.0.0.0:$PORT app:app
Restart=always
# a crash inside a camera driver ends the process: come back after 5 s (the saved camera and the
# plugins that were on are restored automatically)
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null
    if systemctl restart "$SERVICE"; then
        echo "enabled and (re)started"
    else
        warn "the service didn't start. Look at: journalctl -u $SERVICE -n 50"
    fi
fi

# ------------------------------------------------------------------ 5. checks
say "Checks"
if [ "$RUN_USER" = root ] || sudo -u "$RUN_USER" -n sudo -n true >/dev/null 2>&1; then
    echo "$RUN_USER can use sudo without a password: Wi-Fi setup, the restart button and plugin installs work from the web page"
else
    warn "$RUN_USER needs a password for sudo, so Wi-Fi setup, the restart button and plugin installs won't work from the web page (everything else does). On Raspberry Pi OS 6.2 or later, turn on passwordless sudo in 'sudo raspi-config' (or Control Centre > System); see README 'Passwordless sudo'."
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
HOST="$(hostname)"
if [ "$WITH_SERVICE" = 1 ]; then
    up=0
    for _ in $(seq 1 "$START_TIMEOUT"); do
        if curl -fsS -o /dev/null "http://127.0.0.1:$PORT/server" 2>/dev/null; then up=1; break; fi
        sleep 1
    done
    if [ "$up" = 1 ]; then
        echo "campi is answering on port $PORT"
    else
        warn "campi didn't answer within $START_TIMEOUT s. Look at: journalctl -u $SERVICE -n 50"
    fi
fi

say "Done"
if [ "$WITH_SERVICE" = 1 ]; then
    cat <<EOF
Open campi:   http://${IP:-<pi-address>}:$PORT    (or http://$HOST.local:$PORT)

The service starts on boot. Useful commands:
  journalctl -u $SERVICE -f          follow the log
  sudo systemctl restart $SERVICE    restart (also: Settings > Server in the web page)
  sudo bash scripts/install.sh       update after a 'git pull'
EOF
else
    cat <<EOF
Dependencies installed. Start campi by hand:
  cd $REPO && venv/bin/gunicorn --workers 1 --threads 16 --timeout 120 --bind 0.0.0.0:$PORT app:app
or run this script without --no-service to install the service.
EOF
fi
