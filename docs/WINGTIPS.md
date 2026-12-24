# Wingtips: what each type really carries, and what we draw (evaluation 2026-12-23)

Started from the maintainer's flags in the app (2026-12-23): UPS N348UP, a 767-300F, flies with blended winglets and ours has
none; Alaska N224AK, a 737-900ER, carries split scimitars and ours shows only the upper blade. The maintainer: several 737s
have a lower part we don't show, and it could be on other types.

## What the shapes can say today

`wingtip` (shape.schema.json) is one device per shape: `kind` (winglet, blended, sharklet, split, fence) and its
leading and trailing edges from the side, its middle from the front, **from the wing up to its tip**. Nothing can go
below the wing. So `split` and `fence` are drawn as their upper halves only. One shape per designator (variants only
by id, as `B763-passenger`), and nothing per airframe: a retrofit (blended winglets on a 767, split scimitars on a
737-800) can't be told from a plane without them.

## Type by type

**Missing on every airframe of the type** (a shape fix, measured from the maker's drawings):

| Shape | Real tip | Ours | Fix |
|---|---|---|---|
| B37M, B38M, B39M, B3XM | Advanced Technology winglet: upper blade and a lower blade below the wing, standard on every MAX | upper only (`split`) | add the lower blade |
| A388 | wingtip fence above and below | upper half (`fence`) | add the lower half |
| MD11 (both) | upper winglet and a small lower one | upper only | add the lower winglet |
| A306 | wingtip fences above and below (A300-600, as the A310) | none (the sheet doesn't draw them; SHAPES.md) | add the fences |
| A400 | winglets | none | add them (check the drawing) |
| E145, E135 | sources conflict: plain tip, or small winglets (E45X has its larger ones) | none | check the Embraer drawing and photos first |

**Differs by airframe** (retrofits or options: a variant and a way to pick it):

| Type | Variants seen | Ours | Known so far |
|---|---|---|---|
| 737-800, -900ER (B738, B739) | none, blended, split scimitar (APB retrofit: a scimitar tip on the blended winglet and a ventral blade below) | blended | split: United (launch customer 2013, -800 and -900ER), Southwest (-800s), Aeromexico (13 -800s), flydubai; Alaska N224AK by the maintainer's photo. Others to check (Delta, Ryanair, Sun Country, WestJet, Copa) |
| 737-700 (B737) | none, blended, split | blended | Southwest some -700s split (check) |
| 737-600 (B736) | none, blended (rare) | none | fine as is |
| 737 Classic (B733-B735) | none, blended (APB retrofit, few left) | none | fine as is |
| A319, A320, A321 (ceo) | wingtip fences above and below (standard to ~2012), sharklets (option from 2012, rarely retrofitted) | sharklet | many US ceo fleets have fences: likely American's, United's and Delta's A319/A320s, JetBlue's older A320s. **Probably the biggest miss at LAX and MSP.** Needs a fence variant and a per-airline/airframe pick |
| 757-200, -300 (B752, B753) | none, blended (APB retrofit) | none | blended: United, Delta (SHAPES.md says so); American, FedEx, UPS to check |
| 767-300ER, -300F (B763, B763-passenger) | none, blended (APB retrofit, 11 ft tall) | none | blended: UPS (whole fleet program from 2013, contracts with APB, Delta TechOps, Evergreen), United, Delta (most); FedEx none (check); ATI/ABX by airframe |
| 767-200 (B762) | none, blended (rare) | none | fine as is |
| 747-400 (B744 both) | winglets (the domestic -400D none) | winglet | fine |

**Right as drawn:** A20N, A21N, A319neo (sharklets); A332, A333, A343, A346 (winglets); A338, A339 (the neo's
sharklet); A359, A35K (blended); BCS1, BCS3; CRJ2, CRJ7, CRJ9; E170, E75L, E190, E195, E45X (winglets); C17; the
raked tips of B748, B77W, B77L, B772's plain tip, B778/B779, the 787s (planform, no device); B712, B722, B732, B742,
B74S, B462, DC9s, DC10, L101s, MD82, MD90, the turboprops, CN35, C30J, AN12, E2s (none). Check each against a photo
as it's touched; these are from the types' standard builds.

## How it's done (2026-12-23)

- **Below the wing:** `wingtip.lower` (and a variant's), the same lines going down. Exported as `tip.lower`.
- **Variants:** a shape's `wingtips`, named devices beside the default (`kind: none` a plain tip), written by
  `tools/trace/tipdevice.py` from a spec in `tools/trace/tips/` (a device off a maker's sheet in page points; or the
  shape's default with a lower part set out in proportion, `base: default`; or another shape's device fitted to this
  wing, `fitFrom`; `as: default.lower` adds a lower part to the default itself). Exported as `shapes[id].tips`.
- **Picks:** `wingtips.json` at the root (its schema `schema/wingtips.schema.json`): `airlines[ICAO][designator]` and
  `airframes[registration]`, each a tip name with `confidence` and `sources`. `tools/validate.py` checks each pick
  names a tip its type's shape has. Exported as `tipPicks`. An app picks by registration, then airline, then the default, and ask for `"B738~split"`; an app's
  drawing code builds that id. Not in a scheme: a fleet mixes retrofitted and not, and a tip isn't paint.

## The plan (as first written)

1. **Below the wing.** Let `wingtip` carry a lower part: `lower: { leading, trailing, front }`, the same lines going
   down from the wing (z below the tip's root). Renderers draw it as the upper. Then the always-missing ones (MAX lower
   blade, A380 and A300-600 fences, MD-11 lower winglet, A400M's) from the makers' drawings (ACAP front and side views)
   and Commons photos as leads. Each source kept in open-liveries-sources (tools/sources.py).
2. **Variants per type.** A shape's `wingtips`: the other devices its airframes fly with, by name (`B738`: `split`,
   `none`; `A320`: `fence`; `B752`, `B763`: `blended`), each measured as the default is. The default stays what most of
   the type's airframes we see carry.
3. **Picking one per plane.** In `airlines/<code>.json`, per type, the airline's usual tip (`"wingtips": { "B739":
   "split" }`) from the airline's or APB's own announcements and press photos; in `airframes/<code>.json`, a
   registration's own where it differs (the maintainer's flags, then checked). The app and the web pick by registration, then
   airline, then the shape's default.
4. **Order:** the MAX's lower blade first (every MAX, seen all day at MSP and LAX); then the A320ceo fences (common, and
   currently drawn wrong the other way); then 737NG split scimitars (United, Southwest, Alaska); then 757/767 blended
   (United, Delta, UPS); then the rest.

## Done

- **The variants and picks (2026-12-23):** `fence` on the A319, A320, A321 (Airbus AC A320 sheet 1, vectors;
  `tips/A320-fence.json`), picked for Delta, United, American A319/A320. `split` on the B737, B738, B739
  (`tips/737NG-split.json`: the blended winglet and a ventral blade 0.45 of its height deep, set out in proportion
  from Aviation Partners' BBJ render; its reach from Boeing's span table, 35.9 m against 35.8), picked for Alaska
  (-800, -900), United (-800, -900) and Southwest (-800). `blended` on the B752, B753, B763, B763-passenger
  (`tips/757-blended.json`, `767-blended.json`: the 737-800's winglet fitted by chord, by APB's spans and heights,
  8 ft 2 in and about 11 ft), picked for United, Delta (757, 767) and UPS (767). Low-confidence ones are marked.
- **The A380's lower fence** (`tips/A388-fence-lower.json`, AC A380 sheet 1 vectors, hung on the traced upper fence)
  and **the MD-11's lower winglet** (`tips/MD11-lower.json`, Boeing's MD-11 ACAP 2.2, sized against its winglet in
  the same picture), on every airframe.
- **Not done:** the A300-600's fences: its Airbus sheet doesn't draw them and the A310's (AC A310, Dec 2009, kept)
  1994 scan shows the tip as a blob. **Checked and right as they were:** the A400M (Airbus's renders show a plain
  tip), the ERJ-135/140/145 (the APMs draw plain tips; only the XR has winglets).

- **2026-12-23: the MAX's lower blade.** `wingtip.lower` (shape.schema.json: `leading`, `trailing`, `front`, going down
  from the wing) on B37M, B38M, B39M and B3XM, by `tools/trace/lowerblade.py` from the 737-8's sheet (D6-38A004 Rev K
  2.2.2, page index 25; `tools/trace/b38m` anchors `wingtip.lower.*`), the same blade on all four (one wing).
  - **Depth and cant from Boeing:** 0.68 m below the wing's tip (the side view draws 0.57, the front 0.80: their mean),
    so the lower tip sits 2.93 m below the upper's, as the sheet's ground clearances say (2.3.2: J 2.79 m, K 5.72 m);
    out 1.22 m head-on, a straight line from the wing's tip.
  - **Its side outline is not the sheet's.** At the sheet's scale the blade's outline merges with the wing's, and the
    first trace drew it across the whole tip chord: a stubby second winglet, wrong (the maintainer, against the photos).
    The recipe's `lowerBlade` sets it instead: from half the tip chord back to the trailing edge, tapering to a 12 cm
    tip where the sheet's trailing tip is. That share and tip are read off Boeing's own pictures of the winglet
    (boeing.com, 737 MAX winglets) and a Commons photo (TUI G-TUMS), not measured: leads for the planform only.
  - **The upper blade straightened** (`upperFront`): each MAX's trace bent flat out of the wing before rising (the
    sheets draw the wing running on about 0.4 m past its plan-view tip before the blades split), and its side trailing
    edge wobbled. Both are now straight lines from the wing's tip to the traced top, which is unchanged (the 35.92 m
    span). The leading edge keeps its fillet up out of the wing, as Boeing's render shows. Blended winglets (737NG,
    A350) really do curve: check each against photos when touched, don't straighten by rule.
  - Drawn by the 3D viewer (examples/svg-viewer measured-model.ts) in the winglet's paint; exported by
    tools/export_shapes.py as `tip.lower`. Not yet in the renderer's side and below drawings (the winglet's painted
    space is the upper blade's), and no scheme paints it on its own (Sunwing's navy).

## Sources so far (leads and announcements)

- Boeing, 737 MAX winglets (boeing.com/commercial/737max/737-max-winglets): its renders of the Advanced Technology
  winglet, the lower blade's planform (leads). Kept in open-liveries-sources.

- UPS 767 winglets: Aviation Week, "UPS Contracts Three MROs To Retrofit 767s With Winglets"; Cargo Facts, "UPS 767s get
  blended winglets" (2013).
- Split scimitars: APB's 737-900ER launch with United (PR Newswire, 2013); United's first retrofitted 737-800 (July
  2013); Southwest's order for its 737-800s (Dallas News, 2014-01-02); Aeromexico's 13 737-800s (PR Newswire).
- A300-600/A310 fences above and below the tip: Airbus newsroom, "Winglets: a tip-top solution" (2017).
- ERJ-145: sources disagree (Wikipedia and Airframer: winglets; a recognition guide: none, the XR's winglets new).
