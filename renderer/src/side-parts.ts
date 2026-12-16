// The side view's parts as the picture shows them: each part's mapping into the picture (the right side mirrored,
// nose to the right) and the outlines the views clip each part's paint to.

import type { EngineGeometry, Geometry, Mapping } from './geometry.js';
import { rect, VIEW_WIDTH } from './geometry.js';
import type { Livery, Point } from './scheme.js';
import { filletPaint } from './scheme.js';
import { densify } from './svg.js';

type Side = 'left' | 'right';

/**
 * A strip of the fin from x0 to x1, root to tip. It starts a little below the root (y −0.2) so the fin meets
 * the curved crown without a gap.
 */
export const finStrip = (x0: number, x1: number): Point[] => [
  [x0, -0.2],
  [x0, 1],
  [x1, 1],
  [x1, -0.2],
];

/** Each part's mapping from its own space into the picture, and `mirror` for points already in the left side's pixels. */
export interface Parts {
  geometry: Geometry;
  fuselage: Mapping;
  fin: Mapping;
  engines: { engine: EngineGeometry; point: Mapping }[];
  winglet?: Mapping;
  mirror: (p: Point) => Point;
}

/** Each part's outline in the picture: what its paint is clipped to. */
export interface Outlines {
  fuselage: Point[];
  fin: Point[];
  engines: Point[][];
  winglet: Point[];
}

/** The parts seen from `side`. */
export function sideParts(geometry: Geometry, side: Side): Parts {
  // The right side is the left side's picture flipped, nose to the right.
  const mirror = (p: Point): Point => (side === 'right' ? [VIEW_WIDTH - p[0], p[1]] : p);
  const onView =
    (mapping: Mapping): Mapping =>
    (x, y) =>
      mirror(mapping(x, y));
  return {
    geometry,
    fuselage: onView(geometry.fuselagePoint),
    fin: onView(geometry.finPoint),
    engines: geometry.engines.map((engine) => ({
      engine,
      point: onView((x, y) => geometry.enginePoint(engine, x, y)),
    })),
    ...(geometry.winglet ? { winglet: onView(geometry.winglet.point) } : {}),
    mirror,
  };
}

export function partOutlines(parts: Parts): Outlines {
  const { measured } = parts.geometry;
  // A measured shape's outline runs through every measured point; a parametric one's through 121 even steps.
  const xs = measured?.fuselageSamples ?? Array.from({ length: 121 }, (_, i) => i / 120);
  const fuselage: Point[] = [
    ...xs.map((x) => parts.fuselage(x, 1)),
    ...[...xs].reverse().map((x) => parts.fuselage(x, -1)),
  ];
  const fin = measured
    ? measured.finOutline.map(parts.mirror)
    : densify(finStrip(0, 1)).map(([x, y]) => parts.fin(x, y));
  const engines = parts.engines.map(({ point }) => densify(rect(0, 1, 1, -1), true, 20).map(([x, y]) => point(x, y)));
  const { winglet } = parts;
  const wingletOutline = winglet ? rect(0, 0, 1, 1).map(([x, y]) => winglet(x, y)) : [];
  return { fuselage, fin, engines, winglet: wingletOutline };
}

/** With `mirrored: false` the right face shows the left face's picture unreversed: (x, y) → (1 − x, y). */
export function finFaceX(livery: Livery, side: Side): (x: number) => number {
  return livery.fin?.mirrored === false && side === 'right' ? (x) => 1 - x : (x) => x;
}

/**
 * Where a fin's logos and lettering may show, besides inside its outline (which runs on down inside the body, under
 * the fuselage): above the fuselage's crown, as they're drawn over it; and on a fin with a fillet, not below its
 * root aft of the leading edge, the tail cone's top, which the fin's own paint leaves to the crown's (`drawFin`).
 * Ahead of the leading edge is the fillet, faired into the fin: the fin's art runs onto it only where the fillet wears
 * the fin's own paint (`filletPaint`: the fin's base by default; United's globe on its A320s, 777s and 767). Where it keeps the
 * crown's paint the art stops at the leading edge: a United 737's fillet is white under the globe, and the globe drawn
 * across it read as a blue fillet (Skyarium's owner against photos, 2026-12-15).
 */
export function finLabelClips(parts: Parts, scheme?: Pick<Livery, 'fin' | 'fuselage' | 'palette'>): Point[][] {
  const { measured } = parts.geometry;
  const far = 10 * VIEW_WIDTH;
  const xs = measured?.fuselageSamples ?? Array.from({ length: 121 }, (_, i) => i / 120);
  const crown = xs.map((x) => parts.fuselage(x, 1));
  const [nose, tail] = [crown[0], crown.at(-1)] as [Point, Point];
  const aft = Math.sign(tail[0] - nose[0]);
  const aboveCrown: Point[] = [
    [nose[0], far],
    ...crown,
    [tail[0], far],
    [tail[0] + aft * far, far],
    [tail[0] + aft * far, -far],
    [nose[0] - aft * far, -far],
    [nose[0] - aft * far, far],
  ];
  if (!measured?.finFillet) return [aboveCrown];
  const ontoFillet = scheme?.fin !== undefined && filletPaint(scheme) === scheme.fin.base;
  const offTheFoot: Point[] = ontoFillet
    ? [
        [-3, -1],
        [0, -1],
        [0, 0],
        [3, 0],
        [3, 2],
        [-3, 2],
      ]
    : [
        [0, 0],
        [3, 0],
        [3, 2],
        [0, 2],
      ];
  return [aboveCrown, densify(offTheFoot).map(([x, y]) => parts.fin(x, y))];
}
