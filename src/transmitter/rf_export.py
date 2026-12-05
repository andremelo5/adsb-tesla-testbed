# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/transmitter/rf_export.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: RF layer of the transmitter. Modulates ADS-B frames into IQ
#          samples (1090ES pulse position modulation), places them in time
#          and writes the .raw file that the HackRF One transmits with
#          hackrf_transfer.
#
# Used by: transmitter/simulator.py  export_raw()
#
# Output format (.raw): interleaved I/Q pairs of signed 8-bit samples at
#   SAMPLE_RATE = 2 Msps, the format expected by `hackrf_transfer -t`.
#   2 bytes per sample, so 1 s of signal = 4 MB.
#
# Modulation (done by the external encoder, ADSBLowLevelEncoder):
#   - Each bit lasts 1 us and has two halves of 0.5 us: pulse in the first
#     half = 1, pulse in the second half = 0. At 2 Msps each half is exactly
#     one sample.
#   - A pulse is I = Q = 127 and silence is I = Q = 0 (on-off keying).
#   - One modulated frame = 304 samples (152 us):
#       16 us silence | 8 us preamble | 112 us data (112 bits) | 16 us silence
#
# Timing (the "slot"):
#   Each group of frames gets a time slot of slot_s seconds. The simulator
#   gives every real frame the same slot, and the MAC / key frames sent after
#   it share that slot. The frames of a group are spread at equal distances:
#   each frame is followed by the same amount of silence, so that the group
#   fills the slot. For example, a 18 ms slot with 3 frames (1 real + 2
#   authentication) puts the frames 6 ms apart.
#   - If the frames do not fit in the slot, no silence is added and the
#     slot becomes longer.
#   - Sample counts are rounded down, so each slot can be a few samples
#     (microseconds) shorter than slot_s.
#   Neither case affects the analysis: export_raw() returns the exact
#   position of every frame, which the simulator saves in sent_*_pos.csv.
#
# External code: the encoder is loaded from external/realtime_adsb_out
#   (GPL-3.0). Because this module uses it, the repository is distributed
#   under a GPL-3.0-compatible license.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import os
import sys
external_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../external/realtime_adsb_out"))
sys.path.append(external_path)

from ADSBLowLevelEncoder import ADSBLowLevelEncoder

# Sample rate of the .raw file; must match hackrf_transfer -s 2000000
SAMPLE_RATE = 2_000_000

class IQExporter:
    """Turns ADS-B frames (lists of bytes) into IQ samples."""
 
    def __init__(self):
        self.encoder = ADSBLowLevelEncoder()
 
    def frames_to_iq(self, frames, slot_s):
        """Modulates one group of frames into a slot of `slot_s` seconds.

        frames  list of frames of the group (each a list of 14 bytes)
        slot_s  total duration of the slot, in seconds

        Each frame is followed by the same amount of silence, so that the
        frames plus silences fill the slot (see "Timing" in the header).

        Returns (iq, starts):
          iq      the IQ bytes of the whole slot
          starts  for each frame, the sample where its preamble starts,
                  relative to the start of the slot
        """
        modulated = [self.encoder.frame_1090es_ppm_modulate_IQ(f, []) for f in frames]
        frame_samples = sum(len(m) // 2 for m in modulated)      # I and Q: 2 bytes per sample

        # Silence left in the slot, split equally after each frame
        silence_samples = max(0, int(SAMPLE_RATE * slot_s) - frame_samples) // len(frames)
        padding = bytes(2 * silence_samples)

        pause_samples = self.encoder._len_pause_IQ // 2          # silence before each preamble
        iq, starts = bytearray(), []
        for m in modulated:
            starts.append(len(iq) // 2 + pause_samples)
            iq += m
            iq += padding
        return iq, starts
 
 
def export_raw(raw_path, frame_groups, slot_s):
    """Writes the .raw IQ file to be transmitted.

    raw_path      output file
    frame_groups  iterable of groups, each a list of frames (a real frame
                  followed by its authentication frames, if any)
    slot_s        duration of the slot of each group, in seconds

    Returns the position of every frame in the file, in transmission order:
    the sample where its preamble starts. The frame goes on the air
    position / SAMPLE_RATE seconds after the first sample is transmitted.
    """
    exporter = IQExporter()
    positions, offset = [], 0
    with open(raw_path, "wb") as f:
        for frames in frame_groups:
            iq, starts = exporter.frames_to_iq(frames, slot_s)
            positions += [offset + s for s in starts]
            offset += len(iq) // 2
            f.write(iq)
    return positions
 
 