"""Box the vehicles a merged training set left unlabelled (vehicles_v4 and later), so the model is no longer punished
for finding them.

Many of the sets merged into the vehicle data were made for something else (motorcycles, helmets, jeepneys, plates):
the cars, tricycles and motorcycles in the background of their photos have no box. Each one teaches the model "this is
not a vehicle", which is why it is unsure about cars. This keeps every box the set has and adds a box for each vehicle
the current model finds with no box near it.

   python fill_missing.py --data data\\vehicles_v4_raw --out data\\vehicles_v4 --model models\\vehicle_v3.pt

Only the training pictures are filled. The testing pictures are kept exactly as they were, so the old and the new
model are judged by the same test (pass --fill-val to fill those too). The pictures are hard links, not copies: on
the same drive the new folder takes almost no extra space.

Look at the preview pictures (green: the set's own boxes, orange: added) before training.
"""
import argparse
import ast
import collections
import os
import re
import shutil
import sys

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
REPEAT = re.compile(r"_r\d+$")


def overlap(a, b):
    """(IoU, share of the smaller box covered) of two boxes given as (cx, cy, w, h)."""
    ax1, ay1, ax2, ay2 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2
    bx1, by1, bx2, by2 = b[0] - b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
    inter = max(0.0, min(ax2, bx2) - max(ax1, bx1)) * max(0.0, min(ay2, by2) - max(ay1, by1))
    area_a, area_b = a[2] * a[3], b[2] * b[3]
    union = area_a + area_b - inter
    return (inter / union if union > 0 else 0.0), (inter / min(area_a, area_b) if min(area_a, area_b) > 0 else 0.0)


def read_rows(path):
    rows = []
    if os.path.exists(path):
        for line in open(path).read().splitlines():
            p = line.split()
            if len(p) == 5:
                rows.append([int(float(p[0]))] + [float(v) for v in p[1:]])
    return rows


def link(src, dst):
    if os.path.exists(dst):
        return
    try:
        os.link(src, dst)                       # same drive: no extra space
    except OSError:
        shutil.copy2(src, dst)


