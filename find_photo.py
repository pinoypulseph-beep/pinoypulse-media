#!/usr/bin/env python3
"""Find a free-license photo of a person (or thing) in the news.

First checks the Pinoy Pulse photo library (photos/library/index.json: photos
fetched earlier by build_photo_library.py, with their credits). If the name
isn't there, looks it up on Wikidata, takes its main image (property P18) from
Wikimedia Commons, and keeps it only if the license allows reuse with credit
(public domain, CC0, CC BY, CC BY-SA). Never uses photos from news sites.

  python find_photo.py "Leila de Lima"
  python find_photo.py "Sara Duterte" --out photos
  python find_photo.py --list          (who is in the photo library)

Prints JSON: {"found": true, "file": "photos/leila-de-lima.jpg",
              "credit": "Photo: <author> / Wikimedia Commons, CC BY-SA 4.0", ...}
or {"found": false, "reason": "..."}.
"""

import argparse
import html
import json
import re
import sys
import unicodedata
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


LIBRARY_DIR = HERE / "photos" / "library"
LIBRARY_INDEX = LIBRARY_DIR / "index.json"
# Titles a story may put before a name ("Sen. Robin Padilla", "VP Sara Duterte").
TITLE_RE = re.compile(
    r"^(former|dating|ex|the)?\s*(president|pres|vice president|vp|senate president|senator|sen|"
    r"speaker|rep|representative|cong|congressman|congresswoman|mayor|gov|governor|secretary|sec|"
    r"gen|general|col|atty|dr|cardinal|archbishop|bishop|chief justice|ombudsman|first lady)\b\.?\s+",
    re.I,
)
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def name_tokens(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    text = text.strip()
    while True:
        stripped = TITLE_RE.sub("", text, count=1)
        if stripped == text:
            break
        text = stripped
    return tuple(re.findall(r"[a-z0-9]+", text.lower()))


def load_library():
    try:
        return json.loads(LIBRARY_INDEX.read_text(encoding="utf-8")).get("entries", {})
    except (OSError, ValueError):
        return {}


def library_lookup(name):
    """The library entry for this name or one of its aliases, or None.

    Exact match first (ignoring titles, accents and punctuation). Otherwise a
    unique entry whose name shares at least two words with the query, one set
    containing the other ("Ferdinand Marcos Jr" ~ "Ferdinand R. Marcos Jr").
    A single word such as "Marcos" or "Duterte" never matches: too ambiguous.
    """
    lib = load_library()
    query = name_tokens(name)
    if not query:
        return None
    loose = []
    for key, entry in lib.items():
        names = [entry.get("name", "")] + entry.get("aliases", [])
        token_sets = [name_tokens(n) for n in names if n]
        if query in token_sets:
            return key, entry
        q = set(query) - SUFFIXES
        for toks in token_sets:
            t = set(toks) - SUFFIXES
            if len(q & t) >= 2 and (q <= t or t <= q):
                loose.append((key, entry))
                break
    return loose[0] if len(loose) == 1 else None


def library_result(key, entry):
    path = HERE / entry["file"]
    if not path.exists():
        return None
    return {
        "found": True,
        "file": entry["file"],
        "credit": entry["credit"],
        "license": entry.get("license", ""),
        "author": entry.get("author", ""),
        "source_page": entry.get("source_page", ""),
        "matched": entry.get("matched", entry.get("name", key)),
        "from": "Pinoy Pulse photo library",
    }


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
    def first(claims, prop):
        try:
            return claims[prop][0]["mainsnak"]["datavalue"]["value"]
        except (KeyError, IndexError, TypeError):
            return None

    out = {}
    for qid, ent in r.json().get("entities", {}).items():
        claims = ent.get("claims", {})
        kinds = [(c.get("mainsnak", {}).get("datavalue", {}).get("value") or {}).get("id") for c in claims.get("P31", [])]
        # P18 = main image, P373 = the Commons category with more photos of it, P31 Q5 = a person
        out[qid] = {"p18": first(claims, "P18"), "category": first(claims, "P373"), "human": "Q5" in kinds}
    return out


def category_files(category, width=1600):
    """Image infos of the files in a Commons category (first 50)."""
    r = wm_get(COMMONS, params={
        "action": "query", "generator": "categorymembers", "gcmtitle": f"Category:{category}",
        "gcmtype": "file", "gcmlimit": 50, "prop": "imageinfo",
        "iiprop": "url|size|extmetadata|mime", "iiurlwidth": width, "format": "json",
    }, timeout=30)
    r.raise_for_status()
    out = []
    for page in r.json().get("query", {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [None])[0]
        if info:
            info["title"] = page.get("title", "")
            out.append(info)
    return out


def size_of(info):
    # Commons reports the requested thumbnail size even when the original is
    # smaller (it then serves the original), so the smaller of the two counts.
    w = min(info.get("width") or 10**6, info.get("thumbwidth") or 10**6)
    h = min(info.get("height") or 10**6, info.get("thumbheight") or 10**6)
    return w, h


def license_of(info):
    """(license, author) if the file may be reused with credit, else None."""
    if not info or info.get("mime") not in ("image/jpeg", "image/png"):
        return None
    meta = info.get("extmetadata", {})
    license_name = plain(meta.get("LicenseShortName", {}).get("value", ""))
    if not OK_LICENSE.match(license_name) or re.search(r"\b(nc|nd)\b", license_name, re.I):
        return None
    return license_name, clean_author(plain(meta.get("Artist", {}).get("value", "")))


def credit_line(author, license_name):
    return f"Photo: {author} / Wikimedia Commons, {license_name}" if author else \
        f"Photo: Wikimedia Commons, {license_name}"


def clean_author(author):
    """A short, readable author for the credit line, from Commons' free-text field."""
    a = re.sub(r"\s*\(talk\)\s*", " ", author or "").strip()
    a = re.sub(r"^No machine-readable author provided\.\s*(.+?)\s+assumed\b.*$", r"\1", a, flags=re.I)
    a = re.sub(r"^The original uploader was\s+", "", a, flags=re.I)
    a = re.sub(r"^(copyright|\(c\)|©)\s*(by\s+)?", "", a, flags=re.I)
    a = re.sub(r"\s*\.?\s*(cropped|derivative work|retouched)\b.*$", "", a, flags=re.I)
    a = re.sub(r"\s+as per\s+.*$", "", a, flags=re.I)
    a = a.strip(" .,;:")
    # Free text that isn't a name (a file name, a sentence about the photo): leave it out.
    if not a or re.search(r"\.(jpe?g|png|tiff?)\b|^the above|^unknown", a, re.I) or len(a) > 80:
        return ""
    return a


GROUP_WORDS = re.compile(r"\b(with|and|meets?|meeting|visit|delegation|courtesy|team|group|family|"
                         r"rally|crowd|ceremony|signing|inauguration|oath)\b", re.I)


FILLER = {"cropped", "crop", "portrait", "official", "photo", "headshot", "senator", "sen", "mayor",
          "president", "vice", "secretary", "sec", "rep", "hon", "the", "of", "in", "at", "file", "jpg", "jpeg",
          "png", "philippines", "ph", "phl", "img", "dsc"}


def best_category_photo(category, name_words, label_words, human):
    """The best large free photo in the entity's Commons category. Only files named
    after the subject itself ("Leila de Lima 2016.jpg", "X official portrait.jpg"),
    never documents, events or group shots that merely mention the name. People:
    upright photos with the surname in the title and at most one other word. Places
    and things: every word of the name in the title and nothing else. At least 600 px."""
    picks = []
    for info in category_files(category):
        lic = license_of(info)
        w, h = size_of(info)
        title = re.sub(r"^file:|\.\w+$", "", info["title"].lower())
        words = name_tokens(title)
        extra = [t for t in words if t not in name_words and t not in FILLER and not t.isdigit() and len(t) > 1]
        if not lic or min(w, h) < 600:
            continue
        if human and (label_words[-1] not in words or len(extra) > 1 or h < 0.9 * w):
            continue  # a wide shot of a person is usually a crowd or an event
        if not human and (not set(label_words) <= set(words) or extra):
            continue
        want_portrait = human
        if GROUP_WORDS.search(title.replace("_", " ")):
            continue
        score = 3 * ((h >= w) == want_portrait)
        score += 2 * bool(re.search(r"portrait|official|headshot", title)) + bool("cropped" in title)
        picks.append((score, min(w, h, 1600), info, lic))
    picks.sort(key=lambda p: (p[0], p[1]), reverse=True)
    return (picks[0][2], picks[0][3]) if picks else (None, None)


def same_name(query, hit):
    """Is this Wikidata hit really the name we searched for (not just a prefix match
    like "Frederick Go" -> "Frederick Goodall")?"""
    q = set(name_tokens(query)) - SUFFIXES
    for text in (hit.get("label", ""), (hit.get("match") or {}).get("text", "")):
        t = set(name_tokens(text)) - SUFFIXES
        if t and len(q & t) >= min(2, len(q)) and (q <= t or t <= q):
            return True
    return False


def commons_info(filename, width=1600):
    r = wm_get(COMMONS, params={
        "action": "query", "titles": f"File:{filename}", "prop": "imageinfo",
        "iiprop": "url|size|extmetadata|mime", "iiurlwidth": width, "format": "json",
    }, timeout=20)
    r.raise_for_status()
    page = next(iter(r.json()["query"]["pages"].values()))
    info = (page.get("imageinfo") or [None])[0]
    if info:
        info["title"] = page.get("title", "")
    return info


def find_photo(name, out_dir="photos", use_library=True):
    if use_library:
        hit = library_lookup(name)
        if hit and (result := library_result(*hit)):
            return result
    try:
        return wikimedia_photo(name, out_dir)
    except requests.RequestException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        why = f"HTTP {code}" if code else e.__class__.__name__
        where = "not in the photo library, and " if use_library else ""
        return {"found": False, "reason": f"{where}Wikimedia refused the lookup ({why})"}


def wikimedia_photo(name, out_dir="photos"):
    hits = candidates(name)
    if not hits:
        return {"found": False, "reason": "no Wikidata entry with that name"}
    hits = [h for h in hits if same_name(name, h)]
    if not hits:
        return {"found": False, "reason": "no Wikidata entry with that exact name"}
    images = entity_images([h["id"] for h in hits])
    for h in hits:  # best name match first
        found = images.get(h["id"]) or {}
        if not (found.get("p18") or found.get("category")):
            continue
        info = commons_info(found["p18"]) if found.get("p18") else None
        lic = license_of(info)
        small = lic and min(size_of(info)) < 500  # would look blurry on a 1080 px card
        if (not lic or small) and found.get("category"):
            label_words = [w for w in name_tokens(h.get("label", "") or name) if len(w) > 2 and w not in SUFFIXES]
            all_words = set(name_tokens(name)) | set(name_tokens(h.get("label", ""))) | set(
                name_tokens((h.get("match") or {}).get("text", "")))
            cat_info, cat_lic = (None, None)
            if label_words:
                cat_info, cat_lic = best_category_photo(found["category"], all_words, label_words, found["human"])
            if cat_info:
                info, lic, small = cat_info, cat_lic, False
        if not lic or (small and min(size_of(info)) < 400):  # 400-499 px: soft but usable
            # The best-matching entry with pictures is the subject itself. Never fall
            # through to a lesser match (e.g. "X presidential campaign, 2022").
            break
        license_name, author = lic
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
            "credit": credit_line(author, license_name),
            "license": license_name,
            "author": author,
            "source_page": info.get("descriptionurl", ""),
            "matched": f"{h.get('label', '')} — {h.get('description', '')}",
            "commons_file": info.get("title", ""),
        }
    return {"found": False, "reason": "no free-license photo big enough on Wikidata/Commons"}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?")
    ap.add_argument("--out", default="photos")
    ap.add_argument("--list", action="store_true", help="list the people and things in the photo library")
    args = ap.parse_args()
    if args.list:
        lib = load_library()
        for entry in sorted(lib.values(), key=lambda e: e["name"].lower()):
            aka = f"  (also: {', '.join(entry['aliases'])})" if entry.get("aliases") else ""
            print(f"{entry['name']}{aka}")
        print(f"\n{len(lib)} in the photo library")
        return
    if not args.name:
        ap.error("give a name, or --list")
    print(json.dumps(find_photo(args.name, args.out), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()


