#!/usr/bin/env python3
"""Show planned pauses (e.g. "Add pause" in Orca/Bambu Studio) in the file that is printing now,
and when each pause will come. Run it in the folder with config.json (venv active):

    python ~/Documents/GitHub/printwatch-lan/tools/find_pauses.py

Reads the current job over MQTT, downloads its .gcode.3mf from the SD card (FTPS) and looks for
pause commands (M400 U1 / M601) in the G-code. Nothing is changed on the printer.
"""
import io
import json
import re
import sys
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import printwatch as p  # noqa: E402

PAUSE = re.compile(r"^\s*(M400\s+U1|M601)\b", re.IGNORECASE)
LAYER = re.compile(r"^;\s*layer num/total_layer_count:\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)
M73L = re.compile(r"^M73\s+L(\d+)", re.IGNORECASE)
M73R = re.compile(r"^M73\s+P(\d+)\s+R(\d+)", re.IGNORECASE)


def current_job(pr, wait=20):
    """One full report from the printer: file name, layer, remaining minutes."""
    got = {}
    client = p.make_mqtt_client(pr)

    def on_connect(c, u, f, rc):
        c.subscribe(f"device/{pr['serial']}/report")
        c.publish(f"device/{pr['serial']}/request",
                  json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}))

    def on_message(c, u, msg):
        try:
            d = json.loads(msg.payload.decode("utf-8", "ignore")).get("print") or {}
        except ValueError:
            return
        got.update(d)

    client.on_connect, client.on_message = on_connect, on_message
    client.connect(pr["ip"], 8883, keepalive=30)
    client.loop_start()
    t0 = time.time()
    while time.time() - t0 < wait and not ("gcode_state" in got and "mc_remaining_time" in got):
        time.sleep(0.5)
    client.loop_stop()
    client.disconnect()
    return got


def find_3mf(names, job):
    """The print file on the SD card for this job."""
    want = [job.get("subtask_name") or "", (job.get("gcode_file") or "").rsplit("/", 1)[-1]]
    files = [n.rsplit("/", 1)[-1] for n in names if n.lower().endswith(".3mf")]
    for w in want:
        if not w:
            continue
        for f in files:
            if f == w or f == w + ".gcode.3mf" or f.rsplit(".gcode.3mf", 1)[0] == w:
                return f
    return None


def scan(gcode_lines):
    """Pauses as (layer, remaining_min_at_pause, line_no); plus the total minutes of the file."""
    layer, rem, total, pauses = 0, None, None, []
    for i, raw in enumerate(gcode_lines, 1):
        line = raw.strip()
        m = LAYER.match(line) or M73L.match(line)
        if m:
            layer = int(m.group(1))
            continue
        m = M73R.match(line)
        if m:
            rem = int(m.group(2))
            if total is None:
                total = rem
            continue
        if PAUSE.match(line):
            pauses.append((layer, rem, i))
    return pauses, total


def main():
    cfg = p.load_config(Path.cwd() / "config.json")
    pr = cfg.get("printer", {})
    if not pr.get("ip"):
        print("config.json not found here. Run this in the Printer_monitor folder.")
        return
    print("Asking the printer what it is printing...")
    job = current_job(pr)
    name = job.get("subtask_name") or job.get("gcode_file")
    print(f"State: {job.get('gcode_state')}   File: {name}   "
          f"Layer: {job.get('layer_num')}/{job.get('total_layer_num')}   "
          f"Remaining: {job.get('mc_remaining_time')} min")
    if not name:
        print("The printer did not report a file name.")
        return

    pf = p.PrinterFiles(pr["ip"], pr["access_code"])
    ftp = pf._open()
    try:
        f = find_3mf(p.PrinterFiles._names(ftp, "/"), job)
        if not f:
            print("Could not find the .3mf for this job on the SD card.")
            return
        print(f"Downloading {f} ...")
        buf = io.BytesIO()
        ftp.retrbinary(f"RETR /{f}", buf.write)
    finally:
        try:
            ftp.quit()
        except Exception:
            pass

    with zipfile.ZipFile(buf) as z:
        plates = sorted(n for n in z.namelist() if re.match(r"Metadata/plate_\d+\.gcode$", n))
        want = re.search(r"plate_\d+\.gcode", job.get("gcode_file") or "")
        plate = next((n for n in plates if want and n.endswith(want.group(0))), plates[0] if plates else None)
        if not plate:
            print("No G-code inside the .3mf.")
            return
        print(f"Reading {plate} ...")
        with z.open(plate) as g:
            pauses, total = scan(io.TextIOWrapper(g, encoding="utf-8", errors="ignore"))

    if not pauses:
        print("\nNo planned pauses found in this file.")
        return
    now = datetime.now()
    cur_layer = int(job.get("layer_num") or 0)
    cur_rem = job.get("mc_remaining_time")
    print(f"\nPlanned pauses ({len(pauses)}), file total ~{p.fmt_minutes(total or 0)}:")
    for layer, rem, line in pauses:
        where = f"layer {layer}" if layer else "start G-code"
        if layer and layer <= cur_layer:
            print(f"  {where}: already passed")
        elif cur_rem not in (None, "") and rem is not None and int(cur_rem) > rem:
            mins = int(cur_rem) - rem
            print(f"  {where}: in ~{p.fmt_minutes(mins)} → ~{now + timedelta(minutes=mins):%H:%M}")
        else:
            print(f"  {where}: (no time estimate)   [G-code line {line}]")


if __name__ == "__main__":
    main()
