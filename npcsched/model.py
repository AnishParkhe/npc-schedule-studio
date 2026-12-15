"""The town, its villagers and their schedules.

A schedule is a list of blocks that covers the whole day, 00:00 to 24:00, with no gaps:
    {"start": 540, "end": 600, "place": "bram_forge", "act": "work"}
Times are minutes after midnight (files may also use "HH:MM"). A walking block has place "walk" and a "to" field
with where it's heading.
"""
from __future__ import annotations

import json
from pathlib import Path

DAY = 24 * 60
WALK = "walk"
WORLD_FILE = Path(__file__).with_name("world.json")
KINDS = ("home", "business", "work", "public")
ACTS = ("sleep", "eat", "work", "chat", "rest", "drink", "errand", "walk")


class WorldError(ValueError):
    """The town file is missing something or contradicts itself."""


class ScheduleError(ValueError):
    """A day of schedules can't be read or doesn't describe a full day."""


def hm(text: str) -> int:
    """'09:30' -> 570"""
    try:
        h, m = str(text).strip().split(":")
        h, m = int(h), int(m)
    except ValueError:
        raise ValueError(f"not a time (HH:MM): {text!r}") from None
    if not (0 <= h <= 24 and 0 <= m < 60) or h * 60 + m > DAY:
        raise ValueError(f"not a time of day: {text!r}")
    return h * 60 + m


def fmt(minutes: int) -> str:
    """570 -> '09:30', -5 -> '-00:05'"""
    sign, m = ("-", -minutes) if minutes < 0 else ("", minutes)
    return f"{sign}{m // 60:02d}:{m % 60:02d}"


def span(text: str) -> tuple[int, int]:
    """'09:00-17:00' -> (540, 1020)"""
    try:
        a, b = str(text).split("-")
    except ValueError:
        raise ValueError(f"not an opening-hours range (HH:MM-HH:MM): {text!r}") from None
    a, b = hm(a), hm(b)
    if b <= a:
        raise ValueError(f"opening hours end before they start: {text!r}")
    return a, b


class World:
    def __init__(self, data: dict):
        validate_world(data)
        self.data = data
        self.town = data["town"]
        self.street_y = data.get("street_y", 18)
        self.locations = data["locations"]
        self.villagers = data["villagers"]
        self.by_id = {v["id"]: v for v in self.villagers}
        rules = data.get("rules", {})
        self.quest_window = span(rules.get("quest_window", "09:00-20:00"))
        self.quest_minutes = int(rules.get("quest_minutes", 120))
        self.worker_grace = int(rules.get("worker_grace", 30))
        self.min_stay = int(rules.get("min_stay", 15))
        self.staffing_acts = set(rules.get("staffing_acts", ["work"]))   # what counts as minding the shop
        self.hours = {pid: span(p["open"]) for pid, p in self.locations.items() if "open" in p}
        self.breaks = {pid: span(p["break"]) for pid, p in self.locations.items() if "break" in p}
        self.workers: dict[str, list[str]] = {}
        for v in self.villagers:
            self.workers.setdefault(v["work"], []).append(v["id"])
        self.meeting = next(pid for pid, p in self.locations.items() if p["kind"] == "public")

    def name(self, place: str) -> str:
        return self.locations[place]["name"] if place in self.locations else place

    def kind(self, place: str) -> str:
        return self.locations[place]["kind"] if place in self.locations else place

    def capacity(self, place: str) -> int | None:
        return self.locations.get(place, {}).get("capacity")

    def places_with(self, flag: str) -> list[str]:
        return [pid for pid, p in self.locations.items() if p.get(flag)]

    def route(self, a: str, b: str) -> list[tuple[float, float]]:
        """The streets someone walks from a to b: to the main street, along it, up to the other door."""
        pa, pb = self.locations[a], self.locations[b]
        return street_route((pa["x"], pa["y"]), (pb["x"], pb["y"]), self.street_y)

    def walk_minutes(self, a: str, b: str) -> int:
        if a == b:
            return 0
        return round(route_length(self.route(a, b)))

    def subset(self, ids) -> "World":
        """The same town with only some of its villagers (for checking a day written for a few NPCs)."""
        data = {**self.data, "villagers": [v for v in self.villagers if v["id"] in set(ids)]}
        return World(data)

    def to_dict(self) -> dict:
        return {k: v for k, v in self.data.items() if not k.startswith("_")}


def street_route(a, b, street_y):
    """Points of the walk between two doors (the studio map and the Blender village draw this same route)."""
    return [tuple(a), (a[0], street_y), (b[0], street_y), tuple(b)]


def route_length(points) -> float:
    return sum(abs(points[i][0] - points[i - 1][0]) + abs(points[i][1] - points[i - 1][1]) for i in range(1, len(points)))


