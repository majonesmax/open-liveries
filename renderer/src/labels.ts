// Titles (lettering) and logos. The dataset places logos but doesn't carry their artwork (docs/LOGOS.md): a logo
// is drawn by the caller's painter if it has one, else as a labeled placeholder square.

import type { Logo, Point, Title } from './scheme.js';
import { clamp } from './geometry.js';
import { round1, svgElement } from './svg.js';
import type { Canvas, Element } from './svg.js';

/** A font's em size is about this many cap heights: titles are measured by cap height. */
export const CAP_HEIGHT_PER_EM = 0.71;
/** A stand-in typeface's lowercase height as a share of its cap height (Helvetica, Arial: ~0.73). */
const STAND_IN_X_HEIGHT = 0.73;
/** A bold sans letter's average advance, in ems: an estimate of how wide a title sets before it's spread. */
export const ADVANCE_PER_EM = 0.58;
/** A title spread wider than its stand-in typeface sets it gets this much stroke (per em, per unit of spread). */
const STROKE_PER_SPREAD = 0.07;

/** A CSS font list from the typefaces the title says come close, then common fallbacks. */
function fontFamilyFor(title: Title): string {
  const type = title.type ?? {};
  const families = (type.similar ?? []).map(
    (family) => `'${family.replace(/ (Bold|Light|Medium|Semibold|Black|Oblique|Italic|Pro)\b/gi, '').trim()}'`,
  );
  const generic = type.strokes === 'brush' ? 'cursive' : type.strokes === 'contrast' ? 'serif' : 'sans-serif';
  return [...new Set(families), 'Helvetica Neue', 'Arial', generic].join(', ');
}

function fontStretchFor(title: Title): string | undefined {
  if (title.type?.width === 'condensed') return 'condensed';
  if (title.type?.width === 'extended') return 'expanded';
  return undefined;
}

export interface TitlePlacement {
  /** The baseline's left end as seen from the left side, in pixels. */
  at: Point;
  capHeight: number;
  /** The length to spread the text over, in pixels; 0 to set it naturally. */
  length: number;
  side: 'left' | 'right';
  /** On the belly: `at` is on the line through the text's middle, not its baseline. */
  centeredOnLine?: boolean;
}

/**
 * On the right side a title covers the same stretch and reads normally, so it's anchored at its aft end, and a
 * turned title takes the mirrored angle (docs/COORDINATES.md › Right side).
 */
