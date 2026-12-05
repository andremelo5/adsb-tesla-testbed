# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/analysis/clock_error.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Checks, frame by frame, the clock assumption of TESLA in the runs
#          over the air that used START (NTP). For each received frame:
#
#              error = reception time - transmission time
#
#          reception time     t in <run>_frames.csv: seconds after START on
#                             the receiver's clock (decode_tesla.py)
#          transmission time  position of the frame in the .raw file
#                             (sent_<...>_pos.csv, written by simulator.py)
#                             divided by the sample rate: seconds after START
#                             on the sender's schedule
#
# Reading the error:
#   - Positive: the frame was recorded later than it was sent. This includes
#     the start-up of hackrf_transfer, the delay of the receiver pipeline
#     (USB, dump1090 blocks of about 65 ms) and a receiver clock that is
#     ahead. It is safe: the receiver thinks it is later than it is, so it
#     can only mark more MACs UNSAFE (false UNSAFE), never accept a late one.
#     A large positive error is only a performance problem (--limit).
#   - Negative: the receiver clock is behind the sender. This is the
#     dangerous direction: TESLA is only secure while the error stays above
#     -delta (max_error in decode_tesla.py, 0.1 s in the tests).
#
# Matching frames: a frame that appears more than once in the sent file
#   cannot be matched to one transmission time, so it is skipped ("unique
#   frames" in the output).
#
# Finding the sent file: from the .raw file recorded in <run>_config.json,
#   "sent_" + its name without ".raw" and without a leading "tesla_", e.g.
#     tesla_PT_T2_d1.raw    -> sent_PT_T2_d1_pos.csv
#     control_PT_T1_d2.raw  -> sent_control_PT_T1_d2_pos.csv
#   so the .raw and the sent files must be named this way (as in docs/).
#
# Output: one line per run (error min, 1st percentile, median, 99th
#   percentile, max, standard deviation, drift of the error in ms/min, NTP
#   uncertainty and drift, % of MACs UNSAFE, frames matched), then the
#   smallest margin to -delta over all the runs and a verdict:
#     UNSAFE CLOCK  some run was delta or more behind the sender
#     OUTSIDE       secure, but some error is above --limit
#     OK            both conditions met
#   analyze_tests.py computes the same error for the tables of the paper.
#
# Usage:
#   cd src/analysis && python clock_error.py <run>_frames.csv [...] [--sent DIR] [--limit 0.3]
#   e.g. python clock_error.py ../../data/tests/over_the_air/*/*/*_frames.csv
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import json
import os
import statistics as st
from collections import Counter

import analyze_tests as a   # same folder: read_csv, quantile, pct, DEFAULT_BASE

DEFAULT_SENT = os.path.join(a.DEFAULT_BASE, "sent")


def sent_file(raw_name, folder):
    """Positions file of the transmitted .raw (see "Finding the sent file"),
    e.g. tesla_PT_T2_d1.raw -> <folder>/sent_PT_T2_d1_pos.csv."""
    stem = os.path.splitext(os.path.basename(raw_name))[0]
    if stem.startswith("tesla_"):
        stem = stem[len("tesla_"):]
    return os.path.join(folder, f"sent_{stem}_pos.csv")


def slope_ms_per_min(points):
    """How fast the error changed during the run, in ms per minute.

    points: (transmission time, error) pairs. Slope of the least-squares
    line through them; it shows the drift between the two clocks.
    """
    if len(points) < 2:
        return 0.0
    mt, me = st.mean(t for t, _ in points), st.mean(e for _, e in points)
    den = sum((t - mt) ** 2 for t, _ in points)
    return 60_000 * sum((t - mt) * (e - me) for t, e in points) / den if den else 0.0


