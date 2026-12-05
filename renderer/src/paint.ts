// A part's paint through any mapping of its own space, shared by the side view (side.ts), the below view and the
// textures (texture.ts): areas, the fuselage's paint and glass and doors, and where lettering stays on the paint.

import { COCKPIT_FRAME, COCKPIT_GLASS, UNPAINTED_FUSELAGE, WINDOW_GLASS, WINDOW_RIM } from './colors.js';
import type { EngineGeometry, Geometry, Mapping } from './geometry.js';
import { doorShape, fromHeight, inside, rect, toHeight, WINDOW_BAND } from './geometry.js';
import type { Area, Livery, Point, Title } from './scheme.js';
import { areaPolygon, densify, densifyArea, showsOn, svgElement } from './svg.js';
import type { Attributes, Canvas, Element } from './svg.js';

type Side = 'left' | 'right';

/** Paints a part's areas, in order, mapped through its own coordinates. */
export function drawAreas(
  areas: Area[] | undefined,
  side: Side,
  yRange: [number, number],
  mapping: Mapping,
  canvas: Canvas,
  parent: Element,
  /** Moves the area's own points before they're drawn (a tail engine's: the fin's space carried down, side.ts). */
  adjust: (p: Point, area: Area) => Point = (p) => p,
  /** The part's lowest and highest y, where an area's outline stays sharp (default: `yRange`). */
  edges: [number, number] = yRange,
  /** The fuselage: edges straight as seen from the side, not in y (an angle round it). */
  heights = false,
): void {
  for (const area of areas ?? []) {
    if (!showsOn(area, side)) continue;
    const outline = areaPolygon(area, ...yRange, edges, heights).map((p) => adjust(p, area));
    // A curve's own points are close already; a straight outline gets points along every edge, as always.
    const dense = area.smooth === true ? densifyArea(outline) : densify(outline);
    const polygon = dense.map(([x, y]) => mapping(x, heights ? fromHeight(y) : y));
    canvas.polygon(polygon, areaFill(area, dense, polygon, canvas, heights), parent);
  }
}

/**
 * An area's fill: its color, or its gradient (docs/COORDINATES.md › Gradients) laid over the drawing. `outline` is
 * the area's outline in its part's space (side-view heights on the fuselage, `heights`) and `drawn` the same points
 * where they're drawn. The part's space is mapped to the drawing by the affine map that fits those points best, so
 * the fade's lines across it fall where they are in the part's space: exactly where the mapping is affine (a flat
 * texture, a straight-edged fin's band), within the area's bend elsewhere.
 */
export function areaFill(
  area: Area,
  outline: readonly Point[],
  drawn: readonly Point[],
  canvas: Canvas,
  heights = false,
): string {
  const g = area.gradient;
  const fallback = canvas.color(area.color);
  if (!g || g.stops.length === 0) return fallback;
  const stops = g.stops.map(([offset, color]) => [offset, canvas.color(color, fallback)] as const);
  const own = (p: readonly [number, number]): Point => [p[0], heights ? toHeight(p[1]) : p[1]];
  const ends = gradientEnds(outline, drawn, own(g.from), own(g.to));
  return ends ? canvas.gradient(stops, ...ends) : fallback;
}

/**
 * Where a gradient from `from` to `to` in a part's space runs in a drawing, given points of the part (`source`) and
 * where they're drawn (`drawn`): through the best-fitting affine map, so its lines of one paint stay those of the
 * part's space. Undefined when the points don't span an area or the gradient has no length.
 */
