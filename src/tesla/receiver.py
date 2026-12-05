# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/receiver.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: TESLA receiver of one aircraft. Buffers the real frames and the
#          MAC frames, rebuilds the disclosed keys from their fragments,
#          checks that each key belongs to the chain and, once the key of an
#          interval is known, gives every buffered MAC a verdict:
#
#            authentic   the MAC matches the frames it covers
#            unverified  the MAC does not match (see "Reading the verdicts")
#            unsafe      the MAC arrived when its key could already be public,
#                        so it is rejected without being checked
#
#          A MAC that never gets its key keeps no verdict ("pending").
#
# Used by: receiver/collect_tesla/decode_tesla.py  one Receiver per aircraft,
#          created from the commitment K_0 in the commitments file
#
# Time: `t` is the arrival time of each frame in seconds, on the same time
#   origin as the sender (interval 1 starts at t = 0). In the testbed this
#   origin is the agreed START time, with the receiver clock synchronised to
#   the sender by NTP (receiver/collect_tesla/ntp_clock.py).
#
# Safety condition (RFC 4082, Section 3.5):
#   K_i is disclosed at the start of interval i + d, i.e. at sender time
#   (i + d - 1) * T. A MAC of interval i can only be trusted if it arrived
#   before that moment, even in the worst case of clock error:
#
#       t_arrival + max_error < (i + d - 1) * T
#
#   Otherwise an attacker could have learned K_i and forged the MAC, so the
#   MAC is marked unsafe. max_error (delta) is the maximum error of the
#   receiver clock relative to the sender (0.1 s in the tests).
#
# Reading the verdicts:
#   - The MAC covers the last `group_size` real frames received from that
#     aircraft before it. If one of those frames was lost over the air, the
#     MAC is checked over a different set of frames and does not match, so
#     the group is unverified. Over the air, most unverified MACs come from
#     frame loss, not from forgeries.
#   - If the MAC frame itself is lost, the frames of its group are pushed out
#     of the buffer by the next group and never get a verdict.
#   - If some key frames are lost, the next complete key is enough: older
#     keys are derived from it with F (key_of_interval).
#
# Known limitation: key frames are not authenticated until the key is
#   complete. An attacker can send a fake fragment that corrupts the rebuilt
#   key; that key then fails verify_key and is ignored. No forged MAC is ever
#   accepted, but authentication is delayed until the next valid key
#   (a denial of service inherent to TESLA's delayed disclosure).
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================



from tesla.frames import (INDEX_BITS, TAG_BITS, FRAG_BITS, CHUNK_BITS, AVAILABLE_BITS, KEY_FRAGMENTS, DISCLOSURE_DELAY, compute_mac)
from tesla.key_chain import F, KEY_BYTES, verify_key


def me_field(frame):
    """
    Returns the 51 TESLA bits of a MAC or key frame as an int.

    These are the ME field (bytes 4 to 10 of the frame, 56 bits) without
    its first 5 bits, the Type Code.
    """
    return int.from_bytes(frame[4:11], "big") & ((1 << AVAILABLE_BITS) - 1)


