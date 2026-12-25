"""Measure a scheme's paint edges off a photo, on the type's measured shape (shapes/<type>.json, docs/SHAPES.md),
instead of placing points by eye: line the photo up with the shape, then follow each colour boundary between a few
points placed on it. What comes out is an area's points in its part's space, dense enough to draw as a curve
(`"smooth": true`, docs/COORDINATES.md), and a picture of the scheme's areas over the photo to check them.

  align   PHOTO SHAPE OUT.json nose=X,Y tail=X,Y fin-tip=X,Y [fin-root=X,Y crown@M=X,Y belly@M=X,Y window@M=X,Y]
          [door-fwd=X,Y door-aft=X,Y] [camera=below|above]
          Fits the photo to the shape from three or more landmarks, in the photo's pixels (the left side, nose to the
          left; flip a right-side photo first). Writes the fit and OUT.png: the shape's outline over the photo.
          Landmarks: nose (the nose tip), tail (the tail cone's end, halfway up), fin-tip (the fin's top trailing
          corner), fin-root (where the fin's leading edge meets the crown), crown@M and belly@M (the top and bottom
          of the fuselage M meters back from the nose, wherever they're in view: give one of each, so the fit has
          the fuselage's height); window@M, the middle of a cabin window about M meters back (two of them, fore and
          aft: the window line pins the camera's angle; any shape with a window height, cabin.windows.z, takes them:
          on shapes/B738.json the windows' spacing is estimated but their height is measured). camera: whether the photo
          looks up at the aircraft (from the ground, the default) or down on it (from a terminal or garage roof):
          the outlines show how far off level the camera is, not which way, and the wrong way shifts every paint
          edge up or down the fuselage. Look at the photo: is the top of the wing or the fuselage in view?
          door-fwd, door-aft: the middle of the forward and aft passenger doors on this side. Give them whenever
          they're in view: they're on the fuselage's side at heights the shape knows, so they fix the camera's
          angle (which way and how far) far better than outlines, which hardly change near level.
  trace   PHOTO FIT.json PART X,Y X,Y! X,Y ...
          Follows the strongest colour boundary between the points (photo pixels; `!` marks a real corner) and
          prints the line as [x, y] points in PART's space (fuselage or fin), thinned to 3 cm, corners as [x, y, 1].
          A point at the part's edge (the crown, the belly, the nose) snaps there.
  probe   FIT.json X,Y [X,Y ...] [--part fuselage|fin]
          Where photo pixels are on the aircraft: each as its part (the fin above the fuselage's outline, else the
          fuselage) and its (x, y) in that part's space, with meters back from the nose and up from the centerline.
          For reading off a title's ends, a logo's middle or a band's edge without tracing it.
  overlay PHOTO FIT.json SCHEME.json OUT.png [--side right]
          Draws the scheme's fuselage and fin areas, as the renderer would place them, over the photo: the left
          side's areas, or with --side right the right side's, on a right-side photo flipped nose-left (as align).
          A scheme with paint for the fit's type (`types`) is drawn with it, as the renderer does (and in score).
  fields  PHOTO FIT.json SCHEME.json --colors a,b,c [--part fin] [--min 0.5] [--hide X0,Y0,X1,Y1] [--png OUT.png]
          The part's major colour fields straight off the photo, for art liveries only (on stripes and cheatlines
          it copies the photo's noise and loses thin lines: use trace there): every sample takes the
          nearest of the named palette colours, fields under --min meters merge into their surroundings, and
          each field is printed as a smooth area (largest first), with the commonest colour as the base. Point at
          a spot of each colour in this photo (--sample NAME=X,Y, repeatable) so its light can't confuse them. What the
          photo doesn't show (behind --hide boxes, or the crown from below) is filled from its neighbours. Each row
          round the part is measured against its own white, since light falls off round the fuselage.
  score   PHOTO FIT.json SCHEME.json --colors a,b,c [--part fin] [--hide ...] [--png OUT.png]
          How much of the part the photo shows agrees with the scheme's colours there: a number to compare a
          scheme's versions by, and a map of where they differ (green agrees, red doesn't, grey unseen). Samples
          that match none of the colours well (windows, titles, shadow) don't count. Judge on a photo the version
          wasn't traced from, and look at the render too: a version that copies the photo's noise can score well.

The fit is a perspective one (four or more landmarks), so a camera a little below or ahead is taken out, but the
aircraft is treated as flat: pick the most side-on photo and check the overlay; edges near the belly and crown,
which curve away from the camera, are the least certain. Needs the `photos` dependency group
(numpy, pillow). Usage: .venv/bin/python -I tools/photo_trace.py align|trace|probe|overlay|fields|score ..."""

import argparse
import heapq
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import itertools
from collections.abc import Sequence

from common import area_polygon, fuselage_polygon, load_json, load_livery, paint_for, thin, type_key
from shapes import Livery

XY = tuple[float, float]
Line = list[list[float]]
WORK = 2000  # the working image's width in pixels: the boundary search runs on the photo scaled to this


# The measured shape, in meters: x back from the nose, z up from the fuselage centerline.


def at(line: Line, a: float) -> float:
    """b at a along a line of [a, b] (sorted here), held level beyond its ends."""
    pts = sorted(line, key=lambda p: p[0])
    if a <= pts[0][0]:
        return pts[0][1]
    for p, q in itertools.pairwise(pts):
        if a <= q[0]:
            return q[1] if q[0] == p[0] else p[1] + (q[1] - p[1]) * (a - p[0]) / (q[0] - p[0])
    return pts[-1][1]


class Shape:
    def __init__(self, data: dict[str, Any]) -> None:
        f = data["fuselage"]
        self.length: float = f["length"]
        self.crown: Line = f["crown"]
        self.belly: Line = f["belly"]
        w = data.get("cabin", {}).get("windows", {})
        self.window_z: float | None = (w["z"][0] + w["z"][1]) / 2 if "z" in w else None
        # Passenger doors' centres: measured from the drawings, on the fuselage's side, so they pin the camera.
        doors = [d for d in data.get("cabin", {}).get("doors", []) if d["kind"] == "door"]
        doors.sort(key=lambda d: d["x"][0])
        self.doors: dict[str, XY] = {}
        if doors:
            for name, d in (("door-fwd", doors[0]), ("door-aft", doors[-1])):
                self.doors[name] = ((d["x"][0] + d["x"][1]) / 2, (d["z"][0] + d["z"][1]) / 2)
        fin = data["fin"]
        self.fin_leading: Line = [[z, x] for x, z in fin["leading"]]  # x at each height
        self.fin_trailing: Line = [[z, x] for x, z in fin["trailing"]]
        self.fin_root: float = fin["leading"][0][1]
        self.fin_tip: float = max(z for _, z in fin["leading"] + fin["trailing"])
        self.landmarks: dict[str, XY] = {
            "nose": (0.0, (at(self.crown, 0) + at(self.belly, 0)) / 2),
            "tail": (self.length, (at(self.crown, self.length) + at(self.belly, self.length)) / 2),
            "fin-tip": (fin["trailing"][-1][0], fin["trailing"][-1][1]),
            "fin-root": (fin["leading"][0][0], fin["leading"][0][1]),
        }

    def fuselage_to_m(self, x: float, y: float) -> XY:
        m = min(max(x, 0.0), 1.0) * self.length
        c, b = at(self.crown, m), at(self.belly, m)
        return m, (c + b) / 2 + (c - b) / 2 * math.sin(min(max(y, -1.0), 1.0) * math.pi / 2)

    def m_to_fuselage(self, m: float, z: float) -> XY:
        c, b = at(self.crown, m), at(self.belly, m)
        r = (c - b) / 2 or 1.0
        return m / self.length, math.asin(min(max((z - (c + b) / 2) / r, -1.0), 1.0)) * 2 / math.pi

    def fin_to_m(self, x: float, y: float) -> XY:
        z = self.fin_root + y * (self.fin_tip - self.fin_root)
        lead, trail = at(self.fin_leading, z), at(self.fin_trailing, z)
        return lead + x * (trail - lead), z

    def m_to_fin(self, m: float, z: float) -> XY:
        lead, trail = at(self.fin_leading, z), at(self.fin_trailing, z)
        return (m - lead) / ((trail - lead) or 1.0), (z - self.fin_root) / (self.fin_tip - self.fin_root)


# The fit. A photo from the ground looks up at the aircraft: seen from φ below its side, a vertical surface (the fin)
# is foreshortened by cos φ, and the round fuselage shows more of its underside: a point θ up round it from the
# side's middle (fuselage y = θ / 90°) is drawn at zc·cos φ + r·sin(θ + φ), its silhouette at zc·cos φ ± r. In
# that frame (x along, v up) the photo is an affine map. φ is found by trying angles; the map by least squares.


def heights(shape: Shape, m: float) -> tuple[float, float]:
    """The cross-section's center and radius at m meters back."""
    c, b = at(shape.crown, m), at(shape.belly, m)
    return (c + b) / 2, (c - b) / 2


def view_v(shape: Shape, phi: float, kind: str, m: float, z: float) -> float:
    """Height in the photo's frame (before the affine map) of a landmark or point."""
    zc, r = heights(shape, m)
    if kind == "crown":
        return zc * math.cos(phi) + r
    if kind == "belly":
        return zc * math.cos(phi) - r
    if kind == "surface":
        # On the near side's surface at the window line: θ up round the fuselage from its middle.
        theta = math.asin(min(max((z - zc) / r, -1.0), 1.0))
        return zc * math.cos(phi) + r * math.sin(theta + phi)
    return z * math.cos(phi)  # on the centerline plane: nose, tail, the fin


def affine(rows: list[tuple[float, float]], px: list[XY]) -> tuple[list[float], float]:
    """Least-squares affine map from (x, v) to pixels, and its rms error."""
    a = np.array([[x, v, 1.0] for x, v in rows])
    r1, res1 = np.linalg.lstsq(a, np.array([p[0] for p in px]), rcond=None)[:2]
    r2, res2 = np.linalg.lstsq(a, np.array([p[1] for p in px]), rcond=None)[:2]
    err = math.sqrt((float(np.sum(res1)) + float(np.sum(res2))) / max(len(px), 1))
    return [*(float(v) for v in r1), *(float(v) for v in r2)], err


def fit(shape: Shape, marks: list[tuple[str, XY, XY]], camera: str) -> dict[str, Any]:
    """{phi: radians, affine: [6]} for landmarks (kind, (m, z), pixel). Outlines and the fin say how far the camera
    is off the side's level but not which way (cos φ is the same either side): `camera` says, above or below."""
    best: tuple[float, float, list[float]] | None = None
    for deg in range(0, 81) if camera == "below" else range(0, -81, -1):
        phi = math.radians(deg)
        rows = [(m, view_v(shape, phi, kind, m, z)) for kind, (m, z), _ in marks]
        t, err = affine(rows, [p for _, _, p in marks])
        if best is None or err < best[0]:
            best = (err, phi, t)
    assert best
    return {"phi": best[1], "affine": best[2]}


def to_px(f: dict[str, Any], x: float, v: float) -> XY:
    t = f["affine"]
    return t[0] * x + t[1] * v + t[2], t[3] * x + t[4] * v + t[5]


def to_xv(f: dict[str, Any], p: XY) -> XY:
    a, b, c, d, e, g = f["affine"]
    det = a * e - b * d
    x, y = p[0] - c, p[1] - g
    return (e * x - b * y) / det, (a * y - d * x) / det


def project(shape: Shape, f: dict[str, Any], part: str, x: float, y: float) -> XY:
    """A point in a part's space to the photo's pixels."""
    phi = f["phi"]
    if part == "fuselage":
        m = min(max(x, 0.0), 1.0) * shape.length
        zc, r = heights(shape, m)
        return to_px(f, m, zc * math.cos(phi) + r * math.sin(min(max(y, -1.0), 1.0) * math.pi / 2 + phi))
    m, z = shape.fin_to_m(x, y)
    return to_px(f, m, z * math.cos(phi))


def unproject(shape: Shape, f: dict[str, Any], part: str, p: XY) -> XY:
    """The photo's pixels to a point in a part's space."""
    phi = f["phi"]
    m, v = to_xv(f, p)
    if part == "fuselage":
        zc, r = heights(shape, m)
        s = min(max((v - zc * math.cos(phi)) / (r or 1.0), -1.0), 1.0)
        # Past the silhouette asin(s) - φ runs beyond ±90°: clamp to the crown's or the belly's centerline.
        return m / shape.length, min(max((math.asin(s) - phi) * 2 / math.pi, -1.0), 1.0)
    return shape.m_to_fin(m, v / math.cos(phi))


