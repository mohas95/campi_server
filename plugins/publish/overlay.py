"""
Overlays drawn onto the published video: the song that's playing and the live chat.

They're part of the picture, so they show on every destination and in YouTube's archive.
Drawing is cheap: each box is drawn with Pillow only when its text changes (a new message, a
new song, a message fading out), kept as a small picture, and blended into each frame's corner.

Fonts: DejaVu Sans, and Noto Color Emoji for emoji (both installed by plugins/publish/install.sh);
without an emoji font, emoji are left out.
"""
import io
import queue
import re
import threading
import time
import unicodedata
import zlib
from urllib.parse import urlsplit

import numpy as np

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:                      # the publish plugin lists Pillow as a requirement
    Image = ImageDraw = ImageFont = None

FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
BOLD_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]
EMOJI_FONTS = ["/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
               "/usr/share/fonts/noto-color-emoji/NotoColorEmoji.ttf"]
POSITIONS = ["top-left", "top-right", "bottom-left", "bottom-right"]
NAME_COLOURS = [(255, 110, 110), (120, 200, 255), (140, 230, 140), (255, 200, 90),
                (220, 150, 255), (255, 150, 210), (110, 230, 220), (240, 240, 130)]
OWNER_COLOUR = (255, 215, 0)
PAID_BG = (30, 90, 200)
FADE = 2.0                               # s a message takes to fade out
# platform labels: (text, background) in the platforms' own colours
LABELS = {"youtube": ("YT", (230, 33, 23)), "twitch": ("TW", (145, 70, 255)),
          "kick": ("K", (40, 170, 20)), "facebook": ("FB", (24, 119, 242))}


def available():
    return Image is not None


def rgb(hex_colour, default=(0, 0, 0)):
    """(r, g, b) from "#rrggbb"."""
    try:
        h = hex_colour.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else default
    except (AttributeError, ValueError):
        return default


# --------------------------------------------------------------------------- emotes
# Emote pictures come only from the platforms' own image servers.
EMOTE_HOSTS = ("static-cdn.jtvnw.net", "files.kick.com", "ggpht.com", "googleusercontent.com", "ytimg.com")
EMOTE_MAX_BYTES = 2_000_000           # the downloaded file
EMOTE_MAX_SIDE = 96                   # pixels: stored at most this big (drawn at about the text height)
EMOTE_KEEP = 300                      # pictures kept: at most ~10 MB of memory (96 x 96 x 4 bytes each)


def _http_fetch(url):
    import requests
    r = requests.get(url, timeout=10, stream=True, headers={"User-Agent": "Mozilla/5.0 campi"})
    r.raise_for_status()
    data = r.raw.read(EMOTE_MAX_BYTES + 1, decode_content=True)
    if len(data) > EMOTE_MAX_BYTES:
        raise ValueError("emote picture too large")
    return data


class EmoteCache:
    """Emote pictures by URL, fetched in the background. get() never waits: None until it's here
    (the overlay shows the emote's name meanwhile, then redraws: `version` changes)."""

    def __init__(self, fetch=_http_fetch):
        self.fetch = fetch
        self._img = {}                   # url -> RGBA image, or False if it couldn't be had; least
                                         # recently used first
        self._sized = {}                 # (url, height) -> resized image
        self._pending = set()
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._thread = None
        self.version = 0

    @staticmethod
    def allowed(url):
        u = urlsplit(url or "")
        host = (u.hostname or "").lower()
        return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in EMOTE_HOSTS)

    def get(self, url, height):
        with self._lock:
            base = self._img.get(url)
            if base is not None:
                self._img[url] = self._img.pop(url)          # used now: to the end of the queue
            if base is None:
                if url not in self._pending and self.allowed(url):
                    self._pending.add(url)
                    self._queue.put(url)
                    if not self._thread or not self._thread.is_alive():
                        self._thread = threading.Thread(target=self._work, daemon=True, name="emotes")
                        self._thread.start()
                return None
            if base is False:
                return None
            key = (url, height)
            if key not in self._sized:
                w = max(1, int(base.width * height / max(1, base.height)))
                self._sized[key] = base.resize((w, height), Image.LANCZOS)
            return self._sized[key]

    def _work(self):
        while True:
            try:
                url = self._queue.get(timeout=30)
            except queue.Empty:
                return
            try:
                im = Image.open(io.BytesIO(self.fetch(url)))
                im.seek(0)                                    # animated: the first frame
                im = im.convert("RGBA")
                if max(im.size) > EMOTE_MAX_SIDE:
                    im.thumbnail((EMOTE_MAX_SIDE, EMOTE_MAX_SIDE))
                result = im
            except Exception:
                result = False
            with self._lock:
                while len(self._img) >= EMOTE_KEEP:           # forget the least recently used
                    old = next(iter(self._img))
                    del self._img[old]
                    for key in [k for k in self._sized if k[0] == old]:
                        del self._sized[key]
                self._img[url] = result
                self._pending.discard(url)
                self.version += 1


