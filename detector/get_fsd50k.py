"""Download only the FSD50K clips the horn model needs, straight into data\\fsd50k\\horn and data\\fsd50k\\other.

No 30 GB zip files: the Hugging Face copy of FSD50K keeps every clip as its own small .wav file, so this reads the two
label lists, picks the vehicle-horn clips and a mix of road sounds that are not horns, and downloads just those
(about 1.5 GB), several at a time. Stopped or cut off? Run it again: clips already downloaded are skipped.

Usage (from the detector folder, venv on):
  python get_fsd50k.py
  python get_fsd50k.py --max-horn 600 --max-other 800      (fewer clips, quicker)
  python get_fsd50k.py --all                               (every clip: all 51,000, about 30 GB; every sound that
                                                            is not a horn goes in "other", not only road sounds)
"""
import argparse
import csv
import io
import os
import random
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = "https://huggingface.co/datasets/Fhrozen/FSD50k/resolve/main"
HORN = "Vehicle_horn_and_car_horn_and_honking"
# road-side sounds the horn model should learn to ignore (as in make_fsd50k.py)
ROAD = {
    "Traffic_noise_and_roadway_noise", "Car", "Car_passing_by", "Motorcycle", "Engine", "Idling",
    "Accelerating_and_revving_and_vroom", "Bus", "Truck", "Motor_vehicle_(road)", "Vehicle", "Siren", "Bicycle_bell",
    "Bicycle", "Speech", "Male_speech_and_man_speaking", "Female_speech_and_woman_speaking", "Shout", "Yell", "Crowd",
    "Chatter", "Conversation", "Walk_and_footsteps", "Wind", "Rain", "Bird", "Dog", "Bark", "Whistle", "Alarm", "Bell",
    "Music", "Door", "Slam", "Clapping", "Crying_and_sobbing", "Laughter",
}


def fetch(url, tries=8, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "RoadSense/1.0 (capstone horn model)"})
    for k in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001 - a slow or dropped connection: wait and try again
            if k == tries - 1:
                raise
            busy = getattr(e, "code", None) == 429       # the site asks to slow down (many files in a row)
            time.sleep(30 * (k + 1) if busy else 2 * (k + 1))


def labels(base, split):
    text = fetch(f"{base}/labels/{split}.csv").decode("utf-8")
    return [(split, row["fname"], set(row["labels"].split(","))) for row in csv.DictReader(io.StringIO(text))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("data", "fsd50k"))
    ap.add_argument("--max-horn", type=int, default=1000)
    ap.add_argument("--max-other", type=int, default=1200)
    ap.add_argument("--all", action="store_true", help="every clip: all horns, and every other sound in 'other'")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--base", default=BASE, help=argparse.SUPPRESS)
    a = ap.parse_args()

    print("Reading the label lists...")
    rows = labels(a.base, "dev") + labels(a.base, "eval")
    horn = [r for r in rows if HORN in r[2]]
    other = [r for r in rows if HORN not in r[2] and (a.all or r[2] & ROAD)
             and not any("horn" in x.lower() or "honk" in x.lower() for x in r[2])]
    if a.all:
        a.max_horn = a.max_other = 10 ** 9
    random.Random(a.seed).shuffle(horn)
    random.Random(a.seed).shuffle(other)
    jobs = [("horn", r) for r in horn[: a.max_horn]] + [("other", r) for r in other[: a.max_other]]
    print(f"FSD50K has {len(horn)} horn clips; taking {min(len(horn), a.max_horn)} horn and "
          f"{min(len(other), a.max_other)} other clips.")

    todo = []
    for kind, (split, fname, _) in jobs:
        dest = os.path.join(a.out, kind, f"fsd_{fname}.wav")
        if not os.path.isfile(dest):
            todo.append((f"{a.base}/clips/{split}/{fname}.wav", dest))
    for kind in ("horn", "other"):
        os.makedirs(os.path.join(a.out, kind), exist_ok=True)
    print(f"{len(jobs) - len(todo)} already here, {len(todo)} to download...")

    def get(url, dest):
        data = fetch(url)
        part = dest + ".part"
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, dest)       # (a clip cut off halfway never looks finished)
        return len(data)

    done, failed, size, t0 = 0, 0, 0, time.time()
    with ThreadPoolExecutor(max_workers=a.threads) as pool:
        futures = {pool.submit(get, u, d): u for u, d in todo}
        for f in as_completed(futures):
            try:
                size += f.result()
                done += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                if failed <= 5:
                    print(f"  could not download {futures[f].rsplit('/', 1)[-1]}: {e}")
            if (done + failed) % 25 == 0 or done + failed == len(todo):
                rate = size / max(1.0, time.time() - t0) / 1e6
                print(f"  {done + failed}/{len(todo)}  ({size / 1e6:.0f} MB, {rate:.1f} MB/s)", flush=True)
    n_h = len(os.listdir(os.path.join(a.out, "horn")))
    n_o = len(os.listdir(os.path.join(a.out, "other")))
    print(f"\nDone: {n_h} horn and {n_o} other clips in {a.out}.")
    if failed:
        print(f"{failed} clips could not be downloaded. Run the same command again to get them.")
        sys.exit(1)


if __name__ == "__main__":
    main()
