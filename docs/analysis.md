# Analysis

Three scripts in `src/analysis/` turn the run files into the results of the paper. They only read files, so
they can be run any number of times.

| Script | Output |
|---|---|
| `analyze_tests.py` | all the tables of the paper (CSV and LaTeX) |
| `plot_latency.py` | the latency figure |
| `clock_error.py` | the clock error of each run, frame by frame |

All three run from `src/analysis/`, with the `.venv` active, and by default read the runs from `data/tests/`
and write to `data/tests/results/`.

```bash
cd src/analysis
python analyze_tests.py
python plot_latency.py
python clock_error.py ../../data/tests/over_the_air/*/*/*_frames.csv
```

The results of the paper are already in `data/tests/results/`. Running the scripts on new runs overwrites them;
use `--out` (and `--tex`) to write somewhere else.

## Where the runs must be

```
data/tests/
├── sent/
│   ├── sent_<DS>_<config>.txt             TESLA runs (e.g. sent_PT_T1_d2.txt)
│   ├── sent_<test>_<DS>[_<config>].txt    control and attack runs (e.g. sent_unsafe_PT_T2_d1.txt)
│   └── ..._pos.csv                        positions of the frames in the .raw file
├── offline/<test>/<DS>/<name>.*
└── over_the_air/<test>/<DS>/<name>[_r<N>].*
```

The name of each run says what it is: `<test>_<DS>[_<config>][_r<N>]`, e.g. `tesla_PT_T1_d2_r2`.

| Part | Values |
|---|---|
| `test` | `tesla`, `control`, `unsafe` (late MAC), `forged` (the old names `controlo` and `forjado` are also accepted) |
| `DS` | `PT` or `LHR` |
| `config` | `T1_d2` (A), `T2_d1` (B), `T5_d1` (C); absent in the offline control |
| `r<N>` | repetition number, only in the over-the-air TESLA and control runs |

[tests_offline.md](tests_offline.md) and [tests_over_the_air.md](tests_over_the_air.md) create exactly this layout.

## `analyze_tests.py`: the tables

```bash
python analyze_tests.py [--base DIR] [--out DIR] [--tex FILE]
```

For each run, it compares what was sent (`sent_*.txt`) with what was received (`_frames.csv`) and verified
(`_latency.csv`):

1. **Alignment.** The received frames are matched, in order, to the sent frames, so every sent frame is known to
   be received (and when) or lost.
2. **Loss**: of all frames, and separately of real, MAC and key frames; how often a frame is lost right after
   another lost frame (how bursty the loss is); how many keys arrived complete (all three fragments).
3. **Verdicts** of the MACs: authentic, unverified, unsafe, and pending (received but never given a verdict).
4. **Real frames authenticated** (H2 in the paper), as a percentage of the real frames sent, and the
   **latency**: time from the reception of a frame to the verdict of its MAC.
5. **Clock error** (runs with `START`): reception time minus transmission time of each frame.
6. **Attacks** (unsafe and forged runs): the attack frames are those that are not in the plain TESLA run of the
   same configuration. Each attack is detected, lost (a frame of the attack did not arrive), accepted, or left
   without a verdict. For this, the sent file of the plain TESLA run of the same configuration must exist
   (e.g. `sent_PT_T1_d2.txt` for `forged_PT_T1_d2`), even if that run was not made.

It prints a summary, with a `WARNING` if a received frame is not in the sent file (wrong sent file, or a frame
corrupted in a way the CRC did not catch) or if an attack was **accepted**, which must never happen.

### Output files

| File | One row per | Main columns | Table in the paper |
|---|---|---|---|
| `runs.csv` | run | every metric of the run | (all) |
| `overhead.csv` | dataset × config | real, MAC and key frames; `overhead_pct` (extra frames / real frames) | overhead |
| `offline.csv` | offline run | loss, verdicts, attacks | offline |
| `ota_control_vs_tesla.csv` | dataset × config | loss of real frames with and without TESLA, at the same frame rate | testbed validation |
| `ota_tesla.csv` | dataset × config | means ± s.d. over the 3 repetitions: loss, verdicts, `auth_pct` (H2), latency, `unsafe_rate_pct` | TESLA runs and latency |
| `attacks.csv` | attack run | attacks, received, detected, lost, **accepted** | attacks |
| `clock.csv` | dataset × group of runs | clock error min / medians / max, NTP uncertainty, drift | clock |
| `tables.tex` | | the same tables in LaTeX (booktabs), as in the paper | |