def outlines(shape: Shape, f: dict[str, Any]) -> list[list[XY]]:
    """The fuselage's silhouette and the fin's outline, in the photo's pixels."""
    phi = f["phi"]
    top, bottom = [], []
    for i in range(201):
        m = shape.length * i / 200
        zc, r = heights(shape, m)
        top.append(to_px(f, m, zc * math.cos(phi) + r))
        bottom.append(to_px(f, m, zc * math.cos(phi) - r))
    fin = [project(shape, f, "fin", 0, i / 50) for i in range(51)]
    fin += [project(shape, f, "fin", 1, i / 50) for i in range(50, -1, -1)]
    return [top + bottom[::-1], fin]


def landmark_marks(shape: Shape, marks: dict[str, XY], shape_path: Path | None = None) -> list[tuple[str, XY, XY]]:
    """Named landmarks placed in the photo (nose, tail, fin-tip, fin-root, door-fwd, door-aft, crown@M, belly@M,
    window@M) as (kind, (m, z) on the shape, pixel), for `fit`."""

    def landmark(name: str) -> XY:
        """A named landmark; crown@M / belly@M, the top or bottom of the fuselage M meters from the nose; window@M,
        the middle of a cabin window there."""
        if "@" in name:
            edge, meters = name.split("@")
            if edge == "window":
                if shape.window_z is None:
                    raise SystemExit(
                        f"{shape_path or 'the shape'} has no cabin window height (cabin.windows.z): no window@ here"
                    )
                return float(meters), shape.window_z
            return float(meters), at(shape.crown if edge == "crown" else shape.belly, float(meters))
        if name in shape.doors:
            return shape.doors[name]
        return shape.landmarks[name]

    marks3: list[tuple[str, XY, XY]] = []
    for k, px in marks.items():
        kind = k.split("@")[0] if "@" in k else "surface" if k.startswith("door") else "plane"
        kind = "surface" if kind == "window" else kind
        marks3.append((kind, landmark(k), px))
    return marks3


def align(args: list[str]) -> None:
    photo, shape_path, out = Path(args[0]), Path(args[1]), Path(args[2])
    shape = Shape(load_json(shape_path))
    marks = dict(a.split("=", 1) for a in args[3:])
    camera = marks.pop("camera", "below")
    if camera not in ("above", "below"):
        raise SystemExit("camera=above or camera=below")
    marks3 = landmark_marks(
        shape, {k: (float(v.split(",")[0]), float(v.split(",")[1])) for k, v in marks.items()}, shape_path
    )
    if len(marks3) < 4:
        raise SystemExit("align needs four or more landmarks (with a crown@ and a belly@ among them)")
    f = fit(shape, marks3, camera)
    for kind, (m, z), p in marks3:
        q = to_px(f, m, view_v(shape, f["phi"], kind, m, z))
        print(
            f"{kind} {m:.1f} m: placed {p[0]:.0f},{p[1]:.0f}"
            f"  fitted {q[0]:.0f},{q[1]:.0f}  off {math.dist(p, q):.0f} px"
        )
    deg = math.degrees(f["phi"])
    print(f"camera {abs(deg):.0f}° {'below' if deg >= 0 else 'above'} the aircraft's side")
    out.write_text(json.dumps({"photo": str(photo), "shape": str(shape_path), **f, "landmarks": marks}) + "\n")
    im = Image.open(photo).convert("RGB")
    g = ImageDraw.Draw(im)
    w = max(2, im.width // 600)
    for line in outlines(shape, f):
        g.line(line, fill=(255, 40, 40), width=w)
    im.save(out.with_suffix(".png"))
    print(f"fit → {out}; outline over the photo → {out.with_suffix('.png')}")


# Tracing: the cheapest path between two points through the photo, cheap along strong colour edges.


def edge_cost(im: Image.Image) -> npt.NDArray[np.float64]:
    """Per pixel: cheap on a strong colour boundary, dear on flat colour."""
    a = np.asarray(im.convert("RGB"), dtype=np.float64)
    gx = np.zeros(a.shape[:2])
    gy = np.zeros(a.shape[:2])
    for ch in range(3):
        c = a[:, :, ch]
        gx[:, 1:-1] = np.maximum(gx[:, 1:-1], np.abs(c[:, 2:] - c[:, :-2]))
        gy[1:-1, :] = np.maximum(gy[1:-1, :], np.abs(c[2:, :] - c[:-2, :]))
    g = np.hypot(gx, gy)
    g = g / (np.percentile(g, 99.5) or 1.0)
    return np.asarray(0.02 + (1.0 - np.clip(g, 0.0, 1.0)) ** 2, dtype=np.float64)


def route(cost: npt.NDArray[np.float64], a: tuple[int, int], b: tuple[int, int], pad: int = 40) -> list[XY]:
    """Cheapest 8-connected path from a to b (x, y), searched in their box grown by pad."""
    h, w = cost.shape
    x0, x1 = max(0, min(a[0], b[0]) - pad), min(w, max(a[0], b[0]) + pad + 1)
    y0, y1 = max(0, min(a[1], b[1]) - pad), min(h, max(a[1], b[1]) + pad + 1)
    c = cost[y0:y1, x0:x1]
    hh, ww = c.shape
    dist = np.full((hh, ww), np.inf)
    prev = np.full((hh, ww), -1, dtype=np.int64)
    sx, sy, tx, ty = a[0] - x0, a[1] - y0, b[0] - x0, b[1] - y0
    dist[sy, sx] = 0.0
    queue: list[tuple[float, int, int]] = [(0.0, sy, sx)]
    steps = [(-1, -1, 1.414), (-1, 0, 1.0), (-1, 1, 1.414), (0, -1, 1.0), (0, 1, 1.0), (1, -1, 1.414), (1, 0, 1.0)]
    steps.append((1, 1, 1.414))
    while queue:
        d, y, x = heapq.heappop(queue)
        if (y, x) == (ty, tx):
            break
        if d > dist[y, x]:
            continue
        for dy, dx, s in steps:
            ny, nx = y + dy, x + dx
            if 0 <= ny < hh and 0 <= nx < ww:
                nd = d + s * float(c[ny, nx])
                if nd < dist[ny, nx]:
                    dist[ny, nx] = nd
                    prev[ny, nx] = y * ww + x
                    heapq.heappush(queue, (nd, ny, nx))
    path: list[XY] = []
    k = ty * ww + tx
    while k >= 0:
        y, x = divmod(int(k), ww)
        path.append((float(x + x0), float(y + y0)))
        if (y, x) == (sy, sx):
            break
        k = int(prev[y, x])
    return path[::-1]


def work_cost(im: Image.Image) -> tuple[npt.NDArray[np.float64], float]:
    """The edge cost of the photo scaled to WORK pixels wide, and that scale."""
    k = WORK / im.width
    return edge_cost(im.resize((WORK, round(im.height * k)))), k


def trace(args: list[str]) -> None:
    photo, part = Path(args[0]), args[2]
    fitted = json.loads(Path(args[1]).read_text())
    shape = Shape(load_json(Path(fitted["shape"])))
    cost, k = work_cost(Image.open(photo))
    anchors: list[tuple[XY, bool]] = []
    for a in args[3:]:
        corner = a.endswith("!")
        x, y = (float(v) for v in a.rstrip("!").split(","))
        anchors.append(((x, y), corner))
    print(json.dumps(trace_points(shape, fitted, part, cost, k, anchors)[1]))


def trace_points(
    shape: Shape,
    fitted: dict[str, Any],
    part: str,
    cost: npt.NDArray[np.float64],
    k: float,
    anchors: Sequence[tuple[Any, ...]],
    wander: float | None = None,
    smooth_px: int = 0,
    thin_m: float = 0.03,
    clean: bool = False,
    corridor_m: float | None = None,
) -> tuple[list[XY], list[list[float]], list[bool]]:
    """The line through anchors (photo pixels, each with whether it's a corner, and optionally whether the stretch
    to it is straight) along the strongest colour edges: as photo pixels, as points in the part's space thinned to
    `thin_m` (corners as [x, y, 1]), and which stretches were drawn straight.

    `wander`: a stretch whose path strays from the straight line between its ends by more than this share of its
    length (a wing, a door or an engine in front of the paint, whose own edges are stronger) is drawn straight
    instead. `smooth_px`: the path is evened out over this many working pixels either side before it's thinned, so
    the line is the paint's curve, not each pixel's step. `clean`: the line is one smooth paint line (a split or a
    stripe's edge, not an outline with corners): points that jump off its own trend (onto a door's or a wing's edge)
    are dropped and the rest evened out, in meters (`clean_line`); the photo path returned is the cleaned line's.
    `corridor_m`: the clicks are on the paint, so a smooth curve through them (`through`) is the line's first guess;
    the snapped path may move off it by this much at most, and a stretch that tries to go further (round a wing, a
    door, an engine) follows the curve instead. Such stretches are the ones reported as straight."""
    path_px: list[XY] = []
    corners: list[int] = []
    straight: list[bool] = []
    tol = None
    if corridor_m is not None:
        t = fitted["affine"]
        tol = max(corridor_m * math.hypot(t[0], t[3]), 2.0)  # meters to photo pixels along the fuselage
    for i, (a, b) in enumerate(itertools.pairwise(anchors)):
        p: XY = a[0]
        q: XY = b[0]
        corner = bool(a[1])
        flat = bool(b[2]) if len(b) > 2 else False
        seg: list[XY] = []
        if not flat:
            seg = [
                (x / k, y / k)
                for x, y in route(cost, (round(p[0] * k), round(p[1] * k)), (round(q[0] * k), round(q[1] * k)))
            ]
            chord = math.dist(p, q)
            if wander is not None and chord > 0:
                ux, uy = (q[0] - p[0]) / chord, (q[1] - p[1]) / chord
                off = max(abs((x - p[0]) * uy - (y - p[1]) * ux) for x, y in seg)
                flat = off > max(wander * chord, 4 / k)
        if tol is not None:
            guide = through(anchors, i, max(8, round(math.dist(p, q) * k)))
            if flat:
                seg = guide
            else:
                seg, far = kept_near(seg, guide, tol)
                if far:
                    seg, flat = guide, True
        elif flat:
            n = max(2, round(math.dist(p, q) * k))
            seg = [(p[0] + (q[0] - p[0]) * s / n, p[1] + (q[1] - p[1]) * s / n) for s in range(n + 1)]
        straight.append(flat)
        if corner or i == 0:
            corners.append(len(path_px))
        path_px += seg if not path_px else seg[1:]
    if anchors[-1][1]:
        corners.append(len(path_px) - 1)
    if smooth_px > 0 and len(path_px) > 2:
        path_px = smoothed(path_px, sorted({0, *corners, len(path_px) - 1}), smooth_px)
    to_meters = shape.fuselage_to_m if part == "fuselage" else shape.fin_to_m
    pts = [unproject(shape, fitted, part, p) for p in path_px]
    if clean and len(pts) > 4:
        from_meters = shape.m_to_fuselage if part == "fuselage" else shape.m_to_fin
        tail = shape.length if part == "fuselage" else None
        pts = [from_meters(*m) for m in clean_line([to_meters(*p) for p in pts], tail)]
        path_px = [project(shape, fitted, part, x, y) for x, y in pts]
        corners = []
    # Thin in meters, each stretch between corners on its own so the corners stay.
    bounds = sorted({0, *corners, len(pts) - 1})
    out: list[list[float]] = []
    for s, e in itertools.pairwise(bounds):
        stretch = [to_meters(*p) for p in pts[s : e + 1]]
        kept = thin(stretch, thin_m)
        idx = [s + stretch.index(m) for m in kept]
        for j in idx if not out else idx[1:]:
            x, y = pts[j]
            lo, hi = (-1.0, 1.0) if part == "fuselage" else (0.0, 1.0)
            x, y = min(max(x, 0.0), 1.0), min(max(y, lo), hi)
            if abs(y - hi) < 0.03:
                y = hi
            if abs(y - lo) < 0.03:
                y = lo
            point = [round(x, 4), round(y, 4)]
            out.append([*point, 1] if j in corners and lo < y < hi and 0 < x < 1 else point)
    return path_px, out, straight


def through(anchors: Sequence[tuple[Any, ...]], i: int, n: int) -> list[XY]:
    """The stretch from anchor i to i + 1 of a smooth curve through all the anchors (Catmull-Rom; a corner, marked
    as such, bends sharply), in n + 1 points."""
    pts = [a[0] for a in anchors]
    p1, p2 = pts[i], pts[i + 1]
    p0 = pts[i - 1] if i > 0 and not anchors[i][1] else p1
    p3 = pts[i + 2] if i + 2 < len(pts) and not anchors[i + 1][1] else p2
    out = []
    for s in range(n + 1):
        u = s / n
        u2, u3 = u * u, u * u * u
        out.append(
            tuple(
                0.5
                * (
                    2 * p1[c]
                    + (-p0[c] + p2[c]) * u
                    + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * u2
                    + (-p0[c] + 3 * p1[c] - 3 * p2[c] + p3[c]) * u3
                )
                for c in (0, 1)
            )
        )
    return out


def kept_near(seg: list[XY], guide: list[XY], tol: float) -> tuple[list[XY], bool]:
    """The snapped path held within tol of the guide curve (each point pulled back to it where it strays), and
    whether it tried to go well beyond (three times tol: round something in front of the paint)."""
    g = np.array(guide)
    out, far = [], False
    for x, y in seg:
        d = np.hypot(g[:, 0] - x, g[:, 1] - y)
        j = int(np.argmin(d))
        if d[j] > 3 * tol:
            far = True
        if d[j] > tol:
            gx, gy = g[j]
            x, y = gx + (x - gx) * tol / d[j], gy + (y - gy) * tol / d[j]
        out.append((float(x), float(y)))
    return out, far


def clean_line(m: list[XY], tail_m: float | None = None, lam: float = 400.0, step: float = 0.1) -> list[XY]:
    """A paint line in meters (back, up), as paint lines are: one smooth curve along the fuselage.

    The steep ends (the line rising off the belly behind the nose, |dz/dx| over 1) are kept as traced. Between them
    the line is sampled every `step` meters and fitted as one smooth curve (a Whittaker smoother, stiffness `lam`),
    four times over, each time trusting less the points far off it, so a door's or the wing's edge that got in is
    ignored, not averaged in. With `tail_m` (the fuselage's length), a line that ends within 1.5 m of the tail is
    carried on to it at its last slope: paint runs to the end, a click a little short of it doesn't stop it."""
    pts = np.array(m, dtype=np.float64)
    # Keep only forward progress: a path that doubles back (round something) isn't the paint.
    fwd = [0]
    for i in range(1, len(pts)):
        if pts[i, 0] > pts[fwd[-1], 0] + 1e-6 or (
            abs(pts[i, 1] - pts[fwd[-1], 1]) > 0.05 and pts[i, 0] >= pts[fwd[-1], 0]
        ):
            fwd.append(i)
    pts = pts[fwd]
    if len(pts) < 6:
        return [(float(a), float(b)) for a, b in pts]

    # Steep: the line's direction over the next (or last) 30 cm of it is more than 45° off level.
    along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])

    def steep(i: int, ahead: bool) -> bool:
        j = int(np.searchsorted(along, along[i] + 0.3)) if ahead else int(np.searchsorted(along, along[i] - 0.3))
        j = min(max(j, 0), len(pts) - 1)
        dx, dz = abs(pts[j, 0] - pts[i, 0]), abs(pts[j, 1] - pts[i, 1])
        return bool(dz > dx)

    a = 0
    while a < len(pts) - 3 and steep(a, True):
        a += 1
    b = len(pts) - 1
    while b > a + 3 and steep(b, False):
        b -= 1
    head, body, tail = pts[: a + 1], pts[a : b + 1], pts[b:]
    xs = np.arange(body[0, 0], body[-1, 0] + step / 2, step)
    zs = np.interp(xs, body[:, 0], body[:, 1])
    n = len(xs)
    if n >= 5:
        d2 = np.diff(np.eye(n), 2, axis=0)
        pen = lam * d2.T @ d2
        w = np.ones(n)
        for _ in range(4):
            fit = np.linalg.solve(np.diag(w) + pen, w * zs)
            res = np.abs(zs - fit)
            w = np.where(res < 0.04, 1.0, np.where(res < 0.2, 0.04 / np.maximum(res, 1e-9), 0.0))
        zs = fit
    out = [*map(tuple, head[:-1]), *zip(xs, zs, strict=True), *map(tuple, tail[1:])]
    if tail_m is not None and len(tail) <= 1 and tail_m - xs[-1] < 1.5 and n >= 5:
        # On at the slope of the last 1.5 m (a straight line fitted to it), not of the last few points.
        last = xs >= xs[-1] - 1.5
        slope = float(np.polyfit(xs[last], zs[last], 1)[0]) if last.sum() >= 3 else 0.0
        out.append((tail_m, float(zs[-1] + slope * (tail_m - xs[-1]))))
    return [(float(x), float(z)) for x, z in out]


