import copy
import json
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from npcsched import checker, drafter, export, model, repair
from npcsched.model import DAY, WALK, block, hm, paint

ROOT = Path(__file__).resolve().parent.parent
HAMLET = Path(__file__).resolve().parent / "data" / "hamlet.json"


@pytest.fixture(scope="module")
def world():
    return model.load_world()


@pytest.fixture(scope="module")
def clean(world):
    """A day with no problems: the repaired seed-5 draft."""
    return repair.repair(world, drafter.quick_draft(world, 5))["final"]


def full_day(*blocks):
    return model.normalize([block(*b) for b in blocks])


def kinds(problems):
    return sorted({p["kind"] for p in problems})


def run_cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "npcsched", *args], cwd=cwd, capture_output=True, text=True)


# ---------- model ----------

def test_time_helpers():
    assert hm("09:30") == 570 and hm("24:00") == DAY
    assert model.fmt(570) == "09:30"
    assert model.span("06:00-14:00") == (360, 840)
    with pytest.raises(ValueError):
        hm("25:00")
    with pytest.raises(ValueError):
        model.span("14:00-06:00")


def test_paint_overwrites_only_the_window():
    day = full_day((0, 600, "forge_house", "sleep"), (600, DAY, "bram_forge", "work"))
    out = paint(day, 540, 660, "town_square", "chat")
    assert [(b["start"], b["end"], b["place"]) for b in out] == [
        (0, 540, "forge_house"), (540, 660, "town_square"), (660, DAY, "bram_forge")]


def test_walk_minutes_follow_the_drawn_streets(world):
    # door -> main street -> along it -> other door, exactly the route the map and Blender draw
    for a in world.locations:
        for b in world.locations:
            if a != b:
                assert world.walk_minutes(a, b) == model.route_length(world.route(a, b))
    assert world.walk_minutes("dockside_house", "fishing_pier") == 3 + 4 + 2
    assert world.walk_minutes("chapel", "chapel") == 0


