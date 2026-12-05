# Architecture

This document explains how the parts of the testbed fit together: what each side does, the format of
the authentication frames, and how time is handled. The details of each file are in its header.

## Overview

```
                      ┌──────────────────────── TRANSMITTER ────────────────────────┐
 recorded traffic ──► │ loader ─► simulator ─► Sender (TESLA) ─► attacks ─► rf_export │ ──► .raw IQ file
 (OpenSky / capture)  └──────────────────────────────────────────────────────────────┘        │
                                                                                               ▼
                                                              send_at.py ─► hackrf_transfer ─► 868 MHz
                                                                                               │
                      ┌───────────────────────── RECEIVER ──────────────────────────┐          │
 run files  ◄──────── │ decode_tesla ◄─ dump1090 ◄─ convert_tesla ◄─ hackrf_transfer │ ◄────────┘
 (frames, verdicts,   │   └─ Receiver (TESLA), one per aircraft                     │
  latency, clock)     └──────────────────────────────────────────────────────────────┘
        │
        ▼
 analyze_tests / clock_error / plot_latency  ─►  tables and figure
```

The code has three independent layers:

| Layer | Folder | Depends on radio? |
|---|---|---|
| TESLA protocol | `src/tesla/` | No. Pure Python, works on lists of frames and times. |
| Transmitter and receiver | `src/transmitter/`, `src/receiver/` | Yes. They turn frames into IQ samples and back. |
| Analysis | `src/analysis/` | No. Reads the files written by the other two. |

## The transmitter

`src/transmitter/simulator.py` builds one test run, in five steps:

1. **Load the traffic.** `opensky/loader.py` reads an OpenSky `.jsonl` file or one of our own captures and
   returns the messages in a common format. Only the valid DF17 frames (ADS-B, 112 bits, correct CRC) are kept.
2. **Retime the traffic.** The real frames are replayed **in their original order but not at their
   original times**: each real frame gets a time slot of the same length (run duration divided by the number
   of real frames, e.g. 18 ms in PT and 9 ms in LHR). This keeps the mix of messages and the mean rate of the
   recorded traffic, while avoiding two frames on the air at the same time (there is only one transmitter).
3. **Add TESLA.** One `Sender` per aircraft (`tesla/sender.py`) adds the MAC and key frames. They are
   placed in the same slot as the real frame that triggered them.
4. **Add attacks**, if requested (`tesla/forged_messages.py`).
5. **Modulate.** `rf_export.py` encodes each frame with 1090ES pulse position modulation, using the
   external encoder `realtime_adsb_out`, and writes the `.raw` file: signed 8-bit I/Q at 2 Msps, 4 MB per second.

The simulator also writes the commitments file (the `K_0` of every aircraft, given to the receiver in
advance) and the list of transmitted frames with their exact position in the `.raw` file, which the analysis
needs to know what was lost and when each frame was sent.

The simulator is **deterministic**: the same command always produces the same `.raw` file, the same keys and
the same frames. The transmitter and the receiver machines can therefore generate the same files
independently. (The keys are made with a fixed seed. This is for testing only, see `tesla/key_chain.py`.)

`send_at.py` transmits the `.raw` file with `hackrf_transfer`, starting at an agreed time `START`.

## The receiver

`src/receiver/collect_tesla/collect_data_tesla.sh` runs four programs in a pipeline:

| Stage | What it does |
|---|---|
| `hackrf_transfer -r` | captures IQ samples at 868 MHz, 2 Msps (signed 8-bit) |
| `convert_tesla.py` | converts the samples to unsigned 8-bit, the format `dump1090` expects |
| `dump1090 --raw` | demodulates the signal and checks the CRC; prints one `*<hex>;` line per valid frame |
| `decode_tesla.py` | decodes each frame, passes it to the TESLA `Receiver` of its aircraft, prints the verdicts and writes the run files |

`decode_tesla.py` keeps one `Receiver` (`tesla/receiver.py`) per aircraft, created from that aircraft's `K_0`.
The `Receiver` stores the real frames and MACs, rebuilds each key from its three fragments, checks that the key
belongs to the chain, and gives each stored MAC its verdict once the key of its interval is known.

## TESLA parameters

| Parameter | Symbol | Value in the tests | Where |
|---|:-:|---|---|
| Key interval | *T* | 1, 2 or 5 s | `--interval` (simulator and receiver) |
| Disclosure delay | *d* | 2 or 1 intervals | `--delay` (simulator and receiver) |
| Frames per MAC | | 2 | `group_size` / `GROUP_SIZE`, fixed |
| Maximum clock error | *δ* | 0.1 s | `--max-error` (receiver) |
| Key length | | 128 bits | `tesla/key_chain.py` |
| MAC length | | 48 bits | `tesla/frames.py` |