def smoothed(path: list[XY], keep: list[int], r: int) -> list[XY]:
    """The path evened out: each point the mean of those within r either side, within its stretch between the kept
    points (corners and ends), which stay where they are."""
    a = np.array(path, dtype=np.float64)
    out = a.copy()
    for s, e in itertools.pairwise(keep):
        for i in range(s + 1, e):
            lo, hi = max(s, i - r), min(e, i + r)
            out[i] = a[lo : hi + 1].mean(axis=0)
    return [(float(x), float(y)) for x, y in out]


def part_at(shape: Shape, f: dict[str, Any], p: XY) -> tuple[str, XY, bool]:
    """Which part a photo pixel is on, its point in that part's space, and whether it's on the part at all: on the
    fuselage inside its outline, on the fin above it (between the fin's edges, root to tip). A point placed on an
    edge is taken as on it within the fit's few pixels."""
    slack = 0.03
    m, v = to_xv(f, p)
    zc, r = heights(shape, min(max(m, 0.0), shape.length))
    top, bottom = zc * math.cos(f["phi"]) + r * (1 + slack), zc * math.cos(f["phi"]) - r * (1 + slack)
    on_fuselage = -slack <= m / shape.length <= 1 + slack and bottom <= v <= top
    fx, fy = unproject(shape, f, "fin", p)
    fz = v / math.cos(f["phi"])
    lead, trail = at(shape.fin_leading, fz), at(shape.fin_trailing, fz)
    near = 0.1  # meters: the fin narrows to a few centimeters at its tip, too little for a fraction of it
    if not on_fuselage and lead - near <= m <= trail + near and shape.fin_root - near <= fz <= shape.fin_tip + near:
        return "fin", (min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)), True
    x, y = unproject(shape, f, "fuselage", p)
    return "fuselage", (min(max(x, 0.0), 1.0), y), on_fuselage


def probe(args: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="photo_trace.py probe")
    ap.add_argument("fit", type=Path)
    ap.add_argument("points", nargs="+", help="X,Y: photo pixels")
    ap.add_argument("--part", choices=["fuselage", "fin"], help="read every point on this part")
    a = ap.parse_args(args)
    fitted = json.loads(a.fit.read_text())
    shape = Shape(load_json(Path(fitted["shape"])))
    for item in a.points:
        px, py = (float(v) for v in item.split(","))
        part, (x, y), on = part_at(shape, fitted, (px, py))
        if a.part:
            part, on = a.part, True
            x, y = unproject(shape, fitted, part, (px, py))
        m, z = (shape.fuselage_to_m if part == "fuselage" else shape.fin_to_m)(x, y)
        note = "" if on else "  (off the aircraft: nearest the fuselage's edge)"
        print(f"{item:>11}  {part:8}  [{x:.4f}, {y:.4f}]  {m:5.2f} m back, {z:+.2f} m up{note}")


def scheme_on(path: Path, fitted: dict[str, Any]) -> Livery:
    """A scheme as painted on the fit's shape: its paint for that type (`types`) over its own, as the renderer."""
    livery = load_livery(path)
    return paint_for(livery, type_key(livery, load_json(Path(fitted["shape"]))))


