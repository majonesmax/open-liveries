// Parts both builders share: lifting surfaces with an airfoil's thickness, nacelles wearing the engine texture, and
// pylons in the side view's outline. Meters; x back from the nose, y up, z out to the aircraft's left.

import * as THREE from 'three';
import type { GearLeg } from '../../../../renderer/dist/index.js';
import { lerp, paint, surface } from './model.js';

/** A station across a lifting surface: its edges (x), its middle height, and how far out it is (z). */
export interface Station {
  leading: number;
  trailing: number;
  height: number;
  out: number;
  /** Its thickness ratio here, where measured (a wing's `depth`); else the surface's root-to-tip easing. */
  thickness?: number;
}

/**
 * How deep an airfoil of thickness ratio t is, as a share of t: its top stands the full half thickness above the
 * middle and its underside 0.55 of it below (`liftingSurface`), so a front view's measured depth d over chord c is a
 * ratio of d / (AIRFOIL_DEPTH * c).
 */
export const AIRFOIL_DEPTH = (1 + 0.55) / 2;

/** Half an airfoil's thickness at chord share u, for thickness ratio t (NACA four-digit, closed trailing edge). */
export const halfThickness = (u: number, t: number): number =>
  5 * t * (0.2969 * Math.sqrt(u) - 0.126 * u - 0.3516 * u ** 2 + 0.2843 * u ** 3 - 0.1036 * u ** 4);

/** Chord share from 0 to 1, bunched at the leading edge, where an airfoil curves most. */
const along = (u: number): number => (1 - Math.cos(u * Math.PI)) / 2;

/**
 * A wing or tailplane: a top and an underside meeting at the leading and trailing edges, thickness ratio `root` at
 * span share 0 easing to `tip` at 1. The underside is flatter than the top, as a cambered airfoil's is. Its tip is
 * closed by its section (else the sky shows through it, between the skins and a winglet); a stub carried in to the
 * centerline (`tip` false) ends inside the wing and leaves it open. `root` true closes its root the same way (a piece
 * of a wing whose neighbour's chord differs: a flap's cut-out, a flap panel).
 */
export function liftingSurface(
  station: (v: number) => Station,
  thickness: { root: number; tip: number },
  colors: { top: string; under: string },
  side: number,
  steps = 40,
  tip = true,
  root = false,
): THREE.Object3D {
  const group = new THREE.Group();
  // Height at chord share u and span share v, `share` of the way from the middle to the top (1) or underside (-0.55).
  const point = (u: number, v: number, share: number): THREE.Vector3 => {
    const s = station(v);
    const a = along(u);
    const chord = s.trailing - s.leading;
    const t = s.thickness ?? thickness.root + (thickness.tip - thickness.root) * v;
    return new THREE.Vector3(s.leading + chord * a, s.height + share * halfThickness(a, t) * chord, side * s.out);
  };
  for (const [face, color, share] of [
    [1, colors.top, 1],
    [-1, colors.under, -0.55],
  ] as const) {
    const skin = surface((u, v) => point(u, v, share), [24, steps], new THREE.Vector3(0, face, 0));
    group.add(new THREE.Mesh(skin, paint(color)));
  }
  for (const [end, closed] of [
    [1, tip],
    [0, root],
  ] as const) {
    if (!closed) continue;
    const outward = new THREE.Vector3(0, 0, end ? side : -side);
    const section = surface((u, w) => point(u, end, -0.55 + 1.55 * w), [24, 1], outward);
    group.add(new THREE.Mesh(section, paint(colors.top)));
  }
  return group;
}

/**
 * A point on a nacelle's cross-section, `angle` round from its bottom (0) up its left side: [up, across] from its
 * middle, `r` up and `w` across. Its upper half is round (an ellipse); its lower half a superellipse of exponent `n`
 * (docs/SHAPES.md, Engines: `section.lower`), 2 round, about 3 flat-bottomed with round corners (a 737's). The halves
 * meet level with the middle, where the section is widest, so they join smoothly for any `n`.
 */
export function sectionPoint(angle: number, r: number, w: number, n = 2): [number, number] {
  const up = -Math.cos(angle);
  const across = Math.sin(angle);
  const e = up < 0 ? 2 / n : 1;
  return [r * Math.sign(up) * Math.abs(up) ** e, w * Math.sign(across) * Math.abs(across) ** e];
}

