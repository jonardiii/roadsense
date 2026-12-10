"""The detector's small web server for the web system's "Live feed" page.

  /live/live.m3u8 and /live/seg_*.ts   the live picture with the microphone's sound, and the last minutes of it to
                                       rewind (made by livestream.LiveStream); the web page plays these
  /video_feed                          the newest picture alone, as motion-JPEG (an <img> can show it): used when
                                       the stream with sound is not available

By default it listens on this laptop only (127.0.0.1), because the picture shows plates and people. Only the
RoadSense web page itself (on this laptop, or on the same computer name when shared on the network) may read the
stream from another page: browsers enforce that with the Access-Control-Allow-Origin answer below.
"""
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import cv2

log = logging.getLogger("roadsense.live")
# a piece or playlist of the feed, or of its lighter copy for online viewers (online/...)
SAFE_NAME = re.compile(r"^(online/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(m3u8|ts)$")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "[::1]")


def origin_allowed(origin, host_header):
    """True for the RoadSense web page: any port on this laptop, or the same computer name it was reached by."""
    try:
        o = urlsplit(origin)
    except ValueError:
        return False
    if o.scheme not in ("http", "https") or not o.hostname:
        return False
    if o.hostname in LOCAL_HOSTS:
        return True
    own = (host_header or "").rsplit(":", 1)[0].strip("[]").lower()
    return bool(own) and o.hostname.lower() == own


class LiveFeed:
    def __init__(self, port=5001, host="127.0.0.1", width=960, fps=8.0, quality=70, stream_folder=None):
        self.width, self.min_gap, self.quality = width, 1.0 / max(1.0, fps), quality
        self.stream_folder = stream_folder
        self.stream_ready = None    # function -> True while the live stream is being written (set by the program)
        self._jpeg = None
        self._lock = threading.Lock()
        self._last = 0.0
        feed = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 15        # a viewer that stops reading (a sleeping tablet, a paused tab) is let go

            def log_message(self, *args):
                pass

            def _cors(self):
                origin = self.headers.get("Origin")
                if origin and origin_allowed(origin, self.headers.get("Host")):
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.send_header("Access-Control-Allow-Methods", "GET")
                self.end_headers()

            def do_GET(self):
                path = self.path.split("?")[0]
                if path.startswith("/live/"):
                    self._stream_file(path[len("/live/"):])
                    return
                if path not in ("/video_feed", "/"):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-cache, private")
                self._cors()
                self.end_headers()
                last = None
                try:
                    while True:
                        data = feed.latest()
                        if data is not None and data is not last:
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                             + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                            last = data
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

            def _stream_file(self, name):
                folder = feed.stream_folder
                # no playlist until the stream is really being written (a stale one would be played, then freeze)
                if name.endswith(".m3u8") and feed.stream_ready is not None and not feed.stream_ready():
                    self.send_error(404)
                    return
                if not folder or not SAFE_NAME.match(name):
                    self.send_error(404)
                    return
                try:
                    with open(os.path.join(folder, name), "rb") as fh:
                        data = fh.read()
                except OSError:
                    self.send_error(404)          # not written yet, or already rotated out
                    return
                playlist = name.endswith(".m3u8")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl" if playlist else "video/mp2t")
                self.send_header("Content-Length", str(len(data)))
                # the playlist changes every two seconds; a piece never changes once written
                self.send_header("Cache-Control", "no-cache, private" if playlist else "private, max-age=3600")
                self._cors()
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        class Server(ThreadingHTTPServer):
            # On Windows "reuse address" lets a second program take the same port without an error, and then
            # nobody knows which one answers. Fail loudly instead (the detector carries on without the feed).
            allow_reuse_address = os.name != "nt"
            daemon_threads = True

        self.server = Server((host, port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        where = "localhost" if host == "127.0.0.1" else host
        log.info("Live feed at http://%s:%d (set this address in the web Settings page)", where, self.server.server_port)

    def wanted(self):
        return time.monotonic() - self._last >= self.min_gap

    def update(self, image):
        self._last = time.monotonic()
        h, w = image.shape[:2]
        if w > self.width:
            image = cv2.resize(image, (self.width, int(h * self.width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if ok:
            with self._lock:
                self._jpeg = buf.tobytes()

    def latest(self):
        with self._lock:
            return self._jpeg

    def close(self):
        self.server.shutdown()
        self.server.server_close()
