# Turns results/<scale>.csv into the figures, the results table and the
# numbers quoted in the report, so a rerun updates everything:
#
#   python3 experiments/plot.py --scale small
#
# Writes results/<scale>_fig_hitrate.pdf, results/<scale>_fig_mixed.pdf,
# results/<scale>_table.tex, results/<scale>_numbers.tex and
# results/<scale>_spread.tex.
import argparse, csv, os, statistics
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLOR = {"lru": "#257de0", "2q": "#f47230"}       # categorical slots 1 and 2
NAME = {"lru": "LRU", "2q": "2Q", "none": "No cache"}
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e4e4e4"

plt.rcParams.update({
    "font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False,
})


def load(path):
    rows = list(csv.DictReader(open(path)))
    for r in rows:
        for k in ("cache_frac", "block_hit", "inode_hit", "zipf_block_hit",
                  "lat_median_us", "lat_p99_us", "log_reads", "base_log_reads"):
            r[k] = float(r[k]) if r[k] != "" else None
    return rows


def pick(rows, **want):
    return [r for r in rows if all(str(r[k]) == str(v) for k, v in want.items())]


def agg(vals):
    return statistics.mean(vals), min(vals), max(vals)


def fig_hitrate(rows, out):
    fracs = sorted({r["cache_frac"] for r in rows if r["policy"] != "none"})
    xs = [f * 100 for f in fracs]
    fig, axes = plt.subplots(1, 2, figsize=(5.8, 1.95), sharey=True)
    for ax, wl, title in ((axes[0], "zipf", "Skewed (Zipf) workload"),
                          (axes[1], "scan", "Looping scan")):
        for pol, mk in (("lru", "o"), ("2q", "s")):
            m, lo, hi = zip(*[agg([r["block_hit"] * 100 for r in pick(rows, workload=wl, policy=pol, cache_frac=f)])
                              for f in fracs])
            ax.errorbar(xs, m, yerr=[[a - b for a, b in zip(m, lo)], [c - a for a, c in zip(m, hi)]],
                        color=COLOR[pol], marker=mk, markersize=4.5, linewidth=1.6,
                        capsize=2, label=NAME[pol])
        ax.set_title(title, fontsize=9, color=INK, loc="left")
        ax.set_xticks(xs)
        ax.set_xticklabels(["%d%%" % x for x in xs])
        ax.set_xlabel("Cache size (% of 8 MB data)")
        ax.set_ylim(-3, 100)
    axes[0].set_ylabel("Data-block hit rate (%)")
    axes[0].legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def fig_mixed(rows, out, frac=0.25):
    everys = sorted({int(r["scan_every"]) for r in rows if r["workload"] == "mixed"}, reverse=True)
    groups = [("none", "zipf", None)] + [(format(e, ","), "mixed", e) for e in everys]
    fig, ax = plt.subplots(figsize=(3.7, 1.95))
    width = 0.36
    for i, pol in enumerate(("lru", "2q")):
        means, errs = [], [[], []]
        for _, wl, e in groups:
            sel = pick(rows, workload=wl, policy=pol, cache_frac=frac)
            if e is not None:
                sel = [r for r in sel if int(r["scan_every"]) == e]
            m, lo, hi = agg([r["zipf_block_hit"] * 100 for r in sel])
            means.append(m); errs[0].append(m - lo); errs[1].append(hi - m)
        pos = [g + (i - 0.5) * (width + 0.03) for g in range(len(groups))]
        bars = ax.bar(pos, means, width, yerr=errs, capsize=2, color=COLOR[pol],
                      label=NAME[pol], error_kw=dict(ecolor=MUTED, linewidth=0.8))
        for b, m in zip(bars, means):
            ax.text(b.get_x() + b.get_width() / 2, m + 2, "%.0f" % m, ha="center",
                    va="bottom", fontsize=8, color=INK)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([g[0] for g in groups])
    ax.set_xlabel("Full scan every N reads")
    ax.set_ylabel("Hit rate on Zipf reads (%)")
    ax.set_ylim(0, 100)
    ax.set_title("Mixed workload, cache = %d%% of data" % (frac * 100), fontsize=9, color=INK, loc="left")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0))
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def fig_combined(rows, out, frac=0.25):
    # One row of three panels: (a) Zipf and (b) scan hit rate vs cache size,
    # (c) Zipf-read hit rate on the mixed workload as scans become more frequent.
    fracs = sorted({r["cache_frac"] for r in rows if r["policy"] != "none"})
    xs = [f * 100 for f in fracs]
    fig, axes = plt.subplots(1, 3, figsize=(6.5, 2.05),
                             gridspec_kw=dict(width_ratios=[1, 1, 1.15]))
    for ax, wl, title in ((axes[0], "zipf", "(a) Skewed (Zipf)"), (axes[1], "scan", "(b) Looping scan")):
        for pol, mk in (("lru", "o"), ("2q", "s")):
            m, lo, hi = zip(*[agg([r["block_hit"] * 100 for r in pick(rows, workload=wl, policy=pol, cache_frac=f)])
                              for f in fracs])
            ax.errorbar(xs, m, yerr=[[a - b for a, b in zip(m, lo)], [c - a for a, c in zip(m, hi)]],
                        color=COLOR[pol], marker=mk, markersize=4, linewidth=1.5, capsize=2, label=NAME[pol])
        ax.set_title(title, fontsize=8.5, color=INK, loc="left")
        ax.set_xticks(xs); ax.set_xticklabels(["%d" % x for x in xs])
        ax.set_xlabel("Cache size (% of data)")
        ax.set_ylim(-3, 100)
    axes[0].set_ylabel("Data-block hit rate (%)")
    axes[1].set_yticklabels([])
    axes[0].legend(loc="lower right", fontsize=8)

    ax = axes[2]
    everys = sorted({int(r["scan_every"]) for r in rows if r["workload"] == "mixed"}, reverse=True)
    short = lambda e: "%gk" % (e / 1000) if e >= 1000 else str(e)   # 5000 -> "5k", 2500 -> "2.5k"
    groups = [("none", "zipf", None)] + [(short(e), "mixed", e) for e in everys]
    width = 0.38
    for i, pol in enumerate(("lru", "2q")):
        means, errs = [], [[], []]
        for _, wl, e in groups:
            sel = pick(rows, workload=wl, policy=pol, cache_frac=frac)
            if e is not None:
                sel = [r for r in sel if int(r["scan_every"]) == e]
            mm, lo, hi = agg([r["zipf_block_hit"] * 100 for r in sel])
            means.append(mm); errs[0].append(mm - lo); errs[1].append(hi - mm)
        pos = [g + (i - 0.5) * (width + 0.03) for g in range(len(groups))]
        bars = ax.bar(pos, means, width, yerr=errs, capsize=1.5, color=COLOR[pol],
                      error_kw=dict(ecolor=MUTED, linewidth=0.7))
        for b, mm in zip(bars, means):
            ax.text(b.get_x() + b.get_width() / 2, mm + 1.5, "%.0f" % mm, ha="center",
                    va="bottom", fontsize=7, color=INK)
    ax.set_xticks(range(len(groups))); ax.set_xticklabels([g[0] for g in groups])
    ax.set_xlabel("Full scan every N reads")
    ax.set_ylabel("Hit rate on Zipf reads (%)")
    ax.set_ylim(0, 100)
    ax.set_title("(c) Mixed, %d%% cache" % (frac * 100), fontsize=8.5, color=INK, loc="left")
    fig.tight_layout(w_pad=0.8)
    fig.savefig(out)
    plt.close(fig)


