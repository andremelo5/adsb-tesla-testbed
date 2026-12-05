# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/analysis/plot_latency.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: Figure of the authentication latency in the over-the-air TESLA
#          runs (latency = time from the reception of a frame to the verdict
#          of its MAC, see tesla/receiver.py).
#
# What the figure shows: one row per dataset (PT, LHR) and configuration
#   (A, B, C), with the latencies of all AUTHENTIC frames of its repetitions
#   pooled together. Each row is a bar from the median (circle) to the 95th
#   percentile (diamond), with both values written. Dashed vertical lines mark
#   7 s and 10 s, the latency limits of ESASSP used in the paper.
#   The values are the same as lat_pooled_median and lat_pooled_p95 in
#   ota_tesla.csv (analyze_tests.py), computed with the same functions.
#
# Input: the runs found by analyze_tests.find_runs() under --base (only the
#   over-the-air runs of the "tesla" test), and their _latency.csv files.
#
# Output: --out (PDF, sized for one column of a two-column paper, 3.5 x 2.5
#   inches, serif font) and a PNG copy at 300 dpi next to it.
#
# Usage:
#   cd src/analysis && python plot_latency.py [--base DIR] [--out FILE.pdf]
#     --base  folder with the runs (default: data/tests, as analyze_tests.py)
#     --out   default: <base>/results/latency.pdf
#
# Requirements: matplotlib.
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================

import argparse
import os
import statistics as st

import matplotlib
matplotlib.use("Agg")       # no window: the figure is only written to files
import matplotlib.pyplot as plt  # noqa: E402

import analyze_tests as a  # noqa: E402  (same folder: find_runs, quantile, labels)

# One colour per configuration (A, B, C); the values are also written as text,
# so the figure can be read without the colours
COLOR = {"T1_d2": "#2a78d6", "T2_d1": "#eb6834", "T5_d1": "#1baf7a"}
INK, MUTED = "#1f1f1e", "#6b6a64"   # text and axes
LIMITS = (7, 10)                    # ESASSP latency limits (s), dashed lines


def latencies(base):
    """Latencies (s) of the AUTHENTIC frames of the over-the-air TESLA runs,
    pooled over the repetitions: {(dataset, config): [latency, ...]}."""
    out = {}
    for r in a.find_runs(base):
        if r["mode"] != "over_the_air" or r["test"] != "tesla":
            continue
        rows = a.read_csv(os.path.join(r["dir"], r["name"]) + "_latency.csv")
        out.setdefault((r["ds"], r["cfg"]), []).extend(
            float(x["latency"]) for x in rows if x["status"] == "authentic" and x["t_frame"])
    return out


def main():
    p = argparse.ArgumentParser(description="Figure of the authentication latency over the air")
    p.add_argument("--base", default=a.DEFAULT_BASE, help="folder with the runs")
    p.add_argument("--out", default=None, help="output PDF (default: <base>/results/latency.pdf)")
    args = p.parse_args()
    args.out = args.out or os.path.join(args.base, "results", "latency.pdf")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)

    data = latencies(args.base)
    # Style of the paper: serif font, 8 pt, fonts embedded as TrueType (42)
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                         "font.size": 8, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
                         "xtick.color": MUTED, "ytick.color": INK, "pdf.fonttype": 42})
    fig, ax = plt.subplots(figsize=(3.5, 2.5))

    # One row per (dataset, config), top to bottom, with a gap between datasets
    rows, y, ticks, labels, groups = [], 0, [], [], []
    for ds in a.DATASETS:
        top = y
        for cfg in a.CONFIGS:
            rows.append((ds, cfg, y))
            ticks.append(y)
            labels.append(a.CONFIG_LABEL[cfg])
            y -= 1
        groups.append((ds, (top + y + 1) / 2))      # centre of the group, for its label
        y -= 0.8

    # Bar from the median to the p95, markers at both ends and the values
    # written beside them (offsets in seconds, on the x axis)
    x_max = 0
    for ds, cfg, yy in rows:
        xs = data.get((ds, cfg), [])
        if not xs:
            continue
        med, p95 = st.median(xs), a.quantile(xs, 0.95)
        x_max = max(x_max, p95)
        c = COLOR[cfg]
        ax.plot([med, p95], [yy, yy], color=c, lw=5, solid_capstyle="round", alpha=0.35, zorder=2)
        ax.plot(med, yy, "o", color=c, ms=6, zorder=3, mec="white", mew=0.8)
        ax.plot(p95, yy, "D", color=c, ms=5.5, zorder=3, mec="white", mew=0.8)
        box = dict(boxstyle="square,pad=0.1", fc="white", ec="none")
        ax.text(med - 0.4, yy, f"{med:.1f}", ha="right", va="center", fontsize=7, color=INK, bbox=box, zorder=4)
        ax.text(p95 + 0.5, yy, f"{p95:.1f}", ha="left", va="center", fontsize=7, color=INK, bbox=box, zorder=4)

    # ESASSP limits
    for x in LIMITS:
        ax.axvline(x, color=INK, lw=0.9, ls=(0, (3, 2)), zorder=1)
        ax.text(x, 1.01, f"{x} s", transform=ax.get_xaxis_transform(), ha="center", va="bottom",
                fontsize=7, color=INK)

    # Axes: configuration letters on the y axis, dataset names beside each group
    ax.set_yticks(ticks)
    ax.set_yticklabels(labels)
    ax.tick_params(axis="y", length=0)
    for ds, yc in groups:
        ax.text(-0.09, yc, ds, transform=ax.get_yaxis_transform(), ha="right", va="center",
                fontsize=8, fontweight="bold", color=INK)
    ax.set_ylim(y + 0.3, ticks[0] + 0.7)
    # At least 0-20 s; wider if some p95 needs it. Ticks every 5 s.
    x_hi = max(20, x_max + 2.5)
    ax.set_xlim(0, x_hi)
    ax.set_xticks(range(0, int(x_hi) + 1, 5))
    ax.set_xlabel("Authentication latency (s)")
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)

    # Legend for the two markers (the colour is already given by the row label)
    ax.plot([], [], "o", color=MUTED, ms=5, label="median")
    ax.plot([], [], "D", color=MUTED, ms=4.5, label="95th percentile")
    fig.legend(loc="lower center", ncol=2, fontsize=7, frameon=False, handletextpad=0.3,
               columnspacing=1.5, bbox_to_anchor=(0.55, 0.0))

    fig.tight_layout(pad=0.3, rect=(0, 0.07, 1, 1))
    fig.subplots_adjust(left=0.17)
    fig.savefig(args.out)
    fig.savefig(args.out.rsplit(".", 1)[0] + ".png", dpi=300)
    print(f"written {args.out}")


if __name__ == "__main__":
    main()
