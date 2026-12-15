"""Fix a day one small change at a time.

Each step takes the first open problem (closed, capacity, unstaffed, quest, then travel), applies one small rule
to one villager's day, tidies that day (no walking to where you already are, no stops shorter than the town's
min_stay), and checks the town again. The log keeps every step so the studio can replay it.
A problem no rule can fix (say, a shop whose own staff overfill it) is reported as unfixable instead.
"""
from __future__ import annotations

from . import checker
from .model import DAY, WALK, World, fmt, paint, where

MAX_STEPS = 400
NIGHT_START, NIGHT_END = 22 * 60, 6 * 60

# How happy we are to shorten a stop to make room for walking (lower = cut first).
CUT_COST = {"sleep": 0, "rest": 0, "chat": 1, "drink": 1, "eat": 2, "errand": 2, "work": 9}


class CantFix(Exception):
    """No rule fixes this problem without breaking the day."""


def _home_act(a, b):
    return "sleep" if a >= NIGHT_START or b <= NIGHT_END else "rest"


def _stays(blocks):
    return [b for b in blocks if b["place"] != WALK]


def _next_stay(blocks, t):
    return next((b for b in blocks if b["start"] >= t and b["place"] != WALK), None)


def _prev_stay(blocks, t):
    return next((b for b in reversed(blocks) if b["end"] <= t and b["place"] != WALK), None)


def tidy(world: World, blocks: list[dict], own: str | None = None) -> list[dict]:
    """Clean up after a fix: walks always head for the next stop, nobody walks to where they already are,
    no stop is shorter than min_stay, and nobody walks out and straight back for a stop shorter than the round
    trip (such stops are dropped and the time goes to the stop before them)."""
    for _ in range(50):
        changed = False
        stays = _stays(blocks)
        for i in range(1, len(stays) - 1):
            s, before, after = stays[i], stays[i - 1], stays[i + 1]
            length = s["end"] - s["start"]
            # not worth the trip: a short errand away from a place you go straight back to
            round_trip = world.walk_minutes(before["place"], s["place"]) * 2
            hours = world.hours.get(s["place"])
            off_hours = hours is not None and (s["end"] <= hours[0] or s["start"] >= hours[1])
            pointless = before["place"] == after["place"] and length < round_trip and (
                (s["act"] != "work" and s["place"] != own) or off_hours)   # a shift nobody needs, once it's closed
            if length < world.min_stay or pointless:
                blocks = _drop_stop(world, blocks, s)
                changed = True
                break
        if changed:
            continue
        stays = _stays(blocks)
        for prev, nxt in zip(stays, stays[1:]):
            if prev["end"] == nxt["start"]:
                continue
            if prev["place"] == nxt["place"]:            # a walk from a place back to the same place
                blocks = paint(blocks, prev["end"], nxt["start"], prev["place"], prev["act"])
                changed = True
                break
            walk = [b for b in blocks if prev["end"] <= b["start"] < nxt["start"]]
            if any(b.get("to") != nxt["place"] for b in walk):
                blocks = paint(blocks, prev["end"], nxt["start"], WALK, "walk", to=nxt["place"])
                changed = True
                break
        if not changed:
            return blocks
    return blocks


def _drop_stop(world, blocks, stop):
    """Remove one stop: stay where you were, then walk straight on to the next place.
    A dropped meal is eaten where you stay instead, so nobody loses lunch."""
    prev = _prev_stay(blocks, stop["start"])
    nxt = _next_stay(blocks, stop["end"])
    if prev is None or nxt is None:
        return blocks
    if prev["place"] == nxt["place"]:
        out = paint(blocks, prev["end"], nxt["start"], prev["place"], prev["act"])
        mid = nxt["start"]
    else:
        need = world.walk_minutes(prev["place"], nxt["place"])
        mid = max(prev["end"], nxt["start"] - need)
        out = paint(blocks, prev["end"], mid, prev["place"], prev["act"])
        out = paint(out, mid, nxt["start"], WALK, "walk", to=nxt["place"])
    if stop["act"] == "eat":
        a, b = stop["start"], min(stop["end"], mid)
        if b - a >= world.min_stay:
            out = paint(out, a, b, prev["place"], "eat")
    return out


