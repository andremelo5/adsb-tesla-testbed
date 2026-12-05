# Tests without radios (offline)

An offline run plays a `.raw` file through the receiver pipeline as if it came from the antenna, on one
computer and without any HackRF. It checks the whole chain (modulation, demodulation, TESLA) without the
losses of a radio channel, and gives the reference values of the paper ("offline" columns).

This document first explains how to **generate the files of all the runs of the paper** (also needed for the
over-the-air runs), and then how to run the 16 offline runs.

## The runs of the paper

Three configurations of the key interval *T* and the disclosure delay *d*:

| Configuration | *T* | *d* | Name in the files |
|:-:|:-:|:-:|:-:|
| A | 1 s | 2 | `T1_d2` |
| B | 2 s | 1 | `T2_d1` |
| C | 5 s | 1 | `T5_d1` |

Four tests, each on the two datasets (PT and LHR):

| Test | Name in the files | What is transmitted | Expected result | Offline runs | Over-the-air runs |
|---|---|---|---|:-:|:-:|
| TESLA | `tesla` | real frames + MAC and key frames | all MACs `AUTHENTIC` (offline) | 6 (A, B, C) | 18 (A, B, C × 3) |
| Control | `control` | real frames only, same time between frames as TESLA A | — | 2 | 6 (A × 3) |
| Late MAC | `unsafe` | TESLA + 10 late-MAC attacks | the 10 attacks `UNSAFE` | 6 (A, B, C) | 6 (A, B, C) |
| Forged | `forged` | TESLA + 10 forged frames | the 10 attacks `UNVERIFIED` | 2 (A) | 2 (A) |

Fixed in all runs: 120 s of traffic, all aircraft (`-n 0`), *δ* = 0.1 s, 868 MHz, 2 Msps.

> The runs of the paper were recorded with Portuguese names (`controlo`, `forjado`). The analysis accepts
> both spellings, so new runs should use `control` and `forged`.

## 1. Generate the files

