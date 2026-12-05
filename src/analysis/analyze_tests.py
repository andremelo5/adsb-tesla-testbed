# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/analysis/analyze_tests.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Analysis of all the test runs. Compares what was transmitted with
#          what the receiver decoded and verified, run by run, and writes the
#          result tables of the paper, as CSV and as LaTeX (booktabs).
#
# Usage:
#   cd src/analysis && python analyze_tests.py [--base DIR] [--out DIR] [--tex FILE]
#     --base  folder with the runs (default: data/tests)
#     --out   folder for the CSV tables (default: <base>/results)
#     --tex   LaTeX tables (default: <out>/tables.tex)
#
# Expected layout of --base:
#   sent/sent_<...>.txt                       frames transmitted, in order (simulator --sent)
#   sent/sent_<...>_pos.csv                   their positions in the .raw (simulator)
#   offline/<test>/<DS>/<name>.*              runs played from the .raw file, no radio
#   over_the_air/<test>/<DS>/<name>_r<N>.*    runs over the air, repetition N
#   One run = <name>.txt, _frames.csv, _latency.csv, _config.json and, with
#   START, _clock.json (written by decode_tesla.py and ntp_clock.py).
#
# Run names: <test>_<DS>[_<config>][_r<N>], e.g. tesla_PT_T1_d2_r2
#   test    tesla     TESLA only
#           control   real frames only, no TESLA
#           unsafe    TESLA + late-MAC attacks
#           forged    TESLA + forged frames
#   DS      PT or LHR (the two OpenSky datasets, see opensky/fetch_opensky.py)
#   config  T<T>_d<d>: T1_d2 (A), T2_d1 (B) or T5_d1 (C) in the paper
#   The runs of the paper were recorded with Portuguese names (controlo,
#   forjado). They are still accepted (OLD_NAMES) and treated as control and
#   forged, so those runs can be analysed again without renaming their files.
#   The sent file of each run is found by sent_path(): e.g. tesla_PT_T1_d2_r2
#   uses sent/sent_PT_T1_d2.txt.
#
# How a run is analysed (analyse_run):
#   1. Alignment: the received frames are matched, in order, to the sent
#      frames, so every sent frame is known to be received (with its time)
#      or lost.
#   2. Loss: of all frames, of real frames, of MAC frames and of key frames;
#      loss after a loss (how bursty the loss is); keys received complete.
#   3. MAC verdicts from _latency.csv: authentic, unverified, unsafe, and
#      pending (MAC received but never given a verdict).
#   4. Real frames authenticated (H2 in the paper), as % of the real frames
#      sent, and the authentication latency (total, waiting for the MAC,
#      waiting for the key).
#   5. Clock error (runs with START): reception time minus transmission
#      time of each frame (same computation as clock_error.py).
#   6. Attacks (unsafe / forged runs): the attack frames are the frames that
#      are not in the plain TESLA run of the same configuration; each attack
#      is detected, lost, accepted (a forged frame marked AUTHENTIC, which must
#      never happen) or left without a verdict.
#
# Outputs (in --out): runs.csv (one row per run, every metric), overhead.csv,
#   offline.csv, ota_tesla.csv, ota_control_vs_tesla.csv, attacks.csv,
#   clock.csv, and the LaTeX tables (--tex). A summary is printed, with a
#   WARNING for any received frame not found in the sent file and for any
#   accepted attack.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import csv
import glob
import json
import os
import re
import statistics as st
import sys
from collections import Counter, defaultdict

# src/ on the import path, so the tesla package is found without installing it
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tesla.frames import AUTH_TC, KEY_TC, KEY_FRAGMENTS, TAG_BITS, INDEX_BITS  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DEFAULT_BASE = os.path.join(REPO, "data", "tests")

CONFIGS = ["T1_d2", "T2_d1", "T5_d1"]
# Letters used in the paper
CONFIG_LABEL = {"T1_d2": "A", "T2_d1": "B", "T5_d1": "C"}
CONFIG_LEGEND = ("A: $T$=1\\,s, $d$=2; B: $T$=2\\,s, $d$=1; C: $T$=5\\,s, $d$=1")
TEST_LABEL = {"tesla": "TESLA", "control": "Control", "unsafe": "Late MAC", "forged": "Forged"}
# Names used in the file names of the runs recorded for the paper -> current names
OLD_NAMES = {"controlo": "control", "forjado": "forged"}
DURATION_S = 120    # every TESLA run lasts 120 s (simulator --duration 120)
DATASETS = ["PT", "LHR"]
NAME = re.compile(r"^(tesla|control|controlo|unsafe|forged|forjado)_(PT|LHR)(?:_(T\d+_d\d+))?(?:_r(\d+))?$")
MATCH_S = 0.002     # a MAC is matched to its verdict by ICAO, interval index and t_mac within this


# ------------------------------------------------------------------ helpers

def tc(h):
    """Type Code of a DF17 frame given as hex (first 5 bits of the ME field)."""
    return int(h[8:10], 16) >> 3


def mac_index(h):
    """Low INDEX_BITS bits of the interval carried in a MAC frame (see tesla/frames.py)."""
    return (int(h[8:22], 16) & ((1 << (TAG_BITS + INDEX_BITS)) - 1)) >> TAG_BITS