def overlay(args: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="photo_trace.py overlay")
    ap.add_argument("photo", type=Path)
    ap.add_argument("fit", type=Path)
    ap.add_argument("scheme", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--side", choices=["left", "right"], default="left", help="right: a right-side photo, flipped")
    a = ap.parse_args(args)
    fitted = json.loads(a.fit.read_text())
    shape = Shape(load_json(Path(fitted["shape"])))
    livery = scheme_on(a.scheme, fitted)
    im = Image.open(a.photo).convert("RGB")
    g = ImageDraw.Draw(im)
    w = max(2, im.width // 700)
    for line in outlines(shape, fitted):
        g.line(line, fill=(255, 255, 255), width=w)
    for _, px in scheme_outlines(shape, fitted, livery, a.side):
        g.line([*px, px[0]], fill=(255, 40, 200), width=w)
    im.save(a.out)
    print(f"→ {a.out}")


def scheme_outlines(shape: Shape, fitted: dict[str, Any], livery: Livery, side: str) -> list[tuple[str, list[XY]]]:
    """Each of the scheme's fuselage and fin areas on this side, as a closed outline in the photo's pixels."""
    out: list[tuple[str, list[XY]]] = []
    for key, lo, hi in (("fuselage", -1.0, 1.0), ("fin", 0.0, 1.0)):
        part = livery.get(key)
        if not isinstance(part, dict):
            continue
        # Seen flipped, the right side is the left's frame, except a fin whose right face shows the left face's
        # picture unreversed (`mirrored: false`): there (x, y) is at (1 − x, y), as the renderer draws it.
        flip = key == "fin" and side == "right" and part.get("mirrored") is False
        for area in part.get("areas") or []:
            if area.get("side", "both") not in ("both", side):
                continue
            outline = fuselage_polygon(area, lo, hi) if key == "fuselage" else area_polygon(area, lo, hi)
            poly = [(1 - x, y) if flip else (x, y) for x, y in outline]
            dense: list[XY] = []
            for p, q in zip(poly, [*poly[1:], poly[0]], strict=True):
                dense += [(p[0] + (q[0] - p[0]) * s / 8, p[1] + (q[1] - p[1]) * s / 8) for s in range(8)]
            out.append((key, [project(shape, fitted, key, x, y) for x, y in dense]))
    return out


# Fields: the major colour fields of a part, straight off the photo. Each sample of the part's space (as the camera
# saw it) takes the nearest of the scheme's colours (the photo's own shade of each, learnt from the samples);
# anything smaller than --min meters merges into what surrounds it; what the photo doesn't show (the wing in
# front, the crown seen from below) is filled from its neighbours and reported. Each field comes out as a smooth
# area, largest first, so smaller fields inside it paint over it.


def sample(im: Image.Image, pts: list[XY]) -> npt.NDArray[np.float64]:
    """The photo's colour at each pixel position (bilinear), as RGB rows."""
    a = np.asarray(im.convert("RGB"), dtype=np.float64)
    h, w = a.shape[:2]
    xy = np.array(pts)
    x = np.clip(xy[:, 0], 0, w - 1.001)
    y = np.clip(xy[:, 1], 0, h - 1.001)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    top = a[y0, x0] * (1 - fx) + a[y0, x0 + 1] * fx
    bottom = a[y0 + 1, x0] * (1 - fx) + a[y0 + 1, x0 + 1] * fx
    return np.asarray(top * (1 - fy) + bottom * fy, dtype=np.float64)


def box_mean(a: npt.NDArray[np.float64], ry: int, rx: int) -> npt.NDArray[np.float64]:
    """Each cell's mean over a (2ry+1)×(2rx+1) box (edges padded by repeating)."""
    p = np.pad(a, ((ry + 1, ry), (rx + 1, rx)), mode="edge")
    c = p.cumsum(0).cumsum(1)
    out = c[2 * ry + 1 :, 2 * rx + 1 :] - c[: -2 * ry - 1, 2 * rx + 1 :] - c[2 * ry + 1 :, : -2 * rx - 1]
    out = out + c[: -2 * ry - 1, : -2 * rx - 1]
    return np.asarray(out / ((2 * ry + 1) * (2 * rx + 1)), dtype=np.float64)


def outer_loops(mask: npt.NDArray[np.bool_]) -> list[list[tuple[int, int]]]:
    """The outer boundaries of a mask's regions, as loops of grid corners (col, row), holes left out."""
    h, w = mask.shape
    m = np.pad(mask, 1)
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for r in range(1, h + 1):
        for c in range(1, w + 1):
            if not m[r, c]:
                continue
            x, y = c - 1, r - 1
            # Directed edges round the cell, the cell on their right (rows run down): clockwise on screen.
            if not m[r - 1, c]:
                edges.setdefault((x, y), []).append((x + 1, y))
            if not m[r, c + 1]:
                edges.setdefault((x + 1, y), []).append((x + 1, y + 1))
            if not m[r + 1, c]:
                edges.setdefault((x + 1, y + 1), []).append((x, y + 1))
            if not m[r, c - 1]:
                edges.setdefault((x, y + 1), []).append((x, y))
    loops = []
    while edges:
        start = next(iter(edges))
        loop = [start]
        here = start
        while True:
            nexts = edges.get(here)
            if not nexts:
                break
            there = nexts.pop()
            if not nexts:
                del edges[here]
            if there == start:
                break
            loop.append(there)
            here = there
        area = sum(ax * by - bx * ay for (ax, ay), (bx, by) in itertools.pairwise([*loop, loop[0]])) / 2
        if area > 0 and len(loop) > 3:  # clockwise on screen (rows down) is an outer boundary
            loops.append(loop)
    return loops


def part_grid(shape: Shape, part: str, x0: float = 0.0, x1: float = 1.0) -> tuple[Any, Any, float, float]:
    """The sampling grid over a part (about 5 cm apart): its x and y values (rows top down) and meters per unit."""
    lo, hi = (-1.0, 1.0) if part == "fuselage" else (0.0, 1.0)
    sx = shape.length if part == "fuselage" else 5.0
    sy = (at(shape.crown, shape.length / 2) - at(shape.belly, shape.length / 2)) / 2 if part == "fuselage" else 7.0
    xs = np.linspace(x0, x1, max(50, round((x1 - x0) * sx / 0.05)))
    ys = np.linspace(hi, lo, max(20, round((hi - lo) * sy / 0.05)))
    return xs, ys, sx, sy


def read_part(
    photo: Path, fitted: dict[str, Any], shape: Shape, part: str, hide: list[str], x0: float = 0.0, x1: float = 1.0
) -> tuple[Any, Any, npt.NDArray[np.float64], npt.NDArray[np.bool_]]:
    """The photo read over the part's grid: xs, ys, colours (rows × cols × RGB), and which samples it shows."""
    xs, ys, _, _ = part_grid(shape, part, x0, x1)
    rows, cols = len(ys), len(xs)
    px = [project(shape, fitted, part, float(x), float(y)) for y in ys for x in xs]
    rgb = sample(Image.open(photo), px).reshape(rows, cols, 3)
    seen = np.ones((rows, cols), dtype=bool)
    if part == "fuselage":
        # Up to the silhouette (the crown can't be seen from below), less a margin: right at the edge the fit's
        # few pixels of error let the sky in.
        top = (math.pi / 2 - fitted["phi"]) * 2 / math.pi - 0.12
        bottom = (-math.pi / 2 - fitted["phi"]) * 2 / math.pi + 0.12  # from above, the belly can't be seen
        seen &= ((ys <= top) & (ys >= bottom))[:, None]
    pxa = np.array(px).reshape(rows, cols, 2)
    for box in hide:
        bx0, by0, bx1, by1 = (float(v) for v in box.split(","))
        inside = (pxa[:, :, 0] >= bx0) & (pxa[:, :, 0] <= bx1) & (pxa[:, :, 1] >= by0) & (pxa[:, :, 1] <= by1)
        seen &= ~inside
    return xs, ys, rgb, seen


def classify(
    rgb: npt.NDArray[np.float64],
    seen: npt.NDArray[np.bool_],
    ref: npt.NDArray[np.float64],
    shade: bool,
    fixed: npt.NDArray[np.float64] | None = None,
) -> tuple[npt.NDArray[np.intp], npt.NDArray[np.float64]]:
    labels, centers, _ = classify_sure(rgb, seen, ref, shade, fixed)
    return labels, centers


def classify_sure(
    rgb: npt.NDArray[np.float64],
    seen: npt.NDArray[np.bool_],
    ref: npt.NDArray[np.float64],
    shade: bool,
    fixed: npt.NDArray[np.float64] | None = None,
) -> tuple[npt.NDArray[np.intp], npt.NDArray[np.float64], npt.NDArray[np.bool_]]:
    """As classify, and which samples are clearly one of the colours: not a window, a title's letters, a shadow
    or a reflection, which match none of them well (farther from the nearest colour than a third of the way to
    the next nearest pair's midpoint)."""
    """Each sample's nearest colour, and the photo's shade of each (k-means from the palette). With `shade`, each
    row is first divided by its own white: light falls off round the fuselage (rows), not along it."""
    a = rgb.copy()
    if shade:
        lum = a.mean(axis=2)
        white = np.zeros(len(a))
        for r in range(len(a)):
            v = lum[r][seen[r]]
            white[r] = np.percentile(v, 97) if v.size > 20 else np.nan
        ok = ~np.isnan(white)
        if ok.any():
            idx = np.arange(len(a))
            white = np.interp(idx, idx[ok], white[ok])
            # Smooth over neighbouring rows, so one row without white doesn't throw its scale off.
            k = 7
            white = np.convolve(np.pad(white, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), "valid")
            a = a / np.maximum(white, 1.0)[:, None, None] * 242.0
    if fixed is not None:
        # The photo's own colours, pointed at: no guessing which cluster is which in this light.
        d = np.sqrt(((rgb[:, :, None, :] - fixed[None, None, :, :]) ** 2).sum(-1))
        return np.argmin(d, axis=2), fixed, sure_of(d, fixed)
    pts = a[seen]
    centers = ref.copy()
    for _ in range(10):
        label = np.argmin(((pts[:, None, :] - centers[None, :, :]) ** 2).sum(-1), axis=1)
        for k in range(len(centers)):
            if np.any(label == k):
                centers[k] = pts[label == k].mean(0)
    d = np.sqrt(((a[:, :, None, :] - centers[None, None, :, :]) ** 2).sum(-1))
    return np.argmin(d, axis=2), centers, sure_of(d, centers)


def sure_of(d: npt.NDArray[np.float64], centers: npt.NDArray[np.float64]) -> npt.NDArray[np.bool_]:
    """Samples whose nearest colour is close: within a third of the smallest gap between two colours."""
    gaps = [float(np.linalg.norm(p - q)) for p, q in itertools.combinations(centers, 2)]
    return np.asarray(d.min(axis=2) <= min(gaps, default=255.0) / 3, dtype=np.bool_)


def sampled(photo: Path, names: list[str], samples: list[str]) -> npt.NDArray[np.float64] | None:
    """The photo's colour of each named colour, from `name=X,Y` points (the mean of a 9×9 patch round each)."""
    if not samples:
        return None
    a = np.asarray(Image.open(photo).convert("RGB"), dtype=np.float64)
    got: dict[str, list[npt.NDArray[np.float64]]] = {}
    for item in samples:
        name, xy = item.split("=", 1)
        x, y = (round(float(v)) for v in xy.split(","))
        got.setdefault(name, []).append(a[y - 4 : y + 5, x - 4 : x + 5].reshape(-1, 3).mean(0))
    missing = [n for n in names if n not in got]
    if missing:
        raise SystemExit(f"--sample each colour: missing {', '.join(missing)}")
    return np.array([np.mean(got[n], axis=0) for n in names])


def palette_ref(livery: Livery, names: list[str]) -> npt.NDArray[np.float64]:
    hexes = [livery.get("palette", {})[n]["hex"] for n in names]
    return np.array([[int(h[i : i + 2], 16) for i in (1, 3, 5)] for h in hexes], dtype=np.float64)


def fill_unseen(labels: npt.NDArray[np.intp], seen: npt.NDArray[np.bool_]) -> npt.NDArray[np.intp]:
    """What isn't seen takes the label of its nearest seen neighbour (spreading outward)."""
    known = seen.copy()
    filled = labels.copy()
    while not known.all():
        grow = known.copy()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            src = np.roll(known, (dy, dx), (0, 1))
            lab = np.roll(filled, (dy, dx), (0, 1))
            take = src & ~grow
            filled[take] = lab[take]
            grow |= take
        if (grow == known).all():
            break
        known = grow
    return filled


def fields(args: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="photo_trace.py fields")
    ap.add_argument("photo", type=Path)
    ap.add_argument("fit", type=Path)
    ap.add_argument("scheme", type=Path)
    ap.add_argument("--part", default="fuselage", choices=["fuselage", "fin"])
    ap.add_argument("--colors", required=True, help="the scheme's palette names to use, comma-separated")
    ap.add_argument("--min", type=float, default=0.5, help="smallest field kept, meters")
    ap.add_argument("--hide", action="append", default=[], help="X0,Y0,X1,Y1: photo pixels not to read (a wing)")
    ap.add_argument("--no-shade", action="store_true", help="don't correct for light falling off round the part")
    ap.add_argument("--sample", action="append", default=[], help="NAME=X,Y: a spot of that colour in this photo")
    ap.add_argument("--png", type=Path, help="the fields drawn in the part's space, to look at")
    a = ap.parse_args(args)
    fitted = json.loads(a.fit.read_text())
    names = a.colors.split(",")
    r = field_areas(a.photo, fitted, load_livery(a.scheme), a.part, names, a.sample, a.min, a.hide, not a.no_shade)
    print(f"seen {r['seen']:.0f}% of the part; the rest filled from its neighbours", file=sys.stderr)
    print(json.dumps({"base": r["base"], "areas": r["areas"]}))
    if a.png:
        img = (r["centers"].clip(0, 255)).astype(np.uint8)[r["smooth"]]
        img[~r["seen_map"]] = (img[~r["seen_map"]] * 0.5).astype(np.uint8)
        rows, cols = r["smooth"].shape
        Image.fromarray(img).resize((cols * 2, rows * 2), Image.Resampling.NEAREST).save(a.png)


def field_areas(
    photo: Path,
    fitted: dict[str, Any],
    livery: Livery,
    part: str,
    names: list[str],
    samples: list[str],
    min_m: float = 0.5,
    hide: list[str] | None = None,
    shade: bool = True,
) -> dict[str, Any]:
    """The part's major colour fields off the photo, as `fields` prints them: the commonest colour as `base` and the
    rest as smooth areas, largest first; with how much of the part the photo shows (`seen`, percent)."""
    shape = Shape(load_json(Path(fitted["shape"])))
    ref = palette_ref(livery, names)
    xs, ys, rgb, seen = read_part(photo, fitted, shape, part, hide or [])
    _, _, sx, sy = part_grid(shape, part)
    rows, cols = len(ys), len(xs)
    lo, hi = (-1.0, 1.0) if part == "fuselage" else (0.0, 1.0)
    labels, centers = classify(rgb, seen, ref, shade, sampled(photo, names, samples))
    filled = fill_unseen(labels, seen)
    # Merge away anything smaller than min_m: a majority vote over a box that size.
    r = max(1, round(min_m / 0.05 / 2))
    votes = np.stack([box_mean((filled == k).astype(np.float64), r, r) for k in range(len(names))])
    smooth = np.argmax(votes, axis=0)
    base = int(np.argmax([int((smooth == k).sum()) for k in range(len(names))]))
    areas = []
    for k in range(len(names)):
        # The base colour's islands too: a midnight hole in a white field is painted after the white.
        for loop in outer_loops(smooth == k):
            part_pts = [(xs[0] + (xs[-1] - xs[0]) * c / cols, hi - (hi - lo) * rr / rows) for c, rr in loop]
            meters = [(x * sx, y * sy) for x, y in part_pts]
            # A closed loop thins as two halves, split at the point farthest from its first.
            far = max(range(len(meters)), key=lambda i: math.dist(meters[0], meters[i]))
            keep = thin(meters[: far + 1], 0.06)[:-1] + thin([*meters[far:], meters[0]], 0.06)[:-1]
            poly = []
            for m in keep:
                x, y = part_pts[meters.index(m)]
                x = 0.0 if x <= 1e-9 else 1.0 if x >= 1 - 1e-9 else x
                y = hi if y >= hi - 1e-9 else lo if y <= lo + 1e-9 else y
                poly.append([round(x, 4), round(y, 4)])
            size = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in itertools.pairwise([*loop, loop[0]])))
            if len(poly) >= 3:
                area = {"name": f"{names[k]} field (photo-traced)", "color": names[k], "smooth": True, "points": poly}
                areas.append((size, area))
    areas.sort(key=lambda t: -t[0])  # largest first: a field inside another paints after it
    if areas and areas[0][1]["color"] == names[base]:
        areas.pop(0)  # the base itself
    return {
        "base": names[base],
        "areas": [ar for _, ar in areas],
        "seen": 100 * float(seen.mean()),
        "seen_map": seen,
        "smooth": smooth,
        "centers": centers,
    }


# Reading a fuselage's paint lines off the photo (the bench, docs/BENCH.md): the person says what's there (a lower side
# in navy, a gold stripe on it), the photo says where. Every 5 cm along the fuselage the colours are read up the side;
# where each named area's colour starts and stops is that column's reading; the columns become one smooth line each.


