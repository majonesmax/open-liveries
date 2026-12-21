import type { MeasuredShape } from './measured.js';
/** A swept surface (wing, tailplane, fin), by where its root and tip chords start and end, back from the nose. */
export interface Chords {
    rootLeading: number;
    rootTrailing: number;
    tipLeading: number;
    tipTrailing: number;
}
export interface AircraftShape {
    name: string;
    fuselage: {
        /** Nose to tail cone. */
        length: number;
        /** The cabin's radius. */
        radius: number;
        /**
         * How far back the crown and the belly reach full height, and the nose tip's height as a share of the radius
         * (negative is below the centerline).
         */
        nose: {
            crown: number;
            belly: number;
            tip: number;
        };
        /**
         * Where the crown starts to fall and the belly to rise toward the tail, and their heights at the tail as shares
         * of the radius above the centerline.
         */
        tail: {
            crownFrom: number;
            crownEnd: number;
            bellyFrom: number;
            bellyEnd: number;
        };
    };
    /** The cabin windows' run, their spacing, and the gaps for doors (from, to). */
    cabin: {
        from: number;
        to: number;
        pitch: number;
        doors: [from: number, to: number][];
    };
    /** Where the cockpit windows start and end. */
    cockpit: {
        from: number;
        to: number;
    };
    /** Its chords at the root (on the crown) and the tip, and its height above the crown. */
    fin: Chords & {
        height: number;
    };
    /** The tailplane: chords, half span, the root's height and its dihedral. */
    stabilizer: Chords & {
        span: number;
        height: number;
        dihedralDeg: number;
    };
    /** Chords at the fuselage side and the tip, half span, the root's height and its dihedral. */
    wing: Chords & {
        span: number;
        height: number;
        dihedralDeg: number;
    };
    /** Raised wingtips: height, how far back the tip sits, and its chord. Leave out for plain or raked tips. */
    winglet?: {
        height: number;
        sweep: number;
        tipChord: number;
    };
    /** One side's engines (the other side mirrors them): nacelle front and back, radius, center height and lateral. */
    engines: {
        front: number;
        back: number;
        radius: number;
        height: number;
        out: number;
    }[];
}
/** About a 737-800 or an A320: the A320-200, measured (shapes/A320.json). The shape drawn when none is given. */
export declare const NARROWBODY: MeasuredShape;
/** About a 787-9 or an A350-900: the 787-9, measured (shapes/B789.json). */
export declare const WIDEBODY: MeasuredShape;
/** About an E175 or a CRJ900: the E175 with the enhanced wingtip, measured (shapes/E75L.json). */
export declare const REGIONAL: MeasuredShape;
/**
 * The shapes that come with the renderer, by name: real outlines of three common types, copied from shapes/ when the
 * renderer is built (tools/builtin-shapes.mjs), so drawing on them fetches nothing. They are those types, so a
 * scheme's paint for the type (its `types`, `A320` on the narrowbody, say) applies on them too.
 */
export declare const SHAPES: Readonly<{
    narrowbody: MeasuredShape;
    widebody: MeasuredShape;
    regional: MeasuredShape;
}>;
/** A built-in shape by name (from a URL or a setting, say), or undefined if there's none by that name. */
export declare function shapeNamed(name: string): MeasuredShape | undefined;
/**
 * What's wrong with a shape (an empty list if nothing): enough to catch a typo in a hand-written one. Takes
 * anything, so a shape straight from JSON can be checked before it's used.
 */
export declare function shapeProblems(input: unknown): string[];
