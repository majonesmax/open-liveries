# lowerblade.py: a split wingtip's lower blade (the 737 MAX's Advanced Technology winglet), from its traced pixels in the
# side and front views (`wingtip.lower.*` in <dir>/side.anchors.json and front.anchors.json), onto shapes/<TYPE>.json
# as `wingtip.lower` (docs/WINGTIPS.md). Placed from the wing's tip as the shape has it: the side view's points by
# their offsets from the upper blade's root (`refs.side.tipRoot`: the wing tip's leading edge where the device leaves
# it), the front view's from the bend (`refs.front.tipRoot`); px to m by the side view's nose-to-tail scale. The two
# views draw its depth differently (the 737-8's side 0.58 m, front 0.81 m, as they do the upper blade's height), so
# both are scaled to their mean, as the built upper blade sits between its views.
#   lowerblade.py tools/trace/b38m shapes/B38M.json [more shapes/<TYPE>.json: the same blade on the same wing]
import json, re, sys
d = sys.argv[1]
side = json.load(open(f'{d}/side.anchors.json')); front = json.load(open(f'{d}/front.anchors.json'))
recipe = json.load(open(f'{d}/recipe.json'))
ppm = (recipe['refs']['side']['tail'] - recipe['refs']['side']['nose']) / recipe['length']
sl, st, fl = side['wingtip.lower.leading'], side['wingtip.lower.trailing'], front['wingtip.lower.front']
(sx0, sz0), (fy0, fz0) = side['wingtip.lower.root'], front['wingtip.lower.root']
side_depth = (max(z for x, z in sl + st) - sz0) / ppm
front_depth = (max(z for y, z in fl) - fz0) / ppm
k_side, k_front = (side_depth + front_depth) / 2 / side_depth, (side_depth + front_depth) / 2 / front_depth
for f in sys.argv[2:]:
    s = json.load(open(f)); w, t = s['wing'], s['wingtip']
    yt, xl = w['leading'][-1]; zt = w['z'][-1][1]
    sp = lambda pts: [[round(xl + (x - sx0) / ppm, 3), round(zt - (z - sz0) / ppm * k_side, 3)] for x, z in pts]
    lower = {'leading': sp(sl), 'trailing': sp(st),
             'front': [[round(yt + (y - fy0) / ppm, 3), round(zt - (z - fz0) / ppm * k_front, 3)] for y, z in fl]}
    # The sheet's side view merges the blade's outline with the wing's at its scale (its trace drew it across the whole
    # tip chord: wrong, 2026-12-23). Where the recipe gives `lowerBlade`, the side outline is set from it instead: a
    # tapered blade from that share of the tip chord back to the wing's trailing edge, down to a tip of `tipChord`
    # ending where the sheet's trailing tip is, at the sheet's depth. Its share and tip are read off Boeing's own
    # pictures of the winglet (boeing.com 737 MAX winglets page), not measured: leads for the planform only.
    pf = recipe.get('lowerBlade')
    if pf:
        xe = w['trailing'][-1][1]; c = xe - xl
        top = max(z for x, z in lower['leading'] + lower['trailing']); bottom = min(z for x, z in lower['leading'] + lower['trailing'])
        tip = max(x for x, z in lower['trailing'])
        n = 5
        lower['leading'] = [[round(xl + pf['rootLeading'] * c + (tip - pf['tipChord'] - xl - pf['rootLeading'] * c) * i / n, 3),
                             round(top + (bottom - top) * i / n, 3)] for i in range(n + 1)]
        lower['trailing'] = [[round(xe + (tip - xe) * i / n, 3), round(top + (bottom - top) * i / n, 3)] for i in range(n + 1)]
    # Straight head-on too, root to tip (owner, 2026-12-23: the traced line's wobble read as a wave from below).
    if recipe.get('upperFront'):
        (y0, z0), (y1, z1) = lower['front'][0], min(lower['front'], key=lambda p: p[1])
        lower['front'] = [[round(y0 + (y1 - y0) * i / 4, 3), round(z0 + (z1 - z0) * i / 4, 3)] for i in range(5)]
    # Into the file's text, the rest of it untouched (its compact objects kept): after the wingtip's last line.
    text = open(f).read()
    # The upper blade head-on (`upperFront`): straight from the wing's tip to its traced top. The sheets draw the wing
    # running on flat about 0.4 m past its plan-view tip before the blades split (their blended root), which the trace
    # kept as a bend; the airplane (Boeing's and Commons photos, head-on) shows a clean split at the wing's end
    # (owner, 2026-12-23).
    if recipe.get('upperFront'):
        (y0, z0), (y1, z1) = t['front'][0], max(t['front'], key=lambda p: p[1])
        line = ',\n'.join(f'   [{round(y0 + (y1 - y0) * i / 4, 3)}, {round(z0 + (z1 - z0) * i / 4, 3)}]' for i in range(5))
        a = text.index('\n "wingtip": {'); b = text.index('\n  "front": [', a) + len('\n  "front": [')
        e = text.index('\n  ]', b)
        text = text[:b] + '\n' + line + text[e:]
        # Its trailing edge from the side, straight from the wing's trailing edge to the tip (a traced wobble); the
        # leading edge keeps its fillet, the blade's curve up out of the wing.
        (x0, z0), (x1, z1) = t['trailing'][0], max(t['trailing'], key=lambda p: p[1])
        line = ',\n'.join(f'   [{round(x0 + (x1 - x0) * i / 4, 3)}, {round(z0 + (z1 - z0) * i / 4, 3)}]' for i in range(5))
        b = text.index('\n  "trailing": [', a) + len('\n  "trailing": [')
        e = text.index('\n  ]', b)
        text = text[:b] + '\n' + line + text[e:]
        t = json.loads(text)['wingtip']
    block = re.sub(r'\[\s+(-?[0-9.e-]+),\s+(-?[0-9.e-]+)\s+\]', r'[\1, \2]', json.dumps({'lower': lower}, indent=1))
    block = '\n'.join(' ' + l for l in block.split('\n')[1:-1])   # the wingtip is top level: its keys at two spaces
    text = re.sub(r',\n  "lower": \{.*?\n  \}(?=\n \})', '', text, flags=re.S)   # a lower blade already there
    i = text.index('\n "wingtip": {'); j = text.index('\n }', i)
    text = text[:j] + ',\n' + block + text[j:]
    json.loads(text)
    open(f, 'w').write(text)
    print(f, f'lower blade {(side_depth + front_depth) / 2:.2f} m deep (side {side_depth:.2f}, front {front_depth:.2f}),',
          f'{(max(x for x, z in st) - sx0) / ppm:.2f} m from the tip leading edge to its trailing tip')
