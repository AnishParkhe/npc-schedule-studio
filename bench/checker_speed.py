"""Time the repair loop with the original minute-by-minute checker against the interval checker.

    python bench/checker_speed.py [--seed 5] [--runs 5]

The original checker is kept in tests/reference_checker.py. Here it is plugged into the same repair loop the way
the first version used it (the whole town re-checked after every step), so the two timings differ only in how
problems are found. Both runs must end with the same repaired day.
"""
import argparse
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from npcsched import drafter, model, repair  # noqa: E402
from reference_checker import check as slow_check  # noqa: E402


class SlowChecker:
    """The first version's approach: check every villager, minute by minute, after each step."""

    def __init__(self, world, sched):
        self.world, self.sched = world, sched

    def problems(self, changed=()):
        return slow_check(self.world, self.sched)


def timed(world, draft, runs):
    times, result = [], None
    for _ in range(runs):
        t = time.perf_counter()
        result = repair.repair(world, draft)
        times.append(time.perf_counter() - t)
    return statistics.median(times), result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--runs", type=int, default=5)
    args = ap.parse_args()
    world = model.load_world()
    draft = drafter.quick_draft(world, args.seed)
    fast_t, fast = timed(world, draft, args.runs)
    original = repair._Checker
    repair._Checker = SlowChecker
    try:
        slow_t, slow = timed(world, draft, args.runs)
    finally:
        repair._Checker = original
    assert slow["final"] == fast["final"] and len(slow["steps"]) == len(fast["steps"])
    print(f"seed {args.seed}: {len(fast['steps'])} repair steps, same result both ways")
    print(f"minute-by-minute checker: {slow_t:.3f} s   interval checker: {fast_t:.3f} s   ({slow_t / fast_t:.0f}x faster)")


if __name__ == "__main__":
    main()