/**
 * A nacelle turned round its middle line, wearing `renderTexture(scheme, 'engine')`: u inlet to exhaust; v from the
 * bottom up its left side (+z) to the top, then down its right side, even in its height as the texture's rows are.
 * Round, or as wide as `halfWidth` where its plan is measured (a turboprop's deep, narrow nacelle; a 737's, wider than
 * tall), its lower half as square as `lower` makes it there (`sectionPoint`).
 */
export function nacelle(
  front: number,
  back: number,
  centre: (x: number) => number,
  radius: (x: number) => number,
  out: number,
  texture: THREE.Texture,
  halfWidth?: (x: number) => number,
  lower?: (x: number) => number,
): THREE.Mesh {
  const geometry = surface(
    (u, v) => {
      const x = front + (back - front) * u;
      const r = radius(x);
      const [up, across] = sectionPoint(v * 2 * Math.PI, r, halfWidth ? halfWidth(x) : r, lower?.(x));
      return new THREE.Vector3(x, centre(x) + up, out + across);
    },
    [40, 64],
    new THREE.Vector3(0, -1, 0),
    (u, v) => {
      // The row is the point's height in the section (squared off below, its height share isn't the angle's cosine).
      const [y] = sectionPoint(v * 2 * Math.PI, 1, 1, lower?.(front + (back - front) * u));
      return [u, v <= 0.5 ? (1 + y) / 4 : 1 - (1 + y) / 4];
    },
  );
  return new THREE.Mesh(geometry, paint('#ffffff', { map: texture, side: THREE.DoubleSide }));
}

/** The inside of an engine: dark, as an intake and an exhaust look from outside. */
export const ENGINE_INSIDE = {
  lining: '#1d2025',
  fan: '#24272d',
  core: '#141619',
  spinner: '#b8bcc2',
  plug: '#7d8187',
};

/** A cone turned round x from its tip to its base, `radius` at the base: a spinner or an exhaust plug. */
function cone(tip: number, base: number, radius: number, y: number, z: number, color: string, scale = 1): THREE.Mesh {
  const profile = Array.from({ length: 13 }, (_, i) => {
    const t = i / 12;
    return new THREE.Vector2(radius * Math.sqrt(1 - (1 - t) ** 2), lerp(tip, base, t));
  });
  const mesh = new THREE.Mesh(
    new THREE.LatheGeometry(profile, 32),
    paint(color, { metalness: 0.5, roughness: 0.35, side: THREE.DoubleSide }),
  );
  mesh.rotation.z = -Math.PI / 2; // the lathe's axis (y) along x: its profile's heights are the cone's x, either way
  mesh.position.set(0, y, z);
  mesh.scale.set(1, 1, scale);
  return mesh;
}

/**
 * A disc square to x at `x`, `ry` up and `rz` across, seen from both sides: round, or its lower half squared off as a
 * nacelle's section is there (`n`, `sectionPoint`).
 */
function disc(x: number, y: number, z: number, ry: number, rz: number, color: string, n = 2): THREE.Mesh {
  const outline = new THREE.Shape(
    Array.from({ length: 64 }, (_, i) => {
      const [up, across] = sectionPoint((i / 64) * 2 * Math.PI, 1, 1, n);
      return new THREE.Vector2(across, up);
    }),
  );
  const mesh = new THREE.Mesh(new THREE.ShapeGeometry(outline), paint(color, { side: THREE.DoubleSide }));
  mesh.rotation.y = -Math.PI / 2;
  mesh.scale.set(rz, ry, 1);
  mesh.position.set(x, y, z);
  return mesh;
}

/**
 * What closes a turbofan's nacelle (`front` to `back`, round `centre`, `radius` up and `halfWidth` across, at `out`):
 * a dark lining inside it, so the livery's texture never shows through the intake or the exhaust; the fan a little
 * behind the lip with its spinner pointing forward; and at the exhaust the dark core with the exhaust plug's cone
 * standing aft of it. Each sized from the nacelle's own lines at that end, so every type's engine keeps its proportions,
 * and squared off below as the nacelle is (`lower`, `sectionPoint`); the spinner stays round, as a fan's is. `fan:
 * false` (a turboprop, whose propeller has its spinner) leaves the front to the propeller.
 */
