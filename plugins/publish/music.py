"""
Music library for the publish plugin: audio files played as the stream's sound instead of silence.

Uploaded files are converted once to FLAC, 48 kHz stereo 16-bit (lossless, about 5-6 MB per
minute). Every track then has the same format, so ffmpeg can play the playlist back-to-back
(concat demuxer) and loop it forever (-stream_loop -1): when the last track ends, it starts again
from the first. A file ffmpeg can't read is rejected at upload, not in the middle of a broadcast.

Files, in <data folder>/publish/music/:
    library.json    the playlist: [{id, name, duration, bytes, added}], in play order
    <id>.flac       the converted tracks
    playlist.txt    written for each ffmpeg run (concat list, in order or shuffled)
"""

import json
import os
import random
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

EXTENSIONS = (".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif")
MAX_UPLOAD_BYTES = 300 * 1024 * 1024       # per file
CONVERT_TIMEOUT = 600                       # s


class MusicError(Exception):
    """A problem with a music file or the library. .status is the HTTP status to answer with."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class MusicLibrary:
    def __init__(self, folder, log=print):
        self.folder = Path(folder)
        self.log = log
        self.lock = threading.Lock()
        self.version = 0                    # changes whenever the playlist changes

    # ------------------------------------------------------------------ storage
    def _load(self):
        try:
            data = json.loads((self.folder / "library.json").read_text())
            return [t for t in data.get("tracks", []) if isinstance(t, dict) and t.get("id")]
        except FileNotFoundError:
            return []
        except Exception as e:
            self.log(f"music: ignoring invalid library.json: {e}")
            return []

    def _save(self, tracks):
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / "library.json.tmp"
        tmp.write_text(json.dumps({"tracks": tracks}, indent=2))
        os.replace(tmp, self.folder / "library.json")
        self.version += 1

    def path(self, track_id):
        return self.folder / f"{track_id}.flac"

    def tracks(self):
        """The playlist, in play order (tracks whose file is missing are left out)."""
        with self.lock:
            return [t for t in self._load() if self.path(t["id"]).is_file()]

    def summary(self):
        tracks = self.tracks()
        return {"tracks": tracks, "count": len(tracks),
                "total_s": round(sum(t.get("duration") or 0 for t in tracks), 1)}

    # ------------------------------------------------------------------ changes
    def add(self, upload):
        """upload: a werkzeug FileStorage. Converts it and appends it to the playlist."""
        name = os.path.basename(upload.filename or "").strip() or "track"
        ext = os.path.splitext(name)[1].lower()
        if ext not in EXTENSIONS:
            raise MusicError(f"'{name}': not an audio file this server accepts ({', '.join(EXTENSIONS)})")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise MusicError("ffmpeg is not installed (needed to convert music)", 409)
        self.folder.mkdir(parents=True, exist_ok=True)
        track_id = secrets.token_hex(6)
        incoming = self.folder / f"incoming-{track_id}{ext}"
        out = self.path(track_id)
        part = out.with_name(out.name + ".part")
        try:
            upload.save(incoming)
            size = incoming.stat().st_size
            if size > MAX_UPLOAD_BYTES:
                raise MusicError(f"'{name}' is too big ({size / 1e6:.0f} MB, max "
                                 f"{MAX_UPLOAD_BYTES / 1e6:.0f} MB)", 413)
            if size == 0:
                raise MusicError(f"'{name}' is empty")
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-v", "error", "-y", "-i", str(incoming), "-vn", "-map", "0:a:0",
                 "-ac", "2", "-ar", "48000", "-sample_fmt", "s16", "-c:a", "flac", "-f", "flac", str(part)],
                capture_output=True, text=True, timeout=CONVERT_TIMEOUT)
            if result.returncode != 0 or not part.is_file() or part.stat().st_size == 0:
                detail = (result.stderr or "").strip().splitlines()
                raise MusicError(f"'{name}' couldn't be read as audio"
                                 + (f": {detail[-1]}" if detail else ""), 422)
            duration = self._duration(part)
            if not duration or duration < 0.2:
                raise MusicError(f"'{name}' has no usable audio", 422)
            os.replace(part, out)
        except subprocess.TimeoutExpired:
            raise MusicError(f"converting '{name}' took too long", 422)
        finally:
            for f in (incoming, part):
                try:
                    f.unlink()
                except FileNotFoundError:
                    pass
        track = {"id": track_id, "name": name, "duration": round(duration, 2),
                 "bytes": out.stat().st_size, "added": time.time()}
        with self.lock:
            tracks = self._load()
            tracks.append(track)
            self._save(tracks)
        self.log(f"music: added '{name}' ({duration / 60:.1f} min)")
        return track

    @staticmethod
    def _duration(path):
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                  str(path)], capture_output=True, text=True, timeout=30).stdout.strip()
            return float(out)
        except Exception:
            return None

    def remove(self, track_id):
        with self.lock:
            tracks = self._load()
            keep = [t for t in tracks if t["id"] != track_id]
            if len(keep) == len(tracks):
                raise MusicError(f"no track '{track_id}'", 404)
            self._save(keep)
        try:
            self.path(track_id).unlink()
        except FileNotFoundError:
            pass

    def move(self, track_id, position):
        """Move a track to `position` (0 = first) in the playlist."""
        with self.lock:
            tracks = self._load()
            idx = next((i for i, t in enumerate(tracks) if t["id"] == track_id), None)
            if idx is None:
                raise MusicError(f"no track '{track_id}'", 404)
            if not isinstance(position, int) or isinstance(position, bool):
                raise MusicError("'position' must be a number")
            position = max(0, min(len(tracks) - 1, position))
            tracks.insert(position, tracks.pop(idx))
            self._save(tracks)

    # ------------------------------------------------------------------ playback
    def write_playlist(self, shuffle=False):
        """Write the concat list for ffmpeg. Returns (path, tracks in play order) or (None, [])."""
        tracks = self.tracks()
        if not tracks:
            return None, []
        if shuffle:
            tracks = random.sample(tracks, len(tracks))
        lines = ["ffconcat version 1.0"]
        for t in tracks:
            p = str(self.path(t["id"]).resolve()).replace("'", "'\\''")
            lines.append(f"file '{p}'")
        path = self.folder / "playlist.txt"
        path.write_text("\n".join(lines) + "\n")
        return path, tracks
