"""Render a town living its repaired day (from run.json), in Blender. The bundled example is Millbrook.

Builds the town procedurally from npcsched/world.json, places every villager where the repaired schedule puts
them at each moment (walking the same streets as the studio's map), and lights it by the time of day.

    pip install bpy                     # or run inside Blender:  blender -b -P blender/village.py -- <args>
    python -m npcsched demo --seed 5     # writes out/run.json
    python blender/village.py --run out/run.json --out renders --still 08:40
    python blender/village.py --run out/run.json --out renders --shot morning --shot evening

Each shot is a time-lapse with a slow camera move that ends on a held frame. Frames are PNGs in
<out>/<shot>/0001.png ...; turn them into a video with ffmpeg (see README).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from npcsched.model import World  # noqa: E402  (the same town, routes and walking times as the studio)

DAY = 1440
PEOPLE_COLORS = ["#ff6b57", "#f2c14e", "#2ec4a6", "#3ad0e0", "#ff4f79", "#d8557a", "#8cc265", "#ff7a59",
                 "#e8b04b", "#c6d3f5", "#f4a6a0", "#a8f0b8"]

# ---------------------------------------------------------------- helpers


def hex_rgb(h, a=1.0):
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return (*lin, a)


def to3d(x, y, z=0.0):
    """World grid (x right, y down the map) -> Blender (x right, y up)."""
    return Vector((x, -y, z))


MATS = {}


def use_nodes(datablock):
    """Blender 5 always uses nodes for materials and worlds; older versions need the switch turned on."""
    if bpy.app.version < (5, 0, 0):
        datablock.use_nodes = True


def world_coords(nt):
    """Texture coordinates in world units, so a noise looks the same size on a small step and on the ground."""
    tc = nt.nodes.get("world_coords")
    if tc is None:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.name = "world_coords"
    return tc.outputs["Object"] if tc.outputs.get("Object") is not None else tc.outputs[3]


def material(name, color=None, rough=0.7, noise=0.15, scale=6.0, bump=0.15, metal=0.0, emit=None):
    """Principled material with a little colour and bump variation so surfaces don't look flat."""
    key = name
    if key in MATS:
        return MATS[key]
    m = bpy.data.materials.new(name)
    use_nodes(m)
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    base = hex_rgb(color) if isinstance(color, str) else color
    if noise:
        tex = nt.nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = scale
        nt.links.new(world_coords(nt), tex.inputs["Vector"])   # per metre, not per object
        tex.inputs["Detail"].default_value = 6
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        dark = [c * (1 - noise) for c in base[:3]] + [1]
        light = [min(1, c * (1 + noise)) for c in base[:3]] + [1]
        ramp.color_ramp.elements[0].color = dark
        ramp.color_ramp.elements[1].color = light
        nt.links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        if bump:
            b = nt.nodes.new("ShaderNodeBump")
            b.inputs["Strength"].default_value = bump
            nt.links.new(tex.outputs["Fac"], b.inputs["Height"])
            nt.links.new(b.outputs["Normal"], bsdf.inputs["Normal"])
    else:
        bsdf.inputs["Base Color"].default_value = base
    if emit:
        bsdf.inputs["Emission Color"].default_value = hex_rgb(emit)
        bsdf.inputs["Emission Strength"].default_value = 0.0
    MATS[key] = m
    return m


def link(obj, coll=None):
    (coll or bpy.context.scene.collection).objects.link(obj)
    return obj


def mesh_obj(name, verts, faces, mat, coll=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.data.materials.append(mat)
    link(ob, coll)
    return ob


def box(name, size, loc, mat, bevel=0.03, coll=None):
    sx, sy, sz = (s / 2 for s in size)
    v = [(-sx, -sy, -sz), (sx, -sy, -sz), (sx, sy, -sz), (-sx, sy, -sz),
         (-sx, -sy, sz), (sx, -sy, sz), (sx, sy, sz), (-sx, sy, sz)]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    ob = mesh_obj(name, v, f, mat, coll)
    ob.location = loc
    if bevel:
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.limit_method = "ANGLE"
    return ob


def cylinder(name, r, h, loc, mat, verts=16, r_top=None, coll=None):
    r_top = r if r_top is None else r_top
    v, f = [], []
    for i in range(verts):
        a = 2 * math.pi * i / verts
        v.append((r * math.cos(a), r * math.sin(a), 0))
        v.append((r_top * math.cos(a), r_top * math.sin(a), h))
    for i in range(verts):
        j = (i + 1) % verts
        f.append((2 * i, 2 * j, 2 * j + 1, 2 * i + 1))
    f.append(tuple(2 * i for i in reversed(range(verts))))
    f.append(tuple(2 * i + 1 for i in range(verts)))
    ob = mesh_obj(name, v, f, mat, coll)
    ob.location = loc
    for p in ob.data.polygons:
        p.use_smooth = len(p.vertices) == 4
    return ob


def water_material():
    """Rippled water with a slowly varying tint, shared by the river and any stream."""
    if "water" in MATS:
        return MATS["water"]
    water = bpy.data.materials.new("water")
    use_nodes(water)
    wn = water.node_tree
    wb = wn.nodes["Principled BSDF"]
    wb.inputs["Roughness"].default_value = 0.06
    wb.inputs["IOR"].default_value = 1.33
    waves = wn.nodes.new("ShaderNodeTexWave")          # long ripples across the current
    waves.inputs["Scale"].default_value = 0.35        # ripples ~3 m apart
    waves.inputs["Distortion"].default_value = 6
    waves.inputs["Detail"].default_value = 4
    tint = wn.nodes.new("ShaderNodeTexNoise")
    tint.inputs["Scale"].default_value = 0.08
    for node in (waves, tint):
        wn.links.new(world_coords(wn), node.inputs["Vector"])
    ramp = wn.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = hex_rgb("#143a55")
    ramp.color_ramp.elements[1].color = hex_rgb("#2c6a7c")
    wn.links.new(tint.outputs["Fac"], ramp.inputs["Fac"])
    wn.links.new(ramp.outputs["Color"], wb.inputs["Base Color"])
    wbump = wn.nodes.new("ShaderNodeBump")
    wbump.inputs["Strength"].default_value = 0.25
    wn.links.new(waves.outputs["Fac"], wbump.inputs["Height"])
    wn.links.new(wbump.outputs["Normal"], wb.inputs["Normal"])
    MATS["water"] = water
    return water


def ring(name, r_out, r_in, width, loc, mat, verts=32, coll=None):
    """An open ring (a wheel rim): outer and inner walls and two flat sides, with a hole you can see through.
    Its axis is the x axis."""
    v, f = [], []
    for i in range(verts):
        a = 2 * math.pi * i / verts
        ca, sa = math.cos(a), math.sin(a)
        for x in (-width / 2, width / 2):
            v.append((x, r_out * ca, r_out * sa))
            v.append((x, r_in * ca, r_in * sa))
    for i in range(verts):
        j = (i + 1) % verts
        o0, i0, o1, i1 = 4 * i, 4 * i + 1, 4 * i + 2, 4 * i + 3          # outer/inner at -x, outer/inner at +x
        p0, q0, p1, q1 = 4 * j, 4 * j + 1, 4 * j + 2, 4 * j + 3
        f += [(o0, p0, p1, o1), (i0, i1, q1, q0), (o0, i0, q0, p0), (o1, p1, q1, i1)]
    ob = mesh_obj(name, v, f, mat, coll)
    ob.location = loc
    return ob


def blob(name, radius, loc, mat, seed, coll=None, squash=1.0):
    """A lumpy, smooth canopy or bush: subdivided icosphere pushed around by noise."""
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=radius, location=loc)
    ob = bpy.context.active_object
    ob.name = name
    ob.scale.z = squash
    ob.data.materials.append(mat)
    for p in ob.data.polygons:
        p.use_smooth = True
    tex = bpy.data.textures.new(f"{name}_n", "CLOUDS")
    tex.noise_scale = radius * 0.55
    tex.noise_depth = 2
    d = ob.modifiers.new("lumps", "DISPLACE")
    d.texture = tex
    d.strength = radius * 0.35
    d.mid_level = 0.5
    d.texture_coords = "GLOBAL"
    ob.location = Vector(loc) + Vector((seed % 7 * 0.01, 0, 0))
    if coll:
        for c in ob.users_collection:
            c.objects.unlink(ob)
        coll.objects.link(ob)
    return ob