def validate_world(data) -> None:
    """Raise WorldError with a plain message for anything the rest of the program relies on."""
    if not isinstance(data, dict):
        raise WorldError("the town file must be a JSON object")
    for key in ("town", "locations", "villagers"):
        if key not in data:
            raise WorldError(f"the town file has no {key!r}")
    locs = data["locations"]
    if not isinstance(locs, dict) or not locs:
        raise WorldError("'locations' must be an object of places")
    for pid, p in locs.items():
        if pid == WALK:
            raise WorldError("'walk' is reserved; use another id for that place")
        for key in ("name", "kind", "x", "y"):
            if key not in p:
                raise WorldError(f"place {pid!r} has no {key!r}")
        if p["kind"] not in KINDS:
            raise WorldError(f"place {pid!r}: kind must be one of {', '.join(KINDS)}")
        if not all(isinstance(p[k], (int, float)) for k in ("x", "y")):
            raise WorldError(f"place {pid!r}: x and y must be numbers")
        if "open" in p:
            try:
                span(p["open"])
            except ValueError as e:
                raise WorldError(f"place {pid!r}: {e}") from None
            if "break" in p:
                try:
                    a, b = span(p["break"])
                except ValueError as e:
                    raise WorldError(f"place {pid!r}: break: {e}") from None
                o, c = span(p["open"])
                if not (o < a and b < c):
                    raise WorldError(f"place {pid!r}: the break {p['break']} must fall inside the opening hours")
        elif p["kind"] in ("business", "work"):
            raise WorldError(f"place {pid!r} is a {p['kind']} but has no opening hours ('open')")
        cap = p.get("capacity")
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap < 0):
            raise WorldError(f"place {pid!r}: capacity must be a whole number, 0 or more")
        if cap == 0 and any(v.get("work") == pid for v in data.get("villagers", [])):
            raise WorldError(f"place {pid!r} holds 0 people but has workers: it could never be staffed")
    if not any(p["kind"] == "public" for p in locs.values()):
        raise WorldError("the town needs at least one public place (kind 'public') for people to meet")
    if not isinstance(data["villagers"], list) or not data["villagers"]:
        raise WorldError("'villagers' must be a non-empty list")
    ids = set()
    for v in data["villagers"]:
        for key in ("id", "name", "role", "home", "work"):
            if key not in v:
                raise WorldError(f"villager {v.get('id', v)!r} has no {key!r}")
        if v["id"] in ids:
            raise WorldError(f"two villagers have the id {v['id']!r}")
        ids.add(v["id"])
        if locs.get(v["home"], {}).get("kind") != "home":
            raise WorldError(f"villager {v['id']!r}: home {v['home']!r} isn't a place of kind 'home'")
        if v["work"] not in locs or locs[v["work"]]["kind"] == "home":
            raise WorldError(f"villager {v['id']!r}: workplace {v['work']!r} isn't a business, work or public place")
    rules = data.get("rules", {})
    try:
        span(rules.get("quest_window", "09:00-20:00"))
    except ValueError as e:
        raise WorldError(f"rules.quest_window: {e}") from None


def load_world(path: str | Path = WORLD_FILE) -> World:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise WorldError(f"no town file at {path}") from None
    except json.JSONDecodeError as e:
        raise WorldError(f"{path} isn't valid JSON: {e}") from None
    return World(data)


def block(start: int, end: int, place: str, act: str, to: str | None = None) -> dict:
    b = {"start": start, "end": end, "place": place, "act": act}
    if to is not None:
        b["to"] = to
    return b


def same_kind(a: dict, b: dict) -> bool:
    return a["place"] == b["place"] and a["act"] == b["act"] and a.get("to") == b.get("to")


def normalize(blocks: list[dict]) -> list[dict]:
    """Sort, drop empty blocks and merge neighbours that are the same activity at the same place."""
    out: list[dict] = []
    for b in sorted(blocks, key=lambda b: b["start"]):
        if b["end"] <= b["start"]:
            continue
        if out and same_kind(out[-1], b) and out[-1]["end"] == b["start"]:
            out[-1]["end"] = b["end"]
        else:
            out.append(dict(b))
    return out


def paint(blocks: list[dict], start: int, end: int, place: str, act: str, to: str | None = None) -> list[dict]:
    """Overwrite [start, end) of a schedule with one activity; everything else stays as it was."""
    start, end = max(0, start), min(DAY, end)
    if end <= start:
        return normalize(blocks)
    out = []
    for b in blocks:
        if b["end"] <= start or b["start"] >= end:
            out.append(dict(b))
            continue
        if b["start"] < start:
            out.append({**b, "end": start})
        if b["end"] > end:
            out.append({**b, "start": end})
    out.append(block(start, end, place, act, to))
    return normalize(out)