def names_of(yaml_path):
    for line in open(yaml_path, encoding="utf-8"):
        if line.startswith("names:"):
            return list(ast.literal_eval(line.split(":", 1)[1].strip()))
    sys.exit(f"No 'names:' line in {yaml_path}.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="a merged set from prepare_vehicles.py (images/train, images/val)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=os.path.join("models", "vehicle_v3.pt"))
    ap.add_argument("--conf", type=float, default=0.5, help="lowest confidence for an added box")
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--device", default="0")
    ap.add_argument("--fill-val", action="store_true", help="also fill the testing pictures (not recommended)")
    ap.add_argument("--preview", type=int, default=40, help="save this many pictures with added boxes drawn")
    ap.add_argument("--preview-dir", default="preview_fill")
    a = ap.parse_args()

    names = names_of(os.path.join(a.data, "data.yaml"))
    from ultralytics import YOLO
    model = YOLO(a.model)
    mnames = [model.names[i] for i in sorted(model.names)]
    if mnames != names:
        sys.exit(f"The model's classes {mnames} differ from the set's {names}: use the model trained on this kind of set.")

    missing = collections.Counter()              # per split: pictures listed in the folder that cannot be opened
    missing_from = collections.Counter()
    unreadable = []
    added = collections.Counter()                # per class
    by_source = collections.Counter()            # per merged source folder (v0_, v1_ ...)
    pictures_changed = 0
    previews = 0
    if a.preview:
        os.makedirs(a.preview_dir, exist_ok=True)
    for split in ("train", "val"):
        img_dir, lab_dir = os.path.join(a.data, "images", split), os.path.join(a.data, "labels", split)
        if not os.path.isdir(img_dir):
            continue
        out_img, out_lab = os.path.join(a.out, "images", split), os.path.join(a.out, "labels", split)
        os.makedirs(out_img, exist_ok=True)
        os.makedirs(out_lab, exist_ok=True)
        files = sorted(f for f in os.listdir(img_dir) if os.path.splitext(f)[1].lower() in IMAGE_EXT)
        # a name in the folder whose picture cannot be opened (a shortcut to a folder that was deleted, a file
        # cut short): left out, counted, and named, so the set is never trained with pictures it does not have
        gone = [f for f in files if not os.path.isfile(os.path.join(img_dir, f))]
        if gone:
            missing[split] += len(gone)
            for f in gone:
                missing_from[f.rsplit("_", 1)[0][:20]] += 1
            files = [f for f in files if f not in set(gone)]
            print(f"{split}: {len(gone)} pictures are listed but cannot be opened (left out), "
                  f"for example {gone[0]}")
        fill = split == "train" or a.fill_val
        if not fill:
            for f in files:
                stem = os.path.splitext(f)[0]
                link(os.path.join(img_dir, f), os.path.join(out_img, f))
                if os.path.exists(os.path.join(lab_dir, stem + ".txt")):
                    shutil.copy2(os.path.join(lab_dir, stem + ".txt"), os.path.join(out_lab, stem + ".txt"))
            print(f"{split}: {len(files)} pictures kept as they are")
            continue
        groups = collections.OrderedDict()       # one photo and the repeats the merge made of it
        for f in files:
            groups.setdefault(REPEAT.sub("", os.path.splitext(f)[0]), []).append(f)
        bases = list(groups)
        print(f"{split}: {len(files)} pictures ({len(bases)} different photos) to check")
        for k in range(0, len(bases), a.batch):
            chunk = bases[k:k + a.batch]
            first = [groups[b][0] for b in chunk]
            try:
                results = model.predict([os.path.join(img_dir, f) for f in first], imgsz=a.imgsz, conf=a.conf,
                                        device=a.device, verbose=False)
            except Exception:  # noqa: BLE001 - one bad picture: look at them one by one and leave that one out
                results = []
                for f in first:
                    try:
                        results += model.predict(os.path.join(img_dir, f), imgsz=a.imgsz, conf=a.conf,
                                                 device=a.device, verbose=False)
                    except Exception as exc:  # noqa: BLE001
                        unreadable.append(f)
                        print(f"\n  left out {f}: {exc}")
                        results.append(None)
            for base, f0, res in zip(chunk, first, results):
                if res is None:
                    continue
                own = read_rows(os.path.join(lab_dir, os.path.splitext(f0)[0] + ".txt"))
                extra = []
                if res.boxes is not None and len(res.boxes):
                    for c, b in zip(res.boxes.cls.tolist(), res.boxes.xywhn.tolist()):
                        near = [overlap(b, r[1:]) for r in own + extra]
                        if any(iou > 0.3 or cover > 0.7 for iou, cover in near):
                            continue                  # already boxed (perhaps as another type, or a part of it)
                        extra.append([int(c)] + list(b))
                if extra:
                    pictures_changed += 1
                    for r in extra:
                        added[names[r[0]]] += 1
                        by_source[base.split("_", 1)[0]] += 1
                for f in groups[base]:
                    stem = os.path.splitext(f)[0]
                    rows = read_rows(os.path.join(lab_dir, stem + ".txt")) + extra
                    link(os.path.join(img_dir, f), os.path.join(out_img, f))
                    with open(os.path.join(out_lab, stem + ".txt"), "w") as fh:
                        fh.write("".join(f"{r[0]} {r[1]:.6f} {r[2]:.6f} {r[3]:.6f} {r[4]:.6f}\n" for r in rows))
                if extra and previews < a.preview:
                    previews += 1
                    try:
                        import cv2
                        img = cv2.imread(os.path.join(img_dir, f0))
                        h, w = img.shape[:2]
                        for rows_, colour in ((own, (0, 200, 0)), (extra, (0, 140, 255))):
                            for r in rows_:
                                x1, y1 = int((r[1] - r[3] / 2) * w), int((r[2] - r[4] / 2) * h)
                                x2, y2 = int((r[1] + r[3] / 2) * w), int((r[2] + r[4] / 2) * h)
                                cv2.rectangle(img, (x1, y1), (x2, y2), colour, 2)
                                cv2.putText(img, names[r[0]], (x1, max(12, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                                            colour, 1, cv2.LINE_AA)
                        cv2.imwrite(os.path.join(a.preview_dir, f"{previews:02d}_{f0}"), img)
                    except Exception:  # noqa: BLE001 - a preview is only a help
                        pass
            print(f"  {min(k + a.batch, len(bases))}/{len(bases)}", end="\r", flush=True)
        print()
    with open(os.path.join(a.out, "data.yaml"), "w", encoding="utf-8") as fh:
        fh.write(f"path: {os.path.abspath(a.out).replace(os.sep, '/')}\ntrain: images/train\nval: images/val\n")
        fh.write(f"nc: {len(names)}\nnames: {names}\n")
    print(f"\nSaved {a.out}. Boxes added on {pictures_changed} photos: "
          + (", ".join(f"{c} {n}" for c, n in added.most_common()) or "none"))
    if missing or unreadable:
        print(f"Left out: {missing['train']} training and {missing['val']} testing pictures that could not be found, "
              f"and {len(unreadable)} that could not be read.")
        if missing_from:
            print("  missing, by the start of their names:", ", ".join(f"{k} {n}" for k, n in missing_from.most_common(6)))
        total = sum(missing.values()) + len(unreadable)
        if total > 500:
            print("  That is many: the merged set may point at a folder that was deleted. Check before training.")
    if by_source:
        print("Added boxes per merged source (the number in the file names):",
              ", ".join(f"{s} {n}" for s, n in by_source.most_common(12)))
    if previews:
        print(f"Look at the {previews} pictures in {a.preview_dir} (green: the set's boxes, orange: added) before "
              f"training on {a.out}\\data.yaml.")


if __name__ == "__main__":
    main()