def gable_roof(name, w, d, h, loc, mat, overhang=0.25, thick=0.12, coll=None, along_x=True):
    """A pitched roof with overhang and real thickness."""
    w2, d2 = w / 2 + overhang, d / 2 + overhang
    if along_x:      # ridge runs along x
        v = [(-w2, -d2, 0), (w2, -d2, 0), (w2, 0, h), (-w2, 0, h), (w2, d2, 0), (-w2, d2, 0)]
        f = [(0, 1, 2, 3), (3, 2, 4, 5)]
    else:
        v = [(-d2, -w2, 0), (-d2, w2, 0), (0, w2, h), (0, -w2, h), (d2, w2, 0), (d2, -w2, 0)]
        f = [(0, 3, 2, 1), (3, 5, 4, 2)]
    ob = mesh_obj(name, v, f, mat, coll)
    ob.location = loc
    s = ob.modifiers.new("thick", "SOLIDIFY")
    s.thickness = thick
    b = ob.modifiers.new("bevel", "BEVEL")
    b.width = 0.02
    b.segments = 2
    return ob


# ---------------------------------------------------------------- the town


class Town:
    """Builds every place in the town file. A place's `style` picks its look; anything else is a plain building."""

    def __init__(self, world):
        self.world = world                    # npcsched.model.World
        self.sy = world.street_y
        self.window_mats = []
        self.lamp_mats = []
        self.forge_mat = None
        self.coll = bpy.data.collections.new("Town")
        bpy.context.scene.collection.children.link(self.coll)
        self.rng = random.Random(7)
        self.footprints = []          # (xmin, xmax, ymin, ymax) in map coords, to keep trees off things
        self.spots = {}               # place -> list of (x, y, facing) where people stand or sit outside
        xs = [l["x"] for l in world.locations.values()]
        self.river_x = max(xs) + 3.5 if any(l.get("style") == "pier" for l in world.locations.values()) else None

    # ---- ground, water, streets
    def ground(self):
        grass = bpy.data.materials.new("grass")
        use_nodes(grass)
        nt = grass.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        bsdf.inputs["Roughness"].default_value = 0.95
        big = nt.nodes.new("ShaderNodeTexNoise")       # big patches of lighter and darker meadow
        big.inputs["Scale"].default_value = 0.05          # meadow patches ~20 m across
        big.inputs["Detail"].default_value = 3
        fine = nt.nodes.new("ShaderNodeTexNoise")      # small clumps
        fine.inputs["Scale"].default_value = 0.7          # clumps ~1.5 m
        fine.inputs["Detail"].default_value = 8
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = hex_rgb("#3a5f26")
        ramp.color_ramp.elements[1].color = hex_rgb("#a3ad58")
        mid = ramp.color_ramp.elements.new(0.5)
        mid.color = hex_rgb("#63883c")
        mix = nt.nodes.new("ShaderNodeMath")
        mix.operation = "MULTIPLY_ADD"
        mix.inputs[1].default_value = 0.6
        for node in (big, fine):
            nt.links.new(world_coords(nt), node.inputs["Vector"])
        nt.links.new(fine.outputs["Fac"], mix.inputs[0])
        nt.links.new(big.outputs["Fac"], mix.inputs[2])
        nt.links.new(mix.outputs["Value"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.45
        clumps = nt.nodes.new("ShaderNodeTexVoronoi")     # tufts: small cells in the bump
        clumps.inputs["Scale"].default_value = 4          # tufts ~25 cm
        nt.links.new(world_coords(nt), clumps.inputs["Vector"])
        both = nt.nodes.new("ShaderNodeMath")
        both.operation = "ADD"
        nt.links.new(fine.outputs["Fac"], both.inputs[0])
        nt.links.new(clumps.outputs["Distance"], both.inputs[1])
        nt.links.new(both.outputs["Value"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        MATS["grass"] = grass
        east = self.river_x if self.river_x else 160
        box("ground", (east + 150, 300, 1), ((east - 150) / 2, -21, -0.5), grass, bevel=0, coll=self.coll)
        if self.river_x:
            rx = self.river_x
            water = water_material()
            sand = material("sand", "#b9a77a", rough=0.95, noise=0.3, scale=6, bump=0.4)
            box("shore", (1.4, 300, 0.1), (rx - 0.3, -21, 0.0), sand, bevel=0.04, coll=self.coll)
            bed = material("riverbed", "#3b3a2c", rough=1.0, noise=0.3, scale=3)
            box("riverbed", (40, 300, 0.4), (rx + 20, -21, -1.0), bed, bevel=0, coll=self.coll)
            box("river", (40, 300, 0.1), (rx + 20, -21, -0.25), water, bevel=0, coll=self.coll)
            bank = material("bank", "#7c6c4c", rough=0.95, noise=0.35, scale=5, bump=0.5)
            b = box("bank", (0.9, 300, 0.9), (rx + 0.2, -21, -0.42), bank, bevel=0.3, coll=self.coll)
            b.rotation_euler.y = math.radians(-25)
            box("far_bank", (120, 300, 1), (rx + 40 + 60, -21, -0.5), grass, bevel=0, coll=self.coll)
        stone = material("street", "#9d9a8f", rough=0.85, noise=0.18, scale=9, bump=0.25)
        xs = [l["x"] for l in self.world.locations.values()]
        x0, x1 = min(xs) - 1, max(xs) + 1
        box("main_street", (x1 - x0, 1.6, 0.08), to3d((x0 + x1) / 2, self.sy, 0.04), stone, coll=self.coll)
        for pid, l in self.world.locations.items():
            if l.get("style") in ("square",):
                continue
            y0, y1 = sorted((l["y"], self.sy))
            if y1 - y0 > 0.8:
                box(f"path_{pid}", (1.0, y1 - y0, 0.06), to3d(l["x"], (y0 + y1) / 2, 0.03), stone, coll=self.coll)

    def square(self, pid, l):
        cylinder("plaza", 3.0, 0.1, to3d(l["x"], l["y"], 0), material("plaza", "#b7b0a0", rough=0.8, noise=0.2, scale=5),
                 verts=48, coll=self.coll)
        at = to3d(l["x"] + 0.8, l["y"] + 0.9, 0.1)
        rock = material("well_stone", "#8d8a84", rough=0.9, noise=0.3, scale=8, bump=0.4)
        wood = material("wood", "#6b4a30", rough=0.8, noise=0.3, scale=14, bump=0.2)
        cylinder("well", 0.55, 0.55, at, rock, verts=24, coll=self.coll)
        cylinder("well_water", 0.42, 0.5, at + Vector((0, 0, 0.06)), water_material(), verts=24, coll=self.coll)
        for sx in (-0.5, 0.5):
            box("well_post", (0.08, 0.08, 1.1), at + Vector((sx, 0, 1.0)), wood, coll=self.coll)
        gable_roof("well_roof", 1.1, 0.9, 0.35, at + Vector((0, 0, 1.5)), material("roof_well", "#7b3b35", rough=0.7, noise=0.2, scale=10),
                   overhang=0.1, coll=self.coll, along_x=False)
        self.spots[pid] = [(l["x"] + 2.0 * math.cos(a), l["y"] + 2.0 * math.sin(a), math.atan2(-math.cos(a), -math.sin(a)))
                           for a in [k * 2 * math.pi / 10 + 0.3 for k in range(10)]]

    # ---- buildings
    def building(self, pid, loc, w, d, h, roof_color, wall_color="#d9cdb4", floors=1, awning=None, chimney=True,
                 tower=False):
        x, y = loc["x"], loc["y"]
        south = y > self.sy            # building sits on the far side of its door from the street
        cy = y + (d / 2 + 0.5) * (1 if south else -1)
        c = to3d(x, cy)
        self.footprints.append((x - w / 2 - 0.6, x + w / 2 + 0.6, cy - d / 2 - 0.8, cy + d / 2 + 0.8))
        wall = material(f"wall_{wall_color}", wall_color, rough=0.85, noise=0.12, scale=7, bump=0.2)
        trim = material("trim", "#5a4632", rough=0.75, noise=0.25, scale=12)
        roof = material(f"roof_{roof_color}", roof_color, rough=0.65, noise=0.25, scale=9, bump=0.35)
        box(f"{pid}_base", (w + 0.2, d + 0.2, 0.3), c + Vector((0, 0, 0.15)),
            material("foundation", "#77736b", rough=0.9, noise=0.3, scale=10, bump=0.4), coll=self.coll)
        box(f"{pid}_walls", (w, d, h), c + Vector((0, 0, h / 2 + 0.25)), wall, coll=self.coll)
        for sx in (-1, 1):                    # corner posts and a floor band: the timber-frame look
            for sy in (-1, 1):
                box(f"{pid}_post", (0.16, 0.16, h), c + Vector((sx * w / 2, sy * d / 2, h / 2 + 0.25)), trim, coll=self.coll)
        if floors > 1:
            box(f"{pid}_band", (w + 0.1, d + 0.1, 0.12), c + Vector((0, 0, h / 2 + 0.25)), trim, coll=self.coll)
        rh = min(w, d) * 0.45
        gable_roof(f"{pid}_roof", w, d, rh, c + Vector((0, 0, h + 0.25)), roof, coll=self.coll, along_x=w >= d)
        g = material(f"wall_{wall_color}")
        if w >= d:
            for sx in (-1, 1):
                v = [(sx * w / 2, -d / 2, 0), (sx * w / 2, d / 2, 0), (sx * w / 2, 0, rh)]
                mesh_obj(f"{pid}_gable", v, [(0, 1, 2) if sx > 0 else (2, 1, 0)], g, self.coll).location = c + Vector((0, 0, h + 0.25))
        else:
            for sy in (-1, 1):
                v = [(-w / 2, sy * d / 2, 0), (w / 2, sy * d / 2, 0), (0, sy * d / 2, rh)]
                mesh_obj(f"{pid}_gable", v, [(0, 1, 2) if sy < 0 else (2, 1, 0)], g, self.coll).location = c + Vector((0, 0, h + 0.25))
        if chimney:
            box(f"{pid}_chimney", (0.45, 0.45, rh + 0.9), c + Vector((w * 0.28, d * 0.12, h + 0.25 + rh * 0.55)),
                material("brick", "#7a4b3a", rough=0.9, noise=0.3, scale=18, bump=0.5), coll=self.coll)
        front = c.y - d / 2 if not south else c.y + d / 2
        win = material(f"window_{pid}", "#2a2f3a", rough=0.15, noise=0, emit="#ffc874")
        self.window_mats.append(win)
        n = max(2, int(w // 1.3))
        back = c.y + d / 2 if not south else c.y - d / 2
        out_f = -1 if not south else 1
        for fl in range(floors):
            zc = 0.25 + h / floors * (fl + 0.55)
            for i in range(n):
                xi = -w / 2 + w * (i + 0.5) / n
                for wall_y, sgn, is_front in ((front, out_f, True), (back, -out_f, False)):
                    if is_front and fl == 0 and abs(xi) < 0.45:
                        continue
                    pos = Vector((c.x + xi, wall_y + sgn * 0.03, zc))
                    box(f"{pid}_winframe", (0.62, 0.06, 0.72), pos, trim, bevel=0.01, coll=self.coll)
                    box(f"{pid}_win", (0.48, 0.08, 0.58), pos + Vector((0, sgn * 0.01, 0)), win, bevel=0, coll=self.coll)
            for sx in (-1, 1):
                pos = Vector((c.x + sx * (w / 2 + 0.03), c.y, zc))
                box(f"{pid}_winframe", (0.06, 0.62, 0.72), pos, trim, bevel=0.01, coll=self.coll)
                box(f"{pid}_win", (0.08, 0.48, 0.58), pos + Vector((sx * 0.01, 0, 0)), win, bevel=0, coll=self.coll)
        door = material("door", "#4a3020", rough=0.7, noise=0.3, scale=20, bump=0.3)
        box(f"{pid}_door", (0.7, 0.1, 1.25), Vector((c.x, front + (-0.04 if not south else 0.04), 0.88)), door, coll=self.coll)
        box(f"{pid}_step", (1.0, 0.45, 0.14), Vector((c.x, front + (-0.25 if not south else 0.25), 0.07)),
            material("foundation"), coll=self.coll)
        if awning:
            aw = material(f"awning_{pid}", awning, rough=0.8, noise=0.15, scale=20)
            a = box(f"{pid}_awning", (w * 0.8, 0.9, 0.08), Vector((c.x, front + (-0.45 if not south else 0.45), 1.95)), aw,
                    coll=self.coll)
            a.rotation_euler.x = math.radians(-14 if not south else 14)
        if tower:
            box(f"{pid}_tower", (1.4, 1.4, h + 2.4), c + Vector((-w / 2 + 0.7, 0, (h + 2.4) / 2 + 0.25)), wall, coll=self.coll)
            spire = cylinder(f"{pid}_spire", 1.05, 2.2, c + Vector((-w / 2 + 0.7, 0, h + 2.65)), roof, verts=4,
                             r_top=0.02, coll=self.coll)
            spire.rotation_euler.z = math.radians(45)
            bell = material(f"window_{pid}_bell", "#2a2f3a", rough=0.15, noise=0, emit="#ffc874")
            self.window_mats.append(bell)
            box(f"{pid}_belfry", (0.5, 1.45, 0.7), c + Vector((-w / 2 + 0.7, 0, h + 1.7)), bell, bevel=0, coll=self.coll)
        # front garden bushes
        bush = material("bush", "#3f6e33", rough=0.85, noise=0.3, scale=4, bump=0.6)
        for sx in (-1, 1):
            bx = x + sx * (w / 2 - 0.3)
            by = y + (0.45 if not south else -0.45)
            blob(f"{pid}_bush", 0.38, to3d(bx, by, 0.25), bush, hash(pid) % 97 + sx, self.coll, squash=0.75)
        return c

    def place_all(self):
        homes = 0
        walls = ["#e2d6bd", "#d6c3a3", "#e8dcc8", "#cdbb9a", "#dfd0b0"]
        roofs = ["#7b3b35", "#4a5568", "#8a5a3c", "#5b4b63", "#6e3f2f"]
        for pid, l in self.world.locations.items():
            style = l.get("style") or ("house" if l["kind"] == "home" else "square" if l["kind"] == "public"
                                       else "tavern" if l.get("evening") else "shop")
            col = l.get("color")
            if style == "house":
                self.building(pid, l, 3.0, 2.6, 2.0, roofs[homes % 5], walls[homes % 5])
                homes += 1
            elif style == "forge":
                self.building(pid, l, 3.4, 2.6, 2.1, "#3d3d44", "#b9ae9c", awning=col)
                self.forge_yard(pid, l)
            elif style == "bakery":
                self.building(pid, l, 3.2, 2.6, 2.1, "#a2552e", "#efe3c8", awning=col)
                self.stall(pid, l, col or "#e0b35a")
            elif style == "tavern":
                self.building(pid, l, 4.6, 3.0, 3.6, "#5a3270", "#cbb894", floors=2, awning=col)
                self.terrace(pid, l)
            elif style == "mill":
                self.building(pid, l, 3.4, 2.8, 2.8, "#5a4a3a", "#d8cbb0", chimney=False)
                self.water_wheel(pid, l)
            elif style == "chapel":
                self.building(pid, l, 3.6, 2.6, 2.6, "#4a5a6a", "#e9e4da", chimney=False, tower=True)
            elif style == "pier":
                self.pier(pid, l)
            elif style == "farm":
                self.farm(pid, l)
            elif style == "square":
                self.square(pid, l)
            else:                                   # store and anything else: a shop with an awning
                self.building(pid, l, 3.4, 2.6, 2.2, "#2f5d7c", "#e2dccd", awning=col or "#4f9cc9")

    def _front(self, l, depth):
        """A point `depth` units from the door towards the street."""
        return l["y"] + (depth if l["y"] < self.sy else -depth)

    def forge_yard(self, pid, l):
        iron = material("iron", "#2e2f33", rough=0.35, noise=0.1, scale=30, metal=0.9)
        wood = material("wood", "#6b4a30")
        ax, ay = l["x"] + 1.5, self._front(l, 1.3)
        cylinder("anvil_stump", 0.28, 0.45, to3d(ax, ay, 0), wood, verts=14, coll=self.coll)
        box("anvil", (0.6, 0.25, 0.22), to3d(ax, ay, 0.56), iron, bevel=0.04, coll=self.coll)
        horn = cylinder("anvil_horn", 0.1, 0.3, to3d(ax + 0.3, ay, 0.56), iron, verts=10, r_top=0.01, coll=self.coll)
        horn.rotation_euler.y = math.radians(90)
        fire = material("forge_fire", "#ff7a2a", rough=0.4, noise=0, emit="#ff6a1a")
        self.forge_mat = fire
        south = l["y"] > self.sy
        box("forge_glow", (0.6, 0.1, 0.4), to3d(l["x"] + 1.05, l["y"] + (0.04 if south else -0.04), 0.55), fire, bevel=0,
            coll=self.coll)
        self.spots[pid] = [(ax - 0.75, ay, math.pi / 2), (ax, ay + (0.8 if l["y"] < self.sy else -0.8), math.pi)]

    def water_wheel(self, pid, l):
        """A wheel on the mill's west gable (the side the cameras see): rims, spokes and paddles, turning in a
        stream that comes down to the mill, on a stone plinth."""
        wood = material("wheel_wood", "#6a4c30", rough=0.85, noise=0.35, scale=16, bump=0.3)
        stone = material("mill_stone", "#8a857a", rough=0.9, noise=0.35, scale=5, bump=0.6)
        south = l["y"] > self.sy
        cy = l["y"] + (1.4 + 0.5) * (1 if south else -1)          # the building's centre, as in building()
        box(f"{pid}_plinth", (3.8, 3.2, 0.7), to3d(l["x"], cy, 0.35), stone, bevel=0.06, coll=self.coll)
        wx = l["x"] - 1.7 - 0.45
        c = to3d(wx, cy, 1.15)
        for dx in (-0.16, 0.16):                  # open rims, so the spokes and paddles show through
            ring("wheel_rim", 1.12, 0.98, 0.07, c + Vector((dx, 0, 0)), wood, coll=self.coll)
        ring("wheel_hub", 0.2, 0.08, 0.36, c, wood, verts=16, coll=self.coll)
        for k in range(12):
            a = k * math.pi / 6
            paddle = box("wheel_paddle", (0.36, 0.08, 0.32), c + Vector((0, 1.0 * math.cos(a), 1.0 * math.sin(a))), wood,
                         coll=self.coll)
            paddle.rotation_euler.x = a
            if k % 3 == 0:
                spoke = box("wheel_spoke", (0.06, 0.06, 2.0), c, wood, coll=self.coll)
                spoke.rotation_euler.x = a
        axle = cylinder("wheel_axle", 0.09, 0.7, c + Vector((0.0, 0, 0)), material("iron", "#2e2f33"), verts=12, coll=self.coll)
        axle.rotation_euler.y = math.radians(90)
        water = water_material()
        bank = material("stream_bank", "#6f6247", rough=0.95, noise=0.35, scale=6, bump=0.6)
        # the stream comes down from beyond the town, turns the wheel and runs on past the town as a tailrace,
        # under a plank bridge where it crosses the main street; raised earth banks make it read as a channel
        y0, y1 = 21 - 148, 21 + 148                       # the whole ground: both ends are off every camera
        length = y1 - y0
        mid = to3d(wx, (y0 + y1) / 2, 0.006)
        box("stream", (0.9, length, 0.01), mid, water, bevel=0, coll=self.coll)          # water level with the grass
        for side in (-0.6, 0.6):
            for ya, yb in ((y0, self.sy - 1.0), (self.sy + 1.0, y1)):      # banks stop at the street
                box("stream_bank", (0.32, yb - ya, 0.24), to3d(wx + side, (ya + yb) / 2, 0.1), bank, bevel=0.1,
                    coll=self.coll)
        plank = material("pier_wood", "#7a5a3a", rough=0.85, noise=0.35, scale=16, bump=0.3)
        for k in range(5):
            box("bridge_plank", (1.7, 0.36, 0.08), to3d(wx, self.sy - 0.8 + k * 0.4, 0.12), plank, bevel=0.015,
                coll=self.coll)
        self.footprints.append((wx - 1.2, wx + 1.2, y0, y1))

    def stall(self, pid, l, color):
        wood = material("wood", "#6b4a30")
        cloth = material(f"stall_{pid}", color, rough=0.8, noise=0.15, scale=20)
        bread = material("bread", "#c98a4a", rough=0.7, noise=0.3, scale=25, bump=0.4)
        sx, sy = l["x"] + 1.7, self._front(l, 1.5)
        box("stall_table", (1.3, 0.6, 0.08), to3d(sx, sy, 0.8), wood, coll=self.coll)
        for dx in (-0.55, 0.55):
            for dy in (-0.22, 0.22):
                box("stall_leg", (0.07, 0.07, 0.8), to3d(sx + dx, sy + dy, 0.4), wood, coll=self.coll)
            box("stall_pole", (0.06, 0.06, 1.0), to3d(sx + dx, sy + (0.25 if l["y"] < self.sy else -0.25), 1.3), wood, coll=self.coll)
        box("stall_roof", (1.5, 0.8, 0.06), to3d(sx, sy, 1.8), cloth, coll=self.coll)
        for i in range(4):
            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.11, location=to3d(sx - 0.45 + i * 0.3, sy, 0.92), segments=12, ring_count=8)
            ob = bpy.context.active_object
            ob.scale = (1.4, 0.9, 0.7)
            ob.data.materials.append(bread)
            for c in ob.users_collection:
                c.objects.unlink(ob)
            self.coll.objects.link(ob)
        back = -0.7 if l["y"] < self.sy else 0.7          # the baker stands behind the stall, facing the street
        self.spots[pid] = [(sx, sy + back, 0.0 if l["y"] < self.sy else math.pi)]

    def terrace(self, pid, l):
        wood = material("wood", "#6b4a30")
        bench = material("bench", "#5b3d26", rough=0.8, noise=0.3, scale=18, bump=0.2)
        per_table = []
        for k, dx in enumerate((-1.9, 1.9)):
            tx, ty = l["x"] + dx, self._front(l, 1.6)
            cylinder("terrace_table", 0.55, 0.06, to3d(tx, ty, 0.72), wood, verts=24, coll=self.coll)
            cylinder("terrace_leg", 0.06, 0.72, to3d(tx, ty, 0), wood, verts=8, coll=self.coll)
            seats = []
            for side in (-1, 1):
                box("bench", (1.6, 0.3, 0.08), to3d(tx, ty + side * 0.72, 0.42), bench, coll=self.coll)
                for bx in (-0.65, 0.65):
                    box("bench_leg", (0.06, 0.25, 0.42), to3d(tx + bx, ty + side * 0.72, 0.21), bench, coll=self.coll)
                for sx in (-0.45, 0.45):                      # 0.9 apart, both within the table's reach
                    x, y = tx + sx, ty + side * 0.72
                    seats.append((x, y, math.atan2(tx - x, ty - y)))   # turned towards the table's centre
            per_table.append([seats[0], seats[2], seats[1], seats[3]])   # fill facing pairs first
            mug = material("mug", "#c9a14a", rough=0.4, noise=0.1, scale=20, metal=0.3)
            for mx in (-0.18, 0.2):
                cylinder("mug", 0.05, 0.11, to3d(tx + mx, ty, 0.78), mug, verts=10, coll=self.coll)
        self.spots[pid] = [seat for pair in zip(*per_table) for seat in pair]   # then alternate between tables

    def pier(self, pid, l):
        wood = material("pier_wood", "#7a5a3a", rough=0.85, noise=0.35, scale=16, bump=0.3)
        x0 = l["x"] - 1.0
        x1 = (self.river_x or l["x"] + 4) + 3.5
        n = int((x1 - x0) / 0.5)
        for i in range(n):
            box("plank", (0.46, 1.8, 0.09), to3d(x0 + i * 0.5, l["y"], 0.32), wood, bevel=0.015, coll=self.coll)
        for x in [x0 + 1.0 + k * 2.5 for k in range(int((x1 - x0) / 2.5) + 1)]:
            for dy in (-0.85, 0.85):
                cylinder("pier_post", 0.09, 1.4, to3d(x, l["y"] + dy, -0.9), wood, verts=10, coll=self.coll)
        boat = material("boat", "#a0472f", rough=0.6, noise=0.15, scale=8)
        if self.river_x:
            b = cylinder("boat", 0.55, 0.35, to3d(self.river_x + 2.0, l["y"] + 1.9, -0.32), boat, verts=20, r_top=0.65,
                         coll=self.coll)
            b.scale = (2.2, 0.85, 1)
        self.footprints.append((x0 - 0.5, x1 + 1, l["y"] - 2, l["y"] + 3))
        self.spots[pid] = [(x1 - 0.6 - k * 1.1, l["y"] + (0.5 if k % 2 else -0.5), math.pi / 2) for k in range(4)]

    def farm(self, pid, l):
        soil = material("soil", "#5a4130", rough=0.95, noise=0.3, scale=10, bump=0.5)
        crop = material("crop", "#7fa443", rough=0.85, noise=0.35, scale=5, bump=0.4)
        south = l["y"] > self.sy
        sgn = 1 if south else -1
        x0, x1, y0 = l["x"] - 6, l["x"] + 6, l["y"] + 0.8 * sgn
        box("field", (x1 - x0, 7.5, 0.12), to3d((x0 + x1) / 2, y0 + 3.75 * sgn, 0.02), soil, bevel=0.05, coll=self.coll)
        for i in range(9):
            box("crop_row", (x1 - x0 - 1.0, 0.36, 0.3), to3d((x0 + x1) / 2, y0 + (0.6 + i * 0.75) * sgn, 0.2), crop,
                bevel=0.12, coll=self.coll)
        wood = material("fence", "#8b6b48", rough=0.85, noise=0.3, scale=16)
        for i in range(13):
            box("fence_post", (0.1, 0.1, 0.8), to3d(x0 + i * (x1 - x0) / 12, y0 - 0.1 * sgn, 0.4), wood, coll=self.coll)
        for z in (0.35, 0.62):
            box("fence_rail", (x1 - x0, 0.06, 0.06), to3d((x0 + x1) / 2, y0 - 0.1 * sgn, z), wood, coll=self.coll)
        hay = material("hay", "#cfae62", rough=0.95, noise=0.35, scale=20, bump=0.5)
        for dx in (-7.2, 7.4):
            h = cylinder("haybale", 0.55, 0.9, to3d(l["x"] + dx, y0 + 1.5 * sgn, 0.55), hay, verts=20, coll=self.coll)
            h.rotation_euler.x = math.radians(90)
        self.footprints.append((x0 - 1.5, x1 + 1.5, min(y0, y0 + 8 * sgn) - 1, max(y0, y0 + 8 * sgn) + 1))
        self.spots[pid] = [(l["x"] - 4 + k * 2.6, y0 + (1.35 + (k % 2) * 1.5) * sgn, 0.0) for k in range(6)]

    def lamps(self):
        post = material("lamp_post", "#2b2b30", rough=0.4, noise=0, metal=0.8)
        xs = [l["x"] for l in self.world.locations.values()]
        for x in range(int(min(xs)) + 2, int(max(xs)), 6):
            at = to3d(x + 0.5, self.sy - 1.1)
            cylinder("lamp_post", 0.05, 1.9, at, post, verts=10, coll=self.coll)
            bulb = material(f"lamp_{x}", "#fff1d0", rough=0.3, noise=0, emit="#ffd58a")
            self.lamp_mats.append(bulb)
            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.14, location=at + Vector((0, 0, 2.0)))
            s = bpy.context.active_object
            s.data.materials.append(bulb)
            for c in s.users_collection:
                c.objects.unlink(s)
            self.coll.objects.link(s)
            light = bpy.data.lights.new(f"lamp_light_{x}", "POINT")
            light.energy = 0
            light.color = (1.0, 0.78, 0.5)
            light.shadow_soft_size = 0.2
            lo = bpy.data.objects.new(f"lamp_light_{x}", light)
            lo.location = at + Vector((0, 0, 1.8))
            self.coll.objects.link(lo)
            self.lamp_mats.append(lo)

    def blocked(self, x, y, pad=1.0):
        if abs(y - self.sy) < 1.8 + pad:
            return True
        if self.river_x and x > self.river_x - 1.5:
            return True
        for l in self.world.locations.values():
            if abs(x - l["x"]) < 1.2 + pad and min(l["y"], self.sy) - pad < y < max(l["y"], self.sy) + pad:
                return True
        for l in self.world.locations.values():
            if l.get("style") == "square" and math.hypot(x - l["x"], y - l["y"]) < 3.6 + pad:
                return True
        return any(a - pad < x < b + pad and c - pad < y < d + pad for a, b, c, d in self.footprints)

    def trees(self, n=None):
        greens = [material(f"leaves{i}", c, rough=0.8, noise=0.3, scale=3, bump=0.6)
                  for i, c in enumerate(("#3f7a35", "#4d8c3a", "#5b9a42", "#356b33"))]
        bark = material("bark", "#5b4030", rough=0.9, noise=0.35, scale=14, bump=0.6)
        rock = material("rock", "#86847c", rough=0.9, noise=0.35, scale=6, bump=0.8)
        xs = [l["x"] for l in self.world.locations.values()]
        ys = [l["y"] for l in self.world.locations.values()]
        area = (max(xs) - min(xs) + 14) * (max(ys) - min(ys) + 22)
        n = n or max(12, min(90, int(area / 30)))           # as many trees as the town has room for
        pine = material("pine", "#2f5a34", rough=0.85, noise=0.3, scale=5, bump=0.5)
        placed = tries = 0
        while placed < n and tries < 5000:
            tries += 1
            x = self.rng.uniform(min(xs) - 12, max(xs) + 2)
            y = self.rng.uniform(min(ys) - 8, max(ys) + 14)
            if self.blocked(x, y):
                continue
            s = self.rng.uniform(0.7, 1.3)
            at = to3d(x, y)
            if self.rng.random() < 0.3:                       # a pine: trunk and three stacked cones
                cylinder("pine_trunk", 0.11 * s, 0.7 * s, at, bark, verts=10, r_top=0.08 * s, coll=self.coll)
                for k, (r, z) in enumerate(((0.95, 0.5), (0.75, 1.2), (0.5, 1.85))):
                    cone = cylinder("pine_tier", r * s, 1.0 * s, at + Vector((0, 0, z * s)), pine, verts=14,
                                    r_top=0.02, coll=self.coll)
                    cone.rotation_euler.z = self.rng.uniform(0, math.pi)
            else:                                             # a broadleaf: one to three lumpy canopies
                h = self.rng.uniform(0.9, 1.4)
                cylinder("trunk", 0.13 * s, 1.1 * s * h, at, bark, verts=10, r_top=0.08 * s, coll=self.coll)
                g = self.rng.choice(greens)
                for k in range(self.rng.randint(1, 3)):
                    off = Vector((self.rng.uniform(-0.45, 0.45) * s, self.rng.uniform(-0.45, 0.45) * s,
                                  (1.45 + 0.4 * k) * s * h))
                    blob("canopy", self.rng.uniform(0.55, 0.9) * s, at + off, g, placed * 3 + k, self.coll,
                         squash=self.rng.uniform(0.75, 1.0))
            self.footprints.append((x - 1.2, x + 1.2, y - 1.2, y + 1.2))
            if placed % 4 == 0:                    # a few rocks and shrubs between the trees
                rx, ry = x + self.rng.uniform(1.4, 2.4), y + self.rng.uniform(-1.5, 1.5)
                if not self.blocked(rx, ry, pad=0.2):
                    blob("rock", 0.3, to3d(rx, ry, 0.05), rock, placed + 3, self.coll, squash=0.55)
            placed += 1


# ---------------------------------------------------------------- people


def point_on(pts, f):
    segs = [abs(pts[i][0] - pts[i - 1][0]) + abs(pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts))]
    total = sum(segs) or 1
    want = f * total
    for i, d in enumerate(segs):
        if want <= d or i == len(segs) - 1:
            g = min(1, want / d) if d else 0
            p0, p1 = pts[i], pts[i + 1]
            return (p0[0] + (p1[0] - p0[0]) * g, p0[1] + (p1[1] - p0[1]) * g), (p1[0] - p0[0], p1[1] - p0[1])
        want -= d
    return pts[-1], (0, 1)


def position(world, blocks, m):
    """(x, y, (dx, dy), walking, place, act) of a villager at minute m (float). Walks follow world.route."""
    mi = min(int(m), DAY - 1)
    i = next(k for k, b in enumerate(blocks) if b["start"] <= mi < b["end"])
    b = blocks[i]
    if b["place"] != "walk":
        l = world.locations[b["place"]]
        return l["x"], l["y"], (0, 1), False, b["place"], b["act"]
    s = e = i
    while s > 0 and blocks[s - 1]["place"] == "walk":
        s -= 1
    while e < len(blocks) - 1 and blocks[e + 1]["place"] == "walk":
        e += 1
    frm = blocks[s - 1]["place"] if s > 0 else blocks[e]["to"]
    to = blocks[e]["to"]
    f = (m - blocks[s]["start"]) / (blocks[e]["end"] - blocks[s]["start"])
    (x, y), d = point_on(world.route(frm, to), max(0.0, min(1.0, f)))
    return x, y, d, True, None, "walk"


class People:
    """Simple but whole figures: legs, body, arms, neck, head with eyes and hair. Arms and legs swing when walking."""

    def __init__(self, world, schedules, town):
        self.world, self.sched, self.town = world, schedules, town
        self.coll = bpy.data.collections.new("People")
        bpy.context.scene.collection.children.link(self.coll)
        self.figs = {}
        skin = material("skin", "#e9c29f", rough=0.6, noise=0.05, scale=30)
        eye = material("eye", "#1b1b22", rough=0.3, noise=0)
        hairs = [material(f"hair{i}", c, rough=0.7, noise=0.2, scale=40) for i, c in
                 enumerate(("#3b2a20", "#6b4a2a", "#a8792f", "#2a2a2e", "#8c8c8c"))]
        trousers = material("trousers", "#3a3f4f", rough=0.8, noise=0.1)
        for i, v in enumerate(world.villagers):
            cloth = material(f"cloth_{v['id']}", PEOPLE_COLORS[i % len(PEOPLE_COLORS)], rough=0.75, noise=0.12, scale=25)
            root = bpy.data.objects.new(f"npc_{v['id']}", None)
            self.coll.objects.link(root)
            parts, limbs = [], {}
            for side in (-1, 1):                    # legs hang from the hip, arms from the shoulder
                hip = bpy.data.objects.new(f"{v['id']}_hip{side}", None)
                self.coll.objects.link(hip)
                hip.parent = root
                hip.location = (side * 0.08, 0, 0.45)
                leg = cylinder(f"{v['id']}_leg", 0.065, 0.45, (0, 0, -0.45), trousers, verts=10, coll=self.coll)
                leg.parent = hip
                shoe = box(f"{v['id']}_shoe", (0.12, 0.2, 0.07), (0, -0.04, -0.45), material("shoe", "#2b211b", rough=0.6, noise=0.1),
                           bevel=0.03, coll=self.coll)
                shoe.parent = hip
                sh = bpy.data.objects.new(f"{v['id']}_shoulder{side}", None)
                self.coll.objects.link(sh)
                sh.parent = root
                sh.location = (side * 0.2, 0, 0.86)
                arm = cylinder(f"{v['id']}_arm", 0.05, 0.4, (0, 0, -0.4), cloth, verts=10, r_top=0.055, coll=self.coll)
                arm.parent = sh
                bpy.ops.mesh.primitive_uv_sphere_add(radius=0.055, location=(0, 0, -0.43), segments=10, ring_count=6)
                hand = bpy.context.active_object
                hand.data.materials.append(skin)
                self._own(hand)
                hand.parent = sh
                parts += [hip, leg, shoe, sh, arm, hand]
                limbs[f"leg{side}"], limbs[f"arm{side}"] = hip, sh
            body = cylinder(f"{v['id']}_body", 0.17, 0.48, (0, 0, 0.42), cloth, verts=16, r_top=0.21, coll=self.coll)
            neck = cylinder(f"{v['id']}_neck", 0.05, 0.08, (0, 0, 0.9), skin, verts=10, coll=self.coll)
            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.14, location=(0, 0, 1.08), segments=24, ring_count=14)
            head = bpy.context.active_object
            head.data.materials.append(skin)
            bpy.ops.mesh.primitive_uv_sphere_add(radius=0.148, location=(0, 0.03, 1.12), segments=24, ring_count=14)
            hair = bpy.context.active_object
            hair.scale = (1.0, 1.0, 0.72)
            hair.data.materials.append(hairs[i % len(hairs)])
            eyes = []
            for side in (-1, 1):
                bpy.ops.mesh.primitive_uv_sphere_add(radius=0.022, location=(side * 0.05, -0.128, 1.1), segments=10, ring_count=6)
                e = bpy.context.active_object
                e.data.materials.append(eye)
                eyes.append(e)
            for ob in (head, hair, *eyes):
                self._own(ob)
            for ob in (body, neck, head, hair, *eyes):
                ob.parent = root
                parts.append(ob)
            for ob in parts:
                if ob.type == "MESH":
                    for p in ob.data.polygons:
                        p.use_smooth = True
            root.scale = (1.3, 1.3, 1.3)
            self.figs[v["id"]] = (root, parts, limbs)

    def _own(self, ob):
        for p in ob.data.polygons:
            p.use_smooth = True
        for c in ob.users_collection:
            c.objects.unlink(ob)
        self.coll.objects.link(ob)

    def place(self, minute):
        used = {}
        for v in self.world.villagers:
            root, parts, limbs = self.figs[v["id"]]
            x, y, (dx, dy), walking, place, act = position(self.world, self.sched[v["id"]], minute)
            visible = True
            sit = False
            if not walking:
                spots = self.town.spots.get(place)
                kind = self.world.kind(place)
                if kind == "home" or not spots:
                    visible = False                 # indoors: at home, in the shop, in the chapel
                else:
                    style = self.world.locations[place].get("style")
                    if style in ("forge", "bakery") and v["work"] != place:
                        visible = False             # customers are inside; the smith and the baker work outside
                    else:
                        n = used.get(place, 0)
                        used[place] = n + 1
                        if n >= len(spots):
                            visible = False         # the terrace is full: the rest are inside
                        else:
                            x, y, face = spots[n]
                            dx, dy = math.sin(face), math.cos(face)
                            sit = style == "tavern"
            for ob in [root, *parts]:
                ob.hide_render = not visible
            if not visible:
                continue
            phase = minute * 3.1 + hash(v["id"]) % 7
            swing = 0.55 * math.sin(phase) if walking else 0.0
            for side in (-1, 1):
                limbs[f"leg{side}"].rotation_euler.x = (math.radians(-85) if sit else swing * side)
                limbs[f"arm{side}"].rotation_euler.x = (math.radians(-35) if sit else -swing * side * 0.8)
            if not walking and not sit and act == "work" and self.world.locations[place].get("style") == "forge":
                limbs["arm1"].rotation_euler.x = math.radians(-60 - 50 * max(0.0, math.sin(minute * 6)))   # hammering
            bob = 0.04 * abs(math.sin(phase)) if walking else 0.0
            z = 0.12 + bob + (-0.12 if sit else 0.0)
            root.location = to3d(x, y, z)
            root.rotation_euler.z = math.atan2(dx, dy)


# ---------------------------------------------------------------- light by the time of day


def lerp(a, b, f):
    return [x + (y - x) * f for x, y in zip(a, b)]


def smooth(e0, e1, x):
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


class Sky:
    def __init__(self, town):
        self.town = town
        sun = bpy.data.lights.new("sun", "SUN")
        sun.angle = math.radians(1.5)
        self.sun = bpy.data.objects.new("sun", sun)
        bpy.context.scene.collection.objects.link(self.sun)
        moon = bpy.data.lights.new("moon", "SUN")
        moon.angle = math.radians(3)
        moon.color = (0.55, 0.65, 1.0)
        self.moon = bpy.data.objects.new("moon", moon)
        self.moon.rotation_euler = (math.radians(50), 0, math.radians(-30))
        bpy.context.scene.collection.objects.link(self.moon)
        w = bpy.data.worlds.new("sky")
        use_nodes(w)
        bpy.context.scene.world = w
        self.bg = w.node_tree.nodes["Background"]

    def set(self, minute):
        h = minute / 60
        # sun up 06:30, down 19:30; elevation follows a sine through the day
        day = max(0.0, math.sin(math.pi * (h - 6.5) / 13))
        elev = math.radians(5 + 50 * day)
        az = math.radians(-120 + 240 * (h - 6.5) / 13)
        self.sun.rotation_euler = (math.pi / 2 - elev, 0, az)
        low = 1 - smooth(0.0, 0.45, day)
        self.sun.data.color = lerp((1.0, 0.98, 0.94), (1.0, 0.62, 0.35), low)
        self.sun.data.energy = 4.2 * smooth(0.0, 0.25, day)
        darkness = max(smooth(18.6, 20.4, h), 1 - smooth(5.8, 7.2, h))
        self.moon.data.energy = 0.35 * darkness
        sky_day, sky_dusk, sky_night = (0.42, 0.6, 0.85), (0.75, 0.48, 0.38), (0.012, 0.018, 0.045)
        dusk = smooth(17.6, 19.0, h) * (1 - smooth(19.0, 20.4, h)) + (1 - smooth(6.0, 7.2, h)) * smooth(5.0, 6.0, h)
        col = lerp(sky_day, sky_dusk, dusk)
        col = lerp(col, sky_night, darkness)
        self.bg.inputs["Color"].default_value = (*col, 1)
        self.bg.inputs["Strength"].default_value = 1.0 - 0.75 * darkness
        glow = max(smooth(17.8, 19.4, h), 1 - smooth(6.0, 7.0, h))
        for m in self.town.window_mats:
            m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 7.0 * glow
        for m in self.town.lamp_mats:
            if isinstance(m, bpy.types.Object):
                m.data.energy = 60 * glow
            else:
                m.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 18 * glow
        if self.town.forge_mat is not None:
            on = 1.0 if 9 * 60 <= minute < 17 * 60 + 30 else 0.0
            self.town.forge_mat.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = 5 * on


# ---------------------------------------------------------------- shots

SHOT_NAMES = ("morning", "evening")


def shots(world):
    """Cameras worked out from the town itself, so any town file is framed.
    Each shot: (start minute, end minute, (camera from, target from), (camera to, target to), lens mm)."""
    xs = [l["x"] for l in world.locations.values()]
    ys = [l["y"] for l in world.locations.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    size = max(max(xs) - min(xs), max(ys) - min(ys), 12)
    wide = ((cx - 0.58 * size, cy + 0.95 * size, 0.62 * size), (cx, cy + 0.12 * size, 0))   # whole town in frame
    near = ((cx - 0.35 * size, cy + 0.5 * size, 0.36 * size), (cx - 0.05 * size, cy + 0.6, 0))
    # the evening shot looks at the evening place (the tavern), from across the street
    evening = [p for p in world.places_with("evening") if world.kind(p) != "public"] or [world.meeting]
    l = world.locations[evening[0]]
    side = -1 if l["y"] > world.street_y else 1          # the camera goes on the street side of the door
    px, py = l["x"], l["y"]
    front = py + 1.2 * side
    eve = (((px + 12, py + 14 * side, 11), (px + 0.5, front, 0.5)), ((px + 4.5, py + 9 * side, 5.5), (px, front, 0.8)))
    return {
        "wide": (None, None, wide, wide, 30),
        "morning": (7 * 60 + 20, 9 * 60 + 40, wide, near, 32),
        "evening": (18 * 60 + 45, 22 * 60 + 30, eve[0], eve[1], 30),
    }


def ease(f):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, f)))