EMOTES = EmoteCache()


def _first(paths):
    import os
    return next((p for p in paths if os.path.exists(p)), None)


def is_emoji(ch, font=None):
    """An emoji character (drawn with the emoji font). Symbols like ♪ or ☀ that the text font has
    are drawn as text."""
    cp = ord(ch)
    if 0x1F000 <= cp <= 0x1FAFF or cp in (0x200D, 0xFE0F, 0x20E3):
        return True
    if 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF:
        return font is None or not has_glyph(font, ch)
    return False


_NOTDEF = {}


def has_glyph(font, ch):
    """The font has a real glyph for ch (not its "missing" box)."""
    def look(c):
        m = font.getmask(c)
        return m.size, bytes(m)
    if id(font) not in _NOTDEF:
        _NOTDEF[id(font)] = look("\U0010FFFD")
    return look(ch) != _NOTDEF[id(font)]


class Fonts:
    def __init__(self, size):
        self.size = size
        reg, bold = _first(FONTS), _first(BOLD_FONTS)
        if reg:
            self.text = ImageFont.truetype(reg, size)
            self.bold = ImageFont.truetype(bold, size) if bold else self.text
        else:
            self.text = self.bold = ImageFont.load_default(size)
        emoji = _first(EMOJI_FONTS)
        try:
            self.emoji = ImageFont.truetype(emoji, 109) if emoji else None   # a bitmap font: this size only
        except OSError:
            self.emoji = None
        self._emoji_cache = {}

    def emoji_image(self, seq):
        """An RGBA image of an emoji sequence at the text size, or None."""
        if self.emoji is None:
            return None
        if seq not in self._emoji_cache:
            img = Image.new("RGBA", (160 * max(1, len(seq)), 160), (0, 0, 0, 0))
            ImageDraw.Draw(img).text((0, 0), seq, font=self.emoji, embedded_color=True)
            box = img.getbbox()
            if not box:
                self._emoji_cache[seq] = None
            else:
                img = img.crop(box)
                h = int(self.size * 1.1)
                self._emoji_cache[seq] = img.resize((max(1, int(img.width * h / img.height)), h), Image.LANCZOS)
        return self._emoji_cache[seq]


def split_runs(text, font=None):
    """[(is_emoji, text)]: emoji sequences apart from ordinary text."""
    runs = []
    for ch in text:
        e = bool(is_emoji(ch, font) or (runs and runs[-1][0] and unicodedata.category(ch) in ("Mn", "Sk")))
        if runs and runs[-1][0] == e:
            runs[-1] = (e, runs[-1][1] + ch)
        else:
            runs.append((e, ch))
    return runs


