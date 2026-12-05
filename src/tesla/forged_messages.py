# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/forged_messages.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: The two attacks used to test the receiver. Both are injected
#          into the transmitted stream by the simulator, so they go over the
#          air like any other frame:
#
#   Forged frame (--forge N, test "forged")
#     The attacker inserts a modified copy of a real frame (same aircraft,
#     valid CRC) but cannot compute the MAC, because the MAC key is still
#     secret. The legitimate MAC is then checked over a group that contains
#     the forged frame and does not match.
#     Expected verdict: UNVERIFIED.
#
#   Late MAC (--late-mac N, test "unsafe")
#     The attacker waits until a chain key K_i has been disclosed, then
#     forges two frames and computes a correct MAC for them with K_i. The
#     MAC is valid, so it would be accepted if it were checked; it is
#     stopped only by the safety condition, because it arrives after K_i
#     became public.
#     Expected verdict: UNSAFE.
#
#   In both cases no forged frame may ever be marked AUTHENTIC.
#
# Used by: transmitter/simulator.py  (--forge, --late-mac)
#          analysis/analyze_tests.py counts each attack as detected, lost
#                                    (a frame of the attack was not
#                                    received) or accepted
#
# How a frame is forged (forge):
#   One bit of the ME field is flipped and the CRC is recomputed. The CRC is
#   public (it has no key), so anyone can make a modified frame that every
#   receiver accepts as valid. The flipped bits (30 and 29, counted from the
#   least significant bit of the 56-bit ME) are always after the 5-bit
#   Type Code, so the forged frame keeps the same message type and only its
#   content changes.
#
# Placement: the attacks are spread evenly over the run, never at the very
#   start or end. Both functions modify the list of groups in place.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


from tesla.adsb_frames import b, build_df17
from tesla.frames import AUTH_TC, INDEX_BITS, TAG_BITS, compute_mac

def forge(real, bit=30):
    """
    Returns a forged copy of a real DF17 frame.

    real  the real frame (14 bytes)
    bit   bit of the ME field to flip, counted from its least significant bit

    The copy keeps the aircraft (ICAO address) and the capability of the
    real frame, has one bit of the ME field flipped and a valid CRC.
    """
    me = int.from_bytes(bytes(real[4:11]), "big") ^ (1 << bit)
    return build_df17(bytes(real[1:4]).hex(), format(me, "056b"), capability=real[0] & 7)


def inject_forgeries(groups, n):
    """
    Forged-frame attack: injects n forged frames, spread over the run.

    groups  list of (t, aircraft, frames) from sender.with_auth()
    n       number of attacks; must be smaller than the number of MAC frames
            in the run (otherwise step = 0 and all land in the same group)

    Picks n groups that end with a legitimate MAC frame and inserts, right
    before that MAC, a forged copy of the group's real frame. The receiver
    then pairs the MAC with [real frame, forged frame] instead of the two
    frames it was computed over, so the MAC does not match: UNVERIFIED.
    The receiver cannot tell which frame of the group was forged, so the
    whole group is rejected.
    """
    with_mac = [fr for _, _, fr in groups if fr[-1][4] >> 3 == AUTH_TC]
    step = len(with_mac) // (n + 1)     # evenly spaced, away from both ends
    for j in range(n):
        frames = with_mac[step * (j + 1)]
        frames.insert(-1, forge(frames[0]))     # just before the MAC frame


def inject_late_mac(groups, chains, n, interval_s=1, delay=3):
    """
    Late-MAC attack: n forged groups with a valid MAC made from a disclosed key.

    groups      list of (t, aircraft, frames) from sender.with_auth()
    chains      dict ICAO -> key chain (the attacker learns K_i when it is
                disclosed; the simulator reads it from the chain directly)
    n           number of attacks
    interval_s  interval length T, in seconds
    delay       how many intervals back the attacked key is. The simulator
                passes d + 1 (d = disclosure delay), so K_i was disclosed in
                the previous interval and is certainly public.

    For each attack, after a group that ends with a legitimate MAC, appends:
    two forged frames (bits 30 and 29 flipped) and a MAC frame of interval i
    computed over them with the real K_i. The legitimate MAC has just emptied
    the receiver's buffer, so the receiver pairs the attacker's MAC with
    exactly the two forged frames: the tag is correct, but the MAC arrives
    after K_i was disclosed and the safety condition marks it UNSAFE.

    `delay` must be between 2 and 4: the receiver recovers the interval from
    a 3-bit index, which only reaches 4 intervals back. So this attack
    supports disclosure delays d from 1 to 3.
    """
    assert 2 <= delay <= 4, f"late-MAC delay {delay} out of range: needs 2 <= d + 1 <= 4"
    # Groups that end with the legitimate MAC (so the receiver's buffer is
    # empty and the attack does not disturb the next legitimate MAC), late
    # enough in the run for K_{current - delay} to exist
    candidates = [(t, ac, fr) for t, ac, fr in groups
                  if fr[-1][4] >> 3 == AUTH_TC and t >= (delay + 1) * interval_s]
    step = len(candidates) // (n + 1)   # evenly spaced, away from both ends

    for j in range(n):
        t, ac, frames = candidates[step * (j + 1)]
        i = int(t // interval_s) + 1 - delay           # interval whose key is public
        f1, f2 = forge(frames[0], 30), forge(frames[0], 29)
        
        # Correct MAC over the two forged frames, with the disclosed K_i
        tag = compute_mac(chains[ac.icao][i], i, [bytes(f1), bytes(f2)], TAG_BITS)
        me_bits = b(AUTH_TC, 5) + b(i & ((1 << INDEX_BITS) - 1), INDEX_BITS) + b(tag, TAG_BITS)
        frames += [f1, f2, build_df17(ac.icao, me_bits, capability=frames[0][0] & 7)]