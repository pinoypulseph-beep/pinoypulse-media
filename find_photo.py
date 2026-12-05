#!/usr/bin/env python3
"""Find a free-license photo of a person (or thing) in the news.

Looks the name up on Wikidata, takes its main image (property P18) from
Wikimedia Commons, and keeps it only if the license allows reuse with credit
(public domain, CC0, CC BY, CC BY-SA). Never uses photos from news sites.

  python find_photo.py "Leila de Lima"
  python find_photo.py "Sara Duterte" --out photos

Prints JSON: {"found": true, "file": "photos/leila-de-lima.jpg",
              "credit": "Photo: <author> / Wikimedia Commons, CC BY-SA 4.0", ...}
or {"found": false, "reason": "..."}.
"""

import argparse
import html
import json
import re
import sys
from pathlib import Path

import requests

try:
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

HERE = Path(__file__).resolve().parent
# Wikimedia's User-Agent policy requires a tool name and a contact page.
UA = {
    "User-Agent": "PinoyPulseMedia/1.0 (https://github.com/pinoypulseph-beep/pinoypulse-media) "
    f"python-requests/{requests.__version__}"
}


def wm_get(url, **kw):
    """GET from Wikimedia politely: one retry after the wait it asks for on 429."""
    import time

    for attempt in range(2):
        r = requests.get(url, headers=UA, timeout=kw.pop("timeout", 30), **kw)
        if r.status_code != 429 or attempt:
            return r
        time.sleep(min(int(r.headers.get("Retry-After", "10") or 10), 60))
    return r
WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
OK_LICENSE = re.compile(r"^(cc0|public domain|pd\b.*|cc[- ]by(-sa)?([- ]\d(\.\d)?)?(\s.*)?)$", re.I)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "photo"


def plain(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def candidates(name, limit=6):
    r = wm_get(WIKIDATA, params={
        "action": "wbsearchentities", "search": name, "language": "en",
        "type": "item", "limit": limit, "format": "json",
    }, timeout=20)
    r.raise_for_status()
    return r.json().get("search", [])


def entity_images(ids):
    r = wm_get(WIKIDATA, params={
        "action": "wbgetentities", "ids": "|".join(ids), "props": "claims|labels|descriptions",
        "languages": "en", "format": "json",
    }, timeout=20)
    r.raise_for_status()
    out = {}
    for qid, ent in r.json().get("entities", {}).items():
        p18 = ent.get("claims", {}).get("P18", [])
        if p18:
            try:
                out[qid] = p18[0]["mainsnak"]["datavalue"]["value"]
            except (KeyError, TypeError):
                pass
    return out


def commons_info(filename, width=1600):
    r = wm_get(COMMONS, params={
        "action": "query", "titles": f"File:{filename}", "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime", "iiurlwidth": width, "format": "json",
    }, timeout=20)
    r.raise_for_status()
    page = next(iter(r.json()["query"]["pages"].values()))
    return (page.get("imageinfo") or [None])[0]


def find_photo(name, out_dir="photos"):
    try:
        hits = candidates(name)
    except requests.RequestException as e:
        return {"found": False, "reason": f"Wikidata lookup failed: {e.__class__.__name__}"}
    if not hits:
        return {"found": False, "reason": "no Wikidata entry with that name"}
    images = entity_images([h["id"] for h in hits])
    for h in hits:  # best name match first
        filename = images.get(h["id"])
        if not filename:
            continue
        info = commons_info(filename)
        if not info or not info.get("mime", "").startswith("image/"):
            continue
        meta = info.get("extmetadata", {})
        license_name = plain(meta.get("LicenseShortName", {}).get("value", ""))
        if not OK_LICENSE.match(license_name) or re.search(r"\b(nc|nd)\b", license_name, re.I):
            continue
        author = plain(meta.get("Artist", {}).get("value", "")) or "Unknown author"
        author = re.sub(r"\s*\(talk\)\s*", " ", author).strip()
        if len(author) > 60:
            author = author[:58].rstrip() + "…"
        width = info.get("thumbwidth") or info.get("width") or 0
        height = info.get("thumbheight") or info.get("height") or 0
        if min(width, height) < 500:  # too small: would look blurry on a 1080 px card
            continue
        url = info.get("thumburl") or info["url"]
        img = wm_get(url, timeout=60)
        img.raise_for_status()
        out = HERE / out_dir
        out.mkdir(parents=True, exist_ok=True)
        ext = ".png" if "png" in info["mime"] else ".jpg"
        path = out / f"{slug(name)}{ext}"
        path.write_bytes(img.content)
        return {
            "found": True,
            "file": path.relative_to(HERE).as_posix(),
            "credit": f"Photo: {author} / Wikimedia Commons, {license_name}",
            "license": license_name,
            "author": author,
            "source_page": info.get("descriptionurl", ""),
            "matched": f"{h.get('label', '')} — {h.get('description', '')}",
        }
    return {"found": False, "reason": "no free-license main photo on Wikidata/Commons"}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--out", default="photos")
    args = ap.parse_args()
    print(json.dumps(find_photo(args.name, args.out), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()


