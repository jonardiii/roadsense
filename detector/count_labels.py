"""How many pictures in each part of a dataset have boxes, have an empty label file, or have none at all.

   python count_labels.py data\\motorcycle2 data\\motorcycle2_filled
"""
import os
import sys

IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
for root in sys.argv[1:]:
    print(root)
    if os.path.isfile(os.path.join(root, "data.yaml")):
        names = [l.strip() for l in open(os.path.join(root, "data.yaml"), encoding="utf-8") if l.strip().startswith("names")]
        print("   ", names[0] if names else "(no names line in data.yaml)")
    for dirpath, dirs, files in os.walk(root):
        imgs = [f for f in files if f.lower().endswith(IMG)]
        if not imgs:
            continue
        lab_dir = dirpath.replace(os.sep + "images", os.sep + "labels")
        boxed = empty = missing = 0
        for f in imgs:
            p = os.path.join(lab_dir, os.path.splitext(f)[0] + ".txt")
            if not os.path.isfile(p):
                missing += 1
            elif open(p).read().strip():
                boxed += 1
            else:
                empty += 1
        print(f"   {os.path.relpath(dirpath, root):22} {len(imgs):6} pictures: {boxed:6} with boxes, {empty:6} empty, {missing:6} no label file")
