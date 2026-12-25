"""Which of this machine's fonts lettering in a photo looks most like (the bench, docs/BENCH.md).

The lettering's letters, as a mask off the photo (`bench.letters_of`), are split into one run of columns per letter;
each letter is compared with the same letter in a candidate font, scaled to the word's height and centred on it, by
how much the two shapes overlap (what a window or the wing hides counts for neither). The candidates are fonts a
drawing can ask for by name (no hidden system faces), upright, every weight. From a photo the scores sit close
together: the best few are shown for the person to choose by eye.

Usage (a check): .venv/bin/python -I tools/fontmatch.py   (lists the candidate faces)"""

import glob
import re
import urllib.parse
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FILES = (
    "/System/Library/Fonts/Supplemental/*.tt[fc]",
    "/System/Library/Fonts/*.tt[fc]",
    "/Library/Fonts/*.[ot]t[fc]",
)
# Open fonts (the SIL Open Font License, Apache for Roboto Slab) from Google's font repository, each with its licence,
# in build/fonts/<family>/ (not part of the dataset): every family in them is a candidate.
OPEN = Path(__file__).resolve().parent.parent / "build" / "fonts"
# Families common on aircraft, or close to what airlines letter in: sans first.
FAMILIES = (
    "Helvetica",
    "Helvetica Neue",
    "Arial",
    "Arial Black",
    "Arial Narrow",
    "Arial Rounded MT Bold",
    "Avenir",
    "Avenir Next",
    "Avenir Next Condensed",
    "Futura",
    "Gill Sans",
    "DIN Alternate",
    "DIN Condensed",
    "Verdana",
    "Tahoma",
    "Trebuchet MS",
    "Optima",
    "Impact",
    "Rockwell",
    "Georgia",
    "Baskerville",
    "Didot",
    "Copperplate",
)
WEIGHTS = {
    "thin": 100,
    "ultralight": 200,
    "extralight": 200,
    "light": 300,
    "regular": 400,
    "book": 400,
    "roman": 400,
    "medium": 500,
    "demibold": 600,
    "semibold": 600,
    "bold": 700,
    "extrabold": 800,
    "heavy": 800,
    "black": 900,
    "ultrabold": 900,
}


def weight_of(family: str, style: str) -> int:
    """A face's CSS weight from its style name ("Bold", "Demi Bold", "Heavy"), or its family's ("Arial Black")."""
    words = re.sub(r"\s+", "", f"{style}").lower()
    for name, w in sorted(WEIGHTS.items(), key=lambda kv: -len(kv[0])):
        if name in words:
            return w
    if "black" in family.lower():
        return 900
    if "bold" in family.lower():
        return 700
    return 400


Face = tuple[str, int, str, str, bool]  # file, index in it, family, style, whether a variable font's named weight


@cache
def faces() -> list[Face]:
    """Each upright face of the families above on this machine, and of every family in the open fonts (a variable
    font's named weights each as one)."""
    out: list[Face] = []
    system = [f for pattern in FILES for f in sorted(glob.glob(pattern))]
    opened = sorted(str(f) for f in OPEN.glob("*/*.[ot]tf")) if OPEN.is_dir() else []
    for f in [*system, *opened]:
        for i in range(64):
            try:
                ft = ImageFont.truetype(f, 40, index=i)
            except OSError:
                break
            got_family, got_style = ft.getname()
            family, style = got_family or "", got_style or ""
            if f in system and family not in FAMILIES:
                if not f.endswith(".ttc"):
                    break
                continue
            try:
                named = [n.decode() if isinstance(n, bytes) else n for n in ft.get_variation_names()]
            except (OSError, AttributeError):
                named = []
            for st, var in [(n, True) for n in named] or [(style, False)]:
                if not re.search(r"italic|oblique", st, re.I):
                    out.append((f, i, family, st, var))
            if not f.endswith(".ttc"):
                break
    return out


def font(face: Face, size: int) -> Any:
    """A face at a size (a variable font set to its named weight)."""
    ft = ImageFont.truetype(face[0], size, index=face[1])
    if face[4]:
        ft.set_variation_by_name(face[3])
    return ft


def css() -> str:
    """@font-face rules for the open fonts, for a page that draws with them (the bench serves them at /font/...)."""
    rules = []
    if not OPEN.is_dir():
        return ""
    for f in sorted(OPEN.glob("*/*.[ot]tf")):
        ft = ImageFont.truetype(str(f), 40)
        got_family, got_style = ft.getname()
        family, style = got_family or "", got_style or ""
        try:
            axes = {(a.get("name") or b"").decode(): a for a in ft.get_variation_axes()}
        except (OSError, AttributeError):
            axes = {}
        w = axes.get("Weight")
        weight = f"{w['minimum']} {w['maximum']}" if w else str(weight_of(family, style))
        rel = urllib.parse.quote(f.relative_to(OPEN).as_posix())
        rules.append(f"@font-face {{ font-family: '{family}'; src: url('/font/{rel}'); font-weight: {weight}; }}")
    return "\n".join(rules)


