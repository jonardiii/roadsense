"""Draw a dataset's boxes on a few of its images, to check them by eye before training.

   python preview_labels.py --data data\\motorcycle2_filled --n 30 --out preview_m2

Opens nothing by itself: look at the pictures in the --out folder.
"""
import argparse
import os
import random
import re

import cv2

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp"}
COLORS = [(0, 200, 255), (255, 120, 0), (0, 220, 0), (200, 0, 200), (0, 0, 255), (255, 0, 0), (0, 160, 160), (120, 120, 255)]


def names_of(root):
    path = os.path.join(root, "data.yaml")
    if not os.path.exists(path):
        return []
    text = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(r"names:\s*\[(.*?)\]", text, re.S)
    if m:
        return [x.strip().strip("'\"") for x in m.group(1).split(",") if x.strip()]
    return [mm.group(1).strip().strip("'\"") for mm in re.finditer(r"^\s+\d+:\s*(.+)$", text, re.M)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--out", default="preview")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    names = names_of(args.data)
    pairs = []
    for split in ("train", "valid", "val", "test"):
        for img_dir, lab_dir in ((os.path.join(args.data, split, "images"), os.path.join(args.data, split, "labels")),
                                 (os.path.join(args.data, "images", split), os.path.join(args.data, "labels", split))):
            if os.path.isdir(img_dir):
                for f in os.listdir(img_dir):
                    if os.path.splitext(f)[1].lower() in IMAGE_EXT:
                        pairs.append((os.path.join(img_dir, f), os.path.join(lab_dir, os.path.splitext(f)[0] + ".txt")))
    random.Random(args.seed).shuffle(pairs)
    os.makedirs(args.out, exist_ok=True)
    for img_path, lab_path in pairs[:args.n]:
        im = cv2.imread(img_path)
        if im is None:
            continue
        h, w = im.shape[:2]
        if os.path.exists(lab_path):
            for row in open(lab_path).read().splitlines():
                p = row.split()
                if len(p) < 5:
                    continue
                c = int(float(p[0]))
                cx, cy, bw, bh = (float(v) for v in p[1:5])
                x1, y1, x2, y2 = int((cx - bw / 2) * w), int((cy - bh / 2) * h), int((cx + bw / 2) * w), int((cy + bh / 2) * h)
                col = COLORS[c % len(COLORS)]
                cv2.rectangle(im, (x1, y1), (x2, y2), col, max(2, w // 400))
                label = names[c] if c < len(names) else str(c)
                cv2.putText(im, label, (x1, max(15, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, max(0.5, w / 1400), col, 2)
        cv2.imwrite(os.path.join(args.out, os.path.basename(img_path)), im)
    print(f"Saved {min(args.n, len(pairs))} pictures with their boxes in {args.out}")


if __name__ == "__main__":
    main()
