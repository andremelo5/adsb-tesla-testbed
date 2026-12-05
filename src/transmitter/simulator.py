# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/transmitter/simulator.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Builds the signal of one test run. Takes recorded real ADS-B
#          traffic, adds TESLA (MAC and key frames) and, optionally, attacks,
#          and writes the .raw IQ file that the HackRF One transmits, plus the
#          files the receiver and the analysis need.
#
# Pipeline:
#   recorded traffic (.jsonl from OpenSky, or our own capture)
#     -> keep the valid DF17 frames of the busiest aircraft      (simulate)
#     -> give every real frame the same time slot                (retiming)
#     -> add MAC and key frames, one Sender per aircraft          (sender.with_auth)
#     -> inject attacks, if requested                             (forged_messages)
#     -> modulate and write the .raw file                         (rf_export.export_raw)
#
# Outputs:
#   --out          .raw IQ file to transmit (2 Msps, see rf_export.py)
#   --commitments  K_0 of each aircraft, {icao: hex}; given to the receiver in
#                  advance (decode_tesla.py --commitments)
#   --sent         hex of every transmitted frame, one per line, in order
#   <sent>_pos.csv sample where each frame starts in the .raw (only if --sent
#                  ends in .txt); used to find each frame's transmission time
#
# Real frames are replayed unchanged (same bytes as recorded), in their
# original order, but not at their recorded times: every real frame gets a
# slot of the same length, slot_s = duration / number of real frames, and its
# MAC / key frames are placed inside that slot (see rf_export.py). This keeps
# the message mix and the mean rate of the recorded traffic, avoids frames
# overlapping (one transmitter cannot send two at once) and makes the real
# frames have almost the same times in every configuration.
#
# Run types:
#   TESLA (default)  real frames + MAC and key frames
#   --no-tesla       control run: only the real frames, with the same time
#                    between frames as the TESLA run of the same --interval
#                    and --delay (so the channel is equally busy). Because it
#                    has fewer frames, the control run is shorter than
#                    --duration.
#   --forge N        TESLA + N forged frames      (expected: UNVERIFIED)
#   --late-mac N     TESLA + N late-MAC attacks   (expected: UNSAFE)
#
# The receiver must be started with the same --interval and --delay (the
# script prints the matching decode_tesla.py options).
#
# Keys: one key chain per aircraft, with seed = the aircraft's rank (0, 1,
#   2, ...), so the same command always produces the same keys. This is for
#   testing only: see the WARNING in tesla/key_chain.py.
#
# Usage (from src/transmitter, after `pip install -e .` at the repo root):
#   python simulator.py                                  # quick test with our capture
#   python simulator.py --data ../../data/opensky/<file>.jsonl -n 0 \
#       --duration 120 --interval 1 --delay 2 --out tesla.raw \
#       --sent sent.txt --commitments commitments.json   # as in the paper
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import os
import json
from collections import Counter, namedtuple

from opensky.loader import load_opensky, load_capture
from transmitter.rf_export import export_raw
from tesla.sender import Sender, with_auth
from tesla.key_chain import chain_length, make_chain
from tesla.forged_messages import inject_forgeries, inject_late_mac
from tesla.frames import DISCLOSURE_DELAY

# Default input: our own 1090 MHz capture, which is in the repository
# (the OpenSky data used in the paper is not; see opensky/fetch_opensky.py)
DEFAULT_DATA = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "../../data/real_adsb_data/raw_data.txt"))

# Minimal stand-in for Aircraft: with_auth only needs the ICAO
ReplayAircraft = namedtuple("ReplayAircraft", "icao")


def simulate(messages, t_start=None, duration_s=None, icaos=None):
    """Yields (t, aircraft, frames) for the real DF17 messages to replay.

    messages    list of loader.Message, sorted by time
    t_start     time origin (default: time of the first DF17 message)
    duration_s  only messages in [t_start, t_start + duration_s)
    icaos       if given, only these aircraft

    Only DF17 messages with a valid CRC are kept. `t` is relative to
    t_start, in seconds. Each message is one group with a single, unchanged
    frame (a list of 14 bytes).
    """
    df17 = [m for m in messages if m.df == 17 and m.crc_ok]
    t0 = df17[0].t if t_start is None else t_start
    aircraft = {}

    for m in df17:
        if icaos is not None and m.icao not in icaos:
            continue
        t = m.t - t0
        if t < 0:
            continue
        if duration_s is not None and t >= duration_s:
            break
        ac = aircraft.setdefault(m.icao, ReplayAircraft(m.icao))
        yield t, ac, [list(bytes.fromhex(m.hex))]