def where(blocks: list[dict], minute: int) -> dict | None:
    for b in blocks:
        if b["start"] <= minute < b["end"]:
            return b
    return None


def _minutes(value, who, field):
    if isinstance(value, bool):
        raise ScheduleError(f"{who}: {field} must be a time, not {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return hm(value)
        except ValueError as e:
            raise ScheduleError(f"{who}: {field}: {e}") from None
    raise ScheduleError(f"{who}: {field} must be minutes (540) or a time (\"09:00\"), not {value!r}")


def read_schedules(world: World, raw, partial: bool = False) -> dict:
    """Turn JSON (minutes or "HH:MM") into checked schedules. Raises ScheduleError with a plain message.
    With partial=True the file may cover only some villagers (check it against world.subset(...))."""
    if not isinstance(raw, dict):
        raise ScheduleError("a schedules file must be a JSON object: {\"<villager id>\": [blocks], ...}")
    unknown = sorted(set(raw) - set(world.by_id))
    if unknown:
        raise ScheduleError(f"unknown villager(s) {', '.join(unknown)}; this town has {', '.join(world.by_id)}")
    if not raw:
        raise ScheduleError("the file has no villagers in it")
    out = {}
    for vid, blocks in raw.items():
        if not isinstance(blocks, list):
            raise ScheduleError(f"{vid}: expected a list of blocks")
        day = []
        for i, b in enumerate(blocks):
            who = f"{vid} block {i + 1}"
            if not isinstance(b, dict):
                raise ScheduleError(f"{who}: expected an object with start, end, place, act")
            for key in ("start", "end", "place"):
                if key not in b:
                    raise ScheduleError(f"{who}: missing {key!r}")
            if not isinstance(b["place"], str):
                raise ScheduleError(f"{who}: place must be a place id like \"town_square\", not {b['place']!r}")
            if "to" in b and not isinstance(b["to"], str):
                raise ScheduleError(f"{who}: 'to' must be a place id, not {b['to']!r}")
            start, end = _minutes(b["start"], who, "start"), _minutes(b["end"], who, "end")
            if end <= start:
                raise ScheduleError(f"{who}: ends ({fmt(end)}) before it starts ({fmt(start)})")
            act = b.get("act", "walk" if b["place"] == WALK else None)
            if act is None:
                raise ScheduleError(f"{who}: missing 'act' (one of {', '.join(ACTS)})")
            if act not in ACTS:
                raise ScheduleError(f"{who}: unknown act {act!r} (use one of {', '.join(ACTS)})")
            if (act == "walk") != (b["place"] == WALK):
                raise ScheduleError(f"{who}: act 'walk' is only for walking blocks (place \"walk\" with a \"to\")")
            day.append(block(start, end, b["place"], act, b.get("to")))
        out[vid] = sorted(day, key=lambda b: b["start"])
    validate(world.subset(out) if partial else world, out)
    return {vid: normalize(day) for vid, day in out.items()}


def validate(world: World, schedules: dict) -> None:
    """Raise ScheduleError unless every villager has a gap-free day made of known places."""
    for vid in world.by_id:
        if vid not in schedules:
            raise ScheduleError(f"no schedule for {vid}")
    for vid in schedules:
        if vid not in world.by_id:
            raise ScheduleError(f"unknown villager {vid!r}")
        t = 0
        blocks = schedules[vid]
        if not blocks:
            raise ScheduleError(f"{vid}: the day is empty")
        if blocks[0]["start"] != 0:
            raise ScheduleError(f"{vid}: the day starts at {fmt(blocks[0]['start'])}, not 00:00")
        if blocks[-1]["place"] == WALK:
            raise ScheduleError(f"{vid}: the day ends in a walk to {blocks[-1].get('to')}; it must end at a place")
        for i, b in enumerate(blocks):
            if b["start"] != t:
                raise ScheduleError(f"{vid}: {'gap' if b['start'] > t else 'overlap'} at {fmt(min(t, b['start']))}")
            if b["end"] <= b["start"]:
                raise ScheduleError(f"{vid}: empty or backwards block at {fmt(b['start'])}")
            if b["place"] == WALK:
                if b.get("to") not in world.locations:
                    raise ScheduleError(f"{vid}: walk at {fmt(b['start'])} needs a 'to' place")
                nxt = next((n for n in blocks[i + 1:] if n["place"] != WALK), None)
                if nxt is not None and nxt["place"] != b["to"]:
                    raise ScheduleError(f"{vid}: walk at {fmt(b['start'])} heads to {b['to']} "
                                        f"but the next stop is {nxt['place']}")
            elif b["place"] not in world.locations:
                raise ScheduleError(f"{vid}: unknown place {b['place']!r} at {fmt(b['start'])}")
            t = b["end"]
        if t != DAY:
            raise ScheduleError(f"{vid}: day ends at {fmt(t)}, not 24:00")
