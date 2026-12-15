"""What the website needs to know about an evidence video without playing it: the size of its picture, read from the
MP4 file's own track header (a few small reads; nothing like ffprobe is needed on the laptop).

A clip of both cameras side by side (the detector's live_layout "side") is about three and a half times as wide as it
is tall. In the photo's column of a record page each camera would show small, so the page gives such a clip the
page's whole width, under the photo and the details. Knowing it before the page is drawn means nothing moves once the
video loads."""
import functools
import os
import struct

from flask import current_app

try:
    from werkzeug.security import safe_join
except ImportError:  # pragma: no cover - older Werkzeug
    from werkzeug.utils import safe_join

# One camera is 16:9 (1.78), both stacked about 0.9, both side by side about 3.5.
WIDE = 2.2


def mp4_size(path):
    """(width, height) of the MP4's video track, or None when it cannot be told (missing, not an MP4, damaged)."""
    try:
        st = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return _size(path, st.st_mtime_ns, st.st_size)


@functools.lru_cache(maxsize=512)
def _size(path, _mtime_ns, length):
    try:
        with open(path, "rb") as f:
            for kind, body, end in _boxes(f, 0, length):
                if kind == b"moov":
                    return _from_moov(f, body, end)
    except (OSError, struct.error, ValueError):
        return None
    return None


def _from_moov(f, start, end):
    """The first track with a picture (the sound's track header says 0 x 0)."""
    for kind, body, stop in _boxes(f, start, end):
        if kind != b"trak":
            continue
        for k, b, s in _boxes(f, body, stop):
            if k == b"tkhd":
                f.seek(b)
                payload = f.read(min(s - b, 128))
                # width and height end the track header, as 16.16 numbers, whatever its version (84 or 96 bytes)
                if len(payload) in (84, 96):
                    w = struct.unpack(">I", payload[-8:-4])[0] >> 16
                    h = struct.unpack(">I", payload[-4:])[0] >> 16
                    if w and h:
                        return w, h
                break
    return None


def _boxes(f, start, end):
    """The boxes between start and end: (kind, where its contents start, where it ends). The big ones (the video
    itself) are stepped over, not read."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        body = pos + 8
        if size == 1:                         # a 64-bit size follows
            big = f.read(8)
            if len(big) < 8:
                return
            size, body = struct.unpack(">Q", big)[0], pos + 16
        elif size == 0:                       # to the end of the file
            size = end - pos
        if size < body - pos or pos + size > end:
            return                            # damaged: stop rather than guess
        yield kind, body, pos + size
        pos += size


def clip_wide(rel):
    """True for a clip of both cameras side by side: its record page shows it across the page."""
    if not rel:
        return False
    path = safe_join(current_app.config["EVIDENCE_DIR"], str(rel).replace("\\", "/"))
    size = mp4_size(path) if path else None
    return bool(size) and size[0] / float(size[1]) > WIDE