export function engineCore(
  front: number,
  back: number,
  centre: (x: number) => number,
  radius: (x: number) => number,
  out: number,
  halfWidth?: (x: number) => number,
  {
    fan = true,
    exhaust = true,
    lower,
  }: { fan?: boolean; exhaust?: boolean; lower?: ((x: number) => number) | undefined } = {},
): THREE.Group {
  const group = new THREE.Group();
  const across = (x: number): number => (halfWidth ? halfWidth(x) : radius(x));
  const lining = surface(
    (u, v) => {
      const x = front + (back - front) * u;
      const [up, side] = sectionPoint(v * 2 * Math.PI, 0.97 * radius(x), 0.97 * across(x), lower?.(x));
      return new THREE.Vector3(x, centre(x) + up, out + side);
    },
    [24, 32],
    new THREE.Vector3(0, -1, 0),
  );
  group.add(new THREE.Mesh(lining, paint(ENGINE_INSIDE.lining, { side: THREE.DoubleSide, roughness: 0.9 })));
  const r0 = radius(front);
  if (fan) {
    // The fan sits about a fifth of the inlet's radius behind the lip; the spinner reaches forward from it.
    const fanX = front + Math.min(0.22 * r0, 0.4);
    group.add(
      disc(fanX, centre(fanX), out, 0.96 * radius(fanX), 0.96 * across(fanX), ENGINE_INSIDE.fan, lower?.(fanX)),
    );
    // Round, as a fan's spinner is, however wide or squared off the inlet round it.
    const spinner = 0.27 * Math.min(r0, across(front));
    group.add(cone(fanX - 0.75 * spinner * 2, fanX, spinner, centre(fanX), out, ENGINE_INSIDE.spinner));
  }
  if (!exhaust) return group;
  const coreX = back - Math.min(0.15 * radius(back), 0.25);
  group.add(exhaustEnd(back, centre(coreX), radius(coreX), across(coreX), out, { plug: fan, lower: lower?.(coreX) }));
  return group;
}

/**
 * An exhaust's end at `back` (its nozzle's end), `ry` up and `rz` across round `y`, at `out`: the core's dark face a
 * little inside it and, unless `plug` is false, the exhaust plug's cone standing aft of it.
 */
export function exhaustEnd(
  back: number,
  y: number,
  ry: number,
  rz: number,
  out: number,
  { plug = true, lower }: { plug?: boolean; lower?: number | undefined } = {},
): THREE.Group {
  const group = new THREE.Group();
  const coreX = back - Math.min(0.15 * ry, 0.25);
  group.add(disc(coreX, y, out, 0.96 * ry, 0.96 * rz, ENGINE_INSIDE.core, lower));
  if (plug) group.add(cone(back + 0.9 * ry, coreX, 0.55 * ry, y, out, ENGINE_INSIDE.plug, rz / ry));
  return group;
}

/** Bare metal: a nozzle's, an APU's exhaust duct. */
export const BARE_METAL = '#9da4ac';

/**
 * An APU's exhaust where it leaves the tail cone (`fuselage.apu`, docs/SHAPES.md): its opening `width` across and
 * `height` tall round (`y` up, `out` across) at `x`, facing aft. A short open duct in bare metal ending at `x`, its lip a
 * metal ring there, and the dark inside a little ahead of it, so the opening reads as a hole from behind and the side.
 */
export function apuExhaust(x: number, y: number, out: number, width: number, height: number): THREE.Group {
  const group = new THREE.Group();
  const [rz, ry] = [width / 2, height / 2];
  const depth = Math.min(0.25, 0.5 * Math.max(rz, ry));
  const duct = surface(
    (u, v) => {
      const a = v * 2 * Math.PI;
      return new THREE.Vector3(x - depth + depth * u, y - ry * Math.cos(a), out + rz * Math.sin(a));
    },
    [2, 40],
    new THREE.Vector3(0, -1, 0),
  );
  const metal = { metalness: 0.6, roughness: 0.35, side: THREE.DoubleSide };
  group.add(new THREE.Mesh(duct, paint(BARE_METAL, metal)));
  const ring = Array.from({ length: 48 }, (_, k) => {
    const a = (k / 48) * 2 * Math.PI;
    return new THREE.Vector3(x, y - ry * Math.cos(a), out + rz * Math.sin(a));
  });
  const tube = Math.max(0.06 * Math.min(rz, ry), 0.012);
  group.add(
    new THREE.Mesh(
      new THREE.TubeGeometry(new THREE.CatmullRomCurve3(ring, true), 64, tube, 8, true),
      paint(BARE_METAL, metal),
    ),
  );
  group.add(disc(x - 0.6 * depth, y, out, 0.98 * ry, 0.98 * rz, ENGINE_INSIDE.core));
  return group;
}

/**
 * A pylon as the side view draws it: from the nacelle's top (a quarter and 95% of the way back) up to the wing
 * (78% along the nacelle, and 30% of its length behind the exhaust), `width` thick.
 */
