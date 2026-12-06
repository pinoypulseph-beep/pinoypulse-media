#!/usr/bin/env python3
"""Publish Pinoy Pulse posts straight to the Facebook Page with the Page's own access.

The Page id and token come from FB_PAGE_ID / FB_PAGE_TOKEN (the cloud environment's
protected settings) or from config.json on this PC. They are never printed.

  python publish_fb.py check
      Confirms the Page access can upload Reels (starts an upload, publishes nothing).
  python publish_fb.py batch batches/<name>.json [--gap-minutes 60] [--dry-run]
                                                 [--start ISO+08:00] [--skip 02 ...]
      Releases an APPROVED batch in its order: story 01 now (or at --start), the next
      after one gap, and so on. --skip leaves out stories the owner dropped. Each
      story = Reel + article photo post. Stories whose link
      is already posted or scheduled on the Page are skipped (the next one moves up).
      Link posts are off: Facebook shows them to almost no one. --link-posts turns
      them back on for items with "link_post": true (15 minutes after their slot).
  python publish_fb.py reel media/<batch>/02_reel.mp4 --caption-file <txt> [--at ISO+08:00]
  python publish_fb.py status <video_id>
  python publish_fb.py posts [--hours 48]
      The Page's recent posts with their ids and kind (photo, reel, LINK, ...).
  python publish_fb.py delete <post_id> [<post_id> ...]
      Deletes those posts from the Page. Cannot be undone.
  python publish_fb.py strip-links [--hours 48] [--dry-run]
      Removes the "🔗 <article link>" line from recent captions (posts now name the
      outlet without linking it, because Facebook gives linked posts less reach).
"""

import argparse
import json
import re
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
    """Credit lines. The outlet is named but not linked: Facebook shows posts with
    outside links to fewer people."""
    lines = [f"📰 Source: {item['source']}"]
    if (item.get("photo") or {}).get("credit"):
        lines.append(f"📷 {item['photo']['credit']}")
    return "\n".join(lines) + f"\n\nFollow Pinoy Pulse PH para updated ka araw-araw!\n{ap.ROBOT_CFG['hashtags']}"


def first_line(text):
    lines = (text or "").strip().splitlines()
    return re.sub(r"\s+", " ", lines[0]).strip().lower() if lines else ""


def link_post(page_id, token, message, link, when):
    data = {"message": message, "link": link}
    if when:
        data.update(published="false", scheduled_publish_time=str(int(when.timestamp())))
    return ap.graph("POST", f"{page_id}/feed", token, data=data).get("id")


def already_on_page():
    """What the Page has already posted or scheduled, so a batch approved late (or
    approved twice) never posts a story again: the article links of older posts,
    and the first line (the hook) of every post, since new posts carry no link.
    Empty if Facebook can't be read."""
    page_id, token = pn.page_access()
    if not (page_id and token):
        return set(), set()
    links, lines = set(), set()
    try:
        for edge, field in (("posts", "message"), ("scheduled_posts", "message"), ("videos", "description")):
            for post in ap.graph("GET", f"{page_id}/{edge}", token, data={"fields": field, "limit": 100}).get("data", []):
                text = post.get(field) or ""
                lines.add(first_line(text))
                for link in re.findall(r"https?://\S+", text):
                    links.add(pn.normalize_url(link.rstrip(").,")))
    except Exception as e:  # don't block publishing, but say so
        print(f"(couldn't check the Page for duplicates: {e.__class__.__name__}: {e})", file=sys.stderr)
    lines.discard("")
    return links, lines


def run_batch(path, gap, dry, with_link_posts=False, start=None, skip=()):
    batch = json.loads(Path(path).read_text(encoding="utf-8-sig"))  # -sig: tolerate a Windows BOM
    media = HERE / "media" / Path(path).stem
    page_id, token = (None, None) if dry else page_access()
    first_now = start is None  # without --start, story 01 goes out right away
    start = start or datetime.now(timezone.utc)
    timeline, failures = [], 0
    (on_page_links, on_page_lines), released = already_on_page(), 0

    for item in batch["items"]:
        if item["id"] in skip:
            timeline.append({"id": item["id"], "title": item.get("title", ""), "link": item["link"],
                             "skipped": "dropped by the owner"})
            continue
        hooks = {first_line(item.get("article", "")), first_line(item.get("caption", ""))} - {""}
        if pn.normalize_url(item["link"]) in on_page_links or hooks & on_page_lines:
            timeline.append({"id": item["id"], "title": item.get("title", ""), "link": item["link"],
                             "skipped": "this story is already posted or scheduled on the Page"})
            continue
        i, released = released, released + 1
        slot = start + timedelta(minutes=gap * i)
        when = None if (i == 0 and first_now) else slot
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


KINDS = {"added_photos": "photo", "added_video": "reel/video", "shared_story": "LINK",
         "mobile_status_update": "text", "published_story": "text"}


