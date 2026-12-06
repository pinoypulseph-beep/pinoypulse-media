#!/usr/bin/env python3
"""Build the Pinoy Pulse photo library: free-license photos of people and things
that often appear in PH news. Run it on this PC: Wikimedia refuses cloud servers,
so the cloud runs use these saved photos instead.

  python build_photo_library.py                 (fetch the ones not in the library yet)
  python build_photo_library.py --refresh       (fetch them all again)
  python build_photo_library.py --only "Harry Roque"
  python build_photo_library.py --min-side 500  (also try again for photos under 500 px)
  python build_photo_library.py --sheet         (contact sheet to check faces and matches)

Reads photo_library_names.json (add names there). Writes photos/library/<name>.jpg,
photos/library/index.json (credits, used by find_photo.py) and photos/library/CREDITS.md.
Afterwards run  python push_robot.py  to put the library on GitHub for the cloud runs.
"""

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

import find_photo as fp

HERE = Path(__file__).resolve().parent
NAMES = HERE / "photo_library_names.json"
MAX_SIDE = 1800  # enough for a 1080x1920 reel background, small enough for the repo


def shrink(path):
    """Re-save as a JPEG, at most MAX_SIDE px on the long side."""
    img = ImageOps.exif_transpose(Image.open(path))
    if img.mode != "RGB":
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba.split()[-1])
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    out = path.with_suffix(".jpg")
    img.save(out, "JPEG", quality=85, optimize=True, progressive=True)
    if out != path:
        path.unlink()
    return out


def save_index(lib):
    fp.LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "_about": "Free-license photos (Wikimedia Commons) for Pinoy Pulse posts. Always show the credit.",
        "entries": dict(sorted(lib.items())),
    }
    fp.LIBRARY_INDEX.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = ["# Photo credits", "", "Every photo here comes from Wikimedia Commons under the license shown.", "",
            "| Name | File | Author | License | Source |", "|---|---|---|---|---|"]
    for e in sorted(lib.values(), key=lambda e: e["name"].lower()):
        author = e["author"].replace("|", "/")
        rows.append(f"| {e['name']} | {Path(e['file']).name} | {author} | {e['license']} | {e['source_page']} |")
    (fp.LIBRARY_DIR / "CREDITS.md").write_text("\n".join(rows) + "\n", encoding="utf-8")


def fetch(entry):
    query = entry.get("search", entry["name"])
    for attempt in range(2):
        res = fp.find_photo(query, out_dir="photos/library", use_library=False)
        if res["found"] or "429" not in res.get("reason", "") or attempt:
            return res
        print("   (Wikimedia asked to slow down; waiting 60 s)")
        time.sleep(60)
    return res


def build(args):
    entries = json.loads(NAMES.read_text(encoding="utf-8"))["entries"]
    lib = fp.load_library()
    wanted = {fp.slug(e["name"]) for e in entries}
    ok, missing = 0, []
    for entry in entries:
        key = fp.slug(entry["name"])
        if args.only and fp.name_tokens(args.only) != fp.name_tokens(entry["name"]):
            continue
        have = lib.get(key)
        if have and (HERE / have["file"]).exists() and not args.refresh and not args.only:
            have["aliases"] = entry.get("aliases", [])  # pick up alias edits
            if not args.min_side or min(Image.open(HERE / have["file"]).size) >= args.min_side:
                continue
        res = fetch(entry)
        if not res["found"]:
            missing.append(entry["name"])
            print(f"-- {entry['name']}: {res['reason']}")
            continue
        src = HERE / res["file"]
        target = fp.LIBRARY_DIR / f"{key}{src.suffix}"
        if src != target:
            src.replace(target)
        final = shrink(target)
        lib[key] = {
            "name": entry["name"],
            "aliases": entry.get("aliases", []),
            "file": final.relative_to(HERE).as_posix(),
            "credit": res["credit"],
            "license": res["license"],
            "author": res["author"],
            "source_page": res["source_page"],
            "matched": res["matched"],
            "commons_file": res.get("commons_file", ""),
            "fetched": date.today().isoformat(),
        }
        save_index(lib)  # keep progress if it stops halfway
        ok += 1
        w, h = Image.open(final).size
        print(f"OK {entry['name']}  ->  {res['matched']}  [{res['license']}, {w}x{h}, {res.get('commons_file', '')}]")
        time.sleep(1.5)  # be polite to Wikimedia
    for key in [k for k in lib if k not in wanted]:
        print(f"(kept {lib[key]['name']}: in the library but no longer in photo_library_names.json)")
    save_index(lib)
    print(f"\nFetched {ok}. Library now has {len(lib)}. No free photo for {len(missing)}: {', '.join(missing) or '-'}")


def recredit():
    """Read each photo's author and license from Commons again and rewrite the credits."""
    from urllib.parse import unquote

    lib = fp.load_library()
    for key, e in sorted(lib.items()):
        filename = unquote(e["source_page"].split("File:", 1)[-1]).replace("_", " ")
        lic = fp.license_of(fp.commons_info(filename))
        if not lic:
            print(f"!! {e['name']}: Commons no longer shows a free license. Check {e['source_page']}")
            continue
        e["license"], e["author"] = lic
        new = fp.credit_line(e["author"], e["license"])
        if new != e["credit"]:
            print(f"{e['name']}: {new}")
        e["credit"] = new
        time.sleep(0.5)
    save_index(lib)


def sheet(per_page=40):
    """Contact sheets (photos/library-sheet-N.jpg, 40 photos each) to check faces and matches."""
    lib = fp.load_library()
    items = sorted(lib.values(), key=lambda e: e["name"].lower())
    cols, w, h, label = 8, 200, 250, 46
    try:
        font = ImageFont.truetype("segoeui.ttf", 15)
    except OSError:
        font = ImageFont.load_default()
    for page, first in enumerate(range(0, len(items), per_page), 1):
        chunk = items[first:first + per_page]
        rows = (len(chunk) + cols - 1) // cols
        out = Image.new("RGB", (cols * w, rows * (h + label)), "white")
        draw = ImageDraw.Draw(out)
        for i, e in enumerate(chunk):
            x, y = (i % cols) * w, (i // cols) * (h + label)
            img = ImageOps.fit(Image.open(HERE / e["file"]).convert("RGB"), (w - 6, h - 6), centering=(0.5, 0.2))
            out.paste(img, (x + 3, y + 3))
            draw.text((x + 4, y + h), e["name"][:24], fill="black", font=font)
            draw.text((x + 4, y + h + 20), e["license"][:26], fill="gray", font=font)
        path = HERE / "photos" / f"library-sheet-{page}.jpg"
        out.save(path, quality=80)
        print(f"Contact sheet: {path}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--only")
    ap.add_argument("--min-side", type=int, help="also fetch again the photos smaller than this (px)")
    ap.add_argument("--sheet", action="store_true")
    ap.add_argument("--recredit", action="store_true", help="re-read every credit from Commons")
    args = ap.parse_args()
    if args.sheet:
        sheet()
    elif args.recredit:
        recredit()
    else:
        build(args)


if __name__ == "__main__":
    main()