def is_real(h):
    """True for a real ADS-B frame, False for a MAC or key frame."""
    return tc(h) not in (AUTH_TC, KEY_TC)


def read_lines(path):
    """Non-empty lines of a text file, stripped."""
    with open(path) as f:
        return [l.strip() for l in f if l.strip()]


def read_csv(path):
    """Rows of a CSV file with a header, as dicts (all values are strings)."""
    with open(path) as f:
        return list(csv.DictReader(f))


def pct(a, b):
    """a as a percentage of b (nan if b is 0)."""
    return 100.0 * a / b if b else float("nan")


def mean_sd(xs):
    """Mean and sample standard deviation, ignoring nan (0 s.d. for one value)."""
    xs = [x for x in xs if x == x]
    if not xs:
        return float("nan"), float("nan")
    return st.mean(xs), (st.stdev(xs) if len(xs) > 1 else 0.0)


def quantile(xs, q):
    """q-quantile by the nearest-rank method, without interpolation: the value
    at position int(q * n) of the sorted list (e.g. q = 0.95 for the p95)."""
    xs = sorted(xs)
    if not xs:
        return float("nan")
    return xs[min(len(xs) - 1, int(q * len(xs)))]


# ------------------------------------------------------------------ one run

def find_runs(base):
    """Every run under <base>/offline and <base>/over_the_air, found by its
    _frames.csv. Files whose name does not follow NAME are skipped (with a
    message). Returns one dict per run: mode, test, ds, cfg, rep, name, dir,
    and _file_test, the test name as written in the file names (which may be
    an old name, see OLD_NAMES), used to find the sent file."""
    runs = []
    for mode in ("offline", "over_the_air"):
        for path in sorted(glob.glob(os.path.join(base, mode, "*", "*", "*_frames.csv"))):
            name = os.path.basename(path)[:-len("_frames.csv")]
            m = NAME.match(name)
            if not m:
                print(f"skipped (unknown name): {path}")
                continue
            file_test, ds, cfg, rep = m.groups()
            runs.append(dict(mode=mode, test=OLD_NAMES.get(file_test, file_test), ds=ds, cfg=cfg,
                             rep=int(rep) if rep else 1, name=name, dir=os.path.dirname(path),
                             _file_test=file_test))
    return runs


def sent_path(base, r):
    """Sent file of a run. Plain TESLA runs share sent_<DS>_<config>.txt;
    control and attack runs have their own, named with the same test name as
    the run (sent_control_..., sent_unsafe_..., sent_forged_...). All
    repetitions of a run use the same file."""
    ft, ds, cfg = r["_file_test"], r["ds"], r["cfg"]
    if r["test"] == "tesla":
        stem = f"{ds}_{cfg}"
    elif r["test"] == "control":
        stem = f"{ft}_{ds}" + (f"_{cfg}" if cfg else "")    # offline control has no config
    else:
        stem = f"{ft}_{ds}_{cfg}"
    return os.path.join(base, "sent", f"sent_{stem}.txt")


def align(sent, frames):
    """Matches the received frames to the sent ones.

    The received frames are the sent ones in the same order, with the lost
    ones missing. Each received frame is matched to the first sent frame with
    the same hex after the previous match, so repeated frames are matched in
    order.

    Returns (rx_t, unmatched): for each sent position, the reception time
    (None if lost), and the number of received frames not found in the sent
    file (should be 0; otherwise they are frames altered in the channel that
    still passed the CRC).
    """
    pos = defaultdict(list)
    for i, h in enumerate(sent):
        pos[h].append(i)
    rx_t, k, unmatched = [None] * len(sent), 0, 0
    for fr in frames:
        cand = [i for i in pos.get(fr["hex"], ()) if i >= k]
        if not cand:
            unmatched += 1
            continue
        rx_t[cand[0]] = float(fr["t"])
        k = cand[0] + 1
    return rx_t, unmatched


def verdict_of(lat, h, t):
    """Verdicts given to the MAC frame h received at time t.

    The MAC is found in the latency log by its ICAO, its arrival time t_mac
    (within MATCH_S) and its interval index. Returns a set, because several
    MACs of the same aircraft can share a timestamp.
    """
    icao, ix = h[2:8].upper(), mac_index(h)
    return {row["status"] for row in lat
            if row["icao"] == icao and abs(float(row["t_mac"]) - t) < MATCH_S
            and int(row["interval"]) % (1 << INDEX_BITS) == ix}


