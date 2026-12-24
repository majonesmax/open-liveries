"""A compact file of the measured shapes (shapes/*.json, docs/SHAPES.md) for apps that build their own models: every
line thinned to the points it needs to stay within 2 cm (1 cm on small parts) and every number in whole centimeters,
each line a flat list [a0, b0, a1, b1, ...] in the shape's own axes and order. What a 3D model needs (the fuselage,
an upper deck, fin, wings, tailplane, wingtip devices, engines with their pylons, propellers and tail ducts, the
cabin's windows and doors, the cockpit's panes, the wing-to-body fairing, the wing's depth, bend, flaps and slats,
the landing gear); not the sources, checks or notes, which stay in the shapes.

    {"source", "units": "cm",
     "types": {designator: [shape id, ...]},          the designator's own shape first (docs/SHAPES.md)
     "shapes": {id: {
        "L": length, "crown", "belly": [x, z, ...], "half": [x, y, ...], "widest": z,
        "hump": {"crown": [x, z, ...], "w": width, "section": [y, z, ...]},
        "wfair": {"x": [front, back], "full": [front, back], "section": [y, z, ...]},   the wing-to-body fairing
        "fin": {"le", "te", "fillet", "rudder": [x, z, ...]},          rudder: its hinge line
        "wing", "stab": {"le", "te": [y, x, ...], "z": [y, z, ...], "fin": 1 on a T-tail,
                         "fair": [[y, front, back, depth, width], ...] a wing's flap track fairings,
                         "depth", "bend": [y, meters, ...] a wing's depth and its rise in flight,
                         "flaps": {"seg": [[y0, y1, chord %, slots], ...], "det": {setting: degrees}},
                         "slats": [[y0, y1, kind s | k, chord %, angle?], ...]},
        "tip": {"kind", "le", "te": [x, z, ...], "front": [y, z, ...], "lower": {"le", "te", "front"}},
        "tips": {name: a tip as above},                    the type's other wingtips (docs/WINGTIPS.md)
        "eng": [{"x": [lip, exhaust], "cowl", "y", "top", "bot": [x, z, ...], "m": "fuselage" | "tail" (else wing),
                 "duct": "s", "half": [x, y, ...], "low": n | [x, n, ...], "inlet": [z, width, height], "strut": [x, x],
                 "nozzle": {"top", "bot"}, "pylon": {"le", "te": [y, x, ...], "z": [y, z, ...], "t": thickness},
                 "prop": {"x", "z", "d", "n", "spinner": [tip x, base x, diameter]}}],
        "win", "win2": {"z": [bottom, top], "w": width, "x": [...], "wb": [first, last] where a freighter's would be},
                                                                        win2 the upper deck's row
        "doors": [[x0, x1, z0, z1, kind, side?], ...],                 kind d door, e exit, c cargo; side l or r
        "cockpit": [[x, z, ...], ...],
        "gear": {"g": ground z, "legs": [{"k": n | m | b | c, "x", "y", "n": wheels, "s": spacing, "t": tandem,
                                          "tire": [diameter, width], "m": w | f, "top": [x, z]}, ...]}}}}

Usage: .venv/bin/python -I tools/export_shapes.py OUT.json"""

import argparse
import itertools
import json
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, load_json, thin

SHAPES = ROOT / "shapes"
LINE = 0.02  # how far a thinned line may stray, meters: well under a pixel on a phone's largest drawn plane
SMALL = 0.01  # on small parts (wingtips, cockpit panes, propellers' spinners, inlets)

Line = list[list[float]]


def cm(v: float) -> int:
    return round(v * 100)


def flat(line: Line, tolerance: float = LINE) -> list[int]:
    """A line thinned and flattened to whole centimeters: [a0, b0, a1, b1, ...]."""
    points = thin([(float(a), float(b)) for a, b in line], tolerance)
    out: list[int] = []
    for a, b in points:
        out += [cm(a), cm(b)]
    return out