def list_posts(page_id, token, hours):
    since = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp())
    data = ap.graph("GET", f"{page_id}/posts", token, data={
        "fields": "id,created_time,status_type,message,attachments{media_type,type}", "since": since, "limit": 100,
    }).get("data", [])
    for p in sorted(data, key=lambda p: p["created_time"]):
        when = datetime.strptime(p["created_time"], "%Y-%m-%dT%H:%M:%S%z").astimezone(pn.PH_TZ)
        att = ((p.get("attachments") or {}).get("data") or [{}])[0]
        kind = KINDS.get(p.get("status_type"), p.get("status_type", "?"))
        if att.get("type") == "share" or att.get("media_type") == "link":
            kind = "LINK"
        first = (p.get("message") or "").strip().splitlines()[0][:70] if p.get("message") else ""
        print(f"{when:%m-%d %H:%M} PH  {kind:<10} {p['id']}  {first}")


LINK_LINE = re.compile(r"\n?🔗 ?https?://\S+")


def strip_links(page_id, token, hours, dry, only=None):
    """Remove the "🔗 <article link>" line from the captions of recent posts."""
    since = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp())
    posts = ap.graph("GET", f"{page_id}/posts", token, data={
        "fields": "id,message,status_type,attachments{target{id}}", "since": since, "limit": 100,
    }).get("data", [])
    for p in posts:
        if only and p["id"] != only:
            continue
        old = p.get("message") or ""
        new = LINK_LINE.sub("", old)
        label = f"{p['id']}  {first_line(old)[:60]}"
        if new == old:
            continue
        if dry:
            print(f"would edit {label}")
            continue
        try:
            ap.graph("POST", p["id"], token, data={"message": new})
        except ap.FacebookError as e:
            # A Reel's caption belongs to its video: edit the video's description instead.
            target = (((p.get("attachments") or {}).get("data") or [{}])[0].get("target") or {}).get("id")
            if p.get("status_type") != "added_video" or not target:
                print(f"FAILED {label}: {e}")
                continue
            try:
                ap.graph("POST", target, token, data={"description": new})
            except ap.FacebookError as e2:
                print(f"FAILED {label}: {e2}")
                continue
        print(f"edited {label}")
    # Reels keep their own copy of the caption as the video's description.
    videos = ap.graph("GET", f"{page_id}/videos", token, data={
        "fields": "id,description,created_time", "since": since, "limit": 100,
    }).get("data", [])
    for v in videos:
        if only and not only.endswith(v["id"]):
            continue
        old = v.get("description") or ""
        new = LINK_LINE.sub("", old)
        if new == old:
            continue
        label = f"video {v['id']}  {first_line(old)[:60]}"
        if dry:
            print(f"would edit {label}")
            continue
        try:
            ap.graph("POST", v["id"], token, data={"description": new})
            print(f"edited {label}")
        except ap.FacebookError as e:
            print(f"FAILED {label}: {e}")
    print(f"(checked {len(posts)} posts and {len(videos)} videos)")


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
    b.add_argument("--start", help="schedule the first story at this ISO time with offset, "
                                   "e.g. 2026-12-06T20:30:00+08:00 (omit = first story now)")
    b.add_argument("--skip", nargs="+", default=[], metavar="ID", help="item ids the owner dropped, e.g. 02")
    r = sub.add_parser("reel")
    r.add_argument("mp4")
    r.add_argument("--caption-file", required=True)
    r.add_argument("--at", help="ISO time with offset, e.g. 2026-12-06T10:00:00+08:00 (omit = now)")
    s = sub.add_parser("status")
    s.add_argument("video_id")
    ls = sub.add_parser("posts")
    ls.add_argument("--hours", type=int, default=48)
    dl = sub.add_parser("delete")
    dl.add_argument("post_ids", nargs="+")
    sl = sub.add_parser("strip-links")
    sl.add_argument("--hours", type=int, default=48)
    sl.add_argument("--dry-run", action="store_true")
    sl.add_argument("--only", help="just this post id")
    args = p.parse_args()

    if args.cmd == "batch":
        start = None
        if args.start:
            start = datetime.fromisoformat(args.start)
            if start.tzinfo is None:
                raise SystemExit("--start needs a timezone offset, e.g. +08:00")
            if start < datetime.now(timezone.utc) + timedelta(minutes=10):
                raise SystemExit("--start must be at least 10 minutes ahead (Facebook's minimum for scheduling).")
        return run_batch(args.batch, args.gap_minutes, args.dry_run, args.link_posts, start, set(args.skip))
    page_id, token = page_access()
    try:
        if args.cmd == "check":
            start = ap.graph("POST", f"{page_id}/video_reels", token, data={"upload_phase": "start"})
            print(f"OK: the Page access can upload Reels (test upload {start.get('video_id')} was not published).")
        elif args.cmd == "posts":
            list_posts(page_id, token, args.hours)
        elif args.cmd == "strip-links":
            strip_links(page_id, token, args.hours, args.dry_run, args.only)
        elif args.cmd == "delete":
            for post_id in args.post_ids:
                if not post_id.startswith(f"{page_id}_"):
                    print(f"{post_id}: not a post of this Page, left alone")
                    continue
                ok = ap.graph("DELETE", post_id, token).get("success")
                print(f"{post_id}: {'deleted' if ok else 'not deleted'}")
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
