"""Turn a repair run into the JSON the studio page plays back, and into a self-contained HTML file."""
from __future__ import annotations

import json
from pathlib import Path

from . import checker

STUDIO = Path(__file__).resolve().parent / "studio"


def run_payload(world, run, seed=None, drafter="quick"):
    """Everything the page needs: the town, the draft, each step's change and the problems left after it.

    Most problems stay open for many steps, so each is stored once in `problem_table` and the steps list
    the indexes of the ones still open."""
    table, index = [], {}

    def ref(problems):
        out = []
        for p in problems:
            key = (p["kind"], p["start"], p["end"], p["villager"], p["place"], p["message"])
            if key not in index:
                index[key] = len(table)
                table.append(p)
            out.append(index[key])
        return out

    steps = [{"step": st["step"], "problem": st["problem"], "fix": st["fix"], "changed": st["changed"],
              "left": st["left"], "problems": ref(st["problems"])} for st in run["steps"]]
    return {
        "world": world.to_dict(),
        "seed": seed,
        "drafter": drafter,
        "draft": run["draft"],
        "start_problems": ref(run["start_problems"]),
        "steps": steps,
        "final": run["final"],
        "problems": ref(run["problems"]),
        "unfixable": run.get("unfixable", []),
        "problem_table": table,
        "kinds": list(checker.ORDER),
    }


def to_json(payload) -> str:
    return json.dumps(payload, separators=(",", ":"))


def standalone_html(payload, data: str | None = None) -> str:
    """studio/index.html with its CSS, JS and this run inlined, so it opens straight from disk.
    Pass `data` if you already have the payload as JSON text."""
    html = (STUDIO / "index.html").read_text(encoding="utf-8")
    css = (STUDIO / "style.css").read_text(encoding="utf-8")
    js = (STUDIO / "app.js").read_text(encoding="utf-8")
    data = (data if data is not None else to_json(payload)).replace("</", "<\\/")
    html = html.replace('<link rel="stylesheet" href="style.css">', f"<style>\n{css}\n</style>")
    html = html.replace('<script src="app.js"></script>',
                        f"<script>window.RUN = {data};</script>\n<script>\n{js}\n</script>")
    return html