def analyse_run(base, r):
    """All the metrics of one run (see "How a run is analysed" in the header).

    Returns the dict of find_runs() with the metrics added. Keys starting
    with "_" hold lists (latencies) used by the tables and are not written
    to runs.csv.
    """
    prefix = os.path.join(r["dir"], r["name"])
    frames = read_csv(prefix + "_frames.csv")
    lat = read_csv(prefix + "_latency.csv")
    with open(prefix + "_config.json") as f:
        cfg = json.load(f)
    sent = read_lines(sent_path(base, r))
    rx_t, unmatched = align(sent, frames)

    def loss(pred):
        """% of the sent frames selected by pred(hex) that were not received."""
        idx = [i for i, h in enumerate(sent) if pred(h)]
        return pct(sum(rx_t[i] is None for i in idx), len(idx))

    # Burstiness: probability that a frame is lost given that the previous one was
    lost = [t is None for t in rx_t]
    after = sum(lost[:-1])
    burst = pct(sum(1 for i in range(1, len(lost)) if lost[i] and lost[i - 1]), after)

    # Keys received complete: the sender emits each key as 3 consecutive key
    # frames; the key is lost if any of them is lost
    keys = keys_ok = 0
    i = 0
    while i < len(sent):
        if tc(sent[i]) == KEY_TC:
            keys += 1
            keys_ok += all(rx_t[k] is not None for k in range(i, i + KEY_FRAGMENTS))
            i += KEY_FRAGMENTS
        else:
            i += 1

    out = dict(r, start_utc=cfg.get("start_utc"), loss_after_loss_pct=burst,
               keys_sent=keys, keys_complete_pct=pct(keys_ok, keys),
               T=cfg["tesla"]["interval_s"], d=cfg["tesla"]["disclosure_delay"],
               max_error=cfg["tesla"]["max_error_s"],
               sent=len(sent), received=len(frames), unmatched=unmatched,
               duration_s=float(frames[-1]["t"]) if frames else 0.0,
               loss_pct=loss(lambda h: True), loss_real_pct=loss(is_real),
               loss_mac_pct=loss(lambda h: tc(h) == AUTH_TC),
               loss_key_pct=loss(lambda h: tc(h) == KEY_TC))

    # MAC verdicts: one per (icao, t_mac). pending = MACs received without a
    # verdict (their key never arrived, e.g. at the end of the run)
    macs = {(row["icao"], row["t_mac"]): row["status"] for row in lat}
    v = Counter(macs.values())
    mac_rx = sum(1 for i, h in enumerate(sent) if tc(h) == AUTH_TC and rx_t[i] is not None)
    out.update(mac_received=mac_rx, authentic=v["authentic"], unverified=v["unverified"],
               unsafe=v["unsafe"], pending=mac_rx - len(macs))

    # H2: real frames authenticated (one latency row per frame of an AUTHENTIC MAC)
    # as a percentage of the real frames transmitted. The value expected over the
    # air is computed in ota_tesla_table from the offline run of the same file.
    real_sent = sum(1 for h in sent if is_real(h))
    auth_frames = sum(1 for row in lat if row["status"] == "authentic" and row["t_frame"])
    out.update(real_sent=real_sent, auth_frames=auth_frames,
               auth_pct=pct(auth_frames, real_sent),
               unsafe_rate_pct=pct(v["unsafe"], len(macs)))

    # Latency (frames of AUTHENTIC MACs): total = verdict - frame arrival,
    # split into waiting for the MAC (MAC arrival - frame arrival) and
    # waiting for the key (verdict - MAC arrival)
    rows = [row for row in lat if row["status"] == "authentic" and row["t_frame"]]
    total = [float(row["latency"]) for row in rows]
    group = [float(row["t_mac"]) - float(row["t_frame"]) for row in rows]
    key = [float(row["t_verdict"]) - float(row["t_mac"]) for row in rows]
    out.update(lat_n=len(total), lat_mean=st.mean(total) if total else float("nan"),
               lat_median=st.median(total) if total else float("nan"),
               lat_p95=quantile(total, 0.95), lat_max=max(total) if total else float("nan"),
               wait_mac_median=st.median(group) if group else float("nan"),
               wait_key_median=st.median(key) if key else float("nan"))
    out["_lat"], out["_wait_mac"], out["_wait_key"] = total, group, key

    # Receiver clock against the offline run of the same .raw: the offline run
    # follows the sender's schedule without radio, so the difference of the
    # arrival times of the same frame shows how much the over-the-air timing
    # varies (offset_min / offset_max). Frames sent more than once are skipped.
    off_dir = os.path.join(base, "offline", r["dir"].split(os.sep)[-2], r["ds"])
    off_name = re.sub(r"_r\d+$", "", r["name"])
    off_path = os.path.join(off_dir, off_name + "_frames.csv")
    out["offset_min"] = out["offset_max"] = float("nan")
    if r["mode"] == "over_the_air" and os.path.exists(off_path):
        count = Counter(sent)
        t_off = {fr["hex"]: float(fr["t"]) for fr in read_csv(off_path) if count[fr["hex"]] == 1}
        d = [float(fr["t"]) - t_off[fr["hex"]] for fr in frames if fr["hex"] in t_off]
        if d:
            out["offset_min"], out["offset_max"] = min(d), max(d)

    # Clock error (runs with an agreed start time): reception time minus sending
    # time of each frame. The sending time is the position of the frame in the
    # transmitted file (sent_<...>_pos.csv) divided by the sample rate. Same
    # computation as clock_error.py; frames sent more than once are skipped.
    # The NTP values come from _clock.json, which also has the measurement
    # taken after the run (the copy in _config.json only has the one before).
    out.update(clock_min=float("nan"), clock_median=float("nan"), clock_max=float("nan"),
               ntp_unc=float("nan"), ntp_drift=float("nan"))
    if cfg.get("clock"):
        pos_rows = read_csv(sent_path(base, r)[:-len(".txt")] + "_pos.csv")
        count = Counter(x["hex"] for x in pos_rows)
        rate = cfg["radio"]["sample_rate"]
        t_tx = {x["hex"]: int(x["sample"]) / rate for x in pos_rows if count[x["hex"]] == 1}
        err = [float(fr["t"]) - t_tx[fr["hex"]] for fr in frames if fr["hex"] in t_tx]
        clock = cfg["clock"]
        if os.path.exists(prefix + "_clock.json"):
            with open(prefix + "_clock.json") as f:
                clock = json.load(f)
        if err:
            out.update(clock_min=min(err), clock_median=st.median(err), clock_max=max(err))
        out["ntp_unc"] = clock["begin"]["uncertainty_s"]
        if clock.get("drift_s") is not None:
            out["ntp_drift"] = clock["drift_s"]

    # Attacks: frames that are not in the plain TESLA run of the same
    # configuration. An attack is lost if the attack frame or the MAC that
    # judges it was not received; accepted if that MAC was AUTHENTIC (must
    # never happen); detected if it was UNSAFE or UNVERIFIED.
    out.update(attacks=0, attack_detected=0, attack_lost=0, attack_accepted=0, attack_no_verdict=0)
    if r["test"] in ("unsafe", "forged"):
        base_sent = Counter(read_lines(os.path.join(base, "sent", f"sent_{r['ds']}_{r['cfg']}.txt")))
        new = [i for i, h in enumerate(sent) if h not in base_sent]
        if r["test"] == "unsafe":       # attacker's MAC
            cases = [(i, i) for i in new if tc(sent[i]) == AUTH_TC]
            detected = "unsafe"
        else:                           # forged frame, then the legitimate MAC that covers it
            cases = [(i, i + 1) for i in new]
            detected = "unverified"
        for attack_i, mac_i in cases:
            out["attacks"] += 1
            if rx_t[attack_i] is None or rx_t[mac_i] is None:
                out["attack_lost"] += 1
                continue
            s = verdict_of(lat, sent[mac_i], rx_t[mac_i])
            if "authentic" in s:
                out["attack_accepted"] += 1
            elif detected in s or s & {"unsafe", "unverified"}:
                out["attack_detected"] += 1
            else:
                out["attack_no_verdict"] += 1
    return out


