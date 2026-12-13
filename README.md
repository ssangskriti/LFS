# Cache experiments

A cache to the LFS project is added and measured how many log reads it saves.

## What's here

- `src/lfs-py.py` is the LFS from the assignment, now with two caches (LRU and 2Q). `LFS_Log(path)` works exactly like before, with no cache. To turn a cache on, use `LFS_Log(path, cache_bytes=N, policy="lru")`, or `policy="2q"`.
- `experiments/run.py` builds a test file system, runs every workload with every cache setting, checks every read, and saves the results to `results/<scale>.csv`.
- `experiments/plot.py` makes the figures and a table from that CSV, plus `results/<scale>_spread.tex`, a table of the 2Q vs LRU gap on the mixed workload with its range across seeds.
- `experiments/test_cache.py` has small tests that check each cache throws out the right item. It is an optional failsafe and runs with plain Python.
- `experiments/lfsload.py` loads `lfs-py.py` for the other scripts. Python can't import it directly because of the hyphen in its name.
- `report/project_status.tex` is the report. It pulls its figure, table and numbers from `results/`, so it always matches your latest run.

 

## Setup

The code is Python, so there is nothing to compile. It needs Python 3 and matplotlib:

```
python3 -m pip install matplotlib
```

The assignment tests also need pytest: `python3 -m pip install pytest`.

## Running it

Correctness is checked by `run.py`, which checks every read. Before the full runs, the 28 assignment tests are also run with the cache on (see below). `test_cache.py` is an optional failsafe.

Run these from the repo folder, in order:

```
# 1. The experiments (about 15 seconds)
python3 experiments/run.py --scale small

# 2. The figures and table
python3 experiments/plot.py --scale small

# 3. The report (needs LaTeX, e.g. MacTeX or BasicTeX)
cd report
latexmk -pdf project_status.tex
cd ..
```

What to expect:

1. A `done` line for each workload, then `every read matched the expected contents in all 63 runs`. If a read ever comes back wrong, the script stops and prints `CORRECTNESS FAILURE`.
2. `wrote figures, table and numbers to .../results`
3. A new file, `report/project_status.pdf`, built from the results. Steps 1 and 2 must run first, because the report needs the files they create.

The report uses the full runs: `--scale full` in steps 1 and 2. That runs more reads, more seeds, and more scan settings, and step 1 then reports 234 runs instead of 63. `--scale small` is a quick version, about 15 seconds.

### Which command makes each figure and table

| Report item | File | Made by |
|---|---|---|
| Figure 1 | `results/full_fig_results.pdf` | `python3 experiments/plot.py --scale full` |
| Table 1 | `results/full_table.tex` | `python3 experiments/plot.py --scale full` |
| Table 2 | `results/full_spread.tex` | `python3 experiments/plot.py --scale full` |
| Numbers quoted in the text | `results/full_numbers.tex` | `python3 experiments/plot.py --scale full` |
| Raw data behind all of them | `results/full.csv` | `python3 experiments/run.py --scale full` |

`plot.py` only reads `results/full.csv`, so the figures and tables can be remade without rerunning the experiments.

### Before the full runs: the assignment tests with the cache on

The assignment tests open the log with no cache settings, so they normally run with the cache off. These commands test a temporary copy of `lfs-py.py` with the cache switched on; the file in `src/` is not changed.

Get the tests and pytest once. `test` is a git submodule that points to the course test repository, so it is empty until it is fetched:

```
git submodule update --init
python3 -m pip install pytest
```

Then run them in four cache settings:

```
mkdir -p /tmp/lfsmod
run_tests() {
  sed "s/cache_bytes=0, policy=\"lru\"/cache_bytes=$1, policy=\"$2\"/" src/lfs-py.py > /tmp/lfsmod/lfs.py
  echo "cache_bytes=$1 policy=$2:"
  PYTHONPATH=/tmp/lfsmod python3 -m pytest -q test | tail -1
}
run_tests 0 lru
run_tests 2000000 lru
run_tests 2000000 2q
run_tests 8192 2q
```

Each setting should print `28 passed`. The last one, 2Q at 8 KB, keeps the cache evicting all the time.

### Optional failsafe: the cache tests

An extra check on the two caches, run `python3 experiments/test_cache.py`. It should print `4 passed, 0 failed`.