Columns ending in `_mean` and `_sd` are the mean and standard deviation over the repetitions. Some columns of
`ota_tesla.csv` are useful to interpret the results:

| Column | Meaning |
|---|---|
| `auth_offline_pct` | real frames authenticated in the offline run of the same configuration (no channel loss) |
| `auth_expected_pct_mean` | real frames expected to be authenticated with the measured loss: offline × (1 − real loss)² × (1 − MAC loss) |
| `unsafe_rate_expected` | `UNSAFE` rate expected from the timing alone: *δ/T* with *d* = 1, 0 otherwise |
| `lat_pooled_median`, `lat_pooled_p95` | median and 95th percentile of the latency, with the frames of all repetitions together (the figure) |
| `lat_over_7s_pct`, `lat_over_10s_pct` | frames authenticated after the 7 s and 10 s limits |
| `wait_mac_median`, `wait_key_median` | median time waiting for the MAC frame, and then for the key |

## `plot_latency.py`: the figure

```bash
python plot_latency.py [--base DIR] [--out FILE.pdf]
```

One row per dataset and configuration, with a bar from the median (circle) to the 95th percentile (diamond) of
the latency of all the authenticated frames of the over-the-air TESLA runs. The dashed lines are the 7 s and 10 s
limits. It writes a PDF sized for one column of a two-column paper, and a PNG at 300 dpi next to it
(default: `data/tests/results/latency.pdf` and `latency.png`). The values are the same as `lat_pooled_median` and
`lat_pooled_p95` in `ota_tesla.csv`.

## `clock_error.py`: the clock assumption

```bash
python clock_error.py <run>_frames.csv [...] [--sent DIR] [--limit 0.3]
```

For every received frame it computes:

```
error = time the receiver recorded the frame − time the frame was sent
```

The time sent is the position of the frame in the `.raw` file (from `sent_*_pos.csv`) divided by the sample rate,
counted from `START`. Frames that appear more than once in the sent file cannot be matched and are skipped.

- **A positive error** means the frame was recorded later than it was sent. It includes the start-up of
  `hackrf_transfer` and the delay of the receiver pipeline. It is safe: it can only add false `UNSAFE` verdicts.
- **A negative error** means the receiver's clock is behind the transmitter's. TESLA is secure only while the
  error stays above −*δ* (−0.1 s).

It prints one line per run (min, 1st percentile, median, 99th percentile, max, standard deviation, drift in
ms/min, NTP uncertainty and drift, % of `UNSAFE` MACs, frames matched), then the smallest margin to −*δ* and a verdict:

| Verdict | Meaning |
|---|---|
| `OK` | secure, and no error above `--limit` (0.3 s) |
| `OUTSIDE` | secure, but some error is above `--limit`: an abnormal run |
| `UNSAFE CLOCK` | in some run the receiver was *δ* or more behind: the security assumption failed |

It needs runs made with `START` (over the air), and the `.raw` and sent files named as in
[tests_offline.md](tests_offline.md#1-generate-the-files): `tesla_PT_T2_d1.raw` → `sent_PT_T2_d1_pos.csv`,
`control_PT_T1_d2.raw` → `sent_control_PT_T1_d2_pos.csv`.

In the paper, the error of all frames of all runs was between +0.014 s and +0.225 s, with medians of 0.048 to
0.070 s: always positive, so the margin to −*δ* was more than 0.1 s.

## Checks before using the results

- [ ] no attack accepted (`accepted` = 0 in `attacks.csv`, no `attacks ACCEPTED` warning);
- [ ] no warning `received frames not in the sent file`;
- [ ] 3 repetitions of every over-the-air TESLA configuration;
- [ ] `clock_error.py` on all the over-the-air runs ends in `OK`.
