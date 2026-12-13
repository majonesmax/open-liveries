// Smooth curves fitted to traced lines, for parts that are built from a few measured dimensions rather than lofted
// round a trace (a tail engine's round pod, its nozzle's cone): a straight line by least squares, and a monotone
// spline through a handful of stations, each the trace's local least-squares value there, so neither can wobble.

type Line = readonly (readonly [number, number])[];

/** b at a along a line of [a, b] points, held level beyond its ends. */
export function valueAt(line: Line, a: number): number {
  const sorted = [...line].sort((p, q) => p[0] - q[0]);
  const first = sorted[0];
  const last = sorted.at(-1);
  if (!first || !last) return 0;
  if (a <= first[0]) return first[1];
  if (a >= last[0]) return last[1];
  for (let i = 1; i < sorted.length; i++) {
    const p = sorted[i - 1];
    const q = sorted[i];
    if (p && q && a <= q[0]) return q[0] === p[0] ? q[1] : p[1] + ((q[1] - p[1]) * (a - p[0])) / (q[0] - p[0]);
  }
  return last[1];
}

/** `n + 1` evenly spaced values of f from a to b, as [x, f(x)]. */
export function sample(f: (x: number) => number, a: number, b: number, n = 40): [number, number][] {
  return Array.from({ length: n + 1 }, (_, i) => {
    const x = a + ((b - a) * i) / n;
    return [x, f(x)];
  });
}

/** The least-squares straight line through the points, as [value at x = 0, slope]. */
function regression(points: Line): [number, number] {
  const n = points.length;
  if (n === 0) return [0, 0];
  const mx = points.reduce((s, [x]) => s + x, 0) / n;
  const my = points.reduce((s, [, y]) => s + y, 0) / n;
  let sxx = 0;
  let sxy = 0;
  for (const [x, y] of points) {
    sxx += (x - mx) ** 2;
    sxy += (x - mx) * (y - my);
  }
  const slope = sxx > 1e-9 ? sxy / sxx : 0;
  return [my - slope * mx, slope];
}

/** The least-squares straight line through the points. */
export function straightFit(points: Line): (x: number) => number {
  const [a, b] = regression(points);
  return (x) => a + b * x;
}

/**
 * A monotone cubic (Fritsch–Carlson) through the knots, [x, y] sorted by x: it never overshoots between them, so a
 * curve through a handful of stations can't wobble. Held level beyond its ends.
 */
export function monotoneSpline(knots: Line): (x: number) => number {
  const k = [...knots].sort((p, q) => p[0] - q[0]);
  const n = k.length;
  if (n === 0) return () => 0;
  if (n === 1) return () => k[0]?.[1] ?? 0;
  const xs = k.map(([x]) => x);
  const ys = k.map(([, y]) => y);
  const h = xs.slice(1).map((x, i) => x - (xs[i] ?? 0));
  const d = h.map((hi, i) => ((ys[i + 1] ?? 0) - (ys[i] ?? 0)) / (hi || 1));
  const m = xs.map((_, i) => {
    if (i === 0) return d[0] ?? 0;
    if (i === n - 1) return d[n - 2] ?? 0;
    const [a, b] = [d[i - 1] ?? 0, d[i] ?? 0];
    if (a * b <= 0) return 0;
    const [ha, hb] = [h[i - 1] ?? 1, h[i] ?? 1];
    // The weighted harmonic mean of the neighbouring slopes (Fritsch and Butland), which keeps it monotone.
    return (3 * (ha + hb)) / ((2 * hb + ha) / a + (hb + 2 * ha) / b);
  });
  return (x) => {
    if (x <= (xs[0] ?? 0)) return ys[0] ?? 0;
    if (x >= (xs[n - 1] ?? 0)) return ys[n - 1] ?? 0;
    let i = 0;
    while (i < n - 2 && x > (xs[i + 1] ?? 0)) i++;
    const hi = h[i] ?? 1;
    const t = (x - (xs[i] ?? 0)) / hi;
    const [y0, y1, m0, m1] = [ys[i] ?? 0, ys[i + 1] ?? 0, m[i] ?? 0, m[i + 1] ?? 0];
    const t2 = t * t;
    const t3 = t2 * t;
    return (2 * t3 - 3 * t2 + 1) * y0 + (t3 - 2 * t2 + t) * hi * m0 + (-2 * t3 + 3 * t2) * y1 + (t3 - t2) * hi * m1;
  };
}

