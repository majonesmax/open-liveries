"""Keep the documents the shapes are measured from, so a link that dies (Boeing's 787 sheet did) doesn't lose them.

They're kept beside the repo, not in it ($OL_SOURCES, else open-liveries-sources next to it): the manufacturers'
documents are theirs, and nothing there can be published with the repo. manifest.json there lists each file with
the URL the shapes cite, where it came from (the URL itself or an Internet Archive capture), its size and SHA-256.

A photo or logo a scheme or mark is measured from (JPEG, PNG or SVG) is kept the same way, under its own extension.

Usage: .venv/bin/python -I tools/sources.py add FILE --url URL [--title T] [--via V] [--name N]   keep a file
       .venv/bin/python -I tools/sources.py fetch [--dry-run]   every PDF the shapes cite and the store lacks: from
                                                                its URL, else the Archive's latest PDF capture
       .venv/bin/python -I tools/sources.py list                what's kept
       .venv/bin/python -I tools/sources.py check               each file still matches its recorded SHA-256
       .venv/bin/python -I tools/sources.py path URL            the kept file for a cited URL"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, request

STORE = Path(os.environ.get("OL_SOURCES", Path(__file__).resolve().parents[2] / "open-liveries-sources"))
MANIFEST = STORE / "manifest.json"


def load() -> list[dict[str, Any]]:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []


def save(entries: list[dict[str, Any]]) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    entries.sort(key=lambda e: e["file"])
    MANIFEST.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def is_pdf(path: Path) -> bool:
    """A whole PDF: its header, and its end-of-file mark near the end (the Internet Archive has served captures cut
    off at 5 MiB, which begin like a PDF and open to no pages)."""
    with path.open("rb") as f:
        if f.read(5) != b"%PDF-":
            return False
        f.seek(max(path.stat().st_size - 2048, 0))
        return b"%%EOF" in f.read()


IMAGES = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png"}


def image_kind(path: Path) -> str:
    """A photo or logo kept as measured from (a press image, a Commons file): its extension, else ''. JPEG and PNG by
    their signatures, SVG by its root element near the start."""
    with path.open("rb") as f:
        head = f.read(4096)
    for magic, ext in IMAGES.items():
        if head.startswith(magic):
            return ext
    return ".svg" if b"<svg" in head else ""


def is_whole(path: Path) -> bool:
    """A document the store takes: a whole PDF or an image."""
    return is_pdf(path) or bool(image_kind(path))


def place(url: str, digest: str, named: str = "", ext: str = ".pdf") -> Path:
    """Where a document goes: its host, then its file name (or the one given; its digest's start added when that name
    is taken)."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.removeprefix("www.") or "local"
    name = named or urllib.parse.unquote(Path(parts.path).name) or "document"
    name = re.sub(r"[^A-Za-z0-9._()-]+", "_", name)
    if not name.lower().endswith(ext):
        name += ext
    target = STORE / host / name
    taken = {e["file"]: e for e in load()}
    rel = str(target.relative_to(STORE))
    if rel in taken and taken[rel]["sha256"] != digest:
        target = target.with_name(f"{target.stem}-{digest[:8]}{target.suffix}")
    return target


def keep(file: Path, url: str, title: str = "", via: str = "", name: str = "") -> dict[str, Any]:
    """Copy a downloaded document into the store and record it; a file already kept (same SHA-256) is left as is."""
    if not is_whole(file):
        raise SystemExit(f"{file} isn't a whole PDF or an image (a 404 page saved under its name, or cut off?)")
    digest = sha256(file)
    entries = load()
    for e in entries:
        if e["sha256"] == digest:
            if url and url not in e["urls"]:
                e["urls"].append(url)
                save(entries)
            print(f"already kept: {e['file']}")
            return e
    target = place(url, digest, name, image_kind(file) or ".pdf")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(file, target)
    entry: dict[str, Any] = {
        "file": str(target.relative_to(STORE)),
        "urls": [url] if url else [],
        "title": title,
        "via": via or url,
        "kept": datetime.date.today().isoformat(),
        "bytes": target.stat().st_size,
        "sha256": digest,
    }
    entries.append(entry)
    save(entries)
    print(f"kept {entry['file']} ({entry['bytes'] / 1e6:.1f} MB)")
    return entry


