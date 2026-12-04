"""Add the vehicles a dataset left unlabelled, so it can train the vehicle model without harm.

Some Roboflow sets label only riders or motorcycles (a helmet set, a "motorcyclist" set), while the
same photos show cars, buses, jeepneys and tricycles with no box. Trained as they are, they would teach
the vehicle model that those vehicles are background. This keeps every box the set already has, as
"motorcycle", and adds a box for every other vehicle the current model finds, with its type.

   python fill_vehicles.py --input data\\mapua_riders --out data\\mapua_filled
   python fill_vehicles.py --input data\\motorcycle --out data\\motorcycle_filled --conf 0.5

Then merge the output with prepare_vehicles.py as usual. The added boxes are the current model's
guesses: open a few output images in Roboflow (or with --preview) before training on them.
"""
import argparse
import os
import shutil
import sys

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp"}
SPLITS = ("train", "valid", "val", "test")


def iou(a, b):
    ax1, ay1, ax2, ay2 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2
    bx1, by1, bx2, by2 = b[0] - b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
    w, h = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = w * h
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def inside(a, b):
    """The centre of box a (cx, cy, w, h) lies inside box b."""
    return abs(a[0] - b[0]) <= b[2] / 2 and abs(a[1] - b[1]) <= b[3] / 2


def read_boxes(path):
    boxes = []
    if os.path.exists(path):
        for row in open(path).read().splitlines():
            p = row.split()
            if len(p) == 5:                                  # class x y w h (boxes only)
                boxes.append([float(v) for v in p[1:]])
            elif len(p) > 5 and len(p) % 2 == 1:             # a polygon: use its outer box
                xs, ys = [float(v) for v in p[1::2]], [float(v) for v in p[2::2]]
                x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
                boxes.append([(x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1])
    return boxes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="a Roboflow YOLO export (has data.yaml and train/valid folders)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="models/vehicle.pt", help="your current vehicle model")
    ap.add_argument("--conf", type=float, default=0.5, help="lowest confidence for an added box")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--add-motorcycles", action="store_true",
                    help="also box the motorcycles the set left unlabelled (a helmet set boxes only some riders; the "
                         "others would be learnt as background)")
    ap.add_argument("--device", default="0")
    args = ap.parse_args()

    from ultralytics import YOLO
    model = YOLO(args.model)
    names = [model.names[i] for i in sorted(model.names)]
    if "motorcycle" not in names:
        sys.exit(f"{args.model} has no 'motorcycle' class: {names}")
    moto = names.index("motorcycle")

    added = kept = images = 0
    for split in SPLITS:
        img_dir = os.path.join(args.input, split, "images")
        lab_dir = os.path.join(args.input, split, "labels")
        if not os.path.isdir(img_dir):
            continue
        out_split = "valid" if split in ("val", "valid") else split
        out_img = os.path.join(args.out, out_split, "images")
        out_lab = os.path.join(args.out, out_split, "labels")
        os.makedirs(out_img, exist_ok=True)
        os.makedirs(out_lab, exist_ok=True)
        files = sorted(f for f in os.listdir(img_dir) if os.path.splitext(f)[1].lower() in IMAGE_EXT)
        print(f"{split}: {len(files)} images")
        for k in range(0, len(files), 16):
            batch = files[k:k + 16]
            results = model.predict([os.path.join(img_dir, f) for f in batch], imgsz=args.imgsz, conf=args.conf,
                                    device=args.device, verbose=False)
            for f, res in zip(batch, results):
                stem = os.path.splitext(f)[0]
                riders = read_boxes(os.path.join(lab_dir, stem + ".txt"))
                rows = [[moto] + b for b in riders]           # every box the set had: a motorcycle
                kept += len(riders)
                if res.boxes is not None and len(res.boxes):
                    for c, b in zip(res.boxes.cls.tolist(), res.boxes.xywhn.tolist()):
                        c = int(c)
                        if c == moto and not args.add_motorcycles:   # motorcycles are the set's own boxes
                            continue
                        if any(iou(b, r) > 0.3 for r in riders):   # the same rider seen as another type
                            continue
                        if c == moto and any(inside(r, b) or inside(b, r) for r in riders):
                            continue                          # a rider the set already boxed (its box a part of this)
                        rows.append([c] + b)
                        added += 1
                shutil.copy2(os.path.join(img_dir, f), os.path.join(out_img, f))
                with open(os.path.join(out_lab, stem + ".txt"), "w") as fh:
                    fh.write("".join(f"{int(r[0])} {r[1]:.6f} {r[2]:.6f} {r[3]:.6f} {r[4]:.6f}\n" for r in rows))
                images += 1
            print(f"  {min(k + 16, len(files))}/{len(files)}", end="\r")
        print()
    if not images:
        sys.exit(f"No train/valid/test images folders found in {args.input}.")
    with open(os.path.join(args.out, "data.yaml"), "w") as fh:
        fh.write("train: train/images\nval: valid/images\n")
        if os.path.isdir(os.path.join(args.out, "test")):
            fh.write("test: test/images\n")
        fh.write(f"nc: {len(names)}\nnames: {names}\n")
    print(f"Done: {images} images, {kept} boxes kept as motorcycle, {added} vehicles added"
          f"{' (unlabelled motorcycles included)' if args.add_motorcycles else ''}. Saved in {args.out}")


if __name__ == "__main__":
    main()
