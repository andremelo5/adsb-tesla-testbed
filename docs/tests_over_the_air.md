# Tests over the air

An over-the-air run transmits a `.raw` file with one HackRF One and receives it with another, with the TESLA
verification done in real time on the receiver. These are the main results of the paper.

Before starting:

1. both machines are set up as in [setup_testbed.md](setup_testbed.md), and the checklist at its end is done;
2. the **receiver** has generated all the files ([tests_offline.md, step 1](tests_offline.md#1-generate-the-files)):
   it needs the commitments and the sent files;
3. the **transmitter** has generated the `.raw` files it will send (below).

The runs, configurations and names are described in [tests_offline.md](tests_offline.md#the-runs-of-the-paper).

## 1. Generate the `.raw` files on the transmitter

The simulator is deterministic, so the transmitter generates the same `.raw` files as the receiver, and only
those (the sent and commitments files are thrown away with `/dev/null`). This avoids copying 480 MB per run over
the network. The transmitter also needs the OpenSky files in `data/opensky/` (copy them from the receiver).

The 32 over-the-air runs use 16 different files. With 4 GB free, generate them in two blocks:

```bash
cd src/transmitter
PT=../../data/opensky/opensky_PT_20261006_10.jsonl
LHR=../../data/opensky/opensky_LHR_20261006_10.jsonl

# gen <name> <dataset> <T> <d> [simulator options]
gen() {
  name=$1; data=$2; T=$3; d=$4; shift 4
  python simulator.py --data "$data" -n 0 --duration 120 --interval "$T" --delay "$d" "$@" \
    --out "../receiver/collect_tesla/$name.raw" --sent /dev/null --commitments /dev/null
}
```

**Block 1** (runs 1 to 24: TESLA and control):

```bash
for ds in PT LHR; do
  if [ $ds = PT ]; then data=$PT; else data=$LHR; fi
  gen tesla_${ds}_T1_d2     $data 1 2
  gen tesla_${ds}_T2_d1     $data 2 1
  gen tesla_${ds}_T5_d1     $data 5 1
  gen control_${ds}_T1_d2   $data 1 2 --no-tesla
done
```

**Block 2** (runs 25 to 32: attacks), only after block 1 is finished and checked. First free the space:

```bash
rm ../receiver/collect_tesla/tesla_*.raw ../receiver/collect_tesla/control_*.raw
for ds in PT LHR; do
  if [ $ds = PT ]; then data=$PT; else data=$LHR; fi
  gen unsafe_${ds}_T1_d2    $data 1 2 --late-mac 10
  gen unsafe_${ds}_T2_d1    $data 2 1 --late-mac 10
  gen unsafe_${ds}_T5_d1    $data 5 1 --late-mac 10
  gen forged_${ds}_T1_d2    $data 1 2 --forge 10
done
```

## 2. How one run works

Each run is started from the receiver, which chooses the start time `START` and then waits for it:

```
 RECEIVER                                         TRANSMITTER
 1. chooses START = now + 60 s
    measures the clock offset (NTP)
    starts listening
    prints the transmitter command  ───────────► 2. runs it: waits for START,
                                                    transmits the .raw file (≈ 120 s)
 3. Ctrl+C, once, after "Launched ..."  ◄──────     prints "Launched ..." when done
    second clock measurement
 4. checks the clock error
```

### On the receiver: define the run function

Once per terminal, from the root of the repository, with the `.venv` active. Replace the address with the one
of your transmitter:

```bash
cd src/receiver/collect_tesla
TX=<address of the transmitter>     # address of the transmitter (NTP server)

# run <run name> <raw name> <commitments> <T> <d> <test>
run() {
  ds=$(echo "$1" | cut -d_ -f2)
  dir=tests/over_the_air/$6/$ds
  mkdir -p "../../../data/$dir"
  START=$(( $(date +%s) + 60 ))
  echo "TRANSMITTER: cd src/transmitter && python3 send_at.py $START ../receiver/collect_tesla/$2.raw"
  printf "868\n0\n32\n30\n$dir/$1.txt\n$3\n$2.raw\n$4\n$5\n$START\n$TX\n" | ./collect_data_tesla.sh
}

# check <run name> <test>: clock error of the run (must end in OK)
check() {
  ds=$(echo "$1" | cut -d_ -f2)
  (cd ../../analysis && python clock_error.py ../../data/tests/over_the_air/$2/$ds/$1_frames.csv)
}
```

`run` answers the questions of `collect_data_tesla.sh` in order: frequency 868 MHz, amplifier off, LNA 32 dB,
VGA 30 dB, output file, commitments, transmitted file, *T*, *d*, `START` and the NTP server.

### Steps of each run

1. **Receiver:** paste the `run` line of the run (table below). It measures the clock offset, starts
   listening, and prints a line starting with `TRANSMITTER:`.
2. **Transmitter:** paste that line, without `TRANSMITTER: `, within the 60 s. It waits for `START` and transmits.
3. Wait until the transmitter prints `Launched ...` (about 120 s for TESLA and attacks, about 40 s for the control).
4. **Receiver:** press Ctrl+C **once**, and wait for the line `Clock: drift ...` (second clock measurement).
5. **Receiver:** paste the `check` line of the run. It must end in `OK`:

| `check` says | Meaning | What to do |
|---|---|---|
| `OK` | the clock error stayed within the limits | next run |
| `OUTSIDE` | secure, but the receiver was more than 0.3 s ahead | note it and look for the cause |
| `UNSAFE CLOCK` | the receiver was *δ* or more behind the transmitter | **stop**: the run is not valid with *δ* = 0.1 s |

In the first run, also check that *δ* is 0.1 s:

```bash
grep max_error_s ../../../data/tests/over_the_air/tesla/PT/tesla_PT_T1_d2_r1_config.json
```

## 3. The runs, in order

All the runs in one session, in this order. The repetitions are interleaved (not all the repetitions of
one configuration in a row), so that a slow change of the conditions during the session (temperature,
interference) does not affect only one configuration.

Repeat a run **only for an objective failure** (NTP, run stopped, transmitter error), never because of its
result, and note why. See [Problems](#problems) for how to delete a run.

### Block 1: TESLA and control

| # | Receiver | Check |
|:-:|---|---|
| 1 | `run tesla_PT_T1_d2_r1 tesla_PT_T1_d2 commitments_PT_T1_d2.json 1 2 tesla` | `check tesla_PT_T1_d2_r1 tesla` |
| 2 | `run tesla_PT_T2_d1_r1 tesla_PT_T2_d1 commitments_PT_T2_d1.json 2 1 tesla` | `check tesla_PT_T2_d1_r1 tesla` |
| 3 | `run tesla_PT_T5_d1_r1 tesla_PT_T5_d1 commitments_PT_T5_d1.json 5 1 tesla` | `check tesla_PT_T5_d1_r1 tesla` |
| 4 | `run control_PT_T1_d2_r1 control_PT_T1_d2 commitments_control_PT_T1_d2.json 1 2 control` | `check control_PT_T1_d2_r1 control` |
| 5 | `run tesla_LHR_T1_d2_r1 tesla_LHR_T1_d2 commitments_LHR_T1_d2.json 1 2 tesla` | `check tesla_LHR_T1_d2_r1 tesla` |
| 6 | `run tesla_LHR_T2_d1_r1 tesla_LHR_T2_d1 commitments_LHR_T2_d1.json 2 1 tesla` | `check tesla_LHR_T2_d1_r1 tesla` |
| 7 | `run tesla_LHR_T5_d1_r1 tesla_LHR_T5_d1 commitments_LHR_T5_d1.json 5 1 tesla` | `check tesla_LHR_T5_d1_r1 tesla` |
| 8 | `run control_LHR_T1_d2_r1 control_LHR_T1_d2 commitments_control_LHR_T1_d2.json 1 2 control` | `check control_LHR_T1_d2_r1 control` |
| 9 | `run tesla_LHR_T2_d1_r2 tesla_LHR_T2_d1 commitments_LHR_T2_d1.json 2 1 tesla` | `check tesla_LHR_T2_d1_r2 tesla` |
| 10 | `run tesla_LHR_T5_d1_r2 tesla_LHR_T5_d1 commitments_LHR_T5_d1.json 5 1 tesla` | `check tesla_LHR_T5_d1_r2 tesla` |
| 11 | `run tesla_LHR_T1_d2_r2 tesla_LHR_T1_d2 commitments_LHR_T1_d2.json 1 2 tesla` | `check tesla_LHR_T1_d2_r2 tesla` |
| 12 | `run control_LHR_T1_d2_r2 control_LHR_T1_d2 commitments_control_LHR_T1_d2.json 1 2 control` | `check control_LHR_T1_d2_r2 control` |
| 13 | `run tesla_PT_T2_d1_r2 tesla_PT_T2_d1 commitments_PT_T2_d1.json 2 1 tesla` | `check tesla_PT_T2_d1_r2 tesla` |
| 14 | `run tesla_PT_T5_d1_r2 tesla_PT_T5_d1 commitments_PT_T5_d1.json 5 1 tesla` | `check tesla_PT_T5_d1_r2 tesla` |
| 15 | `run tesla_PT_T1_d2_r2 tesla_PT_T1_d2 commitments_PT_T1_d2.json 1 2 tesla` | `check tesla_PT_T1_d2_r2 tesla` |
| 16 | `run control_PT_T1_d2_r2 control_PT_T1_d2 commitments_control_PT_T1_d2.json 1 2 control` | `check control_PT_T1_d2_r2 control` |
| 17 | `run tesla_PT_T5_d1_r3 tesla_PT_T5_d1 commitments_PT_T5_d1.json 5 1 tesla` | `check tesla_PT_T5_d1_r3 tesla` |
| 18 | `run tesla_PT_T1_d2_r3 tesla_PT_T1_d2 commitments_PT_T1_d2.json 1 2 tesla` | `check tesla_PT_T1_d2_r3 tesla` |
| 19 | `run tesla_PT_T2_d1_r3 tesla_PT_T2_d1 commitments_PT_T2_d1.json 2 1 tesla` | `check tesla_PT_T2_d1_r3 tesla` |
| 20 | `run control_PT_T1_d2_r3 control_PT_T1_d2 commitments_control_PT_T1_d2.json 1 2 control` | `check control_PT_T1_d2_r3 control` |
| 21 | `run tesla_LHR_T5_d1_r3 tesla_LHR_T5_d1 commitments_LHR_T5_d1.json 5 1 tesla` | `check tesla_LHR_T5_d1_r3 tesla` |
| 22 | `run tesla_LHR_T1_d2_r3 tesla_LHR_T1_d2 commitments_LHR_T1_d2.json 1 2 tesla` | `check tesla_LHR_T1_d2_r3 tesla` |
| 23 | `run tesla_LHR_T2_d1_r3 tesla_LHR_T2_d1 commitments_LHR_T2_d1.json 2 1 tesla` | `check tesla_LHR_T2_d1_r3 tesla` |
| 24 | `run control_LHR_T1_d2_r3 control_LHR_T1_d2 commitments_control_LHR_T1_d2.json 1 2 control` | `check control_LHR_T1_d2_r3 control` |

### Block 2: attacks

One run each, without repetitions (no `_r<N>` in the name). Generate the block 2 files on the transmitter first.

| # | Receiver | Check |
|:-:|---|---|
| 25 | `run unsafe_PT_T1_d2 unsafe_PT_T1_d2 commitments_unsafe_PT_T1_d2.json 1 2 unsafe` | `check unsafe_PT_T1_d2 unsafe` |
| 26 | `run unsafe_PT_T2_d1 unsafe_PT_T2_d1 commitments_unsafe_PT_T2_d1.json 2 1 unsafe` | `check unsafe_PT_T2_d1 unsafe` |
| 27 | `run unsafe_PT_T5_d1 unsafe_PT_T5_d1 commitments_unsafe_PT_T5_d1.json 5 1 unsafe` | `check unsafe_PT_T5_d1 unsafe` |
| 28 | `run forged_PT_T1_d2 forged_PT_T1_d2 commitments_forged_PT_T1_d2.json 1 2 forged` | `check forged_PT_T1_d2 forged` |
| 29 | `run unsafe_LHR_T1_d2 unsafe_LHR_T1_d2 commitments_unsafe_LHR_T1_d2.json 1 2 unsafe` | `check unsafe_LHR_T1_d2 unsafe` |
| 30 | `run unsafe_LHR_T2_d1 unsafe_LHR_T2_d1 commitments_unsafe_LHR_T2_d1.json 2 1 unsafe` | `check unsafe_LHR_T2_d1 unsafe` |
| 31 | `run unsafe_LHR_T5_d1 unsafe_LHR_T5_d1 commitments_unsafe_LHR_T5_d1.json 5 1 unsafe` | `check unsafe_LHR_T5_d1 unsafe` |
| 32 | `run forged_LHR_T1_d2 forged_LHR_T1_d2 commitments_forged_LHR_T1_d2.json 1 2 forged` | `check forged_LHR_T1_d2 forged` |

After the last run, check the clock of all the runs at once, and go to [analysis.md](analysis.md):

```bash
cd ../../analysis && python clock_error.py ../../data/tests/over_the_air/*/*/*_frames.csv
```

## What to expect

- About 12% to 14% of the frames are lost, in short bursts (more in LHR, where frames are closer together).
- Because of the loss, about a quarter of the MACs are `UNVERIFIED`, and the real frames authenticated fall from
  94% to 98% (offline) to 60% to 68%: a frame is authenticated only if its MAC, the other frame of its group
  and a key that verifies it all arrive.
- With *d* = 1, about 8% of the legitimate MACs of B and 3% of C are `UNSAFE`, more than *δ/T* (5% and 2%): the
  receiver pipeline adds a delay of tens of ms, which makes every frame look later than it was (the safe direction).
- No attack is `AUTHENTIC`. Some attacks are lost in the channel; they are counted as lost, not as detected.

## Problems

| Message | Cause | What to do |
|---|---|---|
| `Error: NTP uncertainty too large` | slow or busy network | start the run again |
| `Error: no NTP answer from ...` | transmitter off, wrong address, or `chrony` stopped | [setup_testbed.md](setup_testbed.md#clock-synchronisation-ntp) |
| `Error: START must be at least 3 s in the future` | the transmitter line was pasted too late | Ctrl+C on the receiver, delete the run, start again |
| `WARNING: START is too close or already passed` | the receiver started too late | Ctrl+C on the receiver, delete the run, start again |
| `WARNING: chrony is not synchronised to an external server` | the transmitter has no external time source | wait, and check `chronyc -n tracking` |
| `WARNING: ... already exists; this run will be appended to it` | the run already exists | Ctrl+C, delete the run, start again |
| HackRF not found | in use by another program, or disconnected | `hackrf_info` |
| nothing received | antenna, gains, or HackRF error (its messages are hidden) | `hackrf_info`; run `hackrf_transfer -r /dev/null -f 868000000 -s 2000000` alone to see its errors |

**Deleting a run to repeat it** (example: run 1; replace the path with the one of the failed run):

```bash
ls ../../../data/tests/over_the_air/tesla/PT/tesla_PT_T1_d2_r1*
rm ../../../data/tests/over_the_air/tesla/PT/tesla_PT_T1_d2_r1{.txt,_frames.csv,_latency.csv,_config.json,_clock.json}
```

## After the session

- **Transmission logs.** `send_at.py` writes a `<raw name>_tx_<START>.json` per run next to the `.raw` file.
  Copy them to the receiver if you want to keep them (e.g. `scp` to `data/tests/tx_logs/`).
- **Free the space.** The `.raw` files can be generated again at any time:
  ```bash
  rm src/receiver/collect_tesla/*.raw      # on both machines, from the root of the repository
  ```
