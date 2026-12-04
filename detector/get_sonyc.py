"""Car horns recorded by real street microphones: SONYC-UST v2 (New York City), sorted into data\\sonyc\\horn and
data\\sonyc\\other for horn_train_head.py --extra.

SONYC-UST is 18,515 ten-second recordings from microphones mounted above New York streets, each tagged by three
volunteers (some also checked by the researchers) for 23 kinds of sound, car horn among them. Volunteers miss things
and disagree, so only clear cases are kept:
  horn:  at least two people heard a car horn (or the researchers' check says so)
  other: nobody heard a car horn, and at least two people listened
Clips where only one person heard a horn are left out.

The audio comes in 19 parts of about 720 MB (13.3 GB in all). You choose how many parts to fetch; each one is
downloaded (resuming if cut off), the chosen clips are taken out, and the part is deleted again to save space.

   python get_sonyc.py --parts 0 1 2 3          (about 2.9 GB to download, about 3,900 clips to sort)
   python get_sonyc.py --parts all
"""
import argparse
import csv
import os
import sys
import tarfile
import time
import urllib.request
from collections import defaultdict

BASE = "https://zenodo.org/records/3966543/files"


def get(url, dest, tries=12):
    """Download url to dest, continuing a cut-off download where it stopped."""
    for k in range(tries):
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "RoadSense/1.0 (capstone horn model)"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:          # the server would not continue: start again
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with open(dest, "ab" if have else "wb") as fh:
                    got, t0, shown = have, time.time(), 0
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                        got += len(chunk)
                        if time.time() - shown > 5:
                            shown = time.time()
                            rate = (got - have) / max(1e-3, shown - t0) / 1e6
                            print(f"    {got / 1e6:.0f} / {total / 1e6:.0f} MB  ({rate:.1f} MB/s)", end="\r", flush=True)
                print()
                return
        except Exception as e:  # noqa: BLE001 - a dropped connection: wait, then continue where it stopped
            if getattr(e, "code", None) == 416 and have:   # nothing left to fetch: it was already complete
                return
            if k == tries - 1:
                raise
            print(f"\n    connection problem ({e}); continuing in {5 * (k + 1)} s...")
            time.sleep(5 * (k + 1))


def choose(rows):
    """{audio file name: "horn" or "other"} from the annotation rows, clear cases only."""
    col = next((c for c in rows[0] if "car-horn" in c and c.endswith("presence")), None)
    if col is None:
        sys.exit("annotations.csv has no car-horn presence column: is it SONYC-UST v2?")
    # annotator_id: above 0 a volunteer, below 0 a researcher, 0 the researchers' agreed answer
    votes, truth = defaultdict(list), {}
    for r in rows:
        try:
            v, who = float((r.get(col) or "").strip()), int(float(r.get("annotator_id") or 1))
        except ValueError:
            continue
        if v not in (0.0, 1.0):
            continue
        if who == 0:
            truth[r["audio_filename"]] = v
        elif who > 0:
            votes[r["audio_filename"]].append(v)
    out = {}
    for name in set(votes) | set(truth):
        vs = votes.get(name, [])
        yes = sum(1 for v in vs if v == 1)
        if name in truth:                              # the researchers' agreed answer decides
            out[name] = "horn" if truth[name] == 1 else ("other" if yes == 0 else None)
        elif yes >= 2:
            out[name] = "horn"
        elif yes == 0 and len(vs) >= 2:
            out[name] = "other"
    return {k: v for k, v in out.items() if v}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", nargs="+", default=["0", "1", "2", "3"], help='part numbers 0-18, or "all"')
    ap.add_argument("--out", default=os.path.join("data", "sonyc"))
    ap.add_argument("--max-other", type=int, default=0, help="at most this many 'other' clips in all (0 = all)")
    ap.add_argument("--keep-parts", action="store_true", help="keep the downloaded parts (720 MB each)")
    ap.add_argument("--base", default=BASE, help=argparse.SUPPRESS)
    a = ap.parse_args()
    parts = list(range(19)) if a.parts == ["all"] else [int(p) for p in a.parts]
    os.makedirs(os.path.join(a.out, "horn"), exist_ok=True)
    os.makedirs(os.path.join(a.out, "other"), exist_ok=True)
    work = os.path.join(a.out, "_download")
    os.makedirs(work, exist_ok=True)

    ann = os.path.join(work, "annotations.csv")
    if not os.path.isfile(ann) or os.path.getsize(ann) < 1000:
        print("Getting the labels (annotations.csv, 15 MB)...")
        get(f"{a.base}/annotations.csv?download=1", ann)
    with open(ann, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    label = choose(rows)
    n_h = sum(1 for v in label.values() if v == "horn")
    print(f"Clear cases in the whole set: {n_h} with a car horn, {len(label) - n_h} without.")

    others = len(os.listdir(os.path.join(a.out, "other")))
    for p in parts:
        tgz = os.path.join(work, f"audio-{p}.tar.gz")
        done_mark = tgz + ".done"
        if os.path.exists(done_mark):
            print(f"Part {p}: already sorted.")
            continue
        print(f"Part {p}: downloading (about 720 MB)...")
        get(f"{a.base}/audio-{p}.tar.gz?download=1", tgz)
        print(f"Part {p}: taking out the clips...")
        h = o = 0
        try:
            with tarfile.open(tgz, "r:gz") as tar:
                for m in tar:
                    if not m.isfile() or not m.name.lower().endswith(".wav"):
                        continue
                    name = os.path.basename(m.name)
                    kind = label.get(name)
                    if kind is None or (kind == "other" and a.max_other and others >= a.max_other):
                        continue
                    data = tar.extractfile(m).read()
                    with open(os.path.join(a.out, kind, "sonyc_" + name), "wb") as fh:
                        fh.write(data)
                    if kind == "horn":
                        h += 1
                    else:
                        o += 1
                        others += 1
        except (tarfile.TarError, EOFError, OSError) as e:
            print(f"Part {p} is damaged ({e}). It is deleted; run the same command again to fetch it anew.")
            os.remove(tgz)
            continue
        open(done_mark, "w").close()
        if not a.keep_parts:
            os.remove(tgz)
        print(f"Part {p}: {h} horn and {o} other clips.")
    n_h = len(os.listdir(os.path.join(a.out, "horn")))
    n_o = len(os.listdir(os.path.join(a.out, "other")))
    print(f"\nIn {a.out}: {n_h} horn and {n_o} other clips (10 s each).")


if __name__ == "__main__":
    main()
