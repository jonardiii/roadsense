"""Find the same picture twice in a training set (plates_v3, vehicles_v2, ...), and make a copy without them.

Downloaded sets often share pictures: two Roboflow projects built from the same photos, or one set copied inside
another. A picture that is in both the training part and the testing part makes the test look better than the
model is (it has already seen that picture), and the same picture many times in training only costs time.

   python dedupe.py data\\plates_v3                      (only a report: nothing is changed)
   python dedupe.py data\\plates_v3 --write data\\plates_v3_clean
   python dedupe.py data\\combined --against data\\plates_v3 data\\vehicles_v2
                                                         (a new folder: which of its pictures you already have)
   python dedupe.py data\\combined --against data\\plates_v3 --write data\\combined_new
                                                         (a copy of it with only the pictures that are new)

How a repeat is recognised: by a small fingerprint of the picture itself (its 9x8 brightness pattern, the same for
a copy, a re-saved JPEG or a resized one), so the same photo is found under any file name. The repeats the merge
scripts make on purpose (names ending in _r1, _r2, ...) are left alone.

With --write, the copy keeps one of each picture, and where a picture is in both parts it is kept in the testing
part and left out of training, so the test stays fair. The original folder is not changed.
"""
import argparse
import collections
import os
import re
import shutil
import sys

import cv2
import numpy as np

IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
REPEAT = re.compile(r"_r\d+$")


def splits(root):
    """(part, images folder, labels folder) for both layouts: images/train + labels/train, or train/images."""
    out = []
    for part in ("train", "val", "valid", "test"):
        for img, lab in ((os.path.join(root, "images", part), os.path.join(root, "labels", part)),
                         (os.path.join(root, part, "images"), os.path.join(root, part, "labels"))):
            if os.path.isdir(img):
                out.append(("train" if part == "train" else "val", img, lab, part))
    return out


