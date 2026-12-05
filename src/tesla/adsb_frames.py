# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/adsb_frames.py
# Author:  André Melo, University of Coimbra (DEI)
#
# Purpose: Builds standard 112-bit ADS-B DF17 (Extended Squitter) frames
#          from an ICAO address and a 56-bit ME field, including the CRC-24.
#
# Used by: tesla/frames.py (MAC and key-disclosure frames, TC 25/26)
#          tesla/forged_messages.py (forged frames for the attack tests)
#
# Frame layout (ICAO Annex 10, Vol. IV):
#   DF (5) | CA (3) | ICAO address (24) | ME (56) | PI / CRC (24) = 112 bits
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

# ======================
# AUX FUNCTIONS ADS-B 
# ======================

def b(value, width):
    """Formats an int as a binary string of width bits, zero-padded on the left
    Example: b(5, 8) -> '00000101'
    """
    return f'{value:0{width}b}'


def crc24(bits):
    """Computes the 24-bit Mode S CRC (the PI field of a DF17 frame).

    `bits` is a list of 0/1 ints: the 88-bit payload followed by 24 zeros,
    which reserve the place of the parity. The function performs the
    polynomial (modulo-2) division of those bits by the generator and
    returns the 24-bit remainder as an int; that remainder is the parity.
    """
    # Mode S generator polynomial, 25 bits (0x1FFF409), from ICAO Annex 10.
    # It is the same constant as CRC_GENERATOR in opensky/loader.py, which
    # uses it to check the CRC of received frames.
    poly = [1,1,1,1,1,1,1,1,1,1,1,1,1,0,1,0,0,0,0,0,0,1,0,0,1]
    reg = bits[:]                           # copy: the division works in place
    for i in range(len(reg) - 24):
        if reg[i]:                          # leading 1 -> subtract (XOR) the polynomial
            for j in range(len(poly)):
                reg[i + j] ^= poly[j]
    # The last 24 bits are the remainder of the division
    return int(''.join(map(str, reg[-24:])), 2)


def build_df17(icao_hex, me_bits, capability=5):
    """Wraps a 56-bit ME field in a DF17 frame: header, ICAO address and CRC-24.
 
    icao_hex    24-bit ICAO aircraft address as a hex string (e.g. '344157')
    me_bits     ME field as a string of 56 '0'/'1' characters
    capability  CA field. The default, 5, means "Level 2+ transponder,
                airborne", which is the value carried by airborne aircraft,
                so the generated frames look like normal in-flight traffic.

    Returns the 112-bit frame as a list of 14 bytes (ints 0-255).
    """
    if len(me_bits) != 56:
        raise ValueError(f"ME field must have 56 bits, got {len(me_bits)}")

    # First 88 bits: DF (17) | CA | ICAO address | ME
    payload = b(17, 5) + b(capability, 3) + b(int(icao_hex, 16), 24) + me_bits

    # CRC over the payload with 24 zeros in the place of the parity,
    # then appended to the payload to complete the 112 bits
    full_bits = payload + b(crc24([int(x) for x in payload + '0' * 24]), 24)

    # Split the 112 bits into 14 bytes
    return [int(full_bits[i:i+8], 2) for i in range(0, len(full_bits), 8)]