class Receiver:
    """
    TESLA receiver of one aircraft.

    commitment  K_0 of the aircraft's chain, received in advance over an
                authenticated channel (the commitments_*.json file)
    interval_s  interval length T, in seconds
    group_size  number of real frames covered by one MAC (default 2)
    delay       disclosure delay d, in intervals
    max_error   maximum clock error relative to the sender, in seconds
                (delta in the safety condition)

    interval_s, group_size and delay must match the Sender.

    on_normal, on_mac and on_key are called by the decoder for each frame of
    this aircraft. on_mac and on_key return a list of verdict events
    (empty if there is none), each a tuple:

        (status, interval, frame_times, t_verdict, key_interval, t_mac)

        status        'authentic', 'unverified' or 'unsafe'
        interval      interval i of the MAC
        frame_times   arrival times of the real frames covered by the MAC
        t_verdict     time at which the verdict was reached
        key_interval  index of the last trusted key at that moment
        t_mac         arrival time of the MAC frame (identifies the MAC)

    The authentication latency of a frame is t_verdict - its arrival time.
    """
 
    def __init__(self, commitment, interval_s, group_size=2, delay=DISCLOSURE_DELAY,
                 max_error=0.0):
        self.interval_s = interval_s
        self.group_size = group_size
        self.delay = delay
        self.max_error = max_error
 
        self.known_key = commitment    # last authenticated key (starts as K_0)
        self.known_index = 0           # its interval
        self.recent = []               # last real frames, (frame, arrival time)
        self.pending = []              # MACs waiting for their key: (interval, tag, frames, frame_times, t_mac)
        self.fragments = {}            # key interval -> {fragment number: chunk}


    def interval_at(self, t):
        """Interval number at time t: interval 1 starts at t = 0 (as in Sender)."""
        return int(t // self.interval_s) + 1


    def resolve(self, index, around):
        """
        Recovers the full interval number from its low INDEX_BITS bits.

        Returns the interval closest to `around` whose low bits are `index`:
        with 3 bits, a value between around - 4 and around + 3. This is
        correct while the frame is less than 4 intervals away from the
        interval expected by the receiver clock.
        """
        size = 1 << INDEX_BITS
        return around + (index - around + size // 2) % size - size // 2
 
    def key_of_interval(self, i):
        """K_i, derived from the last trusted key by applying F
        (known_index - i) times. Requires i <= known_index."""
        k = self.known_key
        for _ in range(self.known_index - i):
            k = F(k)
        return k


    def on_normal(self, frame, t):
        """Real (non-TESLA) frame received at time t

        Kept in a buffer of the last `group_size` frames, which the next MAC
        frame will cover. The arrival time is kept to measure the
        authentication latency.
        """
        self.recent.append((frame,t))
        self.recent = self.recent[-self.group_size:]


    def on_mac(self, frame, t):
        """
        MAC frame (TC 25) received at time t

        1. Recovers the interval i of the MAC from its 3-bit index.
        2. Takes the buffered real frames as the group this MAC covers.
        3. Applies the safety condition: if K_i may already be public, the
           MAC is rejected at once (unsafe event).
        4. Otherwise stores the MAC until K_i is disclosed.
        """
        field = me_field(frame)
        i = self.resolve(field >> TAG_BITS, self.interval_at(t))
        tag = field & ((1 << TAG_BITS) - 1)

        # The group is whatever real frames were buffered; the buffer restarts
        group, self.recent = self.recent, []
        frames = [f for f, _ in group]
        times  = [ft for _, ft in group]    

        # Safety condition: K_i is disclosed at the start of interval i + delay
        # (sender time). We must be sure it was still secret when the MAC arrived
        disclosure_time = (i + self.delay - 1) * self.interval_s
        if i <= self.known_index or t + self.max_error >= disclosure_time:
            return [("unsafe", i, times, t, self.known_index, t)]

        self.pending.append((i, tag, frames, times, t))
        return []


    def on_key(self, frame, t):
        """
        Key frame (TC 26) received at time t.

        1. Stores the fragment under the interval j of its key (expected to
           be about d intervals before the current one).
        2. When the 3 fragments of K_j are in, rebuilds the key.
        3. Checks that K_j belongs to the chain (verify_key against the last
           trusted key); old or invalid keys are ignored.
        4. A valid K_j becomes the new trusted key, and every pending MAC of
           an interval <= j gets its verdict.

        Returns the verdict events (possibly an empty list)
        """
        field = me_field(frame)
        j = self.resolve(field >> (FRAG_BITS + CHUNK_BITS), self.interval_at(t) - self.delay)
        frag = (field >> CHUNK_BITS) & ((1 << FRAG_BITS) - 1)
        chunk = field & ((1 << CHUNK_BITS) - 1)

        got = self.fragments.setdefault(j, {})
        got[frag] = chunk
        if len(got) < KEY_FRAGMENTS:
            return []   # key still incomplete

        # All fragments received: join the 3 x 46 bits and drop the
        # 10 padding zeros at the end (see frames.key_frames)
        del self.fragments[j]
        total_bits = KEY_FRAGMENTS * CHUNK_BITS
        value = 0
        for f in range(KEY_FRAGMENTS):
            value = (value << CHUNK_BITS) | got[f]
        key = (value >> (total_bits - KEY_BYTES * 8)).to_bytes(KEY_BYTES, "big")

        if j <= self.known_index or not verify_key(key, j, self.known_key, self.known_index):
            return []   # old or invalid key: ignored

        # Valid key: it becomes the new reference and it opens the pending MACs
        self.known_key, self.known_index = key, j
        return self._check_pending(t)


    def _check_pending(self, t_now):
        """
        Gives a verdict to every pending MAC whose key is now known.

        For each MAC of interval i <= known_index, recomputes the MAC of its
        frames with K_i and compares it with the received tag: equal ->
        authentic, different -> unverified. MACs of later intervals stay
        pending. Returns the verdict events, all with t_verdict = t_now.
        """
        events, still_pending = [], []
        for i, tag, frames, times, t_mac in self.pending:
            if i > self.known_index:
                still_pending.append((i, tag, frames, times, t_mac))
                continue
            expected = compute_mac(self.key_of_interval(i), i, frames, TAG_BITS)
            status = "authentic" if expected == tag else "unverified"
            events.append((status, i, times, t_now, self.known_index, t_mac))
        self.pending = still_pending
        return events