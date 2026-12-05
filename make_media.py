#!/usr/bin/env python3
"""Make Pinoy Pulse PH branded media for news posts.

For every story in a batch file it creates:
  <id>_photo.jpg   1080x1350 news card for a Facebook photo post
  <id>_reel.mp4    1080x1920, ~12 s vertical video for a Facebook Reel

All graphics are drawn from scratch (no outlet photos), so the Page owns them.

Usage:
  python make_media.py batches/2026-12-06.json
  python make_media.py batches/2026-12-06.json --only 01      # one story
  python make_media.py batches/2026-12-06.json --photos-only

Batch file format:
{
  "date_label": "Dec 6, 2026",
  "items": [
    {
      "id": "01",
      "source": "Philstar",
      "card_headline": "Short Taglish headline for the graphic",
      "card_summary": "One or two sentences shown under the headline.",
      "reel_points": ["Key point 1", "Key point 2"]
    }
  ]
}
"""

import argparse
import json
import math
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent


def first_font(*candidates):
    """Segoe UI on Windows; Noto Sans on Linux (GitHub's machines); DejaVu as last resort."""
    for c in candidates:
        if Path(c).exists():
            return str(c)
    raise FileNotFoundError(f"None of these fonts exist: {candidates}")


NOTO = "/usr/share/fonts/truetype/noto"
DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
BLACK = first_font("C:/Windows/Fonts/seguibl.ttf", f"{NOTO}/NotoSans-Black.ttf", f"{NOTO}/NotoSans-ExtraBold.ttf", DEJAVU)
BOLD = first_font("C:/Windows/Fonts/segoeuib.ttf", f"{NOTO}/NotoSans-Bold.ttf", DEJAVU)
SEMI = first_font("C:/Windows/Fonts/seguisb.ttf", f"{NOTO}/NotoSans-SemiBold.ttf", f"{NOTO}/NotoSans-Medium.ttf", DEJAVU)

BRAND = "PINOY PULSE PH"
NAVY_TOP = (8, 22, 44)
NAVY_BOTTOM = (20, 44, 82)
RED = (230, 57, 70)
YELLOW = (255, 201, 60)
WHITE = (255, 255, 255)
SOFT = (201, 214, 234)
MUTED = (150, 172, 205)

FPS = 30


# --------------------------------------------------------------------------- drawing helpers

def font(path, size):
    return ImageFont.truetype(path, size)


def plain(text):
    """Strip emoji and other symbols the fonts can't draw."""
    return re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F]", "", text).strip()


def wrap(text, fnt, max_width):
    words = text.split()
    lines, line = [], ""
    for w in words:
        trial = f"{line} {w}".strip()
        if fnt.getlength(trial) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def line_height(fnt, spacing):
    ascent, descent = fnt.getmetrics()
    return int((ascent + descent) * spacing)


def fit_text(text, font_path, max_width, max_lines, start, smallest, max_height=None, spacing=1.1):
    """Largest font size at which text fits in max_lines lines (and max_height px)."""
    for size in range(start, smallest - 1, -2):
        fnt = font(font_path, size)
        lines = wrap(text, fnt, max_width)
        too_tall = max_height and len(lines) * line_height(fnt, spacing) > max_height
        if len(lines) <= max_lines and not too_tall:
            return fnt, lines
    fnt = font(font_path, smallest)
    return fnt, wrap(text, fnt, max_width)[:max_lines]


def draw_lines(draw, xy, lines, fnt, fill, spacing=1.1):
    x, y = xy
    step = line_height(fnt, spacing)
    for line in lines:
        draw.text((x, y), line, font=fnt, fill=fill)
        y += step
    return y


def gradient(w, h):
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        t = y / (h - 1)
        row = tuple(int(NAVY_TOP[i] + (NAVY_BOTTOM[i] - NAVY_TOP[i]) * t) for i in range(3))
        for x in range(w):
            px[x, y] = row
    # soft red glow in a corner for depth
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((w * 0.45, -h * 0.25, w * 1.4, h * 0.35), fill=RED + (55,))
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    img.paste(glow, (0, 0), glow)
    return img


