"""The bench (docs/BENCH.md): measure a scheme off a photo by clicking, on a local page, with photo_trace.py doing
every measurement. Pick a photo and the type's shape, click the landmarks (the shape's outline lines up as you go),
click along each paint edge (traced along the photo's colour boundary), sample the colours, compare with the scheme
as it is, and save: the clicks and their results go to build/bench/<scheme>/<photo>.json.

Usage: .venv/bin/python -I tools/bench.py [--port 8740]     then open http://127.0.0.1:8740
Needs the `photos` dependency group (numpy, pillow). Serves only this machine (127.0.0.1) and only files in build/."""

import argparse
import contextlib
import copy
import csv
import io
import itertools
import json
import math
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
import photo_trace as pt
from common import ROOT, load_json, load_livery, paint_for, type_key

BUILD = ROOT / "build"
OUT = BUILD / "bench"
INBOX = OUT / "inbox"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
VERSION = "bench 0.4"

_lock = threading.Lock()
_images: dict[tuple[str, bool], Image.Image] = {}
_costs: dict[tuple[str, bool], tuple[Any, float]] = {}
_thumbs: dict[str, bytes] = {}


def photo_path(rel: str) -> Path:
    """A photo under build/, refusing anything outside it."""
    p = (ROOT / rel).resolve()
    if BUILD.resolve() not in p.parents or p.suffix.lower() not in IMAGE_SUFFIXES or not p.is_file():
        raise ValueError(f"not a photo in build/: {rel}")
    return p


def image(rel: str, flip: bool) -> Image.Image:
    """The photo as the tools see it: a right-side photo flipped nose-left."""
    with _lock:
        key = (rel, flip)
        if key not in _images:
            im = Image.open(photo_path(rel)).convert("RGB")
            _images[key] = ImageOps.mirror(im) if flip else im
        return _images[key]


def cost(rel: str, flip: bool) -> tuple[Any, float]:
    with _lock:
        key = (rel, flip)
    if key not in _costs:
        c = pt.work_cost(image(rel, flip))
        with _lock:
            _costs[key] = c
    return _costs[key]


def flipped_file(rel: str, flip: bool) -> Path:
    """The photo as a file the tools can read: a right-side photo flipped nose-left, kept in build/bench/.flipped."""
    if not flip:
        return photo_path(rel)
    out = OUT / ".flipped" / f"{Path(rel).stem}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        image(rel, True).save(out, quality=95)
    return out


def scheme_file(rel: str) -> Path:
    p = (ROOT / rel).resolve()
    if (ROOT / "liveries").resolve() not in p.parents or p.suffix != ".json" or not p.is_file():
        raise ValueError(f"not a scheme in liveries/: {rel}")
    return p


def shape_of(name: str) -> tuple[pt.Shape, Path]:
    p = ROOT / "shapes" / f"{Path(name).stem}.json"
    return pt.Shape(load_json(p)), p


def landmark_names(shape: pt.Shape) -> list[str]:
    names = ["nose", "tail", "fin-tip", "fin-root", *shape.doors]
    return [*names, "crown@M", "belly@M", *(["window@M"] if shape.window_z is not None else [])]


def do_fit(req: dict[str, Any]) -> dict[str, Any]:
    shape, path = shape_of(req["shape"])
    marks = {k: (float(v[0]), float(v[1])) for k, v in req["landmarks"].items() if k not in PART_MARKS}
    marks3 = pt.landmark_marks(shape, marks, path)
    if len(marks3) < 4:
        return {"need": 4 - len(marks3)}
    f = pt.fit(shape, marks3, req.get("camera", "below"))
    off = {}
    for (kind, (m, z), p), name in zip(marks3, [n for n in marks], strict=True):
        q = pt.to_px(f, m, pt.view_v(shape, f["phi"], kind, m, z))
        off[name] = round(math.dist(p, q), 1)
    return {
        "fit": {"shape": str(path.relative_to(ROOT)), **f},
        "outlines": pt.outlines(shape, f),
        "off": off,
        "cameraDeg": round(math.degrees(f["phi"]), 1),
    }


