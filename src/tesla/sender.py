# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/sender.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: TESLA sender. For each aircraft, decides which authentication
#          frames to add to its stream of real ADS-B frames:
#            - a MAC frame (TC 25) after every `group_size` real frames
#            - the key frames (TC 26) that disclose K_{i-d} when a new
#              interval i starts
#          The real frames are never changed: authentication is carried
#          only by extra frames, so legacy receivers keep working.
#
# Used by: transmitter/simulator.py  one Sender per aircraft, through with_auth()
#
# Timeline (interval length T = interval_s, disclosure delay d = delay):
#
#   time     0          T          2T         3T
#            |-- i = 1 --|-- i = 2 --|-- i = 3 --|-- ...
#
#   - Interval i covers [(i-1)T, iT) and uses chain key K_i to compute MACs.
#     K_0 is the commitment, known to the receivers in advance, so it is
#     never used for a MAC.
#   - K_i is disclosed in interval i + d. With d = 2, K_1 is disclosed
#     during interval 3, K_2 during interval 4, and so on.
#
# Order of the frames sent for each real frame of an aircraft:
#
#   real frame -> [3 key frames, if a new interval started]
#              -> [MAC frame, if the group is now complete]
#
# Behaviours worth knowing when reading the results:
#   - Disclosure is driven by the real frames, not by a timer: keys are sent
#     when a frame arrives in a new interval. If an aircraft sends nothing for
#     a whole interval, that key is never sent and only the most recent one
#     (i - d) is. This is harmless: the receiver derives any older key from a
#     newer one with F (key_chain.verify_key).
#   - A group may start in one interval and end in the next. The MAC uses the
#     key of the interval in which the group is completed (when the MAC frame
#     is sent).
#   - At the end of a run, the last incomplete group never gets a MAC and the
#     keys of the last d intervals are never disclosed, so those frames stay
#     without verdict ("pending" in the analysis).
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


from tesla.frames import (INDEX_BITS, TAG_BITS, DISCLOSURE_DELAY,compute_mac, auth_frame, key_frames)


class Sender:
    """
    TESLA sender of one aircraft

    icao        ICAO address of the aircraft (hex string); also goes in the
                authentication frames, so the receiver knows whose they are
    chain       key chain [K_0, K_1, ..., K_N] from key_chain.make_chain();
                interval i uses K_i
                K_0  is never used to compute a MAC
    interval_s  interval length T, in seconds
    group_size  number of real frames covered by one MAC (default 2)
    delay       disclosure delay d, in intervals (K_i is sent in interval i + d)
    index_bits, tag_bits
                sizes of the MAC frame fields (defaults from frames.py)

    The receiver must use the same interval_s, group_size and delay.
    """
 
    def __init__(self, icao, chain, interval_s, group_size=2, delay=DISCLOSURE_DELAY,
                 index_bits=INDEX_BITS, tag_bits=TAG_BITS):
        self.icao = icao
        self.chain = chain
        self.interval_s = interval_s
        self.group_size = group_size
        self.delay = delay
        self.index_bits = index_bits
        self.tag_bits = tag_bits
        self.pending = []       # real frames of the current group (no MAC yet)
        self.last_disclosed = 0     # index of the last key sent (K_0 is already public)
 
    def interval_at(self, t):
        """Interval number at time t (interval 1 starts at t = 0)."""
        return int(t // self.interval_s) + 1

 
    def on_message(self, frame, t):
        """
        Handles one real frame of this aircraft, sent at time t (seconds).

        Returns the authentication frames to transmit right after it:
          - 3 key frames disclosing K_{i-d}, if interval i - d has not been
            disclosed yet (i.e. a new interval started)
          - 1 MAC frame, if this frame completes a group of `group_size`
          - nothing (empty list) otherwise

        Raises ValueError when t is beyond the last key of the chain: a new
        chain (with a new commitment) would be needed.
        """
        i = self.interval_at(t)
        if i >= len(self.chain):
            raise ValueError("TESLA chain end: a new chain is needed")

        out = []

        # KEY disclosure: K_{i-d} becomes public in interval i
        if i - self.delay > self.last_disclosed:
            self.last_disclosed = i - self.delay
            out += key_frames(self.icao, self.last_disclosed, self.chain[self.last_disclosed])


        # MAC: once the group is complete, authenticate it with K_i
        self.pending.append(frame)
        if len(self.pending) >= self.group_size:
            tag = compute_mac(self.chain[i], i, self.pending, self.tag_bits)
            self.pending = []
            out.append(auth_frame(self.icao, i, tag, self.index_bits, self.tag_bits))

        
        return out
 
 
def with_auth(stream, senders):
    """
    Adds the authentication frames to a stream of real frames.

    stream   iterable of (t, aircraft, frames), as produced by
             transmitter/simulator.py; `aircraft` only needs an `.icao`
             attribute and `frames` is the list of real frames sent at t
    senders  dict ICAO -> Sender (one per aircraft)

    Yields (t, aircraft, frames) where `frames` now has, after each real
    frame, the key and MAC frames returned by that aircraft's Sender.
    """
    for t, aircraft, frames in stream:
        extra = []
        for frame in frames:
            extra.append(frame)
            extra += senders[aircraft.icao].on_message(frame, t)
        yield t, aircraft, extra






