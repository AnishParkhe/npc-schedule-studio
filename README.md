# NPC Schedule Studio

Check the daily routines of a game town's NPCs against the town's rules, repair them one small change at a time, and
watch the repaired day: on a map in the browser, or rendered in Blender.

[![The studio fixing an 80-problem day, then the Blender village living the repaired day](docs/demo.webp)](docs/demo.mp4)

*The studio repairing an 80-problem day step by step, the day played back on the map, then Millbrook in Blender
from morning to night. [Full video (MP4, 46 s)](docs/demo.mp4).*

## Why

NPC routines look fine as a table and fall apart when you play them. In the day this repo uses as its demo (a
first draft from the built-in drafter) the forge opened at 9 with Bram still at breakfast, three villagers were
drinking at the tavern hours before it opened, and 61 of the 80 problems were villagers changing place faster than
anyone can walk. Each fix can break something else, so the repair goes one step at a time and checks the whole
town again after every step.

## What it checks

| Rule | A problem looks like |
|---|---|
| closed | Hob is at The Crooked Mug 14:00-17:00, but it's open 17:00-23:30 |
| unstaffed | Bram's Forge is open but nobody is working 09:00-09:15 (eating lunch there doesn't count) |
| capacity | The Crooked Mug holds 6, but 8 people are there 18:15-21:30 |
| quest | Wren gives quests but is only findable 120 min between 09:00 and 20:00 (needs 150) |
| travel | Hob can't walk Dockside House -> Fishing Pier in 0 min (needs 9) |

Walking time is the length of the route everyone takes: from the door to the main street, along it, and up to the
next door (1 grid unit = 1 minute). The studio's map and the Blender village draw exactly that route, and a test
checks they agree. Workers may arrive 30 minutes before opening and stay 30 minutes after closing. A shop is staffed
only while one of its workers is there working; a one-person shop can have a lunch `break` when it needs no staff
(the General Store closes 12:30-13:15).

## How it repairs

Each step takes the first open problem and makes one small change to one villager's day. One change can clear more
than one problem (a walk planned in for a late leaver also ends their stay in a closed shop), which is why the demo
goes from 80 problems to 0 in 61 steps:

- **closed**: arrived early? stay a little longer where you were. Staying late? go on to the next stop, or home, or
  the square, and still arrive on time
- **capacity**: whoever arrived last skips that place
- **unstaffed**: the worker whose day is least disturbed covers the gap (joined to their own shift when it's close,
  at least 30 minutes); a meal the cover runs over moves next to it while a co-worker minds the shop, or into the
  shop's lunch break
- **quest**: the quest giver walks to the square and waits there for a while
- **travel**: make room for the walk by shortening the cheapest neighbour (sleep and rest first, time at your own
  workplace last); if that would cut into a shift, skip the short stop instead (a skipped meal is eaten where you are)

After each fix the changed day is tidied: walks always head to the next stop, nobody walks to where they already
are, no stop is shorter than 15 minutes, and nobody walks out and straight back for less time than the round trip.

On 1,000 random drafts (seeds 1-1000) every one reaches zero problems, in 46 to 69 steps, and 96% of the lunches
in the drafts are still there afterwards. The rest belong to villagers who end up covering their shop through lunch
with nobody to swap with, most often the priest and the baker. A problem no rule can fix
(for example a shop whose own staff are more than it holds) is reported as unfixable instead of looping.

![The studio partway through a repair: the timeline, the repair log with a before/after bar, the open problems and the map](docs/app.png)

## Run it

Python 3.10 or newer, nothing else to install.

```bash
git clone https://github.com/AnishParkhe/npc-schedule-studio
cd npc-schedule-studio
python -m npcsched demo                  # the demo day (seed 5): out/run.json, out/studio.html, out/schedules.json
```

```
Millbrook: 12 villagers, the day has 80 problems
repaired in 61 steps, 0 left
```

Open `out/studio.html` in a browser. **Fix next** applies one repair, **Fix all** plays them all, and the slider or
**Play day** moves the clock: the map shows where everyone is, walking along the streets.

### Your own day

Write the day as JSON, one list of blocks per villager, with times as `"HH:MM"` or minutes after midnight. A walk is
a block with `"place": "walk"` and `"to"`: where it's heading.

```json
{
  "bram": [
    {"start": "00:00", "end": "07:30", "place": "forge_house", "act": "sleep"},
    {"start": "07:30", "end": "08:45", "place": "forge_house", "act": "eat"},
    {"start": "08:45", "end": "08:56", "place": "walk", "to": "bram_forge"},
    {"start": "08:56", "end": "17:00", "place": "bram_forge", "act": "work"},
    ...
  ],
  ...
}
```

```bash
python -m npcsched check my_day.json               # lists the problems; exit code 1 if there are any
python -m npcsched repair my_day.json --out out    # repairs it: out/studio.html shows every step, out/schedules.json the result
```

