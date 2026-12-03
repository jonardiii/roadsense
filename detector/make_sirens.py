"""Collect the siren clips from sireNNet and the Emergency (siren/road noise) dataset into one
folder that horn_train_head.py can use with --extra, so the model learns that a siren is not a horn.

Usage (from the detector folder):
  python make_sirens.py --src data\\sireNNet --src data\\Emergency --out data\\sirens

Only clips inside siren folders are taken (ambulance, police, firetruck, siren, emergency...).
Folders named traffic / road / noise are skipped, because those clips can contain horns.
"""
import argparse
import random
import shutil
from pathlib import Path

SKIP = ("traffic", "road", "noise", "horn", "honk", "other")
SIREN = ("siren", "ambulance", "police", "fire", "emergency")
AUDIO = (".wav", ".flac", ".ogg")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", action="append", required=True, help="a dataset folder (repeat for each)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-per-src", type=int, default=800)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    dest = Path(a.out) / "siren"          # any folder name except "horn" counts as not-horn
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    for src in a.src:
        root = Path(src)
        if not root.is_dir():
            raise SystemExit(f"Folder not found: {root}")
        picked, skipped, other_ext = [], {}, 0
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            folders = [p.lower() for p in f.relative_to(root).parts[:-1]]
            if f.suffix.lower() not in AUDIO:
                if f.suffix.lower() in (".mp3", ".m4a"):
                    other_ext += 1
                continue
            if any(s in p for p in folders for s in SKIP):
                key = next(p for p in folders if any(s in p for s in SKIP))
                skipped[key] = skipped.get(key, 0) + 1
                continue
            if any(s in p for p in folders for s in SIREN):
                picked.append(f)
        random.Random(a.seed).shuffle(picked)
        picked = picked[: a.max_per_src]
        tag = root.name.replace(" ", "_")
        for i, f in enumerate(picked):
            shutil.copy2(f, dest / f"{tag}_{f.parent.name}_{i:04d}{f.suffix.lower()}")
        total += len(picked)
        print(f"{root.name}: took {len(picked)} siren clips")
        for k, n in skipped.items():
            print(f"   skipped {n} clips in '{k}' (may contain horns)")
        if other_ext:
            print(f"   skipped {other_ext} .mp3/.m4a files (convert to .wav if you need them)")
        if not picked:
            print("   no siren folders found here; send me the output of:  Get-ChildItem -Directory -Recurse " + str(root))
    print(f"\n{total} clips -> {dest}")


if __name__ == "__main__":
    main()