export function gradientEnds(
  source: readonly Point[],
  drawn: readonly Point[],
  from: Point,
  to: Point,
): [Point, Point] | undefined {
  const pairs = source.slice(0, drawn.length).map((p, i): [Point, Point] => [p, drawn[i] ?? p]);
  const n = pairs.length;
  if (n < 3) return undefined;
  // Least squares, centered: drawn − its mean = A (source − its mean).
  const mean = (k: 0 | 1, c: 0 | 1): number => pairs.reduce((sum, pair) => sum + pair[k][c], 0) / n;
  const [sx, sy, dx, dy] = [mean(0, 0), mean(0, 1), mean(1, 0), mean(1, 1)];
  let [xx, xy, yy, ux, uy, vx, vy] = [0, 0, 0, 0, 0, 0, 0];
  for (const [[px, py], [qx, qy]] of pairs) {
    const [a, b, u, v] = [px - sx, py - sy, qx - dx, qy - dy];
    xx += a * a;
    xy += a * b;
    yy += b * b;
    ux += u * a;
    uy += u * b;
    vx += v * a;
    vy += v * b;
  }
  const det = xx * yy - xy * xy;
  if (Math.abs(det) < 1e-12 * (xx * yy || 1)) return undefined;
  // A = [[a11, a12], [a21, a22]], each row solving its drawn coordinate.
  const a11 = (ux * yy - uy * xy) / det,
    a12 = (uy * xx - ux * xy) / det;
  const a21 = (vx * yy - vy * xy) / det,
    a22 = (vy * xx - vx * xy) / det;
  const at = (p: Point): Point => [
    dx + a11 * (p[0] - sx) + a12 * (p[1] - sy),
    dy + a21 * (p[0] - sx) + a22 * (p[1] - sy),
  ];
  // The fade's direction in the part's space, d = to − from, carried over as A^−T d / |d|²: the drawing's gradient
  // vector, square to its lines of one paint.
  const ex = to[0] - from[0],
    ey = to[1] - from[1];
  const length2 = ex * ex + ey * ey;
  const aDet = a11 * a22 - a12 * a21;
  if (length2 === 0 || Math.abs(aDet) < 1e-12) return undefined;
  const gx = (a22 * ex - a21 * ey) / aDet / length2;
  const gy = (-a12 * ex + a11 * ey) / aDet / length2;
  const g2 = gx * gx + gy * gy;
  if (g2 === 0) return undefined;
  const start = at(from);
  return [start, [start[0] + gx / g2, start[1] + gy / g2]];
}

/** The fuselage's paint at (x, y), as the scheme names it: its last area there, else its base. */
function bodyPaint(livery: Livery, side: Side, x: number, y: number): string {
  const fuselage = livery.fuselage;
  let color = fuselage?.base ?? UNPAINTED_FUSELAGE;
  const probe: Point = [x, toHeight(y)];
  for (const area of fuselage?.areas ?? []) {
    if (!showsOn(area, side)) continue;
    if (inside(probe, areaPolygon(area, -1, 1, [-1, 1], true))) color = area.color;
  }
  return color;
}

/** The fuselage's paint at (x, y): its last area there, else its base. */
function bodyColor(livery: Livery, side: Side, canvas: Canvas, x: number, y: number): string {
  return canvas.color(bodyPaint(livery, side, x, y));
}

/**
 * A rear-mounted engine's stub pylon, as the scheme names its paint: `engines.pylon`, else the fuselage's paint where
 * it meets the fuselage (it's faired into the body: QantasLink's red tail runs onto it).
 */
export function stubPylonPaint(livery: Livery, side: Side, engine: EngineGeometry): string | undefined {
  const root = engine.stubPylon?.root;
  return livery.engines?.pylon ?? (root ? bodyPaint(livery, side, root[0], root[1]) : undefined);
}

/** Where the paint changes along a line of fuselage y from x `from` to `to`: each run's start and colour. */
export function runs(
  livery: Livery,
  side: Side,
  canvas: Canvas,
  y: number,
  from: number,
  to: number,
  step: number,
): { x: number; color: string }[] {
  const out: { x: number; color: string }[] = [];
  for (let x = from; x <= to; x += step) {
    const color = bodyColor(livery, side, canvas, x, y);
    if (out.at(-1)?.color !== color) out.push({ x, color });
  }
  return out;
}

/**
 * How light falls on a body seen from the side: white or black over its paint by `y` (−1 the belly, 1 the crown, as
 * docs/COORDINATES.md unrolls it; positive lighter), in bands following the body, so the shading tapers with the nose and tail.
 */
export type Light = readonly (readonly [number, number])[];

/**
 * Polished metal's reflections, as photos of it show them from the side: the sky's light along the upper side, a
 * darker line of the horizon just below the middle, the ground's dull light on the belly. Over the base only; paint
 * over it stays solid. The side view only: a texture is lit by its 3D view instead.
 */
export const POLISH: Light = [
  [-1, 0.16],
  [-0.7, 0.06],
  [-0.45, -0.14],
  [-0.25, -0.3],
  [-0.08, -0.08],
  [0.1, 0.16],
  [0.35, 0.55],
  [0.55, 0.4],
  [0.8, 0.08],
  [1, -0.06],
];