Every stop needs an `act`: sleep, eat, work, chat, rest, drink or errand. The file can cover just the villagers you're
working on: the others are then left out of the place rules (staffing and capacity count only the ones in the file).
Bad input gets a one-line message (exit code 2), for example `npcsched: bram: walk at 08:45 heads to chapel but the
next stop is bram_forge` or `npcsched: bram block 2: ends (07:30) before it starts (08:45)`.

### The studio with a local server

```bash
python -m npcsched serve                 # http://localhost:8000
```

Here **New draft** makes a fresh day from the seed, **Import JSON** repairs a day you wrote, and **Export JSON**
saves the day at the current step. The server listens on 127.0.0.1 only.

### Drafts from a local model (optional)

The built-in drafter is seeded and offline: it writes plausible routines but never plans the walking, so there is
always something to fix. If you run [Ollama](https://ollama.com), the studio can ask a local model for the draft
instead (Draft: Local model, or `python -m npcsched demo --drafter ollama --model llama3.2`). The reply has to be a
complete day for every villager; anything else is reported as an error.

### Your own town

The town is `npcsched/world.json`: places with grid coordinates, a kind (`home`, `business`, `work`, `public`),
opening hours, an optional lunch break and capacity, and villagers with a home, a workplace and whether they give quests. Places can also say
what they're for (`meals`, `evening`, `errands`) and how to draw them (`short`, `color`, `style`). Nothing else in
the code knows Millbrook's place names, and the Blender cameras are worked out from the town's own layout. In
Blender a place without a `style` is drawn as a plain house or shop (an `evening` place gets the tavern's terrace),
and people inside shops are out of sight;
`tests/data/hamlet.json` is a second, smaller town (3 villagers, a mill and an inn) you can try and the tests run on.

```bash
python -m npcsched --world mytown.json demo
```

## The village in Blender

![Millbrook in the morning, rendered with Cycles: the river and pier, the farm, the square](docs/village.jpg)

`blender/village.py` builds the town from the same town file: timber-framed houses with bevelled walls, windows on
every side and pitched roofs, the chapel's spire, shop awnings, the smith's anvil in the forge yard, the baker's
stall, the tavern's terrace, a mill's water wheel, the pier over a rippling river with a sandy shore and a boat, the farm's crop rows and
fence, street lamps, broadleaf trees and pines in varied shapes, shrubs and rocks. Each villager (legs, body, arms, head, eyes) is placed where the repaired schedule says
they are at that minute: inside homes, shops and the chapel they're out of sight, on the terrace they sit at the
tables, the smith hammers at the anvil, and walkers swing their arms along the same route the studio draws. The
sun, sky, window lights and lamps follow the clock.

![Millbrook in the evening: lit windows and villagers on the tavern terrace](docs/village-night.jpg)

```bash
pip install bpy                                   # Blender as a Python module (about 900 MB installed)
python -m npcsched demo
python blender/village.py --run out/run.json --out renders --still 08:40                          # wide view
python blender/village.py --run out/run.json --out renders --still 21:00 --still-view evening   # at the tavern
python blender/village.py --run out/run.json --out renders --shot morning --shot evening --frames 72 --res 960x540 --samples 10
ffmpeg -framerate 24 -i renders/morning/%04d.png -c:v libx264 -pix_fmt yuv420p -crf 23 morning.mp4
```

You can also run it inside Blender: `blender -b -P blender/village.py -- --run out/run.json --still 08:40`.
Each shot is a time-lapse of 72 moving frames, then 12 held frames so it ends still. At 960x540 and 10 samples a
frame took about 15 s (day) to 21 s (night, with the street lamps) on two CPU cores.

## Tests

```bash
pip install pytest
python -m pytest -q
```

The tests cover each rule on a small change to a clean day (including that eating at work isn't staffing and that a lunch
break needs no staff); reading days and town files, with the error messages; days for only some villagers; the
drafter and the model-reply parser; repair reaching zero on 60 seeds and on a second town; that repaired days make
sense on 200 seeds (no walking to where you are, no stop under 15 minutes, no pointless round trips, lunches kept);
unfixable problems; the command line and the server; that the studio's map route matches the
walking time (run through Node, skipped without it); and that the fast interval checker finds exactly the same
problems as the original minute-by-minute checker (kept in `tests/reference_checker.py`).

## Layout

```
npcsched/model.py      town, routes and walking time, reading and checking days, paint()
npcsched/checker.py    the five rules, on time intervals
npcsched/repair.py     one fix per problem kind, the tidy-up, the step loop and its log
npcsched/drafter.py    the seeded quick drafter and the optional Ollama drafter
npcsched/export.py     run.json for the page and the self-contained studio.html
npcsched/server.py     the local server: new drafts and imported days
npcsched/studio/       the page: timeline, repair log, problems, map
blender/village.py     the 3D village and its time-lapse shots
bench/checker_speed.py the old and new checker in the same repair loop
```

How it was made faster and smaller is in [OPTIMIZATION.md](OPTIMIZATION.md); the independent review rounds are in
[REVIEW.md](REVIEW.md).

## License

MIT
