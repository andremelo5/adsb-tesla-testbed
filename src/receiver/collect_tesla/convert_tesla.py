# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_tesla/convert_tesla.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Converts the IQ samples of the HackRF One into the format that
#          dump1090 expects, as a filter between the two (stdin -> stdout).
#
# Pipeline (collect_data_tesla.sh):
#   hackrf_transfer -> convert_tesla.py -> dump1090 --raw -> decode_tesla.py
#
# Why it is needed:
#   hackrf_transfer -r writes signed 8-bit samples (int8, -128..127, zero at
#   0). dump1090 was written for the RTL-SDR, which gives unsigned 8-bit
#   samples (uint8, 0..255, zero at 128). Flipping the top bit of each byte
#   (XOR 0x80) is the same as adding 128, which maps one format onto the
#   other:
#       -128 (0x80) -> 0 (0x00)      0 (0x00) -> 128 (0x80)      127 (0x7F) -> 255 (0xFF)
#   I and Q are converted the same way, so their order is kept.
#
# Speed: at 2 Msps the HackRF produces 4 MB/s. The conversion uses a
#   256-entry lookup table with bytes.translate, which keeps up
#   easily; a Python loop over every byte would be too slow and samples would
#   be lost. Each block of 65 536 bytes is 32 768 samples (about 16 ms).
#
# Run it with `python3 -u` (unbuffered), as collect_data_tesla.sh does, so
#   each block is passed to dump1090 as soon as it is converted. It only
#   uses the standard library.
#
# Usage:
#   hackrf_transfer -r - ... | python3 -u convert_tesla.py | dump1090 --ifile - ...
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


import sys

# Lookup table: entry b is b XOR 0x80 (int8 -> uint8, flips the top bit)
TABLE = bytes(b ^ 0x80 for b in range(256))  

# Read, convert and write in blocks until the input ends
while True:
    chunk = sys.stdin.buffer.read(65536)
    if not chunk:
        break
    sys.stdout.buffer.write(chunk.translate(TABLE))