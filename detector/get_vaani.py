"""Horns from Indian streets: the Vaani Noise Event Dataset, cut into data\\vaani\\horn and data\\vaani\\other for
horn_train_head.py --extra.

Vaani is people across India recording themselves, with the sounds around them marked: every horn, engine, motorbike,
siren and so on has its start and end time. Only recordings whose times were checked by a person
("verified_timestamps") are used:
  horn:  each marked horn, cut out with half a second around it (1 to 6 s long)
  other: 4 seconds of each checked recording that has no horn marked and no traffic sound marked at all
         (with --vehicle-other, also the marked engines, motorbikes, traffic... but on Indian roads those often have
         horns in the background that nobody marked, so they are left out by default)
Recordings where a horn is mentioned but not timed are left out.

The dataset is 182 files of about 100 MB (17.7 GB in all). Each file is downloaded (continuing if cut off), the clips
are taken out, and the file is deleted again. Stopped? Run the same command again: finished files are skipped.

Before the first run (once):
  1. Log in at huggingface.co, open the Vaani-Noise-Event-Dataset page and agree to its conditions.
  2. Make a token: Settings -> Access Tokens -> Create new token -> "Read".
  3. pip install pyarrow soundfile
Then, in the same PowerShell window (do not paste the token anywhere else):
  $env:HF_TOKEN = "hf_...your token..."
  python get_vaani.py --files 0-19              (the first 20 files, about 2 GB, to see how many horns it gives)
  python get_vaani.py --files all
"""
import argparse
import io
import os
import sys
import time
import urllib.request

BASE = "https://huggingface.co/datasets/ARTPARK-IISc/Vaani-Noise-Event-Dataset/resolve/main/data"
N_FILES = 182
HORN_WORDS = ("horn", "honk")
TOKEN = os.environ.get("HF_TOKEN", "").strip()


def get(url, dest, tries=12):
    """Download url to dest, continuing a cut-off download where it stopped."""
    for k in range(tries):
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "RoadSense/1.0 (capstone horn model)",
                                                   "Authorization": "Bearer " + TOKEN})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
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
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code == 416 and have:
                return
            if code in (401, 403):
                sys.exit("Hugging Face refused the download (not allowed). Check that you are logged in, that you "
                         "clicked 'agree' on the dataset page with the same account, and that $env:HF_TOKEN is set "
                         "in this PowerShell window.")
            if k == tries - 1:
                raise
            wait = min(300, 30 * (k + 1)) if code == 429 else 5 * (k + 1)
            print(f"\n    connection problem ({e}); continuing in {wait} s...")
            time.sleep(wait)


def parse_files(spec):
    if spec == ["all"]:
        return list(range(N_FILES))
    out = []
    for s in spec:
        a, _, b = s.partition("-")
        out += list(range(int(a), int(b) + 1)) if b else [int(a)]
    return [i for i in out if 0 <= i < N_FILES]


def is_horn(tag):
    t = (tag or "").lower()
    return any(w in t for w in HORN_WORDS)