def _detour(world, blocks, a, frm, nxt, spot, act):
    """Leave `frm` at minute a, walk to `spot`, stay at least min_stay, then walk on to reach `nxt` on time."""
    nxt_start = nxt["start"] if nxt else DAY
    w1 = world.walk_minutes(frm, spot)
    w2 = world.walk_minutes(spot, nxt["place"]) if nxt else 0
    if a + w1 + world.min_stay + w2 > nxt_start:
        return None
    out = paint(blocks, a, a + w1, WALK, "walk", to=spot)
    out = paint(out, a + w1, nxt_start - w2, spot, act)
    if w2:
        out = paint(out, nxt_start - w2, nxt_start, WALK, "walk", to=nxt["place"])
    return out


def _stay_run(blocks, minute, place):
    """Start and end of the unbroken time at `place` around `minute` (neighbouring blocks there count too)."""
    i = next(k for k, b in enumerate(blocks) if b["start"] <= minute < b["end"])
    s = e = i
    while s > 0 and blocks[s - 1]["place"] == place:
        s -= 1
    while e < len(blocks) - 1 and blocks[e + 1]["place"] == place:
        e += 1
    return blocks[s]["start"], blocks[e]["end"]


def fix_closed(world, sched, p):
    vid, place, a, b = p["villager"], p["place"], p["start"], p["end"]
    name = world.by_id[vid]["name"]
    home = world.by_id[vid]["home"]
    blocks = sched[vid]
    run_start, run_end = _stay_run(blocks, a, place)
    prev = _prev_stay(blocks, run_start)
    if a == run_start and b < run_end:
        # arrived before it opened: stay where you were a bit longer and arrive on time
        if prev is None:
            raise CantFix(f"{name} has nowhere to be before {world.name(place)} opens")
        w = world.walk_minutes(prev["place"], place)
        arrive = max(b, prev["end"] + w)       # never earlier than you can walk there; trims only the start
        if arrive < run_end:
            out = paint(blocks, prev["end"], arrive - w, prev["place"], prev["act"])
            sched[vid] = paint(out, arrive - w, arrive, WALK, "walk", to=place)
            return [vid], f"{name} leaves {world.name(prev['place'])} later and arrives at {fmt(arrive)}"
    if b < run_end:
        raise CantFix(f"{name} can't get to {world.name(place)} after it opens")
    # staying late: leave at a
    nxt = _next_stay(blocks, run_end)
    if nxt is not None and world.kind(nxt["place"]) in ("home", "public"):
        # the next stop is somewhere that's always open: go there now
        w = world.walk_minutes(place, nxt["place"])
        if a + w + world.min_stay <= nxt["end"]:
            out = paint(blocks, a, a + w, WALK, "walk", to=nxt["place"])
            idle = nxt["act"]
            if idle == "eat":                   # arriving early doesn't make the meal longer
                idle = "chat" if world.kind(nxt["place"]) == "public" else _home_act(a, nxt["start"])
            sched[vid] = paint(out, a + w, max(a + w, nxt["start"]), nxt["place"], idle)
            return [vid], f"{name} goes on to {world.name(nxt['place'])} at {fmt(a)}"
    for spot, act in ((home, _home_act(a, b)), (world.meeting, "chat")):
        if spot == place or (nxt is not None and spot == nxt["place"]):
            continue
        out = _detour(world, blocks, a, place, nxt, spot, act)
        if out is not None:
            sched[vid] = out
            return [vid], f"{name} goes to {world.name(spot)} instead, {fmt(a)}-{fmt(nxt['start'] if nxt else DAY)}"
    if nxt is not None:
        sched[vid] = paint(blocks, a, nxt["start"], WALK, "walk", to=nxt["place"])
        return [vid], f"{name} heads straight to {world.name(nxt['place'])} at {fmt(a)}"
    raise CantFix(f"{name} has nowhere to go from {world.name(place)} {fmt(a)}-{fmt(b)}")


