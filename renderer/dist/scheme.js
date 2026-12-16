// A scheme (liveries/<airline>/<id>.json), as the renderer reads it. Modeled on schema/livery.schema.json, which
// is the authority: these types only describe what it already guarantees.
/**
 * The dorsal fillet's one colour: `fin.fillet` where the scheme gives it, else, on a painted fin (its base not the
 * fuselage's), the fin's base, as such a fin's fillet nearly always is (Turkish's red, LOT's navy). Undefined where
 * the fillet keeps the crown's paint: on a fin in the body's colour, where the body's stripes carry on up into it,
 * and where the scheme says so (`fin.filletFromCrown`: a United 737's white under the blue fin).
 */
export function filletPaint(scheme) {
    const { fin } = scheme;
    if (!fin)
        return undefined;
    if (fin.fillet)
        return fin.fillet;
    if (fin.filletFromCrown)
        return undefined;
    const hex = (c) => c?.startsWith('#') ? c.toUpperCase() : c ? scheme.palette?.[c]?.hex.toUpperCase() : undefined;
    return hex(fin.base) === hex(scheme.fuselage?.base) ? undefined : fin.base;
}
