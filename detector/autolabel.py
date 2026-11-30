"""Draw the boxes on your own photos with the current model, so you only have to FIX the types.

   python autolabel.py --images data\\own_photos --out data\\own_labeled
   python autolabel.py --images data\\own_photos --out data\\own_labeled --model models\\vehicle.pt --conf 0.35

For every photo it writes a label file (one line per vehicle: type, x, y, width, height) in the folder layout
Roboflow and prepare_vehicles.py use. Then:
  1. Zip the output folder and upload it to Roboflow (Create project -> Object detection -> Upload; Roboflow
     reads the boxes). Open each image: correct a wrong type, delete a wrong box, add a missed vehicle.
     This is much faster than drawing every box.
  2. Export as "YOLOv8" format and unzip it into data\\own_final.
  3. Merge and train (see README, 'Pickups and multicabs').
The model's own mistakes are in the labels you start from, so check every photo; do not train on them unchecked.
"""
import argparse
import os
import random
import shutil
import sys

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp"}

# a word in the file name -> the type of the main vehicle in that photo (first match wins)
NAME_RULES = [("multicab", "multicab"), ("muticab", "multicab"), ("multi-cab", "multicab"),
              ("jeepney", "jeepney"), ("jeep", "jeepney"), ("tricycle", "tricycle"), ("trike", "tricycle"),
              ("motorcycle", "motorcycle"), ("motor", "motorcycle"), ("bus", "bus"), ("truck", "truck"),
              ("van", "van"), ("pickup", "car"), ("suv", "car"), ("sedan", "car"), ("car", "car")]


def class_from_name(filename, names):
    """The type named in the file name (tricycle5.jpg -> tricycle), as a class number, or None."""
    low = os.path.basename(filename).lower()
    for word, target in NAME_RULES:
        if word in low and target in names:
            return list(names).index(target)
    return None


def main_vehicle_fix(rows, class_id):
    """The photo is of one vehicle: the biggest box near the middle is it, whatever type the model guessed.
    Boxes on top of it (the same vehicle seen as another type, or its parts) are dropped; others are kept."""
    if not rows:
        return rows

    def score(r):
        _, x, y, w, h = r
        return w * h * (1.0 - min(1.0, ((x - 0.5) ** 2 + (y - 0.5) ** 2) ** 0.5))
    main = max(rows, key=score)
    _, mx, my, mw, mh = main
    out = [(class_id, mx, my, mw, mh)]
    for r in rows:
        if r is main:
            continue
        _, x, y, w, h = r
        inside = abs(x - mx) <= mw / 2 and abs(y - my) <= mh / 2
        ix = max(0.0, min(x + w / 2, mx + mw / 2) - max(x - w / 2, mx - mw / 2))
        iy = max(0.0, min(y + h / 2, my + mh / 2) - max(y - h / 2, my - mh / 2))
        iou = ix * iy / (w * h + mw * mh - ix * iy)
        if not inside and iou < 0.5:
            out.append(r)
    return out


def write_set(items, out, names):
    """items: [(image path, split, [(class id, x, y, w, h)])] -> YOLO folders and data.yaml under out."""
    for path, split, rows in items:
        for sub in ("images", "labels"):
            os.makedirs(os.path.join(out, split, sub), exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(path))
        shutil.copy2(path, os.path.join(out, split, "images", stem + ext))
        with open(os.path.join(out, split, "labels", stem + ".txt"), "w") as fh:
            fh.write("".join(f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}\n" for c, x, y, w, h in rows))
    with open(os.path.join(out, "data.yaml"), "w", encoding="utf-8") as fh:
        fh.write("train: train/images\nval: valid/images\n")
        fh.write(f"nc: {len(names)}\nnames: {list(names)}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", required=True, help="folder with your photos")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="models/vehicle.pt")
    ap.add_argument("--conf", type=float, default=0.35, help="lowest confidence to draw a box (lower: more boxes)")
    ap.add_argument("--use-names", action="store_true",
                    help="the file name says the type (tricycle5.jpg, multicab2.jpg): set the main vehicle to it")
    ap.add_argument("--valid-fraction", type=float, default=0.15, help="share kept for testing, not training")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    files = sorted(f for f in os.listdir(args.images) if os.path.splitext(f)[1].lower() in IMAGE_EXT)
    if not files:
        sys.exit(f"No photos (.jpg .png) found in {args.images}")
    from ultralytics import YOLO
    model = YOLO(args.model)
    names = [model.names[i] for i in sorted(model.names)]
    rng = random.Random(args.seed)
    held_out = set(rng.sample(files, int(len(files) * args.valid_fraction)))
    items, empty = [], 0
    for n, name in enumerate(files, 1):
        path = os.path.join(args.images, name)
        result = model.predict(path, conf=args.conf, verbose=False, agnostic_nms=True)[0]
        rows = [(int(c), *[float(v) for v in xywh]) for c, xywh in zip(result.boxes.cls.tolist(), result.boxes.xywhn.tolist())]
        if args.use_names:
            wanted = class_from_name(name, names)
            if wanted is not None:
                rows = main_vehicle_fix(rows, wanted)
        empty += not rows
        items.append((path, "valid" if name in held_out else "train", rows))
        if n % 25 == 0:
            print(f"  {n}/{len(files)} photos", flush=True)
    write_set(items, args.out, names)
    total = sum(len(r) for _, _, r in items)
    print(f"\nLabelled {len(items)} photos with {total} boxes ({empty} photos got none). Saved in {args.out}")
    print("Next: upload that folder to Roboflow, fix every wrong type or box, export as YOLOv8, and train.")


if __name__ == "__main__":
    main()
