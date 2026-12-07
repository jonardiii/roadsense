"""Cut AudioSet-Strong (downloaded with "hf download") into data\\astrong\\horn and data\\astrong\\other for
horn_train_head.py --extra.

AudioSet-Strong is 93,600 ten-second clips from YouTube in which people marked the start and end of every sound they
heard. Because every sound was marked, a clip with no horn marked has no horn: that makes the "other" clips
trustworthy.
  horn:  each "Vehicle horn, car horn, honking" or "Air horn, truck horn", cut with half a second around it (1-6 s)
  other: from clips with no horn of any kind -
           road sounds that are not horns (engines, cars passing, motorcycles, traffic, sirens, speech near
           vehicles...), cut around that sound (1-4 s), and
           a share of everyday clips without any vehicle (4 s), so the model also hears ordinary sounds
  left out: clips with train horns, foghorns, car alarms or "toot" (too close to a horn to call either way)

Usage (after the download has finished, or while it runs: finished files are sorted, the rest wait for next time):
  python sort_audioset_strong.py --src data\\audioset_strong_raw
  python sort_audioset_strong.py --src data\\audioset_strong_raw --delete-parquet     (frees the 121 GB as it goes)
Run it again later: files already sorted are skipped.
"""
import argparse
import glob
import io
import os
import sys
import zlib

HORN = ("vehicle horn", "car horn", "honking", "air horn", "truck horn")
UNSURE = ("train horn", "foghorn", "car alarm", "toot", "horn")      # any other horn-like sound: left out
ROAD = ("vehicle", "car", "motorcycle", "engine", "traffic", "truck", "bus", "siren", "tire", "skid", "idling",
        "accelerating", "motor", "bicycle", "skateboard", "brake", "reversing", "emergency", "police", "ambulance",
        "fire engine", "race car", "road")


def is_horn(name):
    n = (name or "").lower()
    return any(w in n for w in HORN)


def is_unsure(name):
    n = (name or "").lower()
    return not is_horn(n) and any(w in n for w in UNSURE)


def is_road(name):
    n = (name or "").lower()
    return any(w in n for w in ROAD)


def cut(audio, sr, start, end, pad=0.5, shortest=1.0, longest=6.0):
    dur = len(audio) / sr
    a, b = max(0.0, start - pad), min(dur, end + pad)
    if b - a < shortest:
        extra = (shortest - (b - a)) / 2
        a, b = max(0.0, a - extra), min(dur, b + extra)
    b = min(b, a + longest)
    piece = audio[int(a * sr): int(b * sr)]
    return piece if len(piece) >= int(0.5 * sr) else None


def decode(cell, sf, np):
    """(samples, rate) from a Hugging Face audio cell: {"bytes": ...} or {"array": ..., "sampling_rate": ...}."""
    if not isinstance(cell, dict):
        return None
    if cell.get("bytes"):
        wav, sr = sf.read(io.BytesIO(cell["bytes"]), dtype="float32", always_2d=False)
    elif cell.get("array") is not None and cell.get("sampling_rate"):
        wav, sr = np.asarray(cell["array"], dtype="float32"), int(cell["sampling_rate"])
    else:
        return None
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    return wav, sr