def in_front(shape: Shape, data: dict[str, Any]) -> list[list[XY]]:
    """What stands in front of the fuselage's side, in its own side view (meters back, up): the engine nacelles and
    the near wing (its root chord to its tip chord). Paint there can't be read."""
    out: list[list[XY]] = []
    for e in data.get("engines") or []:
        top, bottom = e.get("top") or [], e.get("bottom") or []
        if top and bottom:
            out.append([(float(x), float(z)) for x, z in [*top, *bottom[::-1]]])
    w = data.get("wing") or {}
    if w.get("leading") and w.get("trailing") and w.get("z"):
        lead = sorted(w["leading"])  # [spanwise y, x]
        trail = sorted(w["trailing"])
        zs = sorted(w["z"])  # [spanwise y, z]
        z_root, z_tip = zs[0][1], zs[-1][1]
        out.append(
            [
                (lead[0][1], z_root - 0.3),
                (trail[0][1], z_root - 0.3),
                (trail[-1][1], z_tip + 0.15),
                (lead[-1][1], z_tip + 0.15),
            ]
        )
    return out


def inside(pt: XY, poly: list[XY]) -> bool:
    x, y = pt
    c = False
    for (x1, y1), (x2, y2) in zip(poly, [*poly[1:], poly[0]], strict=True):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            c = not c
    return c


TAIL_CONE = 0.93  # where a narrow-body's tail cone begins, as a share of its length


def read_lines(
    photo: Path,
    fitted: dict[str, Any],
    livery: Livery,
    names: list[str],
    samples: list[str],
    wanted: list[dict[str, str]],
    shade: bool = True,
) -> list[dict[str, Any]]:
    """For each wanted area on the fuselage ({"kind": "belly" | "stripe" | "top", "color": name}), its lines read off
    the photo: a belly's top edge (`below`), a stripe's two edges (`below` its top, `above` its bottom: the edge it
    shares with the area under it, if any), a top's bottom edge (`above`); with the share of columns read."""
    data = load_json(Path(fitted["shape"]))
    shape = Shape(data)
    xs, ys, rgb, seen = read_part(photo, fitted, shape, "fuselage", [])
    labels, _, sure = classify_sure(rgb, seen, palette_ref(livery, names), shade, sampled(photo, names, samples))
    ok = seen & sure
    # Cells behind the engines and the wing don't count.
    blocks = in_front(shape, data)
    for r, y in enumerate(ys):
        for c, x in enumerate(xs):
            if ok[r, c] and any(inside(shape.fuselage_to_m(float(x), float(y)), b) for b in blocks):
                ok[r, c] = False
    up = labels[::-1], ok[::-1], ys[::-1]  # bottom (belly) to top (crown)
    lab, good, yv = up
    k = {n: i for i, n in enumerate(names)}
    # The cabin windows' sill, in the fuselage's y (from the shape where it says; else a narrow-body's).
    wz = (data.get("cabin", {}).get("windows", {}) or {}).get("z")
    window_y = shape.m_to_fuselage(shape.length / 2, float(wz[0]))[1] if wz else 0.05

    def run_end(col: int, start: int, colour: int, step: int) -> float | None:
        """From row `start`, along `step`, where a run of `colour` ends: halfway between its last readable cell and
        the first of three readable cells past it that aren't it (cells too unsure to call, at the edge itself,
        don't push it either way). None if the run never starts (its first readable cell isn't the colour)."""
        i, first, last = start, True, start
        while 0 <= i < len(yv):
            if good[i, col]:
                if first and lab[i, col] != colour:
                    return None
                first = False
                if lab[i, col] == colour:
                    last = i
                else:
                    j, others = i, 0
                    while 0 <= j < len(yv) and others < 3:
                        if good[j, col]:
                            if lab[j, col] == colour:
                                break
                            others += 1
                        j += step
                    if others >= 3:
                        return float(yv[last] + yv[i]) / 2
            i += step
        return None

    out: list[dict[str, Any]] = []
    belly_top = np.full(len(xs), np.nan)
    belly_at: int | None = None
    for w in wanted:
        col = k[w["color"]]
        lower, upper = np.full(len(xs), np.nan), np.full(len(xs), np.nan)
        for c in range(len(xs)):
            if w["kind"] == "belly":
                e = run_end(c, 0, col, 1)
                if e is not None:
                    upper[c] = e
            elif w["kind"] == "top":
                e = run_end(c, len(yv) - 1, col, -1)
                if e is not None:
                    lower[c] = e
            else:  # a stripe: from the area under it (or the bottom), the first run of its colour
                start = 0
                if not np.isnan(belly_top[c]):
                    start = int(np.searchsorted(yv, belly_top[c]))
                    lower[c] = belly_top[c]
                else:
                    reach = np.where(good[:, c] & (lab[:, c] == col) & (yv < 0.3))[0]
                    if len(reach) == 0:
                        continue
                    start = int(reach[0])
                    lower[c] = yv[start]
                e = run_end(c, start, col, 1)
                if e is None:
                    lower[c] = np.nan
                else:
                    upper[c] = e
        if w["kind"] != "top":
            # A side's split and its stripes run below the windows; a reading above them ran on into something else
            # of the same colour (the navy fin over a navy lower side at the tail).
            upper[upper > window_y] = np.nan
            lower[lower > window_y] = np.nan
            # Nor on the tail cone, where the fuselage narrows to a point and a reading up its side runs off it: the
            # line carries on there at its slope (as paint lines do), fitted from the body ahead.
            upper[xs > TAIL_CONE] = np.nan
            lower[xs > TAIL_CONE] = np.nan
        if w["kind"] == "belly":
            belly_top = upper.copy()
            belly_at = len(out)
        if w["kind"] == "stripe" and belly_at is not None:
            # Where the stripe sits on the lower side, that edge is read where navy is seen right under gold: the
            # lower side's line takes that reading too (one painted edge, one line).
            lower = np.where(np.isfinite(upper), lower, np.nan)
            if np.isfinite(lower).sum() >= 10:
                out[belly_at]["below"] = fitted_line(shape, xs, lower, True)
        lines: dict[str, Any] = {}
        for key, vals in (("below", upper), ("above", lower)):
            if np.isfinite(vals).sum() >= 10:
                lines[key] = fitted_line(shape, xs, vals, w["kind"] == "belly" and key == "below")
        read = float(np.isfinite(upper if w["kind"] != "top" else lower).mean())
        out.append({**w, **lines, "read": round(100 * read)})
    return out


def fitted_line(shape: Shape, xs: Any, ys: Any, from_bottom: bool, lam: float = 4000.0) -> list[list[float]]:
    """A line read column by column (part space, NaN where nothing could be read) as one smooth curve: fitted in
    meters (a Whittaker smoother, readings far off it trusted less, four times over), across the gaps (the wing,
    the engine) and out to the tail; a belly's line starts at the bottom of the fuselage where its colour does.
    Thinned to 5 cm."""
    have = np.isfinite(ys)
    first, last = int(np.argmax(have)), len(have) - 1 - int(np.argmax(have[::-1]))
    x = np.asarray(xs[first:], dtype=np.float64)
    y = np.asarray(ys[first:], dtype=np.float64)
    w = np.isfinite(y).astype(np.float64)
    y0 = np.where(np.isfinite(y), y, 0.0)
    n = len(x)
    d2 = np.diff(np.eye(n), 2, axis=0)
    pen = lam * d2.T @ d2
    for _ in range(4):
        fit = np.linalg.solve(np.diag(w) + pen + 1e-9 * np.eye(n), w * y0)
        res = np.abs(y0 - fit)
        w = np.where(
            np.isfinite(y), np.where(res < 0.03, 1.0, np.where(res < 0.15, 0.03 / np.maximum(res, 1e-9), 0.0)), 0.0
        )
    # Past the last reading, on to the tail (paint runs to the end) at the slope of the 2 m before the last 30 cm
    # read: a hook at the very end doesn't steer it.
    end = last - first
    if end < n - 1:
        span = (x >= x[end] - 2.0 / shape.length) & (x <= x[end] - 0.3 / shape.length)
        s = float(np.polyfit(x[span], fit[span], 1)[0]) if span.sum() >= 3 else 0.0
        fit[end + 1 :] = fit[end] + s * (x[end + 1 :] - x[end])
    pts = [(float(a), float(min(max(b, -1.0), 1.0))) for a, b in zip(x, fit, strict=True)]
    if from_bottom:
        pts = [(pts[0][0], -1.0), *pts]
    meters = [shape.fuselage_to_m(*p) for p in pts]
    kept = thin(meters, 0.05)
    return [[round(pts[meters.index(m)][0], 4), round(pts[meters.index(m)][1], 4)] for m in kept]


# The paint's colours, not the photo's: every cell of each colour on the fuselage and the fin, each height band
# scaled against its own white (light falls off round the fuselage), the median of them, then the photo's white set to
# a paint white and every colour corrected the same way (white balance, in linear light).

PAINT_WHITE = (243.0, 244.0, 246.0)