/**
 * A painted round body under a high sun (`DrawOptions.shading`): a soft highlight a third of the way down from the
 * top, the side in full light, then darker round toward the belly, with a little light thrown back up off the ground
 * at its very bottom. Gentle: it's to read as round, not to change the scheme's colors.
 */
export const ROUND: Light = [
  [-1, -0.36],
  [-0.93, -0.3],
  [-0.8, -0.36],
  [-0.55, -0.24],
  [-0.25, -0.1],
  [0.05, 0],
  [0.35, 0.08],
  [0.55, 0.22],
  [0.75, 0.16],
  [0.9, -0.02],
  [1, -0.2],
];

/** Bands to a unit of y: lit, the blur over them hides their steps; unlit polished metal, fine enough to shade. */
const LIGHT_BANDS = 10;
const POLISH_BANDS = 20;

/**
 * `light` laid over a part through its mapping, into `group` (clipped to the part), scaled by `strength`. `blur`
 * (drawing units) softens the bands' steps; the part's clip keeps it inside.
 */
export function shade(canvas: Canvas, mapping: Mapping, group: Element, light: Light, blur = 0, strength = 1): void {
  const at = (y: number): number => {
    const i = light.findIndex(([py]) => py >= y);
    if (i <= 0) return light[0]?.[1] ?? 0;
    const [y0, v0] = light[i - 1] ?? [y, 0];
    const [y1, v1] = light[i] ?? [y, 0];
    return v0 + ((v1 - v0) * (y - y0)) / (y1 - y0);
  };
  // Unlit (no blur), the bands as polished metal has always been drawn; lit, half as many, softened and simplified.
  const lit = blur > 0;
  const layer = lit ? svgElement('g', { filter: canvas.blur(blur) }, group) : group;
  const n = (lit ? LIGHT_BANDS : POLISH_BANDS) * 2;
  for (let k = 0; k < n; k++) {
    // Lit, the outermost bands reach past the part, so the blur doesn't fade its edge in from nothing.
    const top = -1 + (2 * k) / n;
    const bottom = top + 2 / n;
    const v = strength * at((top + bottom) / 2);
    const y0 = lit && k === 0 ? -1.3 : top;
    const y1 = lit && k === n - 1 ? 1.3 : bottom;
    if (Math.abs(v) < 0.01) continue;
    const band = densify(lit ? rect(-0.05, y0, 1.05, y1) : rect(-0.01, y0, 1.01, y1)).map(([x, y]) => mapping(x, y));
    canvas.polygon(lit ? simplify(band, 0.08) : band, v > 0 ? '#FFFFFF' : '#000000', layer, {
      'fill-opacity': Math.round(Math.abs(v) * 100) / 100,
    });
  }
}

/**
 * A closed outline with the points it doesn't need dropped (Ramer-Douglas-Peucker): none moves the line more than
 * `tolerance` drawing units. A light band's long edges are densified to follow the body's taper and are straight
 * along the cabin; under a blur a tenth of a unit is invisible, and it keeps the drawing small.
 */
function simplify(points: readonly Point[], tolerance: number): Point[] {
  if (points.length < 4) return [...points];
  // Closed: split at the point farthest from the first, and simplify each half as an open line.
  const [fx, fy] = points[0] ?? [0, 0];
  let far = 1;
  points.forEach(([x, y], i) => {
    const [gx, gy] = points[far] ?? [0, 0];
    if (Math.hypot(x - fx, y - fy) > Math.hypot(gx - fx, gy - fy)) far = i;
  });
  const closed = [...points, points[0] ?? [0, 0]];
  const keep = new Uint8Array(closed.length);
  keep[0] = 1;
  keep[far] = 1;
  const stack: [number, number][] = [
    [0, far],
    [far, closed.length - 1],
  ];
  while (stack.length) {
    const [from, to] = stack.pop() ?? [0, 0];
    const [ax, ay] = closed[from] ?? [0, 0];
    const [bx, by] = closed[to] ?? [0, 0];
    const length = Math.hypot(bx - ax, by - ay) || 1;
    let worst = -1;
    let at = -1;
    for (let i = from + 1; i < to; i++) {
      const [px, py] = closed[i] ?? [0, 0];
      const d = Math.abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length;
      if (d > worst) [worst, at] = [d, i];
    }
    if (worst > tolerance) {
      keep[at] = 1;
      stack.push([from, at], [at, to]);
    }
  }
  return points.filter((_, i) => keep[i]);
}

