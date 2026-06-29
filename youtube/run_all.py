"""Autonomous Cigars Daily pipeline driver: transcribe available audio in a loop (picking up
files as the download lands), and once the download is complete + everything transcribed, run
the commentary merge. Resumable; safe to re-launch.

Run:  YT_WHISPER_* env optional;  .venv/bin/python -m youtube.run_all
"""
from __future__ import annotations

import glob
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIO = HERE + "/audio"
ARCHIVE = HERE + "/archive.txt"
EXPECTED = int(os.environ.get("YT_EXPECTED", "619"))


def _audio_files():
    return [f for f in glob.glob(f"{AUDIO}/*") if not f.endswith((".part", ".ytdl"))]


def _downloaded():
    try:
        return sum(1 for _ in open(ARCHIVE))
    except FileNotFoundError:
        return 0


def main():
    from youtube import transcribe, merge
    from pymongo import MongoClient
    dl_log = os.path.join(HERE, "download.log")
    while True:
        transcribe.run()
        n_audio = len(_audio_files())
        done = MongoClient("mongodb://127.0.0.1:27017").cigar_master.youtube.count_documents(
            {"transcript": {"$exists": True, "$ne": ""}})
        # the download driver is truly finished only when it writes this marker
        try:
            dl_done = "DOWNLOAD_DRIVER_DONE" in open(dl_log).read()
        except FileNotFoundError:
            dl_done = False
        print(f"[run_all] downloaded={_downloaded()}/{EXPECTED} audio_files={n_audio} "
              f"transcribed={done} download_done={dl_done}", flush=True)
        # finish only once the download driver has stopped AND everything present is transcribed
        if dl_done and done >= n_audio:
            break
        time.sleep(180)
    print("[run_all] transcription complete → merging commentary", flush=True)
    merge.run()
    print("[run_all] PIPELINE COMPLETE", flush=True)


if __name__ == "__main__":
    main()