def to_linear(c: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    s = np.clip(c / 255.0, 0, 1)
    return np.where(s <= 0.04045, s / 12.92, ((s + 0.055) / 1.055) ** 2.4)


def to_srgb(c: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    s = np.clip(c, 0, 1)
    return np.asarray(np.where(s <= 0.0031308, s * 12.92, 1.055 * s ** (1 / 2.4) - 0.055) * 255.0)


def lab(c: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """sRGB (0-255) to CIE L*a*b* (D65), for how different two colours look."""
    r = to_linear(np.asarray(c, dtype=np.float64))
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = (m @ r) / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def hex_of(c: Any) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(round(min(max(float(v), 0.0), 255.0)) for v in c))


def paint_colours(
    photo: Path, fitted: dict[str, Any], names: list[str], samples: list[str]
) -> dict[str, dict[str, Any]]:
    """Each named colour as read off the photo (`photo`: the median of its cells, each height band against its own
    white) and as paint (`paint`: the photo's white made a paint white, the rest corrected alike), with how many
    cells it was read from. The white is the lightest of the colours that's nearly grey."""
    shape = Shape(load_json(Path(fitted["shape"])))
    fixed = sampled(photo, names, samples)
    got: dict[str, list[npt.NDArray[np.float64]]] = {n: [] for n in names}
    data = load_json(Path(fitted["shape"]))
    for part in ("fuselage", "fin"):
        xs, ys, rgb, seen = read_part(photo, fitted, shape, part, [])
        if part == "fuselage":
            # Not the engine in front of the side, nor the windows: N547VL's magenta read off the engine there came
            # out light pink, each row brightened against its own white, and the engine's rows are in shade.
            seen = seen & ~hidden_cells(shape, data, xs, ys)
        labels, _, sure = classify_sure(rgb, seen, np.zeros((len(names), 3)) if fixed is None else fixed, False, fixed)
        a = rgb.copy()
        if part == "fuselage":
            # Each height band against its own white, as `classify_sure` does: the lower side is in shade.
            lum = a.mean(axis=2)
            white = np.array(
                [np.percentile(lum[r][seen[r]], 97) if seen[r].sum() > 20 else np.nan for r in range(len(a))]
            )
            okw = ~np.isnan(white)
            if okw.any():
                idx = np.arange(len(a))
                white = np.interp(idx, idx[okw], white[okw])
                top = float(np.nanmax(white))
                a = a / np.maximum(white, 1.0)[:, None, None] * top
        for k, n in enumerate(names):
            cells = a[(labels == k) & sure & seen]
            if len(cells) and fixed is not None:
                # Only cells that look like the spot the person clicked for it (within 25 in Lab, as photographed):
                # a colour clicked on an engine isn't read off a logo's squares of a lighter shade on the fin
                # (N547VL's magenta read as the pixel logo's light pink).
                raw = rgb[(labels == k) & sure & seen]
                near = np.linalg.norm(lab_array(raw) - lab(fixed[k]), axis=1) < 25
                cells = cells[near]
            if len(cells):
                got[n].append(cells)

    def best_lit(v: list[npt.NDArray[np.float64]]) -> npt.NDArray[np.float64]:
        # Each part's reading, from the parts with enough cells. A dark colour: the one where it reads most coloured
        # (Lab chroma). A lower side in shade crushes a dark blue toward black (9H-QFO's navy: #0A0C12 on the
        # fuselage, #101E3A on the fin), and a white fuselage's windows, lettering and shadows read as a grey
        # "dark blue" (N547VL: #202627 on the fuselage, #101119 on its navy fin). Any other colour: the part with
        # the most of it.
        enough = [c for c in v if len(c) >= 200] or v
        meds = [(np.median(c, axis=0), len(c)) for c in enough]
        if float(np.mean([m.mean() for m, _ in meds])) < 80:
            return max(meds, key=lambda t: float(np.hypot(*lab(t[0])[1:])))[0]
        return max(meds, key=lambda t: t[1])[0]

    photo_c = {
        n: best_lit(v) if v else (fixed[k] if fixed is not None else np.zeros(3))
        for k, (n, v) in enumerate(got.items())
    }

    # The white: the lightest colour that's nearly grey (a paint white or a silver), else none to balance by.
    def greyish(c: npt.NDArray[np.float64]) -> bool:
        return float(np.ptp(c)) < 0.12 * max(float(c.mean()), 1.0) and float(c.mean()) > 120

    whites = [n for n in names if greyish(photo_c[n])]
    gain = np.ones(3)
    if whites:
        w = max(whites, key=lambda n: float(photo_c[n].mean()))
        gain = to_linear(np.array(PAINT_WHITE)) / np.maximum(to_linear(photo_c[w]), 1e-4)
    out = {}
    for n in names:
        paint = to_srgb(to_linear(photo_c[n]) * gain)
        out[n] = {"photo": hex_of(photo_c[n]), "paint": hex_of(paint), "cells": int(sum(len(v) for v in got[n]))}
    return out


def nearest_brand(colour_hex: str, palettes: list[dict[str, Any]], within: float = 22.0) -> dict[str, Any] | None:
    """The nearest colour in the airline's own palettes (its schemes in the dataset), if it looks close enough
    (ΔE*ab under `within`): the same paint, measured more carefully before. A very dark colour (L* under 20) is
    matched by its hue instead: a camera crushes a dark blue in sunlight to nearly black, keeping only a little of
    its blue, so it matches the airline's darkest colour of the nearest hue (within 35°); one with hardly any hue
    left (chroma under 8) only a black or a grey."""

    def lab_of(h: str) -> npt.NDArray[np.float64]:
        return lab(np.array([int(h[i : i + 2], 16) for i in (1, 3, 5)], dtype=np.float64))

    c = lab_of(colour_hex)
    chroma, hue = math.hypot(c[1], c[2]), math.degrees(math.atan2(c[2], c[1])) % 360
    best: tuple[float, dict[str, Any]] | None = None
    for p in palettes:
        h = str(p.get("hex", ""))
        if not h.startswith("#") or len(h) != 7:
            continue
        q = lab_of(h)
        if c[0] < 20:
            q_chroma, q_hue = math.hypot(q[1], q[2]), math.degrees(math.atan2(q[2], q[1])) % 360
            if q[0] > 45:
                continue
            # Nearly no hue left (under 8: N547VL's fin read #1E252C, a trace of slate): a black or a grey.
            if chroma < 8:
                d = q_chroma if q_chroma < 8 else 1e9
            else:
                gap = abs((hue - q_hue + 180) % 360 - 180)
                d = gap * 22 / 35 if gap <= 35 and q_chroma >= 8 else 1e9
        else:
            d = float(np.linalg.norm(c - q))
        if best is None or d < best[0]:
            best = (d, p)
    return {**best[1], "delta": round(best[0], 1)} if best and best[0] < within else None


# The engines and the winglets, read off the photo: their surfaces projected through the fit (they stand out from
# the fuselage, nearer the camera, which from below shows them a little higher: v = z·cos φ + depth·sin φ), their
# cells sorted into the named colours, and read as the dataset describes them.


def _line_at(line: list[list[float]], a: float, key: int = 0, val: int = 1) -> float:
    pts = sorted(line, key=lambda p: p[key])
    return float(np.interp(a, [p[key] for p in pts], [p[val] for p in pts]))


def engine_px(data: dict[str, Any], f: dict[str, Any], x: float, y: float) -> XY:
    """A point in nacelle space (x 0 the inlet lip → 1 the exhaust, y −1 the bottom → 1 the top, on its outboard face)
    in the photo's pixels."""
    e = data["engines"][0]
    m = e["x"][0] + x * (e["x"][1] - e["x"][0])
    top, bottom = _line_at(e["top"], m), _line_at(e["bottom"], m)
    zc, r = (top + bottom) / 2, (top - bottom) / 2
    phi = f["phi"]
    return to_px(f, m, zc * math.cos(phi) + float(e["y"]) * math.sin(phi) + r * math.sin(y * math.pi / 2 + phi))


def winglet_px(data: dict[str, Any], f: dict[str, Any], x: float, y: float) -> XY:
    """A point in winglet space (x 0 its leading edge → 1 its trailing edge, y 0 its root → 1 its tip, the outer face)
    in the photo's pixels."""
    w = data["wingtip"]
    z0, z1 = w["leading"][0][1], w["leading"][-1][1]
    z = z0 + y * (z1 - z0)
    lead, trail = _line_at(w["leading"], z, 1, 0), _line_at(w["trailing"], z, 1, 0)
    depth = _line_at(w["front"], z, 1, 0)
    phi = f["phi"]
    return to_px(f, lead + x * (trail - lead), z * math.cos(phi) + depth * math.sin(phi))


def _read_grid(
    photo: Path, to_px_fn: Any, nx: int, ny: int, y0: float, y1: float, fixed: npt.NDArray[np.float64]
) -> tuple[Any, Any, npt.NDArray[np.intp], npt.NDArray[np.bool_], npt.NDArray[np.float64]]:
    xs = np.linspace(0.02, 0.98, nx)
    ys = np.linspace(y0, y1, ny)
    im = Image.open(photo)
    pts = [to_px_fn(float(x), float(y)) for y in ys for x in xs]
    inside = np.array([0 <= px < im.width and 0 <= py < im.height for px, py in pts]).reshape(ny, nx)
    rgb = sample(im, pts).reshape(ny, nx, 3)
    d = np.sqrt(((rgb[:, :, None, :] - fixed[None, None, :, :]) ** 2).sum(-1))
    return xs, ys, np.argmin(d, axis=2), sure_of(d, fixed) & inside, rgb


def _runs(seq: list[int], min_len: int = 2) -> list[tuple[int, int, int]]:
    """Runs of the same label in a sequence (unsure cells as -1, bridged), as (label, first, last); short ones
    merged."""
    runs: list[list[int]] = []
    for i, v in enumerate(seq):
        if v < 0:
            continue
        if runs and runs[-1][0] == v:
            runs[-1][2] = i
        else:
            runs.append([v, i, i])
    out = [r for r in runs if r[2] - r[1] + 1 >= min_len]
    merged: list[list[int]] = []
    for r in out:
        if merged and merged[-1][0] == r[0]:
            merged[-1][2] = r[2]
        else:
            merged.append(list(r))
    return [(a, b, c) for a, b, c in merged]


def _balanced(c: npt.NDArray[np.float64], fixed: npt.NDArray[np.float64]) -> str:
    """A photo colour white balanced as `paint_colours` does, by the lightest near-grey of the named colours."""
    greys = [f for f in fixed if float(np.ptp(f)) < 0.12 * max(float(f.mean()), 1.0) and float(f.mean()) > 120]
    gain = np.ones(3)
    if greys:
        w = max(greys, key=lambda f: float(f.mean()))
        gain = to_linear(np.array(PAINT_WHITE)) / np.maximum(to_linear(w), 1e-4)
    return hex_of(to_srgb(to_linear(c) * gain))


def snapped(
    photo: Path, to_px_fn: Any, ring: list[XY], reach_share: float = 0.15, scales: tuple[float, float] = (0.95, 1.35)
) -> Any:
    """A part's projection moved onto it in the photo: the shape says roughly where (a part nearer the camera than
    the fuselage the fit was made on shows a little bigger and lower than the fit puts it), so its outline (`ring`,
    in the part's own space) is shifted and scaled about its middle to where it lies along the photo's strongest
    edges, within 15% of its size and a third larger. Returns the part's point-to-pixel function, moved."""
    im = Image.open(photo)
    cost, k = work_cost(im)
    base = np.array([to_px_fn(x, y) for x, y in ring])
    mid = base.mean(axis=0)
    size = float(np.ptp(base, axis=0).max())
    h, w = cost.shape

    def score(dx: float, dy: float, s: float) -> float:
        p = ((base - mid) * s + mid + (dx, dy)) * k
        xi, yi = np.clip(p[:, 0].round().astype(int), 0, w - 1), np.clip(p[:, 1].round().astype(int), 0, h - 1)
        return float(cost[yi, xi].mean())

    best = (score(0, 0, 1.0), 0.0, 0.0, 1.0)
    reach = reach_share * size
    for s in np.linspace(scales[0], scales[1], 9):
        for dx in np.linspace(-reach, reach, 21):
            for dy in np.linspace(-reach, reach, 21):
                v = score(float(dx), float(dy), float(s))
                if v < best[0]:
                    best = (v, float(dx), float(dy), float(s))
    _, mx, my, ms = best

    def moved(x: float, y: float) -> XY:
        px = np.array(to_px_fn(x, y))
        q = (px - mid) * ms + mid + (mx, my)
        return float(q[0]), float(q[1])

    return moved


def placed(to_px_fn: Any, a: XY, b: XY, click_a: XY, click_b: XY) -> Any:
    """A part's point-to-pixel function moved so its points `a` and `b` (in its own space) land on two clicks: turned,
    scaled and shifted as one (its shape kept). Where the person points is where it is, perspective and all."""
    pa, pb = np.array(to_px_fn(*a)), np.array(to_px_fn(*b))
    ca, cb = np.array(click_a, dtype=np.float64), np.array(click_b, dtype=np.float64)
    u, v = pb - pa, cb - ca
    s = float(np.linalg.norm(v)) / max(float(np.linalg.norm(u)), 1e-6)
    ang = math.atan2(v[1], v[0]) - math.atan2(u[1], u[0])
    rot = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]]) * s

    def moved(x: float, y: float) -> XY:
        q = rot @ (np.array(to_px_fn(x, y)) - pa) + ca
        return float(q[0]), float(q[1])

    return moved


def part_where(photo: Path, fitted: dict[str, Any], part: str, clicks: dict[str, XY]) -> Any:
    """Where the engine or the winglet is in the photo: from the person's two fuzzy clicks if given (then fine-tuned
    to the photo's edges within a little), else the shape's own projection snapped to the edges."""
    data = load_json(Path(fitted["shape"]))
    if part == "engine":
        base = lambda x, y: engine_px(data, fitted, x, y)  # noqa: E731
        a, b, ka, kb, ring = (0.0, 0.0), (1.0, 0.0), "engine-front", "engine-back", ring_of(-1.0, 1.0)
    else:
        base = lambda x, y: winglet_px(data, fitted, x, y)  # noqa: E731
        a, b, ka, kb, ring = (0.5, 0.0), (0.5, 1.0), "winglet-root", "winglet-tip", ring_of(0.0, 1.0)
    if ka in clicks and kb in clicks:
        # An engine's two clicks pin it well. A winglet's are often along an edge rather than its middle, and the
        # shape's winglet is only roughly this one's: it may move further (on 9H-QFO the clicks ran down its
        # trailing edge and a 6% search left half its outline on the fuselage behind).
        reach, scales = (0.06, (0.92, 1.08)) if part == "engine" else (0.3, (0.8, 1.15))
        return snapped(photo, placed(base, a, b, clicks[ka], clicks[kb]), ring, reach, scales)
    return snapped(photo, base, ring)


def ring_of(y0: float, y1: float, n: int = 24) -> list[XY]:
    """A part's outline in its own space (x 0 → 1, y y0 → y1), as points round it."""
    a = [(i / n, y0) for i in range(n + 1)] + [(1.0, y0 + (y1 - y0) * i / n) for i in range(n + 1)]
    return a + [(1 - i / n, y1) for i in range(n + 1)] + [(0.0, y1 - (y1 - y0) * i / n) for i in range(n + 1)]


