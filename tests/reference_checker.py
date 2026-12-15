"""The first, minute-by-minute checker, kept as a slow reference: tests check the fast one gives the same answers.

Check a day of schedules against the town's rules.

Five kinds of problem:
  closed      someone is inside a shop while it's closed
  unstaffed   a shop is open but none of its workers is there
  capacity    more people in a place than it holds
  quest       a quest giver isn't out in town long enough to be found
  travel      someone changes place faster than they can walk there
"""
from __future__ import annotations

from npcsched.model import DAY, WALK, World, fmt

ORDER = ("closed", "capacity", "unstaffed", "quest", "travel")


def problem(kind, message, start, end, villager=None, place=None, **extra):
    p = {"kind": kind, "message": message, "start": start, "end": end, "villager": villager, "place": place}
    p.update(extra)
    return p


def _runs(flags):
    """Yield (start, end) for each run of True in a list of 1,440 minute flags."""
    start = None
    for m, f in enumerate(flags):
        if f and start is None:
            start = m
        elif not f and start is not None:
            yield start, m
            start = None
    if start is not None:
        yield start, len(flags)


def minute_places(schedule):
    places = [None] * DAY
    for b in schedule:
        for m in range(b["start"], b["end"]):
            places[m] = b["place"]
    return places


def minute_working(world, schedule, place):
    flags = [False] * DAY
    for b in schedule:
        if b["place"] == place and b["act"] in world.staffing_acts:
            for m in range(b["start"], b["end"]):
                flags[m] = True
    return flags


def check(world: World, schedules: dict) -> list[dict]:
    grid = {vid: minute_places(schedules[vid]) for vid in world.by_id}
    problems = []
    problems += check_closed(world, schedules, grid)
    problems += check_capacity(world, schedules, grid)
    problems += check_unstaffed(world, schedules, grid)
    problems += check_quests(world, schedules, grid)
    problems += check_travel(world, schedules)
    return sort_problems(problems)


def sort_problems(problems):
    return sorted(problems, key=lambda p: (ORDER.index(p["kind"]), p["start"], p["villager"] or "", p["place"] or ""))


def _open_flags(world, place, grace=0):
    a, b = world.hours[place]
    return [a - grace <= m < b + grace for m in range(DAY)]


def check_closed(world, schedules, grid):
    out = []
    for vid, v in world.by_id.items():
        for place in world.hours:
            grace = world.worker_grace if v["work"] == place else 0
            open_ = _open_flags(world, place, grace)
            here = [grid[vid][m] == place and not open_[m] for m in range(DAY)]
            for a, b in _runs(here):
                o, c = world.hours[place]
                out.append(problem("closed", f"{v['name']} is at {world.name(place)} {fmt(a)}-{fmt(b)}, "
                                   f"but it's open {fmt(o)}-{fmt(c)}", a, b, vid, place))
    return out


def check_capacity(world, schedules, grid):
    out = []
    for place, loc in world.locations.items():
        cap = loc.get("capacity")
        if cap is None:
            continue
        counts = [sum(1 for vid in grid if grid[vid][m] == place) for m in range(DAY)]
        for a, b in _runs([c > cap for c in counts]):
            peak = max(counts[a:b])
            out.append(problem("capacity", f"{world.name(place)} holds {cap}, but {peak} people are there "
                               f"{fmt(a)}-{fmt(b)}", a, b, None, place, peak=peak))
    return out


def check_unstaffed(world, schedules, grid):
    out = []
    for place in world.hours:
        staff = world.workers.get(place, [])
        if not staff:
            continue
        open_ = _open_flags(world, place)
        working = {w: minute_working(world, schedules[w], place) for w in staff}
        brk = world.breaks.get(place, (0, 0))
        empty = [open_[m] and not brk[0] <= m < brk[1] and not any(working[w][m] for w in staff) for m in range(DAY)]
        for a, b in _runs(empty):
            out.append(problem("unstaffed", f"{world.name(place)} is open but nobody is working "
                               f"{fmt(a)}-{fmt(b)}", a, b, None, place))
    return out


def findable_minutes(world, places):
    a, b = world.quest_window
    return sum(1 for m in range(a, b) if places[m] not in (None, WALK) and world.kind(places[m]) != "home")


def check_quests(world, schedules, grid):
    out = []
    a, b = world.quest_window
    for vid, v in world.by_id.items():
        if not v.get("quest"):
            continue
        found = findable_minutes(world, grid[vid])
        if found < world.quest_minutes:
            out.append(problem("quest", f"{v['name']} gives quests but is only findable {found} min between "
                               f"{fmt(a)} and {fmt(b)} (needs {world.quest_minutes})", a, b, vid, None,
                               found=found))
    return out


def check_travel(world, schedules):
    out = []
    for vid, v in world.by_id.items():
        stays = [(i, blk) for i, blk in enumerate(schedules[vid]) if blk["place"] != WALK]
        for (i, b1), (j, b2) in zip(stays, stays[1:]):
            if b1["place"] == b2["place"]:
                continue
            need = world.walk_minutes(b1["place"], b2["place"])
            have = b2["start"] - b1["end"]
            if have < need:
                out.append(problem("travel", f"{v['name']} can't walk {world.name(b1['place'])} -> "
                                   f"{world.name(b2['place'])} in {have} min (needs {need})",
                                   b1["end"], b2["start"], vid, b2["place"], frm=b1["place"], need=need, have=have))
    return out


def summary(problems):
    counts = {k: 0 for k in ORDER}
    for p in problems:
        counts[p["kind"]] += 1
    return counts
