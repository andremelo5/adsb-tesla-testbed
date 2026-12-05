# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_tesla/decode_tesla.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Last stage of the receiver. Reads the frames demodulated by
#          dump1090, decodes them (pyModeS), passes them to one TESLA
#          Receiver per aircraft, shows each frame and each MAC verdict in
#          the terminal in real time, and writes the files of the run.
#
# Pipeline (collect_data_tesla.sh):
#   hackrf_transfer -> convert_tesla.py -> dump1090 --raw -> decode_tesla.py
#
# Input (stdin): the raw output of dump1090, one frame per line, "*<hex>;".
#   dump1090 has already checked the CRC (frames with a bad CRC are dropped;
#   by default it also repairs single-bit errors). Only 112-bit frames
#   (28 hex chars) are kept, since ADS-B, MAC and key frames are all DF17.
#
# Time: each frame gets t = (monotonic clock now) - t0, in seconds, where t0
#   is START converted to this machine's monotonic clock (--clock, written by
#   ntp_clock.py), or the first decoded frame if there is no clock file.
#   t is the moment the frame is read here, not the moment it was on the
#   air: it includes the delay of the pipeline (USB transfer, buffering, and
#   dump1090, which processes the signal in blocks of 131 072 samples, about
#   65 ms). This delay makes frames look later than they were, which is the
#   safe direction for TESLA (it can only add UNSAFE verdicts), and it is
#   included in the clock error measured by analysis/clock_error.py.
#
# Outputs (next to <out>, all appended to if they already exist):
#   <out>               human-readable log (the terminal lines, without colours)
#   <out>_frames.csv    every frame received: t, hex, ICAO, DF, TC. Written
#                       before decoding, so no received frame is missing
#   <out>_latency.csv   every verdict, one row per real frame it covers:
#                       icao, interval, status, t_mac, t_frame, t_verdict,
#                       latency (= t_verdict - t_frame), key_interval.
#                       A MAC whose frames were all lost gets one row with
#                       empty t_frame and latency. t_mac identifies the MAC.
#   <out>_config.json   parameters of the run (TESLA, radio, clock)
#
# Parameters: --interval and --delay must be the same as in the sender
#   (simulator.py prints them). GROUP_SIZE is fixed to 2, the Sender's
#   default. --max-error is delta in the safety condition (0.1 s in the tests).
#
# Usage (normally called by collect_data_tesla.sh):
#   ... | python -u decode_tesla.py <out>.txt <commitments>.json \
#           --interval 1 --delay 2 [--max-error 0.1] [--clock <run>_clock.json]
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import os
import sys
import time
import pyModeS
import json
import re

from tesla.frames import AUTH_TC, KEY_TC, DISCLOSURE_DELAY
from tesla.receiver import Receiver


ANSI = re.compile(r"\033\[[0-9;]*m") # ANSI colour codes, removed before writing the text log


# Defaults; T, d and the clock error are given as arguments (--interval, --delay,
# --max-error) and T and d must be the same as in the sender (simulator.py)
INTERVAL_S = 1      # T
GROUP_SIZE = 2      # real frames per MAC; must be the same as in the sender
MAX_ERROR_S = 0.1   # delta: maximum clock error between sender and receiver


# Aircraft Colors
PALETTE = ['\033[96m', '\033[95m', '\033[94m', '\033[97m']   # cyan, magenta, blue, white
C_RESET = '\033[0m'

_colours = {}


# MAC status: coloured background, so it stands out in real time
STATUS_STYLE = {
    "authentic":  '\033[92m',   # green
    "unverified": '\033[91m',   # red
    "unsafe":     '\033[93m',   # yellow
}


def colour_of(icao):
    """Terminal colour of an aircraft (the same for all its frames)."""
    if icao not in _colours:
        _colours[icao] = PALETTE[len(_colours) % len(PALETTE)]
    return _colours[icao]


def format_status(events):
    """MAC verdicts as coloured badges, e.g. ' 12:AUTHENTIC '."""
    return "".join(f" {STATUS_STYLE[status]} {i}:{status.upper()} {C_RESET}"
                   for status, i, *_ in events)