def clip_id(row, fallback):
    for k in ("video_id", "ytid", "youtube_id", "id", "segment_id", "filename"):
        v = row.get(k)
        if v:
            return str(v).replace("/", "_").replace("\\", "_").replace(".wav", "")
    au = row.get("audio")
    if isinstance(au, dict) and au.get("path"):
        return os.path.splitext(os.path.basename(au["path"]))[0]
    return fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="the folder 'hf download' saved the dataset in")
    ap.add_argument("--out", default=os.path.join("data", "astrong"))
    ap.add_argument("--max-road", type=int, default=8000, help="at most this many road-sound 'other' clips")
    ap.add_argument("--max-plain", type=int, default=4000, help="at most this many everyday 'other' clips")
    ap.add_argument("--plain-every", type=int, default=6, help="take every Nth everyday clip (spreads them out)")
    ap.add_argument("--delete-parquet", action="store_true", help="delete each downloaded file once it is sorted")
    a = ap.parse_args()
    try:
        import numpy as np
        import pyarrow.parquet as pq
        import soundfile as sf
    except ImportError as e:
        sys.exit(f"Missing package ({e.name}). Run:  pip install pyarrow soundfile")

    files = sorted(glob.glob(os.path.join(a.src, "**", "*.parquet"), recursive=True))
    if not files:
        sys.exit(f"No .parquet files in {a.src}. Check the folder you gave to 'hf download --local-dir'.")
    hdir, odir = os.path.join(a.out, "horn"), os.path.join(a.out, "other")
    os.makedirs(hdir, exist_ok=True)
    os.makedirs(odir, exist_ok=True)
    marks = os.path.join(a.out, "_sorted")
    os.makedirs(marks, exist_ok=True)
    road = sum(1 for f in os.listdir(odir) if f.endswith("_r.wav"))
    plain = sum(1 for f in os.listdir(odir) if f.endswith("_p.wav"))
    bad = 0
    print(f"{len(files)} downloaded files found.")
    for n, path in enumerate(files):
        mark = os.path.join(marks, f"{zlib.crc32(os.path.relpath(path, a.src).replace(os.sep, '/').encode()):08x}.done")
        if os.path.exists(mark):
            continue
        if os.path.exists(path + ".incomplete") or path.endswith(".incomplete"):
            continue
        h = o = 0
        fh = None
        try:
            fh = open(path, "rb")
            pf = pq.ParquetFile(fh)
            names = pf.schema_arrow.names
            if "events" not in names or "audio" not in names:
                sys.exit(f"{os.path.basename(path)} has columns {names}: expected 'audio' and 'events'. "
                         "Send this line to Claude.")
            cols = [c for c in names if c in ("audio", "events", "video_id", "ytid", "youtube_id", "id",
                                                "segment_id", "filename")]
            row = 0
            for batch in pf.iter_batches(batch_size=32, columns=cols):
                for rec in batch.to_pylist():
                    row += 1
                    events = [e for e in (rec.get("events") or []) if isinstance(e, dict)]
                    names_ = [e.get("event_name") or "" for e in events]
                    horns = [e for e in events if is_horn(e.get("event_name"))]
                    if any(is_unsure(x) for x in names_):
                        continue
                    roads = [e for e in events if is_road(e.get("event_name"))] if not horns else []
                    take_plain = (not horns and not roads and plain < a.max_plain
                                  and (row + n) % max(1, a.plain_every) == 0)
                    if not horns and not (roads and road < a.max_road) and not take_plain:
                        continue
                    try:
                        got = decode(rec.get("audio"), sf, np)
                    except Exception:  # noqa: BLE001
                        got = None
                    if got is None:
                        bad += 1
                        continue
                    wav, sr = got
                    stem = "astrong_" + clip_id(rec, f"{n:03d}x{row:05d}")
                    if horns:
                        for k, e in enumerate(horns):
                            try:
                                piece = cut(wav, sr, float(e["start"]), float(e["end"]))
                            except (TypeError, ValueError, KeyError):
                                continue
                            if piece is not None:
                                sf.write(os.path.join(hdir, f"{stem}_{k}.wav"), piece, sr, subtype="PCM_16")
                                h += 1
                    elif roads:
                        e = max(roads, key=lambda x: float(x.get("end", 0)) - float(x.get("start", 0)))
                        try:
                            piece = cut(wav, sr, float(e["start"]), float(e["end"]), longest=4.0)
                        except (TypeError, ValueError, KeyError):
                            piece = None
                        if piece is not None:
                            sf.write(os.path.join(odir, f"{stem}_r.wav"), piece, sr, subtype="PCM_16")
                            o += 1
                            road += 1
                    else:
                        mid = max(0, len(wav) // 2 - 2 * sr)
                        piece = wav[mid: mid + 4 * sr]
                        if len(piece) >= sr:
                            sf.write(os.path.join(odir, f"{stem}_p.wav"), piece, sr, subtype="PCM_16")
                            o += 1
                            plain += 1
            fh.close()
        except Exception as e:  # noqa: BLE001
            if fh:
                fh.close()
            print(f"{os.path.basename(path)} could not be read ({e}): skipped. If it is still downloading, run "
                  "this again later; otherwise delete it and run 'hf download' again to fetch it anew.")
            continue
        open(mark, "w").close()
        if a.delete_parquet:
            os.remove(path)
        print(f"{os.path.relpath(path, a.src)}: {h} horn and {o} other clips")
    if bad:
        print(f"{bad} clips could not be decoded.")
    print(f"\nIn {a.out}: {len(os.listdir(hdir))} horn and {len(os.listdir(odir))} other clips "
          f"({road} road sounds, {plain} everyday).")


if __name__ == "__main__":
    main()