def look(cam, pos, target):
    cam.location = to3d(*pos[:2], pos[2])
    d = to3d(*target[:2], target[2]) - cam.location
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def setup_render(out, res, samples):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.03
    sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 4
    sc.cycles.diffuse_bounces = 2
    sc.cycles.glossy_bounces = 2
    sc.cycles.transparent_max_bounces = 2
    sc.render.use_persistent_data = True
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"


def build(world, schedules):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    MATS.clear()
    town = Town(world)
    town.ground()
    town.place_all()
    town.lamps()
    town.trees()
    people = People(world, schedules, town)
    sky = Sky(town)
    cam_data = bpy.data.cameras.new("cam")
    cam = bpy.data.objects.new("cam", cam_data)
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    return town, people, sky, cam


def render_frame(path):
    bpy.context.scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def main(argv):
    ap = argparse.ArgumentParser(description="Render a town's repaired day (from run.json) in Blender")
    ap.add_argument("--run", default="out/run.json", help="run.json from `python -m npcsched demo`")
    ap.add_argument("--out", default="renders")
    ap.add_argument("--shot", action="append", choices=SHOT_NAMES, default=[])
    ap.add_argument("--still", help="render one still at HH:MM")
    ap.add_argument("--still-view", choices=["wide", *SHOT_NAMES], default="wide",
                    help="camera for the still: the wide view, or where a shot's camera ends")
    ap.add_argument("--frames", type=int, default=96, help="moving frames per shot (then 12 held frames)")
    ap.add_argument("--res", default="1280x720")
    ap.add_argument("--samples", type=int, default=24)
    ap.add_argument("--preview", action="store_true", help="render only the first and last frame of each shot")
    ap.add_argument("--save-blend", help="also save the scene as a compressed .blend")
    args = ap.parse_args(argv)
    run = json.loads(Path(args.run).read_text(encoding="utf-8"))
    world, final = World(run["world"]), run["final"]
    res = tuple(int(v) for v in args.res.split("x"))
    town, people, sky, cam = build(world, final)
    setup_render(args.out, res, args.samples)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.save_blend:
        bpy.ops.outliner.orphans_purge(do_recursive=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(args.save_blend).resolve()), compress=True)
    if args.still:
        h, m = args.still.split(":")
        minute = int(h) * 60 + int(m)
        _, _, _, (pos, target), lens = shots(world)[args.still_view]
        cam.data.lens = lens
        look(cam, pos, target)
        sky.set(minute)
        people.place(minute)
        render_frame(out / f"still-{h}{m}-{args.still_view}.png")
    for name in args.shot:
        t0, t1, (p0, g0), (p1, g1), lens = shots(world)[name]
        cam.data.lens = lens
        d = out / name
        d.mkdir(exist_ok=True)
        times = []
        n = args.frames
        for i in range(n + 12):                      # the last 12 frames hold still: clock stopped, camera stopped
            if args.preview and i not in (0, n - 1):
                continue
            f = min(i, n - 1) / (n - 1)
            minute = t0 + (t1 - t0) * f
            look(cam, lerp(p0, p1, ease(f)), lerp(g0, g1, ease(f)))
            sky.set(minute)
            people.place(minute)
            render_frame(d / f"{i + 1:04d}.png")
            times.append(round(minute, 2))
            print(f"{name} frame {i + 1}/{n + 12}  {int(minute) // 60:02d}:{int(minute) % 60:02d}", flush=True)
        (d / "times.json").write_text(json.dumps(times))
    return 0


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    sys.exit(main(argv))
