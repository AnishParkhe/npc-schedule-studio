"""Make a first draft of everyone's day.

`quick_draft` is the built-in drafter: seeded, offline, and as careless as a fast first pass usually is.
It writes plausible routines (sleep, breakfast, work, lunch, evening) but never plans the walking between
places and sometimes gets opening hours wrong, so the checker always has something to find.

`ollama_draft` asks a local model through Ollama's HTTP API instead (optional; nothing is installed for it).
"""
from __future__ import annotations

import json
import random

from .model import DAY, ScheduleError, World, normalize, read_schedules, validate



def _r(rng, lo, hi, step=15):
    """A random time between lo and hi, on a 15-minute grid."""
    return rng.randrange(lo // step, hi // step + 1) * step


def _day(rng, world, v):
    home, work = v["home"], v["work"]
    if work in world.hours:
        o, c = world.hours[work]
    else:                                   # the errand kid "works" the square in the daytime
        o, c = 9 * 60, 17 * 60
    evening = world.places_with("evening") or [world.meeting]
    indoor_evening = [p for p in evening if world.kind(p) != "public"]
    evening_spots = indoor_evening * 3 + [p for p in evening if world.kind(p) == "public"]
    errands = world.places_with("errands") or [world.meeting]
    meals = world.places_with("meals") or [world.meeting]
    if o >= 15 * 60:                        # an evening job (the innkeeper): the day is upside down
        wake = _r(rng, 8 * 60, 10 * 60)
        errand = _r(rng, wake + 30, wake + 90)
        work_start = _r(rng, o - 90, o + 30)
        work_end = _r(rng, c - 30, c + 30)
        return normalize([
            {"start": 0, "end": wake, "place": home, "act": "sleep"},
            {"start": wake, "end": errand, "place": home, "act": "eat"},
            {"start": errand, "end": errand + 90, "place": rng.choice(errands), "act": "errand"},
            {"start": errand + 90, "end": work_start, "place": home, "act": "rest"},
            {"start": work_start, "end": min(work_end, DAY - 30), "place": work, "act": "work"},
            {"start": min(work_end, DAY - 30), "end": DAY, "place": home, "act": "sleep"},
        ])
    start = _r(rng, o - 60, o + 75)
    wake = _r(rng, min(max(4 * 60, start - 120), start - 30), start - 30)
    lunch = _r(rng, max(start + 120, 11 * 60), max(start + 180, 13 * 60))
    end = _r(rng, c - 60, c + 60)
    lunch_spot = rng.choice([world.meeting, world.meeting, *meals, home])
    blocks = [
        {"start": 0, "end": wake, "place": home, "act": "sleep"},
        {"start": wake, "end": start, "place": home, "act": "eat"},
    ]
    if lunch < end - 60:
        lunch_len = min(rng.choice((30, 45, 60, 90)), end - lunch - 30)
        blocks += [
            {"start": start, "end": lunch, "place": work, "act": "work"},
            {"start": lunch, "end": lunch + lunch_len, "place": lunch_spot, "act": "eat"},
            {"start": lunch + lunch_len, "end": end, "place": work, "act": "work"},
        ]
    else:
        blocks.append({"start": start, "end": end, "place": work, "act": "work"})
    t = end
    if rng.random() < 0.4:
        nxt = _r(rng, t + 30, t + 120)
        blocks.append({"start": t, "end": nxt, "place": world.meeting, "act": "chat"})
        t = nxt
    bed = _r(rng, 21 * 60, 23 * 60 + 30)
    if rng.random() < 0.75 and t < bed - 60:
        spot = rng.choice(evening_spots)
        go = _r(rng, t, min(t + 120, bed - 60))
        blocks.append({"start": t, "end": go, "place": home, "act": "rest"})
        blocks.append({"start": go, "end": bed, "place": spot, "act": "chat" if world.kind(spot) == "public" else "drink"})
    else:
        blocks.append({"start": t, "end": bed, "place": home, "act": "rest"})
    blocks.append({"start": max(bed, t), "end": DAY, "place": home, "act": "sleep"})
    return normalize(blocks)


def quick_draft(world: World, seed: int = 5) -> dict:
    rng = random.Random(seed)
    schedules = {v["id"]: _day(rng, world, v) for v in world.villagers}
    validate(world, schedules)
    return schedules


PROMPT = """You plan one day for each villager in the town of {town}.
Places (id: name, opening hours): {places}
Villagers (id: role, home, workplace): {people}
Reply with JSON only: {{"<villager id>": [{{"start": "HH:MM", "end": "HH:MM", "place": "<place id>",
"act": "sleep|eat|work|chat|rest|drink|errand"}}, ...], ...}}. Each day must run from 00:00 to 24:00 with no gaps."""


def build_prompt(world: World) -> str:
    places = "; ".join(f"{pid}: {p['name']}" + (f" ({p['open']})" if "open" in p else "")
                       for pid, p in world.locations.items())
    people = "; ".join(f"{v['id']}: {v['role']}, {v['home']}, {v['work']}" for v in world.villagers)
    return PROMPT.format(town=world.town, places=places, people=people)


def parse_model_reply(world: World, text: str) -> dict:
    """Turn a model's JSON reply into schedules; raises ScheduleError if it doesn't describe a full day."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ScheduleError("the model's reply has no JSON object in it")
    try:
        raw = json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ScheduleError(f"the model's reply isn't valid JSON: {e}") from None
    return read_schedules(world, raw)


class DrafterError(RuntimeError):
    """The local model couldn't be reached or didn't answer."""


def ollama_draft(world: World, model: str = "llama3.2", host: str = "http://localhost:11434") -> dict:
    import urllib.error  # imported here so the offline path never loads the network stack
    import urllib.request
    body = json.dumps({"model": model, "prompt": build_prompt(world), "stream": False, "format": "json"}).encode()
    req = urllib.request.Request(f"{host}/api/generate", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            reply = json.loads(resp.read())["response"]
    except urllib.error.HTTPError as e:
        raise DrafterError(f"Ollama answered {e.code} (is the model {model!r} pulled? try: ollama pull {model})") from None
    except (urllib.error.URLError, OSError) as e:
        raise DrafterError(f"can't reach Ollama at {host}: is it running? ({getattr(e, 'reason', e)})") from None
    return parse_model_reply(world, reply)
