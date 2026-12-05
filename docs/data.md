# Data

This document describes the traffic that the testbed replays, the files it writes, and which of them are
in the repository.

## What is and what is not in the repository

| Data | In the repository? | Why / how to get it |
|---|:-:|---|
| OpenSky datasets (PT, LHR) | No | OpenSky's terms do not allow redistribution. Download them again with `fetch_opensky.py` (below). |
| Raw files of the test runs (frames received, verdicts) | No | They contain the replayed OpenSky frames. |
| `.raw` IQ files | No | 480 MB per 120 s run. `simulator.py` creates them again, identically. |
| Results of the test runs (`data/tests/results/`) | Yes | Computed from the runs; no OpenSky frames in them. |
| Our own captures of real traffic (`data/real_adsb_data/`) | Yes | Recorded by us; can replace the OpenSky data. |

## OpenSky datasets

The tests of the paper replay real ADS-B traffic from the [OpenSky Network](https://opensky-network.org)
historical database, for one hour on 6 October 2026, 10:00–11:00 UTC, in two areas:

| Dataset | Area | Box (lat, lon) | Messages | Aircraft |
|---|---|---|--:|--:|
| PT | central Portugal, light traffic | 39.5 to 41.0, −9.5 to −7.5 | 204 621 | 41 |
| LHR | around London Heathrow, dense traffic | 51.35 to 51.60, −0.70 to −0.20 | 408 788 | 121 |

Each run replays only the **first 120 s** of the dataset, with all the aircraft seen in them (`-n 0`).

### Downloading them

You need an OpenSky account with access to the historical database (access must be requested from OpenSky),
and the optional dependency `trino` (`pip install -e ".[opensky]"`). The login opens the OpenSky page in a browser.

```bash
cd src
mkdir -p ../data/opensky

python -m opensky.fetch_opensky --user <your OpenSky user> \
    --start "2026-10-06 10:00" --hours 1 --bbox 39.5 41.0 -9.5 -7.5 \
    --out ../data/opensky/opensky_PT_20261006_10.jsonl

python -m opensky.fetch_opensky --user <your OpenSky user> \
    --start "2026-10-06 10:00" --hours 1 --bbox 51.35 51.60 -0.70 -0.20 \
    --out ../data/opensky/opensky_LHR_20261006_10.jsonl
```

- The output file is opened in **append** mode: delete it before downloading it again, or every message
  will appear twice.
- The LHR file is large (about 500 MB). Only its first 120 s are used, and we checked that the full hour gives
  exactly the same transmitted frames as a 5-minute cut.
- OpenSky may correct its archive over time, so a new download can differ slightly from ours. The
  simulator is deterministic, so with the same input it produces the same frames as in the paper.
- `data/opensky/` and `*.jsonl` are in `.gitignore`, so the files cannot be committed by mistake.
- When using these data, cite the OpenSky Network as its terms ask
  (M. Schäfer et al., "Bringing up OpenSky: A large-scale ADS-B sensor network for research", IPSN 2014).

### Format

One JSON object per line:

```json
{"mintime": 1791280800.123, "rawmsg": "8d4ca...", "icao24": "4ca...", "sensors": [[serial, mintime, maxtime], ...]}
```

`mintime` is the earliest time any OpenSky receiver heard the message. `loader.load_opensky()` reads this format.

## Our own captures of real traffic

`data/real_adsb_data/` has two captures recorded by us in Coimbra, Portugal, on 10 November 2026, with one
HackRF One at 1090 MHz and `src/receiver/collect_real_data/collect_raw_data.sh`:

| File | Duration | Messages | DF17 (ADS-B) messages |
|---|--:|--:|--:|
| `raw_data.txt` | 99 min | 12 617 | 3 309 |
| `raw_data_2.txt` | 5 min | 682 | 354 |

They have all the downlink formats received (DF0, 4, 5, 11, 16, 17, 18, 20, 21), not only ADS-B. The simulator
uses only the valid DF17 frames. They are a good input for trying the testbed without OpenSky access:

```bash
cd src/transmitter
python simulator.py --data ../../data/real_adsb_data/raw_data.txt ...   # raw_data.txt is the default
```

To see a summary of a capture (messages per downlink format, aircraft, CRC):

```bash
cd src
python -m opensky.loader ../data/real_adsb_data/raw_data.txt
```

### Format

One frame per line, `<Unix time> <hex>`:

```
1794328039.599901 8d4cae4c99104e3a304c1eea8b7b
```

The time is when the frame left the receiver pipeline, so it includes a delay of some tens of ms.
The simulator does not use these times (it gives every frame the same slot), so this does not matter for the tests.

### Recording new captures

```bash
./src/receiver/collect_real_data/collect_raw_data.sh
```

It asks for the frequency (1090), the gains and the name of the output file, which is written to
`data/real_adsb_data/`. It needs a HackRF One with an antenna for 1090 MHz and `dump1090` built. Stop it with Ctrl+C.
Receiving ADS-B is allowed in most countries, but check the rules where you are.

## Files written by a test run

### By the simulator (before the run)

| File | Content |
|---|---|
| `<name>.raw` | IQ samples to transmit: signed 8-bit I/Q pairs, 2 Msps, 4 MB per second |
| `commitments_<name>.json` | `{icao: K_0 in hex}`; the receiver needs it before the run |
| `sent_<name>.txt` | hex of every frame transmitted, in order |
| `sent_<name>_pos.csv` | `sample,hex`: sample at which each frame starts in the `.raw` file (divide by 2 000 000 for seconds) |

### By the receiver (during the run)

| File | Content |
|---|---|
| `<run>.txt` | the terminal output, without colours |
| `<run>_frames.csv` | every frame received: `t` (s after `START`), `hex`, `icao`, `df`, `tc` |
| `<run>_latency.csv` | every verdict, one row per real frame it covers: `icao`, `interval`, `status`, `t_mac`, `t_frame`, `t_verdict`, `latency`, `key_interval` |
| `<run>_config.json` | parameters of the run: TESLA (*T*, *d*, *δ*), radio settings, clock, transmitted file |
| `<run>_clock.json` | NTP offset to the transmitter before and after the run (only with `START`) |

### By the transmitter (`send_at.py`)

`<raw name>_tx_<START>.json`, next to the `.raw` file: `START`, the times `hackrf_transfer` was launched and ended,
its return code and the state of `chrony` before and after. It is not needed by the analysis, but it is a
useful record of each transmission.

## Layout of `data/tests/`

The analysis expects the runs in this layout (names in [`analysis.md`](analysis.md)):

```
data/tests/
├── sent/                                    sent_<name>.txt and sent_<name>_pos.csv
├── offline/<test>/<PT|LHR>/<name>.*         runs without radio
├── over_the_air/<test>/<PT|LHR>/<name>_r<N>.*   runs over the air, repetition N
└── results/                                 tables and figure (in the repository)
```

`<test>` is `tesla`, `control`, `unsafe` or `forged`. Only `results/` is tracked by git.