def read_engine(
    photo: Path, fitted: dict[str, Any], names: list[str], samples: list[str], clicks: dict[str, XY] | None = None
) -> dict[str, Any] | None:
    """The engines as the dataset describes them, read off the near one: the cowling (its commonest colour), the inlet
    lip (the front ring, if it isn't the cowling's colour: as a colour of its own when none of the named ones is it),
    and bands up the outboard face from the bottom (`below` lines, level in nacelle space)."""
    data = load_json(Path(fitted["shape"]))
    fixed = sampled(photo, names, samples)
    if not data.get("engines") or fixed is None:
        return None
    where = part_where(photo, fitted, "engine", clicks or {})
    xs, ys, lab_, sure, rgb = _read_grid(photo, where, 40, 24, -0.95, 0.95, fixed)
    body = (xs > 0.12) & (xs < 0.88)
    vals = lab_[:, body][sure[:, body]]
    if vals.size < 50:
        return None
    cowling = int(np.argmax(np.bincount(vals, minlength=len(names))))
    out: dict[str, Any] = {"cowling": names[cowling], "read": round(100 * float(sure[:, body].mean()))}
    # The lip: the front ring's own colour, if it isn't the cowling's.
    front = xs < 0.04
    mid_rows = np.abs(ys) < 0.6
    ring = rgb[mid_rows][:, front].reshape(-1, 3)
    if len(ring):
        c = np.median(ring, axis=0)
        near = int(np.argmin(np.linalg.norm(fixed - c, axis=1)))
        if float(np.linalg.norm(lab(c) - lab(fixed[cowling]))) > 18:
            if float(np.linalg.norm(lab(c) - lab(fixed[near]))) < 12 and near != cowling:
                out["inletLip"] = names[near]
            else:
                out["lipHex"] = _balanced(c, fixed)
    # Bands from the bottom: each column's runs of colour bottom to top; the commonest pattern; its boundaries' median.
    patterns: dict[tuple[int, ...], list[list[float]]] = {}
    for c_i in np.where(body)[0]:
        seq = [int(lab_[r, c_i]) if sure[r, c_i] else -1 for r in range(len(ys))]
        runs = _runs(seq)
        if not runs:
            continue
        key = tuple(r[0] for r in runs)
        bounds = [float((ys[runs[k][2]] + ys[runs[k + 1][1]]) / 2) for k in range(len(runs) - 1)]
        patterns.setdefault(key, []).append(bounds)
    if patterns:
        key, rows = max(patterns.items(), key=lambda kv: len(kv[1]))
        if len(rows) >= 5 and key[-1] == cowling:
            levels = np.median(np.array(rows), axis=0) if rows[0] else np.array([])
            areas = []
            lower = None
            for k, colour in enumerate(key[:-1]):
                if colour == cowling:
                    lower = levels[k]
                    continue
                y = round(float(levels[k]), 3)
                area: dict[str, Any] = {
                    "name": f"{names[colour]} band",
                    "color": names[colour],
                    "below": [[0, y], [1, y]],
                }
                if lower is not None or k > 0:
                    yl = round(float(lower if lower is not None else levels[k - 1]), 3)
                    area["above"] = [[0, yl], [1, yl]]
                    area["name"] = f"{names[colour]} line"
                else:
                    area["name"] = f"{names[colour]} lower cowl"
                areas.append(area)
                lower = None
            if areas:
                out["areas"] = areas
    return out


def read_winglet(
    photo: Path, fitted: dict[str, Any], names: list[str], samples: list[str], clicks: dict[str, XY] | None = None
) -> dict[str, Any] | None:
    """The winglets' outer face as the dataset describes it: its commonest colour, and bands from root to tip (rows)."""
    data = load_json(Path(fitted["shape"]))
    fixed = sampled(photo, names, samples)
    if not (data.get("wingtip") or {}).get("front") or fixed is None:
        return None
    where = part_where(photo, fitted, "winglet", clicks or {})
    xs, ys, lab_, sure, _ = _read_grid(photo, where, 24, 24, 0.02, 0.98, fixed)
    # A strip along the line from root to tip (the clicks run through the winglet's middle): seen edge-on and from
    # below, a winglet shows much narrower than its side view, which would take in the sky and the fuselage behind.
    core = (xs > 0.42) & (xs < 0.58)
    if sure[:, core].mean() < 0.3:
        return None
    rows = []
    for r in range(len(ys)):
        v = lab_[r, core][sure[r, core]]
        rows.append(int(np.argmax(np.bincount(v, minlength=len(names)))) if v.size >= 2 else -1)
    runs = _runs(rows, 2)
    if not runs:
        return None
    outer = max(runs, key=lambda r: r[2] - r[1])[0]
    out: dict[str, Any] = {"outer": names[outer], "read": round(100 * float(sure[:, core].mean()))}
    areas = []
    for colour, a, b in runs:
        if colour == outer:
            continue
        y0 = 0.0 if a == 0 else round(float((ys[a - 1] + ys[a]) / 2), 3)
        y1 = 1.0 if b == len(ys) - 1 else round(float((ys[b] + ys[b + 1]) / 2), 3)
        where = "root" if y0 == 0.0 else "tip" if y1 == 1.0 else "band"
        areas.append(
            {"name": f"{names[colour]} {where}", "color": names[colour], "points": [[0, y0], [1, y0], [1, y1], [0, y1]]}
        )
    if areas:
        out["areas"] = areas
    return out


def _levels(lab_: Any, sure: Any, ys: Any, cols: Any, order: list[int]) -> list[float | None]:
    """Up each column (bottom to top), where each of `order`'s colours in turn ends (halfway between its last cell
    and the next clear one), the median over the columns that show that sequence: the levels of bands named by the
    person (a navy lower cowl, then a yellow line over it)."""
    found: list[list[float]] = [[] for _ in order]
    for c in np.where(cols)[0]:
        seq = [int(lab_[r, c]) if sure[r, c] else -1 for r in range(len(ys))]
        r, ok = 0, True
        for k, colour in enumerate(order):
            while r < len(ys) and seq[r] == -1:
                r += 1
            if r >= len(ys) or seq[r] != colour:
                ok = False
                break
            last = r
            while r < len(ys) and seq[r] in (colour, -1):
                if seq[r] == colour:
                    last = r
                r += 1
            if r >= len(ys):
                ok = False
                break
            found[k].append(float((ys[last] + ys[r]) / 2))
        if not ok:
            continue
    return [round(float(np.median(v)), 3) if len(v) >= 3 else None for v in found]


def seen_bands(lab_: Any, sure: Any, cols: Any, cowling: int) -> list[int]:
    """The bands up an engine's cowl from the bottom, as the photo shows them: each column's runs of colour bottom to
    top, the commonest sequence among the columns that end on the cowling's colour; the colours before it (a lower cowl,
    then a line over it), at most two. Empty if the cowl is one colour or no sequence is common enough."""
    counts: dict[tuple[int, ...], int] = {}
    n = 0
    for c in np.where(cols)[0]:
        runs = _runs([int(lab_[r, c]) if sure[r, c] else -1 for r in range(lab_.shape[0])])
        if not runs or runs[-1][0] != cowling:
            continue
        n += 1
        key = tuple(r[0] for r in runs[:-1] if r[0] != cowling)[:2]
        counts[key] = counts.get(key, 0) + 1
    if not counts or n < 5:
        return []
    key, k = max(counts.items(), key=lambda kv: kv[1])
    return list(key) if key and k >= 0.4 * n else []


def read_parts(
    photo: Path,
    fitted: dict[str, Any],
    names: list[str],
    samples: list[str],
    clicks: dict[str, XY],
    ask: dict[str, Any],
) -> dict[str, Any]:
    """The engines and the winglets, placed by the person's fuzzy clicks: each one's main colour read off the photo,
    and the details the person names (`ask`: an engine's lower band and a line over it, a winglet's root, each by
    colour) found where they sit. With each part's outline and each level found, in the photo's pixels, to show."""
    data = load_json(Path(fitted["shape"]))
    fixed = sampled(photo, names, samples)
    out: dict[str, Any] = {}
    if fixed is None:
        return out
    k = {n: i for i, n in enumerate(names)}
    if data.get("engines") and "engine-front" in clicks and "engine-back" in clicks:
        where = part_where(photo, fitted, "engine", clicks)
        xs, ys, lab_, sure, _ = _read_grid(photo, where, 40, 32, -0.97, 0.97, fixed)
        body = (xs > 0.12) & (xs < 0.88)
        vals = lab_[:, body][sure[:, body]]
        e: dict[str, Any] = {
            "ring": [where(x, y) for x, y in ring_of(-1.0, 1.0)],
            # Where any level up the nacelle is in the photo (x every 0.05, y every 0.05 from −1 to 1), to draw a line
            # the person moves.
            "mesh": [[where(x / 20, -1 + y / 20) for x in range(21)] for y in range(41)],
        }
        if vals.size:
            cowling = int(np.argmax(np.bincount(vals, minlength=len(names))))
            e["cowling"] = names[cowling]
            seen = seen_bands(lab_, sure, body, cowling)
            if seen:
                e["seen"] = {"band": names[seen[0]], **({"line": names[seen[1]]} if len(seen) > 1 else {})}
        a = ask.get("engine") or {}
        order = [k[c] for c in (a.get("band"), a.get("line")) if c in k]
        if order:
            levels = _levels(lab_, sure, ys, body, order)
            e["levels"] = levels
            e["lines"] = [[where(x / 20, lv) for x in range(21)] if lv is not None else None for lv in levels]
        out["engine"] = e
    if (data.get("wingtip") or {}).get("front") and "winglet-root" in clicks and "winglet-tip" in clicks:
        clicks = dict(clicks)
        swapped = clicks["winglet-root"][1] < clicks["winglet-tip"][1]
        if swapped:
            # A winglet turns up from the wing: its root is the lower click in the photo, whichever was named which.
            clicks["winglet-root"], clicks["winglet-tip"] = clicks["winglet-tip"], clicks["winglet-root"]
        where = part_where(photo, fitted, "winglet", clicks)
        xs, ys, lab_, sure, _ = _read_grid(photo, where, 24, 32, 0.0, 1.0, fixed)
        w: dict[str, Any] = {
            "ring": [where(x, y) for x, y in ring_of(0.0, 1.0)],
            "mesh": [[where(x / 20, y / 40) for x in range(21)] for y in range(41)],
            **({"swapped": True} if swapped else {}),
        }
        # The main colour from the upper three quarters (its root sits in front of the wing and the fuselage), across
        # the whole outline: a rough click on an edge, not the middle, is what the wider snap is for.
        upper = ys > 0.25
        vals = lab_[upper][sure[upper]]
        if vals.size:
            outer = int(np.argmax(np.bincount(vals, minlength=len(names))))
            w["outer"] = names[outer]
            # A root of another colour: in each column, the colour right under the outer one (the fuselage behind
            # shows lower down, so the rows nearest the root alone would read it), the commonest of them.
            # A thin root may be a single cell, so short runs count; the fuselage's own colour (`behind`, from the
            # paint step) isn't taken for a root: at the root's end the outline overlaps the fuselage.
            behind = k.get(ask.get("behind") or "")
            votes: dict[int, int] = {}
            for c in range(lab_.shape[1]):
                runs = _runs([int(lab_[r, c]) if sure[r, c] else -1 for r in range(len(ys))], 1)
                tops = [i for i, r in enumerate(runs) if r[0] == outer and r[2] - r[1] >= 2]
                if tops and tops[0] > 0:
                    under = runs[tops[0] - 1][0]
                    if under != behind:
                        votes[under] = votes.get(under, 0) + 1
            if votes:
                r, k_ = max(votes.items(), key=lambda kv: kv[1])
                if k_ >= 3:
                    w["seen"] = {"root": names[r]}
        root = (ask.get("winglet") or {}).get("root")
        if root in k:
            # Every column of the outline: one that starts on the fuselage behind (not the root's colour) is passed by.
            levels = _levels(lab_, sure, ys, np.ones_like(xs, dtype=bool), [k[root]])
            w["levels"] = levels
            w["lines"] = [[where(x / 20, lv) for x in range(21)] if lv is not None else None for lv in levels]
        out["winglet"] = w
    return out


def lab_array(a: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """`lab` for an array of sRGB colours (…, 3)."""
    c = to_linear(np.asarray(a, dtype=np.float64).reshape(-1, 3))
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = (c @ m.T) / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    out = np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1)
    return out.reshape(np.asarray(a).shape)


def _grow(m: npt.NDArray[np.bool_], n: int = 1) -> npt.NDArray[np.bool_]:
    o = m.copy()
    for _ in range(n):
        p = o.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                o |= np.roll(np.roll(p, dy, 0), dx, 1)
    return o


def _shrink(m: npt.NDArray[np.bool_], n: int = 1) -> npt.NDArray[np.bool_]:
    return ~_grow(~m, n)


