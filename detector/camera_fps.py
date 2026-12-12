"""How many pictures per second does the camera really send?

The detector can never check more frames than the camera sends, and the live feed can never be smoother. This
opens the camera the same way the detector does (both lenses, if a plate camera is set) and counts for a few
seconds. Stop the detector first: the camera allows only a few connections at once, and a running detector
would also slow this count down.

   python camera_fps.py
   python camera_fps.py --seconds 20

The camera's address (with its password) is read from detector_config.json and never printed.
"""
import argparse
import os
import sys
import time

import cv2

from detector.config import load


def measure(name, source, seconds):
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|allowed_media_types;video")
    src = int(source) if str(source).isdigit() else source
    cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG) if isinstance(src, str) else cv2.VideoCapture(src)
    if not cap.isOpened():
        print(f"{name}: could not open it (check that the detector is stopped and the camera is on).")
        return
    said = cap.get(cv2.CAP_PROP_FPS) or 0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    for _ in range(10):                       # the first pictures come in a burst from the camera's buffer
        cap.grab()
    n, start = 0, time.monotonic()
    while time.monotonic() - start < seconds:
        if not cap.grab():
            print(f"{name}: the picture stopped after {n} frames.")
            break
        n += 1
    took = time.monotonic() - start
    cap.release()
    real = n / took if took else 0
    print(f"{name}: {w}x{h}, the camera says {said:.0f} fps, it really sent {real:.1f} fps")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default="detector_config.json")
    ap.add_argument("--seconds", type=float, default=10.0)
    a = ap.parse_args()
    cfg = load(a.config)
    if not cfg.source:
        sys.exit("No camera is set in the config (source).")
    print(f"Counting for {a.seconds:.0f} seconds per camera...")
    measure("Wide camera ", cfg.source, a.seconds)
    if cfg.plate_source:
        measure("Plate camera", cfg.plate_source, a.seconds)
    print("\nThe detector currently checks about 11 fps. If the camera sends 15, that is the most it can ever reach;"
          "\nif it sends 25 or 30, the rest is the laptop's work per frame.")


if __name__ == "__main__":
    main()