*T* and *d* **must be the same** on both sides. The simulator prints the matching receiver options at the end.

### Timeline

Interval *i* covers the time `[(i−1)T, iT)`, starting at *t* = 0 (the agreed `START`).

- In interval *i*, each MAC is computed with a key derived from the chain key `K_i`.
- `K_i` is disclosed in interval *i + d*: the aircraft sends it after its first real frame of that interval.
- A MAC of interval *i* is accepted only if it arrived early enough that its key could not yet be known,
  even with the worst clock error:

  ```
  t_arrival + δ < (i + d − 1) · T
  ```

  Otherwise the MAC is marked `UNSAFE`. With *d* = 1, a MAC sent in the last *δ* seconds of its interval
  is always marked `UNSAFE`, so about *δ/T* of the legitimate MACs are rejected (5% with *T* = 2 s). This is
  the price of a short delay, and it is measured in the results.

### Behaviours to know when reading the results

- **Key disclosure follows the frames, not a timer.** A key is sent when an aircraft sends its first real
  frame of a new interval. If an aircraft is silent for a whole interval, that key is never sent; the
  receiver derives it from a later key with the one-way function, so nothing is lost.
- **Most `UNVERIFIED` MACs come from frame loss, not from attacks.** The receiver checks each MAC over the last
  two real frames it received from that aircraft. If one of them was lost, the MAC is checked over a different
  pair and does not match. A single `UNVERIFIED` verdict is therefore not evidence of an attack.
- **A lost MAC frame leaves its two frames without a verdict.** A lost key is replaced by the next one
  that arrives complete, but every MAC waiting for it is delayed by at least one interval. This is the
  long tail of the latency.
- **At the end of a run**, the last incomplete group never gets a MAC and the keys of the last *d* intervals
  are never sent, so a few MACs stay `pending`.

## Authentication frames

The MAC and the key fragments are sent as standard 112-bit DF17 frames, so they pass through any
1090ES receiver and are ignored by those that do not know them.

```
 DF17 frame (112 bits)
 ┌──────┬────┬──────────┬──────────────────────────────────────────┬──────────┐
 │ DF=17│ CA │ ICAO (24)│ ME field (56)                            │ CRC (24) │
 └──────┴────┴──────────┴──────────────────────────────────────────┴──────────┘
                         │ TC (5) │ payload (51)                    │

 MAC frame, TC = 25:  │ 25 │ interval index mod 8 (3) │ MAC (48)                         │
 Key frame, TC = 26:  │ 26 │ interval index mod 8 (3) │ fragment 0-2 (2) │ key part (46) │
```

- The aircraft address (ICAO) is the one of the aircraft that sends the frames, so the receiver knows
  which chain to use.
- The MAC is HMAC-SHA256 truncated to 48 bits, with the key `K'_i = F_mac(K_i)` (never `K_i` itself). It
  covers the full interval number (so a MAC cannot be replayed in another interval) and the ICAO address and
  ME field of each of the two frames. The CRC is left out: it only protects against transmission errors.
- A 128-bit key does not fit in one frame: it is split into three fragments of 46 bits (the last one is padded).
- The interval index is sent modulo 8. The receiver recovers the full index from its own clock, which
  works as long as the clocks differ by less than 3 *T*.
- Type codes 25 to 27 are reserved in the ADS-B standard (RTCA DO-260B), so they do not collide with
  existing messages. A deployment would need them to be allocated officially. 


## Time and clocks

TESLA needs the receiver to know, within *δ*, what time it is at the sender.

- **Time origin.** Both sides agree on a start time `START` (Unix seconds), a little in the future.
  `send_at.py` launches the transmission at `START`, and the receiver uses `START` as *t* = 0.
- **Synchronisation.** The transmitter runs an NTP server (`chrony`). Before each run, the receiver measures its
  offset to the transmitter with `sntp` (`ntp_clock.py`), without changing its own system clock, and ties that
  offset to its **monotonic** clock, which never jumps. A second measurement after the run shows how much the
  two clocks drifted apart.
- **Checking the assumption.** After a run, `analysis/clock_error.py` compares, for every frame, the time
  it was recorded with the time it was sent (its position in the `.raw` file). The error must stay above
  −*δ* (otherwise a late MAC could have been accepted). In the tests the error was always positive
  (minimum +14 ms), because of the delay of the receiver pipeline (USB, and `dump1090`, which processes the
  signal in blocks of about 65 ms). A positive error is the safe direction: it can only turn more MACs into
  `UNSAFE`, never accept a late one.