def table(rows, out, frac=0.25, mixed_every=1000):
    cases = [("Skewed (Zipf)", dict(workload="zipf")),
             ("Looping scan", dict(workload="scan")),
             ("Mixed (scan every %s)" % format(mixed_every, ","),
              dict(workload="mixed", scan_every=mixed_every))]
    lines = [r"\begin{tabular}{@{}llrrrr@{}}", r"\toprule",
             r"Workload & Cache & Log-file reads & Saved & Median ($\mu$s) & p99 ($\mu$s) \\", r"\midrule"]
    for label, sel in cases:
        first = True
        for pol in ("none", "lru", "2q"):
            want = dict(sel, policy=pol)
            if pol != "none":
                want["cache_frac"] = frac
            rs = pick(rows, **want)
            reads = statistics.mean(r["log_reads"] for r in rs)
            saved = statistics.mean(1 - r["log_reads"] / r["base_log_reads"] for r in rs) * 100
            med = statistics.mean(r["lat_median_us"] for r in rs)
            p99 = statistics.mean(r["lat_p99_us"] for r in rs)
            lines.append("%s & %s & %s & %s & %.1f & %.1f \\\\" % (
                label if first else "", NAME[pol], format(round(reads), ","),
                "--" if pol == "none" else "%.0f\\%%" % saved, med, p99))
            first = False
        lines.append(r"\addlinespace")
    lines[-1] = r"\bottomrule"
    lines.append(r"\end{tabular}")
    open(out, "w").write("\n".join(lines) + "\n")


