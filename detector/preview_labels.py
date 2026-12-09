"""Draw the boxes of a vehicle set on its pictures, to check them by eye before training (no model needed).

   python preview_labels.py --data data\\vehicles_v4 --before data\\vehicles_v4_raw --out preview_fill

Green: boxes the set already had. Orange: boxes fill_missing.py added (in --data but not in --before).
Every box carries its vehicle type, written large enough to read on big photos too. Only pictures with an added box
are drawn (or any pictures, without --before), at most --n of them.
"""
import argparse
import ast
import os
import random
import sys

import cv2

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
GREEN, ORANGE = (0, 200, 0), (0, 140, 255)


def names_of(yaml_path):
    for line in open(yaml_path, encoding="utf-8"):
        if line.startswith("names:"):
            return list(ast.literal_eval(line.split(":", 1)[1].strip()))
    sys.exit(f"No 'names:' line in {yaml_path}.")


def rows_of(path):
    rows = []
    if os.path.exists(path):
        for line in open(path).read().splitlines():
            p = line.split()
            if len(p) == 5:
                rows.append((int(float(p[0])), *(round(float(v), 4) for v in p[1:])))
    return rows


def draw(img, rows, names, colour):
    h, w = img.shape[:2]
    thick = max(2, round(w / 500))
    scale = max(0.6, w / 1400)
    for c, cx, cy, bw, bh in rows:
        x1, y1 = int((cx - bw / 2) * w), int((cy - bh / 2) * h)
        x2, y2 = int((cx + bw / 2) * w), int((cy + bh / 2) * h)
        cv2.rectangle(img, (x1, y1), (x2, y2), colour, thick)
        label = names[c] if 0 <= c < len(names) else f"class {c}"
        (tw, th), base = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        ty = y1 - 4 if y1 - th - 8 > 0 else y1 + th + 8          # above the box, or inside it at the top edge
        cv2.rectangle(img, (x1, ty - th - 4), (x1 + tw + 8, ty + base), colour, -1)
        cv2.putText(img, label, (x1 + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick, cv2.LINE_AA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="the set to look at (images/, labels/, data.yaml)")
    ap.add_argument("--before", default="", help="the same set before fill_missing.py: its boxes are drawn green")
    ap.add_argument("--split", default="train")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--out", default="preview_fill")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    names = names_of(os.path.join(a.data, "data.yaml"))
    img_dir, lab_dir = os.path.join(a.data, "images", a.split), os.path.join(a.data, "labels", a.split)
    files = sorted(f for f in os.listdir(img_dir) if os.path.splitext(f)[1].lower() in IMAGE_EXT)
    random.Random(a.seed).shuffle(files)
    os.makedirs(a.out, exist_ok=True)
    done = 0
    for f in files:
        stem = os.path.splitext(f)[0]
        now = rows_of(os.path.join(lab_dir, stem + ".txt"))
        if a.before:
            old = rows_of(os.path.join(a.before, "labels", a.split, stem + ".txt"))
            added = [r for r in now if r not in old]
            if not added:
                continue
        else:
            old, added = now, []
        img = cv2.imread(os.path.join(img_dir, f))
        if img is None:
            continue
        draw(img, old, names, GREEN)
        draw(img, added, names, ORANGE)
        done += 1
        cv2.imwrite(os.path.join(a.out, f"{done:02d}_{f}"), img)
        if done >= a.n:
            break
    print(f"Saved {done} pictures in {a.out} (green: the set's own boxes, orange: added).")


if __name__ == "__main__":
    main()
