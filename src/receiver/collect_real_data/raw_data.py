# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/receiver/collect_real_data/raw_data.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Last stage of the capture of real traffic. Reads the frames
#          demodulated by dump1090 and writes each one, with the time it was
#          received, to a capture file. No decoding and no TESLA: the file is
#          raw material for opensky/loader.load_capture() and for the
#          simulator (simulator.py --data <file>).
#
# Pipeline (collect_raw_data.sh):
#   hackrf_transfer -> convert_tesla.py -> dump1090 --raw -> raw_data.py
#
# Input (stdin): the raw output of dump1090, one frame per line, "*<hex>;".
#   Both short (56-bit, 14 hex chars) and long (112-bit, 28 hex chars)
#   frames are kept, so every downlink format is recorded, not only ADS-B.
#   Other lines (dump1090 messages, malformed frames) are skipped.
#
# Output: one line per frame, "<Unix time> <hex>", appended to the file:
#   1794328039.599901 8d4cae4c99104e3a304c1eea8b7b
#   The time is taken from the system clock when the line is read, so it
#   includes the delay of the pipeline (tens of ms). Each line is written
#   at once (flush), so a capture stopped with Ctrl+C loses nothing.
#   The hex of each frame is also printed to the terminal.
#
# Usage (normally called by collect_raw_data.sh):
#   ... | python3 -u raw_data.py <output file>
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import sys
import time

VALID_LENGTHS = (14, 28)    # hex chars: short (56 bits) and long (112 bits) frames

def main():
    """Reads dump1090 lines from stdin and appends '<time> <hex>' to the file."""
    if len(sys.argv) < 2:
        print("Usage: ... | python3 -u raw_data.py <output file>")
        sys.exit(1)

    out_path = sys.argv[1]

    print("Listening ADS-B (dump1090)...\n" + "="*70)

    with open(out_path, "a") as f:
        for line in sys.stdin:
            t = time.time()     # reception time, as close to the read as possible
            line = line.strip()
            if not (line.startswith("*") and line.endswith(";")):
                continue

            msg = line[1:-1]
            if len(msg) not in VALID_LENGTHS:
                continue

            f.write(f"{t:.6f} {msg}\n")
            f.flush()

            print(msg)
            


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass    # Ctrl+C ends the capture