export function pylon(
  front: number,
  back: number,
  nacelleTop: (x: number) => number,
  wingHeight: number,
  out: number,
  width: number,
  color: string,
): THREE.Mesh {
  const length = back - front;
  const outline = new THREE.Shape();
  const at = (share: number): number => front + length * share;
  outline.moveTo(at(0.25), nacelleTop(at(0.25)) - 0.05);
  outline.lineTo(at(0.95), nacelleTop(at(0.95)) - 0.05);
  outline.lineTo(back + 0.3 * length, wingHeight);
  outline.lineTo(at(0.78), wingHeight);
  outline.closePath();
  const geometry = new THREE.ExtrudeGeometry(outline, {
    depth: width,
    bevelEnabled: true,
    bevelThickness: width * 0.3,
    bevelSize: width * 0.3,
    bevelSegments: 3,
  });
  geometry.translate(0, 0, out - width / 2);
  return new THREE.Mesh(geometry, paint(color));
}

/** A propeller (docs/SHAPES.md): its disc's plane, hub height, diameter, blades and spinner. */
export interface Propeller {
  x: number;
  z: number;
  diameter: number;
  blades: number;
  spinner?: { x: [number, number]; diameter: number };
}

/**
 * A propeller at `out` from the centerline: its spinner, a rounded cone turned from its tip to its base on the nacelle
 * in `spinnerColor`; its blades, tapered and pitched, in `bladeColor`, still; and a faint disc where they turn.
 */
export function propeller(p: Propeller, out: number, spinnerColor: string, bladeColor: string): THREE.Group {
  const group = new THREE.Group();
  const [tip, base] = p.spinner?.x ?? [p.x - 0.05 * p.diameter, p.x + 0.05 * p.diameter];
  const r = (p.spinner?.diameter ?? 0.15 * p.diameter) / 2;
  const profile = Array.from({ length: 17 }, (_, i) => {
    const t = i / 16;
    return new THREE.Vector2(r * Math.sqrt(1 - (1 - t) ** 2), lerp(tip, base, t));
  });
  const spinner = new THREE.Mesh(new THREE.LatheGeometry(profile, 40), paint(spinnerColor, { side: THREE.DoubleSide }));
  spinner.rotation.z = -Math.PI / 2; // the lathe's axis (y) along x
  spinner.position.set(0, p.z, out);
  group.add(spinner);

  const R = p.diameter / 2;
  const root = 0.75 * r;
  const [rootChord, tipChord] = [0.09 * p.diameter, 0.05 * p.diameter];
  const outline = new THREE.Shape();
  outline.moveTo(-rootChord / 2, root);
  outline.lineTo(rootChord / 2, root);
  outline.lineTo(tipChord / 2, 0.92 * R);
  outline.quadraticCurveTo(tipChord / 3, R, 0, R);
  outline.quadraticCurveTo(-tipChord / 2, R, -tipChord / 2, 0.92 * R);
  outline.closePath();
  const blade = new THREE.ExtrudeGeometry(outline, { depth: 0.035, bevelEnabled: false });
  blade.translate(0, 0, -0.0175);
  blade.rotateY(Math.PI / 2 - 0.5); // the chord across the disc, pitched
  const bladePaint = paint(bladeColor, { roughness: 0.6 });
  for (let k = 0; k < p.blades; k++) {
    const hub = new THREE.Object3D();
    hub.position.set(p.x, p.z, out);
    hub.rotation.x = (k / p.blades) * 2 * Math.PI + 0.3;
    hub.add(new THREE.Mesh(blade, bladePaint));
    group.add(hub);
  }
  const disc = new THREE.Mesh(
    new THREE.CircleGeometry(R, 64),
    new THREE.MeshBasicMaterial({
      color: new THREE.Color(bladeColor),
      transparent: true,
      opacity: 0.1,
      depthWrite: false,
      side: THREE.DoubleSide,
    }),
  );
  disc.rotation.y = Math.PI / 2;
  disc.position.set(p.x, p.z, out);
  group.add(disc);
  return group;
}

/** The gear's paint: gray metal struts, a bright oleo piston, black tires, light hubs (one set a leg). */
const gearPaint = (): Record<'strut' | 'piston' | 'tire' | 'hub', THREE.Material> => ({
  strut: paint('#8e959c', { metalness: 0.55, roughness: 0.45 }),
  piston: paint('#d9dde1', { metalness: 0.85, roughness: 0.2 }),
  tire: paint('#1c1d1f', { metalness: 0, roughness: 0.9 }),
  hub: paint('#a9afb5', { metalness: 0.5, roughness: 0.4 }),
});