def fingerprint(path):
    img = cv2.imread(path, cv2.IMREAD_REDUCED_GRAYSCALE_4)
    if img is None:
        return None
    small = cv2.resize(img, (9, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def read(root, parts):
    items = []
    total = sum(len(os.listdir(p[1])) for p in parts)
    done = 0
    print(f"Reading {total} pictures in {root}...")
    for part, img_dir, lab_dir, name in parts:
        for f in sorted(os.listdir(img_dir)):
            done += 1
            if done % 2000 == 0:
                print(f"  {done}/{total}", flush=True)
            if not f.lower().endswith(IMG):
                continue
            stem = os.path.splitext(f)[0]
            if REPEAT.search(stem):
                continue                              # a repeat the merge made on purpose: goes with its original
            fp = fingerprint(os.path.join(img_dir, f))
            if fp is not None:
                items.append((part, name, img_dir, lab_dir, f, fp))
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--write", metavar="OUT", help="make a copy without the repeats")
    ap.add_argument("--against", nargs="+", default=[], metavar="FOLDER",
                    help="training sets you already have: pictures of the dataset found in them are counted, and left "
                         "out of the --write copy")
    ap.add_argument("--near", type=int, default=2, help="how many of the 64 fingerprint bits may differ (0 = only "
                                                        "exact copies; 2 also finds re-saved and resized copies)")
    a = ap.parse_args()

    parts = splits(a.dataset)
    if not parts:
        sys.exit(f"No images/train or train/images folders in {a.dataset}.")
    items = read(a.dataset, parts)        # (part, folder name, images dir, labels dir, file name, fingerprint)
    known = {}                            # fingerprint band -> [(fingerprint, folder)] of the sets you already have
    for other in a.against:
        op = splits(other)
        if not op:
            sys.exit(f"--against: no images/train or train/images folders in {other}.")
        for it in read(other, op):
            for band in range(4):
                known.setdefault((band, (it[5] >> (16 * band)) & 0xFFFF), []).append((it[5], os.path.basename(other.rstrip("\\/"))))
    already = {}
    if known:
        for i, it in enumerate(items):
            for band in range(4):
                for fp, src in known.get((band, (it[5] >> (16 * band)) & 0xFFFF), ()):
                    if bin(fp ^ it[5]).count("1") <= a.near:
                        already[i] = src
                        break
                if i in already:
                    break

    # group the same fingerprints; near ones are found through 4 bands of 16 bits (two pictures within 2 bits share
    # at least two bands exactly)
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        a_, b_ = find(i), find(j)
        if a_ != b_:
            parent[b_] = a_

    for band in range(4):
        buckets = collections.defaultdict(list)
        for i, it in enumerate(items):
            buckets[(it[5] >> (16 * band)) & 0xFFFF].append(i)
        for ids in buckets.values():
            if len(ids) < 2 or len(ids) > 400:        # (a huge bucket is a plain picture pattern, not copies)
                continue
            for x in range(len(ids)):
                for y in range(x + 1, len(ids)):
                    i, j = ids[x], ids[y]
                    if bin(items[i][5] ^ items[j][5]).count("1") <= a.near:
                        join(i, j)
    groups = collections.defaultdict(list)
    for i in range(len(items)):
        groups[find(i)].append(i)
    dup = [g for g in groups.values() if len(g) > 1]

    in_train = sum(1 for it in items if it[0] == "train")
    in_val = len(items) - in_train
    leak = [g for g in dup if {items[i][0] for i in g} == {"train", "val"}]
    extra_train = sum(max(0, sum(1 for i in g if items[i][0] == "train") - (0 if g in leak else 1)) for g in dup)
    extra_val = sum(max(0, sum(1 for i in g if items[i][0] == "val") - 1) for g in dup)
    tags = collections.Counter()
    for g in dup:
        srcs = sorted({(re.match(r"([dv]\d+)_", items[i][4]) or re.match(r"()", "")).group(1) or "?" for i in g})
        tags[" + ".join(srcs)] += 1

    print(f"\n{len(items)} different file names checked ({in_train} training, {in_val} testing).")
    print(f"Pictures that appear more than once: {len(dup)} groups.")
    print(f"  in BOTH training and testing (makes the test look better than it is): {len(leak)}")
    print(f"  extra copies inside training that can go: {extra_train}")
    print(f"  extra copies inside testing that can go:  {extra_val}")
    if tags:
        print("Where the repeats come from (merged source folders, by their number in the file names):")
        for k, n in tags.most_common(12):
            print(f"   {k:20} {n} groups")
    if a.against:
        by = collections.Counter(already.values())
        print(f"\nAlready in the sets you have: {len(already)} of {len(items)} pictures"
              + (" (" + ", ".join(f"{n} in {src}" for src, n in by.most_common()) + ")" if by else "")
              + f"; new: {len(items) - len(already)}.")
    if not a.write:
        if dup:
            print(f"\nTo make a copy without them:  python dedupe.py {a.dataset} --write {a.dataset.rstrip(chr(92) + '/')}_clean")
        return

    # the copy: one of each picture; a picture in both parts stays in testing only
    drop = set(already)                       # pictures you already have elsewhere
    for g in dup:
        val = [i for i in g if items[i][0] == "val"]
        keep = val[0] if val else g[0]
        drop.update(i for i in g if i != keep)
        if keep in already:
            drop.update(g)
    dropped_names = {(items[i][2], os.path.splitext(items[i][4])[0]) for i in drop}
    copied = 0
    for part, img_dir, lab_dir, name in parts:
        oi = os.path.join(a.write, "images", "train" if part == "train" else "val")
        ol = os.path.join(a.write, "labels", "train" if part == "train" else "val")
        os.makedirs(oi, exist_ok=True)
        os.makedirs(ol, exist_ok=True)
        for f in os.listdir(img_dir):
            if not f.lower().endswith(IMG):
                continue
            stem = os.path.splitext(f)[0]
            base = REPEAT.sub("", stem)
            if (img_dir, stem) in dropped_names or (img_dir, base) in dropped_names:
                continue                              # (its _r copies go with it)
            lab = os.path.join(lab_dir, stem + ".txt")
            shutil.copy2(os.path.join(img_dir, f), os.path.join(oi, f))
            if os.path.isfile(lab):
                shutil.copy2(lab, os.path.join(ol, stem + ".txt"))
            copied += 1
    names = None
    yaml = os.path.join(a.dataset, "data.yaml")
    if os.path.isfile(yaml):
        names = [l for l in open(yaml, encoding="utf-8") if l.startswith(("nc:", "names:"))]
    with open(os.path.join(a.write, "data.yaml"), "w", encoding="utf-8") as fh:
        fh.write(f"path: {os.path.abspath(a.write).replace(os.sep, '/')}\ntrain: images/train\nval: images/val\n")
        fh.writelines(names or ["nc: 1\n", "names: ['plate']\n"])
    print(f"\nSaved {a.write}: {copied} pictures ({len(drop)} repeats or pictures you already had left out). "
          f"Train on {a.write}\\data.yaml.")


if __name__ == "__main__":
    main()