def numbers(rows, out, env):
    # Values quoted in the text, as LaTeX macros.
    def m(wl, pol, frac, key, **extra):
        rs = pick(rows, workload=wl, policy=pol, cache_frac=frac, **extra)
        return statistics.mean(r[key] for r in rs)
    def pct(wl, pol, frac, key, **extra):
        # same arithmetic as the figures, so rounded values match the labels
        rs = pick(rows, workload=wl, policy=pol, cache_frac=frac, **extra)
        return statistics.mean(r[key] * 100 for r in rs)
    def saved(wl, pol, frac, **extra):
        rs = pick(rows, workload=wl, policy=pol, cache_frac=frac, **extra)
        return statistics.mean(1 - r["log_reads"] / r["base_log_reads"] for r in rs) * 100
    everys = sorted({int(r["scan_every"]) for r in rows if r["workload"] == "mixed"})
    k = 1000 if 1000 in everys else everys[0]          # H1 is stated at a scan every 1,000 reads
    vals = {
        "ZipfLruSaved": "%.0f" % saved("zipf", "lru", 0.25),
        "ZipfLruHit": "%.0f" % pct("zipf", "lru", 0.25, "block_hit"),
        "ZipfTwoqHit": "%.0f" % pct("zipf", "2q", 0.25, "block_hit"),
        "ScanLruHit": "%.1f" % pct("scan", "lru", 0.25, "block_hit"),
        "ScanLruHitFull": "%.1f" % pct("scan", "lru", 1.0, "block_hit"),
        "ScanInodeHit": "%.1f" % pct("scan", "lru", 0.25, "inode_hit"),
        "MixedK": format(k, ","),
        "MixedLruZipfHit": "%.0f" % pct("mixed", "lru", 0.25, "zipf_block_hit", scan_every=k),
        "MixedTwoqZipfHit": "%.0f" % pct("mixed", "2q", 0.25, "zipf_block_hit", scan_every=k),
        "MixedGap": "%.1f" % (pct("mixed", "2q", 0.25, "zipf_block_hit", scan_every=k)
                              - pct("mixed", "lru", 0.25, "zipf_block_hit", scan_every=k)),
        "ZipfMedNone": "%.1f" % m("zipf", "none", 0.0, "lat_median_us"),
        "ZipfMedLru": "%.1f" % m("zipf", "lru", 0.25, "lat_median_us"),
        "NRuns": str(len(rows)),
        "EnvLine": env.strip(),
    }
    with open(out, "w") as fh:
        for name, v in vals.items():
            fh.write("\\newcommand{\\%s}{%s}\n" % (name, v.replace("_", "\\_")))


def spread(rows, out, frac=0.25, threshold=5.0):
    # 2Q vs LRU on the mixed workload: hit rate on the Zipf reads, with the
    # spread of the gap across seeds, for each scan interval.
    everys = sorted({int(r["scan_every"]) for r in rows if r["workload"] == "mixed"})
    nseeds = len({r["seed"] for r in rows if r["workload"] == "mixed"})
    lines = [r"\begin{tabular}{@{}rrrrrr@{}}", r"\toprule",
             r"Scan every & LRU (\%) & 2Q (\%) & Gap (points) & Gap range & Seeds with gap $\geq$ " + "%g" % threshold + r" \\",
             r"\midrule"]
    for e in everys:
        lru, twoq, gaps = [], [], []
        for seed in sorted({r["seed"] for r in rows if r["workload"] == "mixed"}, key=int):
            l = pick(rows, workload="mixed", policy="lru", cache_frac=frac, scan_every=e, seed=seed)
            q = pick(rows, workload="mixed", policy="2q", cache_frac=frac, scan_every=e, seed=seed)
            l, q = l[0]["zipf_block_hit"] * 100, q[0]["zipf_block_hit"] * 100
            lru.append(l); twoq.append(q); gaps.append(q - l)
        lines.append("%s & %.1f & %.1f & %.1f & %.1f--%.1f & %d of %d \\\\" % (
            format(e, ","), statistics.mean(lru), statistics.mean(twoq), statistics.mean(gaps),
            min(gaps), max(gaps), sum(g >= threshold for g in gaps), nseeds))
    lines += [r"\bottomrule", r"\end{tabular}"]
    open(out, "w").write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", default="small")
    a = ap.parse_args()
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")
    rows = load(os.path.join(d, "%s.csv" % a.scale))
    env = open(os.path.join(d, "%s_env.txt" % a.scale)).read()
    fig_hitrate(rows, os.path.join(d, "%s_fig_hitrate.pdf" % a.scale))
    fig_mixed(rows, os.path.join(d, "%s_fig_mixed.pdf" % a.scale))
    fig_combined(rows, os.path.join(d, "%s_fig_results.pdf" % a.scale))
    table(rows, os.path.join(d, "%s_table.tex" % a.scale))
    numbers(rows, os.path.join(d, "%s_numbers.tex" % a.scale), env)
    spread(rows, os.path.join(d, "%s_spread.tex" % a.scale))
    print("wrote figures, table and numbers to", os.path.abspath(d))


if __name__ == "__main__":
    main()