/** A round rod from one point to another. */
function rod(from: THREE.Vector3, to: THREE.Vector3, radius: number, material: THREE.Material): THREE.Mesh {
  const along = new THREE.Vector3().subVectors(to, from);
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, along.length(), 10, 1), material);
  mesh.position.copy(from).addScaledVector(along, 0.5);
  mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), along.normalize());
  return mesh;
}

/** A tire (diameter, width) on its hub, its axle across (along z), centered on the origin. */
type GearPaint = ReturnType<typeof gearPaint>;

function wheel(diameter: number, width: number, metal: GearPaint): THREE.Group {
  const R = diameter / 2;
  const rim = 0.52 * R;
  // The tire's section, turned round its axle: a rounded box from the rim out to the tread.
  const profile = Array.from({ length: 13 }, (_, i) => {
    const t = -Math.PI / 2 + (i / 12) * Math.PI;
    const c = Math.cos(t);
    return new THREE.Vector2(rim + (R - rim) * Math.sign(c) * Math.abs(c) ** 0.3, (width / 2) * Math.sin(t));
  });
  const tire = new THREE.Mesh(new THREE.LatheGeometry(profile, 28), metal.tire);
  tire.rotation.x = Math.PI / 2;
  const hub = new THREE.Mesh(new THREE.CylinderGeometry(rim, rim, 0.86 * width, 20), metal.hub);
  hub.rotation.x = Math.PI / 2;
  const group = new THREE.Group();
  group.add(tire, hub);
  return group;
}

/**
 * A landing gear leg standing on the ground: its wheels (side by side, or on a bogie), its axles, and its strut from
 * `top` (on the wing or the belly) down to the axle or the bogie's beam, the oleo's bright piston at its foot. `brace`,
 * where given, is a side strut from two-thirds down the leg up to that point on the structure. Meters, the model's
 * frame (x back, y up, z out to the left); `out` is the leg's middle across.
 */
export function gearLeg(
  leg: GearLeg,
  out: number,
  ground: number,
  top: THREE.Vector3,
  brace?: THREE.Vector3,
): THREE.Group {
  const group = new THREE.Group();
  const metal = gearPaint();
  const [diameter, width] = leg.tire;
  const axleY = ground + diameter / 2;
  // Three abreast (the C-17's): one under the leg and one each side, `spacing` from it.
  const spread = leg.wheels === 1 ? 0 : (leg.spacing ?? width * 1.2) / (leg.wheels === 3 ? 1 : 2);
  const axles = leg.wheels <= 3 ? 1 : leg.wheels / 2;
  const tandem = axles > 1 ? (leg.tandem ?? diameter * 1.3) : 0;
  const alongs = Array.from(
    { length: axles },
    (_, i) => leg.x + (axles > 1 ? -tandem / 2 + (i * tandem) / (axles - 1) : 0),
  );
  const hub = diameter * (leg.kind === 'nose' ? 0.045 : 0.055);
  for (const x of alongs) {
    for (const a of !spread ? [0] : leg.wheels === 3 ? [-spread, 0, spread] : [-spread, spread]) {
      const w = wheel(diameter, width, metal);
      w.position.set(x, axleY, out + a);
      group.add(w);
    }
    if (spread)
      group.add(
        rod(new THREE.Vector3(x, axleY, out - spread), new THREE.Vector3(x, axleY, out + spread), hub, metal.strut),
      );
  }
  // A bogie's beam, along x between its first and last axles, the strut meeting it in the middle.
  const foot = new THREE.Vector3(leg.x, axleY + (axles > 1 ? 0.05 * diameter : 0), out);
  if (axles > 1)
    group.add(
      rod(
        new THREE.Vector3(leg.x - tandem / 2 - 0.1, foot.y, out),
        new THREE.Vector3(leg.x + tandem / 2 + 0.1, foot.y, out),
        1.4 * hub,
        metal.strut,
      ),
    );
  const radius = diameter * (leg.kind === 'nose' ? 0.1 : 0.19);
  // The oleo: the piston's bright lower third, the cylinder above.
  const knee = new THREE.Vector3().lerpVectors(foot, top, 0.3);
  group.add(rod(foot, knee, 0.68 * radius, metal.piston));
  group.add(rod(knee, top, radius, metal.strut));
  if (brace) group.add(rod(new THREE.Vector3().lerpVectors(foot, top, 0.65), brace, 0.4 * radius, metal.strut));
  return group;
}
