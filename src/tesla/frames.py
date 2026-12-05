# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/frames.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Format of the two authentication frames that carry TESLA inside
#          standard DF17 frames, and the MAC computation:
#            - MAC frame (TC 25): the MAC tag of a group of real frames
#            - key frame (TC 26): one fragment of a disclosed chain key
#          Both are ordinary 112-bit DF17 frames (built by adsb_frames.py), so
#          legacy 1090ES receivers demodulate them like any other frame.
#
# Used by: tesla/sender.py           builds the MAC and key frames
#          tesla/receiver.py         parses them and checks the MACs
#          tesla/forged_messages.py  builds forged / late MAC frames (attacks)
#          analysis/analyze_tests.py tells real, MAC and key frames apart
#
# ME field of the authentication frames (56 bits):
#
#   MAC frame:  | TC=25 (5) | index (3) | tag (48)                        |
#   key frame:  | TC=26 (5) | index (3) | fragment (2) | key chunk (46)   |
#
#   The Type Code takes 5 bits, leaving AVAILABLE_BITS = 51 for TESLA.
#
#   index     low 3 bits of the interval number (interval mod 8). The full
#             number is recovered by the receiver as the interval closest to
#             its own clock with those low bits (Receiver.resolve), which
#             works while the clock error is below 4 intervals.
#   tag       first 48 bits of HMAC-SHA256 (see compute_mac).
#   fragment  position (0, 1, 2) of the chunk: a 128-bit key does not fit in
#             one frame, so it is sent in KEY_FRAGMENTS = 3 frames of 46 bits.
#
# Choice of Type Codes 25 and 26:
#   In DO-260B, Type Codes 25 to 27 are reserved (not assigned to any
#   message), so they do not collide with real traffic and receivers that do
#   not know them simply ignore them. They are a choice for this testbed:
#   a real deployment would need Type Codes formally assigned by the
#   standard.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import hashlib
import hmac
import math

from tesla.key_chain import F_mac, KEY_BYTES
from tesla.adsb_frames import b, build_df17

# Type Codes of the authentication frames
AUTH_TC = 25    # MAC frame
KEY_TC = 26     # key-disclosure frame


# MAC Frame
AVAILABLE_BITS = 51     # 56-bit ME field - 5-bit Type Code
INDEX_BITS = 3          # interval number mod 8
TAG_BITS = AVAILABLE_BITS - INDEX_BITS  # 48-bit MAC tag


# Key frame 
FRAG_BITS = 2   # fragment number (0-2)
CHUNK_BITS = AVAILABLE_BITS - INDEX_BITS - FRAG_BITS            # 46 key bits per frame
KEY_FRAGMENTS = math.ceil(KEY_BYTES * 8 / CHUNK_BITS)           # ceil(128 / 46) = 3 frames

# Key disclosure delay
# K_i is disclosed in interval i + d. A smaller d authenticates sooner, but
# leaves less margin for the frames sent at the end of interval i to arrive
# before their key becomes public (otherwise they are marked UNSAFE).
# Default d = 2; the tests also use d = 1. It can be changed with --delay in
# simulator.py and decode_tesla.py, and must be the same on both sides.
DISCLOSURE_DELAY = 2



def compute_mac(chain_key, interval, frames, tag_bits=TAG_BITS):
    """MAC tag of a group of frames sent in one interval

    chain_key  K_i, the chain key of the interval; the MAC key is
               K'_i = F_mac(K_i), never K_i itself
    interval   full interval number i (not only the 3-bit index), so a tag
               cannot be replayed in another interval
    frames     frames of the group (14-byte frames, in transmission order)
    tag_bits   length of the tag (48 bits by default)

    The MAC covers, in order: the interval number (4 bytes) and the ICAO
    address and ME field of every frame. The DF/CA byte and the CRC are left
    out: the CRC only protects against transmission errors and the
    receiver checks it anyway.

    Returns the tag as an int: the first `tag_bits` bits of HMAC-SHA256 --> truncated
    """
    data = interval.to_bytes(4, "big")
    for frame in frames:
        data += bytes(frame[1:11])  # ICAO address (3 bytes) + ME field (7 bytes)
 
    digest = hmac.new(F_mac(chain_key), data, hashlib.sha256).digest()
    # Keep the most significant `tag_bits` of the 256-bit digest
    return int.from_bytes(digest, "big") >> (256 - tag_bits)



def auth_frame(icao_hex, interval, tag, index_bits=INDEX_BITS, tag_bits=TAG_BITS):
    """Builds the MAC frame (TC 25) of an aircraft.

    icao_hex  ICAO address of the aircraft whose frames are authenticated
    interval  interval number i (only its low `index_bits` bits are sent)
    tag       MAC tag from compute_mac()

    ME field = Type Code (5) + index (3) + tag (48).
    Returns the frame as a list of 14 bytes.
    """
    if index_bits + tag_bits != AVAILABLE_BITS:
        raise ValueError(f"index ({index_bits}) + tag ({tag_bits}) bits exceed {AVAILABLE_BITS}")
 
    index = b(interval % (1 << index_bits), index_bits)
    field = (index + b(tag, tag_bits))
    return build_df17(icao_hex, b(AUTH_TC, 5) + field)



def key_frames(icao_hex, key_index, key):
    """Builds the KEY_FRAGMENTS (3) key frames (TC 26) that disclose K_{key_index}.

    icao_hex   ICAO address of the aircraft that owns the chain
    key_index  interval i of the disclosed key K_i
    key        K_i (KEY_BYTES = 16 bytes)

    ME field of each frame = Type Code (5) + index (3) + fragment (2) + chunk (46).

    The 128-bit key is padded with 10 zeros on the right to 3 x 46 = 138 bits
    and split into 3 chunks, sent as fragments 0, 1 and 2. The receiver needs
    all three to rebuild the key.

    Returns a list of 3 frames (each a list of 14 bytes).
    """
    total_bits = KEY_FRAGMENTS * CHUNK_BITS     # 138 bits
    value = int.from_bytes(key, "big") << (total_bits - KEY_BYTES * 8) # Key shifted left --> padding zeros after the last key bit
 
    frames = []
    for frag in range(KEY_FRAGMENTS):
        # Bits [frag*46, (frag+1)*46] of the padded key, counted from the left
        chunk = (value >> (total_bits - (frag + 1) * CHUNK_BITS)) & ((1 << CHUNK_BITS) - 1)
        field = b(key_index % (1 << INDEX_BITS), INDEX_BITS) + b(frag, FRAG_BITS) + b(chunk, CHUNK_BITS)
        frames.append(build_df17(icao_hex, b(KEY_TC, 5) + field))
    return frames

