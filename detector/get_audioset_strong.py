"""AudioSet-Strong without keeping the 121 GB: download one file at a time, cut out the clips the horn model needs
(sort_audioset_strong.py), delete the file, go on to the next.

The audio is packed in large files that mix every kind of sound, so each file still has to be downloaded whole;
what this saves is disk space (only one file is on disk at a time) and you can stop after a few files.

   python get_audioset_strong.py --files 2        (the first 2 files: a test of how many horns they give)
   python get_audioset_strong.py --files all      (all of them; files already sorted are skipped)
   python get_audioset_strong.py --list           (only show the files and their sizes)

Stopped? Run the same command again: sorted files are skipped, a half-downloaded one continues.
Needs: python -m pip install huggingface_hub hf_xet pyarrow soundfile   (and sort_audioset_strong.py next to it)
A Hugging Face token is optional ($env:HF_TOKEN = "hf_..." in the same window): it makes the site slow you down less.
"""
import argparse
import os
import subprocess
import sys
import zlib

REPO = "enyoukai/AudioSet-Strong"
os.environ.setdefault("HF_XET_CHUNK_CACHE_SIZE_BYTES", "0")     # no hidden copy of the data in the user folder
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "0")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", default="2", help='how many files to fetch (a number), or "all"')
    ap.add_argument("--raw", default=os.path.join("data", "audioset_strong_raw"), help="where each file is put while "
                                                                                       "it is sorted")
    ap.add_argument("--out", default=os.path.join("data", "astrong"))
    ap.add_argument("--keep", action="store_true", help="keep the downloaded files instead of deleting them")
    ap.add_argument("--list", action="store_true", help="only list the files and their sizes")
    ap.add_argument("sorter_args", nargs=argparse.REMAINDER,
                    help="anything after -- goes to sort_audioset_strong.py (e.g. -- --max-road 15000)")
    a = ap.parse_args()
    try:
        from huggingface_hub import HfApi, hf_hub_download
    except ImportError:
        sys.exit("Missing package. Run:  python -m pip install huggingface_hub hf_xet pyarrow soundfile")
    here = os.path.dirname(os.path.abspath(__file__))
    sorter = os.path.join(here, "sort_audioset_strong.py")
    if not os.path.isfile(sorter):
        sys.exit("sort_audioset_strong.py must be in the same folder as this script.")

    api = HfApi()
    entries = [e for e in api.list_repo_tree(REPO, repo_type="dataset", recursive=True)
               if getattr(e, "path", "").endswith(".parquet")]
    entries.sort(key=lambda e: e.path)
    total = sum((getattr(e, "size", 0) or 0) for e in entries)
    print(f"{REPO}: {len(entries)} files, {total / 1e9:.1f} GB in all.")
    if a.list:
        for e in entries:
            print(f"   {e.path}   {(getattr(e, 'size', 0) or 0) / 1e9:.2f} GB")
        return
    want = entries if a.files == "all" else entries[: int(a.files)]
    marks = os.path.join(a.out, "_sorted")
    extra = [x for x in a.sorter_args if x != "--"]
    done = 0
    for k, e in enumerate(want, 1):
        mark = os.path.join(marks, f"{zlib.crc32(e.path.encode()):08x}.done")
        if os.path.exists(mark):
            print(f"[{k}/{len(want)}] {e.path}: already sorted.")
            continue
        size = (getattr(e, "size", 0) or 0) / 1e9
        print(f"\n[{k}/{len(want)}] {e.path}: downloading ({size:.1f} GB)...")
        hf_hub_download(REPO, e.path, repo_type="dataset", local_dir=a.raw)
        print(f"[{k}/{len(want)}] {e.path}: cutting out the clips...")
        cmd = [sys.executable, sorter, "--src", a.raw, "--out", a.out] + ([] if a.keep else ["--delete-parquet"]) + extra
        r = subprocess.run(cmd)
        if r.returncode != 0:
            sys.exit("The sorter stopped (see above). Fix that first, then run this again: it continues here.")
        done += 1
    print(f"\nFinished: {done} new file(s) sorted. The clips are in {a.out}\\horn and {a.out}\\other.")


if __name__ == "__main__":
    main()
