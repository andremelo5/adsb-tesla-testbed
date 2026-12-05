# adsb-tesla-testbed

**TESLA broadcast authentication in legacy ADS-B (1090ES) frames, tested over the air with two HackRF One radios.**

This repository contains the code, the test procedure and the results of the paper
*A study on TESLA-based authentication in Legacy ADS-B using Software Defined Radios*
(André Melo, University of Coimbra, Department of Informatics Engineering). <!-- TODO: add the reference / DOI when published -->

---

## Contents

- [The problem](#the-problem)
- [What this repository does](#what-this-repository-does)
- [Main results](#main-results)
- [How TESLA works here](#how-tesla-works-here)
- [Repository layout](#repository-layout)
- [Installation](#installation)
- [Quick start: a full run without radios](#quick-start-a-full-run-without-radios)
- [Running the tests of the paper](#running-the-tests-of-the-paper)
- [Data that is not included](#data-that-is-not-included)
- [Documentation](#documentation)
- [License](#license)
- [Use of AI](#use-of-ai)
- [Acknowledgements](#acknowledgements)

---

## The problem

Aircraft broadcast their identity, position and velocity with ADS-B (Automatic Dependent
Surveillance–Broadcast). The messages are sent in clear text and are **not authenticated**:
a receiver cannot tell whether a message really comes from the aircraft it claims to be.
Anyone with a low-cost software-defined radio can therefore transmit false aircraft.

**TESLA** (Timed Efficient Stream Loss-tolerant Authentication, RFC 4082) is a broadcast
authentication protocol that only needs symmetric cryptography and loosely synchronised clocks.
The most recent proposals for ADS-B use TESLA, but they send the extra data in a *phase overlay*,
a second channel that requires new transponders and receivers. This repository studies the
alternative: **TESLA in the legacy 1090ES frames that aircraft already send**, with the MACs and
the keys carried in frames of their own, so that existing equipment can transmit and receive them.

## What this repository does

It is a complete testbed, from recorded traffic to the result tables:

```
 recorded ADS-B traffic                                  TRANSMITTER (Raspberry Pi + HackRF One)
 (OpenSky, or our own capture)  ──►  simulator.py  ──►  .raw IQ file  ──►  send_at.py  ──► 868 MHz
                                     adds TESLA MAC                         (starts at an
                                     and key frames,                         agreed time)
                                     and attacks                                  │
                                                                                  │ over the air
                                                                                  ▼
 analysis/  ◄──  run files  ◄──  decode_tesla.py ◄── dump1090 ◄── convert_tesla.py ◄── hackrf_transfer
 tables, figure  (frames, verdicts,  TESLA verification                   RECEIVER (laptop + HackRF One)
                  latency, clock)    in real time
```

1. **Sender** (`src/tesla/sender.py`): one key chain per aircraft. Every two real frames get a MAC frame,
   and every interval the key of an earlier interval is disclosed in three key frames.
2. **Transmitter** (`src/transmitter/`): replays recorded real traffic with TESLA added, modulates it
   into IQ samples and transmits it with a HackRF One at an agreed start time.
3. **Receiver** (`src/receiver/collect_tesla/`): a second HackRF One captures the signal, `dump1090`
   demodulates it, and `decode_tesla.py` verifies each MAC in real time and records every frame and verdict.
4. **Analysis** (`src/analysis/`): compares what was sent with what was received and produces the
   tables and the latency figure of the paper.

The signal is transmitted at **868 MHz**, not at the ADS-B frequency of 1090 MHz, so that the test
frames never reach real aircraft or air traffic control receivers.

## Main results

Real traffic from two areas was replayed for 120 s: around Portugal (**PT**, light traffic) and around
London Heathrow (**LHR**, dense traffic). Three configurations of the key interval *T* and the
disclosure delay *d* were tested over the air, three times each:

| Configuration | Key interval *T* | Disclosure delay *d* |
|:-:|:-:|:-:|
| A | 1 s | 2 intervals |
| B | 2 s | 1 interval |
| C | 5 s | 1 interval (the interval of the current IETF draft) |

- **Security:** no forged frame and no late MAC was ever accepted.
- **Loss amplification:** about 13% of the frames were lost over the air, but this reduced the authenticated
  real frames by about a third, because a frame is authenticated only if its MAC frame, the other frame
  of its group and a key that verifies it all arrive.
- **Channel cost:** the MAC and key frames add **78% to 209%** more frames to the channel.
- **Latency:** with *T* ≤ 2 s, 95% of the frames are authenticated within the 7 s limit used in air traffic
  surveillance. With *T* = 5 s, 6% to 8% of the frames take more than 10 s, because a lost key delays
  authentication by at least one more interval.

![Authentication latency over the air](data/tests/results/latency.png)

All the numbers are in [`data/tests/results/`](data/tests/results/) (CSV files and the LaTeX tables of the paper).

## How TESLA works here

TESLA authenticates broadcast messages with a symmetric key that is **disclosed only after the messages
it protects were sent**. When the key is published it is too late for an attacker to use it, because the
receiver rejects any MAC that arrives after its key could have been known.

1. **Key chain.** Each aircraft creates a chain of keys `K_N → K_{N-1} → … → K_0` with a one-way function
   (`K_i = F(K_{i+1})`, SHA-256 truncated to 128 bits). `K_0`, the *commitment*, is given to the receivers
   in advance (in the tests, the `commitments.json` file).
2. **MACs.** Time is divided into intervals of length *T*. In interval *i* the aircraft computes a MAC of
   every group of two frames with a key derived from `K_i` (HMAC-SHA256, truncated to 48 bits) and sends it
   in a MAC frame.
3. **Key disclosure.** `K_i` is sent *d* intervals later. The receiver checks it by hashing it back to the
   last key it trusts, and then checks the stored MACs of interval *i*.
4. **Safety condition.** A MAC is accepted only if it was received while its key was still secret, taking
   into account the maximum clock error *δ* (0.1 s in the tests).

Each MAC ends with one of these verdicts:

| Verdict | Meaning |
|---|---|
| `AUTHENTIC` | The MAC is correct and arrived in time. |
| `UNVERIFIED` | The MAC does not match the frames received (a forged frame, or a frame of the group was lost). |
| `UNSAFE` | The MAC arrived after its key could have been disclosed, so it cannot be trusted. |
| pending | The MAC was received, but no key arrived to verify it before the end of the run. |

### Authentication frames

The MACs and the keys are carried in standard 112-bit DF17 frames, with type codes that are not used
by ADS-B messages (`src/tesla/frames.py`):

| Frame | Type code | Content of the 56-bit ME field (after the 5-bit type code) |
|---|:-:|---|
| MAC | 25 | 3-bit interval index + 48-bit MAC |
| Key | 26 | 3-bit interval index + 2-bit fragment number + 46-bit part of the key (a 128-bit key needs 3 frames) |

Legacy receivers ignore these frames, so the real ADS-B messages are not changed in any way.

## Repository layout

```
src/
├── tesla/                         TESLA protocol (no radio code)
│   ├── key_chain.py               one-way key chain, F and F_mac, key verification
│   ├── frames.py                  MAC and key frames (type codes 25 and 26), MAC computation
│   ├── sender.py                  Sender: adds MAC and key frames to the frames of one aircraft
│   ├── receiver.py                Receiver: stores MACs, verifies keys and gives the verdicts
│   ├── adsb_frames.py             DF17 frame helpers (CRC, fields)
│   └── forged_messages.py         attacks: forged frames and late MACs
├── transmitter/
│   ├── simulator.py               builds the .raw IQ file of a run (real traffic + TESLA + attacks)
│   ├── rf_export.py               modulation of the frames into IQ samples (2 Msps)
│   └── send_at.py                 transmits a .raw file with the HackRF One at an agreed time
├── receiver/
│   ├── collect_tesla/             receiver of the test runs
│   │   ├── collect_data_tesla.sh  hackrf_transfer → convert_tesla.py → dump1090 → decode_tesla.py
│   │   ├── convert_tesla.py       signed → unsigned 8-bit IQ samples, the format dump1090 expects
│   │   ├── decode_tesla.py        decoding, TESLA verification in real time, run files
│   │   └── ntp_clock.py           offset between the receiver and the sender clocks (NTP)
│   └── collect_real_data/         capture of real ADS-B traffic at 1090 MHz (no TESLA)
│       ├── collect_raw_data.sh
│       └── raw_data.py
├── opensky/
│   ├── fetch_opensky.py           download of the PT and LHR datasets (needs OpenSky access)
│   └── loader.py                  reads OpenSky files and our own captures
└── analysis/
    ├── analyze_tests.py           result tables of the paper (CSV and LaTeX)
    ├── clock_error.py             clock error, frame by frame
    └── plot_latency.py            latency figure
external/
├── dump1090/                      demodulator (BSD license)
└── realtime_adsb_out/             ADS-B IQ encoder used by rf_export.py (GPL-3.0)
data/
├── real_adsb_data/                two short captures of real traffic, made with collect_raw_data.sh
└── tests/results/                 results of all the test runs of the paper
docs/                              detailed documentation (see below)
```

## Installation

In the paper, the receiver ran on macOS and the transmitter on a Raspberry Pi.

**Software**

- Python 3.9 or later.
- The HackRF tools (`hackrf_transfer`, `hackrf_info`). macOS: `brew install hackrf`; Debian / Raspberry Pi OS: `sudo apt install hackrf`.
- A C compiler and `make`, to build `dump1090`.
- To build dump1090: `librtlsdr` and `pkg-config` (macOS: `brew install librtlsdr pkg-config`; Debian: `sudo apt install librtlsdr-dev pkg-config`).
- For the over-the-air runs: `sntp` on the receiver and `chrony` on the transmitter (clock synchronisation).
- Optional: `pv`, to play a `.raw` file at the real rate without radios (macOS: `brew install pv`).

**Hardware** (only for the over-the-air runs)

- Two HackRF One devices, each with an antenna for 868 MHz (1090 MHz to capture real traffic).
- A computer for each one. In the paper: a Raspberry Pi as transmitter and a laptop as receiver, on the same network.

**Steps**

```bash
git clone https://github.com/andremelo5/adsb-tesla-testbed.git
cd adsb-tesla-testbed

python3 -m venv .venv
source .venv/bin/activate
pip install -e .                 # installs pyModeS, numpy and matplotlib

cd external/dump1090 && make && cd ../..
```

The installation must be **editable** (`-e`). It adds `src/` to the Python path, so that
`import tesla.sender` works from any folder. To download the OpenSky data, install the optional
dependency as well: `pip install -e ".[opensky]"`.

## Quick start: a full run without radios

This runs the whole chain on one computer, with no HackRF: the transmitter writes the signal to a
file, and the receiver reads the file at the speed of the radio, as if it came from the antenna.
It uses one of our own captures of real traffic (`data/real_adsb_data/raw_data.txt`), so it needs
no OpenSky access. It takes about 30 s.

```bash
source .venv/bin/activate
mkdir -p runs && cd runs

# 1. Transmitter: 30 s of real traffic with TESLA (T = 1 s, d = 2) -> quick.raw (120 MB)
python ../src/transmitter/simulator.py --duration 30 \
    --out quick.raw --sent sent_quick.txt --commitments commitments_quick.json

# 2. Receiver: play quick.raw at 4 MB/s (2 Msps) through the receiver pipeline
pv -q -L 4000000 quick.raw \
  | python -u ../src/receiver/collect_tesla/convert_tesla.py \
  | (cd ../external/dump1090 && ./dump1090 --ifile - --raw) \
  | python -u ../src/receiver/collect_tesla/decode_tesla.py \
        "$PWD/quick_rx.txt" commitments_quick.json --interval 1 --delay 2
```

The terminal shows each frame received, coloured by aircraft, and each MAC verdict
(`AUTHENTIC`, `UNVERIFIED` or `UNSAFE`). Without losses, every MAC is `AUTHENTIC`.
The receiver writes four files next to `quick_rx.txt`:

| File | Content |
|---|---|
| `quick_rx.txt` | the terminal output, without colours |
| `quick_rx_frames.csv` | every frame received, with its time |
| `quick_rx_latency.csv` | every MAC verdict, with the authentication latency of each frame |
| `quick_rx_config.json` | the parameters of the run |

`runs/` is not tracked by git, and the `.raw` files are ignored everywhere (they are large).
To try an attack, add `--forge 5` (forged frames, expected `UNVERIFIED`) or `--late-mac 5`
(late MACs, expected `UNSAFE`) to the simulator command.

## Running the tests of the paper

Each test run has three steps. The full commands, file names and settings are in
[`docs/tests_over_the_air.md`](docs/tests_over_the_air.md) and [`docs/tests_offline.md`](docs/tests_offline.md).

1. **Prepare the run** (any computer): `simulator.py` creates the `.raw` file, the commitments of the
   aircraft (`K_0`) and the list of transmitted frames. The receiver must know the commitments before the run.
2. **Transmit and receive.** Both sides agree on a start time `START`, a little in the future:
   - receiver: `src/receiver/collect_tesla/collect_data_tesla.sh` asks for the settings, the `START` and the
     address of the transmitter. It measures the clock offset to the transmitter by NTP and starts listening;
   - transmitter: `python3 src/transmitter/send_at.py $START <file>.raw` starts the transmission at `START`.
3. **Analyse.** With the run files in `data/tests/` (layout in [`docs/analysis.md`](docs/analysis.md)):
   ```bash
   cd src/analysis
   python analyze_tests.py      # tables -> data/tests/results/
   python plot_latency.py       # figure -> data/tests/results/latency.pdf
   python clock_error.py ../../data/tests/over_the_air/*/*/*_frames.csv
   ```

> **Radio regulations.** Transmitting on any frequency needs the appropriate authorisation where you are.
> The tests of the paper used 868 MHz, with the two antennas a few metres apart.
> **Never transmit at 1090 MHz**: it is the frequency used by real aircraft.

## Data that is not included

- **OpenSky data.** The PT and LHR datasets come from the OpenSky Network, whose terms do not allow
  them to be redistributed. `src/opensky/fetch_opensky.py` downloads the same data again, if you have
  access to the OpenSky historical database (see [`docs/data.md`](docs/data.md)). For this reason, the
  raw files of the test runs (which contain the replayed frames) are not included either: only the
  results computed from them are.
- **`.raw` IQ files.** About 4 MB per second of signal (480 MB for a 120 s run). They can be created again
  with `simulator.py`.

The two captures in `data/real_adsb_data/` were recorded by us at 1090 MHz with
`collect_raw_data.sh` and can be used instead of the OpenSky data (`simulator.py --data <file>`).

## Documentation

| Document | Content |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | how the parts fit together, frame format, timing |
| [`docs/setup_testbed.md`](docs/setup_testbed.md) | hardware, installation on both machines, NTP |
| [`docs/data.md`](docs/data.md) | datasets, captures of real traffic, file formats |
| [`docs/tests_offline.md`](docs/tests_offline.md) | runs without radios |
| [`docs/tests_over_the_air.md`](docs/tests_over_the_air.md) | runs over the air, step by step |
| [`docs/analysis.md`](docs/analysis.md) | tables, figure and clock error |

Every source file also starts with a header that explains what it does, its inputs and outputs, and how to run it.

## License

Copyright (C) 2026 André Melo

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. See [`LICENSE`](LICENSE).

The code in `external/` keeps its own license: `realtime_adsb_out` is GPL-3.0 and `dump1090` is BSD.

## Citation

If you use this code, please cite the paper:

```bibtex
@article{melo_tesla_adsb,
  author = {Andr{\'e} Melo},
  title  = {A study on TESLA-based authentication in Legacy ADS-B using Software Defined Radios},
  year   = {2026},
  note   = {TODO: journal, volume, DOI}
}
```

## Use of AI

Claude was used as a coding assistant to write parts of the code.
All code was reviewed, tested and validated by the author, who takes full responsibility for it

## Acknowledgements

- [dump1090](https://github.com/antirez/dump1090): demodulation of Mode S / ADS-B from IQ samples.
- [realtime-adsb-out](https://github.com/Matioupi/realtime-adsb-out): modulation of ADS-B frames into IQ samples.
- [pyModeS](https://github.com/junzis/pyModeS): decoding of Mode S / ADS-B messages.
- [OpenSky Network](https://opensky-network.org): the historical ADS-B data used in the tests.
- [HackRF One](https://greatscottgadgets.com/hackrf/) by Great Scott Gadgets.
