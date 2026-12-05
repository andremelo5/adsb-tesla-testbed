# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_tesla/ntp_clock.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Clock of the receiver. TESLA needs the receiver to know the
#          sender's time, to decide whether a MAC arrived before its key was
#          disclosed. This script measures, by NTP, the offset between this
#          machine and the sender (which runs the NTP server, see
#          transmitter/send_at.py), without changing the system clock.
#
# Used by: receiver/collect_tesla/collect_data_tesla.sh (begin / end)
#          receiver/collect_tesla/decode_tesla.py --clock (reads start_mono)
#          analysis/analyze_tests.py, analysis/clock_error.py (uncertainty, drift)
#
# How it works:
#   The offset is not applied to the system clock. It is tied to the
#   monotonic clock (time.monotonic), which never jumps, so a correction of
#   the system clock during a run (e.g. by the operating system's NTP
#   service) has no effect on the test:
#
#       server time = time.monotonic() + server_minus_mono
#
#   `sntp <server>` returns (server time - system time). Adding
#   (system time - monotonic time), read just before the query, gives
#   server_minus_mono. If the system clock jumps by more than MAX_STEP_S
#   during the query, the query is discarded.
#
#   begin  before the run: QUERIES queries, the one with the smallest
#          uncertainty is kept. The run is not started if that uncertainty is
#          above MAX_UNCERTAINTY_S. START (sender time) is converted to the
#          monotonic clock (start_mono), and the decoder uses it as t = 0.
#   end    after the run: a second measurement. The change of
#          server_minus_mono between begin and end (drift_s) shows how far the
#          two clocks moved apart during the run; above MAX_DRIFT_S the run
#          should be discarded.
#
# Error budget: the receiver assumes its clock is at most max_error (delta =
#   0.1 s in the tests) away from the sender (see the safety condition in
#   tesla/receiver.py). The measurement uncertainty (<= 20 ms) and the drift
#   during a run (<= 50 ms) must stay well below delta; analysis/clock_error.py
#   checks the actual error frame by frame after the run.
#
# Output: the clock file of the run (<run>_clock.json):
#   {"server", "start", "start_mono",
#    "begin": {"server_minus_mono", "uncertainty_s", "good_queries",
#              "system_offset_s"},
#    "end": {...same fields...}, "drift_s"}
#   system_offset_s = server time - system time (for information only).
#
# Requirements: the `sntp` command. The output format parsed by SNTP below is
#   the one of the sntp shipped with macOS ("+0.001234 +/- 0.000456 ...");
#   other versions may print a different format, and then SNTP must be
#   adapted.
#
# Usage (normally called by collect_data_tesla.sh):
#   python3 ntp_clock.py begin <server> <run>_clock.json --start <START>
#   python3 ntp_clock.py end   <server> <run>_clock.json
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import json
import re
import subprocess
import sys
import time

QUERIES = 12            # queries per measurement; the one with the smallest uncertainty is used
MAX_UNCERTAINTY_S = 0.02    # above this, the run is not started
MAX_STEP_S = 0.002      # system clock jump during a query: the query is discarded
MAX_DRIFT_S = 0.05      # warning if the offset changed more than this during the run

# sntp output: "<offset> +/- <uncertainty> ...", in seconds
SNTP = re.compile(r"^([+-]\d+\.\d+) \+/- (\d+\.\d+)", re.M)


def query(server):
    """One sntp query.

    Returns (server_minus_mono, uncertainty) in seconds, or None if sntp
    failed, did not answer in 10 s, printed an unexpected format, or the
    system clock jumped during the query.
    """
    before = time.time() - time.monotonic()     # system minus monotonic, before
    try:
        out = subprocess.run(["sntp", server], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        return None
    after = time.time() - time.monotonic()      # ... and after the query
    m = SNTP.search(out.stdout)
    if out.returncode != 0 or not m or abs(after - before) > MAX_STEP_S:
        return None
    # (server - system) + (system - monotonic) = server - monotonic
    return before + float(m.group(1)), float(m.group(2))


def measure(server):
    """Best of QUERIES queries, 0.2 s apart.

    Exits with an error if the server does not answer (the first two
    queries both failed, or all of them did) or if the best uncertainty is
    above MAX_UNCERTAINTY_S.

    Returns {"server_minus_mono", "uncertainty_s", "good_queries",
    "system_offset_s"}.
    """
    results = []
    for k in range(QUERIES):
        r = query(server)
        if r is None and not results and k >= 1:
            sys.exit(f"Error: no NTP answer from {server}")
        if r is not None:
            results.append(r)
        time.sleep(0.2)
    if not results:
        sys.exit(f"Error: no NTP answer from {server}")
    value, unc = min(results, key=lambda r: r[1])
    if unc > MAX_UNCERTAINTY_S:
        sys.exit(f"Error: NTP uncertainty too large ({unc:.3f} s > {MAX_UNCERTAINTY_S} s); try again")
    return {"server_minus_mono": value, "uncertainty_s": unc, "good_queries": len(results),
            "system_offset_s": value - (time.time() - time.monotonic())}


def main():
    p = argparse.ArgumentParser(description="Offset of this machine to the NTP server")
    p.add_argument("phase", choices=["begin", "end"])
    p.add_argument("server")
    p.add_argument("file", help="clock file (.json) of the run")
    p.add_argument("--start", type=float, help="START (Unix seconds), as in the sender")
    args = p.parse_args()

    if args.phase == "begin":
        if args.start is None:
            sys.exit("Error: begin needs --start")
        m = measure(args.server)
        # START in sender time -> the same instant on this machine's monotonic clock
        clock = {"server": args.server, "start": args.start,
                 "start_mono": args.start - m["server_minus_mono"], "begin": m, "end": None}
        lead = clock["start_mono"] - time.monotonic()
        print(f"Clock: offset {m['system_offset_s']:+.4f} +/- {m['uncertainty_s']:.4f} s; START in {lead:.1f} s")
        if lead < 5:
            print("WARNING: START is too close or already passed; the first frames will be lost")
    else:
        with open(args.file) as f:
            clock = json.load(f)
        m = measure(args.server)
        clock["end"] = m
        # How much the two clocks moved apart during the run
        clock["drift_s"] = m["server_minus_mono"] - clock["begin"]["server_minus_mono"]
        print(f"Clock: drift during the run {clock['drift_s']:+.4f} s (+/- {m['uncertainty_s']:.4f} s)")
        if abs(clock["drift_s"]) > MAX_DRIFT_S:
            print("WARNING: the clock drifted too much; discard this run")

    with open(args.file, "w") as f:
        json.dump(clock, f, indent=2)


if __name__ == "__main__":
    main()