def pulse_points(x0, x1, y, amp):
    """Heartbeat line: flat, small bump, sharp spike, dip, flat. Repeats."""
    pattern = [
        (0.00, 0), (0.30, 0), (0.36, -0.15), (0.42, 0), (0.48, 0),
        (0.52, -1.0), (0.57, 0.55), (0.61, 0), (0.70, 0), (0.76, -0.22),
        (0.82, 0), (1.00, 0),
    ]
    beat = 360
    pts = []
    start = x0
    while start < x1:
        for fx, fy in pattern:
            px = start + fx * beat
            if px > x1:
                break
            pts.append((px, y + fy * amp))
        start += beat
    return pts


def draw_pulse(img, pts, color, width, progress=1.0, alpha=255, head=False):
    if len(pts) < 2:
        return
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    total_x = pts[-1][0] - pts[0][0]
    cut = pts[0][0] + total_x * progress
    shown = [p for p in pts if p[0] <= cut]
    if len(shown) >= 1 and shown[-1][0] < cut:
        # interpolate the head point
        nxt = next((p for p in pts if p[0] > cut), None)
        if nxt:
            prev = shown[-1]
            t = (cut - prev[0]) / max(nxt[0] - prev[0], 1e-6)
            shown.append((cut, prev[1] + (nxt[1] - prev[1]) * t))
    if len(shown) >= 2:
        d.line(shown, fill=color + (alpha,), width=width, joint="curve")
        if head:
            hx, hy = shown[-1]
            glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(glow).ellipse((hx - 22, hy - 22, hx + 22, hy + 22), fill=color + (200,))
            glow = glow.filter(ImageFilter.GaussianBlur(10))
            layer.alpha_composite(glow)
            d.ellipse((hx - 7, hy - 7, hx + 7, hy + 7), fill=WHITE + (255,))
    img.paste(layer, (0, 0), layer)


