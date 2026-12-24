# tipdevice.py: a wingtip device read off a maker's drawing, onto shapes as a named variant (`wingtips.<name>`, the
# devices a type's airframes fly with besides its default `wingtip`) or as the default itself (docs/WINGTIPS.md).
#
#   tipdevice.py tools/trace/tips/A320-fence.json
#
# The spec gives the device's outline in the drawing's page points (read from its vector paths, or off a raster in
# points), the side view's scale (points a meter) and where the device hangs on the wing: one point in each view
# that is a known place on the shape's wing tip (`at`: the tip's leading or trailing edge, at the wing's height in
# the side view; the tip in the front view). Each part (`upper`, `lower`) has its side `leading` and `trailing` from
# its root on the wing to its tip, and its `front` line (or `vertical`: a plate square to the span). The variant
# is written into each listed shape's file, its other text untouched.
import json, re, sys

spec = json.load(open(sys.argv[1]))
k = spec["pointsPerMeter"]


def side_m(pts, s, a):
    af = spec["side"].get("affine")
    if af:
        # Two points along (page x to the shape's x: where the shape's own device was built narrower or wider than
        # its drawing, hung on that device), heights by the page's scale from one level.
        (p0, m0), (p1, m1) = af["x"]
        pz, mz = af["z"]
        return [[round(m0 + (x - p0) * (m1 - m0) / (p1 - p0), 3), round(mz - (z - pz) / k, 3)] for x, z in pts]
    (px, pz), (x0, z0) = spec["side"]["at"], a
    return [[round(x0 + (x - px) / k, 3), round(z0 - (z - pz) / k, 3)] for x, z in pts]


def front_m(pts, a):
    (py, pz), (y0, z0) = spec["front"]["at"], a
    kf = spec.get("frontPointsPerMeter", k)
    return [[round(y0 + (y - py) / kf, 3), round(z0 - (z - pz) / kf, 3)] for y, z in pts]


