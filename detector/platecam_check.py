"""Check the plate camera's aim: where it looks inside the main camera's picture.

   python platecam_check.py --config detector_config.json
   python platecam_check.py --main wide.jpg --plate tele.jpg            (two saved pictures, or two video files)

It takes one picture from each camera (`source` and `plate_source` in the config), finds where the plate camera's
view lies in the main one, and saves platecam_check.jpg: the main picture with that place outlined, and the plate
camera's picture beside it. It also prints a plate_cam_area to copy into the config, which the detector uses only
when it cannot match the two pictures itself (at night, for example).

What to look for: the outline should sit on the stretch of road where vehicles pass nearest, inside the yellow
speed zone, and a passing motorcycle's plate should be clearly readable in the plate camera's picture.
"""
import argparse
import os
import sys
import time

import cv2
import numpy as np

from detector import config as config_mod
from detector.platecam import find_view, outline, view_from_area
from detector.video import FrameSource


def grab(source, wait_s=20.0):
    """One picture from a camera, a video file or a picture file."""
    if isinstance(source, str) and os.path.isfile(source) and source.lower().endswith((".jpg", ".jpeg", ".png")):
        return cv2.imread(source)
    src = FrameSource(source)
    until = time.monotonic() + wait_s
    try:
        for i, frame in enumerate(src.frames()):
            if src.is_file or i >= 10 or time.monotonic() > until:    # (a camera: past the first frames)
                return frame.image
    finally:
        src.close()
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="detector_config.json")
    ap.add_argument("--main", help="the main (wide) camera: RTSP address, video or picture file")
    ap.add_argument("--plate", help="the plate (telephoto) camera: RTSP address, video or picture file")
    ap.add_argument("--out", default="platecam_check.jpg")
    args = ap.parse_args()
    main_src, plate_src, area = args.main, args.plate, None
    if not (main_src and plate_src):
        cfg = config_mod.load(args.config)
        main_src, plate_src, area = main_src or cfg.source, plate_src or cfg.plate_source, cfg.plate_cam_area
    if not plate_src:
        sys.exit("No plate camera: set plate_source in the config (for a Tapo C246D: the same address as source, "
                 "with stream6 in place of stream1), or pass --plate.")
    print("Taking a picture from each camera...")
    wide, tele = grab(main_src), grab(plate_src)
    if wide is None or tele is None:
        sys.exit(f"No picture from the {'main' if wide is None else 'plate'} camera. Check its address and account.")
    found = find_view(tele, wide)
    if found:
        H, inliers = found
        how = f"found by matching the two pictures ({inliers} matching points)"
    elif area:
        H, how = view_from_area(area, tele.shape, wide.shape), "from plate_cam_area in the config (no match found)"
    else:
        sys.exit("Could not find the plate camera's view in the main picture. Are both lenses looking at the same "
                 "stretch of road, in daylight? If they are, set plate_cam_area in the config by hand.")
    q = outline(H, tele.shape)
    pic = wide.copy()
    cv2.polylines(pic, [np.int32(q)], True, (255, 200, 0), max(3, wide.shape[1] // 400))
    cv2.putText(pic, "TELEPHOTO CAMERA", (int(q[:, 0].min()) + 8, int(q[:, 1].min()) + 40),
                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 200, 0), 3, cv2.LINE_AA)
    h = wide.shape[0]
    side = cv2.resize(tele, (int(tele.shape[1] * h / tele.shape[0]), h))
    cv2.imwrite(args.out, np.hstack([pic, side]))
    W, Hh = wide.shape[1], wide.shape[0]
    box = [max(0.0, q[:, 0].min() / W), max(0.0, q[:, 1].min() / Hh), min(1.0, q[:, 0].max() / W), min(1.0, q[:, 1].max() / Hh)]
    zoom = tele.shape[1] / max(1.0, q[:, 0].max() - q[:, 0].min())
    print(f"Plate camera view {how}.")
    print(f"It covers {100 * (box[2] - box[0]):.0f}% of the main picture's width: about {zoom:.1f}x closer.")
    print(f"Saved {args.out}: the outline on the left is where the plate camera looks.")
    print(f'For the config, if the pictures ever cannot be matched:  "plate_cam_area": [{box[0]:.3f}, {box[1]:.3f}, '
          f"{box[2]:.3f}, {box[3]:.3f}]")


if __name__ == "__main__":
    main()
