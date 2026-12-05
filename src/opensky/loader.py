# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/opensky/loader.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Loads recorded Mode S / ADS-B messages into one common format
#          (a list of Message objects, sorted by time), whatever their source:
#
#            load_capture()  a capture made with our own receiver at 1090 MHz
#                            (receiver/collect_real_data), one
#                            "<timestamp> <hex>" per line
#            load_opensky()  a .jsonl file downloaded from the OpenSky Network
#                            with opensky/fetch_opensky.py
#
#          The simulator replays these messages with TESLA added. Since both
#          loaders return the same objects, the rest of the pipeline does not
#          depend on where the traffic came from.
#
# Used by: transmitter/simulator.py  (--data: .jsonl -> load_opensky,
#                                     anything else -> load_capture)
#
# Data availability: the OpenSky data used in the paper cannot be
#   redistributed, so it is not in this repository (see the README for how to
#   download it). The captures in data/real_adsb_data/ are our own and work
#   with load_capture, so the whole pipeline can be run without OpenSky.
#
# Fields of each Message:
#   t       reception time (Unix seconds)
#   hex     raw message, lowercase (14 hex chars = 56 bits, 28 = 112 bits)
#   df      Downlink Format (first 5 bits)
#   icao    24-bit aircraft address (6 hex chars), or None
#   tc      ADS-B Type Code (DF17/18 only), or None
#   crc_ok  True / False when the CRC can be checked, None when it cannot
#
# How the address and the CRC are obtained (ICAO Annex 10, Vol. IV):
#   - DF11, DF17, DF18: the address is sent in clear (bits 9-32) and the last
#     24 bits are a plain CRC, so the CRC can be checked.
#   - DF0, 4, 5, 16, 20, 21 (Address/Parity): the address is XORed into the
#     CRC, so dividing the message by the CRC polynomial gives back the
#     address, and the CRC itself cannot be checked. If such a message has
#     bit errors, the recovered address is wrong and this cannot be detected,
#     so address counts may include a few non-existent aircraft.
#
# Usage (summary of a capture file):
#   cd src && python -m opensky.loader ../data/real_adsb_data/raw_data.txt
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import json
import sys
from collections import Counter
from dataclasses import dataclass, asdict
from typing import Optional

# Mode S CRC generator polynomial: 25 bits (the 24-bit CRC plus the implicit
# leading 1). Same polynomial as the bit list in tesla/adsb_frames.crc24.
CRC_GENERATOR = 0x1FFF409

DF_CLEAR_ADDRESS = (11, 17, 18)             # address in clear, CRC checkable
DF_ADDRESS_PARITY = (0, 4, 5, 16, 20, 21)    # address XORed into the CRC
VALID_LENGTHS = (14, 28)                    # hex chars: short (56) / long (112 bits)


@dataclass
class Message:
    """One received Mode S message (see the field list in the header)."""
    t: float
    hex: str
    df: int
    icao: Optional[str]
    tc: Optional[int]
    crc_ok: Optional[bool]


def crc_remainder(msg_hex):
    """
    Remainder of the whole message (data + parity) divided by the generator

    0 for a valid DF17/18 frame. For the Address/Parity formats it equals the
    aircraft address (if the message has no bit errors)
    """
    nbits = len(msg_hex) * 4
    value = int(msg_hex, 16)
    # Long division modulo 2: whenever the leading bit is 1, XOR the generator
    for i in range(nbits - 24):
        if value & (1 << (nbits - 1 - i)):
            value ^= CRC_GENERATOR << (nbits - 25 - i)
    return value & 0xFFFFFF


def parse_message(t, msg_hex):
    """Builds a Message from a reception time and a raw hex string."""
    msg_hex = msg_hex.lower()
    df = int(msg_hex[0:2], 16) >> 3
    remainder = crc_remainder(msg_hex)

    icao, tc, crc_ok = None, None, None

    if df in DF_CLEAR_ADDRESS:
        icao = msg_hex[2:8]
        if df == 11:
            # In DF11 the last 7 bits of the parity may carry the interrogator
            # code, so only the other 17 bits must be zero
            crc_ok = (remainder & 0xFFFF80) == 0
        else:
            crc_ok = remainder == 0
        if df in (17, 18) and len(msg_hex) == 28:
            tc = int(msg_hex[8:10], 16) >> 3        # first 5 bits of the ME field

    elif df in DF_ADDRESS_PARITY:
        icao = f"{remainder:06x}"           # address recovered from the CRC

    return Message(t=t, hex=msg_hex, df=df, icao=icao, tc=tc, crc_ok=crc_ok)


def load_capture(path):
    """
    Reads a capture file with one '<timestamp> <hex>' per line

    This is the format written by receiver/collect_real_data/raw_data.py,
    e.g. '1794328039.599901 8d4cae4c99104e3a304c1eea8b7b'. A comma is also
    accepted as separator. Lines that are not a number followed by a 14- or
    28-character hex string are skipped

    Returns the messages sorted by time
    """
    messages = []
    with open(path) as f:
        for line in f:
            parts = line.replace(",", " ").split()
            if len(parts) < 2:
                continue
            try:
                t = float(parts[0])
                int(parts[1], 16)   # only checks that it is valid hex
            except ValueError:
                continue
            if len(parts[1]) not in VALID_LENGTHS:
                continue
            messages.append(parse_message(t, parts[1]))

    messages.sort(key=lambda m: m.t)
    return messages


def load_opensky(path, serial=None):
    """
    Reads a .jsonl file produced by opensky/fetch_opensky.py.

    Each line is {"mintime", "rawmsg", "icao24", "sensors"}, where "sensors"
    lists every OpenSky receiver that heard the message as
    [serial, time, ...].

    serial=None  one Message per transmission, with t = the earliest
                 reception by any receiver ("mintime")
    serial=N     only the messages heard by receiver N, with t = that
                 receiver's time (to look at what a single receiver heard)

    Returns the messages sorted by time.
    """
    messages = []
    with open(path) as f:
        for line in f:
            row = json.loads(line)
            if serial is None:
                t = row["mintime"]
            else:
                times = [s[1] for s in row["sensors"] if s[0] == serial]
                if not times:
                    continue    # not heard by this receiver
                t = times[0]
            if t is None or len(row["rawmsg"]) not in VALID_LENGTHS:
                continue
            messages.append(parse_message(t, row["rawmsg"]))

    messages.sort(key=lambda m: m.t)
    return messages


def to_dataframe(messages):
    """
    Optional: converts a list of messages to a pandas DataFrame

    pandas is imported here, and not at the top, because nothing else in the
    pipeline needs it
    """
    import pandas as pd
    return pd.DataFrame([asdict(m) for m in messages])


def main():
    """Prints a summary of a capture file (messages, duration, aircraft, DFs)."""
    if len(sys.argv) < 2:
        print("Usage: python3 loader.py <capture_file>")
        sys.exit(1)

    messages = load_capture(sys.argv[1])
    if not messages:
        print("No valid messages found.")
        return

    duration = messages[-1].t - messages[0].t
    print(f"Messages : {len(messages)}")
    print(f"Duration : {duration:.1f} s")
    print(f"Aircraft : {len({m.icao for m in messages if m.icao})}")
    print("Per DF   : " + ", ".join(f"DF{df}={n}" for df, n in sorted(Counter(m.df for m in messages).items())))

    adsb = [m for m in messages if m.df == 17]
    if adsb:
        bad = sum(1 for m in adsb if m.crc_ok is False)
        print(f"DF17     : {len(adsb)} ({bad} with invalid CRC)")


if __name__ == "__main__":
    main()