def _components(mask: npt.NDArray[np.bool_]) -> list[npt.NDArray[np.intp]]:
    """The mask's 8-connected regions, each as an array of (row, col)."""
    rows, cols = mask.shape
    seen = np.zeros_like(mask)
    out = []
    for r0, c0 in np.argwhere(mask):
        if seen[r0, c0]:
            continue
        seen[r0, c0] = True
        stack, cells = [(int(r0), int(c0))], []
        while stack:
            r, c = stack.pop()
            cells.append((r, c))
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < rows and 0 <= cc < cols and mask[rr, cc] and not seen[rr, cc]:
                        seen[rr, cc] = True
                        stack.append((rr, cc))
        out.append(np.array(cells))
    return out


def _blockers(shape: Shape, data: dict[str, Any]) -> list[list[XY]]:
    """What hides the fuselage's side or isn't paint on it, in its side view (meters back, up): the engines and the
    wing (`in_front`), the tailplane, and the cockpit windows."""
    out = in_front(shape, data)
    st = data.get("stabilizer") or {}
    if st.get("leading") and st.get("trailing") and st.get("z"):
        lead, trail, zs = sorted(st["leading"]), sorted(st["trailing"]), sorted(st["z"])
        z0, z1 = zs[0][1], zs[-1][1]
        out.append(
            [
                (lead[0][1] - 0.2, z0 - 0.35),
                (trail[0][1] + 0.2, z0 - 0.35),
                (trail[-1][1] + 0.2, z1 + 0.35),
                (lead[-1][1] - 0.2, z1 + 0.35),
            ]
        )
    for w in (data.get("cockpit") or {}).get("windows") or []:
        x0, x1 = min(q[0] for q in w) - 0.1, max(q[0] for q in w) + 0.1
        z0, z1 = min(q[1] for q in w) - 0.1, max(q[1] for q in w) + 0.1
        out.append([(x0, z0), (x1, z0), (x1, z1), (x0, z1)])
    return out


def hidden_cells(shape: Shape, data: dict[str, Any], xs: Any, ys: Any) -> npt.NDArray[np.bool_]:
    """Which cells of the fuselage's grid aren't its paint as photographed: behind what stands in front (`_blockers`:
    engines, wing, tailplane, cockpit windows) or a cabin window or door."""
    blockers = _blockers(shape, data)
    cab = data.get("cabin") or {}
    wins, doors = cab.get("windows") or {}, cab.get("doors") or []
    out = np.zeros((len(ys), len(xs)), dtype=bool)
    for r, y in enumerate(ys):
        for c, x in enumerate(xs):
            m = float(x) * shape.length
            zc, rad = heights(shape, m)
            z = zc + rad * math.sin(float(y) * math.pi / 2)
            hidden = any(inside((m, z), poly) for poly in blockers)
            if not hidden and wins.get("z") and wins["z"][0] - 0.06 <= z <= wins["z"][1] + 0.06:
                hidden = any(abs(m - wx) <= wins.get("width", 0.25) / 2 + 0.06 for wx in wins.get("x", []))
            if not hidden:
                hidden = any(
                    dd["x"][0] - 0.08 <= m <= dd["x"][1] + 0.08 and dd["z"][0] - 0.08 <= z <= dd["z"][1] + 0.08
                    for dd in doors
                )
            out[r, c] = hidden
    return out


def find_marks(
    photo: Path,
    fitted: dict[str, Any],
    livery: Livery,
    names: list[str],
    samples: list[str],
    skip_px: list[tuple[float, float, float, float]],
) -> list[dict[str, Any]]:
    """What's painted on the fin and the fuselage that the scheme so far doesn't explain: candidates for logos (the
    bench, docs/BENCH.md). Each cell of the part's grid against how the paint the scheme puts there looks in that row
    of the photo (shade down a side, light across a fin); what differs, less the windows, the doors, the cockpit,
    what stands in front (engines, wing, winglet, tailplane) and the text found (`skip_px`, photo boxes), joined
    into regions; thin slivers along an edge or a paint line dropped. Each: its part, its box in the photo, its share
    of the part, and the named colours in it."""
    data = load_json(Path(fitted["shape"]))
    shape = Shape(data)
    fixed = sampled(photo, names, samples)
    if fixed is None:
        return []
    found = []
    for part in ("fuselage", "fin"):
        xs, ys, rgb, seen = read_part(photo, fitted, shape, part, [])
        rows, cols = len(ys), len(xs)
        px = np.array([project(shape, fitted, part, float(x), float(y)) for y in ys for x in xs]).reshape(rows, cols, 2)
        expect = scheme_labels(livery, part, names, xs, ys)
        labels, _, sure = classify_sure(rgb, seen, fixed, False, fixed)
        lab_ = lab_array(rgb)
        ref = np.zeros((rows, len(names), 3))
        for k in range(len(names)):
            is_k = (labels == k) & sure & seen
            have = [r for r in range(rows) if is_k[r].sum() >= 5]
            whole = np.median(lab_[is_k], 0) if is_k.any() else lab_array(fixed[k : k + 1])[0]
            for r in range(rows):
                near = min(have, key=lambda q: abs(q - r)) if have else None
                ref[r, k] = np.median(lab_[near][is_k[near]], 0) if near is not None else whole
        want = ref[np.arange(rows)[:, None], np.clip(expect, 0, None)]
        d = lab_ - want
        # Lightness counts for less: shade and light off the ground change it most.
        diff = np.sqrt((0.4 * d[..., 0]) ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2)
        mask = seen & (expect >= 0) & (diff > 20)
        if part == "fuselage":
            mask &= ~hidden_cells(shape, data, xs, ys)
            if (data.get("wingtip") or {}).get("front"):
                ring = np.array([winglet_px(data, fitted, x, y) for x, y in ring_of(-0.2, 1.2)])
                (x0, y0), (x1, y1) = ring.min(0), ring.max(0)
                pad = 0.25 * (x1 - x0)
                mask &= ~(
                    (px[..., 0] >= x0 - pad)
                    & (px[..., 0] <= x1 + pad)
                    & (px[..., 1] >= y0 - pad)
                    & (px[..., 1] <= y1 + pad)
                )
        for x0, y0, x1, y1 in skip_px:
            mask &= ~((px[..., 0] >= x0 - 4) & (px[..., 0] <= x1 + 4) & (px[..., 1] >= y0 - 4) & (px[..., 1] <= y1 + 4))
        # A logo's strokes joined (the harp is thin lines): grown by a cell, then shrunk back.
        mask = _shrink(_grow(mask)) & seen
        edge = seen & ~_shrink(seen, 2)
        seam = _grow(expect != np.roll(expect, 1, 0), 2) | _grow(expect != np.roll(expect, 1, 1), 2)
        total = int(seen.sum())
        regions = []
        for cells in _components(mask):
            h, w = np.ptp(cells, 0) + 1
            n = len(cells)
            if n < max(15, (0.003 if part == "fin" else 0.004) * total):
                continue
            if max(h, w) / min(h, w) > (8 if part == "fin" else 6) or n / (h * w) < (0.08 if part == "fin" else 0.2):
                continue
            along = (edge[cells[:, 0], cells[:, 1]] | seam[cells[:, 0], cells[:, 1]]).mean()
            if along > 0.6:
                continue
            regions.append(cells)
        # Pieces of one mark (a harp's head apart from its strings) joined when their boxes are close.
        merged: list[npt.NDArray[np.intp]] = []
        for cells in sorted(regions, key=len, reverse=True):
            lo, hi = cells.min(0), cells.max(0)
            for i, m in enumerate(merged):
                mlo, mhi = m.min(0), m.max(0)
                if (lo <= mhi + 4).all() and (mlo <= hi + 4).all():
                    merged[i] = np.concatenate([m, cells])
                    break
            else:
                merged.append(cells)
        for cells in merged:
            pts = px[cells[:, 0], cells[:, 1]]
            counts = np.bincount(labels[cells[:, 0], cells[:, 1]][sure[cells[:, 0], cells[:, 1]]], minlength=len(names))
            named = [names[k] for k in np.argsort(-counts) if counts[k] >= 0.1 * max(1, int(counts.sum()))]
            found.append(
                {
                    "part": part,
                    "box": [
                        float(pts[:, 0].min()),
                        float(pts[:, 1].min()),
                        float(pts[:, 0].max()),
                        float(pts[:, 1].max()),
                    ],
                    "share": round(len(cells) / max(1, total), 4),
                    "colors": named,
                    "unnamed": round(1 - float(sure[cells[:, 0], cells[:, 1]].mean()), 2),
                }
            )
    return found


def scheme_labels(livery: Livery, part: str, names: list[str], xs: Any, ys: Any) -> npt.NDArray[np.intp]:
    """The scheme's colour at each grid sample (an index into `names`, -1 for a colour not among them)."""
    rows, cols = len(ys), len(xs)
    lo, hi = (-1.0, 1.0) if part == "fuselage" else (0.0, 1.0)
    p: Any = livery.get(part) or {}
    index = {n: i for i, n in enumerate(names)}
    img = Image.new("I", (cols, rows), index.get(p.get("base", ""), -1))
    g = ImageDraw.Draw(img)

    def to_grid(x: float, y: float) -> XY:
        return (x - xs[0]) / (xs[-1] - xs[0]) * (cols - 1), (hi - y) / (hi - lo) * (rows - 1)

    for area in p.get("areas") or []:
        if area.get("side") not in (None, "both", "left"):
            continue
        poly = fuselage_polygon(area, lo, hi) if part == "fuselage" else area_polygon(area, lo, hi)
        if len(poly) >= 3:
            g.polygon([to_grid(x, y) for x, y in poly], fill=index.get(area["color"], -1))
    return np.asarray(img, dtype=np.intp)


def agreement(
    photo: Path,
    fitted: dict[str, Any],
    livery: Livery,
    part: str,
    names: list[str],
    samples: list[str],
    hide: list[str] | None = None,
    shade: bool = True,
) -> dict[str, Any]:
    """How much of the part the photo shows agrees with the scheme's colours there (`percent`), with the maps behind
    it: the photo's colour per sample (`labels`), the scheme's (`want`), what counts (`seen`) and where they agree."""
    shape = Shape(load_json(Path(fitted["shape"])))
    xs, ys, rgb, seen = read_part(photo, fitted, shape, part, hide or [])
    labels, _, sure = classify_sure(rgb, seen, palette_ref(livery, names), shade, sampled(photo, names, samples))
    seen = seen & sure  # windows, titles, shadows: neither for nor against
    want = scheme_labels(livery, part, names, xs, ys)
    agree = (labels == want) & seen
    percent = 100 * float(agree.sum()) / max(float(seen.sum()), 1.0)
    return {"percent": percent, "labels": labels, "want": want, "seen": seen, "agree": agree, "xs": xs, "ys": ys}


def score(args: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="photo_trace.py score")
    ap.add_argument("photo", type=Path)
    ap.add_argument("fit", type=Path)
    ap.add_argument("scheme", type=Path)
    ap.add_argument("--part", default="fuselage", choices=["fuselage", "fin"])
    ap.add_argument("--colors", required=True)
    ap.add_argument("--hide", action="append", default=[])
    ap.add_argument("--no-shade", action="store_true")
    ap.add_argument("--sample", action="append", default=[], help="NAME=X,Y: a spot of that colour in this photo")
    ap.add_argument("--png", type=Path, help="where they disagree, in the part's space")
    a = ap.parse_args(args)
    fitted = json.loads(a.fit.read_text())
    names = a.colors.split(",")
    r = agreement(a.photo, fitted, scheme_on(a.scheme, fitted), a.part, names, a.sample, a.hide, not a.no_shade)
    labels, want, seen, agree = r["labels"], r["want"], r["seen"], r["agree"]
    xs, ys = r["xs"], r["ys"]
    print(f"{a.scheme.name}: {r['percent']:.1f}% of the {a.part} seen in the photo agrees")
    for k, n in enumerate(names):
        photo_k = (labels == k) & seen
        if photo_k.any():
            print(
                f"  {n}: {100 * photo_k.mean() / max(seen.mean(), 1e-9):.0f}% of the photo, "
                f"{100 * ((want == k) & photo_k).sum() / photo_k.sum():.0f}% of that matched"
            )
    if a.png:
        img = np.zeros((*labels.shape, 3), dtype=np.uint8) + 40
        img[agree] = (90, 170, 110)
        img[seen & ~agree] = (220, 70, 60)
        Image.fromarray(img).resize((len(xs) * 2, len(ys) * 2), Image.Resampling.NEAREST).save(a.png)


def main() -> int:
    commands = {"align": align, "trace": trace, "probe": probe, "overlay": overlay, "fields": fields, "score": score}
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print(__doc__)
        return 2
    commands[sys.argv[1]](sys.argv[2:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
