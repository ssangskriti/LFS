# Unit tests for the two replacement policies: each checks eviction order on a
# short hand-written sequence. Run with:  python3 experiments/test_cache.py
# (no pytest needed; pytest also works if you have it)
from lfsload import lfs

B = b"x" * 10          # every test entry is 10 bytes

def keys(c):
    return list(c.items)

def test_lru_evicts_least_recently_used():
    c = lfs.LRUCache(30)                     # room for 3 entries
    for k in (1, 2, 3):
        c.put(k, B)
    assert c.get(1) == B                     # 1 is now most recent
    c.put(4, B)                              # must evict 2, not 1
    assert keys(c) == [3, 1, 4]
    assert c.get(2) is None

def test_lru_respects_byte_capacity():
    c = lfs.LRUCache(25)
    c.put(1, B); c.put(2, B); c.put(3, B)
    assert c.used <= 25 and keys(c) == [2, 3]

def test_2q_scan_does_not_evict_hot_entries():
    c = lfs.TwoQCache(40, kin=0.25, kout=0.5)   # 4 entries; a1in limit 1 entry
    for k in (1, 2, 3, 4, 5):    # the 5th overfills the cache, so the oldest
        c.put(k, B)              # probation entry (1) becomes a ghost
    assert 1 in c.a1out
    c.put(1, B)                  # requested again while remembered -> am
    assert 1 in c.am
    for k in range(100, 120):    # a long scan of new keys
        c.put(k, B)
    assert c.get(1) == B         # the hot entry survived the scan

def test_2q_a1in_hit_does_not_promote():
    c = lfs.TwoQCache(40)
    c.put(1, B)
    assert c.get(1) == B
    assert 1 in c.a1in and 1 not in c.am


if __name__ == "__main__":
    # Run every test_* function above with plain Python.
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except AssertionError:
            failed += 1
            print("FAIL", name)
    print("%d passed, %d failed" % (len(tests) - failed, failed))
    raise SystemExit(1 if failed else 0)