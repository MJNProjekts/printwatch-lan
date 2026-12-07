#!/usr/bin/env python3
"""Find the timelapse video of a print when the printer clock is wrong (LAN-only mode).

The printer stamps both the print file (.gcode.3mf) and its video with its own clock, so the
video recorded near the print file's time is the one. Run it in the folder with config.json:

    python ~/Documents/GitHub/printwatch-lan/tools/find_video.py Sarah
"""
import ftplib
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import printwatch as p  # noqa: E402


def mtime(ftp, path):
    try:
        r = ftp.sendcmd(f"MDTM {path}")          # "213 20260518031535"
        return datetime.strptime(r.split()[-1][:14], "%Y%m%d%H%M%S")
    except (ftplib.all_errors, ValueError, IndexError):
        return None


def main():
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    cfg = p.load_config(Path.cwd() / "config.json")
    pr = cfg.get("printer", {})
    if not pr.get("ip"):
        print("config.json not found here. Run this in the Printer_monitor folder.")
        return
    pf = p.PrinterFiles(pr["ip"], pr["access_code"])
    print("Reading the SD card...")
    videos = pf.list_videos()                    # same numbering as /timelapseN in the bot
    ftp = pf._open()
    try:
        ref = None
        if word:
            files = [n for n in p.PrinterFiles._names(ftp, "/") if word.lower() in n.lower()]
            for n in files:
                t = mtime(ftp, "/" + n.rsplit("/", 1)[-1])
                print(f"Print file: {n.rsplit('/', 1)[-1]}   printer time: {t}")
                ref = ref or t
            if not files:
                print(f"No print file with '{word}' on the SD card.")
        rows = []
        for i, (n, sz) in enumerate(videos, 1):
            rows.append((mtime(ftp, f"/timelapse/{n}"), i, n, sz))
    finally:
        try:
            ftp.quit()
        except ftplib.all_errors:
            pass
    if ref:
        # videos finished within 24 h after the print file was saved (reprints included)
        rows = [r for r in rows if r[0] and 0 <= (r[0] - ref).total_seconds() <= 24 * 3600]
        rows.sort(key=lambda r: r[0])
        print("\nVideos finished within 24 h after that print file (oldest first):")
        if not rows:
            print("  (none)")
    else:
        rows.sort(key=lambda r: r[0] or datetime.min, reverse=True)
        print("\nVideos by printer time (newest first):")
    for t, i, n, sz in rows[:12]:
        print(f"  /timelapse{i:<4} {p.fmt_mb(sz):>8}   video time: {t}   {n}")


if __name__ == "__main__":
    main()