/**
 * A profile fitted to f over [a, b]: a monotone spline through stations at the given shares of the run, each the
 * value at its station of the least-squares line through f's samples within `reach` m of it (clipped to the run, so
 * an end's station is read off the trace leading up to it).
 */
export function stationFit(
  f: (x: number) => number,
  a: number,
  b: number,
  shares: readonly number[] = [0, 0.15, 0.4, 0.65, 0.88, 1],
  reach = 0.6,
): (x: number) => number {
  const points = sample(f, a, b, Math.max(Math.round((b - a) / 0.05), 8));
  const knots = shares.map((s): [number, number] => {
    const x = a + s * (b - a);
    const near = points.filter(([px]) => Math.abs(px - x) <= reach);
    return [x, straightFit(near.length > 1 ? near : points)(x)];
  });
  return monotoneSpline(knots);
}

/**
 * The first x from `from` toward `to` (by `step`) where f changes faster than `slope` per meter, in the given sense
 * (+1 rising, −1 falling), measured over `over` m; undefined if it never does.
 */
export function firstKnee(
  f: (x: number) => number,
  from: number,
  to: number,
  slope: number,
  sense: 1 | -1,
  over = 0.1,
  step = 0.02,
): number | undefined {
  const dir = Math.sign(to - from) || 1;
  for (let x = from; dir * (to - x) > over; x += dir * step) {
    const rate = (f(x + dir * over) - f(x)) / over;
    if (sense * rate * dir > slope) return x;
  }
  return undefined;
}

/** A bare nozzle as a straight cone fitted to its traced lines, with the exhaust plug where the trace carries one. */
export interface NozzleFit {
  /** Where the trace starts, and the nozzle's exit (its end, ahead of a traced plug). */
  from: number;
  exit: number;
  /** Its middle's height and its radius along it: straight lines fitted to the trace. */
  centre: (x: number) => number;
  radius: (x: number) => number;
  /** A plug traced aft of the exit (the MD-11's, 1.8 m long): its base radius and middle, and its tip. */
  plug?: { radius: number; centre: number; tip: [number, number] };
}

/**
 * A tail engine's nozzle (`nozzle.top`, `nozzle.bottom`, docs/SHAPES.md) fitted as a straight cone. Its exit is the
 * engine's exhaust (`x`'s second value) or, where the trace runs on into a plug's cone (the radius falling faster
 * than 0.8 m a meter), where that starts. A plug traced more than 0.5 m aft of the exit is kept as traced: its base
 * radius just behind the exit and its tip. `from` lets the fit start further aft (behind a fan cowl's end).
 */
export function fitNozzle(nozzle: { top: Line; bottom: Line }, exhaust: number, from?: number): NozzleFit | undefined {
  const xs = [...nozzle.top, ...nozzle.bottom].map(([x]) => x);
  const [n0, n1] = [Math.min(...xs), Math.max(...xs)];
  if (!(n1 - n0 > 0.3)) return undefined;
  const radius = (x: number): number => (valueAt(nozzle.top, x) - valueAt(nozzle.bottom, x)) / 2;
  const middle = (x: number): number => (valueAt(nozzle.top, x) + valueAt(nozzle.bottom, x)) / 2;
  const knee = firstKnee(radius, n0 + 0.3, n1, 0.8, -1, 0.1);
  const exit = Math.min(exhaust > n0 + 0.3 ? exhaust : n1, knee !== undefined ? knee + 0.05 : n1);
  const start = Math.max(n0, from ?? n0);
  const [a, b] = [start + 0.1, Math.max(exit - 0.1, start + 0.2)];
  const fit: NozzleFit = {
    from: n0,
    exit,
    centre: straightFit(sample(middle, a, b, 30)),
    radius: straightFit(sample(radius, a, b, 30)),
  };
  if (n1 - exit > 0.5) {
    const base = sample(radius, exit + 0.08, exit + 0.3, 6);
    fit.plug = {
      radius: base.reduce((s, [, r]) => s + r, 0) / base.length,
      centre: middle(exit + 0.15),
      tip: [n1, middle(n1)],
    };
  }
  return fit;
}
