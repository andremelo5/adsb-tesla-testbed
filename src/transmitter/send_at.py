# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/transmitter/send_at.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Transmits a .raw file once, launching hackrf_transfer at an agreed
#          time START (Unix seconds). Runs on the transmitter (a Raspberry Pi
#          with a HackRF One). The receiver is given the same START and uses
#          it as its time origin (t = 0, the start of TESLA interval 1), so
#          both sides agree on the interval in which each frame was sent.
#
# Test procedure (see docs/ for the full commands):
#   1. Choose START a little in the future, e.g. START=$(( $(date +%s) + 60 )).
#   2. Receiver: collect_data_tesla.sh, given that START and this machine's
#      address (it measures its clock offset to this machine by NTP).
#   3. Transmitter: python3 send_at.py $START <file>.raw
#
# Time reference: this machine runs the NTP server (chrony) used by the
#   receiver, so it is the time reference of the testbed. The receiver
#   measures its offset to this machine (receiver/collect_tesla/ntp_clock.py),
#   so what matters is the offset between the two machines, not whether this
#   clock is right in absolute terms. The chrony warnings below are
#   therefore only informative.
#
# What this script does not measure: hackrf_transfer takes some time to
#   start (process and USB set-up) before the first sample is on the air.
#   That delay makes the frames arrive later than the receiver expects, and
#   it shows up as a positive clock error in analysis/clock_error.py. A
#   positive error is the safe direction: it can only add false UNSAFE
#   verdicts, never accept a MAC that arrived too late.
#
# Output: <raw name>_tx_<START>.json, next to the .raw file, with START, the
#   time hackrf_transfer was launched and ended, its return code, the exact
#   command and the chrony state before and after the transmission.
#
# Radio settings: 868 MHz (outside the aviation band, so real aircraft and
#   ground stations are not affected), 2 Msps, TX VGA gain 40 dB, amplifier
#   on. Transmitting on any frequency requires the appropriate authorisation
#   for your location.
#
# Usage:
#   python3 send_at.py <START> <file.raw> [--txvga 40] [--amp 1]
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


import argparse
import json
import os
import subprocess
import sys
import time

FREQ_HZ = 868_000_000
SAMPLE_RATE = 2_000_000 # must match rf_export.SAMPLE_RATE
MIN_LEAD_S = 3          # START must be at least this far in the future


def chrony_state():
    """
    Returns the output of `chronyc tracking` as a dict (field -> value).

    Returns None, and prints the reason, if chronyc is not installed, does
    not answer in 15 s or fails. The option -n avoids a DNS lookup of the
    server name, which can be slow.
    """
    try:
        out = subprocess.run(["chronyc", "-n", "tracking"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"chronyc failed: {e}")
        return None
    if out.returncode != 0:
        print(f"chronyc failed ({out.returncode}): {(out.stderr or out.stdout).strip()}")
        return None
    # Lines are "Field name : value"
    pairs = (line.split(":", 1) for line in out.stdout.splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in pairs}


def wait_until(t):
    """Returns at time t (system clock, Unix seconds), within a few ms.

    Sleeps in steps of at most 0.2 s, so the last step ends close to t.
    """
    while (left := t - time.time()) > 0:
        time.sleep(min(left, 0.2))


def main():
    p = argparse.ArgumentParser(description="Transmits a .raw file at an agreed time")
    p.add_argument("start", type=float, help="START (Unix seconds), the same as in the receiver")
    p.add_argument("raw", help="IQ file to transmit")
    p.add_argument("--txvga", type=int, default=40, help="TX VGA gain (dB)")
    p.add_argument("--amp", type=int, default=1, help="TX amplifier (0 or 1)")
    args = p.parse_args()

    if not os.path.isfile(args.raw):
        sys.exit(f"Error: {args.raw} not found")
    lead = args.start - time.time()
    if lead < MIN_LEAD_S:
        sys.exit(f"Error: START must be at least {MIN_LEAD_S} s in the future (it is {lead:.1f} s away)")

    # Clock state before the run (informative, see "Time reference")
    before = chrony_state()
    if before is None:
        print("WARNING: chronyc not available, the clock state is unknown")
    elif before.get("Leap status") != "Normal" or before.get("Reference ID", "").startswith("7F7F0101"):
        # 7F7F0101 = 127.127.1.1: chrony is using only the local clock
        print("WARNING: chrony is not synchronised to an external server")

    cmd = ["hackrf_transfer", "-t", args.raw, "-f", str(FREQ_HZ), "-s", str(SAMPLE_RATE),
           "-x", str(args.txvga), "-a", str(args.amp)]
    print(f"Waiting {args.start - time.time():.1f} s to launch: {' '.join(cmd)}", flush=True)

    wait_until(args.start)
    launched = time.time()
    code = subprocess.call(cmd) # blocks until the whole file has been sent
    ended = time.time()

    log = {"start": args.start, "launched": launched, "ended": ended, "return_code": code,
           "command": cmd, "chrony_before": before, "chrony_after": chrony_state()}
    path = f"{os.path.splitext(args.raw)[0]}_tx_{args.start:.0f}.json"
    with open(path, "w") as f:
        json.dump(log, f, indent=2)
    print(f"Launched {1000 * (launched - args.start):+.1f} ms after START, "
          f"lasted {ended - launched:.2f} s, return code {code}. Log: {path}")
    sys.exit(code)


if __name__ == "__main__":
    main()
