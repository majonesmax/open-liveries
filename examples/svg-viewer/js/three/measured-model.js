// An aircraft built in three.js from a measured shape (shapes/<type>.json, docs/SHAPES.md), wearing a scheme. The
// same frame as model.ts: meters, x back from the nose, y up from the fuselage's centerline, z out to the left.
//
// - **Fuselage:** a loft round the measured crown, belly and half-width: at each x, two quarter-ellipses a side
//   from the widest line up to the crown and down to the belly (docs/SHAPES.md). Texture coordinates along it and
//   round it from the belly up the left side, so `renderTexture(scheme, 'fuselage')` fits it as is.
// - **Fin:** flat, its fillet included; each face wears the fin as seen from that side, through `sideProjection`.
// - **Wings, tailplane:** airfoils between their measured edges at their measured heights; wingtips thin. A T-tail's
//   tailplane (`stabilizer.mount: 'fin'`) is built the same way, at its height on the fin.
// - **Engines:** nacelles turned round their measured top and bottom wearing `renderTexture(scheme, 'engine')`, with
//   an inlet lip, a fan and a pylon: under a wing as the side view draws it; on the fuselage (`mount: 'fuselage'`)
//   its stub pylon, a thick airfoil from the fuselage's side to the nacelle's middle between its measured edges; with a
//   propeller (a turboprop's), the nacelle as wide as its plan, the spinner, blades and a faint disc, and no pylon.
// - **Flap track fairings:** always, canoes under the wing in its underside's paint.
// - **Landing gear** (`{ gear: true }`, where the shape measures it): each leg's wheels on the shape's ground line,
//   its strut up to the wing's lower surface or the belly. Off by default, so the views without it don't change.
import * as THREE from 'three';
import { colorOf, NEUTRAL, PROPELLER, sideProjection, wingletBox, spinnerPaint, stubPylonColor, UNPAINTED_FUSELAGE, } from '../../../../renderer/dist/index.js';
import { finMaterial, finUv, fuselageMaterial, lerp, paint, surface } from './model.js';
import { AIRFOIL_DEPTH, apuExhaust, BARE_METAL, ENGINE_INSIDE, engineCore, exhaustEnd, gearLeg, halfThickness, liftingSurface, nacelle, propeller, pylon, sectionPoint, } from './parts.js';
import { firstKnee, fitNozzle, sample, stationFit, straightFit } from './fit.js';
/**
 * A traced line evened out: each point's height the Gaussian-weighted mean of the points within `w` m of it along x,
 * so a trace's wobble doesn't dent or bulge the surface lofted round it; its first and last `keep` m left as traced
 * (an inlet lip's rounding, a fairing's square cut).
 */
function smoothLine(line, w = 0.35, keep = 0.25) {
    const pts = line.map(([a, b]) => [a, b]);
    if (pts.length < 5)
        return pts;
    const xs = pts.map(([a]) => a);
    const [lo, hi] = [Math.min(...xs), Math.max(...xs)];
    return pts.map(([a, b]) => {
        if (a - lo < keep || hi - a < keep)
            return [a, b];
        let sum = 0;
        let weight = 0;
        for (const [qa, qb] of pts) {
            const d = Math.abs(qa - a);
            if (d > w)
                continue;
            const k = Math.exp(-((d / (w / 2)) ** 2));
            sum += k * qb;
            weight += k;
        }
        return [a, weight ? sum / weight : b];
    });
}
/** An engine with its traced lines evened out (`smoothLine`): top, bottom, plan and nozzle. */
function smoothEngine(e) {
    return {
        ...e,
        top: smoothLine(e.top),
        bottom: smoothLine(e.bottom),
        ...(e.halfWidth ? { halfWidth: smoothLine(e.halfWidth) } : {}),
        ...(e.nozzle
            ? { nozzle: { ...e.nozzle, top: smoothLine(e.nozzle.top), bottom: smoothLine(e.nozzle.bottom) } }
            : {}),
    };
}
/** b at a along a line of [a, b] points, held level beyond its ends. */
function at(line, a) {
    const sorted = [...line].sort((p, q) => p[0] - q[0]);
    const first = sorted[0];
    const last = sorted.at(-1);
    if (!first || !last)
        return 0;
    if (a <= first[0])
        return first[1];
    if (a >= last[0])
        return last[1];
    for (let i = 1; i < sorted.length; i++) {
        const p = sorted[i - 1];
        const q = sorted[i];
        if (p && q && a <= q[0])
            return q[0] === p[0] ? q[1] : p[1] + ((q[1] - p[1]) * (a - p[0])) / (q[0] - p[0]);
    }
    return last[1];
}
/** A line's points as [b, a]: to look up x by height on a side-view line given as [x, z]. */
const flip = (line) => line.map(([a, b]) => [b, a]);
/**
 * How square a wing engine's nacelle is below, along it (docs/SHAPES.md, Engines: `section.lower`): one exponent held
 * from the lip to `cowlEnd`, or a line of them; round behind `cowlEnd` (the core), eased to it over 0.3 m. Undefined
 * where the shape doesn't say: round.
 */
function sectionLower(e) {
    const lower = e.section?.lower;
    if (lower === undefined)
        return undefined;
    const cowl = e.cowlEnd ?? Infinity;
    const held = (x) => (typeof lower === 'number' ? lower : at(lower, x));
    return (x) => {
        const n = held(Math.min(x, cowl));
        return x <= cowl ? n : 2 + (n - 2) * Math.max(0, 1 - (x - cowl) / 0.3);
    };
}
const ends = (line, i) => {
    const values = line.map((p) => p[i]);
    return [Math.min(...values), Math.max(...values)];
};
/** Whether a canvas texture is painted (not see-through) at (u, v), where its picture can be read; else undefined. */
function opacityOf(texture) {
    const canvas = texture.image;
    const context = canvas && typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
    if (!canvas || !context || !canvas.width || !canvas.height)
        return undefined;
    const { width, height } = canvas;
    const data = context.getImageData(0, 0, width, height).data;
    return (u, v) => {
        const i = Math.min(Math.max(Math.round(u * (width - 1)), 0), width - 1);
        const row = texture.flipY ? 1 - v : v;
        const j = Math.min(Math.max(Math.round(row * (height - 1)), 0), height - 1);
        return (data[4 * (j * width + i) + 3] ?? 0) > 128;
    };
}
/** An inlet's lip: an even tube round its opening at x (`ry` up, `rz` across round `y`). */
function lipRing(x, y, ry, rz, material) {
    const ring = Array.from({ length: 64 }, (_, k) => {
        const a = (k / 64) * 2 * Math.PI;
        return new THREE.Vector3(x, y - ry * Math.cos(a), rz * Math.sin(a));
    });
    const tube = 0.06 * Math.min(ry, rz);
    return new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(ring, true), 96, tube, 10, true), material);
}
/**
 * The aircraft, centered on its fuselage's middle, nose toward −x. With `{ gear: true }` and a shape that measures
 * it, its wheels stand on one ground plane, at `userData.ground` (y) in the returned group's frame.
 */
