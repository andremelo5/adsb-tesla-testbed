#!/bin/bash

# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_tesla/collect_data_tesla.sh
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Receiver of an over-the-air test run. Captures the signal with a
#          HackRF One, demodulates it with dump1090 and verifies TESLA in
#          real time, writing the files of the run to data/.
#
# Pipeline:
#   hackrf_transfer -r    IQ samples from the HackRF (signed 8-bit, 2 Msps)
#   convert_tesla.py      signed -> unsigned 8-bit, the format dump1090 expects
#   dump1090 --raw --net  demodulation: one "*<hex>;" line per valid frame;
#                         also serves a live map at http://localhost:8080
#   decode_tesla.py       decoding, TESLA verification, log files
#
# Clock: if START is given, ntp_clock.py measures the offset of this machine
#   to the sender (NTP server) before the run, and again after it. The
#   decoder then uses START as its time origin (t = 0, start of TESLA
#   interval 1). Without START, t = 0 is the first frame received, which is
#   only suitable for a quick look, not for the tests.
#
# Files written (in data/, next to the output file):
#   <out>.txt, <out>_frames.csv, <out>_latency.csv, <out>_config.json
#     (see decode_tesla.py), and <out>_clock.json (see ntp_clock.py)
#
# Stopping: Ctrl+C ends the capture (after the sender has finished); the
#   script then takes the second clock measurement.
#
# Requirements:
#   - hackrf tools (hackrf_transfer) and a HackRF One connected. Its error
#     messages are hidden (2>/dev/null): if nothing is received, check the
#     device with `hackrf_info`.
#   - dump1090 built in external/dump1090 (make).
#   - The repository's .venv, set up as in the README (pip install -e . and
#     requirements.txt). Another interpreter can be given with
#     PYTHON=/path/to/python ./collect_data_tesla.sh
#   - sntp (for ntp_clock.py), if START is used.
#
# Offline run (no radio, to check the pipeline): play the .raw file at the
#   real rate (4 MB/s) instead of capturing it, e.g.
#     pv -q -L 4000000 <file>.raw | python3 -u convert_tesla.py \
#       | (cd ../../../external/dump1090 && ./dump1090 --ifile - --raw) \
#       | python -u decode_tesla.py <out>.txt <commitments>.json --interval 1 --delay 2
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

# Work from this script's folder, so the relative paths below are valid
cd "$(dirname "$0")"

# Python with the packages of requirements.txt (default: the repository's .venv);
# another interpreter can be given with PYTHON=/path/to/python ./collect_data_tesla.sh
PYTHON=${PYTHON:-../../../.venv/bin/python3}

read -p "Frequency in MHz [868]: " FREQ
read -p "Amplifier (0 or 1) [0]: " AMP
read -p "LNA gain (0-40, step 8) [32]: " LNA
read -p "VGA gain (0-62, step 2) [30]: " VGA
read -p "Output file, relative to data/ [adsb_captured.txt]: " OUT
read -p "K_0 file [commitments.json]: " K0
read -p "Transmitted .raw file (for the run config) []: " RAW_FILE
read -p "TESLA interval T in s, as in the sender [1]: " T
read -p "TESLA disclosure delay d in intervals, as in the sender [2]: " D
read -p "START in Unix seconds, as in send_at.py (empty: first frame) []: " START
read -p "NTP server (the sender) []: " NTP

# Defaults: the receiver settings of the tests in the paper
FREQ=${FREQ:-868}; AMP=${AMP:-0}; LNA=${LNA:-32}; VGA=${VGA:-30}; OUT=${OUT:-adsb_captured.txt}; K0=${K0:-commitments.json}
T=${T:-1}; D=${D:-2}

# Read by decode_tesla.py to write <out>_config.json
export FREQ AMP LNA VGA RAW_FILE
export RUN_MODE=over_the_air

# Clock: offset to the sender, measured before and after the run (the run is not
# started if the measurement fails or is not precise enough)
CLOCK_FILE="../../../data/${OUT%.txt}_clock.json"
CLOCK_ARGS=()
if [ -n "$START" ]; then
  if [ -z "$NTP" ]; then echo "Error: START needs the NTP server"; exit 1; fi
  python3 ntp_clock.py begin "$NTP" "$CLOCK_FILE" --start "$START" || exit 1
  CLOCK_ARGS=(--clock "$CLOCK_FILE")
fi

trap : INT    # Ctrl+C ends the pipeline, not this script (the end measurement still runs)


hackrf_transfer -r - -f $((FREQ * 1000000)) -s 2000000 -a "$AMP" -l "$LNA" -g "$VGA" 2>/dev/null \
  | python3 -u convert_tesla.py \
  | (cd ../../../external/dump1090 && ./dump1090 --ifile - --raw --net) \
  | "$PYTHON" -u decode_tesla.py "../../../data/$OUT" "$K0" --interval "$T" --delay "$D" ${CLOCK_ARGS[@]+"${CLOCK_ARGS[@]}"}
trap - INT

# Second clock measurement: how much the clocks drifted during the run
if [ -n "$START" ]; then
  python3 ntp_clock.py end "$NTP" "$CLOCK_FILE"
fi