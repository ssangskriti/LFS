
# experiment harness for the LFS buffer cache project.
#
# builds an LFS image of NFILES files x NBLOCKS blocks, then replays read
# workloads against it with the cache off (baseline), LRU and 2Q at several
# cache sizes. For every run it writes one CSV row with the counters and the
# per-read latency, and checks every read against the expected file contents.
#
#   python3 experiments/run.py --scale small    # status-update runs (about a minute)
#   python3 experiments/run.py --scale full     # final-report runs
#
# Output: results/<scale>.csv


import argparse, csv, hashlib, os, platform, random, statistics, sys, time

from lfsload import lfs

NFILES, NBLOCKS = 256, 8
DATA_BYTES = NFILES * NBLOCKS * lfs.BLOCK_SIZE          # 8 MB

SCALES = {
    # reads per Zipf run, seeds, scan passes, scan intervals for the mixed workload
    "small": dict(zipf_reads=10_000, seeds=[1, 2], scan_passes=2, mixed_every=[1000, 2500]),
    "full":  dict(zipf_reads=50_000, seeds=[1, 2, 3, 4, 5], scan_passes=5,
                  mixed_every=[500, 1000, 2000, 5000]),
}
CACHE_FRACS = [0.10, 0.25, 0.50, 1.00]
POLICIES = ["lru", "2q"]


def block_content(f, b):
    # Deterministic, distinct contents for block b of file f.
    return hashlib.sha256(b"%d/%d" % (f, b)).digest() * (lfs.BLOCK_SIZE // 32)


def build_image(path):
    if os.path.exists(path):
        os.remove(path)
    log = lfs.LFS_Log(path)
    inums = []
    for f in range(NFILES):
        log.creat(0, lfs.LFS_REGULAR_FILE, "f%d" % f)
        inum = log.lookup(0, "f%d" % f)
        for b in range(NBLOCKS):
            log.write(inum, block_content(f, b), b)
        inums.append(inum)
    del log                                               # flushes and closes
    return inums


# workloads: lists of (file index, block, tag)  
# tag "z" = a Zipf read, "s" = part of a sequential scan

def zipf_reads(n, seed, alpha=1.0):
    rng = random.Random(seed)
    weights = [1.0 / (r ** alpha) for r in range(1, NFILES + 1)]
    files = rng.choices(range(NFILES), weights=weights, k=n)
    return [(f, rng.randrange(NBLOCKS), "z") for f in files]

def one_scan():
    return [(f, b, "s") for f in range(NFILES) for b in range(NBLOCKS)]

def looping_scan(passes):
    return one_scan() * passes

def mixed(n, seed, every):
    # Zipf reads with a full scan of every file inserted every `every` reads.
    out = []
    for i, op in enumerate(zipf_reads(n, seed)):
        if i and i % every == 0:
            out.extend(one_scan())
        out.append(op)
    return out


# ---- one run ----- 

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", choices=SCALES, default="small")
    args = ap.parse_args()
    cfg = SCALES[args.scale]

    here = os.path.dirname(os.path.abspath(__file__))
    outdir = os.path.join(here, "..", "results")
    os.makedirs(outdir, exist_ok=True)
    image = os.path.join(outdir, "bench.img")
    inums = build_image(image)

    workloads = []                                        # (name, seed, every, ops)
    for s in cfg["seeds"]:
        workloads.append(("zipf", s, "", zipf_reads(cfg["zipf_reads"], s)))
    workloads.append(("scan", "", "", looping_scan(cfg["scan_passes"])))
    for e in cfg["mixed_every"]:
        for s in cfg["seeds"]:
            workloads.append(("mixed", s, e, mixed(cfg["zipf_reads"], s, e)))

    rows = []
    t_start = time.time()
    for name, seed, every, ops in workloads:
        base = run_one(image, inums, ops, 0, "lru")
        for config in [("none", 0.0)] + [(p, fr) for p in POLICIES for fr in CACHE_FRACS]:
            policy, frac = config
            r = base if policy == "none" else run_one(image, inums, ops, int(DATA_BYTES * frac), policy)
            if r["digest"] != base["digest"] or r["bad_reads"]:
                sys.exit("CORRECTNESS FAILURE: %s %s %s %s" % (name, seed, policy, frac))
            rows.append(dict(workload=name, seed=seed, scan_every=every, policy=policy,
                             cache_frac=frac, base_log_reads=base["log_reads"], **r))
        print("done %-5s seed=%-2s every=%-5s (%d reads)" % (name, seed, every, len(ops)), flush=True)

    path = os.path.join(outdir, "%s.csv" % args.scale)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    with open(os.path.join(outdir, "%s_env.txt" % args.scale), "w") as fh:
        fh.write("%s; Python %s; %d runs in %.0f s\n" % (
            platform.platform(), platform.python_version(), len(rows), time.time() - t_start))
    print("wrote", path, "- every read matched the expected contents in all", len(rows), "runs")


def run_one(image, inums, ops, cache_bytes, policy):
    log = lfs.LFS_Log(image, cache_bytes=cache_bytes, policy=policy)
    log.reset_stats()                                     # ignore reads made while opening
    lat = []
    tag = {"z": [0, 0], "s": [0, 0]}                      # data-block lookups/hits by tag
    digest = hashlib.sha256()
    bad = 0
    for f, b, t in ops:
        before = log.stats["block"][1]
        t0 = time.perf_counter_ns()
        data = log.read(inums[f], b)
        lat.append(time.perf_counter_ns() - t0)
        tag[t][0] += 1
        tag[t][1] += log.stats["block"][1] - before
        digest.update(data)
        if data != block_content(f, b):
            bad += 1
    st, log_reads = log.stats, log.log_reads
    del log
    lat.sort()
    rate = lambda p: p[1] / p[0] if p[0] else ""
    return dict(reads=len(ops), log_reads=log_reads,
                block_hit=rate(st["block"]), inode_hit=rate(st["inode"]),
                zipf_block_hit=rate(tag["z"]), scan_block_hit=rate(tag["s"]),
                lat_median_us=statistics.median(lat) / 1000,
                lat_p99_us=lat[int(0.99 * (len(lat) - 1))] / 1000,
                digest=digest.hexdigest()[:16], bad_reads=bad)


if __name__ == "__main__":
    main()