def cited() -> dict[str, str]:
    """Every PDF URL the shapes cite, with its source's title."""
    out: dict[str, str] = {}
    for p in sorted((ROOT / "shapes").glob("*.json")):
        for s in json.loads(p.read_text()).get("sources", []):
            url = s.get("url", "")
            if urllib.parse.urlsplit(url).path.lower().endswith(".pdf") or "fileName=" in url:
                out.setdefault(url, s.get("title", ""))
    return out


def download(url: str, to: Path) -> bool:
    # A cited Archive page (…/web/STAMP/URL) wraps the file in its viewer: ask for the raw bytes (…/web/STAMPid_/URL).
    url = re.sub(r"(web\.archive\.org/web/\d+)/", r"\1id_/", url)
    try:
        with urllib.request.urlopen(request(url), timeout=120) as r, to.open("wb") as f:
            shutil.copyfileobj(r, f)
        return is_pdf(to)
    except Exception as e:  # any failure: try the Archive
        print(f"  {url}: {e}")
        return False


def archived(url: str) -> str | None:
    """The Internet Archive's latest PDF capture of a URL, as a raw-bytes (id_) link."""
    q = (
        f"https://web.archive.org/cdx/search/cdx?url={urllib.parse.quote(url, safe='')}"
        "&output=json&filter=mimetype:application/pdf&filter=statuscode:200"
    )
    try:
        with urllib.request.urlopen(request(q), timeout=60) as r:
            rows = json.load(r)
    except Exception as e:
        print(f"  archive lookup: {e}")
        return None
    if len(rows) < 2:
        return None
    stamp, original = rows[-1][1], rows[-1][2]
    return f"https://web.archive.org/web/{stamp}id_/{original}"


def fetch(dry: bool) -> None:
    have = {u for e in load() for u in e["urls"]}
    todo = {u: t for u, t in cited().items() if u not in have}
    print(f"{len(todo)} cited documents not kept yet")
    for url, title in todo.items():
        print(f"- {title[:90]}")
        if dry:
            continue
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / "doc.pdf"
            via: str | None = url
            if not download(url, tmp):
                via = archived(url)
                if not via or not download(via, tmp):
                    print("  not found (dead link, no PDF capture): keep it by hand with `add`")
                    continue
                print(f"  from the Archive: {via}")
            keep(tmp, url, title, via or url)
        time.sleep(2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("file", type=Path)
    a.add_argument("--url", default="")
    a.add_argument("--title", default="")
    a.add_argument("--via", default="")
    a.add_argument("--name", default="", help="the file's name in the store, where the URL's is no help")
    f = sub.add_parser("fetch")
    f.add_argument("--dry-run", action="store_true")
    sub.add_parser("list")
    sub.add_parser("check")
    p = sub.add_parser("path")
    p.add_argument("url")
    args = ap.parse_args()
    if args.cmd == "add":
        keep(args.file, args.url, args.title, args.via, args.name)
    elif args.cmd == "fetch":
        fetch(args.dry_run)
    elif args.cmd == "list":
        for e in load():
            print(f"{e['file']}  {e['bytes'] / 1e6:.1f} MB  {e['title'][:70]}")
    elif args.cmd == "check":
        bad = [e["file"] for e in load() if (STORE / e["file"]).exists() and not is_whole(STORE / e["file"])]
        bad += [
            e["file"] for e in load() if not (STORE / e["file"]).exists() or sha256(STORE / e["file"]) != e["sha256"]
        ]
        print("ok" if not bad else "changed or missing:\n" + "\n".join(bad))
        return 1 if bad else 0
    elif args.cmd == "path":
        for e in load():
            if args.url in e["urls"]:
                print(STORE / e["file"])
                return 0
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