class Layout:
    """Measures and draws one line of mixed text/emoji."""

    def __init__(self, fonts):
        self.f = fonts

    def tokens(self, content, font, emotes=None):
        """[(kind, value, width)]: words, spaces, emoji and emotes, for wrapping. content: a string,
        or a list of parts ("text", str) / ("img", url, name). emotes: an EmoteCache, or None to
        show emotes by name."""
        if isinstance(content, str):
            content = [("text", content)]
        out = []
        for part in content:
            if part[0] == "img":
                img = emotes.get(part[1], int(self.f.size * 1.15)) if emotes else None
                if img is not None:
                    out.append(("emoji", img, img.width))
                else:
                    out.append(("word", part[2], font.getlength(part[2])))
                continue
            out.extend(self._text_tokens(part[1], font, out))
        while out and out[0][0] == "space":
            out.pop(0)
        while out and out[-1][0] == "space":
            out.pop()
        return out

    def _text_tokens(self, text, font, before):
        out = []
        space = font.getlength(" ")
        for emoji, run in split_runs(text, font):
            if emoji:
                img = self.f.emoji_image(run)
                if img is not None:
                    out.append(("emoji", img, img.width))
                continue                                   # no emoji font: leave them out
            for part in re.split(r"(\s+)", run):
                if not part:
                    continue
                if part.isspace():
                    prev = out[-1] if out else (before[-1] if before else None)
                    if prev and prev[0] != "space":
                        out.append(("space", " ", space))
                else:
                    out.append(("word", part, font.getlength(part)))
        return out

    def wrap(self, tokens, first_width, width, font, max_lines):
        """Lines of tokens; the first line is narrower (the name sits before it)."""
        lines, line, used, limit = [], [], 0, first_width
        for tok in tokens:
            kind, val, w = tok
            if kind == "space" and not line:
                continue
            if used + w > limit and line:
                lines.append(line)
                line, used, limit = [], 0, width
                if kind == "space":
                    continue
            if not line and limit < width * 0.5 and w > limit:   # no room after a long name: next line
                lines.append([])
                used, limit = 0, width
            if kind == "word" and w > limit:                # a very long word: cut it
                while val and font.getlength(val) > limit - used:
                    cut = max(1, int(len(val) * (limit - used) / max(1, font.getlength(val))))
                    line.append(("word", val[:cut], font.getlength(val[:cut])))
                    lines.append(line)
                    line, used, limit, val = [], 0, width, val[cut:]
                if val:
                    tok = ("word", val, font.getlength(val))
                    w = tok[2]
                else:
                    continue
            line.append(tok)
            used += w
        if line:
            lines.append(line)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = lines[-1] + [("word", "…", font.getlength("…"))]
        return lines

    def draw(self, img, draw, x, y, line, font, colour, alpha):
        for kind, val, w in line:
            if kind == "word":
                draw.text((x + 1, y + 1), val, font=font, fill=(0, 0, 0, int(200 * alpha)))
                draw.text((x, y), val, font=font, fill=colour + (int(255 * alpha),))
            elif kind == "emoji":
                e = val
                if alpha < 1:
                    e = e.copy()
                    e.putalpha(e.getchannel("A").point(lambda a: int(a * alpha)))
                img.alpha_composite(e, (int(x), int(y + self.f.size * 0.05)))
            x += w