/** Polished metal's reflections over a fuselage's base (`POLISH`). */
export function polish(canvas: Canvas, mapping: Mapping, group: Element, blur = 0): void {
  shade(canvas, mapping, group, POLISH, blur);
}

/**
 * The fuselage's paint over its base: areas, radome, and the paint round the glass (a cockpit mask, a dark window
 * band), through any mapping of fuselage space: the side view's, or a texture's.
 */
export function paintFuselage(
  livery: Livery,
  side: Side,
  canvas: Canvas,
  geometry: Geometry,
  mapping: Mapping,
  group: Element,
): void {
  const { cabin, cockpit } = geometry.shape;
  const fuselage = livery.fuselage ?? { base: UNPAINTED_FUSELAGE };
  const paint = (region: Point[], color: string, attributes: Attributes = {}): void => {
    canvas.polygon(
      densify(region).map(([x, y]) => mapping(x, y)),
      color,
      group,
      attributes,
    );
  };
  drawAreas(fuselage.areas, side, [-1, 1], mapping, canvas, group, undefined, undefined, true);
  if (fuselage.radome) {
    const to = fuselage.radome.to ?? 0.025;
    paint(rect(0, -1, to, 1), canvas.color(fuselage.radome.color));
  }
  const panes = geometry.measured?.glass.cockpit;
  if (fuselage.cockpitWindows?.mask && panes?.length) {
    // On a measured type, round the panes themselves, shaped as they're seen: their outline grown by a margin,
    // straight along the top and bottom, following the glass round the nose, the aft end slightly rounded. The
    // generic box below is placed for the built-in shapes' nose only.
    const seen = panes.flat().map(([x, y]) => mapping(x, y));
    // A metre along the fuselage, in the picture; the mask reaches 0.15 m round the glass.
    const [ax] = mapping(0, 0);
    const [bx] = mapping(geometry.share(1), 0);
    canvas.polygon(maskAround(seen, Math.abs(bx - ax) * 0.15), canvas.color(fuselage.cockpitWindows.mask), group);
  } else if (fuselage.cockpitWindows?.mask && !geometry.measured?.hump?.glass.cockpit.length) {
    // The mask reaches about half a meter round the glass.
    const x0 = geometry.share(cockpit.from - 0.5);
    const x1 = geometry.share(cockpit.to + 0.55);
    const mask: Point[] = [
      [x0, 0.12],
      [x1, 0.12],
      [x1, 0.52],
      [x0 + 0.1 * (x1 - x0), 0.56],
    ];
    paint(mask, canvas.color(fuselage.cockpitWindows.mask));
  }
  if (fuselage.windows === 'lined') {
    paint(rect(geometry.share(cabin.from - 0.2), 0.04, geometry.share(cabin.to + 0.4), 0.21), WINDOW_GLASS, {
      opacity: 0.85,
    });
  }
}

/** A cockpit mask round the panes, in the picture: their convex outline (straight between panes) grown by `m`. */
export function maskAround(points: readonly Point[], m: number): Point[] {
  const sorted = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o: Point, a: Point, b: Point): number => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const chain = (list: Point[]): Point[] => {
    const out: Point[] = [];
    for (const p of list) {
      while (out.length >= 2 && cross(out[out.length - 2] ?? p, out[out.length - 1] ?? p, p) <= 0) out.pop();
      out.push(p);
    }
    return out.slice(0, -1);
  };
  const hull = [...chain(sorted), ...chain([...sorted].reverse())];
  // Each edge pushed out by m, corners rounded: a few points round each vertex between its edges' normals.
  const out: Point[] = [];
  hull.forEach((p, i) => {
    const prev = hull[(i - 1 + hull.length) % hull.length] ?? p;
    const next = hull[(i + 1) % hull.length] ?? p;
    const normal = (a: Point, b: Point): number => Math.atan2(-(b[0] - a[0]), b[1] - a[1]);
    const a0 = normal(prev, p);
    let a1 = normal(p, next);
    while (a1 < a0) a1 += 2 * Math.PI;
    if (a1 - a0 > Math.PI) a1 -= 2 * Math.PI;
    for (let k = 0; k <= 4; k++) {
      const a = a0 + ((a1 - a0) * k) / 4;
      out.push([p[0] + m * Math.cos(a), p[1] + m * Math.sin(a)]);
    }
  });
  return out;
}