def write_latency(csv, icao, events):
    """Writes the verdicts to <out>_latency.csv, one row per covered frame.

    Each row: ICAO, interval of the MAC, verdict, arrival time of the MAC,
    arrival time of the frame, time of the verdict, latency (s, receiver
    clock) and the key interval j that resolved it. A MAC whose group is
    empty (all its frames lost) gets one row with no frame. To count MACs,
    count unique (icao, t_mac); to count frames, count rows.
    """
    for status, i, times, t_v, j, t_mac in events:
        for t_f in times or [None]:
            if t_f is None:
                csv.write(f"{icao},{i},{status},{t_mac:.6f},,{t_v:.3f},,{j}\n")
            else:
                csv.write(f"{icao},{i},{status},{t_mac:.6f},{t_f:.3f},{t_v:.3f},{t_v - t_f:.3f},{j}\n")


def format_line(result, msg, receivers, t):
    """Handles one decoded frame received at time t.

    result     dict returned by pyModeS.decode
    msg        the frame as a hex string
    receivers  dict ICAO (lowercase) -> Receiver; aircraft without a
               commitment are shown but not authenticated

    Gives the frame to the aircraft's Receiver (real frame, MAC or key) and
    builds the terminal line. Returns (text, icao, events), where events are
    the MAC verdicts produced by this frame (see tesla/receiver.py).
    """
    icao = str(result.get("icao", "??????")).upper()
    tc = result.get("typecode", "??")
    ts = time.strftime("%H:%M:%S")      # wall-clock time, for display only

    color = colour_of(icao)
    info = ""

    # TESLA: every frame that is not a MAC or key frame is a real frame
    events = []
    frame = bytes.fromhex(msg)
    receiver = receivers.get(icao.lower())
    if receiver and tc not in (AUTH_TC, KEY_TC): 
        receiver.on_normal(frame, t)


    # Different Prints according to the Type Code
    if tc == 4:
        # Identification: callsign
        callsign = result.get("callsign", "N/A").strip()
        info = f"ID: {callsign}"
        
    elif tc in range(9, 19):
        # Airborne position: altitude and the raw CPR-encoded lat/lon (a
        # position in degrees needs an even and an odd frame, not decoded here)
        alt = result.get("altitude", "---")
        lat = result.get("cpr_lat", "---")
        lon = result.get("cpr_lon", "---")
        info = f"ALT: {str(alt):<5}ft | (LAT, LON): ({lat}, {lon})"
        
    elif tc == 19:
        # Airborne velocity
        speed = result.get("groundspeed", "---")
        track = result.get("track", "---")
        vr = result.get("vertical_rate", "---")
        info = f"HDG: {str(track):<5}° | SPD: {str(speed):<4} kt | VR: {str(vr):<4} ft/min"

    elif tc == AUTH_TC:
        info = "MAC received"
        if receiver:
            events = receiver.on_mac(frame, t)

    elif tc == KEY_TC:
        info = "KEY received"
        if receiver:
            events = receiver.on_key(frame, t)
        
    else:
        # Any other Type Code (e.g. aircraft status, operational status)
        info = "EXTRA PAYLOAD"

    text = f"{color}[{ts}] ICAO: {icao:<6} | TC: {str(tc):<2} | {info}{C_RESET}{format_status(events)}"
    return text, icao, events



def load_receivers(path, interval_s, delay, max_error):
    """One TESLA Receiver per aircraft, from the commitments file.

    The file maps ICAO -> K_0 (hex), as written by simulator.py; it stands for
    the commitments that a real system would distribute in advance over an
    authenticated channel.
    """
    with open(path) as f:
        commitments = json.load(f)
    return {icao.lower(): Receiver(bytes.fromhex(k0), interval_s, GROUP_SIZE,
                                   delay=delay, max_error=max_error)
            for icao, k0 in commitments.items()}