def logo(draw, x, y, size=40):
    """Small heartbeat mark + wordmark."""
    fnt = font(BLACK, size)
    mark_w = int(size * 1.5)
    cy = y + size * 0.62
    pts = [
        (x, cy), (x + mark_w * 0.30, cy), (x + mark_w * 0.42, cy - size * 0.55),
        (x + mark_w * 0.56, cy + size * 0.40), (x + mark_w * 0.68, cy), (x + mark_w, cy),
    ]
    draw.line(pts, fill=RED, width=max(4, size // 9), joint="curve")
    draw.text((x + mark_w + 14, y), BRAND, font=fnt, fill=WHITE)


def tag(draw, x, y, text, size=30, fill=RED, color=WHITE):
    fnt = font(BLACK, size)
    w = fnt.getlength(text)
    pad_x, pad_y = int(size * 0.6), int(size * 0.28)
    h = line_height(fnt, 1.0)
    draw.rounded_rectangle((x, y, x + w + pad_x * 2, y + h + pad_y * 2 - 6), radius=10, fill=fill)
    draw.text((x + pad_x, y + pad_y - 4), text, font=fnt, fill=color)


# --------------------------------------------------------------------------- photo card

def make_photo(item, date_label, out_path):
    W, H = 1080, 1350
    M = 80
    img = gradient(W, H)
    d = ImageDraw.Draw(img)

    logo(d, M, 70, 38)
    date_fnt = font(SEMI, 30)
    d.text((W - M - date_fnt.getlength(date_label.upper()), 78), date_label.upper(), font=date_fnt, fill=MUTED)

    tag(d, M, 175, "BALITA")

    head_fnt, head_lines = fit_text(plain(item["card_headline"]), BLACK, W - 2 * M, 6, 96, 60)
    y = draw_lines(d, (M, 265), head_lines, head_fnt, WHITE, 1.08)

    y += 26
    d.rectangle((M, y, M + 120, y + 9), fill=YELLOW)
    y += 46

    room_lines = max(2, min(5, (1080 - y) // 54))
    sum_fnt, sum_lines = fit_text(plain(item["card_summary"]), SEMI, W - 2 * M, room_lines, 42, 32)
    draw_lines(d, (M, y), sum_lines, sum_fnt, SOFT, 1.22)

    draw_pulse(img, pulse_points(0, W, 1180, 60), RED, 5, alpha=170)

    d = ImageDraw.Draw(img)
    foot = font(SEMI, 32)
    d.text((M, 1262), f"Source: {item['source']}", font=foot, fill=MUTED)
    follow = "Follow Pinoy Pulse PH"
    d.text((W - M - foot.getlength(follow), 1262), follow, font=foot, fill=YELLOW)

    img.save(out_path, "JPEG", quality=92)


# --------------------------------------------------------------------------- reel

def ease_out(t):
    return 1 - (1 - min(max(t, 0), 1)) ** 3


def text_layer(W, H, draw_fn):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    return layer


def with_alpha(layer, a):
    if a >= 1:
        return layer
    out = layer.copy()
    alpha = out.getchannel("A").point(lambda v: int(v * a))
    out.putalpha(alpha)
    return out


# Meta's recommended Reels safe zones on a 1080x1920 frame: keep text out of
# the top 14%, the bottom 35% (caption, Page name, audio) and 6% at the sides,
# plus the like/comment/share column on the right.
SAFE_TOP = 270
SAFE_BOTTOM = 1248
SAFE_SIDE = 65
BUTTONS = (920, 860, 1080, 1700)  # x0, y0, x1, y1


def labeled_points(item):
    """reel_points entries are either strings or {"label": ..., "text": ...}."""
    out = []
    for p in (item.get("reel_points") or [item["card_summary"]])[:3]:
        if isinstance(p, dict):
            out.append((p.get("label", ""), plain(p["text"])))
        else:
            out.append(("", plain(p)))
    return out


def safe_zone_check(frames, path):
    """Side-by-side key frames with Facebook's UI zones shaded, to eyeball overlap."""
    W, H = 1080, 1920
    tiles = []
    for frame in frames:
        img = frame.convert("RGBA")
        shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(shade)
        zone = (255, 60, 60, 95)
        d.rectangle((0, 0, W, SAFE_TOP), fill=zone)
        d.rectangle((0, SAFE_BOTTOM, W, H), fill=zone)
        d.rectangle((0, SAFE_TOP, SAFE_SIDE, SAFE_BOTTOM), fill=zone)
        d.rectangle((BUTTONS[0], BUTTONS[1], W, min(BUTTONS[3], SAFE_BOTTOM)), fill=zone)
        for i, cy in enumerate(range(BUTTONS[1] + 80, BUTTONS[3], 190)):
            cx = (BUTTONS[0] + W) // 2
            d.ellipse((cx - 42, cy - 42, cx + 42, cy + 42), outline=(255, 255, 255, 200), width=6)
        lab = font(BOLD, 44)
        d.text((40, 110), "Facebook header", font=lab, fill=(255, 255, 255, 230))
        d.text((40, SAFE_BOTTOM + 120), "Page name, caption, audio", font=lab, fill=(255, 255, 255, 230))
        img.alpha_composite(shade)
        tiles.append(img.convert("RGB").resize((360, 640), Image.LANCZOS))
    sheet = Image.new("RGB", (360 * len(tiles) + 20 * (len(tiles) - 1), 640), (255, 255, 255))
    for i, t in enumerate(tiles):
        sheet.paste(t, (i * 380, 0))
    sheet.save(path)


def make_reel(item, date_label, out_path, check_path=None):
    W, H = 1080, 1920
    M = 80
    TW = BUTTONS[0] - M  # text column ends where the button column starts
    base = gradient(W, H)
    bd = ImageDraw.Draw(base)
    logo(bd, M, SAFE_TOP + 20, 40)
    df = font(SEMI, 30)
    date_text = date_label.upper()
    bd.text((W - SAFE_SIDE - 15 - df.getlength(date_text), SAFE_TOP + 30), date_text, font=df, fill=MUTED)

    content_y = SAFE_TOP + 140
    room = SAFE_BOTTOM - content_y

    # Card 1: the hook. Short enough to read in a glance.
    def s1(d):
        tag(d, M, 0, "BALITA", 36)
        headline = plain(item.get("reel_headline") or item["card_headline"])
        fnt, lines = fit_text(headline, BLACK, TW, 4, 120, 64, max_height=room - 120, spacing=1.06)
        draw_lines(d, (M, 110), lines, fnt, WHITE, 1.06)

    # Card 2: context. Each point gets a small label such as "AYON SA PCG".
    def s2(d):
        pts = labeled_points(item)
        lab_fnt = font(BLACK, 34)
        lab_h = line_height(lab_fnt, 1.0) + 10
        gap = 64
        for size in range(62, 40, -2):
            fnt = font(SEMI, size)
            blocks = [(lab, wrap(text, fnt, TW - 36)) for lab, text in pts]
            height = sum((lab_h if lab else 0) + len(b) * line_height(fnt, 1.16) for lab, b in blocks)
            if height + gap * (len(blocks) - 1) <= room:
                break
        y = 0
        for lab, lines in blocks:
            top = y
            if lab:
                d.text((M + 36, y), lab.upper(), font=lab_fnt, fill=YELLOW)
                y += lab_h
            y = draw_lines(d, (M + 36, y), lines, fnt, WHITE, 1.16)
            d.rectangle((M, top + 8, M + 10, y - 14), fill=YELLOW)
            y += gap

    # Card 3: small source credit, then Follow Pinoy Pulse PH as the closing line.
    def s3(d):
        small, _ = fit_text(f"Source: {item['source']}  ·  link sa caption", SEMI, TW, 1, 34, 24)
        d.text((M, 0), f"Source: {item['source']}  ·  link sa caption", font=small, fill=MUTED)
        mid = font(SEMI, 50)
        d.text((M, 200), "Para updated ka sa balita", font=mid, fill=SOFT)
        d.text((M, 266), "araw-araw,", font=mid, fill=SOFT)
        big, _ = fit_text("Pinoy Pulse PH", BLACK, TW, 1, 110, 70)
        y = 390
        d.text((M, y), "Follow", font=big, fill=WHITE)
        d.text((M, y + line_height(big, 1.02)), "Pinoy Pulse PH", font=big, fill=YELLOW)

    slides = [(text_layer(W, room, s1), 3.0), (text_layer(W, room, s2), 5.5), (text_layer(W, room, s3), 3.0)]
    total = sum(dur for _, dur in slides)
    frames = int(total * FPS)
    pts = pulse_points(0, W, SAFE_BOTTOM + 60, 55)

    # Frames to keep for the safe-zone check: each card once it has settled.
    ends, acc = [], 0.0
    for _, dur in slides:
        acc += dur
        ends.append(acc)
    check_at = {int((e - 0.4) * FPS): i for i, e in enumerate(ends[:-1])}
    check_at[frames - 1] = len(slides) - 1
    captured = {}

    import imageio_ffmpeg

    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-shortest", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        # Facebook Reels spec: closed GOP of 2-5 s, AAC-LC stereo 48 kHz >= 128 kbps
        "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
        "-movflags", "+faststart",
        str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in range(frames):
            t = f / FPS
            frame = base.copy()
            # heartbeat sweeps across once per slide
            elapsed, idx = 0.0, 0
            for idx, (_, dur) in enumerate(slides):
                if t < elapsed + dur:
                    break
                elapsed += dur
            layer, dur = slides[idx]
            local = t - elapsed
            draw_pulse(frame, pts, RED, 6, progress=min(local / dur * 1.15, 1.0), alpha=210, head=True)

            appear = ease_out(local / 0.55)
            fade_out = 1.0 if idx == len(slides) - 1 else min(1.0, (dur - local) / 0.3)
            alpha = min(appear, fade_out)
            offset = int((1 - appear) * 70)
            frame.paste(with_alpha(layer, alpha), (0, content_y + offset), with_alpha(layer, alpha))

            if f in check_at:
                captured[check_at[f]] = frame.copy()
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {out_path.name}")
    if check_path:
        safe_zone_check([captured[i] for i in sorted(captured)], check_path)


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("batch")
    ap.add_argument("--only", help="make media for this item id only")
    ap.add_argument("--photos-only", action="store_true")
    ap.add_argument("--check", action="store_true", help="also save <id>_reel_check.png (safe zones)")
    args = ap.parse_args()

    batch_path = Path(args.batch).resolve()
    batch = json.loads(batch_path.read_text(encoding="utf-8"))
    out_dir = HERE / "media" / batch_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)

    for item in batch["items"]:
        if args.only and item["id"] != args.only:
            continue
        photo = out_dir / f"{item['id']}_photo.jpg"
        make_photo(item, batch["date_label"], photo)
        print(f"made {photo.relative_to(HERE)}")
        if not args.photos_only:
            reel = out_dir / f"{item['id']}_reel.mp4"
            check = out_dir / f"{item['id']}_reel_check.png" if args.check else None
            make_reel(item, batch["date_label"], reel, check)
            print(f"made {reel.relative_to(HERE)}")


if __name__ == "__main__":
    main()