def surface(part: dict[str, Any], fin_mounted: bool = False) -> dict[str, Any]:
    """A wing or tailplane: its edges from above, its middle height from the front."""
    out: dict[str, Any] = {"le": flat(part["leading"]), "te": flat(part["trailing"]), "z": flat(part["z"])}
    if fin_mounted:
        out["fin"] = 1
    if part.get("fairings"):  # a wing's flap track fairings: [y, front, back, depth] each
        out["fair"] = [
            [cm(f["y"]), cm(f["x"][0]), cm(f["x"][1]), cm(f["depth"]), cm(f.get("width", f["depth"]))]
            for f in part["fairings"]
        ]
    if part.get("depth"):
        out["depth"] = flat(part["depth"], SMALL)
    if part.get("bend"):
        out["bend"] = flat(part["bend"], SMALL)
    if part.get("flaps"):
        flaps = part["flaps"]
        out["flaps"] = {"seg": [[cm(f["y"][0]), cm(f["y"][1]), cm(f["chord"]), f["slots"]] for f in flaps["segments"]]}
        if flaps.get("detents"):
            out["flaps"]["det"] = flaps["detents"]
    if part.get("slats"):
        out["slats"] = [
            [cm(d["y"][0]), cm(d["y"][1]), d["kind"][0], cm(d["chord"]), *([d["angle"]] if "angle" in d else [])]
            for d in part["slats"]
        ]
    return out


def engine(e: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "x": [cm(e["x"][0]), cm(e["x"][1])],
        "y": cm(e.get("y", 0)),
        "top": flat(e["top"]),
        "bot": flat(e["bottom"]),
    }
    if "cowlEnd" in e:
        out["cowl"] = cm(e["cowlEnd"])
    if e.get("mount", "wing") != "wing":
        out["m"] = e["mount"]
    if e.get("duct") == "s":
        out["duct"] = "s"
    if e.get("halfWidth"):
        out["half"] = flat(e["halfWidth"], SMALL)
    if e.get("section"):
        # The lower half's superellipse exponent (docs/SHAPES.md, Engines): one, or [x, n] along the nacelle.
        lower = e["section"]["lower"]
        out["low"] = lower if isinstance(lower, (int, float)) else [v for p in lower for v in (cm(p[0]), p[1])]
    if e.get("inlet"):
        inlet = e["inlet"]
        out["inlet"] = [cm(inlet["z"]), cm(inlet["width"]), cm(inlet["height"])]
    if e.get("strut"):
        out["strut"] = [cm(x) for x in e["strut"]]
    if e.get("nozzle"):
        out["nozzle"] = {"top": flat(e["nozzle"]["top"], SMALL), "bot": flat(e["nozzle"]["bottom"], SMALL)}
    if e.get("pylon"):
        p = e["pylon"]
        out["pylon"] = {
            "le": flat(p["leading"], SMALL),
            "te": flat(p["trailing"], SMALL),
            "z": flat(p["z"], SMALL),
            "t": cm(p["thickness"]),
        }
    if e.get("propeller"):
        p = e["propeller"]
        prop: dict[str, Any] = {"x": cm(p["x"]), "z": cm(p["z"]), "d": cm(p["diameter"]), "n": p["blades"]}
        if p.get("spinner"):
            s = p["spinner"]
            prop["spinner"] = [cm(s["x"][0]), cm(s["x"][1]), cm(s["diameter"])]
        out["prop"] = prop
    return out


def windows(row: dict[str, Any]) -> dict[str, Any]:
    out = {"z": [cm(row["z"][0]), cm(row["z"][1])], "w": cm(row["width"]), "x": [cm(x) for x in row["x"]]}
    if "wouldBe" in row:  # a freighter: where its passenger version's first and last are
        out["wb"] = [cm(row["wouldBe"][0]), cm(row["wouldBe"][1])]
    return out