def columns(m: Any, unknown: Any) -> list[tuple[int, int]]:
    """The letters as runs of columns, read in the word's middle rows (where every letter has a stroke, and a line
    along the top or bottom of the box can't join them), rows mostly hidden (a window row) left out; gaps of a couple
    of pixels bridged."""
    h = m.shape[0]
    rows = [r for r in range(int(h * 0.2), int(h * 0.8) + 1) if r < h and unknown[r].mean() < 0.5]
    if not rows:
        rows = list(range(h))
    on = m[rows].any(axis=0)
    runs, start, end, gap = [], None, 0, 0
    for x, v in enumerate(on):
        if v:
            start = x if start is None else start
            end, gap = x, 0
        elif start is not None:
            gap += 1
            if gap > 2:
                runs.append((start, end + 1))
                start = None
    if start is not None:
        runs.append((start, end + 1))
    return runs


def score(face: Face, text: str, m: Any, unknown: Any) -> float:
    """How alike (0–1) the lettering `m` (a mask, read the right way round, cut to the letters) and `text` in `face`
    look: each letter's overlap with the font's same letter, scaled to the word's height and centred on it; or, if
    the letters can't be told apart, the whole word's, set to the box."""
    h = m.shape[0]
    font_ = font(face, 200)
    letters = [c for c in text if not c.isspace()]
    word = font_.getbbox(text)
    s = h / max(1, word[3] - word[1])
    known = ~unknown
    runs = columns(m, unknown)
    if len(runs) != len(letters):
        img = Image.new("1", (word[2] - word[0], word[3] - word[1]))
        ImageDraw.Draw(img).text((-word[0], -word[1]), text, font=font_, fill=1)
        c = np.asarray(img.resize((m.shape[1], h)), dtype=bool)
        return float((c & m & known).sum() / max(1, ((c | m) & known).sum()))
    total = 0.0
    for ch, (a, b) in zip(letters, runs, strict=True):
        g0 = font_.getbbox(ch)
        glyph = Image.new("1", (g0[2] - g0[0] + 2, word[3] - word[1] + 2))
        ImageDraw.Draw(glyph).text((-g0[0], -word[1]), ch, font=font_, fill=1)
        g = np.asarray(glyph.resize((max(1, round(glyph.width * s)), h)), dtype=bool)
        x0 = round((a + b) / 2 - g.shape[1] / 2)
        canvas = np.zeros_like(m)
        lo, hi = max(0, x0), min(m.shape[1], x0 + g.shape[1])
        if hi > lo:
            canvas[:, lo:hi] = g[:, lo - x0 : hi - x0]
        win = slice(max(0, min(a, lo) - 2), min(m.shape[1], max(b, hi) + 2))
        k = known[:, win]
        both = (canvas[:, win] & m[:, win] & k).sum()
        either = ((canvas[:, win] | m[:, win]) & k).sum()
        total += both / max(1, either)
    return float(total / len(letters))


SMALL_CAPS = {"Copperplate"}


@cache
def capitals_only(face: Face) -> bool:
    """Whether a face has no lower case of its own: its "x" as tall as its "X", or its lower case small capitals
    (Copperplate)."""
    if face[2] in SMALL_CAPS:
        return True
    f = font(face, 100)
    lo, up = f.getbbox("x"), f.getbbox("X")
    return bool((lo[3] - lo[1]) >= 0.95 * (up[3] - up[1]))


def rank(text: str, m: Any, unknown: Any, top: int = 4) -> list[dict[str, Any]]:
    """The faces most like the lettering, best first, one per family (its best weight): family, style, CSS weight,
    score."""
    best: dict[str, dict[str, Any]] = {}
    lower = any(c.islower() for c in text)
    for face in faces():
        if lower and capitals_only(face):
            continue  # lower case can't be in a font that has none (Bebas Neue sets "volaris.com" as VOLARIS.COM)
        try:
            sc = score(face, text, m, unknown)
        except (OSError, ValueError):
            continue
        fam = face[2]
        if fam not in best or sc > best[fam]["score"]:
            best[fam] = {
                "family": fam,
                "style": face[3],
                "weight": weight_of(fam, face[3]),
                "score": round(sc, 3),
                "open": face[0].startswith(str(OPEN)),
            }
    return sorted(best.values(), key=lambda r: -r["score"])[:top]


if __name__ == "__main__":
    for f in faces():
        print(f[2], "·", f[3], "·", weight_of(f[2], f[3]), "· open" if f[0].startswith(str(OPEN)) else "")