def fix_capacity(world, sched, p):
    place, a, b = p["place"], p["start"], p["end"]
    staff = set(world.workers.get(place, []))
    present = []
    for vid in world.by_id:
        if vid in staff:
            continue
        for blk in sched[vid]:
            if blk["place"] == place and blk["start"] < b and blk["end"] > a:
                present.append((blk["start"], vid, blk))
    if not present:
        raise CantFix(f"{world.name(place)} is over capacity with its own staff alone")
    _, vid, blk = max(present)              # whoever arrived last goes elsewhere
    name = world.by_id[vid]["name"]
    if 0 < blk["start"] and blk["end"] < DAY:
        out = _drop_stop(world, sched[vid], blk)
        if out is not sched[vid]:
            sched[vid] = out
            return [vid], f"{name} (last in) skips {world.name(place)} at {fmt(blk['start'])}"
    s, e = max(a, blk["start"]), min(b, blk["end"])
    home = world.by_id[vid]["home"]
    sched[vid] = paint(sched[vid], s, e, home, _home_act(s, e))
    return [vid], f"{name} (last in) stays home {fmt(s)}-{fmt(e)}"


def _busy_cost(blocks, a, b, place):
    """How much we'd disturb a worker by sending them to `place` for [a, b)."""
    cost = 0
    for blk in blocks:
        s, e = max(a, blk["start"]), min(b, blk["end"])
        if e <= s or blk["place"] == place:
            continue
        cost += (e - s) * (5 if blk["act"] in ("work", "eat") else 2 if blk["act"] == "sleep" else 1)
    return cost


def fix_unstaffed(world, sched, p):
    place, a, b = p["place"], p["start"], p["end"]
    staff = world.workers[place]
    vid = min(staff, key=lambda w: (_busy_cost(sched[w], a, b, place), staff.index(w)))
    blocks = sched[vid]
    # join the cover to this worker's own shift when it's close, instead of a short extra trip
    for blk in blocks:
        if blk["place"] == place and blk["act"] == "work":
            if 0 <= a - blk["end"] <= 120:
                a = blk["end"]
            if 0 <= blk["start"] - b <= 120:
                b = blk["start"]
    if b - a < 2 * world.min_stay:          # a cover shift is worth the walk: at least twice min_stay
        b = a + 2 * world.min_stay
    out = paint(blocks, a, b, place, "work")
    # a meal the cover runs over moves next to it, at the workplace, while a co-worker minds the shop
    for meal in blocks:
        s, e = max(a, meal["start"]), min(b, meal["end"])
        if meal["act"] != "eat" or e - s < world.min_stay:
            continue
        length = min(meal["end"] - meal["start"], 45)
        tries = [b, a - length]
        if place in world.breaks:
            tries.insert(0, world.breaks[place][0])
            length = min(length, world.breaks[place][1] - world.breaks[place][0])
        for ms in tries:
            if _covered(world, sched, vid, place, ms, ms + length):
                out = paint(out, ms, ms + length, place, "eat")
                break
    sched[vid] = out
    return [vid], f"{world.by_id[vid]['name']} covers {world.name(place)} {fmt(a)}-{fmt(b)}"


def _covered(world, sched, vid, place, a, b):
    """True if another worker is working at `place` for all of [a, b), or it's the place's lunch break."""
    if place in world.breaks and world.breaks[place][0] <= a and b <= world.breaks[place][1]:
        return True
    for other in world.workers.get(place, []):
        if other == vid:
            continue
        if any(blk["place"] == place and blk["act"] in world.staffing_acts and blk["start"] <= a and blk["end"] >= b
               for blk in sched[other]):
            return True
    return False


def fix_quest(world, sched, p):
    vid = p["villager"]
    v = world.by_id[vid]
    wa, wb = world.quest_window
    need = world.quest_minutes - p["found"]
    meet = world.meeting
    # the longest stretch at home inside the quest window, with room to walk out and back
    best = None
    for blk in sched[vid]:
        s, e = max(wa, blk["start"]), min(wb, blk["end"])
        if e - s > 0 and world.kind(blk["place"]) == "home":
            if best is None or e - s > best[1] - best[0]:
                best = (s, e, blk)
    if best is None:
        raise CantFix(f"{v['name']} has no time at home in the quest window to give")
    s, e, blk = best
    walk = world.walk_minutes(blk["place"], meet)
    stay = min(max(60, need + 15), e - s - 2 * walk)
    if stay < max(need, world.min_stay):
        raise CantFix(f"{v['name']} has no free stretch long enough to go out and be found")
    a, b = s + walk, s + walk + stay
    out = paint(sched[vid], s, a, WALK, "walk", to=meet)
    out = paint(out, a, b, meet, "chat")
    nxt = _next_stay(out, b + walk) if b + walk < DAY else None
    back = nxt["place"] if nxt else blk["place"]
    sched[vid] = paint(out, b, b + walk, WALK, "walk", to=back)
    return [vid], f"{v['name']} waits at {world.name(meet)} {fmt(a)}-{fmt(b)}"


