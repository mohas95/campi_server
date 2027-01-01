#!/usr/bin/env bash
# Installs what campi needs for publishing (see docs/STREAMING.md):
#   - ffmpeg   (apt)      encodes the camera stream to H.264 and sends it out
#   - MediaMTX (GitHub)   media server: RTSP for OBS/VLC, WebRTC/HLS for browsers
#                         installed as a systemd service that starts on boot
#   - fonts (apt)         DejaVu Sans and Noto Color Emoji, for the song / chat overlays
#   - Pillow (pip)        draws the overlays' text, into campi's venv if there is one
#
# Usage (on the Pi, from the repo folder):
#   sudo bash plugins/publish/install.sh               install / upgrade both
#   sudo bash plugins/publish/install.sh --ffmpeg-only  only ffmpeg (streaming platforms only, no media server)
#   sudo bash plugins/publish/install.sh --uninstall    remove MediaMTX (keeps ffmpeg and the config)
#   sudo MEDIAMTX_VERSION=v1.21.3 bash plugins/publish/install.sh   a specific MediaMTX version
#   GITHUB_TOKEN=...   (optional) used for the GitHub API lookup, which allows few anonymous requests
#                      per hour from shared addresses such as CI machines
#
# Safe to run again: an existing /usr/local/etc/mediamtx.yml is never overwritten.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive     # never stop to ask questions (also run from the Settings page)

BIN=/usr/local/bin/mediamtx
CONF=/usr/local/etc/mediamtx.yml
UNIT=/etc/systemd/system/mediamtx.service
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run with sudo: sudo $0 $*"

MODE=install
case "${1:-}" in
    "") ;;
    --ffmpeg-only) MODE=ffmpeg ;;
    --uninstall) MODE=uninstall ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) die "unknown option '$1' (see --help)" ;;
esac

if [ "$MODE" = uninstall ]; then
    say "Removing MediaMTX"
    systemctl disable --now mediamtx 2>/dev/null || true
    rm -f "$UNIT" "$BIN"
    systemctl daemon-reload
    echo "Removed. Kept $CONF (delete it yourself if you want) and ffmpeg."
    exit 0
fi

# ---------------------------------------------------------------- ffmpeg
say "Installing ffmpeg (apt)"
apt-get update
apt-get install -y ffmpeg curl ca-certificates python3
# Capture the output first: piping ffmpeg straight into `grep -q` / `head` makes ffmpeg exit with
# SIGPIPE (141) once they stop reading, which `set -o pipefail` treats as a failure.
encoders="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
grep -q libx264 <<<"$encoders" || die "this ffmpeg has no libx264 (H.264) encoder"
version="$(ffmpeg -hide_banner -version 2>/dev/null || true)"
echo "ffmpeg: ${version%%$'\n'*} (with libx264)"

# ---------------------------------------------------------------- overlays
say "Installing fonts and Pillow for the overlays"
apt-get install -y fonts-dejavu-core fonts-noto-color-emoji
VENV="$(cd "$SCRIPT_DIR/../.." && pwd)/venv"
if [ -x "$VENV/bin/pip" ]; then
    owner="$(stat -c %U "$VENV")"          # install as the venv's owner, not root
    sudo -u "$owner" "$VENV/bin/pip" install --upgrade pillow \
        || echo "Couldn't install Pillow; run: $VENV/bin/pip install pillow"
else
    echo "No venv at $VENV: install Pillow where campi's Python finds it (pip install pillow)"
fi
echo "Restart campi to use newly installed fonts: sudo systemctl restart campi"

if [ "$MODE" = ffmpeg ]; then
    echo; echo "Done (ffmpeg only). The campi Publishing panel picks it up within a few seconds."
    exit 0
fi