def cut(audio, sr, start, end, pad=0.5, shortest=1.0, longest=6.0):
    a = max(0.0, start - pad)
    b = min(len(audio) / sr, end + pad)
    if b - a < shortest:                       # too short: widen evenly
        extra = (shortest - (b - a)) / 2
        a, b = max(0.0, a - extra), min(len(audio) / sr, b + extra)
    b = min(b, a + longest)
    piece = audio[int(a * sr): int(b * sr)]
    return piece if len(piece) >= int(0.5 * sr) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="+", default=["0-19"], help='file numbers 0-181, ranges like 0-19, or "all"')
    ap.add_argument("--out", default=os.path.join("data", "vaani"))
    ap.add_argument("--max-other", type=int, default=6000, help="at most this many 'other' clips in all (0 = no limit)")
    ap.add_argument("--plain-every", type=int, default=1,
                    help="take 4 s of every Nth checked recording with no horn and no traffic sound (0 = never)")
    ap.add_argument("--vehicle-other", action="store_true",
                    help="also use marked traffic sounds that are not horns as 'other' (they may hide unmarked horns)")
    ap.add_argument("--keep-files", action="store_true", help="keep the downloaded files (about 100 MB each)")
    ap.add_argument("--base", default=BASE, help=argparse.SUPPRESS)
    a = ap.parse_args()
    try:
        import numpy as np
        import pyarrow.parquet as pq
        import soundfile as sf
    except ImportError as e:
        sys.exit(f"Missing package ({e.name}). Run:  pip install pyarrow soundfile")
    if not TOKEN and not os.path.isdir(a.base):
        sys.exit("No Hugging Face token. In this PowerShell window run:  $env:HF_TOKEN = \"hf_...your token...\"  "
                 "(see the top of this file).")

    hdir, odir = os.path.join(a.out, "horn"), os.path.join(a.out, "other")
    work = os.path.join(a.out, "_download")
    for d in (hdir, odir, work):
        os.makedirs(d, exist_ok=True)
    others = len(os.listdir(odir))
    bad_audio = 0
    for i in parse_files(a.files):
        name = f"train-{i:05d}-of-{N_FILES:05d}.parquet"
        path = os.path.join(work, name)
        mark = path + ".done"
        if os.path.exists(mark):
            if os.path.exists(path) and not a.keep_files:
                try:
                    os.remove(path)                     # (left behind by an earlier run)
                except OSError:
                    pass
            print(f"File {i}: already sorted.")
            continue
        if os.path.isdir(a.base):                       # (a local copy, for testing)
            path = os.path.join(a.base, name)
        else:
            print(f"File {i} of {N_FILES - 1}: downloading...")
            get(f"{a.base}/{name}", path)
        h = o = 0
        fh = None
        try:
            fh = open(path, "rb")                       # closed below, so Windows lets the file be deleted
            pf = pq.ParquetFile(fh)
            cols = [c for c in ("audio", "annotationQuality", "NoiseSubCategoryTimeStamp", "NoiseCategory",
                                "transcript") if c in pf.schema_arrow.names]
            row = 0
            for batch in pf.iter_batches(batch_size=64, columns=cols):
                for rec in batch.to_pylist():
                    row += 1
                    q = str(rec.get("annotationQuality") or "").lower()
                    if "verified" not in q or "unverified" in q:
                        continue
                    events = rec.get("NoiseSubCategoryTimeStamp") or []
                    horns = [e for e in events if is_horn(e.get("tag"))]
                    if not horns and "horn" in str(rec.get("transcript") or "").lower():
                        continue                        # a horn is mentioned but not timed: not sure where it is
                    want_other = not a.max_other or others < a.max_other
                    traffic = [e for e in events if "vehicle" in str(e.get("category") or "").lower()]
                    vehicle = [e for e in traffic if not is_horn(e.get("tag"))] if a.vehicle_other else []
                    plain = (not horns and not traffic and "horn" not in str(rec.get("transcript") or "").lower()
                             and a.plain_every and row % a.plain_every == 0)
                    if not horns and not (want_other and (vehicle or plain)):
                        continue
                    au = rec.get("audio") or {}
                    data = au.get("bytes") if isinstance(au, dict) else None
                    if not data:
                        continue
                    try:
                        wav, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=False)
                    except Exception:  # noqa: BLE001
                        bad_audio += 1
                        continue
                    if wav.ndim > 1:
                        wav = wav.mean(axis=1)
                    stem = f"vaani_{i:03d}_{row:05d}"
                    for k, e in enumerate(horns):
                        try:
                            piece = cut(wav, sr, float(e["start"]), float(e["end"]))
                        except (TypeError, ValueError, KeyError):
                            continue
                        if piece is not None:
                            sf.write(os.path.join(hdir, f"{stem}_{k}.wav"), piece, sr, subtype="PCM_16")
                            h += 1
                    if horns:
                        continue
                    for k, e in enumerate(vehicle):
                        if a.max_other and others >= a.max_other:
                            break
                        try:
                            piece = cut(wav, sr, float(e["start"]), float(e["end"]), longest=4.0)
                        except (TypeError, ValueError, KeyError):
                            continue
                        if piece is not None:
                            sf.write(os.path.join(odir, f"{stem}_v{k}.wav"), piece, sr, subtype="PCM_16")
                            o += 1
                            others += 1
                    if plain and not vehicle and (not a.max_other or others < a.max_other):
                        piece = wav[: int(4 * sr)]
                        if len(piece) >= sr:
                            sf.write(os.path.join(odir, f"{stem}_p.wav"), piece, sr, subtype="PCM_16")
                            o += 1
                            others += 1
        except Exception as e:  # noqa: BLE001 - a damaged download: fetch it again next time
            if fh:
                fh.close()
            print(f"File {i} could not be read ({e}). It is deleted; run the same command again to fetch it anew.")
            if not os.path.isdir(a.base) and os.path.exists(path):
                os.remove(path)
            continue
        fh.close()
        open(mark, "w").close()
        if not a.keep_files and not os.path.isdir(a.base):
            os.remove(path)
        print(f"File {i}: {h} horn and {o} other clips.")
    if bad_audio:
        print(f"{bad_audio} recordings could not be decoded (pip install --upgrade soundfile may help).")
    print(f"\nIn {a.out}: {len(os.listdir(hdir))} horn and {len(os.listdir(odir))} other clips.")


if __name__ == "__main__":
    main()
