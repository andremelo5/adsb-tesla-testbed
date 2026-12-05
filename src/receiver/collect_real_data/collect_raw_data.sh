#!/bin/bash

# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_real_data/collect_raw_data.sh
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Records real Mode S / ADS-B traffic at 1090 MHz with a HackRF One,
#          without any TESLA processing. The recording can be replayed by
#          the simulator instead of OpenSky data (simulator.py --data <file>);
#          data/real_adsb_data/ holds two recordings made this way.
#
# Pipeline:
#   hackrf_transfer -r                IQ samples from the HackRF (signed 8-bit, 2 Msps)
#   ../collect_tesla/convert_tesla.py signed -> unsigned 8-bit, the format dump1090 expects
#   dump1090 --raw --net              demodulation: one "*<hex>;" line per valid frame;
#                                     also serves a live map at http://localhost:8080
#   raw_data.py                       writes "<timestamp> <hex>" per frame
#
# Output format: one line per frame, "<Unix time> <hex>", e.g.
#   1794328039.599901 8d4cae4c99104e3a304c1eea8b7b
#   All downlink formats are kept (56- and 112-bit frames), so the file can
#   be read by opensky/loader.load_capture(). The time is the moment
#   raw_data.py reads the frame, so it includes the delay of the pipeline
#   (tens of ms); the simulator does not use the recorded times to transmit
#   (it gives every frame the same slot), so this does not matter there.
#
# Stopping: Ctrl+C.
#
# Requirements: hackrf tools (hackrf_transfer; its error messages are hidden,
#   so check the device with `hackrf_info` if nothing is received),
#   dump1090 built in external/dump1090 (make), Python 3 (standard library
#   only), and an antenna suitable for 1090 MHz. Receiving ADS-B is allowed
#   in most countries, but check the rules where you are.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

# Work from this script's folder, so the relative paths below are valid
cd "$(dirname "$0")"

read -p "Frequency in MHz [1090]: " FREQ
read -p "Amplifier (0 or 1) [1]: " AMP
read -p "LNA gain (0-40, step 8) [32]: " LNA
read -p "VGA gain (0-62, step 2) [40]: " VGA
read -p "Output file, in data/real_adsb_data/ [adsb_captured.txt]: " OUT

FREQ=${FREQ:-1090}; AMP=${AMP:-1}; LNA=${LNA:-32}; VGA=${VGA:-40}; OUT=${OUT:-adsb_captured.txt}

hackrf_transfer -r - -f $((FREQ * 1000000)) -s 2000000 -a "$AMP" -l "$LNA" -g "$VGA" 2>/dev/null \
  | python3 -u ../collect_tesla/convert_tesla.py \
  | (cd ../../../external/dump1090 && ./dump1090 --ifile - --raw --net) \
  | python3 -u raw_data.py "../../../data/real_adsb_data/$OUT"