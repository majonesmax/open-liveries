// What the renderer paints a scheme onto: an aircraft described by a handful of measurements in meters. A scheme
// places everything as shares of each part (docs/COORDINATES.md), so any shape takes any scheme. Positions along
// the aircraft are meters back from the nose; heights are meters up from the fuselage's centerline (negative is
// below it); lateral distances are meters out from the centerline. The built-in shapes are measured types (a
// MeasuredShape, measured.ts); this parametric kind is for your own.
import { A320, B789, E75L } from './builtin-shapes.js';
/** About a 737-800 or an A320: the A320-200, measured (shapes/A320.json). The shape drawn when none is given. */
export const NARROWBODY = A320;
/** About a 787-9 or an A350-900: the 787-9, measured (shapes/B789.json). */
export const WIDEBODY = B789;
/** About an E175 or a CRJ900: the E175 with the enhanced wingtip, measured (shapes/E75L.json). */
export const REGIONAL = E75L;
/**
 * The shapes that come with the renderer, by name: real outlines of three common types, copied from shapes/ when the
 * renderer is built (tools/builtin-shapes.mjs), so drawing on them fetches nothing. They are those types, so a
 * scheme's paint for the type (its `types`, `A320` on the narrowbody, say) applies on them too.
 */
export const SHAPES = {
    narrowbody: NARROWBODY,
    widebody: WIDEBODY,
    regional: REGIONAL,
};
/** A built-in shape by name (from a URL or a setting, say), or undefined if there's none by that name. */
export function shapeNamed(name) {
    return Object.hasOwn(SHAPES, name) ? SHAPES[name] : undefined;
}
/** Every number a shape must have, by its path. */
const REQUIRED = [
    'fuselage.length',
    'fuselage.radius',
    'fuselage.nose.crown',
    'fuselage.nose.belly',
    'fuselage.nose.tip',
    'fuselage.tail.crownFrom',
    'fuselage.tail.crownEnd',
    'fuselage.tail.bellyFrom',
    'fuselage.tail.bellyEnd',
    'cabin.from',
    'cabin.to',
    'cabin.pitch',
    'cockpit.from',
    'cockpit.to',
    ...['fin', 'stabilizer', 'wing'].flatMap((part) => ['rootLeading', 'rootTrailing', 'tipLeading', 'tipTrailing'].map((key) => `${part}.${key}`)),
    'fin.height',
    'stabilizer.span',
    'stabilizer.height',
    'stabilizer.dihedralDeg',
    'wing.span',
    'wing.height',
    'wing.dihedralDeg',
];
/** The value at a dotted path in parsed JSON, if every step on the way is an object. */
function valueAt(value, path) {
    return path
        .split('.')
        .reduce((v, key) => (typeof v === 'object' && v !== null ? v[key] : undefined), value);
}
/** What's missing from a shape read from JSON: numbers it must have, and its engines and doors. */
function missing(shape) {
    const problems = REQUIRED.filter((path) => typeof valueAt(shape, path) !== 'number').map((path) => `${path} must be a number`);
    const engines = valueAt(shape, 'engines');
    const engineKeys = ['front', 'back', 'radius', 'height', 'out'];
    if (!Array.isArray(engines))
        problems.push('engines must be a list');
    else
        engines.forEach((engine, i) => {
            for (const key of engineKeys) {
                if (typeof valueAt(engine, key) !== 'number')
                    problems.push(`engines[${i}].${key} must be a number`);
            }
        });
    if (!Array.isArray(valueAt(shape, 'cabin.doors')))
        problems.push('cabin.doors must be a list (it can be empty)');
    const winglet = valueAt(shape, 'winglet');
    if (winglet !== undefined) {
        for (const key of ['height', 'sweep', 'tipChord']) {
            if (typeof valueAt(winglet, key) !== 'number')
                problems.push(`winglet.${key} must be a number`);
        }
    }
    return problems;
}
/**
 * What's wrong with a shape (an empty list if nothing): enough to catch a typo in a hand-written one. Takes
 * anything, so a shape straight from JSON can be checked before it's used.
 */
export function shapeProblems(input) {
    const absent = missing(input);
    if (absent.length)
        return absent;
    const shape = input;
    const problems = [];
    const { fuselage, fin, wing, stabilizer, cabin, cockpit } = shape;
    const L = fuselage.length;
    const check = (ok, message) => {
        if (!ok)
            problems.push(message);
    };
    const positive = (value, name) => {
        check(Number.isFinite(value) && value > 0, `${name} must be a positive number of meters`);
    };
    const chords = (c, name) => {
        check(c.rootLeading < c.rootTrailing, `${name}: rootLeading must be ahead of rootTrailing`);
        check(c.tipLeading < c.tipTrailing, `${name}: tipLeading must be ahead of tipTrailing`);
    };
    positive(L, 'fuselage.length');
    positive(fuselage.radius, 'fuselage.radius');
    check(fuselage.radius < L / 4, 'fuselage.radius looks too big for its length');
    check(fuselage.nose.crown > 0 && fuselage.nose.crown < L / 2, 'fuselage.nose.crown must be in the front half');
    check(fuselage.nose.belly > 0 && fuselage.nose.belly < L / 2, 'fuselage.nose.belly must be in the front half');
    check(fuselage.tail.crownFrom > L / 2 && fuselage.tail.crownFrom < L, 'fuselage.tail.crownFrom: in the back half');
    check(fuselage.tail.bellyFrom > L / 2 && fuselage.tail.bellyFrom < L, 'fuselage.tail.bellyFrom: in the back half');
    check(fuselage.tail.bellyEnd < fuselage.tail.crownEnd, 'fuselage.tail: bellyEnd must be below crownEnd');
    check(cabin.from < cabin.to && cabin.to <= L, 'cabin: from must be ahead of to, within the fuselage');
    positive(cabin.pitch, 'cabin.pitch');
    check(cockpit.from < cockpit.to, 'cockpit: from must be ahead of to');
    chords(fin, 'fin');
    positive(fin.height, 'fin.height');
    chords(wing, 'wing');
    positive(wing.span, 'wing.span');
    chords(stabilizer, 'stabilizer');
    positive(stabilizer.span, 'stabilizer.span');
    check(shape.engines.length > 0, 'engines: at least one');
    shape.engines.forEach((e, i) => {
        check(e.front < e.back, `engines[${i}]: front must be ahead of back`);
        positive(e.radius, `engines[${i}].radius`);
    });
    return problems;
}