if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("-n", "--aircraft", type=int, default=3, help="number of aircraft to replay (default 3; 0 = all)")
    p.add_argument("--data", default=DEFAULT_DATA, help=".jsonl from fetch_opensky.py, or a '<timestamp> <hex>' capture ")
    p.add_argument("--duration", type=float, default=60, help="seconds")
    p.add_argument("--interval", type=float, default=1, help="TESLA interval T (s)")
    p.add_argument("--delay", type=int, default=DISCLOSURE_DELAY, help="key disclosure delay d (intervals); the receiver must use the same")
    p.add_argument("--out", default="tesla.raw")
    p.add_argument("--commitments", default="commitments.json")
    p.add_argument("--sent", default="sent.txt", help="hex of every frame transmitted")
    p.add_argument("--no-tesla", action="store_true", help="control run: real frames only")
    p.add_argument("--forge", type=int, default=0, help="number of forged frames to inject")
    p.add_argument("--late-mac", type=int, default=0, help="number of late-MAC attacks")
    args = p.parse_args()

    max_aircraft = args.aircraft or None     # 0 -> all
    duration_s, interval_s = args.duration, args.interval

    messages = load_opensky(args.data) if args.data.endswith(".jsonl") else load_capture(args.data)
    t0 = messages[0].t

    # Aircraft with the most valid DF17 messages in the first `duration_s` seconds
    counts = Counter(m.icao for m in messages
                     if m.df == 17 and m.crc_ok and m.t - t0 < duration_s)
    icaos = [icao for icao, _ in counts.most_common(max_aircraft)]

    # One key chain and one sender per aircraft (seed = rank: reproducible keys)
    N = chain_length(duration_s, interval_s)
    chains = {icao: make_chain(seed=i, N=N) for i, icao in enumerate(icaos)}
    senders = {icao: Sender(icao, chains[icao], interval_s, delay=args.delay) for icao in icaos}

    # Commitments K_0, handed to the receiver before the run
    with open(args.commitments, "w") as f:
        json.dump({icao: chain[0].hex() for icao, chain in chains.items()}, f, indent=2)

    # Real frames, retimed: frame k is sent at k * slot_s
    raw = list(simulate(messages, t_start=t0, duration_s=duration_s, icaos=icaos))
    silence_s = duration_s / len(raw)
    retimed = ((k * silence_s, ac, frames) for k, (_, ac, frames) in enumerate(raw))

    # Real frames + MAC and key frames (computed also for the control run,
    # which uses the total number of frames to set its timing)
    tesla_groups = list(with_auth(retimed, senders))
    n_tesla = sum(len(frames) for _, _, frames in tesla_groups)

    if args.no_tesla:
        # Control: real frames only, with the same time per frame as the TESLA run
        per_frame_s = duration_s / n_tesla
        to_send = [frames for _, _, frames in raw]
        positions = export_raw(args.out, to_send, per_frame_s)

    else:
        if args.forge:
                inject_forgeries(tesla_groups, args.forge)
        if args.late_mac:
            # The attacker uses a key that is already public: d + 1 intervals back
            inject_late_mac(tesla_groups, chains, args.late_mac, interval_s, delay=args.delay + 1)
        to_send = [frames for _, _, frames in tesla_groups]
        positions = export_raw(args.out, to_send, silence_s)

    # Every transmitted frame, in order (the analysis compares it with what the receiver decoded)
    with open(args.sent, "w") as f:
        for frames in to_send:
            for fr in frames:
                f.write(bytes(fr).hex() + "\n")

    # Sample where each frame starts in the .raw, same order as the sent file
    if args.sent.endswith(".txt"):
        with open(args.sent[:-len(".txt")] + "_pos.csv", "w") as f:
            f.write("sample,hex\n")
            sent = (bytes(fr).hex() for frames in to_send for fr in frames)
            for sample, h in zip(positions, sent):
                f.write(f"{sample},{h}\n")

    # Summary, and the options the receiver must use
    n_sent = sum(len(frames) for frames in to_send)
    mode = "control, real frames only" if args.no_tesla else "with TESLA"
    print(f"Aircraft ({len(icaos)}): {icaos}")
    print(f"{len(raw)} real messages, {n_sent} frames transmitted ({mode})")
    if not args.no_tesla:
        print(f"TESLA: T={interval_s:g}s d={args.delay} -> receiver: decode_tesla.py ... "
              f"--interval {interval_s:g} --delay {args.delay}")
    print(f"hackrf_transfer -t {args.out} -f 868000000 -s 2000000 -x 40 -a 1")