/** How far ahead of the paint's end (a share of the part's x) lettering and logos stop. */
export const PAINT_MARGIN = 0.03;

/**
 * A title on a part whose paint ends short of its end (an engine's fan cowl: its core behind is bare metal) kept on
 * the paint: made smaller from its start, kept about its middle up the part, until it ends `PAINT_MARGIN` short of
 * `end`, to 40% of its size. Southwest's "Southwest.com", measured to 80% of a 737's nacelle, stays on the cowl of a
 * nacelle whose cowl is shorter.
 */
export function onThePaint(title: Title, end: number): Title {
  const run = title.length;
  if (!run) return title;
  const room = end - PAINT_MARGIN - title.at[0];
  if (title.at[0] + run <= end - PAINT_MARGIN) return title;
  const k = Math.max(room / run, 0.4);
  return {
    ...title,
    length: run * k,
    height: title.height * k,
    at: [title.at[0], title.at[1] + (title.height * (1 - k)) / 2],
  };
}

/** A main door's height on a built-in shape, from its sill to its top, as shares of the fuselage's radius. */
const DOOR_SILL = -0.27;
const DOOR_TOP = 0.7;
/** Door outlines: a seam a little darker than whatever paint it crosses (black, part-transparent), this wide. */
const DOOR_LINE_M = 0.035;
const DOOR_LINE_OPACITY = 0.3;
const CARGO_LINE_OPACITY = 0.16;

/** A door's seam (`kind` its kind) as stroke attributes, at `perMetre` pixels to a meter. */
export function doorSeam(kind: 'door' | 'exit' | 'cargo', perMetre: number): Attributes {
  return {
    stroke: '#000',
    'stroke-opacity': kind === 'cargo' ? CARGO_LINE_OPACITY : DOOR_LINE_OPACITY,
    'stroke-width': Math.round(DOOR_LINE_M * perMetre * 100) / 100,
    'stroke-linejoin': 'round',
  };
}

/**
 * The doors, over the paint and the windows: each one's outline as a thin dark seam, and a main door's small
 * window. Where they are comes from the shape (a measured type's doors exactly; a built-in shape's door gaps at a
 * standard height), never the scheme. A door on one side only (a cargo door on the right) is drawn on that side.
 */
export function paintDoors(canvas: Canvas, geometry: Geometry, side: Side, mapping: Mapping, group: Element): void {
  const radius = geometry.shape.fuselage.radius;
  const toFuselage = ([m, z]: Point): Point => [geometry.share(m), fromHeight(z / radius)];
  const doors =
    geometry.measured?.doors ??
    geometry.shape.cabin.doors.map(([from, to]) =>
      doorShape('door', [from, to], [DOOR_SILL * radius, DOOR_TOP * radius], toFuselage),
    );
  const [ax, ay] = mapping(0, 0);
  const [bx, by] = mapping(geometry.share(1), 0);
  const perMetre = Math.hypot(bx - ax, by - ay);
  for (const door of doors) {
    if (door.side && door.side !== side) continue;
    canvas.polygon(
      densify(door.outline, true, 2).map(([x, y]) => mapping(x, y)),
      'none',
      group,
      doorSeam(door.kind, perMetre),
    );
    if (door.window)
      canvas.polygon(
        door.window.map(([x, y]) => mapping(x, y)),
        WINDOW_GLASS,
        group,
      );
  }
}

/**
 * A built-in shape's windshield, wrapping round the nose: the front pane reaching forward of the cockpit's start, its
 * top edge dropping toward the nose, then the side panes, each behind a thin frame post. Each pane's corners are
 * (share of the cockpit's length from its start, fuselage y), and flagged where they're just aft of a post.
 */
const WINDSHIELD: (readonly [along: number, y: number, afterPost?: true])[][] = [
  [
    [-0.35, 0.27],
    [0.3, 0.22],
    [0.3, 0.45],
    [-0.2, 0.38],
  ],
  [
    [0.3, 0.22, true],
    [0.66, 0.22],
    [0.66, 0.46],
    [0.3, 0.45, true],
  ],
  [
    [0.66, 0.22, true],
    [1, 0.22],
    [1, 0.4],
    [0.66, 0.46, true],
  ],
];
/** The windshield's frame posts' width, in meters. */
const WINDSHIELD_POST = 0.08;