for f in spec["onto"]:
    shape = json.load(open(f))
    w = shape["wing"]
    tip_y, tip_le = w["leading"][-1]
    tip_te = w["trailing"][-1][1]
    tip_z = w["z"][-1][1]
    side_at = (tip_te if spec.get("side", {}).get("edge") == "trailing" else tip_le, tip_z)
    device = {"kind": spec["kind"]}
    if spec.get("base") == "default":
        # The shape's own default device with a part added (the 737NG's split scimitar: its blended winglet and a
        # ventral blade), the part set out in proportion to that device (`lowerProportional`).
        t = shape["wingtip"]
        device.update({k: t[k] for k in ("leading", "trailing", "front") if k in t})
        lp = spec["lowerProportional"]
        chord = tip_te - tip_le
        height = max(z for x, z in t["leading"]) - tip_z
        top_y = max(t["front"], key=lambda p: p[1])[0]
        depth = lp["depth"] * height
        x0, x1 = tip_le + lp["rootLeading"] * chord, tip_le + lp["rootTrailing"] * chord
        xt = tip_le + lp["tipAft"] * chord
        n = 4
        z = lambda i: round(tip_z - depth * i / n, 3)
        device["lower"] = {
            "leading": [[round(x0 + (xt - lp["tipChord"] * chord - x0) * i / n, 3), z(i)] for i in range(n + 1)],
            "trailing": [[round(x1 + (xt - x1) * i / n, 3), z(i)] for i in range(n + 1)],
            "front": [[round(tip_y + (top_y + lp["tipOutboardOfTop"] - tip_y) * i / n, 3), z(i)] for i in range(n + 1)],
        }
    if spec.get("fitFrom"):
        # Another shape's measured device fitted to this wing (the 757's and 767's blended winglets from the 737NG's,
        # the same Aviation Partners design): its chords scaled to this tip's chord, its height by `heightScale`, its
        # outboard reach so its top meets `topHalfSpan` (the maker's span with it, halved).
        ff = spec["fitFrom"]
        src = json.load(open(ff["shape"]))
        sw, st = src["wing"], src["wingtip"]
        s_y, s_le = sw["leading"][-1]
        s_te, s_z = sw["trailing"][-1][1], sw["z"][-1][1]
        s_top = max(st["front"], key=lambda p: p[1])[0]
        kx = (tip_te - tip_le) / (s_te - s_le)
        ky = (ff["topHalfSpan"] - tip_y) / (s_top - s_y)
        kz = ff["heightScale"]
        sx = lambda pts: [[round(tip_le + (x - s_le) * kx, 3), round(tip_z + (z - s_z) * kz, 3)] for x, z in pts]
        device.update(
            {
                "leading": sx(st["leading"]),
                "trailing": sx(st["trailing"]),
                "front": [[round(tip_y + (y - s_y) * ky, 3), round(tip_z + (z - s_z) * kz, 3)] for y, z in st["front"]],
            }
        )
    for part in ("upper", "lower"):
        p = spec.get(part)
        if not p:
            continue
        out = {"leading": side_m(p["leading"], spec, side_at), "trailing": side_m(p["trailing"], spec, side_at)}
        if spec.get("leadingRootAt") is not None:
            # The plan view's length where the side view's is short (the A320's fence: 1.82 m on sheet 2, its point at
            # the tip's leading edge; the side view's sketch gives 1.21): the root's leading point put `leadingRootAt`
            # metres aft of the tip's leading edge, each leading point drawn out from the trailing edge at its height
            # by the same share, so the trailing edge and the aft end stay as drawn.
            tr = sorted(out["trailing"], key=lambda q: q[1])
            def te_x(z):
                for (xa, za), (xb, zb) in zip(tr, tr[1:]):
                    if za <= z <= zb:
                        return xa + (xb - xa) * ((z - za) / (zb - za) if zb != za else 0)
                return tr[0][0] if z < tr[0][1] else tr[-1][0]
            rx, rz = out["leading"][0]
            stretch = (te_x(rz) - (tip_le + spec["leadingRootAt"])) / (te_x(rz) - rx)
            out["leading"] = [[round(te_x(z) - (te_x(z) - x) * stretch, 3), z] for x, z in out["leading"]]
        if p.get("vertical"):
            zs = [z for x, z in out["leading"] + out["trailing"]]
            out["front"] = [
                [tip_y, round(min(zs) if part == "lower" else tip_z, 3)],
                [tip_y, round(max(zs) if part == "upper" else tip_z, 3)],
            ]
            if part == "lower":
                out["front"] = out["front"][::-1]
        elif p.get("front"):
            out["front"] = front_m(p["front"], (tip_y, tip_z))
        if part == "upper":
            device.update(out)
        else:
            device["lower"] = out
    device["source"] = spec["source"]
    text = open(f).read()
    if spec["as"] == "default":
        raise SystemExit("default: not yet (write the variant, then make it the default by hand)")
    if spec["as"] == "default.lower":
        # A lower part onto the shape's default device (the A380's fence's lower half), its other text untouched.
        lower = device["lower"]
        ind = re.search(r'\n( +)"wing": \{', text).group(1)
        i = text.index(f'\n{ind}"wingtip": {{')
        j = text.index(f"\n{ind}}}", i)
        body = text[i:j]
        body = re.sub(r",\n" + ind * 2 + r'"lower": \{.*?\n' + ind * 2 + r"\}(?=\n|$)", "", body, flags=re.S)
        block = json.dumps({"lower": lower}, indent=len(ind))
        block = re.sub(r"\[\s+(-?[0-9.e-]+),\s+(-?[0-9.e-]+)\s+\]", r"[\1, \2]", block)
        block = "\n".join(ind + l for l in block.split("\n")[1:-1])
        text = text[:i] + body + ",\n" + block + text[j:]
        json.loads(text)
        open(f, "w").write(text)
        print(f, "wingtip.lower:", spec["kind"])
        continue
    name = spec["as"]
    data = json.loads(text)
    tips = data.get("wingtips", {})
    tips[name] = device
    ind = re.search(r'\n( +)"wing": \{', text).group(1)  # the file's own indent for its top-level keys
    block = json.dumps(tips, indent=len(ind))
    block = re.sub(r"\[\s+(-?[0-9.e-]+),\s+(-?[0-9.e-]+)\s+\]", r"[\1, \2]", block)
    block = "\n".join((ind + l if i else l) for i, l in enumerate(block.split("\n")))
    key = f'\n{ind}"wingtips": {{'
    if key in text:
        i = text.index(key)
        j = text.index(f"\n{ind}}}", i) + len(ind) + 2
        text = text[:i] + f'\n{ind}"wingtips": ' + block + text[j:]
    elif f'\n{ind}"wingtip": {{' in text:
        i = text.index(f'\n{ind}"wingtip": {{')
        j = text.index(f"\n{ind}}}", i) + len(ind) + 2
        text = text[:j] + f',\n{ind}"wingtips": ' + block + text[j:]
    else:
        i = text.index(f'\n{ind}"engines": [')
        text = text[:i] + f'\n{ind}"wingtips": ' + block + "," + text[i:]
    json.loads(text)
    open(f, "w").write(text)
    print(
        f, f"wingtips.{name}:", spec["kind"], "upper" if spec.get("upper") else "", "lower" if spec.get("lower") else ""
    )
