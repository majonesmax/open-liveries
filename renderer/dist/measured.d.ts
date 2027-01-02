import type { Geometry } from './geometry.js';
import type { Point } from './scheme.js';
/** [a, b] pairs along a line, in meters (docs/SHAPES.md says which axes each line uses). */
type Line = Point[];
interface Surface {
    /** Plan view: [y, x] root to tip. */
    leading: Line;
    trailing: Line;
    /** Front view: [y, z] root to tip. */
    z: Line;
    /** Front view: [y, meters] top to bottom, from the root out where the drawing shows it clearly. */
    depth?: Line;
    /** A wing's rise in level flight over `z` (on the ground): [y, meters], root (0) to tip. */
    bend?: Line;
    /** A wing's flap track fairings: out from the centerline, front and aft ends, depth below the wing (meters). */
    fairings?: {
        y: number;
        x: [number, number];
        depth: number;
        width?: number;
    }[];
    /** A wing's trailing-edge flaps: each panel's ends (y), chord share and slots; the settings printed, in degrees. */
    flaps?: {
        segments: {
            y: [number, number];
            chord: number;
            slots: 1 | 2 | 3;
        }[];
        detents?: Record<string, number>;
        note?: string;
    };
    /** A wing's leading-edge devices: ends (y), kind, chord share, and how far they turn when out where printed. */
    slats?: {
        y: [number, number];
        kind: 'slat' | 'krueger';
        chord: number;
        angle?: number;
    }[];
    /** A wing's spoiler panels: ends (y), hinge and trailing lines as chord shares ahead of the trailing edge, and how far
     *  they rise as ground spoilers, degrees, where printed. */
    spoilers?: {
        panels: {
            y: [number, number];
            front: number;
            back: number;
            ground?: number;
        }[];
        ground?: number;
        note?: string;
    };
}
/** A rear-mounted engine's stub pylon: a surface from the fuselage's side to the nacelle, and its thickness. */
interface Pylon extends Surface {
    thickness: number;
}
/** A shape file: an aircraft type measured from its manufacturer's drawings (schema/shape.schema.json). */
export interface MeasuredShape {
    id: string;
    name: string;
    types: string[];
    fuselage: {
        length: number;
        crown: Line;
        belly: Line;
        halfWidth: Line;
        widest?: number;
        /** An upper deck above the main tube (a 747's): its top from the side, its width from the front. */
        hump?: {
            crown: Line;
            width: number;
            section?: Line;
        };
        /**
         * The wing-to-body fairing: its ends and full-section run along the body (from below) and its lower outline at
         * full section, [y, z] from the centerline to the wing's underside (front view).
         */
        wingFairing?: {
            x: [number, number];
            full: [number, number];
            section: Line;
        };
        /**
         * The APU's exhaust where it leaves the tail cone (docs/SHAPES.md): its opening's middle (x back, y out to the
         * left, z up), `width` across and `height` tall (default round), facing aft; `bare`, meters of tail cone ahead
         * of it left as bare metal. Left out: not measured (the end is closed in the body's paint).
         */
        apu?: {
            x: number;
            y?: number;
            z: number;
            width: number;
            height?: number;
            bare?: number;
        };
    };
    fin: {
        leading: Line;
        trailing: Line;
        fillet?: Line;
        rudder?: Line;
        lower?: Line;
    };
    /** On the fuselage, or on the fin (a T-tail). */
    stabilizer: Surface & {
        mount?: 'fuselage' | 'fin';
        side?: Line;
    };
    wing: Surface;
    wingtip?: {
        kind: string;
        leading: Line;
        trailing: Line;
        front?: Line;
        lower?: {
            leading: Line;
            trailing: Line;
            front?: Line;
        };
    };
    engines: {
        x: [number, number];
        cowlEnd?: number;
        /**
         * Under the wing (the default), on the rear fuselage on a stub `pylon`, or on the tail's centerline (`tail`: the
         * MD-11's through the fin's base, the 727's in the tail cone fed by an S-duct).
         */
        mount?: 'wing' | 'fuselage' | 'tail';
        /** A tail engine's air path: through its nacelle (`straight`, the default), or from an intake on the crown (`s`). */
        duct?: 'straight' | 's';
        /** A tail engine's strut: from x to x, where its nacelle is joined to the crown under it. */
        strut?: [number, number];
        /**
         * From above: [x, y] of its nacelle's (or intake's) side from its middle, inlet to exhaust: a tail engine's, or a
         * nacelle on a wing that isn't round (a turboprop's, deep and narrow; a 737's, wider than tall).
         */
        halfWidth?: Line;
        /**
         * Seen from ahead, where a wing engine's nacelle isn't round below (a 737's, flat under its fan): its lower half's
         * superellipse exponent (2 round), one held from the lip to `cowlEnd` or [x, exponent] along it. Its top stays round.
         */
        section?: {
            lower: number | Line;
        };
        /** A tail engine's bare exhaust where it shows, from the side. */
        nozzle?: {
            top: Line;
            bottom: Line;
        };
        pylon?: Pylon;
        /** A propeller ahead of the nacelle (a turboprop's): its disc's plane, hub height, diameter, blades and spinner. */
        propeller?: {
            x: number;
            z: number;
            diameter: number;
            blades: number;
            spinner?: {
                x: [number, number];
                diameter: number;
            };
        };
        y: number;
        top: Line;
        bottom: Line;
        inlet?: {
            z: number;
            width: number;
            height: number;
        };
    }[];
    cabin: {
        windows: {
            z: [number, number];
            width: number;
            x: number[];
            note?: string;
            wouldBe?: [number, number];
        };
        /** A double-deck cabin's upper row, as `windows`. */
        upperWindows?: {
            z: [number, number];
            width: number;
            x: number[];
            note?: string;
        };
        doors: {
            kind: 'door' | 'exit' | 'cargo';
            x: [number, number];
            z: [number, number];
            side?: 'left' | 'right';
        }[];
    };
    cockpit: {
        windows: Line[];
    };
    /** The landing gear down, the aircraft on its wheels: the ground's height (z) and one side's legs, nose first. */
    gear?: {
        ground: number;
        legs: GearLeg[];
    };
}
/** A landing gear leg (docs/SHAPES.md, Gear): meters, its axle (a bogie's middle) at x, its middle y out. */
export interface GearLeg {
    kind: 'nose' | 'main' | 'body' | 'center';
    x: number;
    y: number;
    /** What its strut hangs from: the wing's lower surface (main gear's default) or the belly (the others'). */
    mount?: 'wing' | 'fuselage';
    /** The strut's attachment, [x, z], where the drawing shows it. */
    top?: Point;
    /** 1, 2 side by side, 4 or 6 on a bogie of two or three axles. */
    wheels: 1 | 2 | 3 | 4 | 6;
    /** Between the tires' centers across an axle. */
    spacing?: number;
    /** A bogie's first to last axle. */
    tandem?: number;
    /** [diameter, width]. */
    tire: [number, number];
}
/** A parsed JSON value that is a shape file rather than a parametric AircraftShape. */
export declare function isMeasuredShape(shape: unknown): shape is MeasuredShape;
/** What a shape file read from JSON lacks for drawing (schema/shape.schema.json checks the rest). */
export declare function measuredShapeProblems(shape: unknown): string[];
/** A measured shape as a Geometry, a section at a time over the same frame. */
export declare function layoutMeasured(m: MeasuredShape): Geometry;
export {};