/** The cabin and cockpit windows, through any mapping of fuselage space. */
/**
 * A cabin window, from its four corners as drawn (in order round it): a rounded pane, as real cabin windows are,
 * with a light rim. Any other outline (a door's window) is drawn as it is.
 */
export function cabinWindow(canvas: Canvas, corners: readonly Point[], group: Element): void {
  if (corners.length !== 4) {
    canvas.polygon(corners, WINDOW_GLASS, group);
    return;
  }
  const side = (a: Point, b: Point): number => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const [p0, p1, , p3] = corners as [Point, Point, Point, Point];
  const small = Math.min(side(p0, p1), side(p0, p3));
  // Corners rounded to about half the narrower side: a cabin window's shape.
  const r = small * 0.45;
  const pane: Point[] = [];
  corners.forEach((c, i) => {
    const prev = corners.at(i - 1) ?? c;
    const next = corners.at((i + 1) % 4) ?? c;
    const toward = (p: Point): Point => {
      const d = side(c, p) || 1;
      return [c[0] + ((p[0] - c[0]) * r) / d, c[1] + ((p[1] - c[1]) * r) / d];
    };
    const a = toward(prev);
    const b = toward(next);
    for (let k = 0; k <= 4; k++) {
      const t = k / 4;
      const u = 1 - t;
      pane.push([u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1]]);
    }
  });
  canvas.polygon(pane, WINDOW_GLASS, group, {
    stroke: WINDOW_RIM,
    'stroke-width': Math.round(Math.min(Math.max(small * 0.12, 0.35), 1.5) * 100) / 100,
    'stroke-linejoin': 'round',
  });
}

/** A cabin window under paint that covers it (`windowsCovered`): its middle, in fuselage x, inside one of the stretches. */
function covered(livery: Livery, pane: Point[]): boolean {
  const xs = pane.map(([x]) => x);
  const mid = (Math.min(...xs) + Math.max(...xs)) / 2;
  return (livery.fuselage?.windowsCovered ?? []).some(([from, to]) => mid >= from && mid <= to);
}

export function paintGlass(livery: Livery, canvas: Canvas, geometry: Geometry, mapping: Mapping, group: Element): void {
  const { cabin, cockpit } = geometry.shape;
  const glass = geometry.measured?.glass;
  if (glass) {
    // Each window and pane where the drawing has it.
    if (livery.fuselage?.windows !== 'hidden') {
      for (const pane of glass.cabin) {
        if (covered(livery, pane)) continue;
        cabinWindow(
          canvas,
          pane.map(([x, y]) => mapping(x, y)),
          group,
        );
      }
    }
    for (const pane of glass.cockpit) {
      canvas.polygon(
        densify(pane).map(([x, y]) => mapping(x, y)),
        COCKPIT_GLASS,
        group,
        COCKPIT_FRAME,
      );
    }
    return;
  }
  if (livery.fuselage?.windows !== 'hidden') {
    // A run of cabin windows, with gaps for the doors. A pane is about 0.22 m wide.
    const pane = geometry.share(0.22);
    for (let m = cabin.from; m < cabin.to; m += cabin.pitch) {
      if (cabin.doors.some(([from, to]) => m > from && m < to)) continue;
      const x = geometry.share(m);
      if (
        covered(livery, [
          [x, 0],
          [x + pane, 0],
        ])
      )
        continue;
      cabinWindow(
        canvas,
        rect(x, WINDOW_BAND[0], x + pane, WINDOW_BAND[1]).map(([px, py]) => mapping(px, py)),
        group,
      );
    }
  }
  const width = cockpit.to - cockpit.from;
  const at = (share: number): number => geometry.share(cockpit.from + share * width);
  const post = geometry.share(WINDSHIELD_POST);
  const panes = WINDSHIELD.map((pane) =>
    pane.map(([along, y, afterPost]): Point => [at(along) + (afterPost ? post : 0), y]),
  );
  for (const pane of panes) {
    canvas.polygon(
      densify(pane).map(([x, y]) => mapping(x, y)),
      COCKPIT_GLASS,
      group,
      COCKPIT_FRAME,
    );
  }
}