DOOR_KINDS = {"door": "d", "exit": "e", "cargo": "c"}
POST = 0.005  # m: a cockpit pane's point this near the outline's top is on the windshields' center post


def at(points: list[tuple[float, float]], x: float) -> float:
    """A line's z at x, straight between its points (as the app reads them)."""
    points = sorted(points)
    if x <= points[0][0]:
        return points[0][1]
    for (x0, z0), (x1, z1) in itertools.pairwise(points):
        if x <= x1:
            return z0 + (z1 - z0) * (x - x0) / ((x1 - x0) or 1)
    return points[-1][1]


def post_up(pane: list[int], fuselage: dict[str, Any], out: dict[str, Any]) -> list[int]:
    """A cockpit pane's points on the windshields' center post (on the outline's top in the shape: docs/SHAPES.md,
    Cockpit) put on the exported outline's top or above it, rounded up. In whole centimeters on the thinned crown, a
    point rounded under it sat off the centerline, and the two windshields didn't meet in the middle there."""
    lines = [[tuple(p) for p in fuselage["crown"]]]
    exported = [list(zip(out["crown"][::2], out["crown"][1::2], strict=True))]
    if fuselage.get("hump"):
        lines.append([tuple(p) for p in fuselage["hump"]["crown"]])
        exported.append(list(zip(out["hump"]["crown"][::2], out["hump"]["crown"][1::2], strict=True)))

    def top(x: float, sets: list[list[tuple[float, float]]]) -> float:  # the outline's top: over a deck, the deck's
        return max(at(line, x) for line in sets if line is sets[0] or min(line)[0] <= x <= max(line)[0])

    result = list(pane)
    for i in range(0, len(pane), 2):
        x, z = pane[i] / 100, pane[i + 1] / 100
        if abs(top(x, lines) - z) <= POST + 0.005:  # within POST, give or take the centimeter it was rounded by
            up = max(math.ceil(top(pane[i], exported) - 1e-9), math.ceil(top(x, lines) * 100 - 1e-9))
            result[i + 1] = max(pane[i + 1], up)
    return result


def tip_device(tip: dict[str, Any]) -> dict[str, Any]:
    """A wingtip device, the default or a variant (`kind` none: a plain tip)."""
    out: dict[str, Any] = {"kind": tip["kind"]}
    if tip.get("leading"):
        out["le"], out["te"] = flat(tip["leading"], SMALL), flat(tip["trailing"], SMALL)
    if tip.get("front"):
        out["front"] = flat(tip["front"], SMALL)
    if tip.get("lower"):
        lo = tip["lower"]
        out["lower"] = {"le": flat(lo["leading"], SMALL), "te": flat(lo["trailing"], SMALL)}
        if lo.get("front"):
            out["lower"]["front"] = flat(lo["front"], SMALL)
    return out


