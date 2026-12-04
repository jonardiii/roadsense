"""Which of the folders in data\\ went into each merged training set (plates, plates_v2, vehicles_v2, ...).

   python which_sources.py

The merge scripts name every image after the number of the folder it came from (d0_..., v1_...); this finds that
folder again by the images' own names, and lists the folders that were not used by any merged set.
"""
import collections
import os
import re

D = "data"
IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
TAG = re.compile(r"^([dv]\d+)_(.+?)(?:_r\d+)?$")


def images(folder):
    for root, _, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(IMG):
                yield os.path.splitext(f)[0]


folders = sorted(n for n in os.listdir(D) if os.path.isdir(os.path.join(D, n)))
merged, plain = {}, {}
for n in folders:
    stems = list(images(os.path.join(D, n)))
    tags = collections.defaultdict(set)
    for s in stems:
        m = TAG.match(s)
        if m:
            tags[m.group(1)].add(m.group(2))
    if tags and sum(len(v) for v in tags.values()) > 0.5 * len(set(stems)):
        merged[n] = tags
    elif stems:
        plain[n] = set(stems)

used = set()
for n, tags in merged.items():
    print(f"\n{n}:")
    for tag in sorted(tags, key=lambda t: int(t[1:])):
        sample = tags[tag]
        best = []
        for src, stems in list(plain.items()) + [(m, {s for t in merged[m].values() for s in t} |
                                                     {f"{t}_{s}" for t, ss in merged[m].items() for s in ss})
                                                  for m in merged if m != n]:
            hit = len(sample & stems)
            if hit:
                best.append((hit, src))
        best.sort(reverse=True)
        if best:
            src = best[0][1]
            used.add(src)
            print(f"   {tag}: {len(sample):6d} images  <-  {src}" +
                  (f"   (also matches {', '.join(s for _, s in best[1:3])})" if len(best) > 1 else ""))
        else:
            print(f"   {tag}: {len(sample):6d} images  <-  (folder not found in data)")

print("\nNot in any merged training set:")
for n in plain:
    if n not in used:
        print(f"   {n}  ({len(plain[n])} images)")