def do_trace(req: dict[str, Any]) -> dict[str, Any]:
    shape, _ = shape_of(req["shape"])
    c, k = cost(req["photo"], req.get("side") == "right")
    # [x, y, corner, straight]: corner 1 for a sharp corner; straight 1 for a stretch drawn straight to it (a wing).
    anchors = [
        ((float(a[0]), float(a[1])), bool(a[2]) if len(a) > 2 else False, bool(a[3]) if len(a) > 3 else False)
        for a in req["anchors"]
    ]
    if len(anchors) < 2:
        return {"need": 2 - len(anchors)}
    # On the bench: the line kept within 8 cm of a smooth curve through the clicks (round a wing or a door it follows
    # the curve); evened out; thinned to 5 cm. A split or a stripe's edge (not an outline) is cleaned as one line.
    px, pts, straight = pt.trace_points(
        shape,
        req["fit"],
        req["part"],
        c,
        k,
        anchors,
        smooth_px=6,
        thin_m=0.05,
        clean=bool(req.get("line")),
        corridor_m=0.08,
    )
    return {"path": px[:: max(1, len(px) // 600)], "points": pts, "straight": straight}


def do_probe(req: dict[str, Any]) -> dict[str, Any]:
    shape, _ = shape_of(req["shape"])
    part, (x, y), on = pt.part_at(shape, req["fit"], (float(req["at"][0]), float(req["at"][1])))
    m, z = (shape.fuselage_to_m if part == "fuselage" else shape.fin_to_m)(x, y)
    return {"part": part, "xy": [round(x, 4), round(y, 4)], "m": round(m, 2), "z": round(z, 2), "on": on}


def do_overlay(req: dict[str, Any]) -> dict[str, Any]:
    shape, path = shape_of(req["shape"])
    scheme = ROOT / req["scheme"]
    livery = load_livery(scheme)
    painted = paint_for(livery, type_key(livery, load_json(path)))
    areas = pt.scheme_outlines(shape, req["fit"], painted, req.get("side", "left"))
    # Thinned for drawing: a few hundred points an outline is plenty on screen.
    return {"areas": [{"part": k, "outline": px[:: max(1, len(px) // 400)]} for k, px in areas]}


def do_sample(req: dict[str, Any]) -> dict[str, Any]:
    """The median colour in a small box round a click (a spot of one colour, away from its edges)."""
    im = image(req["photo"], req.get("side") == "right")
    x, y, r = int(req["at"][0]), int(req["at"][1]), max(2, im.width // 400)
    box = im.crop((max(0, x - r), max(0, y - r), x + r + 1, y + r + 1))
    px = sorted(box.getdata(), key=sum)
    rgb = px[len(px) // 2]
    return {"rgb": list(rgb), "hex": "#{:02x}{:02x}{:02x}".format(*rgb)}


SESSION_KEYS = ("photo", "shape", "side", "camera", "landmarks", "edges", "colours", "fit", "scheme", "flow")
NEW_KEYS = ("airline", "parts", "source", "name", "id", "kind", "partsState", "marks", "found", "baseChosen")


def session_folder(scheme: str) -> Path:
    """Where a session's saved: build/bench/<airline>/<scheme id>, or build/bench/new/<airline> for a new livery."""
    folder = (OUT / Path(scheme or "unsorted").with_suffix("").as_posix().replace("liveries/", "")).resolve()
    if OUT.resolve() not in folder.parents:
        raise ValueError(f"not a session's folder: {scheme}")
    return folder


def do_save(req: dict[str, Any]) -> dict[str, Any]:
    name = Path(req["photo"]).stem
    folder = session_folder(req.get("scheme") or "unsorted")
    folder.mkdir(parents=True, exist_ok=True)
    rec = {k: req.get(k) for k in (*SESSION_KEYS, *NEW_KEYS) if k in req}
    rec |= {"by": VERSION, "on": date.today().isoformat()}
    out = folder / f"{name}.json"
    out.write_text(json.dumps(rec, indent=1) + "\n")
    return {"saved": str(out.relative_to(ROOT))}


def do_load(req: dict[str, Any]) -> dict[str, Any]:
    p = session_folder(req.get("scheme") or "unsorted") / f"{Path(req['photo']).stem}.json"
    return json.loads(p.read_text()) if p.is_file() else {}


def sessions_of(photo: Path) -> list[dict[str, Any]]:
    """Every saved session on this photo (any scheme, new or fixed)."""
    out = []
    for f in OUT.rglob(f"{photo.stem}.json"):
        if INBOX in f.parents or "drafts" in f.parts or ".flipped" in f.parts:
            continue
        with contextlib.suppress(ValueError, OSError):
            rec = json.loads(f.read_text())
            if rec.get("photo") == str(photo.relative_to(ROOT)):
                out.append(rec)
    return out


def inbox() -> list[dict[str, Any]]:
    """The photos waiting to be measured (build/bench/inbox, folders and all), newest first, each with where it stands:
    new, started (a session saved), or done (added to the dataset)."""
    INBOX.mkdir(parents=True, exist_ok=True)
    photos = [p for p in INBOX.rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES and p.is_file()]
    photos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in photos:
        recs = sessions_of(p)
        state = "done" if any(r.get("written") for r in recs) else "started" if recs else "new"
        written = next((r["written"] for r in recs if r.get("written")), None)
        out.append(
            {
                "path": str(p.relative_to(ROOT)),
                "name": p.name,
                "folder": p.parent.name,
                "state": state,
                "written": written,
            }
        )
    return out


def listing() -> dict[str, Any]:
    photos = inbox()
    shapes = sorted(p.stem for p in (ROOT / "shapes").glob("*.json"))
    schemes = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "liveries").glob("*/*.json"))
    return {
        "photos": [p["path"] for p in photos],
        "inbox": photos,
        "shapes": shapes,
        "schemes": schemes,
        "airlines": {k: a.get("name", "") for k, a in load_json(ROOT / "airlines.json")["airlines"].items()},
        "landmarks": {s: landmark_names(shape_of(s)[0]) for s in shapes},
    }


# The workflow (docs/BENCH.md): what a scheme asks to be measured, and how a new version compares with the old.

PARTS = (("fuselage", -1.0, 1.0), ("fin", 0.0, 1.0))
EDGE_PROMPT = {
    "below": "the top edge of the {name}, nose to tail",
    "above": "the bottom edge of the {name}, nose to tail",
    "points": "round the {name}, back to where you started",
}


def edges_of(livery: Any) -> list[dict[str, Any]]:
    """Every paint line the scheme draws on the fuselage and the fin, in paint order, each with what to ask. A line
    two areas share (a belly's top that is also a stripe's bottom) is asked for once: `ids` are all the places it
    goes."""
    out: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for part, _, _ in PARTS:
        for i, area in enumerate((livery.get(part) or {}).get("areas") or []):
            name = area.get("name") or f"{area.get('color', 'area')} area"
            for key in ("below", "above", "points"):
                if key not in area:
                    continue
                eid, same = f"{part}:{i}:{key}", f"{part}:{json.dumps(area[key])}"
                if same in seen:
                    seen[same]["ids"].append(eid)
                    seen[same]["prompt"] += f" (also {EDGE_PROMPT[key].split(',')[0].format(name=name)})"
                    continue
                edge = {
                    "id": eid,
                    "ids": [eid],
                    "part": part,
                    "key": key,
                    "name": name,
                    "color": area.get("color"),
                    "prompt": EDGE_PROMPT[key].format(name=name),
                }
                seen[same] = edge
                out.append(edge)
    return out


def do_scheme(req: dict[str, Any]) -> dict[str, Any]:
    livery: Any = load_livery(scheme_file(req["scheme"]))
    used = {a.get("color") for p, _, _ in PARTS for a in (livery.get(p) or {}).get("areas") or []}
    used |= {(livery.get(p) or {}).get("base") for p, _, _ in PARTS}
    palette = [{"name": n, "hex": c.get("hex")} for n, c in (livery.get("palette") or {}).items() if n in used]
    return {"shape": livery.get("drawnOn"), "name": livery.get("name"), "palette": palette, "edges": edges_of(livery)}


def do_shape(req: dict[str, Any]) -> dict[str, Any]:
    """The shape's side view in meters (x back, z up, drawn y down) and where its landmarks are, for the sketch."""
    shape, _ = shape_of(req["shape"])
    level = {"phi": 0.0, "affine": [1.0, 0.0, 0.0, 0.0, -1.0, 0.0]}
    marks = {**shape.landmarks, **shape.doors}
    data = load_json(ROOT / "shapes" / f"{Path(req['shape']).stem}.json")
    if data.get("engines"):
        e = data["engines"][0]
        for name, x in (("engine-front", e["x"][0]), ("engine-back", e["x"][1])):
            top, bottom = pt._line_at(e["top"], x), pt._line_at(e["bottom"], x)
            marks[name] = (x, (top + bottom) / 2)
    w = data.get("wingtip") or {}
    if w.get("leading") and w.get("trailing"):
        for name, j in (("winglet-root", 0), ("winglet-tip", -1)):
            marks[name] = ((w["leading"][j][0] + w["trailing"][j][0]) / 2, w["leading"][j][1])
    fillet = "fillet" in load_json(ROOT / "shapes" / f"{Path(req['shape']).stem}.json")["fin"]
    landmarks = {k: [m, -z] for k, (m, z) in marks.items()}
    return {"outlines": pt.outlines(shape, level), "landmarks": landmarks, "fillet": fillet}


def line_px(shape: pt.Shape, fitted: dict[str, Any], part: str, pts: list[list[float]], closed: bool) -> list[Any]:
    seq = [*pts, pts[0]] if closed else pts
    dense: list[tuple[float, float]] = []
    for p, q in itertools.pairwise(seq):
        dense += [(p[0] + (q[0] - p[0]) * s / 6, p[1] + (q[1] - p[1]) * s / 6) for s in range(6)]
    dense.append((seq[-1][0], seq[-1][1]))
    return [pt.project(shape, fitted, part, x, y) for x, y in dense]


def do_project(req: dict[str, Any]) -> dict[str, Any]:
    """Lines in a part's space, in the photo's pixels (closed for an outline)."""
    shape, _ = shape_of(req["shape"])
    return {
        "lines": [
            line_px(shape, req["fit"], req["part"], pts, bool(req.get("closed"))) if len(pts) > 1 else []
            for pts in req["lines"]
        ]
    }


def do_guide(req: dict[str, Any]) -> dict[str, Any]:
    """Each paint line as the scheme has it now, in the photo's pixels: where to trace."""
    shape, path = shape_of(req["shape"])
    raw = load_livery(scheme_file(req["scheme"]))
    painted: Any = paint_for(raw, type_key(raw, load_json(path)))
    out = {}
    for e in edges_of(painted):
        part, i, key = e["id"].split(":")
        out[e["id"]] = line_px(shape, req["fit"], part, painted[part]["areas"][int(i)][key], key == "points")
    return {"lines": out}


def with_new_lines(raw: Any, lines: dict[str, list[list[float]]]) -> Any:
    """The scheme with the traced lines in place of its own (x running nose to tail for a below/above line)."""
    new = copy.deepcopy(raw)
    for eid, pts in lines.items():
        part, i, key = eid.split(":")
        if len(pts) < 2:
            continue
        if key != "points" and pts[0][0] > pts[-1][0]:
            pts = pts[::-1]
        area = new[part]["areas"][int(i)]
        area[key] = pts
        area["smooth"] = True
    return new


def fix_draft(scheme: str) -> Path:
    """Where the Fix flow's version of a scheme is written: build/bench/drafts/fix/<ICAO>/<id>.json."""
    src = scheme_file(scheme)
    return OUT / "drafts" / "fix" / src.parent.name / src.name


def do_check(req: dict[str, Any]) -> dict[str, Any]:
    """The old and the new version over the photo, and how much of each part agrees with the photo's colours."""
    shape, path = shape_of(req["shape"])
    raw: Any = load_livery(scheme_file(req["scheme"]))
    # A traced line goes everywhere the scheme uses it (`ids`).
    lines = {i: pts for e in edges_of(raw) for i in e["ids"] if (pts := req.get("lines", {}).get(e["id"]))}
    new = with_new_lines(raw, lines)
    key = type_key(raw, load_json(path))
    side = req.get("side", "left")
    photo = flipped_file(req["photo"], side == "right")
    names = [n for n in req.get("colours", {}) if n in (raw.get("palette") or {})]
    samples = [f"{n}={c['at'][0]},{c['at'][1]}" for n, c in req.get("colours", {}).items() if n in names]
    score: dict[str, dict[str, float]] = {"old": {}, "new": {}}
    if len(names) >= 2:
        for label, livery in (("old", raw), ("new", new)):
            painted: Any = paint_for(livery, key)
            for part, _, _ in PARTS:
                if (painted.get(part) or {}).get("areas"):
                    r = pt.agreement(photo, req["fit"], painted, part, names, samples)
                    score[label][part] = round(r["percent"], 1)
    outl = pt.scheme_outlines(shape, req["fit"], paint_for(new, key), side)
    areas = {p: new[p]["areas"] for p, _, _ in PARTS if (new.get(p) or {}).get("areas")}
    # The fixed version as a file, for the renderer to draw side by side with the scheme as it is (never in liveries/).
    fixed = fix_draft(req["scheme"])
    fixed.parent.mkdir(parents=True, exist_ok=True)
    fixed.write_text(json.dumps(new, indent=2) + "\n")
    return {
        "score": score,
        "names": names,
        "newOutlines": [{"part": k, "outline": px[:: max(1, len(px) // 400)]} for k, px in outl],
        "areas": areas,
    }


# A new livery (docs/BENCH.md): the photo's credit, fields of colour, a draft scheme checked and compared.


def do_meta(req: dict[str, Any]) -> dict[str, Any]:
    """The photo's credit, where tools/photos.py fetched it from Commons (its folder's credits.tsv)."""
    p = photo_path(req["photo"])
    credits = p.parent / "credits.tsv"
    if credits.is_file():
        for row in csv.reader(credits.open(), delimiter="\t"):
            if row and row[0] == p.name and len(row) >= 4:
                title = row[2]
                url = "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
                return {"credit": {"title": title, "license": row[3], "taken": row[1], "url": url}}
    return {}


def palette_of(colours: dict[str, Any], paint: bool = False) -> dict[str, Any]:
    """The colours as a palette: the photo's own shades (to read the photo by), or with `paint` the paint chosen for
    each (corrected, or the airline's own, with its name and whether it's official, kept)."""
    out = {}
    for n, c in colours.items():
        if paint and c.get("paint"):
            out[n] = {"hex": c["paint"].upper(), "official": bool(c.get("official"))}
            if c.get("brandName"):
                out[n]["name"] = c["brandName"]
        else:
            out[n] = {"hex": c["hex"].upper(), "official": False}
    return out


def family(airline: str) -> list[str]:
    """The airline and its brand family in the dataset: airlines whose names start with the same word (Volaris Costa
    Rica with Volaris and Volaris El Salvador; JetBlue's, Lufthansa's...). An affiliate wears the parent's livery, so
    the parent's colours and lettering are the ones to offer when the affiliate has no scheme of its own."""
    airlines = load_json(ROOT / "airlines.json")["airlines"]
    first = ((airlines.get(airline) or {}).get("name") or "").split()
    if not first or len(first[0]) < 4:
        return [airline]
    word = first[0].lower()
    kin = sorted(
        c for c, a in airlines.items() if c != airline and ((a or {}).get("name") or "").lower().split()[:1] == [word]
    )
    return [airline, *kin]


def family_palettes(airline: str) -> list[dict[str, Any]]:
    """Every palette colour of the airline's schemes, then its family's (see `family`)."""
    out = []
    for code in family(airline):
        for f in sorted((ROOT / "liveries" / code).glob("*.json")):
            for n, c in (load_livery(f).get("palette") or {}).items():
                if isinstance(c, dict):
                    out.append({**c, "key": n, "scheme": f"{code}/{f.stem}" if code != airline else f.stem})
    return out


def do_paint(req: dict[str, Any]) -> dict[str, Any]:
    """Each colour as read off the photo and as paint (white balanced), and the airline's own colour it matches if
    any (from its schemes in the dataset, else its brand family's)."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    got = pt.paint_colours(photo, req["fit"], list(req["colours"]), samples_of(req["colours"]))
    airline = str(req.get("airline", ""))
    palettes = family_palettes(airline) if re.fullmatch(r"[A-Z0-9]{3}", airline) else []
    for g in got.values():
        m = pt.nearest_brand(g["paint"], palettes) or same_hue(g["paint"], palettes)
        if m:
            g["brand"] = {
                "hex": m["hex"].upper(),
                "name": m.get("name") or m["key"],
                "scheme": m["scheme"],
                "official": bool(m.get("official")),
                "delta": m.get("delta", 0),
            }
    return {"colours": got}


def samples_of(colours: dict[str, Any]) -> list[str]:
    return [f"{n}={c['at'][0]},{c['at'][1]}" for n, c in colours.items()]


def do_autoread(req: dict[str, Any]) -> dict[str, Any]:
    """The fuselage's paint lines read off the photo (`photo_trace.read_lines`), for the areas the person named: a
    lower side, stripes, an upper side, each by its colour. With each line in the photo's pixels, to draw."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    livery: Any = {"palette": palette_of(req["colours"])}
    wanted = [{"kind": a["kind"], "color": a["color"]} for a in req["areas"]]
    got = pt.read_lines(photo, req["fit"], livery, list(req["colours"]), samples_of(req["colours"]), wanted)
    shape, _ = shape_of(req["shape"])
    for g in got:
        g["px"] = {k: line_px(shape, req["fit"], "fuselage", g[k], False) for k in ("below", "above") if g.get(k)}
    return {"areas": got}


PART_MARKS = ("engine-front", "engine-back", "winglet-root", "winglet-tip")


def do_parts(req: dict[str, Any]) -> dict[str, Any]:
    """The engines and the winglets: placed by the person's fuzzy clicks, their main colours read, and the bands the
    person names found (`photo_trace.read_parts`)."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    clicks = {k: (float(v[0]), float(v[1])) for k, v in (req.get("landmarks") or {}).items() if k in PART_MARKS}
    got = pt.read_parts(
        photo, req["fit"], list(req["colours"]), samples_of(req["colours"]), clicks, req.get("ask") or {}
    )
    return {"parts": got}


def do_finjoin(req: dict[str, Any]) -> dict[str, Any]:
    """Whether the fin's colour carries onto the body where they meet (docs/COORDINATES.md, The fillet): over the
    dorsal fillet ahead of it, and along the top of the fuselage under it (where the tail cone falls away). Each read
    off the photo: the named colour most of its pixels are, and whether that's the fin's."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    shape, path = shape_of(req["shape"])
    data = load_json(path)
    fit = req["fit"]
    names = list(req["colours"])
    fixed = pt.sampled(photo, names, samples_of(req["colours"]))
    base = req.get("base")
    if fixed is None or base not in names:
        return {}
    im = Image.open(photo).convert("RGB")
    fin = data["fin"]
    root_z = min(z for _, z in fin["leading"])
    lead_root = min(x for x, _ in fin["leading"])
    trail_root = max(x for x, z in fin["trailing"] if z < root_z + 0.5)

    def px(m: float, z: float) -> tuple[float, float]:
        # Above the crown (the fillet, the gap under the fin's foot) a point is placed as the fin's are, by its
        # height; on the fuselage's side by its angle round it (forcing the first onto the second put every point
        # on the white crown).
        zc, r = pt.heights(shape, min(max(m, 0.0), shape.length))
        if z >= zc + r:
            return pt.to_px(fit, m, z * math.cos(fit["phi"]))
        y = math.asin(max(-1.0, min(1.0, (z - zc) / (r or 1.0)))) * 2 / math.pi
        return pt.project(shape, fit, "fuselage", m / shape.length, y)

    def colour_of(points: list[tuple[float, float]]) -> tuple[str | None, float]:
        rgb = np.array([im.getpixel((int(x), int(y))) for x, y in points if 0 <= x < im.width and 0 <= y < im.height])
        if len(rgb) < 5:
            return None, 0.0
        d = np.sqrt(((rgb[:, None, :].astype(float) - fixed[None]) ** 2).sum(-1))
        lab_ = np.argmin(d, axis=1)[pt.sure_of(d[None], fixed)[0]]
        if not len(lab_):
            return None, 0.0
        k = int(np.argmax(np.bincount(lab_, minlength=len(names))))
        return names[k], float((lab_ == k).mean())

    out: dict[str, Any] = {}
    fillet = fin.get("fillet") or []
    if fillet:
        # Points just inside the fillet: a little below its curve, above the crown under it.
        pts = []
        for (m0, z0), (m1, z1) in itertools.pairwise(fillet):
            for u in np.linspace(0, 1, 6):
                m, z = m0 + u * (m1 - m0), z0 + u * (z1 - z0)
                zc, r = pt.heights(shape, m)
                crown = zc + r
                if z - crown > 0.08:
                    for v in (0.3, 0.6):
                        pts.append(px(m, crown + v * (z - crown)))
        name, share = colour_of(pts)
        out["fillet"] = {"color": name, "share": round(share, 2), "fin": name == base and share >= 0.5}
    # Under the fin's foot, where the tail cone falls away below it: between the crown and the fin's root (a renderer
    # paints it with the crown's paint, so a strip of the fin's colour along the crown there colours it).
    pts = []
    for m in np.linspace(lead_root + 0.3, trail_root - 0.3, 24):
        zc, r = pt.heights(shape, m)
        crown = zc + r
        if root_z - crown > 0.12:
            for v in (0.35, 0.65):
                pts.append(px(m, crown + v * (root_z - crown)))
    name, share = colour_of(pts)
    x0, x1 = round(lead_root / shape.length, 4), round(trail_root / shape.length + 0.01, 4)
    out["under"] = {
        "color": name,
        "share": round(share, 2),
        "fin": name == base and share >= 0.5,
        "points": [[x0, 0.86], [x1, 0.86], [x1, 1.0], [x0, 1.0]],
    }
    return out


def do_fields(req: dict[str, Any]) -> dict[str, Any]:
    """A part's colour fields off the photo, from the colours sampled (`photo_trace fields`): for art, a fin."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    livery: Any = {"palette": palette_of(req["colours"])}
    r = pt.field_areas(photo, req["fit"], livery, req["part"], list(req["colours"]), samples_of(req["colours"]))
    # Specks (a reflection, a rivet line, a corner of a logo's letters) are left out: under 1% of the part's frame
    # (the owner's 9H-QFO fin came back as the harp and six specks, each under 0.6%).
    frame = 2.0 if req["part"] == "fuselage" else 1.0
    r["areas"] = [a for a in r["areas"] if polygon_area(a["points"]) >= 0.01 * frame]
    shape, _ = shape_of(req["shape"])
    lines = [line_px(shape, req["fit"], req["part"], a["points"], True) for a in r["areas"]]
    # How the base colour looks on this part (its fields' centre), to tell when one name covers two paints.
    k = list(req["colours"]).index(r["base"]) if r["base"] in req["colours"] else None
    base_hex = None
    if k is not None:
        _, _, rgb, seen = pt.read_part(photo, req["fit"], shape_of(req["shape"])[0], req["part"], [])
        cells = rgb[(r["smooth"] == k) & seen]
        base_hex = pt.hex_of(np.median(cells, axis=0)) if len(cells) else None
    return {"base": r["base"], "areas": r["areas"], "lines": lines, "seen": round(r["seen"]), "baseHex": base_hex}


def polygon_area(pts: list[list[float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in itertools.pairwise([*pts, pts[0]]))) / 2


def do_marks(req: dict[str, Any]) -> dict[str, Any]:
    """The logos and titles the airline's schemes in the dataset already have, to offer: a new scheme mostly reuses
    them (the same mark, the same lettering), and their words come along."""
    airline = req.get("airline", "")
    if not re.fullmatch(r"[A-Z0-9]{3}", airline):
        return {"logos": [], "titles": []}
    logos: dict[str, dict[str, Any]] = {}
    titles: dict[str, dict[str, Any]] = {}
    files = [f for code in family(airline) for f in sorted((ROOT / "liveries" / code).glob("*.json"))]
    for f in files:
        lv = load_json(f)
        for lg in lv.get("logos") or []:
            keep = {k: lg[k] for k in ("mark", "description", "reference", "licensed") if k in lg}
            logos.setdefault(lg["mark"], {**keep, "places": []})["places"].append(lg.get("place"))
        for t in lv.get("titles") or []:
            keep = {k: t[k] for k in ("text", "style", "type", "parts") if k in t}
            c = (lv.get("palette") or {}).get(t.get("color"))
            if isinstance(c, dict) and c.get("hex"):
                keep["colour"] = {"key": t["color"], "hex": c["hex"], "name": c.get("name") or t["color"]}
            titles.setdefault(t["text"], keep)
    return {"logos": list(logos.values()), "titles": list(titles.values())}


OCR = OUT / "ocr"
REG = re.compile(r"\b(N[0-9]{1,5}[A-Z]{0,2}|[A-Z0-9]{1,2}-[A-Z0-9]{3,5}|HL[0-9]{4}|JA[0-9A-Z]{4}|B-?[0-9]{4,5})\b")


def read_text(photo: Path) -> list[dict[str, Any]]:
    """The words in the photo and their boxes, by macOS's own text recognition (tools/ocr.swift, compiled once)."""
    src = ROOT / "tools" / "ocr.swift"
    if not OCR.exists() or OCR.stat().st_mtime < src.stat().st_mtime:
        OCR.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["swiftc", "-O", str(src), "-o", str(OCR)], check=True, capture_output=True, timeout=300)
    r = subprocess.run([str(OCR), str(photo)], check=True, capture_output=True, text=True, timeout=60)
    return cast(list[dict[str, Any]], json.loads(r.stdout or "[]"))


def _alnum(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", t.upper())


def matched_text(ocr: str, candidates: list[str]) -> tuple[str, int, int, float]:
    """The words the recognizer read, put right by what the bench already knows (the airline's name, its titles in
    the dataset, the registration in the photo's title): the text, how many characters at each end of the reading
    weren't part of it (a logo beside the title read as a letter: Ryanair's harp as "T"), and how sure (0–1)."""
    import difflib

    raw = ocr.strip()
    best = ("", 0.0, 0, 0)
    for c in candidates:
        if not c:
            continue
        if c.lower() in raw.lower():
            i = raw.lower().index(c.lower())
            # The reading is the candidate and more ("volaris.com"): keep the reading, trimmed of stray marks.
            core = raw.strip(" .,:;=•-_|")
            if core.lower().startswith(c.lower()) or core.lower().endswith(c.lower()) or len(core) > len(c) + 2:
                return core, raw.index(core), len(raw) - raw.index(core) - len(core), 1.0
            return raw[i : i + len(c)], i, len(raw) - i - len(c), 1.0
        sm = difflib.SequenceMatcher(None, raw.upper(), c.upper())
        blocks = [b for b in sm.get_matching_blocks() if b.size]
        if not blocks:
            continue
        # Extra at each end: what the reading has beyond the candidate's own unmatched ends ("9H-0F0" for "9H-QFO"
        # has none; "TRYANAHR." for "RYANAIR" has a "T" in front and a "." behind).
        lead = max(0, blocks[0].a - blocks[0].b)
        tail = max(0, (len(raw) - blocks[-1].a - blocks[-1].size) - (len(c) - blocks[-1].b - blocks[-1].size))
        mid = raw[lead : len(raw) - tail]
        score = difflib.SequenceMatcher(None, _alnum(mid), _alnum(c)).ratio()
        if score > best[1]:
            best = (c, score, lead, tail)
    if best[1] >= 0.6:
        c, score, lead, tail = best
        upper = sum(ch.isupper() for ch in raw) > sum(ch.islower() for ch in raw)
        text = c if REG.fullmatch(c) else (c.upper() if upper else c.lower() if raw[:1].islower() else c)
        return text, lead, tail, score
    core = raw.strip(" .,:;=•-_|")
    return core, raw.index(core) if core else 0, 0, 0.0


def same_hue(colour_hex: str, palettes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A brand colour of the same hue (within 20°) when none is close enough in all (`nearest_brand`): lettering read
    off a photo comes out lighter or darker than its paint (N547VL's navy titles read #484D66 on an overcast day,
    Volaris navy is #1D1A4E), and lettering is nearly always a brand colour. Of those, the nearest in lightness.
    A near-grey (chroma under 10: N547VL's dark grey registration) isn't matched by hue."""

    def lab_of(h: str) -> Any:
        return pt.lab(np.array([int(h[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64))

    c = lab_of(colour_hex)
    if math.hypot(c[1], c[2]) < 10:
        return None
    hue = math.degrees(math.atan2(c[2], c[1])) % 360
    best = None
    for p in palettes:
        h = str(p.get("hex", ""))
        if not h.startswith("#") or len(h) != 7:
            continue
        q = lab_of(h)
        if math.hypot(q[1], q[2]) < 10:
            continue
        gap = abs((hue - math.degrees(math.atan2(q[2], q[1])) % 360 + 180) % 360 - 180)
        if gap <= 20 and (best is None or abs(q[0] - c[0]) < best[0]):
            best = (abs(q[0] - c[0]), p)
    return best[1] if best else None


def typed(font: dict[str, Any], family_type: dict[str, Any] | None, text: str) -> dict[str, Any]:
    """A title's `type` with this machine's font most like it first among the similar ones, so a drawing can show it,
    the family's description kept (Volaris's says Gotham Rounded, which isn't here)."""
    t = dict(family_type or {})
    t["similar"] = [font["family"], *[f for f in t.get("similar", []) if f != font["family"]]]
    t.setdefault("weight", font["weight"])
    if "case" not in t:
        t["case"] = "upper" if text.isupper() else "lower" if text.islower() else "mixed"
    return t


def slug_name(name: str, taken: dict[str, Any]) -> str:
    """A palette name (one camelCase word, the schema's rule) not already taken."""
    words = re.sub(r"[^a-z0-9 ]+", " ", name.lower()).split() or ["lettering"]
    base = words[0] + "".join(w[:1].upper() + w[1:] for w in words[1:])
    out, k = base, 2
    while out in taken:
        out, k = f"{base}{k}", k + 1
    return out


def do_find(req: dict[str, Any]) -> dict[str, Any]:
    """Lettering and logos found on the photo, for the person to confirm (docs/BENCH.md). Text by macOS's text
    recognition, put right by what the bench knows and measured like a boxed title; what's painted on the fin and
    fuselage that the paint so far doesn't explain (`photo_trace.find_marks`), and anything read beside a title as a
    stray character, as candidate logos."""
    import difflib

    right = req.get("side") == "right"
    original = photo_path(req["photo"])
    photo = flipped_file(req["photo"], right)
    width = Image.open(original).width
    shape, _ = shape_of(req["shape"])
    fit = req["fit"]
    airline = req.get("airline", "")
    name = (load_json(ROOT / "airlines.json")["airlines"].get(airline) or {}).get("name", "")
    offers = do_marks({"airline": airline})
    credit = (do_meta({"photo": req["photo"]}).get("credit") or {}).get("title", "") + " " + original.stem
    regs = sorted(set(REG.findall(credit.replace("_", " ").upper())))
    candidates = [*{t["text"] for t in offers["titles"]}, *([name] if name else []), *name.split(), *regs]
    base = {p: ((req.get("parts") or {}).get(p) or {}).get("base") for p in ("fuselage", "fin")}
    palettes = family_palettes(airline) if re.fullmatch(r"[A-Z0-9]{3}", airline) else []
    fixed = pt.sampled(photo, list(req["colours"]), samples_of(req["colours"]))

    def mirrored(b: list[float]) -> list[float]:
        return [width - b[2], b[1], width - b[0], b[3]] if right else b

    texts: list[dict[str, Any]] = []
    paint_for: dict[str, dict[str, str]] = {}
    loose: list[list[float]] = []
    beside_colour: dict[int, Any] = {}
    skip: list[tuple[float, float, float, float]] = []
    for o in read_text(original):
        raw = o.get("text", "")
        if sum(ch.isalnum() for ch in raw) < 2 or o.get("confidence", 0) < 0.5:
            continue
        b = mirrored(o["box"])
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        part, _, on = pt.part_at(shape, fit, (cx, cy))
        if not on:
            continue  # a hangar's sign, a vehicle
        text, lead, tail, sure = matched_text(raw, candidates)
        n = max(1, len(raw))
        l0, t0, r0, b0 = o["box"]
        w = r0 - l0
        # What was read beside the words, as a character other than a dot (a window reads as one): a logo or a flag,
        # cut off the box (roughly, by its share of the characters) as a mark of its own. A dot stays in the box:
        # the letters are found in it by their shapes, and cutting by share took the last R off RYANAIR.
        lead_x = raw[:lead] if raw[:lead].strip(" .") else ""
        tail_x = raw[len(raw) - tail :] if tail and raw[len(raw) - tail :].strip(" .") else ""
        core = [l0 + w * len(lead_x) / n, t0, r0 - w * len(tail_x) / n, b0]
        if lead_x:
            loose.append(mirrored([l0, t0, core[0], b0]))
        if tail_x:
            loose.append(mirrored([core[2], t0, r0, b0]))
        box = mirrored(core)
        skip.append(tuple(mirrored(o["box"])))  # type: ignore[arg-type]
        reg = bool(REG.fullmatch(text.upper())) or any(
            difflib.SequenceMatcher(None, _alnum(text), _alnum(r)).ratio() >= 0.75 for r in regs
        )
        if reg and regs:
            text = max(regs, key=lambda r: difflib.SequenceMatcher(None, _alnum(text), _alnum(r)).ratio())
        # Its colour: the commonest named colour in the box that isn't the part's own.
        colour = None
        if fixed is not None:
            crop = np.asarray(
                Image.open(photo).convert("RGB").crop((int(box[0]), int(box[1]), int(box[2]), int(box[3]))),
                dtype=np.float64,
            )
            if crop.size:
                dd = np.sqrt(((crop[:, :, None, :] - fixed[None, None]) ** 2).sum(-1))
                lab_ = np.argmin(dd, axis=2)[pt.sure_of(dd, fixed)]
                counts = np.bincount(lab_, minlength=len(fixed))
                order = [list(req["colours"])[k] for k in np.argsort(-counts) if counts[k]]
                colour = next((c for c in order if c != base.get(part)), order[0] if order else None)
        # Measured by its letters as ink (see do_mark), and its colour read off them: a named colour if it's one,
        # else a new one, named and coloured after the brand family's nearest paint if there's one.
        m = do_mark(
            {**req, "kind": "title", "snug": True, "want_letters": True, "color": colour, "clicks": [box[:2], box[2:]]}
        )
        # Its lettering: the fonts on this machine most like its letters (read the right way round), for the person
        # to choose from; the best one drawn meanwhile.
        fonts: list[dict[str, Any]] = []
        got = m.pop("_letters", None)
        if got is not None and not reg and sum(ch.isalnum() for ch in text) >= 3:
            lm, hm = got
            if right:
                lm, hm = lm[:, ::-1], hm[:, ::-1]
            import fontmatch

            fonts = fontmatch.rank(text, lm, hm)
        new_colour = None
        if m.get("ink") and fixed is not None:
            ink = np.array([int(m["ink"]["hex"][i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64)
            gaps = [float(np.linalg.norm(pt.lab(ink) - pt.lab(f))) for f in fixed]
            k = int(np.argmin(gaps))
            paint = pt._balanced(ink, fixed)
            # The family's title with these words, in its colour (small lettering reads washed out: volaris.com);
            # else the nearest brand colour, or the one of the same hue.
            twin = next((t for t in offers["titles"] if t["text"].lower() == text.lower() and t.get("colour")), None)
            brand = (
                {"key": twin["colour"]["key"], "hex": twin["colour"]["hex"], "name": twin["colour"]["name"]}
                if twin
                else pt.nearest_brand(paint, palettes) or same_hue(paint, palettes)
            )
            # The same paint as a colour already named (by the photo, or by the paint chosen for it): that one.
            same_paint = next(
                (
                    n
                    for n, c in req["colours"].items()
                    if brand and str(c.get("paint", "")).upper() == brand["hex"].upper()
                ),
                None,
            )
            # A colour already taken off these letters (an earlier look found them): that one again, not a twin named
            # "lettering2" sampled at the same spot (two identical samples leave the photo's paint unreadable).
            same_spot = next((n for n, c in req["colours"].items() if c.get("at") == m["ink"]["at"]), None)
            same_paint = same_paint or same_spot
            if gaps[k] < 12 or same_paint:
                colour = same_paint or list(req["colours"])[k]
                if twin and not same_paint and brand is not None:
                    # The lettering is a colour the person named, and the family's title with these words is in a
                    # brand colour: that's the named colour's paint (N547VL's navy photographs grey on an overcast
                    # day; no reading of the photo gets Volaris navy back).
                    paint_for[colour] = {"hex": brand["hex"].upper(), "name": brand.get("name") or brand["key"]}
            else:
                name_ = slug_name(brand["key"] if brand else "lettering", req["colours"])
                colour = name_
                new_colour = {"name": name_, "hex": m["ink"]["hex"], "at": m["ink"]["at"], "paint": paint}
                if brand:
                    new_colour["brand"] = {"hex": brand["hex"].upper(), "name": brand.get("name") or brand["key"]}
        beside_colour[len(loose)] = colour
        # Its lettering style, from a title with the same words in the airline's family (Volaris's rounded lower case).
        same = next((t for t in offers["titles"] if t["text"].lower() == text.lower()), None)
        texts.append(
            {
                "text": text,
                "read": raw,
                "registration": reg,
                "color": colour,
                "check": sure < 0.95 and not reg,
                **({"newColour": new_colour} if new_colour else {}),
                **({k: same[k] for k in ("style", "type") if same and same.get(k)}),
                **({"fonts": fonts, "type": typed(fonts[0], (same or {}).get("type"), text)} if fonts else {}),
                **{k: m[k] for k in ("place", "at", "height", "length", "box", "bounds") if k in m},
            }
        )
    # Lettering left in a colour of its own that looks like another title's in the photo (a registration in the same
    # navy, read greyer for being small) takes that title's colour.
    branded = [t for t in texts if not (t.get("newColour") and not t["newColour"].get("brand"))]
    for t in texts:
        nc = t.get("newColour")
        if not nc or nc.get("brand"):
            continue
        mine = pt.lab(np.array([int(nc["hex"][i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64))
        for o2 in branded:
            ref = (o2.get("newColour") or {}).get("hex")
            if (
                ref
                and float(
                    np.linalg.norm(
                        mine - pt.lab(np.array([int(ref[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64))
                    )
                )
                < 20
            ):
                t["color"] = o2["color"]
                t.pop("newColour")
                break
    livery = draft_of(
        {**req, "id": "x", "name": "x", "airline": airline or "XXX", "source": {}, "logos": [], "titles": []}
    )
    found = pt.find_marks(photo, fit, cast(Any, livery), list(req["colours"]), samples_of(req["colours"]), skip)
    marks = []
    # Paint the drawing doesn't have yet, too big to be a logo (La Compagnie's black sweep under the tail, a fifth of
    # the fuselage): said so, to be added as paint, not offered as a logo. A fin's logo can fill much of it.
    unexplained = []
    # A piece read beside a title takes the title's colour to be trimmed by (the harp beside RYANAIR is navy too).
    colour_of = {}
    for i in range(len(loose)):
        colour_of[i] = next((c for k, c in sorted(beside_colour.items()) if k > i), None)
    for i, f in enumerate([*({"part": None, "box": b, "colors": [], "beside": True} for b in loose), *found]):
        trim = colour_of.get(i) if f.get("beside") else None
        if not f.get("beside") and f.get("part") == "fuselage" and f.get("share", 0) > 0.05:
            unexplained.append(
                {"place": "fuselage", "box": f["box"], "colors": f.get("colors", []), "share": f["share"]}
            )
            continue
        m = do_mark({**req, "kind": "logo", "color": trim, "clicks": [f["box"][:2], f["box"][2:]]})
        if f.get("beside") and m["found"] < 5:
            # Read beside a title, but hardly any of its colour in it: a door's outline read as a letter (F-HBUZ's
            # doors either side of LA COMPAGNIE read as "E" and "D."), not a logo.
            continue
        # A mark already used there: the airline's own anywhere; a family member's only on the fin, the brand's
        # mark (Volaris's fuselage flag is Mexico's; Volaris Costa Rica's is Costa Rica's).
        known = [
            lg["mark"]
            for lg in offers["logos"]
            if m["place"] in lg.get("places", []) and (lg["mark"].startswith(f"{airline}/") or m["place"] == "fin")
        ]
        marks.append(
            {
                "place": m["place"],
                "at": m["at"],
                "height": m["height"],
                "box": m["box"],
                "bounds": m["bounds"],
                "colors": f.get("colors", []),
                "beside": bool(f.get("beside")),
                "share": f.get("share", 0.02),
                "mark": known[0] if known else "",
            }
        )
    # The family's lettering not found on this photo (hidden by a wing or an engine, or too slanted to read): listed
    # to be boxed by hand, its words, style and colour ready.
    seen = {t["text"].lower() for t in texts}
    missing = [
        {k: t[k] for k in ("text", "style", "type", "colour") if t.get(k)}
        for t in offers["titles"]
        if t["text"].lower() not in seen
    ]
    return {
        "texts": texts,
        "marks": marks,
        "offers": offers,
        "missing": missing,
        "paintFor": paint_for,
        "unexplained": unexplained,
    }


def letters_of(mask: Any) -> tuple[int, int, int, int, Any] | None:
    """Lettering's bounds in a box (top, bottom, left, right, in the box's pixels) and its letters' pixels, by its
    letters. Long thin lines go first (a wing fairing's edge under the words, a panel line). The band most letters
    share: rows with a quarter of the busiest row's pixels (the x-height, for lower case). The letters: the solid
    shapes that cross the band, down to a tenth of the biggest (the window row cuts letters into pieces), and
    above the band, up to its own height again and over the letters, the pieces of ascenders and the dots of i's."""
    h, w = mask.shape
    shapes = []
    for c in pt._components(mask):
        ch, cw = np.ptp(c[:, 0]) + 1, np.ptp(c[:, 1]) + 1
        if (cw > 0.3 * w and ch < 0.15 * h) or (cw >= 8 * ch and ch < 0.15 * h):
            continue  # a line along the box (a fairing's edge, a cheatline's)
        shapes.append(c)
    if not shapes:
        return None
    clean = np.zeros_like(mask)
    for c in shapes:
        clean[c[:, 0], c[:, 1]] = True
    rs = clean.sum(axis=1)
    band = np.nonzero(rs >= rs.max() / 4)[0]
    lo, hi = int(band.min()), int(band.max())
    crossing = [c for c in shapes if np.max(c[:, 0]) >= lo and np.min(c[:, 0]) <= hi]
    if not crossing:
        return None
    big = max(len(c) for c in crossing)
    band_h = hi - lo + 1
    # A letter piece is a tenth of the biggest letter or more (the rings round windows beside the words are less),
    # and reaches no further below the band than a descender, or above it than an ascender (a fairing's curve does).
    keep = [
        c
        for c in crossing
        if len(c) >= big / 10 and np.max(c[:, 0]) <= hi + 0.6 * band_h and np.min(c[:, 0]) >= lo - 1.4 * band_h
    ] or crossing
    allc = np.concatenate(keep)
    left, right = np.min(allc[:, 1]), np.max(allc[:, 1])
    above = [
        c
        for c in shapes
        if np.max(c[:, 0]) < lo
        and np.min(c[:, 0]) >= lo - (hi - lo)
        and left <= c[:, 1].mean() <= right
        and len(c) >= max(10, big / 100)
    ]
    allc = np.concatenate([allc, *above]) if above else allc
    letters = np.zeros_like(mask)
    letters[allc[:, 0], allc[:, 1]] = True
    return (
        int(np.min(allc[:, 0])),
        int(np.max(allc[:, 0])) + 1,
        int(np.min(allc[:, 1])),
        int(np.max(allc[:, 1])) + 1,
        letters,
    )


def in_front_px(shape: pt.Shape, fit: dict[str, Any], x0: int, y0: int, x1: int, y1: int) -> Any:
    """Which pixels of a box of the photo the near wing and engines cover (`photo_trace.in_front`, projected)."""
    from PIL import ImageDraw

    data = load_json(ROOT / fit["shape"])
    img = Image.new("1", (max(1, x1 - x0), max(1, y1 - y0)), 0)
    g = ImageDraw.Draw(img)
    for poly in pt.in_front(shape, data):
        pts = []
        for m, z in poly:
            zc, r = pt.heights(shape, min(max(m, 0.0), shape.length))
            y = math.asin(max(-1.0, min(1.0, (z - zc) / (r or 1.0)))) * 2 / math.pi
            px, py = pt.project(shape, fit, "fuselage", m / shape.length, y)
            pts.append((px - x0, py - y0))
        if len(pts) >= 3:
            g.polygon(pts, fill=1)
    return np.asarray(img, dtype=bool)


def windows_px(shape: pt.Shape, fit: dict[str, Any], x0: int, y0: int, x1: int, y1: int, rgb: Any = None) -> Any:
    """Which pixels of a box of the photo are cabin windows: the shape's, projected through the fit, and with the box's
    pixels (`rgb`) moved a little to where the photo's windows are darkest (the fit puts them a few pixels off: on
    N547VL a window's height too high, which left them in the lettering's ink)."""
    out = np.zeros((max(0, y1 - y0), max(0, x1 - x0)), dtype=bool)
    w = (load_json(ROOT / fit["shape"]).get("cabin") or {}).get("windows") or {}
    if not w.get("z") or not out.size:
        return out
    half = w.get("width", 0.25) / 2 + 0.04
    rects = []
    for wx in w.get("x", []):
        corners = []
        for m in (wx - half, wx + half):
            zc, r = pt.heights(shape, m)
            for z in (w["z"][0] - 0.04, w["z"][1] + 0.04):
                y = math.asin(max(-1.0, min(1.0, (z - zc) / (r or 1.0)))) * 2 / math.pi
                corners.append(pt.project(shape, fit, "fuselage", m / shape.length, y))
        lx, ty = (int(min(c[i] for c in corners)) - 1 - (x0, y0)[i] for i in (0, 1))
        rx, by = (int(max(c[i] for c in corners)) + 2 - (x0, y0)[i] for i in (0, 1))
        rects.append((lx, ty, rx, by))
    h, wd = out.shape

    def paint(dx: int, dy: int) -> Any:
        m = np.zeros_like(out)
        for lx, ty, rx, by in rects:
            ly, hy, lx2, hx2 = max(0, ty + dy), min(h, by + dy), max(0, lx + dx), min(wd, rx + dx)
            if hy > ly and hx2 > lx2:
                m[ly:hy, lx2:hx2] = True
        return m

    best = (0, 0)
    if rgb is not None and rects:
        lum = np.asarray(rgb, dtype=np.float64).mean(axis=2)
        reach = max(4, int(0.6 * np.median([b - t for _, t, _, b in rects])))
        scores = {}
        for dy in range(-reach, reach + 1):
            for dx in range(-reach // 2, reach // 2 + 1):
                m = paint(dx, dy)
                if m.any():
                    scores[(dx, dy)] = float(lum[m].mean())
        if scores:
            best = min(scores, key=lambda k: scores[k])
    return paint(*best)


def do_mark(req: dict[str, Any]) -> dict[str, Any]:
    """A logo or a title measured off the photo: the person clicks roughly at two opposite corners and names its
    colour; the photo's pixels of that colour in the box give its tight bounds (the clicks if too few are found), and
    those, put into the part's space, give where it is and how big (docs/COORDINATES.md: a logo's center and height,
    a title's baseline's left end, cap height and length)."""
    photo = flipped_file(req["photo"], req.get("side") == "right")
    shape, _ = shape_of(req["shape"])
    fit = req["fit"]
    (ax, ay), (bx, by) = req["clicks"]
    x0, x1, y0, y1 = int(min(ax, bx)), int(max(ax, bx)) + 1, int(min(ay, by)), int(max(ay, by)) + 1
    names = list(req["colours"])
    fixed = None if req.get("exact") else pt.sampled(photo, names, samples_of(req["colours"]))
    tight = (x0, y0, x1, y1)
    found = 0.0
    im = Image.open(photo).convert("RGB")
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(im.width, x1), min(im.height, y1)
    ink = req.get("kind") == "title" and req.get("snug")
    out_ink: dict[str, Any] = {}
    letters_out = None
    # A box the person dragged or resized in Check is theirs as it is: nothing trimmed.
    exact = bool(req.get("exact"))
    if not exact and x1 - x0 > 2 and y1 - y0 > 2 and (ink or (fixed is not None and req.get("color") in names)):
        rgb = np.asarray(im.crop((x0, y0, x1, y1)), dtype=np.float64)
        if ink:
            # Lettering the bench found: its "ink", whatever differs clearly from the paint around it (the box's
            # edge rows), whether or not its colour was named (N547VL's navy titles weren't: the near-black named
            # off its fin took only the letters' shaded edges).
            lab_ = pt.lab_array(rgb)
            edge = np.concatenate([lab_[:2].reshape(-1, 3), lab_[-2:].reshape(-1, 3)])
            ground = np.median(edge, axis=0)
            # Clearly lighter or darker (by 35 in L*), or clearly coloured against it (by 20 in a*b*): lettering, dark
            # on light or light on dark; not the grey rings round windows or a panel line (Ryanair's chrome frames).
            dl = np.abs(lab_[..., 0] - ground[0])
            dc = np.hypot(lab_[..., 1] - ground[1], lab_[..., 2] - ground[2])
            mask = (dl > 35) | (dc > 20)
        else:
            assert fixed is not None  # (the test above: without ink, only with the sampled colours)
            d = np.sqrt(((rgb[:, :, None, :] - fixed[None, None, :, :]) ** 2).sum(-1))
            mask = (np.argmin(d, axis=2) == names.index(req["color"])) & pt.sure_of(d, fixed)
        # The cabin windows aren't paint: dark, they read as a dark title's colour and stretch it along the window row
        # (N547VL's "volaris" ran on over four windows past its "v").
        mask &= ~windows_px(shape, fit, x0, y0, x1, y1, rgb)
        # Nor what stands in front: the near wing and engine (9H-QFO's wing reaches into the corner under RYANAIR).
        mask &= ~in_front_px(shape, fit, x0, y0, x1, y1)
        found = float(mask.mean())
        if mask.sum() >= 20:
            glyphs = letters_of(mask) if req.get("kind") == "title" else None
            if glyphs is not None:
                # Lettering, by its letters (see `letters_of`).
                t0, b0, l0, r0, letters = glyphs
                tight = (x0 + l0, y0 + t0, x0 + r0, y0 + b0)
                if not req.get("snug"):
                    # Lettering the person boxed: its ends are theirs (a wing or an engine may hide some letters,
                    # and the visible ones would make it short); its top and bottom are the letters'.
                    tight = (x0, y0 + t0, x1, y0 + b0)
                if req.get("want_letters"):
                    # For matching a font (see do_find): the letters and what's hidden, cut to them.
                    hidden = windows_px(shape, fit, x0, y0, x1, y1, rgb) | in_front_px(shape, fit, x0, y0, x1, y1)
                    letters_out = (letters[t0:b0, l0:r0], hidden[t0:b0, l0:r0])
                if ink:
                    # Its colour: the letters' own (their pixels only), the lighter half (their shaded edges aside),
                    # and a spot of it to sample by.
                    px_ = rgb[letters]
                    if len(px_) >= 20:
                        lum = px_.mean(axis=1)
                        lit = px_[lum >= np.median(lum)]
                        c = np.median(lit, axis=0)
                        ys_, xs_ = np.nonzero(letters)
                        near = np.argmin(np.linalg.norm(px_ - c, axis=1))
                        out_ink = {"hex": pt.hex_of(c), "at": [int(x0 + xs_[near]), int(y0 + ys_[near])]}
            else:
                # A logo can be all thin lines tapering to points (the harp's tail): only the box's empty margins go,
                # rows and columns with under two pixels of it. What's in the box is the person's call; the box is
                # shown to redo if it's off.
                rows = np.nonzero(mask.sum(axis=1) >= 2)[0]
                cols = np.nonzero(mask.sum(axis=0) >= 2)[0]
                if len(rows) and len(cols):
                    tight = (x0 + int(cols[0]), y0 + int(rows[0]), x0 + int(cols[-1]) + 1, y0 + int(rows[-1]) + 1)
    lft, t, r, b = tight
    cx, cy = (lft + r) / 2, (t + b) / 2
    part, _, _ = pt.part_at(shape, fit, (cx, cy))

    def un(x: float, y: float) -> tuple[float, float]:
        return pt.unproject(shape, fit, part, (x, y))

    top, bottom = un(cx, t)[1], un(cx, b)[1]
    out: dict[str, Any] = {
        "place": part,
        "box": [[lft, t], [r, t], [r, b], [lft, b]],
        "found": round(100 * found),
        "height": round(abs(top - bottom), 3),
        **({"ink": out_ink} if out_ink else {}),
        **({"_letters": letters_out} if letters_out is not None else {}),
    }
    if req.get("kind") == "title":
        left, right = un(lft, b), un(r, b)
        out["at"] = [round(left[0], 4), round(min(top, bottom), 3)]
        out["length"] = round(abs(right[0] - left[0]), 4)
    else:
        mid = un(cx, cy)
        out["at"] = [round(mid[0], 4), round(mid[1], 3)]
    # Its bounds in the part's space: paint read inside a logo is the logo, not paint.
    corners = [un(x, y) for x, y in ((lft, t), (r, t), (r, b), (lft, b))]
    out["bounds"] = [
        min(c[0] for c in corners),
        min(c[1] for c in corners),
        max(c[0] for c in corners),
        max(c[1] for c in corners),
    ]
    return out


def same_edge(a: list[list[float]], b: list[list[float]], within: float = 0.04) -> bool:
    """Whether two traced lines (part space, x ascending) are one painted edge: on the x they share, they're within
    `within` (shares of the half-height: ~4 cm on a narrow-body) of each other on average."""
    xa, ya = np.array([p[0] for p in a]), np.array([p[1] for p in a])
    xb, yb = np.array([p[0] for p in b]), np.array([p[1] for p in b])
    lo, hi = max(xa.min(), xb.min()), min(xa.max(), xb.max())
    if hi - lo < 0.2:
        return False
    xs = np.linspace(lo, hi, 50)
    return float(np.mean(np.abs(np.interp(xs, xa, ya) - np.interp(xs, xb, yb)))) < within


def shared_edges(areas: list[dict[str, Any]]) -> None:
    """A stripe whose bottom edge runs along another area's top edge (gold over a navy lower side) takes that line
    itself: traced twice, the two copies drift and leave a sliver of the base between them."""
    tops = [a["below"] for a in areas if a.get("below")]
    for a in areas:
        if a.get("kind") == "stripe" and a.get("above"):
            for top in tops:
                if top is not a.get("below") and same_edge(a["above"], top):
                    a["above"] = top
                    break


def draft_of(req: dict[str, Any]) -> dict[str, Any]:
    """The new scheme as a file would hold it, from what the workflow gathered."""
    src = req.get("source") or {}
    fields = {"url": src.get("url"), "accessed": date.today().isoformat(), "title": src.get("title")}
    source = {k: v for k, v in {**fields, "note": src.get("note")}.items() if v}
    livery: dict[str, Any] = {
        "$schema": "../../schema/livery.schema.json",
        "id": req["id"],
        "airline": req["airline"],
        "name": req["name"],
        "kind": req.get("kind", "standard"),
        "confidence": "medium",
        "drawnOn": req["shape"],
        "sources": [source],
        "palette": palette_of(req["colours"], paint=True),
    }
    for key in ("engines", "winglets"):
        spec = req.get(key)
        if spec:
            livery[key] = {**spec, "confidence": "medium", "sourceRefs": [0]}
            if spec.get("inletLip") == "bare metal":
                livery["palette"]["lip"] = {"hex": "#C3C7CC", "official": False, "name": "bare metal"}
                livery[key]["inletLip"] = "lip"
    logos, titles = req.get("logos") or [], req.get("titles") or []

    def under_logo(part: str, pts: list[list[float]]) -> bool:
        cx, cy = sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)
        return any(
            lg.get("place") == part
            and lg["bounds"][0] <= cx <= lg["bounds"][2]
            and lg["bounds"][1] <= cy <= lg["bounds"][3]
            for lg in logos
            if lg.get("bounds")
        )

    for part in ("fuselage", "fin"):
        p = (req.get("parts") or {}).get(part) or {}
        if not p.get("base") and not p.get("areas"):
            continue
        p = {**p, "areas": [dict(a) for a in p.get("areas", [])]}
        for a in p["areas"]:
            for key in ("below", "above"):
                if a.get(key) and a[key][0][0] > a[key][-1][0]:
                    a[key] = a[key][::-1]
        shared_edges(p["areas"])
        body: dict[str, Any] = {"base": p["base"]} if p.get("base") else {}
        areas = []
        for a in p.get("areas", []):
            # A stripe needs both its edges: with one it would paint everything under (or over) it.
            if a.get("kind") == "stripe" and not (a.get("below") and a.get("above")):
                continue
            area: dict[str, Any] = {"name": a["name"], "color": a["color"]}
            if a.get("points") and under_logo(part, a["points"]):
                continue
            for key in ("below", "above", "points"):
                pts = a.get(key)
                if pts and len(pts) >= (3 if key == "points" else 2):
                    area[key] = pts[::-1] if key != "points" and pts[0][0] > pts[-1][0] else pts
            if any(k in area for k in ("below", "above", "points")):
                areas.append({**area, "smooth": True, "sourceRefs": [0]})
        if areas:
            body["areas"] = areas
        if part == "fin" and p.get("fillet"):
            body["fillet"] = p["fillet"]
        livery[part] = {**body, "confidence": "medium", "sourceRefs": [0]}
    if logos:
        livery["logos"] = [
            {
                **{
                    k: lg[k]
                    for k in ("mark", "place", "at", "height", "description", "reference", "licensed")
                    if lg.get(k)
                },
                **({"colors": [lg["color"]]} if lg.get("color") else {}),
                "confidence": "medium",
                "sourceRefs": [0],
            }
            for lg in logos
        ]
    if titles:
        livery["titles"] = [
            {
                **{
                    k: t[k]
                    for k in ("text", "place", "at", "height", "length", "color", "registration", "style", "type")
                    if t.get(k)
                },
                "confidence": "medium",
                "sourceRefs": [0],
            }
            for t in titles
        ]
        # A title's colour the photo couldn't match to a brand paint, when the family's title with the same words
        # is in one: that paint (N547VL's navy photographs grey; Volaris's "volaris" is Volaris navy). Not a colour
        # chosen by hand or already a brand's.
        twins = {
            t["text"].lower(): t["colour"]
            for t in do_marks({"airline": req.get("airline", "")})["titles"]
            if t.get("colour")
        }

        for t in titles:
            twin = twins.get(str(t.get("text", "")).lower())
            name = t.get("color")
            c = (req.get("colours") or {}).get(name)
            if twin and c and c.get("paintFrom") not in ("hand", "brand"):
                # One name is one paint, the person's call: a fin named the same colour as the lettering is it.
                livery["palette"][name] = {"hex": twin["hex"].upper(), "official": False, "name": twin["name"]}
    return livery


def renamed_to(livery: Any, colours: dict[str, Any]) -> Any:
    """A scheme with each of its palette's colours renamed to the nearest of the sampled ones, so it can be scored in
    their names."""

    def rgb(h: str) -> tuple[int, ...]:
        return tuple(int(h.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))

    ours = {n: rgb(c["hex"]) for n, c in colours.items()}
    near = {}
    for n, c in (livery.get("palette") or {}).items():
        if isinstance(c, dict) and str(c.get("hex", "")).startswith("#"):
            h = rgb(c["hex"])
            near[n] = min(ours, key=lambda o: sum((a - b) ** 2 for a, b in zip(ours[o], h, strict=True)))

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return near.get(v, v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    out = walk({k: v for k, v in livery.items() if k != "palette"})
    out["palette"] = palette_of(colours)
    return out


def do_draft(req: dict[str, Any]) -> dict[str, Any]:
    """The draft scheme, what validate.py says about it, and how it and the airline's own schemes agree with the
    photo."""
    import validate as v  # jsonschema: only needed here

    ok_airline = re.fullmatch(r"[A-Z0-9]{3}", req.get("airline", ""))
    if not ok_airline or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", req.get("id", "")):
        return {"problems": ["An airline's three-letter ICAO code and an id like 'standard-2024' are needed."]}
    livery = draft_of(req)
    half = [
        a["name"]
        for p in (req.get("parts") or {}).values()
        for a in p.get("areas", [])
        if a.get("kind") == "stripe" and not (a.get("below") and a.get("above"))
    ]
    path = OUT / "drafts" / req["airline"] / f"{req['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(livery, indent=2) + "\n")
    shapes = {s.stem for s in (ROOT / "shapes").glob("*.json")}
    problems, _ = v.check_livery(path, v.schema("livery.schema.json"), load_json(ROOT / "airlines.json"), shapes)
    shape, spath = shape_of(req["shape"])
    side = req.get("side", "left")
    photo = flipped_file(req["photo"], side == "right")
    names, samples = list(req["colours"]), samples_of(req["colours"])

    def scores(lv: Any) -> dict[str, float]:
        out = {}
        for part, _, _ in PARTS:
            if len(names) >= 2 and ((lv.get(part) or {}).get("base") or (lv.get(part) or {}).get("areas")):
                with contextlib.suppress(KeyError, ValueError, IndexError):
                    out[part] = round(pt.agreement(photo, req["fit"], lv, part, names, samples)["percent"], 1)
        return out

    existing = []
    for f in sorted((ROOT / "liveries" / req["airline"]).glob("*.json")):
        old: Any = renamed_to(load_livery(f), req["colours"])
        painted = paint_for(old, type_key(old, load_json(spath)))
        name, kind = old.get("name"), old.get("kind")
        existing.append({"scheme": str(f.relative_to(ROOT)), "name": name, "kind": kind, "score": scores(painted)})
    outl = pt.scheme_outlines(shape, req["fit"], livery, side)  # type: ignore[arg-type]
    return {
        "livery": livery,
        "problems": [p.replace(str(path.relative_to(ROOT)), "draft") for p in problems]
        + [f"{n}: only one edge clicked, left out (go back to Paint to finish it)" for n in half],
        "score": scores(livery),
        "existing": existing,
        "outlines": [{"part": k, "outline": px[:: max(1, len(px) // 400)]} for k, px in outl],
    }


def do_redraw(req: dict[str, Any]) -> dict[str, Any]:
    """The draft redrawn while the person moves its lettering and logos in Check: only the drawing (scores are of the
    paint, which moving a box doesn't change)."""
    if not re.fullmatch(r"[A-Z0-9]{3}", req.get("airline", "")) or not re.fullmatch(
        r"[a-z0-9]+(-[a-z0-9]+)*", req.get("id", "")
    ):
        return {"error": "the draft needs an airline code and an id"}
    livery = draft_of(req)
    path = OUT / "drafts" / req["airline"] / f"{req['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(livery, indent=2) + "\n")
    _, shape = shape_of(req["shape"])
    side = "right" if req.get("side") == "right" else "left"
    return {"livery": livery, "draft": render_svg(path, shape, side, handles=True)}


def render_svg(scheme: Path, shape: Path, side: str, handles: bool = False) -> str:
    """A scheme drawn by the renderer (renderer/dist/cli.js) on a measured shape, as SVG text; with `handles`, where
    each title and logo landed is marked, for Check to move them on the drawing."""
    cmd = ["node", str(ROOT / "renderer/dist/cli.js"), str(scheme), "--view", side, "--shape", str(shape)]
    cmd += ["--handles"] if handles else []
    return subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=ROOT, timeout=60).stdout


def do_compare(req: dict[str, Any]) -> dict[str, Any]:
    """The draft and a scheme from the dataset, both drawn by the renderer on the photo's shape and from its side, to
    be looked at next to the photo (as tools/sheet.py does, but the draft stays in build/, liveries/ untouched)."""
    if req.get("fix"):
        # The Fix flow: its version of a scheme (written by do_check) against the scheme as it is.
        draft = fix_draft(req["fix"])
        req = {**req, "scheme": req["fix"]}
    elif not re.fullmatch(r"[A-Z0-9]{3}", req.get("airline", "")) or not re.fullmatch(
        r"[a-z0-9]+(-[a-z0-9]+)*", req.get("id", "")
    ):
        return {"error": "the draft needs an airline code and an id"}
    else:
        draft = OUT / "drafts" / req["airline"] / f"{req['id']}.json"
    if not draft.is_file():
        return {"error": "no draft yet: press Check first"}
    _, shape = shape_of(req["shape"])
    side = "right" if req.get("side") == "right" else "left"
    out: dict[str, Any] = {"draft": render_svg(draft, shape, side, handles=True), "shape": shape.stem, "side": side}
    if req.get("scheme"):
        out["existing"] = render_svg(scheme_file(req["scheme"]), shape, side)
    return out


def thumb(rel: str) -> bytes:
    with _lock:
        if rel in _thumbs:
            return _thumbs[rel]
    im = Image.open(photo_path(rel)).convert("RGB")
    im.thumbnail((360, 240))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    with _lock:
        _thumbs[rel] = buf.getvalue()
    return buf.getvalue()


def do_upload(name: str, data: bytes) -> dict[str, Any]:
    """A photo dropped on the page, into build/bench/inbox/dropped/. It must open as an image."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem)[:80] or "photo"
    try:
        im = Image.open(io.BytesIO(data))
        im.verify()
        fmt = (im.format or "JPEG").lower()
    except OSError as e:
        raise ValueError(f"not an image: {name}") from e
    suffix = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt, ".jpg")
    out = INBOX / "dropped" / f"{stem}{suffix}"
    out.parent.mkdir(parents=True, exist_ok=True)
    k = 1
    while out.exists():
        out = out.with_name(f"{stem}-{k}{suffix}")
        k += 1
    out.write_bytes(data)
    return {"saved": str(out.relative_to(ROOT))}


def do_fetch(req: dict[str, Any]) -> dict[str, Any]:
    """Photos from Wikimedia Commons into the inbox, with their licenses (tools/photos.py: a registration, a category or
    a file), each folder with its credits.tsv so the scheme's source is filled in."""
    query = str(req.get("query", "")).strip()
    count = max(1, min(int(req.get("count", 6)), 20))
    if not query or len(query) > 200 or any(c in query for c in "\n\r"):
        return {"error": "a registration (EI-IGK), a Commons category or a File: name"}
    before = {p: p.stat().st_mtime for p in (BUILD / "photos").glob("*/credits.tsv")}
    cmd = [sys.executable, "-I", str(ROOT / "tools/photos.py"), query, str(count)]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=180)
    changed = [p for p in (BUILD / "photos").glob("*/credits.tsv") if before.get(p) != p.stat().st_mtime]
    copied = 0
    for credits in changed:
        dest = INBOX / credits.parent.name
        dest.mkdir(parents=True, exist_ok=True)
        for f in credits.parent.iterdir():
            if f.is_file() and (f.suffix.lower() in IMAGE_SUFFIXES or f.name == "credits.tsv"):
                shutil.copy2(f, dest / f.name)
                copied += f.suffix.lower() in IMAGE_SUFFIXES
    return {
        "message": (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr) else "",
        "added": copied,
    }


def do_write(req: dict[str, Any]) -> dict[str, Any]:
    """The draft into liveries/<airline>/<id>.json (never over a scheme that's there), then validate.py on it all."""
    livery = req["livery"]
    if not re.fullmatch(r"[A-Z0-9]{3}", livery.get("airline", "")) or not re.fullmatch(
        r"[a-z0-9]+(-[a-z0-9]+)*", livery.get("id", "")
    ):
        return {"error": "the draft needs an airline code and an id"}
    path = ROOT / "liveries" / livery["airline"] / f"{livery['id']}.json"
    if path.exists():
        return {"error": f"{path.relative_to(ROOT)} already exists: choose another id"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(livery, indent=2) + "\n")
    if req.get("photo") and req.get("scheme"):
        sess = session_folder(req["scheme"]) / f"{Path(req['photo']).stem}.json"
        rec = json.loads(sess.read_text()) if sess.is_file() else {"photo": req["photo"]}
        rec["written"] = str(path.relative_to(ROOT))
        sess.parent.mkdir(parents=True, exist_ok=True)
        sess.write_text(json.dumps(rec, indent=1) + "\n")
    cmd = [sys.executable, "-I", str(ROOT / "tools/validate.py")]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out = (r.stdout + r.stderr).strip()[-2000:]
    return {"written": str(path.relative_to(ROOT)), "validate": out, "ok": r.returncode == 0}


API = {
    "scheme": do_scheme,
    "meta": do_meta,
    "fetch": do_fetch,
    "project": do_project,
    "fields": do_fields,
    "autoread": do_autoread,
    "parts": do_parts,
    "paint": do_paint,
    "draft": do_draft,
    "redraw": do_redraw,
    "finjoin": do_finjoin,
    "compare": do_compare,
    "marks": do_marks,
    "mark": do_mark,
    "find": do_find,
    "write": do_write,
    "shape": do_shape,
    "guide": do_guide,
    "check": do_check,
    "fit": do_fit,
    "trace": do_trace,
    "probe": do_probe,
    "overlay": do_overlay,
    "sample": do_sample,
    "save": do_save,
    "load": do_load,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        pass

    def send(self, body: bytes, kind: str, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path == "/":
                self.send(PAGE.encode(), "text/html; charset=utf-8")
            elif u.path == "/api/list":
                self.send(json.dumps(listing()).encode(), "application/json")
            elif u.path == "/fonts.css":
                import fontmatch

                self.send(fontmatch.css().encode(), "text/css; charset=utf-8")
            elif u.path.startswith("/font/"):
                # The open fonts in build/fonts, for the page to draw lettering with: only files under that folder.
                fonts = (BUILD / "fonts").resolve()
                f = (fonts / urllib.parse.unquote(u.path.removeprefix("/font/"))).resolve()
                if fonts not in f.parents or f.suffix.lower() not in (".ttf", ".otf") or not f.is_file():
                    raise ValueError("not a font in build/fonts")
                self.send(f.read_bytes(), "font/ttf")
            elif u.path == "/thumb":
                self.send(thumb(q["path"]), "image/jpeg")
            elif u.path == "/photo":
                buf = io.BytesIO()
                image(q["path"], q.get("side") == "right").save(buf, "JPEG", quality=92)
                self.send(buf.getvalue(), "image/jpeg")
            else:
                self.send(b"not found", "text/plain", 404)
        except (ValueError, KeyError, OSError) as e:
            self.send(str(e).encode(), "text/plain", 400)

    def do_POST(self) -> None:
        name = self.path.removeprefix("/api/")
        if name == "upload":
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n > 40_000_000:
                    raise ValueError("too big: 40 MB at most")
                fname = urllib.parse.unquote(self.headers.get("X-Filename", "photo.jpg"))
                self.send(json.dumps(do_upload(fname, self.rfile.read(n))).encode(), "application/json")
            except ValueError as e:
                self.send(json.dumps({"error": str(e)}).encode(), "application/json", 400)
            return
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if "photo" in req:
                photo_path(req["photo"])
            self.send(json.dumps(API[name](req)).encode(), "application/json")
        except (ValueError, KeyError, OSError, SystemExit, ZeroDivisionError, subprocess.SubprocessError) as e:
            self.send(json.dumps({"error": str(e)}).encode(), "application/json", 400)


PAGE = (
    (Path(__file__).resolve().parent / "bench.html").read_text()
    if (Path(__file__).resolve().parent / "bench.html").exists()
    else ""
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8740)
    a = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"the bench: http://127.0.0.1:{a.port}  (ctrl-c to stop)")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