def compact(shape: dict[str, Any]) -> dict[str, Any]:
    """One shape in the compact form."""
    fuselage = shape["fuselage"]
    out: dict[str, Any] = {
        "L": cm(fuselage["length"]),
        "crown": flat(fuselage["crown"]),
        "belly": flat(fuselage["belly"]),
        "half": flat(fuselage["halfWidth"]),
    }
    if "widest" in fuselage:
        out["widest"] = cm(fuselage["widest"])
    if fuselage.get("hump"):
        hump = fuselage["hump"]
        out["hump"] = {"crown": flat(hump["crown"]), "w": cm(hump["width"])}
        if hump.get("section"):
            out["hump"]["section"] = flat(hump["section"], SMALL)
    if fuselage.get("wingFairing"):
        fairing = fuselage["wingFairing"]
        out["wfair"] = {
            "x": [cm(v) for v in fairing["x"]],
            "full": [cm(v) for v in fairing["full"]],
            "section": flat(fairing["section"], SMALL),
        }
    if fuselage.get("apu"):
        apu = fuselage["apu"]
        out["apu"] = {k: cm(apu[k]) for k in ("x", "y", "z", "width", "height", "bare") if k in apu}
    fin = shape["fin"]
    out["fin"] = {"le": flat(fin["leading"]), "te": flat(fin["trailing"])}
    if fin.get("fillet"):
        out["fin"]["fillet"] = flat(fin["fillet"])
    if fin.get("rudder"):
        out["fin"]["rudder"] = flat(fin["rudder"])
    out["wing"] = surface(shape["wing"])
    stabilizer = shape["stabilizer"]
    out["stab"] = surface(stabilizer, stabilizer.get("mount") == "fin")
    if shape.get("wingtip"):
        out["tip"] = tip_device(shape["wingtip"])
    if shape.get("wingtips"):
        out["tips"] = {name: tip_device(t) for name, t in shape["wingtips"].items()}
    out["eng"] = [engine(e) for e in shape["engines"]]
    cabin = shape.get("cabin", {})
    if cabin.get("windows"):
        out["win"] = windows(cabin["windows"])
    if cabin.get("upperWindows"):
        out["win2"] = windows(cabin["upperWindows"])
    doors = []
    for door in cabin.get("doors", []):
        entry: list[Any] = [*(cm(x) for x in door["x"]), *(cm(z) for z in door["z"]), DOOR_KINDS.get(door["kind"], "d")]
        if door.get("side") in ("left", "right"):
            entry.append(door["side"][0])
        doors.append(entry)
    if doors:
        out["doors"] = doors
    panes = shape.get("cockpit", {}).get("windows", [])
    if panes:
        out["cockpit"] = [post_up(flat([*pane, pane[0]], SMALL)[:-2], fuselage, out) for pane in panes]
    if shape.get("gear"):
        out["gear"] = {"g": cm(shape["gear"]["ground"]), "legs": [leg(g) for g in shape["gear"]["legs"]]}
    return out


def leg(g: dict[str, Any]) -> dict[str, Any]:
    """A landing gear leg (docs/SHAPES.md, Gear), in the compact form."""
    out: dict[str, Any] = {
        "k": g["kind"][0],
        "x": cm(g["x"]),
        "y": cm(g["y"]),
        "n": g["wheels"],
        "tire": [cm(v) for v in g["tire"]],
    }
    if "spacing" in g:
        out["s"] = cm(g["spacing"])
    if "tandem" in g:
        out["t"] = cm(g["tandem"])
    if "mount" in g:
        out["m"] = g["mount"][0]
    if "top" in g:
        out["top"] = [cm(v) for v in g["top"]]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", help="the compact JSON to write")
    out_path = Path(parser.parse_args().out)

    shapes: dict[str, Any] = {}
    types: dict[str, list[str]] = {}
    for path in sorted(SHAPES.glob("*.json")):
        shape = load_json(path)
        shapes[shape["id"]] = compact(shape)
        for designator in shape["types"]:
            types.setdefault(designator, []).append(shape["id"])
    # The designator's own shape (the one whose id it is) first: the one a scheme measured on it means.
    for designator, ids in types.items():
        ids.sort(key=lambda i: (i != designator, i))

    out = {
        "source": "https://github.com/majonesmax/open-liveries (CC0)",
        "units": "cm",
        "types": types,
        "shapes": shapes,
    }
    # Which tip a plane flies with (wingtips.json): by registration, then by airline and type; else the default.
    picks_path = SHAPES.parent / "wingtips.json"
    if picks_path.exists():
        picks = load_json(picks_path)
        out["tipPicks"] = {
            "airlines": {code: {t: p["tip"] for t, p in by.items()} for code, by in picks["airlines"].items()},
            "airframes": {reg: p["tip"] for reg, p in picks["airframes"].items()},
        }
    out_path.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    size = out_path.stat().st_size / 1024
    print(f"{len(shapes)} shapes serving {len(types)} designators → {out_path} ({size:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