def fix_travel(world, sched, p):
    vid = p["villager"]
    blocks = sched[vid]
    b1 = where(blocks, p["start"] - 1)
    b2 = where(blocks, p["end"])
    deficit = p["need"] - p["have"]
    room1 = (b1["end"] - b1["start"]) - (1 if b1["start"] == 0 else world.min_stay)
    room2 = (b2["end"] - b2["start"]) - (1 if b2["end"] == DAY else world.min_stay)
    work = CUT_COST["work"]
    own = world.by_id[vid]["work"]

    def cost(b):                            # time at your own workplace counts as a shift, whatever you do there
        return work if b["place"] == own else CUT_COST.get(b["act"], 5)

    options = []
    if room1 >= deficit:
        options.append((cost(b1), -room1, "before"))
    if room2 >= deficit:
        options.append((cost(b2), -room2, "after"))
    if not options or min(options)[0] >= work:
        # a short stop that isn't work is dropped rather than eating into someone's shift
        for stop in (b2, b1):
            if cost(stop) < work and 0 < stop["start"] and stop["end"] < DAY:
                out = _drop_stop(world, blocks, stop)
                if out is not blocks:
                    sched[vid] = out
                    meal = " (eats where they are)" if stop["act"] == "eat" else ""
                    return [vid], (f"{world.by_id[vid]['name']} skips the {fmt(stop['start'])} stop at "
                                   f"{world.name(stop['place'])}{meal}: no time to walk there")
    if options:
        side = min(options)[2]
        if side == "before":
            a, b = p["start"] - deficit, p["end"]
        else:
            a, b = p["start"], p["end"] + deficit
    else:                                   # both neighbours too short: share the walk between them
        a = p["start"] - max(0, min(room1, deficit))
        b = a + p["need"]
    sched[vid] = paint(blocks, a, b, WALK, "walk", to=p["place"])
    return [vid], f"{world.by_id[vid]['name']} leaves {fmt(a)}, walks {p['need']} min"


FIXES = {"closed": fix_closed, "capacity": fix_capacity, "unstaffed": fix_unstaffed,
         "quest": fix_quest, "travel": fix_travel}


class _Checker:
    """Keeps each villager's own problems and re-checks only the villagers a step changed."""

    def __init__(self, world, sched):
        self.world, self.sched = world, sched
        self.own = {vid: checker.villager_problems(world, vid, sched[vid]) for vid in world.by_id}

    def problems(self, changed=()):
        for vid in changed:
            self.own[vid] = checker.villager_problems(self.world, vid, self.sched[vid])
        found = checker.place_problems(self.world, self.sched)
        for ps in self.own.values():
            found += ps
        return checker.sort_problems(found)


def _key(p):
    return (p["kind"], p["start"], p["end"], p["villager"], p["place"])


def repair(world: World, draft: dict, max_steps: int = MAX_STEPS) -> dict:
    """Repair a day. Returns {"draft", "final", "start_problems", "steps", "problems", "unfixable"}."""
    sched = {vid: [dict(b) for b in blocks] for vid, blocks in draft.items()}
    check = _Checker(world, sched)
    problems = check.problems()
    start_problems = problems
    steps, unfixable = [], {}
    while len(steps) < max_steps:
        todo = [p for p in problems if _key(p) not in unfixable]
        if not todo:
            break
        p = todo[0]
        before = dict(sched)
        try:
            changed, how = FIXES[p["kind"]](world, sched, p)
        except CantFix as e:
            sched.update(before)
            unfixable[_key(p)] = {**p, "why": str(e)}
            continue
        for vid in changed:
            sched[vid] = tidy(world, sched[vid], world.by_id[vid]["work"])
        problems = check.problems(changed)
        steps.append({"step": len(steps) + 1, "problem": p, "fix": how,
                      "changed": {vid: sched[vid] for vid in changed},
                      "left": len(problems), "left_by_kind": checker.summary(problems), "problems": problems})
    open_keys = {_key(q) for q in problems}
    return {"draft": draft, "final": sched, "start_problems": start_problems, "steps": steps, "problems": problems,
            "unfixable": [u for k, u in unfixable.items() if k in open_keys]}
