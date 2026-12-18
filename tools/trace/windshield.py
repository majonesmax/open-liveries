# windshield.py shapes/<TYPE>.json [...], after smooth.py (and tipmeet.py); build.py runs it too: the windshield meets
# its twin on the nose's centerline, which from the side is the outline's top (docs/SHAPES.md, Cockpit). Drawings place
# the panes only roughly up there (Boeing's sheets draw the 737s' 0.06-0.2 m low), so in the fuselage texture the left
# and right windshields stopped short of each other across the crown. The windshield, the pane reaching nearest the
# outline's top, has its post put on the outline: the edge rising steeply from its foremost point along its upper side
# (to where its top edge levels off). Each of its points within REACH under the outline is lifted onto it, rounded up
# to the mm: the texture's height share is an arcsine, steepest at the crown, so a post point even 0.3 mm under it
# opened a gap of 0.015 of the texture's height between the two windshields head-on. The outline's own points go
# between, so the post follows its curve rather than cutting under it. The rest of the pane was drawn low too: it's
# raised as the post was, by height from its foot's lift to its top's, so its top and bottom edges stay as level as
# drawn rather than falling away from the post (a light wedge between the windshields at the post's top). The drawn
# foot's corner, just aft of the foot and lower, goes with the foot. The next panes' glass within NEAR of the
# windshield's edge is raised as much as the windshield there, less the further out to FRAME, so the frame between
# them stays as drawn. A post point further under than REACH (a drawn edge running down the nose's side, not its
# centerline: the 737-200's) stays and nothing is raised; there the post's foot wants the front view. Over an upper deck
# (a 747's) the outline's top is the deck's crown. Where the windshields meet already (within MEET: tools/validate.py's
# check) the post is only seated: its points within SEAT of the outline put on it, as smooth.py can move the crown
# after build.py ran this, and the pane raised as little.
import json, math, re, subprocess, sys
import numpy as np

REACH = 0.25   # m: the furthest a drawing's post has been found under the outline (the 737-300's, 0.23 m)
MEET = 0.02    # the texture's share: tools/validate.py's tolerance
SEAT = 0.03    # m: where the windshields meet already, post points this far under the outline are seated on it
FOOT = 0.03    # m: the drawn foot's corner, this far aft of the foremost point and lower, goes with the foot
NEAR = 0.08    # m: the next panes' glass this near the windshield's is raised as much (the frame between them)
FRAME = 0.25   # m: and less the further, to none this far


def outline(shape):
    fu = shape['fuselage']; crown = np.array(sorted(fu['crown']), float); belly = np.array(sorted(fu['belly']), float)
    deck = np.array(sorted(fu['hump']['crown']), float) if 'hump' in fu else None
    xs = sorted({x for x, _ in fu['crown']} | ({x for x, _ in fu['hump']['crown']} if deck is not None else set()))
    def top(x):
        z = float(np.interp(x, *crown.T))
        if deck is not None and deck[0, 0] <= x <= deck[-1, 0]: z = max(z, float(np.interp(x, *deck.T)))
        return z
    return top, (lambda x: float(np.interp(x, *belly.T))), xs


def gap(shape):
    """tools/validate.py's windshield_gap: how far short of the crown the glass stops, in the texture's share."""
    top, bottom, _ = outline(shape); best = -1.0
    for pane in shape['cockpit']['windows']:
        for x, z in pane:
            t, b = top(x), bottom(x); r = (t - b) / 2 or 1
            best = max(best, math.asin(max(-1.0, min(1.0, (z - (t + b) / 2) / r))) * 2 / math.pi)
    return 1 - best


