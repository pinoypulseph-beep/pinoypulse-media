#!/usr/bin/env python3
"""Publish Pinoy Pulse posts straight to the Facebook Page with the Page's own access.

The Page id and token come from FB_PAGE_ID / FB_PAGE_TOKEN (the cloud environment's
protected settings) or from config.json on this PC. They are never printed.

  python publish_fb.py check
      Confirms the Page access can upload Reels (starts an upload, publishes nothing).
  python publish_fb.py batch batches/<name>.json [--gap-minutes 60] [--dry-run]
      Releases an APPROVED batch in its order: story 01 now, 02 after one gap,
      03 after two gaps. Each story = Reel + article photo post. Stories whose link
      is already posted or scheduled on the Page are skipped (the next one moves up).
      Link posts are off: Facebook shows them to almost no one. --link-posts turns
      them back on for items with "link_post": true (15 minutes after their slot).
  python publish_fb.py reel media/<batch>/02_reel.mp4 --caption-file <txt> [--at ISO+08:00]
  python publish_fb.py status <video_id>
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import autopost as ap
import pinoy_news as pn

HERE = Path(__file__).resolve().parent


def page_access():
    page_id, token = pn.page_access()
    if not (page_id and token):
        raise SystemExit("No Page access: set FB_PAGE_ID and FB_PAGE_TOKEN (or run setup-token on the PC).")
    return page_id, token


def footer(item):
    lines = [f"📰 Source: {item['source']}"]
    if (item.get("photo") or {}).get("credit"):
        lines.append(f"📷 {item['photo']['credit']}")
    lines.append(f"🔗 {item['link']}")
    return "\n".join(lines) + f"\n\nFollow Pinoy Pulse PH para updated ka araw-araw!\n{ap.ROBOT_CFG['hashtags']}"


def link_post(page_id, token, message, link, when):
    data = {"message": message, "link": link}
    if when:
        data.update(published="false", scheduled_publish_time=str(int(when.timestamp())))
    return ap.graph("POST", f"{page_id}/feed", token, data=data).get("id")


def already_on_page():
    """Links the Page has already posted or scheduled, so a batch approved late (or
    approved twice) never posts a story again. Empty if Facebook can't be read."""
    if not all(pn.page_access()):
        return set()
    try:
        return pn.facebook_posted()
    except Exception as e:  # don't block publishing, but say so
        print(f"(couldn't check the Page for duplicates: {e.__class__.__name__}: {e})", file=sys.stderr)
        return set()


def run_batch(path, gap, dry, with_link_posts=False):
    batch = json.loads(Path(path).read_text(encoding="utf-8"))
    media = HERE / "media" / Path(path).stem
    page_id, token = (None, None) if dry else page_access()
    start = datetime.now(timezone.utc)
    timeline, failures = [], 0
    on_page, released = already_on_page(), 0

    for item in batch["items"]:
        if pn.normalize_url(item["link"]) in on_page:
            timeline.append({"id": item["id"], "title": item.get("title", ""), "link": item["link"],
                             "skipped": "this story is already posted or scheduled on the Page"})
            continue
        i, released = released, released + 1
        slot = start + timedelta(minutes=gap * i)
        when = None if i == 0 else slot  # story 01 goes out right away
        reel_text = f"{item['caption'].strip()}\n\n{footer(item)}"
        article_text = f"{item.get('article', item['caption']).strip()}\n\n{footer(item)}"
        reel, photo = media / f"{item['id']}_reel.mp4", media / f"{item['id']}_photo.jpg"
        ph_time = slot.astimezone(pn.PH_TZ).strftime("%H:%M")
        entry = {"id": item["id"], "title": item.get("title", ""), "slot_ph": ph_time, "link": item["link"]}

        for kind, fn in (
            ("reel", lambda: ap.publish_reel(page_id, token, reel, reel_text, when)),
            ("article_post", lambda: ap.publish_photo(page_id, token, photo, article_text, when)),
        ):
            if dry:
                entry[kind] = f"(dry run) {'now' if not when else ph_time + ' PH'}"
                continue
            try:
                entry[kind] = fn()
            except (ap.FacebookError, OSError) as e:
                failures += 1
                entry[kind] = f"FAILED: {e}"
        if item.get("link_post") and not with_link_posts:
            entry["link_post"] = "skipped (link posts are off: Facebook gives them almost no reach)"
        elif item.get("link_post"):
            lp_when = slot + timedelta(minutes=15)
            if dry:
                entry["link_post"] = f"(dry run) {lp_when.astimezone(pn.PH_TZ):%H:%M} PH"
            else:
                try:
                    entry["link_post"] = link_post(page_id, token, reel_text, item["link"], lp_when)
                except ap.FacebookError as e:
                    failures += 1
                    entry["link_post"] = f"FAILED: {e}"
        timeline.append(entry)

    out = Path(path).with_name(Path(path).stem + "_posted.json")
    if not dry:
        posted = [
            {"link": t["link"], "title": t["title"], "source": "", "fb_post_id": str(t.get("article_post", "")),
             "time": datetime.now(timezone.utc).isoformat()}
            for t in timeline
            if "skipped" not in t
        ]
        out.write_text(json.dumps(posted, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(timeline, ensure_ascii=False, indent=2))
    return 1 if failures else 0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    b = sub.add_parser("batch")
    b.add_argument("batch")
    b.add_argument("--gap-minutes", type=int, default=60)
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--link-posts", action="store_true", help="also post the items' link posts (off by default)")
    r = sub.add_parser("reel")
    r.add_argument("mp4")
    r.add_argument("--caption-file", required=True)
    r.add_argument("--at", help="ISO time with offset, e.g. 2026-12-06T10:00:00+08:00 (omit = now)")
    s = sub.add_parser("status")
    s.add_argument("video_id")
    args = p.parse_args()

    if args.cmd == "batch":
        return run_batch(args.batch, args.gap_minutes, args.dry_run, args.link_posts)
    page_id, token = page_access()
    try:
        if args.cmd == "check":
            start = ap.graph("POST", f"{page_id}/video_reels", token, data={"upload_phase": "start"})
            print(f"OK: the Page access can upload Reels (test upload {start.get('video_id')} was not published).")
        elif args.cmd == "status":
            st = ap.graph("GET", args.video_id, token, data={"fields": "status"}).get("status", {})
            print(json.dumps(st, indent=2))
        else:
            caption = Path(args.caption_file).read_text(encoding="utf-8").strip()
            when = None
            if args.at:
                when = datetime.fromisoformat(args.at)
                if when.tzinfo is None:
                    raise SystemExit("--at needs a timezone offset, e.g. +08:00")
                if when < datetime.now(timezone.utc) + timedelta(minutes=10):
                    raise SystemExit("Facebook needs scheduled Reels at least 10 minutes ahead.")
            vid = ap.publish_reel(page_id, token, Path(args.mp4), caption, when)
            print(json.dumps({"video_id": vid, "result": f"scheduled for {when.isoformat()}" if when else "published"}))
    except ap.FacebookError as e:
        raise SystemExit(f"Facebook refused: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