# ------------------------------------------------------------------ tables

def overhead(base):
    """Frames of each plain TESLA sent file, by kind (real, MAC, key), the
    frame rate, and the overhead: extra frames as % of the real frames."""
    rows = []
    for ds in DATASETS:
        for cfg in CONFIGS:
            p = os.path.join(base, "sent", f"sent_{ds}_{cfg}.txt")
            if not os.path.exists(p):
                continue
            c = Counter("mac" if tc(h) == AUTH_TC else "key" if tc(h) == KEY_TC else "real"
                        for h in read_lines(p))
            total = sum(c.values())
            rows.append(dict(dataset=ds, config=cfg, real=c["real"], mac=c["mac"], key=c["key"],
                             total=total, rate=total / DURATION_S,
                             overhead_pct=pct(c["mac"] + c["key"], c["real"]),
                             mac_pct=pct(c["mac"], c["real"]), key_pct=pct(c["key"], c["real"])))
    return rows


def offline_table(runs):
    """One row per offline run: loss, MAC verdicts and attacks detected."""
    rows = []
    for r in runs:
        if r["mode"] != "offline":
            continue
        rows.append(dict(test=r["test"], dataset=r["ds"], config=r["cfg"] or "-",
                         sent=r["sent"], received=r["received"], loss_pct=r["loss_pct"],
                         authentic=r["authentic"], unverified=r["unverified"], unsafe=r["unsafe"],
                         attacks=r["attacks"], detected=r["attack_detected"],
                         accepted=r["attack_accepted"]))
    return rows