# ---------------------------------------------------------------- MediaMTX
case "$(uname -m)" in
    aarch64|arm64) ARCH_RE='linux_arm64(v8)?' ;;
    armv7l)        ARCH_RE='linux_armv7' ;;
    armv6l)        ARCH_RE='linux_armv6' ;;
    x86_64)        ARCH_RE='linux_amd64' ;;
    *) die "no MediaMTX build for $(uname -m)" ;;
esac

if [ -n "${MEDIAMTX_VERSION:-}" ]; then
    API="https://api.github.com/repos/bluenviron/mediamtx/releases/tags/${MEDIAMTX_VERSION}"
else
    API="https://api.github.com/repos/bluenviron/mediamtx/releases/latest"
fi
say "Looking up MediaMTX release (${MEDIAMTX_VERSION:-latest})"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
AUTH=()
[ -z "${GITHUB_TOKEN:-}" ] || AUTH=(-H "Authorization: Bearer $GITHUB_TOKEN")
curl -fsSL ${AUTH[@]+"${AUTH[@]}"} "$API" -o "$TMP/release.json" || die "could not reach GitHub ($API)"

# prints: <tag> <asset name> <download url> <sha256 from the release notes, or '-'>
read -r TAG NAME URL SUM < <(python3 - "$TMP/release.json" "$ARCH_RE" <<'EOF'
import json, re, sys
rel = json.load(open(sys.argv[1]))
pat = re.compile(r"^mediamtx_v[\d.]+_" + sys.argv[2] + r"\.tar\.gz$")
assets = [a for a in rel.get("assets", []) if pat.match(a["name"])]
if not assets:
    sys.exit("no matching asset in release " + rel.get("tag_name", "?"))
a = assets[0]
m = re.search(re.escape(a["name"]) + r"\W+([0-9a-f]{64})", rel.get("body") or "")
print(rel["tag_name"], a["name"], a["browser_download_url"], m.group(1) if m else "-")
EOF
) || die "could not find a MediaMTX download for this machine"

if [ -x "$BIN" ]; then
    echo "Installed: $("$BIN" --version 2>/dev/null || echo unknown)   available: $TAG"
fi

say "Downloading $NAME"
curl -fL --progress-bar "$URL" -o "$TMP/$NAME"
if [ "$SUM" != "-" ]; then
    echo "$SUM  $TMP/$NAME" | sha256sum -c --quiet - || die "checksum mismatch, not installing"
    echo "checksum ok"
else
    echo "(no checksum in the release notes; skipping verification)"
fi
tar -xzf "$TMP/$NAME" -C "$TMP" mediamtx mediamtx.yml

say "Installing MediaMTX $TAG"
install -m 755 "$TMP/mediamtx" "$BIN"
mkdir -p "$(dirname "$CONF")"
if [ -f "$CONF" ]; then
    echo "Keeping your existing $CONF (the new default is at $CONF.new for comparison)"
    install -m 644 "$TMP/mediamtx.yml" "$CONF.new"
else
    install -m 644 "$TMP/mediamtx.yml" "$CONF"
fi
install -m 644 "$SCRIPT_DIR/mediamtx.service" "$UNIT"
systemctl daemon-reload
systemctl enable mediamtx >/dev/null
systemctl restart mediamtx
sleep 2
systemctl is-active --quiet mediamtx || { journalctl -u mediamtx -n 30 --no-pager; die "MediaMTX did not start"; }

IP="$(hostname -I | awk '{print $1}')"
say "Done"
cat <<EOF
MediaMTX is running (sudo systemctl status mediamtx; logs: journalctl -u mediamtx -f).

Next:
  1. Open http://$IP:5000. The Publishing panel picks up ffmpeg and MediaMTX by itself
     (no restart needed). Press "Start publishing".
  2. Watch it:
       OBS / VLC (RTSP):   rtsp://$IP:8554/campi
       Browser (WebRTC):   http://$IP:8889/campi
       Browser (HLS):      http://$IP:8888/campi

Anyone on your network can watch these by default; see docs/STREAMING.md (Security).
EOF