class Box:
    """A drawn overlay box: premultiplied BGR and 255-alpha, ready to blend at (x, y)."""

    def __init__(self, rgba):
        a = rgba[:, :, 3:4].astype(np.uint16)
        self.pre = (rgba[:, :, 2::-1].astype(np.uint16) * a)         # RGB -> BGR, times alpha
        self.inv = (255 - a)
        self.h, self.w = rgba.shape[:2]

    def blend(self, frame, x, y):
        h = min(self.h, frame.shape[0] - y)
        w = min(self.w, frame.shape[1] - x)
        if h <= 0 or w <= 0:
            return
        roi = frame[y:y + h, x:x + w]
        roi[:] = ((roi.astype(np.uint16) * self.inv[:h, :w] + self.pre[:h, :w]) // 255).astype(np.uint8)


class Overlay:
    """compose(frame, song, chat) -> the frame with the overlays (a copy, cached per frame)."""

    def __init__(self):
        self.opts = {}
        self._fonts = {}
        self._layers_key = None
        self._layers = []
        self._out_key = None
        self._out_src = None             # the frame the cached result was made from (kept, so it's
        self._out = None                 # never mistaken for a new frame at the same address)
        self.boxes_version = 0

    def configure(self, **opts):
        self.opts = opts

    def _font(self, frame_h):
        size = max(10, int(frame_h / 36 * self.opts.get("scale", 100) / 100))
        if size not in self._fonts:
            self._fonts = {size: Fonts(size)}
        return self._fonts[size]

    # ------------------------------------------------------------------ boxes
    def _song_box(self, song, fonts, max_w):
        text = "♪ " + song
        font = fonts.bold
        lay = Layout(fonts)
        toks = lay.tokens(text, font)
        lines = lay.wrap(toks, max_w, max_w, font, 1)
        pad = int(fonts.size * 0.45)
        line_h = int(fonts.size * 1.3)
        w = int(min(max_w, sum(t[2] for t in lines[0]) if lines else 0)) + 2 * pad
        img = Image.new("RGBA", (max(1, w), line_h + 2 * pad), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        colour, opacity = self.opts.get("song_box", ("#000000", 60))
        if opacity:
            d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=pad,
                                fill=rgb(colour) + (int(255 * opacity / 100),))
        if lines:
            lay.draw(img, d, pad, pad, lines[0], font, rgb(self.opts.get("text_color"), (255, 255, 255)), 1.0)
        return img

    def _chat_box(self, messages, fonts, box_w, now):
        """messages: [(msg, text)] oldest first. None if nothing to show."""
        lay = Layout(fonts)
        pad = int(fonts.size * 0.45)
        line_h = int(fonts.size * 1.3)
        inner = box_w - 2 * pad
        blocks = []
        for msg, text in messages:
            age_left = None
            if self.opts.get("chat_seconds"):
                age_left = self.opts["chat_seconds"] - (now - msg["seen"])
                if age_left <= 0:
                    continue
            alpha = 1.0 if age_left is None else max(0.0, min(1.0, age_left / FADE))
            name = msg["author"] + (f" {msg['amount']}" if msg.get("amount") else "") + ": "
            label = LABELS.get(msg.get("platform")) if self.opts.get("labels") else None
            label_w = self._label_width(label, fonts)
            name_w = label_w + fonts.bold.getlength(name)
            emotes = EMOTES if self.opts.get("emotes", True) else None
            lines = lay.wrap(lay.tokens(text, fonts.text, emotes), max(10, inner - name_w), inner, fonts.text, 3)
            blocks.append((msg, name, name_w, lines or [[]], alpha))
        blocks = blocks[-self.opts.get("chat_lines", 6):]
        if not blocks:
            return None
        gap = int(fonts.size * 0.35)
        heights = [len(b[3]) * line_h + 2 * gap for b in blocks]
        img = Image.new("RGBA", (box_w, sum(heights) + 2 * pad - 2 * gap), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        y = pad - gap
        for (msg, name, name_w, lines, alpha), h in zip(blocks, heights):
            box_colour, opacity = self.opts.get("chat_box", ("#000000", 60))
            text_colour = rgb(self.opts.get("text_color"), (255, 255, 255))
            if msg.get("amount"):                          # Super Chat / bits: always highlighted
                bg, opacity = PAID_BG, max(opacity, 60)
            else:
                bg = rgb(box_colour)
            if opacity:
                d.rounded_rectangle((0, y, box_w - 1, y + h - 1), radius=pad,
                                    fill=bg + (int(255 * opacity / 100 * alpha),))
            ty = y + gap
            if msg.get("owner"):
                colour = OWNER_COLOUR
            elif self.opts.get("name_colors") == "text colour":
                colour = text_colour
            else:
                colour = NAME_COLOURS[zlib.crc32(msg["author"].encode()) % len(NAME_COLOURS)]
            label = LABELS.get(msg.get("platform")) if self.opts.get("labels") else None
            nx = pad + self._draw_label(d, label, fonts, pad, ty, alpha)
            d.text((nx + 1, ty + 1), name, font=fonts.bold, fill=(0, 0, 0, int(200 * alpha)))
            d.text((nx, ty), name, font=fonts.bold, fill=colour + (int(255 * alpha),))
            for i, line in enumerate(lines):
                lay.draw(img, d, pad + (name_w if i == 0 else 0), ty + i * line_h, line, fonts.text,
                         text_colour, alpha)
            y += h
        return img

    def _small(self, fonts):
        if getattr(self, "_small_font", (None,))[0] != fonts.size:
            from PIL import ImageFont as _IF
            try:
                f = _IF.truetype(fonts.bold.path, max(8, int(fonts.size * 0.7)))
            except (AttributeError, OSError):
                f = fonts.bold
            self._small_font = (fonts.size, f)
        return self._small_font[1]

    def _label_width(self, label, fonts):
        if not label:
            return 0
        return int(self._small(fonts).getlength(label[0]) + fonts.size * 0.5 + fonts.size * 0.3)

    def _draw_label(self, d, label, fonts, x, y, alpha):
        """A small platform tag at (x, y); its width including the gap after it."""
        if not label:
            return 0
        text, bg = label
        small = self._small(fonts)
        tw = small.getlength(text)
        h = int(fonts.size * 0.95)
        w = int(tw + fonts.size * 0.5)
        top = y + int(fonts.size * 0.12)
        d.rounded_rectangle((x, top, x + w, top + h), radius=int(h * 0.25), fill=bg + (int(235 * alpha),))
        d.text((x + (w - tw) / 2, top + (h - small.size) / 2 - 1), text, font=small,
               fill=(255, 255, 255, int(255 * alpha)))
        return w + int(fonts.size * 0.3)

    def _place(self, pos, w, h, fw, fh, margin, offset):
        x = margin if pos.endswith("left") else fw - w - margin
        y = margin + offset if pos.startswith("top") else fh - h - margin - offset
        return max(0, x), max(0, y)

    def layers(self, size, song, chat, now=None):
        """[(Box, x, y)] for a frame of `size`, rebuilt only when something visible changed."""
        now = time.time() if now is None else now
        fw, fh = size
        o = self.opts
        # what's visible: quantized time only matters while something fades
        fading = tuple((m["id"], round(min(FADE, o["chat_seconds"] - (now - m["seen"])) * 4))
                       for m, _ in chat if o.get("chat_seconds") and o["chat_seconds"] - (now - m["seen"]) < FADE)
        visible = tuple(m["id"] for m, _ in chat
                        if not o.get("chat_seconds") or now - m["seen"] < o["chat_seconds"])
        key = (size, song, visible, fading, tuple(sorted(o.items())), EMOTES.version)
        if key == self._layers_key:
            return self._layers
        self._layers_key = key
        fonts = self._font(fh)
        margin = int(fh * 0.03)
        out = []
        song_img = self._song_box(song, fonts, int(fw * 0.6)) if song else None
        chat_img = self._chat_box(chat, fonts, int(fw * o.get("chat_width", 32) / 100), now) if chat else None
        same = song_img is not None and chat_img is not None and o.get("song_position") == o.get("chat_position")
        if chat_img is not None:
            x, y = self._place(o.get("chat_position", "bottom-right"), chat_img.width, chat_img.height, fw, fh, margin, 0)
            out.append((Box(np.asarray(chat_img)), x, y))
        if song_img is not None:
            offset = chat_img.height + int(margin / 2) if same else 0
            x, y = self._place(o.get("song_position", "bottom-left"), song_img.width, song_img.height, fw, fh, margin, offset)
            out.append((Box(np.asarray(song_img)), x, y))
        self._layers = out
        self.boxes_version += 1
        return out

    def compose(self, frame, song=None, chat=(), now=None):
        """The frame with the overlays. `frame` is never changed (the publisher reuses it)."""
        layers = self.layers((frame.shape[1], frame.shape[0]), song, chat, now)
        if not layers:
            return frame
        if frame is self._out_src and self._out_key == self.boxes_version:
            return self._out
        out = frame.copy()
        for box, x, y in layers:
            box.blend(out, x, y)
        self._out_src, self._out_key, self._out = frame, self.boxes_version, out
        return out