def ota_tesla_table(runs):
    """Over-the-air TESLA runs, one row per dataset and configuration: mean and
    s.d. over the repetitions, latency pooled over all repetitions, and the
    expected values used in the paper (see the comments below)."""
    rows = []
    for ds in DATASETS:
        for cfg in CONFIGS:
            rs = [r for r in runs if r["mode"] == "over_the_air" and r["test"] == "tesla"
                  and r["ds"] == ds and r["cfg"] == cfg]
            if not rs:
                continue
            # H2, expected authenticated fraction: the offline run of the same file
            # (no loss; already without the UNSAFE MACs and the MACs at the end of
            # the run, whose key is never disclosed) times the probability that,
            # with independent losses, both frames of the group and the MAC arrive.
            # The ** 2 assumes groups of 2 real frames (GROUP_SIZE). Lost keys
            # are left out: a later key recovers them.
            off = [r for r in runs if r["mode"] == "offline" and r["test"] == "tesla"
                   and r["ds"] == ds and r["cfg"] == cfg]
            for r in rs:
                r["auth_expected_pct"] = (off[0]["auth_pct"] * (1 - r["loss_real_pct"] / 100) ** 2
                                          * (1 - r["loss_mac_pct"] / 100)) if off else float("nan")
            row = dict(dataset=ds, config=cfg, runs=len(rs),
                       auth_offline_pct=off[0]["auth_pct"] if off else float("nan"))
            for k in ("loss_pct", "loss_after_loss_pct", "keys_complete_pct", "loss_key_pct", "loss_real_pct", "loss_mac_pct", "authentic", "unverified", "unsafe", "pending",
                      "lat_median", "lat_p95", "unsafe_rate_pct", "auth_pct", "auth_expected_pct"):
                row[k + "_mean"], row[k + "_sd"] = mean_sd([r[k] for r in rs])
            # Expected % of legitimate MACs marked UNSAFE: with d = 1, K_i is
            # disclosed at the start of interval i + 1, so a MAC sent in the last
            # delta seconds of interval i fails the safety condition: delta / T
            # of the MACs. With d >= 2 there is a whole interval of margin: 0.
            row["unsafe_rate_expected"] = 100 * rs[0]["max_error"] / rs[0]["T"] if rs[0]["d"] == 1 else 0.0
            # Latency pooled over all repetitions; 7 s and 10 s are the ESASSP limits
            pooled = [x for r in rs for x in r["_lat"]]
            row["lat_pooled_median"] = st.median(pooled)
            row["lat_pooled_p95"] = quantile(pooled, 0.95)
            row["lat_over_7s_pct"] = pct(sum(x > 7 for x in pooled), len(pooled))
            row["lat_over_10s_pct"] = pct(sum(x > 10 for x in pooled), len(pooled))
            row["wait_mac_median"] = st.median([x for r in rs for x in r["_wait_mac"]])
            row["wait_key_median"] = st.median([x for r in rs for x in r["_wait_key"]])
            row["offset_abs_max"] = max(max(abs(r["offset_min"]), abs(r["offset_max"])) for r in rs)
            rows.append(row)
    return rows


def control_table(runs, over):
    """Testbed validation: loss of real frames with and without TESLA at the
    same frame rate, for each frame rate."""
    rate = {(o["dataset"], o["config"]): o["rate"] for o in over}
    rows = []
    for ds in DATASETS:
        for cfg in CONFIGS:
            ctl = [r["loss_real_pct"] for r in runs if r["mode"] == "over_the_air"
                   and r["test"] == "control" and r["ds"] == ds and r["cfg"] == cfg]
            tes = [r["loss_real_pct"] for r in runs if r["mode"] == "over_the_air"
                   and r["test"] == "tesla" and r["ds"] == ds and r["cfg"] == cfg]
            if not ctl or not tes:
                continue
            cm, cs = mean_sd(ctl)
            tm, ts = mean_sd(tes)
            rows.append(dict(dataset=ds, config=cfg, rate=rate.get((ds, cfg), float("nan")),
                             control_runs=len(ctl), control_loss_mean=cm,
                             control_loss_sd=cs, tesla_runs=len(tes), tesla_real_loss_mean=tm,
                             tesla_real_loss_sd=ts, difference=tm - cm))
    return rows


def clock_table(runs):
    """Clock error over the air, per dataset: the TESLA runs of each
    configuration, and the control and attack runs together."""
    rows = []
    for ds in DATASETS:
        groups = [(CONFIG_LABEL[c], lambda r, c=c: r["test"] == "tesla" and r["cfg"] == c) for c in CONFIGS]
        groups.append(("Other", lambda r: r["test"] != "tesla"))
        for name, keep in groups:
            rs = [r for r in runs if r["mode"] == "over_the_air" and r["ds"] == ds and keep(r)
                  and r["clock_median"] == r["clock_median"]]
            if not rs:
                continue
            rows.append(dict(dataset=ds, group=name, runs=len(rs),
                             clock_min=min(r["clock_min"] for r in rs),
                             median_low=min(r["clock_median"] for r in rs),
                             median_high=max(r["clock_median"] for r in rs),
                             clock_max=max(r["clock_max"] for r in rs),
                             ntp_unc_max=max(r["ntp_unc"] for r in rs),
                             drift_abs_max=max(abs(r["ntp_drift"]) for r in rs)))
    return rows


def attack_table(runs):
    """One row per attack run (offline and over the air): attacks injected,
    received, detected, lost, accepted and left without a verdict."""
    rows = []
    for r in runs:
        if r["test"] not in ("unsafe", "forged"):
            continue
        rows.append(dict(mode=r["mode"], attack="late-MAC" if r["test"] == "unsafe" else "forged",
                         dataset=r["ds"], config=r["cfg"], attacks=r["attacks"],
                         received=r["attacks"] - r["attack_lost"], detected=r["attack_detected"],
                         lost=r["attack_lost"], accepted=r["attack_accepted"],
                         no_verdict=r["attack_no_verdict"]))
    return rows


# ------------------------------------------------------------------ output

def fmt(x, nd=1):
    """Number as text: floats with nd decimals ("nan" if missing)."""
    if isinstance(x, float):
        return "nan" if x != x else f"{x:.{nd}f}"
    return str(x)