def analyse(frames_csv, sent_dir):
    """Clock error statistics of one run, given its _frames.csv.

    Stops with an error if the run did not use START, if its config does not
    say which .raw was transmitted, or if none of its frames is in the sent
    file.
    """
    base = frames_csv[:-len("_frames.csv")]
    with open(base + "_config.json") as f:
        config = json.load(f)
    if not config.get("clock"):
        raise SystemExit(f"Error: {base} did not use START (no clock in _config.json)")
    if not config.get("transmitted_file"):
        raise SystemExit(f"Error: {base}_config.json does not say which .raw was transmitted")

    # Transmission time of every frame that appears only once in the sent file
    sent = a.read_csv(sent_file(config["transmitted_file"], sent_dir))
    count = Counter(r["hex"] for r in sent)     # repeated frames cannot be matched
    rate = config["radio"]["sample_rate"]
    tx = {r["hex"]: int(r["sample"]) / rate for r in sent if count[r["hex"]] == 1}

    frames = a.read_csv(frames_csv)
    points = [(tx[f["hex"]], float(f["t"]) - tx[f["hex"]]) for f in frames if f["hex"] in tx]
    if not points:
        raise SystemExit(f"Error: no frame of {base} is in the sent file")
    errors = [e for _, e in points]

    # NTP values: _clock.json also has the measurement taken after the run
    # (the copy in _config.json only has the one before)
    clock = config["clock"]
    if os.path.exists(base + "_clock.json"):
        with open(base + "_clock.json") as f:
            clock = json.load(f)

    # MAC verdicts, one per MAC (icao, t_mac)
    macs = {}
    for r in a.read_csv(base + "_latency.csv"):
        macs[(r["icao"], r["t_mac"])] = r["status"]
    verdicts = Counter(macs.values())

    return dict(name=os.path.basename(base), matched=len(points), sent=len(tx),
                min=min(errors), p1=a.quantile(errors, 0.01), median=st.median(errors),
                p99=a.quantile(errors, 0.99), max=max(errors), sd=st.pstdev(errors),
                slope=slope_ms_per_min(points),
                ntp_unc=clock["begin"]["uncertainty_s"], ntp_drift=clock.get("drift_s"),
                unsafe_pct=a.pct(verdicts["unsafe"], sum(verdicts.values())),
                verdicts=dict(verdicts), delta=config["tesla"]["max_error_s"])


def main():
    p = argparse.ArgumentParser(description="Clock error of the runs that use START")
    p.add_argument("frames", nargs="+", help="<run>_frames.csv")
    p.add_argument("--sent", default=DEFAULT_SENT, help="folder with the sent_<...>_pos.csv files")
    p.add_argument("--limit", type=float, default=0.3, help="largest acceptable positive error (s)")
    args = p.parse_args()

    runs = [analyse(f, args.sent) for f in args.frames]

    # One line per run
    cols = ["min", "p1", "median", "p99", "max", "sd"]
    width = max(len(r["name"]) for r in runs) + 2
    print(f"{'run':<{width}}" + "".join(f"{c:>9}" for c in cols) +
          f"{'ms/min':>9}{'NTP unc':>9}{'drift':>9}{'UNSAFE %':>10}{'unique frames':>15}  (errors in s)")
    for r in runs:
        drift = "-" if r["ntp_drift"] is None else f"{r['ntp_drift']:+.4f}"
        print(f"{r['name']:<{width}}" + "".join(f"{r[c]:>+9.3f}" for c in cols) +
              f"{r['slope']:>+9.1f}{r['ntp_unc']:>9.4f}{drift:>9}{r['unsafe_pct']:>10.1f}"
              f"{r['matched']:>8}/{r['sent']:<6}")

    medians = [r["median"] for r in runs]
    print(f"\nMedian error between runs: {min(medians):+.3f} to {max(medians):+.3f} s")
    # Security: in every run the error must stay above -delta of that run.
    # Performance only: a large positive error means an abnormal run.
    worst = min(runs, key=lambda r: r["min"] + r["delta"])
    margin = worst["min"] + worst["delta"]
    hi = max(r["max"] for r in runs)
    print(f"Margin to -delta: {margin:+.3f} s (min {worst['min']:+.3f} s, delta {worst['delta']} s, "
          f"{worst['name']}); max error {hi:+.3f} s (limit {args.limit:+} s)")
    if margin <= 0:
        unsafe = [r["name"] for r in runs if r["min"] + r["delta"] <= 0]
        print(f"UNSAFE CLOCK: the receiver was delta or more behind the sender in {', '.join(unsafe)}")
    elif hi > args.limit:
        print("OUTSIDE: secure, but the receiver is too far ahead")
    else:
        print("OK")


if __name__ == "__main__":
    main()