def meet(shape, reach=REACH):
    """The windshield's post put on the outline's top and the pane raised with it (above); returns the most a point
    moved (m), 0 where nothing moved."""
    panes = shape['cockpit']['windows']
    if not panes: return 0.0
    # Glass stopping short of the crown is a pane drawn low; where it meets already, the post is only seated on the
    # outline (one moved by smooth.py after build.py ran this, or rounded under it), its pane raised as little.
    low = gap(shape) > MEET
    if not low: reach = SEAT
    top, _, xs = outline(shape)
    under = lambda p: top(p[0]) - p[1]
    up = lambda x: math.ceil(round(top(x) * 1000, 6)) / 1000                   # the outline there, rounded up to the mm
    # Raised by dz, never above the outline (nor lowered where the drawing has it above).
    rise = lambda x, z, dz: round(min(z + dz, max(z, top(x))), 3)
    k = min(range(len(panes)), key=lambda i: min(under(p) for p in panes[i]))
    pane = panes[k]; n = len(pane)
    f = min(range(n), key=lambda i: (pane[i][0], -pane[i][1]))                 # the foremost point
    # The post rises from there along the pane's upper side (the neighbour that's higher), as long as it climbs
    # steeply: where it levels off (under 0.3 m a meter) the pane's top edge begins, off the centerline.
    step = 1 if pane[(f + 1) % n][1] >= pane[(f - 1) % n][1] else -1
    path = [f]
    while len(path) < n:
        i, j = path[-1], (path[-1] + step) % n
        dx, dz = pane[j][0] - pane[i][0], pane[j][1] - pane[i][1]
        # Seating, the post goes on as long as it's near the outline: smoothing the crown can bend it there.
        if (dz <= 0 or dx < 0 or dz < 0.3 * dx) and (low or dx < 0 or abs(under(pane[j])) > SEAT): break
        path.append(j)
    t = path[-1]
    # The post's points going on the outline (seating, not those well above it: the A330-200's drawing has them so).
    on = [i for i in path if under(pane[i]) <= reach and (low or under(pane[i]) >= -SEAT)]
    if not on: return 0.0
    # The drawn foot's corner: the points just aft of the foremost point and lower, the other way round the pane.
    foot = []
    j = (f - step) % n
    while (j not in path and len(path) + len(foot) < n - 2 and 0 <= pane[j][0] - pane[f][0] <= FOOT
           and pane[j][1] < pane[f][1]):
        foot.append(j); j = (j - step) % n
    # How far the pane was drawn low, by height: from the post's foot's lift to its top's. Not where part of the post
    # is further under than reach (the ATRs'): there only the post's points within reach go on the outline.
    whole = len(on) == len(path)
    zf, zt = pane[f][1], pane[t][1]
    lf, lt = (max(under(pane[f]), 0.0), max(under(pane[t]), 0.0)) if whole else (0.0, 0.0)
    if not whole or not low: foot = []

    def lift(z):
        s = 0.0 if zt <= zf else min(max((z - zf) / (zt - zf), 0.0), 1.0)
        return lf + s * (lt - lf)
    rest = [i for i in range(n) if i not in path and i not in foot]
    raised = {i: [pane[i][0], rise(*pane[i], lift(pane[i][1]))] for i in rest}
    post = {i: [pane[i][0], up(pane[i][0]) if not low else max(pane[i][1], up(pane[i][0]))] for i in on}
    out = []
    for j in range(n):                                                         # round the pane in its own order
        i = (f + step * j) % n
        if i in foot: continue
        out.append(post.get(i) or raised.get(i) or pane[i])
        # Between two points of the post on the outline, the outline's own points.
        nxt = (f + step * (j + 1)) % n
        if i in post and nxt in post and i != t:
            a, b = pane[i][0], pane[nxt][0]
            out += [[round(x, 3), up(x)] for x in (xs if a < b else xs[::-1]) if min(a, b) < x < max(a, b)]
    moved = max([math.dist(pane[i], q) for i, q in {**post, **raised}.items()] + [0.0])
    # The next panes' glass near the windshield raised with it, so the frame between them stays as drawn.
    # Measured to the windshield's nearest edge (not corner), raised as the windshield is there.
    edges = [(pane[i], pane[(i + 1) % n]) for i in range(n) if i in rest or (i + 1) % n in rest]
    def nearest(x, z):
        best = (math.inf, 0.0)
        for (ax, az), (bx, bz) in edges:
            dx, dz = bx - ax, bz - az
            s = min(max(((x - ax) * dx + (z - az) * dz) / ((dx * dx + dz * dz) or 1), 0.0), 1.0)
            qz = az + s * dz
            best = min(best, (math.dist((x, z), (ax + s * dx, qz)), lift(qz)))
        return best
    if edges and (lf or lt):
        for m, other in enumerate(panes):
            if m == k: continue
            new = []
            for x, z in other:
                d, dz = nearest(x, z)
                dz *= min(max((FRAME - d) / (FRAME - NEAR), 0.0), 1.0)
                new.append([x, rise(x, z, dz)] if dz >= 0.0005 else [x, z])
                moved = max(moved, abs(new[-1][1] - z))
            panes[m] = new
    if out == pane and moved < 0.0005: return 0.0
    panes[k] = out
    return max(moved, 0.001)


if __name__ == '__main__':
    for path in sys.argv[1:]:
        text = open(path).read(); shape = json.loads(text)
        moved = meet(shape)
        if moved and text.startswith('{\n "'):   # build.py's layout, as smooth.py keeps it
            open(path, 'w').write(re.sub(r'\[\s+(-?[0-9.e-]+),\s+(-?[0-9.e-]+)\s+\]', r'[\1, \2]',
                                         json.dumps(shape, indent=1, ensure_ascii=False)) + '\n')
        elif moved:
            open(path, 'w').write(json.dumps(shape, indent=2, ensure_ascii=False) + '\n')
            subprocess.run(['npx', 'prettier', '--write', path], check=True, capture_output=True)
        print(f"{path}: windshield post {'moved up to %.3f m' % moved if moved else 'already on the outline'}")