def write_csv(path, rows):
    """Writes rows (dicts) to a CSV file, floats with 4 decimals. Keys starting
    with "_" (internal lists) are left out. Nothing is written if empty."""
    if not rows:
        return
    keys = [k for k in rows[0] if not k.startswith("_")]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({k: fmt(v, 4) if isinstance(v, float) else v for k, v in row.items()})


def pm(m, s, nd=1):
    """Mean and s.d. as LaTeX, e.g. $12.8\\pm0.5$."""
    return f"${m:.{nd}f}\\pm{s:.{nd}f}$"


def latex_table(caption, label, header, body, align, colsep=3.5):
    """Narrow table for one column of a two-column paper: small font, tight
    columns, the first column only written when it changes (with a rule).
    `header` is a list of header lines (LaTeX, without the final \\\\; a line
    starting with \\cmidrule is written as is). A `body` item that is a string
    is a section title spanning the whole table."""
    ncols = len(align)
    lines = ["\\begin{table}[t]", "\\centering", "\\footnotesize", f"\\setlength{{\\tabcolsep}}{{{colsep}pt}}",
             f"\\caption{{{caption}}}", f"\\label{{{label}}}",
             f"\\begin{{tabular}}{{{align}}}", "\\toprule"]
    lines += [h if h.startswith("\\cmidrule") else h + " \\\\" for h in header]
    lines.append("\\midrule")
    prev, first_row = None, True
    for row in body:
        if isinstance(row, str):
            if not first_row:
                lines.append("\\midrule")
            lines.append(f"\\multicolumn{{{ncols}}}{{l}}{{\\emph{{{row}}}}} \\\\")
            prev, first_row = None, False
            continue
        row = [str(c) for c in row]
        if prev is not None and row[0] != prev:
            lines.append("\\midrule")
        first = row[0] if row[0] != prev else ""
        prev, first_row = row[0], False
        lines.append(" & ".join([first] + row[1:]) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
    return "\n".join(lines)


def sections(rows, _key, label):
    """Body with a section title before each group of rows with the same key."""
    body, prev = [], None
    for k, row in rows:
        if k != prev:
            body.append(label(k))
            prev = k
        body.append(row)
    return body


def attack_rows(att, cl):
    """Rows of the attacks table, with a total after the rows of each mode."""
    rows = []
    for i, o in enumerate(att):
        new_group = i == 0 or (att[i - 1]["mode"], att[i - 1]["attack"], att[i - 1]["dataset"]) \
            != (o["mode"], o["attack"], o["dataset"])
        rows.append((o["mode"], ["Late MAC" if o["attack"] == "late-MAC" else "Forged",
                                 o["dataset"] if new_group else "", cl(o["config"]),
                                 o["attacks"], o["detected"], o["lost"], o["accepted"]]))
        if i == len(att) - 1 or att[i + 1]["mode"] != o["mode"]:
            same = [x for x in att if x["mode"] == o["mode"]]
            rows.append((o["mode"], ["\\textbf{Total}", "", ""]
                         + [sum(x[k] for x in same) for k in ("attacks", "detected", "lost", "accepted")]))
    return rows


def latex(over, off, ota, ctl, att, clk):
    """The LaTeX tables of the paper (overhead, offline, control, TESLA over
    the air, latency, attacks, clock), as one string."""
    cl = lambda c: CONFIG_LABEL.get(c, "--")
    see = "Configurations as in Table~\\ref{tab:overhead}."
    parts = []
    parts.append(latex_table(
        "Frames transmitted in 120\\,s of replayed traffic, and overhead of TESLA: extra (MAC "
        f"and key) frames as a percentage of the real frames. {CONFIG_LEGEND}.", "tab:overhead",
        [" & & \\multicolumn{3}{c}{Frames} & Overhead", "\\cmidrule(lr){3-5}",
         "Dataset & Config. & Real & MAC & Key & (\\%)"],
        [[o["dataset"], cl(o["config"]), o["real"], o["mac"], o["key"], f"{o['overhead_pct']:.0f}"]
         for o in over], "llrrrr"))
    parts.append(latex_table(
        "Offline runs (no radio): loss of frames, verdicts of the MACs received, and attacks "
        "detected. The control has no MACs. In the late MAC runs, the \\texttt{UNSAFE} MACs "
        "include the attacks and, with B and C, legitimate MACs rejected because of the clock "
        f"tolerance. {see}", "tab:offline",
        [" & & Loss & \\multicolumn{3}{c}{MAC verdicts} & Attacks", "\\cmidrule(lr){4-6}",
         "Dataset & Config. & (\\%) & Authentic & Unverified & Unsafe & detected"],
        # The offline control has the timing of configuration A and no MACs
        sections([(o["test"], [o["dataset"], "A" if o["test"] == "control" else cl(o["config"]),
                               f"{o['loss_pct']:.2f}"]
                   + (["--", "--", "--"] if o["test"] == "control"
                      else [o["authentic"], o["unverified"], o["unsafe"]])
                   + [f"{o['detected']}/{o['attacks']}" if o["attacks"] else "--"])
                  for o in off], "test", lambda t: TEST_LABEL[t]),
        "llrrrrr"))
    parts.append(latex_table(
        "Testbed validation over the air: loss of real frames (\\%, mean$\\pm$s.d. of 3 runs) "
        "without TESLA (control) and with TESLA, at the same frame rate; $\\Delta$ is TESLA minus "
        f"control, in percentage points. {see}", "tab:control",
        [" & & & \\multicolumn{2}{c}{Loss (\\%)} & ", "\\cmidrule(lr){4-5}",
         "Dataset & Config. & Frames/s & Control & TESLA & $\\Delta$"],
        [[o["dataset"], cl(o["config"]), f"{o['rate']:.0f}", pm(o["control_loss_mean"], o["control_loss_sd"]),
          pm(o["tesla_real_loss_mean"], o["tesla_real_loss_sd"]), f"{o['difference']:+.1f}"]
         for o in ctl], "llrrrr"))
    parts.append(latex_table(
        "TESLA runs, in \\%: loss of real frames over the air (mean$\\pm$s.d. of 3 runs); "
        "frames lost when the previous frame on the channel was also lost (mean$\\pm$s.d.); "
        "legitimate MACs classified \\texttt{UNSAFE} over the air, with the expected $\\delta/T$ "
        "in parentheses; and real frames authenticated offline and over the air (H2). The "
        "difference between the offline and the over-the-air columns is mainly the effect of the "
        f"frame loss. {see}", "tab:ota",
        [" & & Loss of & Lost after & MACs & \\multicolumn{2}{c}{Frames authenticated}", "\\cmidrule(lr){6-7}",
         "Dataset & Config. & real frames & a loss & UNSAFE & Offline & Over the air"],
        [[o["dataset"], cl(o["config"]), pm(o["loss_real_pct_mean"], o["loss_real_pct_sd"]),
          pm(o["loss_after_loss_pct_mean"], o["loss_after_loss_pct_sd"]),
          f"{o['unsafe_rate_pct_mean']:.1f} ({o['unsafe_rate_expected']:.0f})",
          f"{o['auth_offline_pct']:.1f}", f"{o['auth_pct_mean']:.1f}"]
         for o in ota], "llrrrrr", colsep=2.0))
    parts.append(latex_table(
        "Over-the-air authentication latency, from the reception of a frame to the verdict of its "
        "MAC, over the 3 runs: median and 95th percentile, frames above the 10\\,s ESASSP limit, "
        "median wait for the MAC and for the key, key frames lost, and keys received complete "
        f"(all three fragments). Key values are the mean over the runs. {see}", "tab:latency",
        [" & & \\multicolumn{2}{c}{Latency (s)} & \\% frames & \\multicolumn{2}{c}{Wait (s)} "
         "& \\multicolumn{2}{c}{Keys (\\%)}",
         "\\cmidrule(lr){3-4} \\cmidrule(lr){6-7} \\cmidrule(lr){8-9}",
         "Dataset & Config. & Median & p95 & $>$10\\,s & MAC & Key & Fr. lost & Complete"],
        [[o["dataset"], cl(o["config"]), f"{o['lat_pooled_median']:.1f}", f"{o['lat_pooled_p95']:.1f}",
          f"{o['lat_over_10s_pct']:.1f}", f"{o['wait_mac_median']:.2f}", f"{o['wait_key_median']:.2f}",
          f"{o['loss_key_pct_mean']:.1f}", f"{o['keys_complete_pct_mean']:.0f}"]
         for o in ota], "llrrrrrrr", colsep=2.5))
    parts.append(latex_table(
        "Attacks injected and their outcome: detected (\\texttt{UNSAFE} for late MAC, "
        "\\texttt{UNVERIFIED} for forged), lost in the channel, or accepted as \\texttt{AUTHENTIC}. "
        f"{see}", "tab:attacks",
        [" & & & \\multicolumn{4}{c}{Attacks}", "\\cmidrule(lr){4-7}",
         "Attack & Dataset & Config. & Injected & Detected & Lost & Accepted"],
        sections(attack_rows(att, cl), "mode", lambda m: "Offline" if m == "offline" else "Over the air"),
        "lllrrrr"))
    parts.append(latex_table(
        "Clock error over the air: time at which the receiver recorded each frame minus the time "
        "at which it was sent, in seconds. A positive value means that the frame was recorded "
        "later than it was sent; the security condition requires values above $-\\delta = -0.1$\\,s. "
        "Min and max: over all frames of the runs; median: range of the medians of the runs; "
        "NTP: largest uncertainty of the offset measurement (ms); drift: largest change of the "
        "offset during a run (ms). Other: control and attack runs. "
        f"{see}", "tab:clock",
        [" & & & \\multicolumn{3}{c}{Error (s)} & \\multicolumn{2}{c}{NTP (ms)}",
         "\\cmidrule(lr){4-6} \\cmidrule(lr){7-8}",
         "Dataset & Config. & Runs & Min & Median & Max & Unc. & Drift"],
        [[o["dataset"], o["group"], o["runs"], f"{o['clock_min']:+.3f}",
          f"{o['median_low']:+.3f}--{o['median_high']:.3f}", f"{o['clock_max']:+.3f}",
          f"{1000 * o['ntp_unc_max']:.0f}", f"{1000 * o['drift_abs_max']:.1f}"] for o in clk],
        "llrrrrrr"))
    return "\n".join(parts)


def print_table(title, rows, cols):
    """Prints the columns `cols` of rows as an aligned text table."""
    print(f"\n== {title}")
    if not rows:
        print("   (no runs)")
        return
    w = {c: max(len(c), *(len(fmt(r[c])) for r in rows)) for c in cols}
    print("   " + "  ".join(c.rjust(w[c]) for c in cols))
    for r in rows:
        print("   " + "  ".join(fmt(r[c]).rjust(w[c]) for c in cols))


def main():
    p = argparse.ArgumentParser(description="Analysis of the 868 MHz TESLA tests")
    p.add_argument("--base", default=DEFAULT_BASE, help="folder with offline/, over_the_air/ and sent/")
    p.add_argument("--out", default=None, help="output folder (default: <base>/results)")
    p.add_argument("--tex", default=None, help="LaTeX tables (default: <out>/tables.tex)")
    args = p.parse_args()
    out = args.out or os.path.join(args.base, "results")
    args.tex = args.tex or os.path.join(out, "tables.tex")
    os.makedirs(out, exist_ok=True)

    runs = [analyse_run(args.base, r) for r in find_runs(args.base)]
    order = ["tesla", "control", "unsafe", "forged"]
    runs.sort(key=lambda r: (r["mode"], order.index(r["test"]), DATASETS.index(r["ds"]),
                             r["cfg"] or "", r["rep"]))
    for r in runs:
        if r["unmatched"]:
            print(f"WARNING: {r['name']} ({r['mode']}): {r['unmatched']} received frames not in the sent file")
        if r["attack_accepted"]:
            print(f"WARNING: {r['name']} ({r['mode']}): {r['attack_accepted']} attacks ACCEPTED")

    over, off, ota = overhead(args.base), offline_table(runs), ota_tesla_table(runs)
    ctl, att = control_table(runs, over), attack_table(runs)
    clk = clock_table(runs)

    # Folders relative to --base (e.g. over_the_air/tesla/PT), so runs.csv has
    # no local paths and does not depend on where the runs are stored
    write_csv(os.path.join(out, "runs.csv"), [dict(r, dir=os.path.relpath(r["dir"], args.base)) for r in runs])
    write_csv(os.path.join(out, "overhead.csv"), over)
    write_csv(os.path.join(out, "offline.csv"), off)
    write_csv(os.path.join(out, "ota_tesla.csv"), ota)
    write_csv(os.path.join(out, "ota_control_vs_tesla.csv"), ctl)
    write_csv(os.path.join(out, "attacks.csv"), att)
    write_csv(os.path.join(out, "clock.csv"), clk)
    with open(args.tex, "w") as f:
        f.write(latex(over, off, ota, ctl, att, clk))

    print_table("Overhead", over, ["dataset", "config", "real", "mac", "key", "total", "rate",
                                   "mac_pct", "key_pct", "overhead_pct"])
    print_table("Offline", off, ["test", "dataset", "config", "sent", "received", "loss_pct",
                                 "authentic", "unverified", "unsafe", "attacks", "detected", "accepted"])
    print_table("Over the air - runs", [r for r in runs if r["mode"] == "over_the_air"],
                ["test", "ds", "cfg", "rep", "sent", "received", "loss_real_pct", "authentic",
                 "unverified", "unsafe", "pending", "lat_median", "lat_p95", "offset_min", "offset_max"])
    print_table("Over the air - TESLA per configuration", ota,
                ["dataset", "config", "runs", "loss_real_pct_mean", "loss_real_pct_sd", "loss_mac_pct_mean",
                 "unsafe_rate_pct_mean", "unsafe_rate_expected", "auth_offline_pct", "auth_pct_mean", "auth_pct_sd",
                 "auth_expected_pct_mean", "loss_pct_mean", "loss_after_loss_pct_mean", "offset_abs_max"])
    print_table("Over the air - latency (pooled over runs, s)", ota,
                ["dataset", "config", "lat_pooled_median", "lat_pooled_p95", "lat_over_7s_pct",
                 "lat_over_10s_pct", "wait_mac_median", "wait_key_median", "keys_complete_pct_mean",
                 "keys_complete_pct_sd"])
    print_table("Over the air - control vs TESLA (loss of real frames, %)", ctl,
                ["dataset", "config", "rate", "control_loss_mean", "control_loss_sd", "tesla_real_loss_mean",
                 "tesla_real_loss_sd", "difference"])
    print_table("Attacks", att, ["mode", "attack", "dataset", "config", "attacks", "received",
                                 "detected", "lost", "accepted", "no_verdict"])
    print_table("Over the air - clock error (s)", clk, ["dataset", "group", "runs", "clock_min",
                "median_low", "median_high", "clock_max", "ntp_unc_max", "drift_abs_max"])
    print(f"\nCSV written to {out}/, LaTeX tables to {args.tex}")


if __name__ == "__main__":
    main()