export function buildMeasuredAircraft(scheme, shape, textures, options = {}) {
    const group = new THREE.Group();
    const { fuselage, fin, wing, stabilizer, wingtip } = shape;
    const L = fuselage.length;
    const color = (name, fallback) => colorOf(scheme, name, fallback);
    // Where an APU's exhaust leaves the tail cone (fuselage.apu), the cone's last stretch holds its opening: a drawing's
    // outline that closes to an edge or a point there (its plan often does) is eased out over the last 1.2 m to hold it.
    const apu = fuselage.apu;
    const apuW = apu ? apu.width / 2 + 0.03 : 0;
    const apuH = apu ? (apu.height ?? apu.width) / 2 + 0.03 : 0;
    const holds = (x) => {
        if (!apu)
            return 0;
        const t = Math.min(Math.max((x - (apu.x - 1.2)) / 1.2, 0), 1);
        return t * t * (3 - 2 * t);
    };
    const crown = (x) => {
        const z = at(fuselage.crown, x);
        return apu ? z + holds(x) * Math.max(apu.z + apuH - z, 0) : z;
    };
    const belly = (x) => {
        const z = at(fuselage.belly, x);
        return apu ? z - holds(x) * Math.max(z - (apu.z - apuH), 0) : z;
    };
    const half = (x) => {
        const y = at(fuselage.halfWidth, x);
        return apu ? y + holds(x) * Math.max(Math.abs(apu.y ?? 0) + apuW - y, 0) : y;
    };
    // The wing's thickness ratio along the span. Where the shape measures its depth (the front view's top to bottom,
    // `wing.depth`), the ratio that gives that depth over the chord, held from its last measured station easing to a
    // usual airliner tip's 10% deep at the tip (drawings exaggerate a thin tip's depth); else 14% easing to 10% (a
    // convention: 10.9% to 7.8% deep).
    const [wingRoot, wingSpan] = ends(wing.leading, 0);
    const wingChord = (y) => at(wing.trailing, y) - at(wing.leading, y);
    const wingDepth = wing.depth && wing.depth.length > 0 ? wing.depth : undefined;
    const wingRatio = (y) => {
        if (!wingDepth)
            return 0.14 + (0.1 - 0.14) * ((y - wingRoot) / (wingSpan - wingRoot || 1));
        const ratio = (u) => at(wingDepth, u) / (AIRFOIL_DEPTH * Math.max(wingChord(u), 0.1));
        const last = Math.max(...wingDepth.map(([u]) => u));
        if (y <= last)
            return ratio(Math.max(y, wingRoot));
        const tip = 0.1 / AIRFOIL_DEPTH;
        return ratio(last) + (tip - ratio(last)) * Math.min((y - last) / (wingSpan - last || 1), 1);
    };
    // A measured wing's middle line is halfway between its top and bottom (the front view's), while the airfoil stands
    // more above its middle than below: it's lowered by the difference, so its top and bottom are the drawing's.
    const wingDrop = (y) => wingDepth ? ((1 - 0.55) / 2) * 0.5 * wingRatio(y) * Math.max(wingChord(y), 0) : 0;
    // In flight the wing bends up from its ground line (`wing.bend`), carrying its engines, flaps and tip with it.
    const flex = wing.bend && wing.bend.length > 1 ? (options.bend ?? (options.gear ? 0 : 1)) : 0;
    const wingLift = (y) => (flex && wing.bend ? flex * at(wing.bend, y) : 0);
    const wingZ = (y) => at(wing.z, y) - wingDrop(y) + wingLift(y);
    // The widest line sits `widest` above the middle where the fuselage is a full tube; toward the nose and the tail
    // it's carried at the same share of the radius.
    let tube = 0;
    let tubeMiddle = 0;
    for (const [x] of fuselage.crown) {
        const r = (crown(x) - belly(x)) / 2;
        if (r > tube)
            [tube, tubeMiddle] = [r, (crown(x) + belly(x)) / 2];
    }
    const widestOffset = (fuselage.widest ?? tubeMiddle) - tubeMiddle;
    /** The widest line's height at x. */
    const widestAt = (x) => {
        const top = crown(x);
        const bottom = belly(x);
        const r = (top - bottom) / 2;
        return (top + bottom) / 2 + (tube > 0 ? (widestOffset * r) / tube : 0);
    };
    // An upper deck above the main tube (a 747's hump) is part of the same section, so the fuselage's texture runs on
    // over it. Where the deck stands highest its section is the drawing's own (hump.section, the front view's outline
    // from its top down to where it meets the tube): the deck adds to the tube's height at each lateral what that
    // outline has over the tube there. Along the fuselage that addition is scaled by the hump's height over the main
    // crown (its side-view line), and across by the fuselage's width, so the silhouette follows the hump's crown from
    // the nose, where it starts at the crown, and the deck's sides curve continuously into its top and the tube.
    const hump = fuselage.hump;
    const humpEnds = hump ? [Math.min(...hump.crown.map(([x]) => x)), Math.max(...hump.crown.map(([x]) => x))] : [];
    const tubeUpper = (x, lateral) => {
        const top = crown(x);
        const widest = widestAt(x);
        const t = Math.min(Math.abs(lateral) / (half(x) || 1), 1);
        return widest + (top - widest) * Math.sqrt(1 - t * t);
    };
    // The station where the deck stands highest over the main crown, where its section is drawn.
    let refX = humpEnds[0] ?? 0;
    if (hump)
        for (const [x] of hump.crown)
            if (at(hump.crown, x) - crown(x) > at(hump.crown, refX) - crown(refX))
                refX = x;
    const refRise = hump ? at(hump.crown, refX) - crown(refX) : 0;
    const section = hump?.section ? [...hump.section].sort((p, q) => p[0] - q[0]) : undefined;
    const sectionEnd = section ? Math.max(...section.map(([y]) => y)) : 0;
    /** What the deck adds to the tube's height at a lateral, where it stands highest. */
    const deckRise = (lateral) => {
        const a = Math.abs(lateral);
        if (section)
            return a >= sectionEnd ? 0 : Math.max(0, at(section, a) - tubeUpper(refX, a));
        // No drawn section: a rounded lobe of the deck's width.
        const t = Math.min(a / ((hump?.width ?? 0) / 2 || 1), 1);
        return refRise * (1 - t * t) ** 0.6;
    };
    const withHump = (x, lateral, height) => {
        if (!hump || refRise <= 0 || x < (humpEnds[0] ?? 0) || x > (humpEnds[1] ?? 0))
            return height;
        const scale = Math.max(at(hump.crown, x) - crown(x), 0) / refRise;
        return scale > 0 ? height + scale * deckRise((lateral * half(refX)) / (half(x) || 1)) : height;
    };
    // The wing-to-body fairing (fuselage.wingFairing): the fuselage's lower section pushed out to the fairing's measured
    // one, seen from the section's middle (each point moved along its own direction from there), so the fairing is the
    // fuselage's own skin and wears its paint. Its outline, from straight down out to where it meets the wing's
    // underside, is taken as a radius by direction. Above that the push eases off to nothing where the wing's upper
    // surface meets the fuselage: inside the wing over its root, and ahead of and behind it the fairing's side rising
    // into the fuselage's. It's never wider than the fuselage, as seen from below. Along the body it grows from its front
    // end to its full section and shrinks to its aft end, smoothly (the run between is from below; the easing is ours).
    const fairing = fuselage.wingFairing;
    const fairingAt = (() => {
        if (!fairing || fairing.section.length < 2)
            return undefined;
        const [front, aft] = fairing.x;
        // Its full section holds only under the wing's root (within its measured full run), easing off fore and aft: held
        // over the whole run it read as a box slung under the body (a convention, the maintainer's call on the A320).
        const rootLeading = at(wing.leading, wingRoot);
        const rootTrailing = at(wing.trailing, wingRoot);
        const fullFrom = Math.max(fairing.full[0], Math.min(rootLeading, fairing.full[1]));
        const fullTo = Math.max(Math.min(fairing.full[1], rootTrailing), fullFrom);
        const middle = widestAt((fullFrom + fullTo) / 2);
        // The outline as (direction from straight down, radius), out to where it meets the wing.
        const polar = [...fairing.section]
            .sort((p, q) => p[0] - q[0])
            .map(([y, z]) => [Math.atan2(y, middle - z), Math.hypot(y, middle - z)]);
        const meet = polar[polar.length - 1] ?? [0, 0];
        const rootTop = wingZ(wingRoot) + 0.5 * wingRatio(wingRoot) * wingChord(wingRoot);
        const smooth = (t) => {
            const c = Math.min(Math.max(t, 0), 1);
            return c * c * (3 - 2 * c);
        };
        // Its sides (by the wing) grow from its ends to the full run; its bottom only from the full run's ends on, over as
        // long again: seen from below, each end curves in from the sides to the centerline, as the photos show.
        const sides = (x) => x < fullFrom ? smooth((x - front) / (fullFrom - front || 1)) : smooth((aft - x) / (aft - fullTo || 1));
        const bottom = (x) => x < fullFrom + (fullFrom - front)
            ? smooth((x - fullFrom) / (fullFrom - front || 1))
            : smooth((fullTo - x) / (aft - fullTo || 1));
        return (x, lateral, y) => {
            const centre = widestAt(x);
            const direction = Math.atan2(Math.abs(lateral), centre - y);
            const toward = smooth(direction / (meet[0] || 1));
            const k = bottom(x) + (sides(x) - bottom(x)) * toward;
            if (k <= 0)
                return [lateral, y];
            const radius = Math.hypot(lateral, centre - y);
            // The fuselage's own radius where the outline meets the wing, so the push above it eases from what it was there.
            const fuselageAt = (d) => {
                const s = Math.sin(d);
                const c = Math.cos(d);
                const a = half(x) || 1;
                const b = centre - belly(x) || 1;
                return 1 / Math.sqrt((s / a) ** 2 + (c / b) ** 2);
            };
            let push;
            if (direction <= meet[0])
                push = Math.max(at(polar, direction) - radius, 0);
            else {
                const up = Math.atan2(half(x), Math.max(centre - rootTop, 0.01));
                const ease = 1 - smooth((direction - meet[0]) / (Math.max(up, meet[0] + 0.05) - meet[0]));
                push = Math.max(meet[1] - fuselageAt(meet[0]), 0) * ease;
            }
            if (push <= 0)
                return [lateral, y];
            const r = radius + k * push;
            // Out no further than the fuselage's side (as seen from below), eased into that limit rather than cut at it.
            const limit = Math.max(half(x), Math.abs(lateral));
            const wanted = r * Math.sin(direction);
            const room = limit - Math.abs(lateral);
            const reach = wanted - Math.abs(lateral);
            const out = Math.abs(lateral) + (room > 0 ? room * Math.tanh(Math.max(reach, 0) / room) : 0);
            return [Math.sign(lateral) * out, centre - r * Math.cos(direction)];
        };
    })();
    // The fuselage: u along it, v round it from the belly up the left side and down the right.
    const body = surface((u, v) => {
        const x = u * L;
        const top = crown(x);
        const bottom = belly(x);
        const widest = widestAt(x);
        const angle = v * 2 * Math.PI; // 0 at the belly, π at the crown
        // The widest line's rows are on it, on both sides: cos(3π/2) comes out a hair below zero where cos(π/2) is a hair
        // above, and that put the right side's widest row on the upper deck (a 747-400's, 0.6 m up) while its texture row
        // stayed the widest's, so the band of paint above it on the right was squeezed to nothing: the tops or bottoms of
        // titles there cut off (the owner: Cargolux's 747-400F at MSP, 2026-12-18).
        const cosine = Math.cos(angle);
        const c = Math.abs(cosine) < 1e-9 ? 0 : cosine;
        const y = c > 0 ? widest - (widest - bottom) * c : widest - (top - widest) * c;
        const lateral = half(x) * Math.sin(angle);
        if (c > 0 && fairingAt) {
            const [l, h] = fairingAt(x, lateral, y);
            return new THREE.Vector3(x, h, l);
        }
        return new THREE.Vector3(x, c < 0 ? withHump(x, lateral, y) : y, lateral);
    }, [400, hump ? 384 : fairing ? 192 : 96], new THREE.Vector3(0, 0, 1), 
    // Where the deck lifts the surface, the texture follows the height: a point takes the row the main tube has at
    // that height (the crown's above it), so the deck's sides wear the paint and windows at their height, unstretched,
    // and the texture runs on into the tube's. Elsewhere this gives each point's own row.
    hump
        ? (u, v, p) => {
            if (v <= 0.25 || v >= 0.75)
                return [u, v];
            const x = u * L;
            const top = crown(x);
            const widest = widestAt(x);
            const angle = Math.acos(-Math.min(Math.max((p.y - widest) / (top - widest || 1), 0), 1));
            return [u, (v < 0.5 ? angle : 2 * Math.PI - angle) / (2 * Math.PI)];
        }
        : undefined);
    group.add(new THREE.Mesh(body, fuselageMaterial(textures)));
    // The tail cone's end: closed by its own section there (an ellipse of the end's height and width, in the body's
    // paint), with the APU's exhaust opening in it where the shape gives one. Where an S-duct's nozzle leaves the
    // tail cone at its end (the 727's, the L-1011's), the end is the nozzle: open, the nozzle drawn with its engine.
    const endGap = (crown(L) - belly(L)) / 2;
    const endMiddle = (crown(L) + belly(L)) / 2;
    const sDuctNozzle = shape.engines
        .filter((t) => t.mount === 'tail' && t.duct === 's' && t.nozzle)
        .map((t) => (t.nozzle ? fitNozzle(t.nozzle, t.x[1]) : undefined))
        .find((n) => n && n.exit >= L - 0.15);
    if (sDuctNozzle && sDuctNozzle.radius(sDuctNozzle.exit) >= 0.6 * endGap) {
        // A ring closing the end round the nozzle, where the end is larger than it.
        const rn = 1.01 * sDuctNozzle.radius(L);
        const cn = sDuctNozzle.centre(L) - endMiddle;
        if (half(L) > rn + 0.03 || endGap > rn + 0.03) {
            const outline = new THREE.Shape().absellipse(0, 0, half(L), endGap, 0, 2 * Math.PI, false, 0);
            outline.holes.push(new THREE.Path().absellipse(0, cn, rn, rn, 0, 2 * Math.PI, true, 0));
            const ring = new THREE.Mesh(new THREE.ShapeGeometry(outline, 48), paint(color(scheme.fuselage?.base, UNPAINTED_FUSELAGE), { side: THREE.DoubleSide }));
            ring.rotation.y = -Math.PI / 2;
            ring.position.set(L, endMiddle, 0);
            group.add(ring);
        }
    }
    else if (endGap > 0.05 && half(L) > 0.02) {
        const base = paint(color(scheme.fuselage?.base, UNPAINTED_FUSELAGE), { side: THREE.DoubleSide });
        if (apu && apu.x >= L - 0.05) {
            // A flat end round the exhaust's opening (the 737's, the A320's: the cone cut off at its exhaust).
            const outline = new THREE.Shape().absellipse(0, 0, half(L), endGap, 0, 2 * Math.PI, false, 0);
            const h = (apu.height ?? apu.width) / 2;
            outline.holes.push(new THREE.Path().absellipse(apu.y ?? 0, apu.z - endMiddle, apu.width / 2, h, 0, 2 * Math.PI, true, 0));
            const cap = new THREE.Mesh(new THREE.ShapeGeometry(outline, 48), base);
            // Turned to face along x: its x across the body (out to the left, z), its y up.
            cap.rotation.y = -Math.PI / 2;
            cap.position.set(L, endMiddle, 0);
            group.add(cap);
        }
        else {
            // Without one, a shallow dome (a blunt tail cone's end is rounded, not a flat plate): out a quarter of its
            // smaller radius.
            const bulge = 0.25 * Math.min(half(L), endGap);
            const dome = (u, v) => {
                const a = v * 2 * Math.PI;
                const r = Math.sin((u * Math.PI) / 2);
                return new THREE.Vector3(L + bulge * Math.cos((u * Math.PI) / 2), endMiddle - endGap * r * Math.cos(a), half(L) * r * Math.sin(a));
            };
            // In the tail cone's own paint: the body's picture at its end, round the same way.
            const endPaint = (_u, v) => [0.995, v];
            const endMaterial = fuselageMaterial(textures);
            endMaterial.side = THREE.DoubleSide;
            group.add(new THREE.Mesh(surface(dome, [8, 48], new THREE.Vector3(1, 0, 0), endPaint), endMaterial));
        }
    }
    if (apu) {
        const height = apu.height ?? apu.width;
        group.add(apuExhaust(apu.x, apu.z, apu.y ?? 0, apu.width, height));
        // A tail cone bare from its end forward (`bare` meters, the 787's and the regional jets'): a metal sleeve round it.
        if (apu.bare && apu.bare > 0) {
            const from = apu.x - apu.bare;
            const sleeve = surface((u, v) => {
                const x = lerp(from, Math.min(apu.x, L), u);
                const angle = v * 2 * Math.PI;
                const c = Math.cos(angle);
                const widest = widestAt(x);
                const y = c > 0 ? widest - (widest - belly(x)) * c : widest - (crown(x) - widest) * c;
                return new THREE.Vector3(x, widest + (y - widest) * 1.004, 1.004 * half(x) * Math.sin(angle));
            }, [24, 48], new THREE.Vector3(0, 0, 1));
            group.add(new THREE.Mesh(sleeve, paint(BARE_METAL, { metalness: 0.6, roughness: 0.35 })));
        }
    }
    // The fin, from a little inside the fuselage to its tip; ahead of the leading edge, the fillet where there is one.
    const projection = sideProjection(shape);
    const [leadingLow, tip] = ends(fin.leading, 1);
    const [trailingLow] = ends(fin.trailing, 1);
    const fillet = fin.fillet && fin.fillet.length > 1 ? flip(fin.fillet) : undefined;
    const [filletLow, filletHigh] = fin.fillet ? ends(fin.fillet, 1) : [0, 0];
    const bottom = Math.min(leadingLow, trailingLow, fillet ? filletLow : Infinity) - 0.4;
    const finPoint = (u, v) => {
        const z = lerp(bottom, tip, v);
        let leading = at(flip(fin.leading), z);
        if (fillet && z >= filletLow && z <= filletHigh)
            leading = Math.min(leading, at(fillet, z));
        // Under the fillet's lowest point, its front carried straight down into the body: the fillet ended in a flat
        // underside, and where the crown dips under it (an E175's, ~5 cm) the sky showed through (the owner, 2026-12-14).
        else if (fillet && z < filletLow)
            leading = Math.min(leading, ...fillet.map(([, x]) => x));
        const trailing = at(flip(fin.trailing), z);
        return new THREE.Vector3(lerp(leading, trailing, u), z, 0);
    };
    // Each face stands off the middle by half a 10% airfoil's thickness, so the fin has an edge and catches the light.
    /** Half the fin's thickness over its chord, a share `a` of the way along it. */
    const finHalfShare = (a) => {
        const s = Math.min(Math.max(a, 0), 1);
        return 5 * 0.1 * (0.2969 * Math.sqrt(s) - 0.126 * s - 0.3516 * s ** 2 + 0.2843 * s ** 3 - 0.1036 * s ** 4);
    };
    /** Half the fin's thickness at (x, height z), in meters: 0 outside its chord there. */
    const finHalfAt = (x, z) => {
        const leading = at(flip(fin.leading), z);
        const trailing = at(flip(fin.trailing), z);
        const chord = trailing - leading;
        const a = (x - leading) / (chord || 1);
        return chord > 0 && a >= 0 && a <= 1 ? finHalfShare(a) * chord : 0;
    };
    const finFace = (face) => (u, v) => {
        const p = finPoint(u, v);
        const chord = finPoint(1, v).x - finPoint(0, v).x;
        return p.setZ(face * finHalfShare(u) * chord);
    };
    group.add(new THREE.Mesh(surface(finFace(1), [32, 48], new THREE.Vector3(0, 0, 1), finUv(projection, 'left')), finMaterial(textures.finLeft)));
    group.add(new THREE.Mesh(surface(finFace(-1), [32, 48], new THREE.Vector3(0, 0, -1), finUv(projection, 'right')), finMaterial(textures.finRight)));
    const wingTop = color(scheme.wings?.top ?? scheme.wings?.under, NEUTRAL.wings);
    const wingUnder = color(scheme.wings?.under ?? scheme.wings?.top, NEUTRAL.wings);
    const tail = scheme.stabilizer ?? {};
    const tailTop = color(tail.top ?? tail.under ?? scheme.wings?.top, NEUTRAL.wings);
    const tailUnder = color(tail.under ?? tail.top ?? scheme.wings?.under, NEUTRAL.wings);
    const winglets = scheme.winglets ?? {};
    const wingletOuter = color(winglets.outer, NEUTRAL.winglets);
    const wingletInner = color(winglets.inner ?? winglets.outer, NEUTRAL.winglets);
    const engines = scheme.engines ?? {};
    const cowling = color(engines.cowling, NEUTRAL.engines);
    // Flaps and slats down (docs/SHAPES.md, Flaps): at the option's setting, where the shape prints its settings.
    const flapData = wing.flaps;
    const detents = flapData?.detents ?? {};
    const fullTravel = Math.max(0, ...Object.values(detents));
    const asked = typeof options.flaps === 'string' ? (detents[options.flaps] ?? 0) : (options.flaps ?? 0);
    const flapAngle = flapData && fullTravel > 0 ? Math.min(Math.max(asked, 0), fullTravel) : 0;
    const flapShares = { 1: [1], 2: [0.3, 0.7], 3: [0.2, 0.5, 0.3] };
    /**
     * A flap panel's elements at a span station (see highLift): each one's leading edge, angle and chord, and where the
     * shroud's trailing edge (the cut) and the first element's stowed leading edge are.
     */
    const flapChain = (segment, y) => {
        const share = fullTravel > 0 ? flapAngle / fullTravel : 0;
        const radians = (flapAngle * Math.PI) / 180;
        const leading = at(wing.leading, y);
        const trailing = at(wing.trailing, y);
        const chord = trailing - leading;
        const shown = segment.chord * chord;
        const hidden = 0.35 * shown;
        const flap = shown + hidden;
        // Stowed: its leading edge inside the wing, `hidden` ahead of the shroud's trailing edge (the cut). Out: still
        // inside, 5% of the chord ahead of the cut, high enough that its chord line crosses the cut at the wing's middle,
        // so the flap fills the cove behind the shroud and nothing shows through from below or above.
        const cut = trailing - shown;
        const parts = flapShares[segment.slots];
        const first = radians / parts.length;
        const stowed = { x: cut - hidden, z: wingZ(y) };
        const tuck = Math.min(hidden, 0.05 * chord);
        let x = cut - hidden + share * (hidden - tuck);
        let z = wingZ(y) + share * tuck * Math.tan(first);
        const elements = parts.map((p, k) => {
            const here = { x, z, angle: first * (k + 1), chord: p * flap };
            x += 0.85 * here.chord * Math.cos(here.angle);
            z -= 0.85 * here.chord * Math.sin(here.angle) + 0.015 * chord * share;
            return here;
        });
        return { cut, stowed, elements };
    };
    /**
     * The wing with its flaps (and slats, where their angle is printed) out. The wing is built in pieces between the
     * panels' ends, each cut back by its flap's chord (and its slat's), closed at both ends. Each flap panel is its
     * slots' elements (a vane, the flap, an aft flap), each a thin airfoil turned trailing edge down, more the further
     * aft (the aft one by the setting), the first moved aft and down along the canoes' tracks, each next one tucked
     * under the one ahead with a slot between. A flap's front is hidden under the spoilers and shroud when stowed (the
     * plans' flap line is their trailing edge): each panel is built that much longer forward, inside the wing. Out, it
     * rolls aft and down until its leading edge is still tucked under the shroud's trailing edge (5% of the wing's chord
     * ahead of it), so the shroud and spoilers overlap it and no sky shows between them, as from a window seat: the
     * real slot is a narrow channel under that lip, not a see-through gap. The hidden share (0.35 of the visible flap's
     * chord), the overlap and the drop are the drawing's convention, not measured.
     */
    const highLift = (side) => {
        const segments = flapData?.segments ?? [];
        const out = (wing.slats ?? []).filter((s) => s.angle !== undefined);
        const [root, span] = ends(wing.leading, 0);
        const chordAt = (y) => {
            const leading = at(wing.leading, y);
            const trailing = at(wing.trailing, y);
            return [leading, trailing, trailing - leading];
        };
        const thicknessAt = wingRatio;
        const within = (list, y) => list.find((s) => y >= s.y[0] && y <= s.y[1]);
        // The fixed wing, piece by piece.
        const cuts = [root, span, ...segments.flatMap((s) => s.y), ...out.flatMap((s) => s.y)]
            .map((y) => Math.min(Math.max(y, root), span))
            .sort((a, b) => a - b)
            .filter((y, i, all) => i === 0 || y - (all[i - 1] ?? 0) > 0.01);
        for (const [i, a] of cuts.slice(0, -1).entries()) {
            const b = cuts[i + 1] ?? span;
            const flap = within(segments, (a + b) / 2)?.chord ?? 0;
            const slat = within(out, (a + b) / 2);
            const nose = slat?.kind === 'slat' ? slat.chord : 0;
            const kept = 1 - flap - nose;
            const station = (v) => {
                const y = lerp(a, b, v);
                const [leading, trailing, chord] = chordAt(y);
                return { leading: leading + nose * chord, trailing: trailing - flap * chord, height: wingZ(y), out: y };
            };
            const thickness = { root: thicknessAt(a) / kept, tip: thicknessAt(b) / kept };
            const steps = Math.max(2, Math.round((40 * (b - a)) / (span - root)));
            group.add(liftingSurface(station, thickness, { top: wingTop, under: wingUnder }, side, steps, b >= span, a > root));
        }
        if (root > 0) {
            const [leading, trailing] = chordAt(root);
            const stub = (v) => ({ leading, trailing, height: wingZ(root), out: lerp(0, root, v) });
            const r = wingRatio(root);
            group.add(liftingSurface(stub, { root: r, tip: r }, { top: wingTop, under: wingUnder }, side, 2, false));
        }
        /** A thin airfoil of chord `chord(y)` from y0 to y1, its points then placed by `place` at each span station. */
        const element = (y0, y1, chord, ratio, place) => {
            const station = (v) => {
                const y = lerp(y0, y1, v);
                return { leading: 0, trailing: chord(y), height: 0, out: y };
            };
            const part = liftingSurface(station, { root: ratio, tip: ratio }, { top: wingTop, under: wingUnder }, side, 6, true, true);
            part.traverse((node) => {
                if (!(node instanceof THREE.Mesh))
                    return;
                const position = node.geometry.getAttribute('position');
                for (let k = 0; k < position.count; k++) {
                    const [x, z] = place(Math.abs(position.getZ(k)), position.getX(k), position.getY(k));
                    position.setXY(k, x, z);
                }
                node.geometry.computeVertexNormals();
            });
            group.add(part);
        };
        for (const segment of segments) {
            const parts = flapShares[segment.slots];
            // Each element's leading edge and angle at a span station.
            const chain = (y) => flapChain(segment, y).elements;
            for (const k of parts.keys()) {
                const of = (y) => chain(y)[k] ?? { x: 0, z: 0, angle: 0, chord: 0 };
                element(segment.y[0], segment.y[1], (y) => of(y).chord, 0.12, (y, u, w) => {
                    const e = of(y);
                    return [
                        e.x + u * Math.cos(e.angle) + w * Math.sin(e.angle),
                        e.z - u * Math.sin(e.angle) + w * Math.cos(e.angle),
                    ];
                });
            }
        }
        // Slats forward and nose down off the leading edge; Krueger flaps swung down and forward from under it.
        // Out with the flaps: all the way by the takeoff setting (the smallest, if none is named), flush with the wing's
        // nose at none, so a model built nearly flaps-up (the page's moving model, blended between settings) has them in.
        const slatTravel = detents.takeoff ?? Math.min(...Object.values(detents).filter((d) => d > 0));
        const k = Math.min(flapAngle / (slatTravel || 1), 1);
        for (const slat of out) {
            const angle = (k * (slat.angle ?? 0) * Math.PI) / 180;
            const size = (y) => slat.chord * chordAt(y)[2];
            if (slat.kind === 'slat') {
                element(slat.y[0], slat.y[1], size, 0.1, (y, u, w) => {
                    const [leading, , chord] = chordAt(y);
                    const v = size(y) - u; // ahead of its trailing edge
                    const tx = leading + (1 - 0.35 * k) * size(y);
                    const tz = wingZ(y) - 0.03 * k * chord;
                    return [tx - v * Math.cos(angle) - w * Math.sin(angle), tz - v * Math.sin(angle) + w * Math.cos(angle)];
                });
            }
            else {
                element(slat.y[0], slat.y[1], size, 0.06, (y, u, w) => {
                    const [leading, , chord] = chordAt(y);
                    const hx = leading + 0.05 * chord;
                    const hz = wingZ(y) - 0.03 * chord;
                    return [hx + u * Math.cos(angle) + w * Math.sin(angle), hz - u * Math.sin(angle) + w * Math.cos(angle)];
                });
            }
        }
    };
    for (const side of [1, -1]) {
        // Wings and tailplane: between their edges from above, at their heights from the front, with an airfoil's
        // thickness (a top and an underside).
        const lifting = (part, thickness, top, under, ratio) => {
            const [root, span] = ends(part.leading, 0);
            const station = (v) => {
                const y = lerp(root, span, v);
                return {
                    leading: at(part.leading, y),
                    trailing: at(part.trailing, y),
                    height: part === wing ? wingZ(y) : at(part.z, y),
                    out: y,
                    ...(ratio ? { thickness: ratio(y) } : {}),
                };
            };
            group.add(liftingSurface(station, thickness, { top, under }, side));
            // Inboard of its root (measured at the fuselage's widest), the root's section carried in to the centerline:
            // a low or high wing meets the fuselage where its section is narrower than its widest, and the fuselage
            // hides the rest.
            if (root > 0) {
                const inner = { ...station(0), out: 0 };
                const stub = (v) => ({ ...inner, out: lerp(0, root, v) });
                group.add(liftingSurface(stub, { root: thickness.root, tip: thickness.root }, { top, under }, side, 2, false));
            }
        };
        if (flapAngle > 0)
            highLift(side);
        else
            lifting(wing, { root: 0.14, tip: 0.1 }, wingTop, wingUnder, wingDepth ? wingRatio : undefined);
        // The flap track fairings: canoes under the wing (docs/SHAPES.md), from inside it down to their depth below its
        // lower surface, deepest a little aft of their middle and closing to a point behind the trailing edge, as the side
        // view draws them; round in section, their width from the front view (as deep as they are where not measured).
        for (const f of wing.fairings ?? []) {
            const [front, back] = f.x;
            const top = wingZ(f.y);
            const chord = at(wing.trailing, f.y) - at(wing.leading, f.y);
            // From the wing's middle: its underside (measured, or about a twentieth of the chord) and the fairing's depth.
            const drop = (wingDepth ? 0.55 * 0.5 * wingRatio(f.y) : 0.05) * chord + f.depth;
            const width = f.width ?? f.depth;
            const along = (t) => t < 0.55 ? Math.sin((t / 0.55) * (Math.PI / 2)) ** 0.7 : Math.cos(((t - 0.55) / 0.45) * (Math.PI / 2)) ** 1.4;
            // With the flaps out, the canoe is two pieces as on the aircraft: ahead of the shroud's trailing edge it stays
            // on the wing; behind it it rides on the flap's carriage, turned and moved with the main flap element there.
            const segment = flapAngle > 0 ? (flapData?.segments ?? []).find((s) => f.y >= s.y[0] && f.y <= s.y[1]) : undefined;
            const chain = segment ? flapChain(segment, f.y) : undefined;
            const main = chain ? chain.elements[chain.elements.length > 1 ? 1 : 0] : undefined;
            const split = chain ? Math.min(Math.max((chain.cut - front) / (back - front || 1), 0), 1) : 1;
            const piece = (u0, u1, moved) => {
                const point = (uu, v) => {
                    const u = lerp(u0, u1, uu);
                    const k = along(u);
                    const a = v * 2 * Math.PI;
                    let x = lerp(front, back, u);
                    let z = top - (drop * k) / 2 - ((drop * k) / 2) * Math.cos(a);
                    if (moved && chain && main) {
                        const dx = x - chain.stowed.x, dz = z - chain.stowed.z;
                        x = main.x + dx * Math.cos(main.angle) + dz * Math.sin(main.angle);
                        z = main.z - dx * Math.sin(main.angle) + dz * Math.cos(main.angle);
                    }
                    return new THREE.Vector3(x, z, side * (f.y + ((width * k) / 2) * Math.sin(a)));
                };
                const steps = Math.max(2, Math.round(24 * (u1 - u0)));
                group.add(new THREE.Mesh(surface(point, [steps, 16], new THREE.Vector3(0, -1, 0)), paint(wingUnder, { side: THREE.DoubleSide })));
            };
            if (split > 0.001)
                piece(0, split, false);
            if (split < 0.999)
                piece(split, 1, true);
        }
        // Spoilers (docs/SHAPES.md, Spoilers): thin panels on the wing's upper skin from their hinge line to their trailing
        // edge, which lies over the flap's front (the lip the flap tucks under). Each follows the skin under it as drawn with
        // the flaps up (so it stays put as they move), a centimetre above it, and turns up about its hinge.
        const spoilerData = wing.spoilers;
        if (options.spoilers !== undefined && spoilerData) {
            const skin = (y, x) => {
                const leading = at(wing.leading, y);
                const trailing = at(wing.trailing, y);
                const chord = trailing - leading;
                const r = wingRatio(y);
                const segment = flapAngle > 0 ? (flapData?.segments ?? []).find((g) => y >= g.y[0] && y <= g.y[1]) : undefined;
                if (!segment)
                    return wingZ(y) + halfThickness(Math.min(Math.max((x - leading) / chord, 0), 1), r) * chord;
                // The fixed wing's piece (cut back by the flap and a slat out ahead) and the flap stowed behind it.
                const slat = (wing.slats ?? []).find((sl) => sl.angle !== undefined && sl.kind === 'slat' && y >= sl.y[0] && y <= sl.y[1]);
                const nose = slat?.chord ?? 0;
                const kept = 1 - segment.chord - nose;
                const start = leading + nose * chord;
                const piece = kept * chord;
                const fixed = wingZ(y) + halfThickness(Math.min(Math.max((x - start) / piece, 0), 1), r / kept) * piece;
                const chain = flapChain(segment, y);
                const flapChord = (chain.elements[0]?.chord ?? 0) / flapShares[segment.slots][0];
                const onFlap = (x - chain.stowed.x) / (flapChord || 1);
                const flap = onFlap > 0 && onFlap < 1 ? chain.stowed.z + halfThickness(onFlap, 0.12) * flapChord : -Infinity;
                return x <= chain.cut ? Math.max(fixed, flap) : flap;
            };
            for (const panel of spoilerData.panels) {
                const deg = options.spoilers === 'ground' ? (panel.ground ?? spoilerData.ground ?? 0) : options.spoilers;
                const up = (deg * Math.PI) / 180;
                // Straight edges between the panel's ends, as a real panel's (following the drawn trailing edge, a notch in
                // it bent the panel: the TriStar's).
                const share = (y, k) => at(wing.trailing, y) - k * (at(wing.trailing, y) - at(wing.leading, y));
                const [y0, y1] = panel.y;
                const straight = (k) => (y) => share(y0, k) + ((share(y1, k) - share(y0, k)) * (y - y0)) / (y1 - y0 || 1);
                const hingeAt = straight(panel.front);
                const backAt = straight(panel.back);
                const place = (u, v, below) => {
                    const y = lerp(panel.y[0], panel.y[1], v);
                    const xh = hingeAt(y);
                    const zh = skin(y, xh) + 0.012;
                    const x = lerp(xh, backAt(y), u);
                    const dx = x - xh;
                    const dz = skin(y, x) + 0.012 - below - zh;
                    return new THREE.Vector3(xh + dx * Math.cos(up) - dz * Math.sin(up), zh + dx * Math.sin(up) + dz * Math.cos(up), side * y);
                };
                const steps = Math.max(2, Math.round((panel.y[1] - panel.y[0]) / 0.5));
                group.add(new THREE.Mesh(surface((u, v) => place(u, v, 0), [8, steps], new THREE.Vector3(0, 1, 0)), paint(wingTop)));
                group.add(new THREE.Mesh(surface((u, v) => place(u, v, 0.02), [8, steps], new THREE.Vector3(0, -1, 0)), paint(wingUnder)));
            }
        }
        lifting(stabilizer, { root: 0.1, tip: 0.08 }, tailTop, tailUnder);
        // A wingtip device: its edges from the side by height, from its root on the wing's tip (docs/SHAPES.md) to its
        // tip, out from the centerline along its front-view line.
        if (wingtip && wingtip.leading.length > 1 && wingtip.trailing.length > 1) {
            const [, span] = ends(wing.leading, 0);
            const [low, high] = ends(wingtip.leading, 1);
            const point = (u, v) => {
                const z = lerp(low, high, v);
                const y = wingtip.front && wingtip.front.length > 1 ? at(flip(wingtip.front), z) : span;
                return new THREE.Vector3(lerp(at(flip(wingtip.leading), z), at(flip(wingtip.trailing), z), u), z + wingLift(span), side * y);
            };
            // Its outer face wears the winglet as seen from that side (its areas and logos), mapped through the side view
            // into the picture's box (`wingletBox`), as the fin's face is; plain in its paint without a picture.
            const map = side > 0 ? textures.wingletLeft : textures.wingletRight;
            const box = wingletBox(shape);
            if (map && box) {
                const [u0, v0, u1, v1] = box;
                const uv = (_u, _v, p) => {
                    const [pu, pv] = projection.uv(p.x, p.y);
                    return [side > 0 ? (pu - u0) / (u1 - u0) : (u1 - pu) / (u1 - u0), (pv - v0) / (v1 - v0)];
                };
                group.add(new THREE.Mesh(surface(point, [2, 16], new THREE.Vector3(0, 0, side), uv), paint('#ffffff', { map })));
            }
            else {
                group.add(new THREE.Mesh(surface(point, [2, 16], new THREE.Vector3(0, 0, side)), paint(wingletOuter)));
            }
            group.add(new THREE.Mesh(surface(point, [2, 16], new THREE.Vector3(0, 0, -side)), paint(wingletInner)));
            // Its part below the wing (docs/WINGTIPS.md: the 737 MAX's lower blade), the same way from the wing down to its
            // tip, in the winglet's paint (no picture: the schemes' winglet space is the upper part's).
            const lower = wingtip.lower;
            if (lower && lower.leading.length > 1 && lower.trailing.length > 1) {
                const [bottom, rootZ] = ends(lower.leading, 1);
                const below = (u, v) => {
                    const z = lerp(rootZ, bottom, v);
                    const y = lower.front && lower.front.length > 1 ? at(flip(lower.front), z) : span;
                    return new THREE.Vector3(lerp(at(flip(lower.leading), z), at(flip(lower.trailing), z), u), z + wingLift(span), side * y);
                };
                group.add(new THREE.Mesh(surface(below, [2, 8], new THREE.Vector3(0, 0, side)), paint(wingletOuter)));
                group.add(new THREE.Mesh(surface(below, [2, 8], new THREE.Vector3(0, 0, -side)), paint(wingletInner)));
            }
        }
        // Engines: turned round the middle of their top and bottom lines, wearing the engine texture; an inlet lip and
        // fan; a pylon up into the wing, as the side view draws it.
        for (const [listed, raw] of shape.engines.entries()) {
            const e = smoothEngine(raw);
            // A tail engine is built once, below; the others are counted without it (the renderer's engines).
            if (e.mount === 'tail')
                continue;
            const index = listed - shape.engines.slice(0, listed).filter((t) => t.mount === 'tail').length;
            const [nose, back] = e.x;
            const lift = e.mount === 'fuselage' ? 0 : wingLift(e.y);
            const centre = (x) => (at(e.top, x) + at(e.bottom, x)) / 2 + lift;
            const radius = (x) => Math.max((at(e.top, x) - at(e.bottom, x)) / 2, 0.05);
            // The nacelle starts at its lip: the first station within its first meter that opens to 85% of the widest
            // there (a traced outline's top and bottom meet at a point ahead of it, which would close the intake). A
            // turboprop's starts where its spinner's base meets it, its traced front.
            const stations = Array.from({ length: 21 }, (_, i) => nose + i * 0.05);
            const open = Math.max(...stations.map(radius));
            const front = e.propeller ? nose : (stations.find((x) => radius(x) >= 0.85 * open) ?? nose);
            const plan = e.halfWidth && e.halfWidth.length > 1 ? e.halfWidth : undefined;
            const halfWidth = plan ? (x) => Math.max(at(plan, x), 0.05) : undefined;
            const lower = sectionLower(e);
            group.add(nacelle(front, back, centre, radius, side * e.y, textures.engine, halfWidth, lower));
            // Closed: the dark lining, fan and spinner, core and plug (a turboprop's front is its propeller).
            group.add(engineCore(front, back, centre, radius, side * e.y, halfWidth, { fan: !e.propeller, lower }));
            // A propeller (a turboprop's) in place of an inlet and fan; its nacelle holds the wing, so no pylon.
            if (e.propeller) {
                const spinner = color(spinnerPaint(scheme), NEUTRAL.engines);
                group.add(propeller(e.propeller, side * e.y, spinner, PROPELLER.blades));
                continue;
            }
            const r0 = radius(front);
            if (engines.inletLip) {
                // A tube round the lip's own section, 95% of the way out (squared off below where the nacelle is).
                const w0 = halfWidth ? halfWidth(front) : r0;
                const ring = Array.from({ length: 64 }, (_, k) => {
                    const [up, across] = sectionPoint((k / 64) * 2 * Math.PI, 0.95 * r0, 0.95 * w0, lower?.(front));
                    return new THREE.Vector3(front, centre(front) + up, side * e.y + across);
                });
                const lip = new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(ring, true), 96, 0.06 * Math.min(r0, w0), 10, true), paint(color(engines.inletLip, cowling), { metalness: 0.6, roughness: 0.3 }));
                group.add(lip);
            }
            if (e.mount === 'fuselage') {
                if (e.pylon) {
                    // From inside the fuselage's side to the nacelle's middle, held level past its measured ends.
                    const p = e.pylon;
                    const [root] = ends([...p.leading, ...p.trailing], 0);
                    const chord = (y) => at(p.trailing, y) - at(p.leading, y);
                    const ratio = p.thickness / Math.max(chord((root + e.y) / 2), 0.5);
                    // The body's paint where it meets the fuselage, unless the scheme names it (docs/COORDINATES.md).
                    const pylonColor = stubPylonColor(scheme, shape, index, side > 0 ? 'left' : 'right') ?? UNPAINTED_FUSELAGE;
                    // Its leading edge never ahead of the fan (engineCore's, a fifth of the lip's radius in) and a little behind
                    // it: it runs on to the nacelle's middle, so a measured edge at the lip (the CRJ900's, the DC-9's) crossed the
                    // open intake to the spinner as a blade, seen from ahead and to the side (the owner, 2026-12-14).
                    // And inside the nozzle's opening it ends just inside it, or it stands out of the open tailpipe the same way.
                    const fanX = front + Math.min(0.22 * r0, 0.4) + 0.05;
                    const nozzle = halfWidth ? halfWidth(back) : radius(back);
                    const station = (v) => {
                        const y = lerp(root, e.y, v);
                        const trailing = at(p.trailing, y);
                        return {
                            leading: Math.max(at(p.leading, y), fanX),
                            trailing: Math.abs(e.y - y) < nozzle ? Math.min(trailing, back - 0.05) : trailing,
                            height: at(p.z, y),
                            out: y,
                        };
                    };
                    group.add(liftingSurface(station, { root: ratio, tip: ratio }, { top: pylonColor, under: pylonColor }, side, 12));
                }
                continue;
            }
            const wingHeight = wingZ(e.y);
            if (wingHeight > centre(back)) {
                const top = (x) => centre(x) + radius(x);
                const width = Math.max(r0 * 0.22, 0.2);
                group.add(pylon(front, back, top, wingHeight, side * e.y, width, color(engines.pylon, cowling)));
            }
        }
    }
    // Engines on the tail's centerline (docs/SHAPES.md), wearing the fin's pictures through the side projection (the
    // fin's way). They're built from a few dimensions fitted to their traced lines, not lofted round the traces, so
    // they come out round and straight:
    // - A straight duct's (the DC-10's, MD-11's): a round pod turned round its own axis, that axis a straight line
    //   fitted to the traced middle and its radius a monotone spline through six stations from the lip to the cowl's
    //   end; on its strut. Behind the cowl, the bare nozzle a straight cone fitted to its trace, ending in the core and
    //   the plug; over it the fairing under the rudder, a flat-sided piece: a flat top on a straight line fitted to the
    //   traced top, vertical sides, a level floor at the nozzle's top, and its aft edge where the trace draws it.
    // - An S-duct's (the 727's, L-1011's): the intake's fairing on the crown, its section round the inlet at the lip
    //   easing over a meter into one standing on the crown; its nozzle at the tail cone a straight cone fitted to its
    //   trace, ending in the core and the plug.
    for (const raw of shape.engines) {
        if (raw.mount !== 'tail')
            continue;
        const e = smoothEngine(raw);
        const sDuct = e.duct === 's';
        const xs = [...e.top, ...e.bottom].map(([x]) => x);
        const [front, back] = [Math.min(...xs), Math.max(...xs)];
        const top = (x) => at(e.top, x);
        const bottom = (x) => Math.min(at(e.bottom, x), top(x) - 0.05);
        // The inlet's lip: the first station within the first meter where the outline opens to 92% of its widest there
        // (ahead of it the traced lines only close the lip's rounding, which would cap the intake).
        const stations = Array.from({ length: 21 }, (_, i) => front + i * 0.05);
        const open = Math.max(...stations.map((x) => top(x) - bottom(x)));
        const lipX = stations.find((x) => top(x) - bottom(x) >= 0.92 * open) ?? front;
        // A point's place in the side view, a little in from the outline's edge (where the picture's paint ends).
        const seen = (p, c) => projection.uv(p.x, c + (p.y - c) * 0.97);
        const skins = [1, -1].map((side) => {
            const map = side > 0 ? textures.finLeft : textures.finRight;
            const opaque = opacityOf(map);
            const place = (x, y, middle) => {
                const [pu, pv] = seen(new THREE.Vector3(x, y), middle);
                return [side > 0 ? pu : 1 - pu, pv];
            };
            return {
                side,
                place,
                opaque,
                material: paint('#ffffff', { map }),
                uv: (middle) => (_u, _v, p) => place(p.x, p.y, middle(p.x)),
                // A flat piece's paint where the side view draws none (below the outline's closing line under a fairing):
                // the paint the picture has straight above it, so its sides wear one paint down to the floor.
                within: (roof, footEnd, below) => (_u, _v, p) => {
                    // A little clear of the picture's edge (its mipmaps blur the edge's see-through pixels inward), and clear
                    // of the fin's aft edge.
                    const r = roof(p.x) - 0.1;
                    const x = Math.min(p.x, footEnd - 0.3);
                    const from = Math.max(p.y, below(x));
                    for (let y = from; y < r; y += 0.03) {
                        const uv = place(x, y, y);
                        if (!opaque || opaque(uv[0], uv[1])) {
                            const clear = y === from ? y : Math.min(y + 0.15, r);
                            return place(x, clear, clear);
                        }
                    }
                    return place(x, r, r);
                },
            };
        });
        const lipPaint = engines.inletLip
            ? paint(color(engines.inletLip, cowling), { metalness: 0.6, roughness: 0.3 })
            : undefined;
        const exhaust = Math.min(e.x[1], back);
        const nozzleTraced = e.nozzle && e.nozzle.top.length > 1 && e.nozzle.bottom.length > 1 ? e.nozzle : undefined;
        // The straight duct's cowl ends where the bare nozzle runs on from it (the MD-11's, the DC-10's).
        const cowlEnd = !sDuct && nozzleTraced && e.cowlEnd && e.cowlEnd > lipX + 1 && e.cowlEnd < back ? e.cowlEnd : undefined;
        // Fitted to the raw trace: the smoothing would round the plug's knee off.
        const nozzle = raw.nozzle && nozzleTraced ? fitNozzle(raw.nozzle, raw.x[1], cowlEnd) : undefined;
        /** How far the fuselage's section at x reaches from a middle at height c (its furthest point round it). */
        const bodyReach = (x, c) => {
            const widest = widestAt(x);
            let reach = 0;
            for (let k = 0; k < 48; k++) {
                const a = (k / 48) * 2 * Math.PI;
                const y = Math.cos(a) > 0 ? widest - (widest - belly(x)) * Math.cos(a) : widest - (crown(x) - widest) * Math.cos(a);
                reach = Math.max(reach, Math.hypot(y - c, half(x) * Math.sin(a)));
            }
            return reach;
        };
        if (sDuct) {
            const inletZ = e.inlet?.z ?? (top(lipX) + bottom(lipX)) / 2;
            const plan = e.halfWidth && e.halfWidth.length > 1 ? e.halfWidth : undefined;
            const planEnd = plan ? Math.max(...plan.map(([x]) => x)) : lipX;
            const planFit = plan ? stationFit((x) => at(plan, x), lipX, planEnd) : undefined;
            const inletW = (e.inlet?.width ?? 2 * (planFit ? planFit(lipX) : (top(lipX) - bottom(lipX)) / 2)) / 2;
            const inletH = (e.inlet?.height ?? top(lipX) - bottom(lipX)) / 2;
            // The intake's fairing, a broad hump on the crown (L-1011 maintenance manual 6-10-00, figures 1 and 2: its sides
            // stand upright at the inlet's full width from the inlet's widest down to the fuselage, and in plan they run
            // aft at that width to about the fin's leading edge, then melt into the fuselage's own sides; Commons photos
            // from the side, behind and below). Its section, one side, from the top down: a round cap from the top to its
            // shoulder at the inlet's middle height, its flank upright from there, flaring at the foot into the fuselage.
            // Under the fin the cap is the fin's fillet: from the fin's thickness at the top (the side view's line where
            // fairing and fin meet) out, concave, to the shoulder. Over the nozzle it narrows with the tail cone and stands
            // on the nozzle. At the lip it starts as the inlet's ring, easing over its first meter into that section.
            // Its half-width at the shoulder: the plan's, held, then never more than 85% of the fuselage's, easing to all
            // of it over the last meter before the nozzle (from behind, the fairing over the nozzle is as wide as the
            // tail cone's end round it).
            const share = (x) => nozzle ? 0.85 + 0.15 * Math.min(Math.max((x - nozzle.from + 1) / 1, 0), 1) : 0.85;
            const across = (x) => Math.max(Math.min(planFit ? planFit(x) : (top(x) - bottom(x)) / 2, share(x) * half(x)), 0.05);
            const ease = (x) => {
                const t = Math.min(Math.max((x - lipX) / 1, 0), 1);
                return t * t * (3 - 2 * t);
            };
            // What it stands on a lateral out: the fuselage's upper side, or round the nozzle at the tail cone's end.
            const surfaceAt = (x, l) => {
                const t = Math.min(Math.abs(l) / (half(x) || 1), 1);
                const body = widestAt(x) + (crown(x) - widestAt(x)) * Math.sqrt(1 - t * t);
                if (!nozzle || x < nozzle.from)
                    return body;
                const c = nozzle.centre(Math.min(x, nozzle.exit));
                const r = Math.max(1.01 * nozzle.radius(Math.min(x, nozzle.exit)), bodyReach(x, c) + 0.015);
                return Math.max(body, c + Math.sqrt(Math.max(r * r - l * l, 0)));
            };
            // Its foot: out from the flank by half its width (0.6 m at most) ahead of the plan's end, then out 0.5 m more
            // a meter aft (melting into the fuselage's sides), never past 90% of the fuselage's half-width; sunk into what
            // it stands on, so the flank's flare crosses the fuselage's skin at a shallow angle rather than standing on it
            // as a ridge.
            const footOut = (x) => {
                const w = across(x);
                return Math.max(w, Math.min(w + Math.min(0.5 * w, 0.6) + 0.5 * Math.max(x - planEnd, 0), 0.9 * half(x)));
            };
            const shoulderZ = (x) => Math.min(top(x) - across(x), inletZ);
            /** One side's section at x, s from 0 (its foot, on the centerline under it) to 1 (its top). */
            const standing = (x, s) => {
                const T = top(x);
                const w = across(x);
                const ys = shoulderZ(x);
                const out = footOut(x);
                const yFoot = surfaceAt(x, out) - 0.15;
                if (s <= 0.1) {
                    // Under it, inside the fuselage: from the centerline out to the foot.
                    const t = s / 0.1;
                    return [out * t, Math.min(surfaceAt(x, 0) - 0.3, yFoot)];
                }
                if (s <= 0.5) {
                    // The flank, up from the foot to the shoulder: concave at the foot.
                    const t = (s - 0.1) / 0.4;
                    const k = (1 - t) ** 3;
                    return [w + (out - w) * k, lerp(yFoot, ys, t)];
                }
                // The cap: round where it's no taller than wide; under the fin, the fin's fillet.
                const t = (s - 0.5) / 0.5;
                const capH = Math.max(T - ys, 0.01);
                // Concave only under the fin (from half a meter ahead of its leading edge at that height), where the cap
                // stands taller than it is wide; ahead of it a tall round dorsal rising into the fin's leading edge.
                const smooth = (c) => {
                    const k = Math.min(Math.max(c, 0), 1);
                    return k * k * (3 - 2 * k);
                };
                const fillet = smooth(capH / w - 1) * smooth((x - at(flip(fin.leading), T) + 0.5) / 1.5);
                // Its top on the fin's face (just outside it, so the seam is the side view's line, not a ragged crossing).
                const wt = fillet * Math.min(finHalfAt(x, T) + 0.005, w);
                // A superellipse's quarter, round (n = 2.2) easing to concave (n = 0.7) as it becomes the fin's fillet.
                const n = lerp(2.2, 0.7, fillet);
                return [wt + (w - wt) * (1 - t ** n) ** (1 / n), ys + capH * t];
            };
            /** The section at x: the inlet's ring at the lip, eased into the standing one. */
            const section = (x, s) => {
                const k = ease(x);
                const a = s * Math.PI;
                const ring = [inletW * Math.sin(a), inletZ - inletH * Math.cos(a)];
                if (k >= 1)
                    return standing(x, s);
                const st = standing(x, s);
                return [lerp(ring[0], st[0], k), lerp(ring[1], st[1], k)];
            };
            // The section's s where it passes the crown's height: below, it wears the fuselage's picture; above, the fin's.
            const crownS = (x) => {
                const y = crown(x);
                let [lo, hi] = [0.1, 1];
                if (section(x, hi)[1] <= y)
                    return 1;
                if (section(x, lo)[1] >= y)
                    return lo;
                for (let i = 0; i < 24; i++) {
                    const mid = (lo + hi) / 2;
                    if (section(x, mid)[1] < y)
                        lo = mid;
                    else
                        hi = mid;
                }
                return (lo + hi) / 2;
            };
            const runs = Math.max(Math.round((back - lipX) / 0.15), 48);
            const middle = (x) => (top(x) + crown(x)) / 2;
            for (const { side, material, uv, place, opaque } of skins) {
                const upper = (u, v) => {
                    const x = lerp(lipX, back, u);
                    const s0 = crownS(x);
                    const [l, y] = section(x, lerp(s0, 1, v));
                    return new THREE.Vector3(x, y, side * l);
                };
                const lower = (u, v) => {
                    const x = lerp(lipX, back, u);
                    const s0 = crownS(x);
                    const [l, y] = section(x, lerp(0, s0, v));
                    return new THREE.Vector3(x, y, side * l);
                };
                // Its paint above the crown read a little above the crown and the nozzle, where the picture draws the
                // fuselage's outline and the nozzle below the fairing: so its foot wears the fairing's paint, not their strokes.
                const footing = (x) => Math.max(crown(x), nozzle && x > nozzle.from ? nozzle.centre(x) + nozzle.radius(x) : -Infinity) + 0.12;
                // Over the nozzle, where the picture draws the nozzle's and the fin root's outlines close together, the paint
                // just ahead of it; and where the picture is see-through, a little further forward at the same height.
                const paintEnd = (nozzle ? nozzle.from : back) - 0.3;
                const paintAt = (_u, _v, p) => {
                    const y = (x) => Math.min(Math.max(lerp(middle(x), p.y, 0.97), Math.min(footing(x), top(x) - 0.1)), top(x) - 0.15);
                    for (let x = Math.min(p.x, paintEnd); x > p.x - 3; x -= 0.1) {
                        const [pu, pv] = place(x, y(x), y(x));
                        if (!opaque || opaque(pu, pv))
                            return uv(middle)(_u, _v, new THREE.Vector3(x, y(x), p.z));
                    }
                    return uv(middle)(_u, _v, new THREE.Vector3(p.x, y(p.x), p.z));
                };
                group.add(new THREE.Mesh(surface(upper, [runs, 48], new THREE.Vector3(0, 0, side), paintAt), material));
                // Below the crown it wears the fuselage's picture, as the fuselage does at that height (its row round the
                // section where the fuselage stands that high), so it runs on into the fuselage's paint.
                const bodyPaint = (_u, _v, p) => {
                    const widest = widestAt(p.x);
                    const a = Math.acos(-Math.min(Math.max((p.y - widest) / (crown(p.x) - widest || 1), -1), 1));
                    const v = a / (2 * Math.PI);
                    return [Math.min(Math.max(p.x / L, 0), 1), side > 0 ? v : 1 - v];
                };
                group.add(new THREE.Mesh(surface(lower, [runs, 12], new THREE.Vector3(0, 0, side), bodyPaint), fuselageMaterial(textures)));
            }
            // Its aft end, where it closes over the nozzle: the last section's outline closed across, in the fin's base.
            const endFace = (u, v) => {
                const [l, y] = section(back, lerp(0.1, 1, u));
                return new THREE.Vector3(back, y, lerp(-l, l, v));
            };
            group.add(new THREE.Mesh(surface(endFace, [24, 2], new THREE.Vector3(1, 0, 0)), paint(color(scheme.fin?.base ?? scheme.fuselage?.base, UNPAINTED_FUSELAGE), { side: THREE.DoubleSide })));
            // Its lining and fan, short of where the section leaves the inlet's (its exhaust is the nozzle, below).
            group.add(engineCore(lipX, lipX + 0.6, () => inletZ, () => inletH, 0, () => inletW, { exhaust: false }));
            if (lipPaint)
                group.add(lipRing(lipX, inletZ, inletH, inletW, lipPaint));
        }
        else {
            // The pod's axis: a straight line through the traced middle, from behind the lip's rounding to where the top
            // still traces the pod (the rudder's foot rises from it ahead of the cowl's end).
            const podEnd = cowlEnd ?? exhaust;
            const step = cowlEnd ? firstKnee(top, lipX + 1, podEnd, 1.5, 1) : undefined;
            const podTop = step !== undefined ? step - 0.05 : podEnd;
            const centre = straightFit(sample((x) => (top(x) + bottom(x)) / 2, lipX + 0.4, Math.min(podTop, podEnd) - 0.1, 40));
            // Its radius: half the traced height while the top traces the pod, then the axis to the traced bottom.
            const traced = (x) => (x <= podTop ? (top(x) - bottom(x)) / 2 : centre(x) - bottom(x));
            const radius = stationFit(traced, lipX, podEnd);
            for (const { side, material, uv } of skins) {
                const pod = (u, v) => {
                    const x = lerp(lipX, podEnd, u);
                    const a = v * Math.PI;
                    const r = radius(x);
                    return new THREE.Vector3(x, centre(x) - r * Math.cos(a), side * r * Math.sin(a));
                };
                group.add(new THREE.Mesh(surface(pod, [64, 32], new THREE.Vector3(0, 0, side), uv(centre)), material));
                if (e.strut) {
                    // Behind the fan: a strut traced from ahead of it would show through the intake.
                    const [s0, s1] = [Math.max(e.strut[0], lipX + 0.6), e.strut[1]];
                    const strut = (u, v) => {
                        const x = lerp(s0, s1, u);
                        return new THREE.Vector3(x, lerp(crown(x) - 0.1, centre(x), v), side * 0.3 * radius(x));
                    };
                    group.add(new THREE.Mesh(surface(strut, [16, 4], new THREE.Vector3(0, 0, side), uv(centre)), material));
                }
            }
            // Closed like a wing engine: the lining, fan and spinner; at its end the core and plug unless the nozzle runs on.
            group.add(engineCore(lipX, podEnd, centre, radius, 0, undefined, { exhaust: !nozzle }));
            if (lipPaint)
                group.add(lipRing(lipX, centre(lipX), radius(lipX), radius(lipX), lipPaint));
            if (cowlEnd && nozzle) {
                // The fairing over the nozzle: the fin's root carried aft over the pod and the nozzle (DC10.pdf and MD11.pdf
                // sheet 2.2, side and plan; Commons photos from the side and behind). Its top is a straight line fitted to the
                // traced top from the rudder's foot (where the top steps up) to its aft edge, carried forward under the fin;
                // it starts inside the fin, where the fin's own thickness at that height is the fairing's, so its sides run on
                // from the fin's faces with no step. Its sides are flat and upright, flaring at the foot onto the pod and the
                // nozzle (the photos from behind), so it stands on them with no gap; behind the nozzle's exit, where the trace
                // draws its floor over the plug (the MD-11's), it has a flat floor there.
                const xF = step ?? cowlEnd - 0.5;
                const aftKnee = firstKnee(top, xF + 0.5, back, 1.5, -1);
                const topEnd = aftKnee ?? back;
                const roof = straightFit(sample(top, xF + 0.25, topEnd - 0.1, 30));
                const nozzleR = (x) => 1.01 * nozzle.radius(x);
                // A floor traced behind the nozzle's exit, over the plug (the MD-11's): level at its traced height.
                const under = raw.bottom.filter(([x, z]) => x > nozzle.exit + 0.1 && z > nozzle.centre(nozzle.exit));
                const floorZ = under.length ? under.reduce((s, [, z]) => s + z, 0) / under.length : undefined;
                // The aft edge, upright: where the trace draws its foot over the floor (the MD-11's); without a floor, on the
                // nozzle's exit (the DC-10's: the sheet's side view stands its aft edge on the nozzle's end, the photos at or
                // just past it; the trace's top ends 0.3 m short of it).
                const footX = floorZ === undefined
                    ? Math.max(topEnd, nozzle.exit)
                    : Math.max(topEnd, ...[...raw.top, ...raw.bottom]
                        .filter(([x, z]) => x > topEnd - 0.05 && Math.abs(z - floorZ) < 0.15)
                        .map(([x]) => x));
                // Its half-width: about a ninth of the pod's widest radius where it leaves the fin (0.16 m on both: the
                // plans measure 0.33-0.35 m across there, the photos from behind agree), narrowing a quarter to its aft edge.
                const widest = Math.max(...sample(radius, lipX, cowlEnd, 40).map(([, r]) => r));
                const w0 = 0.11 * widest;
                const w = (x) => w0 * (1 - (0.25 * Math.max(x - xF, 0)) / Math.max(footX - xF, 0.1));
                // Its front: the first station aft along the fin's root where the fin is no thicker than the fairing.
                let x0 = xF;
                for (let x = xF; x > xF - 6; x -= 0.05) {
                    if (finHalfAt(x, roof(x)) >= w(x)) {
                        x0 = x;
                        break;
                    }
                }
                // What it stands on, a lateral out from the middle: the pod, the nozzle (its exit's held beyond it), or the
                // floor; sunk a little into it so no seam shows.
                const onRound = (c, r, l) => c + Math.sqrt(Math.max(r * r - l * l, 0));
                const ground = (x, l) => {
                    if (floorZ !== undefined && x > nozzle.exit)
                        return floorZ;
                    const n = onRound(nozzle.centre(Math.min(x, nozzle.exit)), nozzleR(Math.min(x, nozzle.exit)), l);
                    const p = x <= cowlEnd ? onRound(centre(x), radius(x), l) : -Infinity;
                    return (x >= cowlEnd - 0.25 ? Math.max(n, p) : p) - 0.03;
                };
                // The foot's flare: out to 1.8 times its half-width over its last 0.3 m where it stands on the pod or the
                // nozzle, easing off over 0.3 m behind the exit where it meets a floor.
                const flare = (x) => floorZ === undefined ? 1 : Math.min(Math.max((nozzle.exit + 0.3 - x) / 0.3, 0), 1);
                const sideAt = (x, t) => {
                    // t from 0 at the roof's edge to 1 at the foot.
                    const wx = w(x);
                    const out = wx * (1 + 0.8 * flare(x));
                    const foot = ground(x, out);
                    const kneeY = Math.min(foot + 0.3, roof(x));
                    const knee = 0.8;
                    if (t <= knee)
                        return [wx, lerp(roof(x), kneeY, t / knee)];
                    const s = (t - knee) / (1 - knee);
                    return [wx + (out - wx) * s * s, lerp(kneeY, foot, s)];
                };
                // Where the side view's picture draws the fairing: above the pod's and nozzle's top, or the floor.
                const clear = (x) => ground(x, 0) + 0.15;
                const finBase = color(scheme.fin?.base ?? scheme.fuselage?.base, UNPAINTED_FUSELAGE);
                const finPaint = paint(finBase, { side: THREE.DoubleSide });
                const along = (u) => lerp(x0, footX, u);
                for (const { side, material, within } of skins) {
                    const wall = (u, v) => {
                        const x = along(u);
                        const [l, y] = sideAt(x, v);
                        return new THREE.Vector3(x, y, side * l);
                    };
                    // Fine enough that its paint's edge, where it's carried down, follows the picture's.
                    group.add(new THREE.Mesh(surface(wall, [96, 40], new THREE.Vector3(0, 0, side), within(roof, topEnd, clear)), material));
                }
                // Its roof, its front inside the fin, its aft face, and its floor over the plug, in the fin's base paint.
                const across = (x, v, t) => {
                    const [l, y] = sideAt(x, t);
                    return new THREE.Vector3(x, y, lerp(-l, l, v));
                };
                const roofTop = (u, v) => {
                    const x = lerp(x0, footX, u);
                    return new THREE.Vector3(x, roof(x), lerp(-w(x), w(x), v));
                };
                const face = (x) => (u, v) => {
                    const [l, y] = sideAt(x, u);
                    return new THREE.Vector3(x, y, lerp(-l, l, v));
                };
                group.add(new THREE.Mesh(surface(roofTop, [48, 2], new THREE.Vector3(0, 1, 0)), finPaint));
                group.add(new THREE.Mesh(surface(face(x0), [16, 2], new THREE.Vector3(-1, 0, 0)), finPaint));
                group.add(new THREE.Mesh(surface(face(footX), [16, 2], new THREE.Vector3(1, 0, 0)), finPaint));
                if (floorZ !== undefined) {
                    const floor = (u, v) => across(lerp(nozzle.exit, footX, u), v, 1);
                    group.add(new THREE.Mesh(surface(floor, [16, 2], new THREE.Vector3(0, -1, 0)), finPaint));
                }
            }
        }
        if (nozzle) {
            // The bare nozzle: a straight cone from inside the cowl (or the tail cone) to its exit, its core and plug there.
            const start = cowlEnd ? cowlEnd - 0.25 : nozzle.from;
            const cone = (u, v) => {
                const x = lerp(start, nozzle.exit, u);
                const a = v * 2 * Math.PI;
                // An S-duct's nozzle is the tail cone's last stretch, traced on its outline: round, just over the cone's
                // section there so the fuselage's skin doesn't show through it.
                const c = nozzle.centre(x);
                const r = Math.max(1.01 * nozzle.radius(x), sDuct ? bodyReach(x, c) + 0.015 : 0);
                return new THREE.Vector3(x, c - r * Math.cos(a), r * Math.sin(a));
            };
            group.add(new THREE.Mesh(surface(cone, [8, 48], new THREE.Vector3(0, -1, 0)), paint(BARE_METAL, { metalness: 0.6, roughness: 0.35, side: THREE.DoubleSide })));
            const rExit = nozzle.radius(nozzle.exit);
            group.add(exhaustEnd(nozzle.exit, nozzle.centre(nozzle.exit), rExit, rExit, 0, { plug: !nozzle.plug }));
            if (nozzle.plug) {
                // A plug traced aft of the exit (the MD-11's long one): a cone from inside the exit to its tip.
                const { radius: rp, centre: cp, tip } = nozzle.plug;
                const base = nozzle.exit - 0.15;
                // Drawn shorter than traced (the trace's 1.8 m point stood out too far in 3D): about three of its radii out of
                // the nozzle, a cone with a blunt, rounded nose.
                const end = Math.min(tip[0], nozzle.exit + 3 * rp);
                const plug = (u, v) => {
                    const x = lerp(base, end, u);
                    const r = rp * Math.sqrt(Math.max(1 - u ** 1.6, 0)) * (1 - 0.35 * u);
                    const a = v * 2 * Math.PI;
                    return new THREE.Vector3(x, lerp(cp, tip[1], u) - r * Math.cos(a), r * Math.sin(a));
                };
                group.add(new THREE.Mesh(surface(plug, [24, 32], new THREE.Vector3(0, -1, 0)), paint(ENGINE_INSIDE.plug, { metalness: 0.5, roughness: 0.35 })));
            }
        }
    }
    // The landing gear down: each leg's wheels on the ground line, its strut straight up to the structure over the
    // axle (the wing's lower surface, or the belly), unless the shape gives its attachment; a main leg's side brace runs
    // in to the structure a little inboard.
    const gear = options.gear ? shape.gear : undefined;
    if (gear) {
        const [root, span] = ends(wing.leading, 0);
        /** The wing's lower surface at (x, y), x held inside the chord's middle (where a main gear's trunnion is). */
        const underWing = (x, y) => {
            const out = Math.min(Math.max(y, root), span);
            const leading = at(wing.leading, out);
            const chord = at(wing.trailing, out) - leading;
            const a = Math.min(Math.max((x - leading) / chord, 0.3), 0.75);
            return [leading + a * chord, wingZ(out) - 0.55 * halfThickness(a, wingRatio(out)) * chord];
        };
        /** The fuselage's underside at x, y out from the centerline (its lower quarter-ellipse). */
        const underBody = (x, y) => {
            const widest = widestAt(x);
            const t = Math.min(Math.abs(y) / (half(x) || 1), 0.95);
            return widest - (widest - belly(x)) * Math.sqrt(1 - t * t);
        };
        // Gear doors (a standard, docs/SHAPES.md, Gear: no source here prints them), in the underside's paint, inside each
        // leg's group so they fold with it: the nose well's pair hanging open beside the nose leg, the well's length ahead
        // of the strut (the leg folds forward into it); and a main leg's strut door, on its outboard side from the wing to
        // just above the tires.
        const doorPaint = paint(wingUnder, { side: THREE.DoubleSide });
        const panel = (dx, dy, x, y, z) => {
            const m = new THREE.Mesh(new THREE.BoxGeometry(dx, dy, 0.03), doorPaint);
            m.position.set(x, y, z);
            return m;
        };
        const gearDoors = (leg, side, top) => {
            const [diameter, width] = leg.tire;
            const across = leg.wheels === 1 ? width / 2 : (leg.spacing ?? width * 1.2) / 2 + width / 2;
            if (leg.kind === 'nose') {
                const length = top.y - gear.ground + 0.3;
                const deep = Math.min(across + 0.1, 0.45 * (top.y - gear.ground));
                // Its top edge along the belly between its ends (the belly rises toward the nose), a little into the skin.
                const aft = top.x + 0.25;
                const fore = aft - length;
                return [1, -1].map((s) => {
                    const z = s * (across + 0.12);
                    const hAft = underBody(aft, z) + 0.06;
                    const hFore = underBody(fore, z) + 0.06;
                    const door = panel(Math.hypot(length, hFore - hAft), deep, (aft + fore) / 2, (hAft + hFore) / 2 - deep / 2, z);
                    door.rotation.z = Math.atan2(hAft - hFore, length);
                    return door;
                });
            }
            if (leg.kind !== 'main')
                return [];
            const axleTop = gear.ground + 1.25 * diameter;
            const tall = top.y - axleTop;
            if (tall < 0.3)
                return [];
            const radius = diameter * 0.19;
            return [panel(0.65 * diameter, tall, top.x, axleTop + tall / 2, side * (leg.y + radius + 0.06))];
        };
        for (const leg of gear.legs) {
            const onWing = (leg.mount ?? (leg.kind === 'main' ? 'wing' : 'fuselage')) === 'wing';
            // Into the structure a little, so no seam shows where the strut meets it.
            const mountAt = (x, y) => {
                if (onWing) {
                    const [mx, mz] = underWing(x, y);
                    return new THREE.Vector3(mx, mz + 0.05, y);
                }
                // A leg outboard of the fuselage's side (the BAe 146's, from a sponson) leans in to the side.
                const inside = Math.min(y, 0.9 * half(x));
                return new THREE.Vector3(x, underBody(x, inside) + 0.1, inside);
            };
            for (const side of leg.y > 0 ? [1, -1] : [1]) {
                const top = mountAt(leg.top?.[0] ?? leg.x, leg.y);
                if (leg.top)
                    top.setY(leg.top[1]);
                const length = top.y - gear.ground;
                const brace = leg.kind === 'nose' || leg.kind === 'center' ? undefined : mountAt(top.x, leg.y - 0.35 * length);
                if (brace && leg.kind === 'body')
                    brace.set(top.x - 0.3 * length, underBody(top.x - 0.3 * length, leg.y), leg.y);
                top.z *= side;
                brace?.setZ(brace.z * side);
                const legGroup = gearLeg(leg, side * leg.y, gear.ground, top, brace);
                for (const door of gearDoors(leg, side, top))
                    legGroup.add(door);
                group.add(legGroup);
            }
        }
    }
    // Centered on the origin, nose toward −x.
    group.position.x = -L / 2;
    const holder = new THREE.Group();
    holder.add(group);
    if (gear)
        holder.userData.ground = gear.ground;
    return holder;
}