You need the OpenSky datasets in `data/opensky/` (see [data.md](data.md#downloading-them)). Without them, any
other input works (e.g. `--data ../../data/real_adsb_data/raw_data.txt`), but the results will not be those of the paper.

Each command writes, for one run:

- `src/receiver/collect_tesla/<name>.raw`: the signal (480 MB for 120 s; shorter for the control);
- `src/receiver/collect_tesla/commitments_<name>.json`: the `K_0` of each aircraft;
- `data/tests/sent/sent_<name>.txt` and `sent_<name>_pos.csv`: the transmitted frames and their positions.

The plain TESLA runs drop the `tesla_` prefix in the names of the commitments and sent files
(`tesla_PT_T1_d2.raw` → `sent_PT_T1_d2.txt`), because the analysis and `clock_error.py` look for them that way.

Copy this block into a terminal (bash or zsh), at the root of the repository, with the `.venv` active:

```bash
cd src/transmitter
mkdir -p ../../data/tests/sent
PT=../../data/opensky/opensky_PT_20261006_10.jsonl
LHR=../../data/opensky/opensky_LHR_20261006_10.jsonl

# gen <name> <dataset> <T> <d> [simulator options]
gen() {
  name=$1; data=$2; T=$3; d=$4; shift 4
  python simulator.py --data "$data" -n 0 --duration 120 --interval "$T" --delay "$d" "$@" \
    --out "../receiver/collect_tesla/$name.raw" \
    --sent "../../data/tests/sent/sent_${name#tesla_}.txt" \
    --commitments "../receiver/collect_tesla/commitments_${name#tesla_}.json"
}
```

Then the 18 files (about 7 GB in total, a few minutes):

```bash
for ds in PT LHR; do
  if [ $ds = PT ]; then data=$PT; else data=$LHR; fi
  gen tesla_${ds}_T1_d2     $data 1 2
  gen tesla_${ds}_T2_d1     $data 2 1
  gen tesla_${ds}_T5_d1     $data 5 1
  gen control_${ds}         $data 1 2 --no-tesla      # offline control
  gen control_${ds}_T1_d2   $data 1 2 --no-tesla      # over-the-air control (same signal)
  gen unsafe_${ds}_T1_d2    $data 1 2 --late-mac 10
  gen unsafe_${ds}_T2_d1    $data 2 1 --late-mac 10
  gen unsafe_${ds}_T5_d1    $data 5 1 --late-mac 10
  gen forged_${ds}_T1_d2    $data 1 2 --forge 10
done
ls ../../data/tests/sent/*.txt | wc -l         # 18
```

The simulator is deterministic: running the same command again gives exactly the same files.

## 2. Run the offline tests

Each run plays the `.raw` file at the rate of the radio (4 MB/s, with `pv`), so it lasts as long as the signal
(about 2 min). There is no `START`: the time origin is the first frame received.

> Run each one **only once**. The receiver appends to existing files, so running it again mixes two runs.
> To repeat a run, delete its files first (see [Problems](tests_over_the_air.md#problems)).

From the root of the repository, with the `.venv` active:

```bash
cd src/receiver/collect_tesla

# play <name> <commitments> <T> <d> <test>   (the dataset is taken from the name)
play() {
  ds=$(echo "$1" | cut -d_ -f2)
  out=../../../data/tests/offline/$5/$ds
  mkdir -p "$out"
  pv -q -L 4000000 "$1.raw" \
    | python -u convert_tesla.py \
    | (cd ../../../external/dump1090 && ./dump1090 --ifile - --raw) \
    | python -u decode_tesla.py "$out/$1.txt" "$2" --interval "$3" --delay "$4"
}
```

Then the 16 runs (about 35 min):

```bash
for ds in PT LHR; do
  play tesla_${ds}_T1_d2   commitments_${ds}_T1_d2.json        1 2 tesla
  play tesla_${ds}_T2_d1   commitments_${ds}_T2_d1.json        2 1 tesla
  play tesla_${ds}_T5_d1   commitments_${ds}_T5_d1.json        5 1 tesla
  play control_${ds}       commitments_control_${ds}.json      1 2 control
  play unsafe_${ds}_T1_d2  commitments_unsafe_${ds}_T1_d2.json 1 2 unsafe
  play unsafe_${ds}_T2_d1  commitments_unsafe_${ds}_T2_d1.json 2 1 unsafe
  play unsafe_${ds}_T5_d1  commitments_unsafe_${ds}_T5_d1.json 5 1 unsafe
  play forged_${ds}_T1_d2  commitments_forged_${ds}_T1_d2.json 1 2 forged
done
ls ../../../data/tests/offline/*/*/*_frames.csv | wc -l     # 16
```

The terminal shows every frame and verdict as they arrive. The run files are written to
`data/tests/offline/<test>/<dataset>/` (formats in [data.md](data.md#by-the-receiver-during-the-run)).

## What to expect

- **No frame lost**, or almost none: there is no radio channel.
- **TESLA:** every MAC received is `AUTHENTIC`, except:
  - with *d* = 1 (B and C), some MACs are `UNSAFE` because they were sent in the last 0.1 s of their
    interval (see [architecture.md](architecture.md#timeline)): about 3% with B and 1% to 2% with C in the paper.
    This is less than *δ/T* (5% and 2%) because, offline, the time origin is the first frame received and
    not the start of the transmission, so the receiver's clock is slightly behind;
  - a few `pending` MACs at the end of the run, whose key was never sent.
- **Late MAC:** the 10 attacks are `UNSAFE`.
- **Forged:** the 10 attacks are `UNVERIFIED`, and the next MAC of each aircraft is `AUTHENTIC` again.
- **No attack is ever `AUTHENTIC`.**

The exact values of the paper are in `data/tests/results/offline.csv`. To compute them from your runs, see
[analysis.md](analysis.md).

## A single quick run

To try one run without the OpenSky data, see the
[quick start of the README](../README.md#quick-start-a-full-run-without-radios).
