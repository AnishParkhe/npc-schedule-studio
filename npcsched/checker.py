"""Check a day of schedules against the town's rules.

Five kinds of problem:
  closed      someone is inside a shop while it's closed
  unstaffed   a shop is open but none of its workers is there working (eating lunch there doesn't count)
  capacity    more people in a place than it holds
  quest       a quest giver isn't out in town long enough to be found
  travel      someone changes place faster than they can walk there

Everything works on time intervals (a block's start and end), never minute by minute.
`villager_problems` covers the rules about one person, so the repair loop re-checks only whoever it changed;
`place_problems` covers the rules about who is in a place at once.
"""
from __future__ import annotations

from .model import WALK, World, fmt

ORDER = ("closed", "capacity", "unstaffed", "quest", "travel")
_RANK = {k: i for i, k in enumerate(ORDER)}


def problem(kind, message, start, end, villager=None, place=None, **extra):
    p = {"kind": kind, "message": message, "start": start, "end": end, "villager": villager, "place": place}
    p.update(extra)
    return p


def sort_key(p):
    return (_RANK[p["kind"]], p["start"], p["villager"] or "", p["place"] or "")


def sort_problems(problems):
    return sorted(problems, key=sort_key)


def check(world: World, schedules: dict) -> list[dict]:
    problems = place_problems(world, schedules)
    for vid in world.by_id:
        problems += villager_problems(world, vid, schedules[vid])
    return sort_problems(problems)


# ---------- rules about one villager ----------

def villager_problems(world: World, vid: str, blocks: list[dict]) -> list[dict]:
    return _closed(world, vid, blocks) + _quest(world, vid, blocks) + _travel(world, vid, blocks)


def _closed(world, vid, blocks):
    v = world.by_id[vid]
    out = []
    runs: dict[str, list[list[int]]] = {}              # place -> merged [start, end] runs outside its hours
    for b in blocks:
        place = b["place"]
        if place not in world.hours:
            continue
        o, c = world.hours[place]
        grace = world.worker_grace if v["work"] == place else 0
        lo, hi = o - grace, c + grace
        for s, e in ((b["start"], min(b["end"], lo)), (max(b["start"], hi), b["end"])):
            if e > s:
                rs = runs.setdefault(place, [])
                if rs and rs[-1][1] == s:
                    rs[-1][1] = e
                else:
                    rs.append([s, e])
    for place, rs in runs.items():
        o, c = world.hours[place]
        for s, e in rs:
            out.append(problem("closed", f"{v['name']} is at {world.name(place)} {fmt(s)}-{fmt(e)}, "
                               f"but it's open {fmt(o)}-{fmt(c)}", s, e, vid, place))
    return out


def findable_minutes(world, blocks):
    a, b = world.quest_window
    total = 0
    for blk in blocks:
        if blk["place"] == WALK or world.kind(blk["place"]) == "home":
            continue
        s, e = max(a, blk["start"]), min(b, blk["end"])
        if e > s:
            total += e - s
    return total


def _quest(world, vid, blocks):
    v = world.by_id[vid]
    if not v.get("quest"):
        return []
    found = findable_minutes(world, blocks)
    if found >= world.quest_minutes:
        return []
    a, b = world.quest_window
    return [problem("quest", f"{v['name']} gives quests but is only findable {found} min between "
                    f"{fmt(a)} and {fmt(b)} (needs {world.quest_minutes})", a, b, vid, None, found=found)]


def _travel(world, vid, blocks):
    v = world.by_id[vid]
    out = []
    prev = None
    for b in blocks:
        if b["place"] == WALK:
            continue
        if prev is not None and prev["place"] != b["place"]:
            need = world.walk_minutes(prev["place"], b["place"])
            have = b["start"] - prev["end"]
            if have < need:
                out.append(problem("travel", f"{v['name']} can't walk {world.name(prev['place'])} -> "
                                   f"{world.name(b['place'])} in {have} min (needs {need})",
                                   prev["end"], b["start"], vid, b["place"], frm=prev["place"], need=need, have=have))
        prev = b
    return out


# ---------- rules about places ----------

def place_problems(world: World, schedules: dict) -> list[dict]:
    """Capacity and staffing, from one sweep over who arrives and leaves each place."""
    events: dict[str, list[tuple[int, int]]] = {}
    staff_spans: dict[str, list[tuple[int, int]]] = {}
    for vid, blocks in schedules.items():
        work = world.by_id[vid]["work"]
        for b in blocks:
            place = b["place"]
            if place == WALK:
                continue
            ev = events.setdefault(place, [])
            ev.append((b["start"], 1))
            ev.append((b["end"], -1))
            if place == work and b["act"] in world.staffing_acts:
                staff_spans.setdefault(place, []).append((b["start"], b["end"]))
    out = []
    for place, loc in world.locations.items():
        cap = loc.get("capacity")
        if cap is not None and place in events:
            out += _capacity(world, place, cap, events[place])
    for place in world.hours:
        if world.workers.get(place):
            out += _unstaffed(world, place, staff_spans.get(place, []))
    return out


def _capacity(world, place, cap, events):
    out = []
    events.sort()                                       # at the same minute, leaving (-1) comes before arriving
    count, run_start, peak = 0, None, 0
    i, n = 0, len(events)
    while i < n:
        t = events[i][0]
        while i < n and events[i][0] == t:
            count += events[i][1]
            i += 1
        if count > cap:
            if run_start is None:
                run_start, peak = t, count
            peak = max(peak, count)
        elif run_start is not None:
            out.append(problem("capacity", f"{world.name(place)} holds {cap}, but {peak} people are there "
                               f"{fmt(run_start)}-{fmt(t)}", run_start, t, None, place, peak=peak))
            run_start = None
    return out


def _unstaffed(world, place, spans):
    o, c = world.hours[place]
    if place in world.breaks:                       # a lunch break counts as staffed: the shop is shut then
        spans = spans + [world.breaks[place]]
    out = []
    t = o
    for s, e in sorted(spans):
        if e <= t:
            continue
        if s > t:
            gap_end = min(s, c)
            if gap_end > t:
                out.append((t, gap_end))
        t = max(t, e)
        if t >= c:
            break
    if t < c:
        out.append((t, c))
    return [problem("unstaffed", f"{world.name(place)} is open but nobody is working {fmt(a)}-{fmt(b)}",
                    a, b, None, place) for a, b in out]


def summary(problems):
    counts = {k: 0 for k in ORDER}
    for p in problems:
        counts[p["kind"]] += 1
    return counts