def test_studio_map_draws_the_same_route():
    """The page's streetPath() must match model.street_route; checked by running the page's code in Node."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed")
    js = (ROOT / "npcsched" / "studio" / "app.js").read_text()
    start = js.index("function streetPath")
    fn = js[start:js.index("\n}\n", start) + 2]
    world = json.loads((ROOT / "npcsched" / "world.json").read_text())
    script = (f"const RUN = {{world: {json.dumps(world)}}};\n"
              "const loc = (id) => RUN.world.locations[id];\n"
              "const streetY = () => RUN.world.street_y ?? 18;\n" + fn +
              "\nconst out = {};\nfor (const a in RUN.world.locations) for (const b in RUN.world.locations) "
              "out[a + '>' + b] = streetPath(a, b);\nconsole.log(JSON.stringify(out));")
    drawn = json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout)
    w = model.World(world)
    for key, pts in drawn.items():
        a, b = key.split(">")
        assert [tuple(p) for p in pts] == [tuple(p) for p in w.route(a, b)]


def test_read_schedules_accepts_hhmm(world, clean):
    raw = {vid: [{**b, "start": model.fmt(b["start"]), "end": model.fmt(b["end"])} for b in blocks]
           for vid, blocks in clean.items()}
    assert model.read_schedules(world, raw) == clean


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(ghost=[]), "unknown villager"),
    (lambda d: d.pop("bram"), "no schedule for bram"),
    (lambda d: d["bram"].pop(1), "gap"),
    (lambda d: d["bram"][0].update(start="00:00", end="banana"), "not a time"),
    (lambda d: d["bram"][0].update(place="moon"), "unknown place"),
    (lambda d: d["bram"][0].pop("end"), "missing 'end'"),
    (lambda d: d["bram"][1].update(start=d["bram"][1]["end"], end=d["bram"][1]["start"]), "ends .* before it starts"),
    (lambda d: d["bram"][0].update(act="dance"), "unknown act 'dance'"),
    (lambda d: d["bram"][0].pop("act"), "missing 'act'"),
    (lambda d: d["bram"][0].update(place=["x"]), "place must be a place id"),
    (lambda d: d["bram"][0].update(act="walk"), "act 'walk' is only for walking blocks"),
    (lambda d: d["bram"][0].update(start=-5), "starts at -00:05, not 00:00"),
    (lambda d: d.update(bram=[{"start": 0, "end": DAY, "place": "walk", "to": "forge_house"}]), "ends in a walk"),
])
def test_read_schedules_explains_bad_input(world, clean, change, message):
    raw = copy.deepcopy(clean)
    change(raw)
    with pytest.raises(model.ScheduleError, match=message):
        model.read_schedules(world, raw)


def test_walks_must_say_where_they_go(world, clean):
    raw = copy.deepcopy(clean)
    walk = next(b for b in raw["hob"] if b["place"] == WALK)
    walk.pop("to")
    with pytest.raises(model.ScheduleError, match="needs a 'to'"):
        model.read_schedules(world, raw)
    walk["to"] = "chapel"
    with pytest.raises(model.ScheduleError, match="heads to chapel"):
        model.read_schedules(world, raw)


@pytest.mark.parametrize("change, message", [
    (lambda w: w["locations"]["town_square"].update(kind="park"), "kind must be"),
    (lambda w: w["locations"]["chapel"].pop("open"), "no opening hours"),
    (lambda w: w["locations"]["chapel"].update(open="9-5"), "chapel"),
    (lambda w: w["villagers"][0].update(home="chapel"), "isn't a place of kind 'home'"),
    (lambda w: w["locations"]["town_square"].update(kind="home"), "public place"),
])
def test_world_file_errors_are_clear(change, message):
    data = json.loads((ROOT / "npcsched" / "world.json").read_text())
    change(data)
    with pytest.raises(model.WorldError, match=message):
        model.World(data)


# ---------- checker: each rule on a small change to a clean day ----------

def test_clean_day_has_no_problems(world, clean):
    assert checker.check(world, clean) == []


def test_closed(world, clean):
    s = copy.deepcopy(clean)
    s["tess"] = paint(s["tess"], 22 * 60, 23 * 60, WALK, "walk", to="general_store")
    s["tess"] = paint(s["tess"], 23 * 60, 23 * 60 + 30, "general_store", "errand")
    s["tess"] = paint(s["tess"], 23 * 60 + 30, 23 * 60 + 59, WALK, "walk", to="forge_house")
    s["tess"] = paint(s["tess"], 23 * 60 + 59, DAY, "forge_house", "sleep")
    found = [p for p in checker.check(world, s) if p["kind"] == "closed"]
    assert len(found) == 1 and found[0]["villager"] == "tess" and found[0]["start"] == 23 * 60


def test_unstaffed(world, clean):
    s = copy.deepcopy(clean)
    for w in ("elsie", "tomas"):
        s[w] = paint(s[w], 0, DAY, world.by_id[w]["home"], "sleep")
    found = [p for p in checker.check(world, s) if p["kind"] == "unstaffed"]
    assert [(p["place"], p["start"], p["end"]) for p in found] == [("elsie_bakery", 360, 840)]


def test_capacity(world, clean):
    s = copy.deepcopy(clean)
    for vid in world.by_id:
        s[vid] = paint(s[vid], 0, DAY, "town_square", "chat")
    assert [p for p in checker.check(world, s) if p["kind"] == "capacity"] == []   # 12 in a square that holds 20
    for vid in list(world.by_id)[:7]:
        s[vid] = paint(s[vid], 18 * 60, 19 * 60, "crooked_mug", "drink")
    found = [p for p in checker.check(world, s) if p["kind"] == "capacity"]
    assert len(found) == 1 and found[0]["place"] == "crooked_mug" and found[0]["peak"] == 7


def test_capacity_zero_is_a_real_limit():
    data = json.loads(HAMLET.read_text())
    data["locations"]["green"]["capacity"] = 0           # a green nobody may stand on
    w = model.World(data)
    day = {vid: full_day((0, DAY, w.by_id[vid]["home"], "sleep")) for vid in w.by_id}
    day["ash"] = paint(day["ash"], 19 * 60, 20 * 60, "green", "chat")
    assert [p["place"] for p in checker.check(w, day) if p["kind"] == "capacity"] == ["green"]
    data["locations"]["inn"]["capacity"] = 0             # ...but a shop with staff can't hold 0
    with pytest.raises(model.WorldError, match="could never be staffed"):
        model.World(data)


def test_eating_at_work_is_not_minding_the_shop(world, clean):
    s = copy.deepcopy(clean)
    for w in ("bram", "tess"):
        s[w] = [dict(b, act="eat") if b["place"] == "bram_forge" else b for b in s[w]]
    found = [p for p in checker.check(world, s) if p["kind"] == "unstaffed"]
    assert [(p["place"], p["start"], p["end"]) for p in found] == [("bram_forge", 540, 1020)]


def test_a_lunch_break_needs_no_staff(world, clean):
    s = copy.deepcopy(clean)
    s["greta"] = paint(s["greta"], 12 * 60 + 30, 13 * 60 + 15, "general_store", "eat")
    assert [p for p in checker.check(world, s) if p["kind"] == "unstaffed"] == []
    s["greta"] = paint(s["greta"], 12 * 60 + 15, 12 * 60 + 30, "general_store", "eat")
    found = [p for p in checker.check(world, s) if p["kind"] == "unstaffed"]
    assert [(p["start"], p["end"]) for p in found] == [(735, 750)]


def test_quest(world, clean):
    s = copy.deepcopy(clean)
    s["aldo"] = paint(s["aldo"], 0, DAY, "vicarage", "rest")
    found = [p for p in checker.check(world, s) if p["kind"] == "quest"]
    assert len(found) == 1 and found[0]["villager"] == "aldo" and found[0]["found"] == 0


def test_travel(world, clean):
    s = copy.deepcopy(clean)
    s["hob"] = full_day((0, 300, "dockside_house", "sleep"), (300, 720, "fishing_pier", "work"),
                        (720, DAY, "dockside_house", "rest"))
    found = [p for p in checker.check(world, s) if p["villager"] == "hob"]
    assert kinds(found) == ["travel"] and len(found) == 2
    assert found[0]["need"] == 9 and found[0]["have"] == 0


# ---------- drafter ----------

def test_quick_draft_is_seeded_and_complete(world):
    a, b = drafter.quick_draft(world, 7), drafter.quick_draft(world, 7)
    assert a == b
    model.validate(world, a)
    assert drafter.quick_draft(world, 8) != a
    assert drafter.quick_draft(world) == drafter.quick_draft(world, 5)   # one default seed everywhere


def test_drafts_have_problems_of_every_kind(world):
    assert kinds(checker.check(world, drafter.quick_draft(world, 5))) == sorted(checker.ORDER)


def test_parse_model_reply(world):
    reply = {v["id"]: [{"start": "00:00", "end": "24:00", "place": v["home"], "act": "rest"}] for v in world.villagers}
    sched = drafter.parse_model_reply(world, "Sure! " + json.dumps(reply) + " Hope that helps.")
    assert sched["bram"] == [{"start": 0, "end": DAY, "place": "forge_house", "act": "rest"}]
    with pytest.raises(model.ScheduleError, match="no schedule"):
        drafter.parse_model_reply(world, json.dumps({"bram": reply["bram"]}))
    with pytest.raises(model.ScheduleError, match="no JSON"):
        drafter.parse_model_reply(world, "I can't do that.")


def test_ollama_not_running_is_a_clear_error(world):
    with pytest.raises(drafter.DrafterError, match="is it running"):
        drafter.ollama_draft(world, host="http://127.0.0.1:9")


# ---------- repair ----------

@pytest.mark.parametrize("seed", range(1, 61))
def test_repair_reaches_zero(world, seed):
    run = repair.repair(world, drafter.quick_draft(world, seed))
    model.validate(world, run["final"])
    assert run["problems"] == [] and run["unfixable"] == []
    assert checker.check(world, run["final"]) == []


def test_repaired_days_make_sense(world):
    """Zero problems isn't enough: nobody walks to where they already are, no stop is shorter than min_stay,
    nobody nips out and straight back for less than the round trip, and lunches survive."""
    lunches = kept = 0
    for seed in range(1, 201):
        run = repair.repair(world, drafter.quick_draft(world, seed))
        for vid, blocks in run["final"].items():
            stays = [b for b in blocks if b["place"] != WALK]
            for prev, nxt in zip(stays, stays[1:]):
                assert not (prev["place"] == nxt["place"] and prev["end"] != nxt["start"]), (seed, vid, prev)
            for i in range(1, len(stays) - 1):
                s, a, b = stays[i], stays[i - 1], stays[i + 1]
                assert s["end"] - s["start"] >= world.min_stay, (seed, vid, s)
                if a["place"] == b["place"] and s["act"] != "work" and s["place"] != world.by_id[vid]["work"]:
                    assert s["end"] - s["start"] >= 2 * world.walk_minutes(a["place"], s["place"]), (seed, vid, s)
                hours = world.hours.get(s["place"])
                if a["place"] == b["place"] and hours and (s["end"] <= hours[0] or s["start"] >= hours[1]):
                    assert s["end"] - s["start"] >= 2 * world.walk_minutes(a["place"], s["place"]), (seed, vid, s)
            had = any(b["act"] == "eat" and 600 <= b["start"] < 900 for b in run["draft"][vid])
            has = any(b["act"] == "eat" and 600 <= b["start"] < 900 for b in blocks)
            lunches += had
            kept += had and has
    assert kept / lunches > 0.95


def test_closed_fixes_keep_the_shift(world):
    """Arriving early or leaving late trims the edge of a shift; it never throws away the work in opening hours."""
    def worked(blocks, place):
        o, c = world.hours.get(place, (0, DAY))
        return sum(max(0, min(b["end"], c) - max(b["start"], o)) for b in blocks
                   if b["place"] == place and b["act"] == "work")

    for seed in range(1, 201):
        run = repair.repair(world, drafter.quick_draft(world, seed))
        day = dict(run["draft"])
        for st in run["steps"]:
            for vid, blocks in st["changed"].items():
                if st["problem"]["kind"] == "closed":
                    own = world.by_id[vid]["work"]
                    lost = worked(day[vid], own) - worked(blocks, own)
                    walk = world.walk_minutes(world.by_id[vid]["home"], own)
                    assert lost <= st["problem"]["end"] - st["problem"]["start"] + walk, (seed, st["fix"], lost)
                day[vid] = blocks


def test_each_step_fixes_its_problem_and_logs_one_villager(world):
    run = repair.repair(world, drafter.quick_draft(world, 5))
    sched = run["draft"]
    for st in run["steps"]:
        sched = {**sched, **st["changed"]}
        assert len(st["changed"]) == 1
        assert st["problem"] not in st["problems"]
        assert st["left"] == len(st["problems"])
    assert sched == run["final"]


def test_repair_keeps_the_draft_untouched(world):
    draft = drafter.quick_draft(world, 3)
    before = json.dumps(draft, sort_keys=True)
    repair.repair(world, draft)
    assert json.dumps(draft, sort_keys=True) == before


def test_unfixable_problems_are_reported_not_raised():
    data = json.loads(HAMLET.read_text())
    data["locations"]["mill"]["capacity"] = 1            # one person fits, and both millers work the same hours
    w = model.World(data)
    day = {}
    for vid, v in w.by_id.items():                       # both at the mill 07:20-15:00, walks exactly long enough
        need = w.walk_minutes(v["home"], v["work"])
        day[vid] = full_day((0, 440 - need, v["home"], "sleep"), (440 - need, 440, WALK, "walk", v["work"]),
                            (440, 900, v["work"], "work"), (900, 900 + need, WALK, "walk", v["home"]),
                            (900 + need, DAY, v["home"], "rest"))
    run = repair.repair(w, day)
    stuck = [u for u in run["unfixable"] if u["kind"] == "capacity"]
    assert stuck and stuck[0]["place"] == "mill" and "own staff" in stuck[0]["why"]
    assert any(p["kind"] == "capacity" for p in run["problems"])


def test_another_town_with_other_ids_repairs_to_zero(tmp_path):
    path = HAMLET
    w = model.load_world(path)
    for seed in range(1, 31):
        run = repair.repair(w, drafter.quick_draft(w, seed))
        assert run["problems"] == [], (seed, run["problems"][:1])
    r = run_cli("--world", str(path), "demo", "--seed", "3", "--out", str(tmp_path / "o"))
    assert r.returncode == 0, r.stderr
    assert "Oakhollow: 3 villagers" in r.stdout


# ---------- export, command line and server ----------

def test_standalone_html_inlines_everything(world):
    run = repair.repair(world, drafter.quick_draft(world, 5))
    html = export.standalone_html(export.run_payload(world, run, 5))
    assert "window.RUN = " in html and 'src="app.js"' not in html and 'href="style.css"' not in html
    assert "</script>" not in html.split("window.RUN = ", 1)[1].split(";</script>", 1)[0]


def test_cli_demo_repair_and_check(tmp_path):
    out = tmp_path / "out"
    r = run_cli("demo", "--seed", "5", "--out", str(out))
    assert r.returncode == 0, r.stderr
    assert "the day has 80 problems" in r.stdout and "0 left" in r.stdout
    payload = json.loads((out / "run.json").read_text())
    table = payload["problem_table"]
    assert len(payload["start_problems"]) == 80 and payload["problems"] == []
    assert payload["steps"][0]["problem"] == table[payload["start_problems"][0]]
    assert run_cli("check", str(out / "schedules.json")).stdout.strip().endswith("0 problems")

    # a day written by hand, with HH:MM times, goes through repair
    mine = {vid: [{"start": "00:00", "end": "08:00", "place": v["home"], "act": "sleep"},
                  {"start": "08:00", "end": "17:00", "place": v["work"], "act": "work"},
                  {"start": "17:00", "end": "24:00", "place": v["home"], "act": "rest"}]
            for vid, v in model.load_world().by_id.items()}
    (tmp_path / "mine.json").write_text(json.dumps(mine))
    r = run_cli("check", str(tmp_path / "mine.json"))
    assert r.returncode == 1 and "travel" in r.stdout and "closed" in r.stdout
    r = run_cli("repair", str(tmp_path / "mine.json"), "--out", str(tmp_path / "fixed"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert run_cli("check", str(tmp_path / "fixed" / "schedules.json")).returncode == 0

    # a day for just the NPCs you're working on
    (tmp_path / "two.json").write_text(json.dumps({"bram": mine["bram"], "tess": mine["tess"]}))
    r = run_cli("repair", str(tmp_path / "two.json"), "--out", str(tmp_path / "two"))
    assert r.returncode == 0 and "checking 2 of 12 villagers" in r.stderr, r.stdout + r.stderr
    assert set(json.loads((tmp_path / "two" / "schedules.json").read_text())) == {"bram", "tess"}
    (tmp_path / "one.json").write_text(json.dumps({"bram": mine["bram"]}))
    r = run_cli("repair", str(tmp_path / "one.json"), "--out", str(tmp_path / "one"))
    assert "Millbrook: 1 villager, the day has" in r.stdout and "1 villagers" not in r.stdout

    # one problem, one step: every count in the summary is singular
    fixed = json.loads((tmp_path / "fixed" / "schedules.json").read_text())
    hob = fixed["hob"]
    first_walk = next(i for i, b in enumerate(hob) if b["place"] == WALK)
    hob[first_walk - 1]["end"] = hob[first_walk]["end"]       # Hob now teleports to the pier
    del hob[first_walk]
    (tmp_path / "onestep.json").write_text(json.dumps(fixed))
    r = run_cli("repair", str(tmp_path / "onestep.json"), "--out", str(tmp_path / "os"))
    assert "the day has 1 problem\n" in r.stdout and "repaired in 1 step," in r.stdout, r.stdout


@pytest.mark.parametrize("content, message", [
    ("{not json", "isn't valid JSON"),
    ('{"ghost": []}', "unknown villager"),
    (None, "no such file"),
])
def test_cli_errors_are_one_line(tmp_path, content, message):
    path = tmp_path / "day.json"
    if content is not None:
        path.write_text(content)
    r = run_cli("check", str(path))
    assert r.returncode == 2 and message in r.stderr and "Traceback" not in r.stderr


def test_cli_bad_world(tmp_path):
    (tmp_path / "w.json").write_text('{"town": "x"}')
    r = run_cli("--world", str(tmp_path / "w.json"), "demo")
    assert r.returncode == 2 and "has no 'locations'" in r.stderr and "Traceback" not in r.stderr


@pytest.fixture
def server():
    from npcsched.server import make_server
    httpd = make_server(0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_server_endpoints(server, clean):
    status, body = _get(f"{server}/api/run?seed=12")
    assert status == 200 and body["seed"] == 12 and body["problems"] == []
    assert _get(f"{server}/api/run?seed=abc") == (400, {"error": "seed must be a whole number"})
    assert _get(f"{server}/api/run?drafter=gpt")[0] == 400
    status, body = _get(f"{server}/api/repair", json.dumps(clean).encode())
    assert status == 200 and body["start_problems"] == [] and body["drafter"] == "imported"
    status, body = _get(f"{server}/api/repair", json.dumps({"bram": clean["bram"]}).encode())
    assert status == 200 and [v["id"] for v in body["world"]["villagers"]] == ["bram"]
    assert body["partial"] == {"checked": 1, "of": 12}
    status, body = _get(f"{server}/api/repair", b'{"bram": [{"start": 0, "end": 1440, "place": ["x"], "act": "sleep"}]}')
    assert status == 400 and "place must be a place id" in body["error"]
    status, body = _get(f"{server}/api/repair", b'{"ghost": []}')
    assert status == 400 and "unknown villager" in body["error"]
    with urllib.request.urlopen(f"{server}/") as r:
        assert b"NPC Schedule Studio" in r.read()


# ---------- the fast checker agrees with the slow minute-by-minute reference ----------

@pytest.mark.parametrize("seed", [1, 5, 17, 26, 51, 135])
def test_fast_checker_matches_reference(world, seed):
    from reference_checker import check as slow_check
    run = repair.repair(world, drafter.quick_draft(world, seed))
    sched = run["draft"]
    assert checker.check(world, sched) == slow_check(world, sched) == run["start_problems"]
    for i, st in enumerate(run["steps"]):
        sched = {**sched, **st["changed"]}
        if i % 6 == 0 or i == len(run["steps"]) - 1:
            assert st["problems"] == slow_check(world, sched)
