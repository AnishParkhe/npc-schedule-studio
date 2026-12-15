"""npcsched: check a village's NPC schedules, repair them one small change at a time, and watch the day.

  python -m npcsched repair my_day.json [--out out]       repair your own day: writes out/run.json, studio.html, schedules.json
  python -m npcsched check my_day.json                    list its problems (exit 1 if there are any)
  python -m npcsched demo [--seed 5] [--out out]          the same for a day the quick drafter writes
  python -m npcsched serve [--port 8000]                  the studio in your browser: new drafts, import a day
  python -m npcsched --world mytown.json <command>        use your own town instead of Millbrook

Times in a schedules file can be minutes after midnight (540) or "09:00".
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def _draft(world, args):
    from . import drafter
    if args.drafter == "ollama":
        return drafter.ollama_draft(world, model=args.model)
    return drafter.quick_draft(world, seed=args.seed)


def _read_day(world, path):
    """Read a day; if it covers only some villagers, return the town narrowed to them."""
    from .model import ScheduleError, read_schedules
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ScheduleError(f"no such file: {path}") from None
    except json.JSONDecodeError as e:
        raise ScheduleError(f"{path} isn't valid JSON: {e}") from None
    day = read_schedules(world, raw, partial=True)
    if len(day) < len(world.villagers):
        print(f"checking {len(day)} of {len(world.villagers)} villagers; the others are left out of the place rules "
              f"(staffing and capacity count only these)", file=sys.stderr)
        world = world.subset(day)
    return world, day


def _write_run(world, run, out, seed, source):
    from . import export
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    payload = export.run_payload(world, run, seed=seed, drafter=source)
    data = export.to_json(payload)
    (out / "run.json").write_text(data, encoding="utf-8")
    (out / "studio.html").write_text(export.standalone_html(payload, data), encoding="utf-8")
    (out / "schedules.json").write_text(json.dumps(run["final"], indent=1), encoding="utf-8")
    print(f"{world.town}: {plural(len(world.villagers), 'villager')}, the day has {plural(len(run['start_problems']), 'problem')}")
    print(f"repaired in {plural(len(run['steps']), 'step')}, {len(run['problems'])} left")
    for u in run["unfixable"]:
        print(f"  unfixable: {u['message']} ({u['why']})")
    print(f"wrote {out / 'run.json'}, {out / 'studio.html'}, {out / 'schedules.json'}")
    return 0 if not run["problems"] else 1


def cmd_demo(args):
    from . import model, repair
    world = model.load_world(args.world)
    return _write_run(world, repair.repair(world, _draft(world, args)), args.out, args.seed, args.drafter)


def cmd_repair(args):
    from . import model, repair
    world, day = _read_day(model.load_world(args.world), args.file)
    return _write_run(world, repair.repair(world, day), args.out, None, Path(args.file).name)


def cmd_check(args):
    from . import checker, model
    world, day = _read_day(model.load_world(args.world), args.file)
    problems = checker.check(world, day)
    for p in problems:
        print(f"{p['kind']:>9}  {p['message']}")
    print(plural(len(problems), "problem"))
    return 1 if problems else 0


def cmd_serve(args):
    from .server import serve
    serve(args.port, args.world)
    return 0


def main(argv=None):
    from .drafter import DrafterError
    from .model import WORLD_FILE, ScheduleError, WorldError
    ap = argparse.ArgumentParser(prog="npcsched", description=__doc__.splitlines()[0],
                                 epilog="\n".join(__doc__.splitlines()[2:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--world", default=str(WORLD_FILE), help="town file (default: the bundled Millbrook)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("repair", help="repair a day you wrote; write the studio page")
    r.add_argument("file")
    r.add_argument("--out", default="out")
    c = sub.add_parser("check", help="list the problems in a day")
    c.add_argument("file")
    d = sub.add_parser("demo", help="draft a day, then repair it; write the studio page")
    d.add_argument("--seed", type=int, default=5)
    d.add_argument("--drafter", choices=("quick", "ollama"), default="quick")
    d.add_argument("--model", default="llama3.2", help="Ollama model for --drafter ollama")
    d.add_argument("--out", default="out")
    s = sub.add_parser("serve", help="run the studio at http://localhost:PORT")
    s.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    try:
        return {"demo": cmd_demo, "repair": cmd_repair, "check": cmd_check, "serve": cmd_serve}[args.cmd](args)
    except (WorldError, ScheduleError, DrafterError, OSError) as e:
        print(f"npcsched: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