export function drawTitle(title: Title, placement: TitlePlacement, parent: Element, canvas: Canvas): void {
  const { at, capHeight, length, side, centeredOnLine = false } = placement;
  // Too small to read; also skips a NaN from a degenerate placement.
  if (!(capHeight > 0.5)) return;
  const type = title.type ?? {};
  const rotation = title.rotationDeg ?? 0;
  const angle = side === 'right' ? rotation : -rotation;
  // A wordmark drawn as its mark, where the painter has it: in the title's box, turned with it, its slant its own.
  if (title.mark && canvas.logoPainter) {
    const baseline = centeredOnLine ? capHeight / 2 : 0;
    const box = {
      x: side === 'right' ? -length : 0,
      y: round1(baseline - capHeight),
      width: round1(length),
      height: round1(capHeight),
      fitWidth: true,
    };
    const colors = [title.color, ...(title.parts ?? []).map((p) => p.color)];
    const logo: Logo = { mark: title.mark, place: title.place, at: title.at, height: title.height, colors };
    const painted = canvas.logoPainter(logo, box, side);
    if (painted) {
      svgElement(
        'g',
        { transform: `translate(${round1(at[0])},${round1(at[1])}) rotate(${round1(angle)})` },
        parent,
      ).appendRaw(painted);
      return;
    }
  }
  const transform =
    `translate(${round1(at[0])},${round1(at[1])}) rotate(${round1(angle)})` +
    (type.slantDeg ? ` skewX(${-type.slantDeg})` : '');
  // A mostly lowercase wordmark with tall lowercase (easyJet's 0.8) reads small set by its cap height in a stand-in
  // with ordinary lowercase: size it so the lowercase matches, the capitals a little over.
  const lower = Array.from(title.text).filter((c) => c !== c.toUpperCase()).length;
  const letters = Array.from(title.text).filter((c) => c.toLowerCase() !== c.toUpperCase()).length;
  const xMatch = type.xHeight && lower * 2 > letters ? type.xHeight / STAND_IN_X_HEIGHT : 1;
  const setSize = (capHeight / CAP_HEIGHT_PER_EM) * xMatch;
  // Spread to its measured length, a stand-in typeface's letters are stretched and their upright strokes stay thin:
  // a wide display face (easyJet's Cooper Black, Lufthansa's own) came out thin and spaced. Thicken them to match.
  const spread = length ? length / (title.text.length * ADVANCE_PER_EM * setSize) : 1;
  // Not for a letter or two: an average advance says nothing about one round letter's width (La Compagnie's big C,
  // lettered apart, came out outlined thick).
  // A tracked title (Delta Connection's thin, spaced CONNECTION) is spread by its gaps, so its letters stay as drawn.
  const strokePerEm =
    !type.tracked && spread > 1.1 && Array.from(title.text.trim()).length >= 3
      ? Math.min((spread - 1) * STROKE_PER_SPREAD, 0.06)
      : 0;
  // A stroke thickens a letter all round, so it also stands taller (half the stroke over the cap line, half under
  // the baseline): the letters are set that much smaller and lifted by half the stroke, so the ink stays between the
  // measured baseline and cap height. Otherwise two lines set close (FedEx's FEDERAL over EXPRESS) run together.
  const fontSize = setSize * (CAP_HEIGHT_PER_EM / (CAP_HEIGHT_PER_EM + strokePerEm));
  const stroke = strokePerEm * fontSize;
  const attributes = (color: string, x: number, spreadTo: number) => ({
    x: round1(x),
    y: round1((centeredOnLine ? capHeight / 2 : 0) - stroke / 2),
    fill: color,
    'font-family': fontFamilyFor(title),
    'font-size': round1(fontSize),
    'font-weight': type.weight ?? 600,
    'font-stretch': fontStretchFor(title),
    textLength: spreadTo ? round1(spreadTo) : undefined,
    lengthAdjust: spreadTo ? (type.tracked ? 'spacing' : 'spacingAndGlyphs') : undefined,
    stroke: stroke ? color : undefined,
    'stroke-width': stroke ? round1(stroke) : undefined,
    'stroke-linejoin': stroke ? 'round' : undefined,
  });
  const parts = title.parts ?? [];
  // Spread in coloured parts: one <text> per part, each spread to its share of the length by its letters. WebKit
  // (Safari, iOS web views) ignores a <text>'s textLength when it holds <tspan>s, so a title in two colours would be
  // set at its natural width there (FedEx's tail would read "FedE", cut at the fin's trailing edge).
  // Laid end to end from the title's left end, in reading order from either side.
  if (parts.length && length) {
    const group = svgElement('g', { transform }, parent);
    const letters = parts.reduce((sum, part) => sum + Array.from(part.text).length, 0);
    let x = side === 'right' ? -length : 0;
    for (const part of parts) {
      const chars = Array.from(part.text);
      const share = (length * chars.length) / letters;
      // SVG drops a <text>'s leading and trailing spaces, so a part's text is set trimmed, spread over its letters'
      // share only, with the gap for its spaces kept ("CMA CGM " then "AIR": the space between them stays).
      const lead = chars.length - Array.from(part.text.trimStart()).length;
      const trail = chars.length - Array.from(part.text.trimEnd()).length;
      const ink = Math.max(chars.length - lead - trail, 0);
      if (ink) {
        const per = share / chars.length;
        svgElement('text', attributes(canvas.color(part.color), x + lead * per, ink * per), group).textContent =
          part.text.trim();
      }
      x += share;
    }
    return;
  }
  const text = svgElement(
    'text',
    {
      transform,
      ...attributes(canvas.color(title.color), 0, length),
      'text-anchor': side === 'right' ? 'end' : 'start',
    },
    parent,
  );
  // Set naturally, parts are one run of text, so they can't overlap and read in order from either side.
  if (parts.length) {
    for (const part of parts) {
      const color = canvas.color(part.color);
      svgElement('tspan', { fill: color, stroke: stroke ? color : undefined }, text).textContent = part.text;
    }
  } else {
    text.textContent = title.text;
  }
}

/** A logo centered on its place, upright and undistorted: the caller's drawing, or a placeholder named by its mark. */
export function drawLogo(
  logo: Logo,
  center: Point,
  height: number,
  view: 'left' | 'right' | 'below',
  parent: Element,
  canvas: Canvas,
): void {
  if (!(height > 1)) return;
  const [cx, cy] = center;
  const width = height;
  const box = { x: round1(cx - width / 2), y: round1(cy - height / 2), width: round1(width), height: round1(height) };
  const group = svgElement('g', { class: 'ol-logo' }, parent);
  svgElement('title', {}, group).textContent = logo.description ? `${logo.mark}: ${logo.description}` : logo.mark;
  const painted = canvas.logoPainter?.(logo, box, view);
  if (painted !== undefined) {
    group.appendRaw(painted);
    return;
  }
  svgElement(
    'rect',
    {
      ...box,
      rx: 2,
      // No fill: a tinted box over the paint read as paint (United's globe tinted the tail's base).
      fill: 'none',
      stroke: '#111',
      'stroke-width': 1,
      'stroke-dasharray': '3 2',
    },
    group,
  );
  const fontSize = clamp(height / 4, 6, 11);
  const label = svgElement(
    'text',
    {
      x: round1(cx),
      y: round1(cy + fontSize / 3),
      'text-anchor': 'middle',
      'font-size': round1(fontSize),
      'font-family': 'Helvetica Neue, Arial, sans-serif',
      fill: '#111',
      'paint-order': 'stroke',
      stroke: '#fff',
      'stroke-width': 2,
    },
    group,
  );
  label.textContent = logo.mark.split('/')[1] ?? logo.mark;
}