def write_config(path, commitments_path, interval_s, delay, max_error, clock=None):
    """Writes <out>_config.json with the parameters of the run.

    The radio settings and the transmitted file are given by
    collect_data_tesla.sh through environment variables (RUN_MODE, RAW_FILE,
    FREQ, AMP, LNA, VGA); in an offline run (no radio) they stay null.
    """
    env = lambda k: os.environ.get(k) or None
    config = {
        "start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": env("RUN_MODE") or "offline",
        "transmitted_file": env("RAW_FILE"),
        "radio": {"freq_mhz": env("FREQ"), "amp": env("AMP"),
                  "lna_db": env("LNA"), "vga_db": env("VGA"), "sample_rate": 2_000_000},
        "tesla": {"interval_s": interval_s, "disclosure_delay": delay,
                  "group_size": GROUP_SIZE, "max_error_s": max_error},
        "commitments": os.path.abspath(commitments_path),
        "clock": clock,     # null: time origin = first decoded frame
    }
    with open(path, "w") as f:
        json.dump(config, f, indent=2)


def main():
    p = argparse.ArgumentParser(description="Decodes dump1090 frames and verifies TESLA")
    p.add_argument("out", help="output text log (.txt)")
    p.add_argument("commitments", help="K_0 of each aircraft (.json)")
    p.add_argument("--interval", type=float, default=INTERVAL_S, help="TESLA interval T (s), as in the sender")
    p.add_argument("--delay", type=int, default=DISCLOSURE_DELAY, help="key disclosure delay d (intervals), as in the sender")
    p.add_argument("--max-error", type=float, default=MAX_ERROR_S, help="max clock error sender/receiver (s)")
    p.add_argument("--clock", help="clock file of the run (ntp_clock.py begin); without it, the time origin is the first decoded frame")
    args = p.parse_args()

    out_path = args.out
    receivers = load_receivers(args.commitments, args.interval, args.delay, args.max_error)

    # Time origin, in the monotonic clock: START (agreed with the sender) or the first decoded frame
    clock, t0 = None, None
    if args.clock:
        with open(args.clock) as f:
            clock = json.load(f)
        t0 = clock["start_mono"]

    # Files of this run, next to the text log (see "Outputs" in the header)
    base = out_path.rsplit(".", 1)[0]
    frames_path, csv_path, config_path = base + "_frames.csv", base + "_latency.csv", base + "_config.json"
    if any(os.path.exists(p) for p in (out_path, frames_path, csv_path)):
        print(f"WARNING: {base}.* already exists; this run will be appended to it")

    write_config(config_path, args.commitments, args.interval, args.delay, args.max_error, clock)

    print(f"Listening ADS-B (dump1090)... T={args.interval}s d={args.delay} max_error={args.max_error}s\n" + "="*70)

    new_frames = not os.path.exists(frames_path)
    new_csv = not os.path.exists(csv_path)

    with open(out_path, "a") as f, open(csv_path, "a") as csv, open(frames_path, "a") as fr:
        if new_csv:
            csv.write("icao,interval,status,t_mac,t_frame,t_verdict,latency,key_interval\n")
        if new_frames:
            fr.write("t,hex,icao,df,tc\n")
        for line in sys.stdin:
            # dump1090 --raw prints each frame as "*<hex>;"
            line = line.strip()
            if not (line.startswith("*") and line.endswith(";")):
                continue

            msg = line[1:-1]
            if len(msg) != 28:      # only 112-bit frames
                continue

            now = time.monotonic()
            if t0 is None:
                t0 = now

            # Raw log before decoding, so no received frame is missing from it
            fr.write(f"{now - t0:.3f},{msg.lower()},{msg[2:8].upper()},"
                     f"{int(msg[0:2], 16) >> 3},{int(msg[8:10], 16) >> 3}\n")
            fr.flush()

            # A frame that pyModeS cannot decode is logged above but not
            # given to the TESLA receiver
            try:
                result = pyModeS.decode(msg)
            except Exception:
                continue
            
            text, icao, events = format_line(result, msg, receivers, now - t0)

            f.write(ANSI.sub("", text) + "\n")
            f.flush()
            if events:
                write_latency(csv, icao, events)
                csv.flush()
            if text:
                print(text)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass    # Ctrl+C ends the run