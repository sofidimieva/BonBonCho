import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from html import unescape
from pathlib import Path
from typing import List

import feedparser
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont

W, H = 800, 480
TOTAL_PAGES = 12  # 1 front page + 5 Economist + 5 Capital + 1 trivia

ECONOMIST_FEEDS = [
    "https://www.economist.com/finance-and-economics/rss.xml",
    "https://www.economist.com/business/rss.xml",
    "https://www.economist.com/leaders/rss.xml",
    "https://www.economist.com/latest/rss.xml",
]

CAPITAL_FEEDS = [
    "https://www.capital.bg/rss/",
    "https://www.capital.bg/rss/?rubrid=2249",
]

AD_KEYWORDS = [
    "съдържание",
    "спонсорирано",
    "реклама",
    "промо",
    "партньорски",
    "advertorial",
    "sponsored",
]

BG_MONTHS = {
    1: "януари",
    2: "февруари",
    3: "март",
    4: "април",
    5: "май",
    6: "юни",
    7: "юли",
    8: "август",
    9: "септември",
    10: "октомври",
    11: "ноември",
    12: "декември",
}

FONT_CANDIDATES_REG = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]

FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "C:\\Windows\\Fonts\\arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]

FONT_CANDIDATES_SERIF = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "C:\\Windows\\Fonts\\timesbd.ttf",
]


def pick_font(candidates: List[str], size: int) -> ImageFont.FreeTypeFont:
    for p in candidates:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def clean_html(text: str) -> str:
    text = unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_ad_or_pr(title: str, link: str) -> bool:
    hay = f"{title} {link}".lower()
    if re.search(r"\bpr\b", hay):
        return True
    return any(kw in hay for kw in AD_KEYWORDS)


def fetch_rss_candidates(urls: List[str], max_items: int) -> List[dict]:
    seen = set()
    items = []
    for url in urls:
        try:
            feed = feedparser.parse(url)
        except Exception as exc:
            print(f"Warning: failed to fetch {url}: {exc}")
            continue
        for entry in getattr(feed, "entries", []):
            title = clean_html(entry.get("title", ""))
            link = (entry.get("link") or "").strip()
            summary = clean_html(entry.get("summary", "") or entry.get("description", ""))[:400]
            if not title or is_ad_or_pr(title, link):
                continue
            key = (link or title).lower()
            if key in seen:
                continue
            seen.add(key)
            items.append({"title": title, "link": link, "summary": summary})
            if len(items) >= max_items:
                return items
    return items


def build_schema() -> dict:
    story_schema = {
        "type": "OBJECT",
        "properties": {
            "source": {"type": "STRING", "enum": ["economist", "capital"]},
            "short_headline": {"type": "STRING"},
            "summary": {"type": "STRING"},
        },
        "required": ["source", "short_headline", "summary"],
    }
    return {
        "type": "OBJECT",
        "properties": {
            "economist_stories": {"type": "ARRAY", "items": story_schema},
            "capital_stories": {"type": "ARRAY", "items": story_schema},
            "trivia": {
                "type": "OBJECT",
                "properties": {
                    "question": {"type": "STRING"},
                    "story": {"type": "STRING"},
                },
                "required": ["question", "story"],
            },
        },
        "required": ["economist_stories", "capital_stories", "trivia"],
    }


def curate_with_gemini(econ_candidates: List[dict], cap_candidates: List[dict]) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is not set.")

    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    client = genai.Client(api_key=api_key)

    prompt = f"""
You are the editor of "The Bonboncho Times", a daily 800x480 e-paper edition.
Curate, deduplicate, filter, and summarize today's news from the RSS candidates below.

Rules:
1. Cross-source deduplication: If The Economist and Capital cover the exact same news event, keep it only ONCE (preferring The Economist for global stories and Capital for Bulgarian stories) and replace any duplicate with the next best unique candidate.
2. Strict Capital filter: Select EXACTLY 5 stories from Capital that are specifically about Bulgaria (Bulgarian economy, infrastructure, tech, finance, policy, or uplifting local stories). Exclude foreign news reprinted by Capital and exclude all native ads, PR, or sponsored posts. Keep short_headline, summary, and bullets in Bulgarian (Cyrillic).
3. Economist selection: Select EXACTLY 5 stories from The Economist prioritizing infrastructure, technology, finance, geography, major global trends, or uplifting/positive ("nice to hear") stories. Keep short_headline, summary, and bullets in English.
4. Formatting constraints per story:
   - short_headline: max 65 characters
   - summary: a single cohesive 4-6 sentence paragraph explaining the topic, key findings, and main takeaway (no bullet points).
5. Trivia: Generate 1 random interesting Geography or History fact with:
   - question: engaging opening question
   - story: 3-4 sentence answer/story

Economist candidates:
{json.dumps(econ_candidates, ensure_ascii=False)}

Capital candidates:
{json.dumps(cap_candidates, ensure_ascii=False)}
"""

    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=build_schema(),
            temperature=0.4,
        ),
    )
    if not response.text:
        raise RuntimeError("Empty response from Gemini.")
    return json.loads(response.text)


def validate_brief(data: dict) -> None:
    econ = data.get("economist_stories")
    cap = data.get("capital_stories")
    trivia = data.get("trivia") or {}
    if not isinstance(econ, list) or len(econ) != 5:
        raise ValueError(f"Expected exactly 5 economist_stories, got {len(econ) if isinstance(econ, list) else 'invalid'}.")
    if not isinstance(cap, list) or len(cap) != 5:
        raise ValueError(f"Expected exactly 5 capital_stories, got {len(cap) if isinstance(cap, list) else 'invalid'}.")
    if not (trivia.get("question") or "").strip() or not (trivia.get("story") or "").strip():
        raise ValueError("Trivia question or story is missing.")
    for item in econ:
        item["source"] = "economist"
        if not (item.get("summary") or "").strip():
            raise ValueError("Economist story missing summary.")
    for item in cap:
        item["source"] = "capital"
        if not (item.get("summary") or "").strip():
            raise ValueError("Capital story missing summary.")


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    words = (text or "").split()
    if not words:
        return []
    lines = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def draw_swirl(draw: ImageDraw.ImageDraw, cx: int, cy: int, flip_x: int = 1) -> None:
    def bezier(p0, p1, p2, p3, steps=40):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            u = 1 - t
            x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
            y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
            pts.append((x, y))
        return pts

    # Main graceful S-curve sweep
    main_curve = bezier(
        (cx + flip_x * 4, cy + 4),
        (cx + flip_x * 38, cy - 22),
        (cx + flip_x * 78, cy + 20),
        (cx + flip_x * 116, cy - 6),
    )
    for i in range(len(main_curve) - 1):
        # Taper line width slightly from thicker middle to fine tip
        w = 3 if 8 <= i <= 26 else (2 if 4 <= i <= 34 else 1)
        draw.line([main_curve[i], main_curve[i + 1]], fill=0, width=w)

    # Secondary upper delicate curl
    top_curl = bezier(
        (cx + flip_x * 18, cy - 4),
        (cx + flip_x * 36, cy - 24),
        (cx + flip_x * 68, cy - 20),
        (cx + flip_x * 78, cy - 6),
    )
    draw.line(top_curl, fill=0, width=1)

    # Tiny terminal teardrop dots
    for dx, dy, r in ((117, -6, 2), (78, -6, 2)):
        px, py = cx + flip_x * dx, cy + dy
        draw.ellipse([px - r, py - r, px + r, py + r], fill=0)
        


def format_bg_date(dt: datetime) -> str:
    return f"{dt.day} {BG_MONTHS[dt.month]} {dt.year}"


def render_front_page(data: dict, edition: int, date_str: str, out_path: Path) -> None:
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    d.fontmode = "1"  # Crisp pixel-aligned text for 1-bit ePaper (no gray blur)

    f_mast = pick_font(FONT_CANDIDATES_SERIF, 38)  # was 36
    f_date = pick_font(FONT_CANDIDATES_BOLD, 17)   # was 16
    f_sub = pick_font(FONT_CANDIDATES_REG, 15)     # was 14
    f_col = pick_font(FONT_CANDIDATES_BOLD, 17)    # was 16
    f_item = pick_font(FONT_CANDIDATES_REG, 18)    # was 16

    title = "The Bonboncho Times"
    tb = d.textbbox((0, 0), title, font=f_mast)
    tw = tb[2] - tb[0]
    tx = (W - tw) // 2
    d.text((tx, 10), title, font=f_mast, fill=0)
    draw_swirl(d, tx - 14, 32, flip_x=-1)
    draw_swirl(d, tx + tw + 14, 32, flip_x=1)

    d.line([(16, 62), (W - 16, 62)], fill=0, width=2)
    d.line([(16, 66), (W - 16, 66)], fill=0, width=1)

    meta = f"{date_str} • ИЗДАНИЕ № {edition}"
    mb = d.textbbox((0, 0), meta, font=f_date)
    d.text(((W - (mb[2] - mb[0])) // 2, 72), meta, font=f_date, fill=0)

    subtitle = "малко новини, кафе и много целувки"
    sb = d.textbbox((0, 0), subtitle, font=f_sub)
    d.text(((W - (sb[2] - sb[0])) // 2, 95), subtitle, font=f_sub, fill=0)

    d.line([(16, 118), (W - 16, 118)], fill=0, width=2)
    d.line([(16, 122), (W - 16, 122)], fill=0, width=1)

    mid_x = W // 2
    d.line([(mid_x, 132), (mid_x, H - 16)], fill=0, width=1)

    def draw_column(col_x: int, heading: str, stories: List[dict], start_num: int) -> None:
        d.text((col_x, 132), heading, font=f_col, fill=0)
        d.line([(col_x, 155), (col_x + 362, 155)], fill=0, width=1)
        y = 164
        line_h = 23
        for i, st in enumerate(stories):
            num = start_num + i
            hl = (st.get("short_headline") or "").strip()[:65]
            lines = wrap_lines(d, f"{num}. {hl}", f_item, 360)[:2]
            for line in lines:
                if y + line_h > H - 10:
                    break
                d.text((col_x, y), line, font=f_item, fill=0)
                y += line_h
            y += 8

    draw_column(18, "БОНБОНЧО ИЗ СВЕТА", data["economist_stories"], 1)
    draw_column(mid_x + 18, "БОНБОНЧО ИЗ БЪЛГАРИЯ", data["capital_stories"], 6)

    bw = img.point(lambda p: 255 if p > 175 else 0, mode="1")
    bw.save(out_path)


def render_story_page(
    story: dict, page_num: int, header_label: str, edition: int, out_path: Path
) -> None:
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    d.fontmode = "1"  # Crisp 1-bit pixel edges for ePaper

    f_meta = pick_font(FONT_CANDIDATES_BOLD, 15)
    f_hl = pick_font(FONT_CANDIDATES_BOLD, 22)   # Smaller, balanced headline
    f_body = pick_font(FONT_CANDIDATES_REG, 20)

    # Top metadata row + thin horizontal rule
    left_meta = f"{header_label} • {page_num}/{TOTAL_PAGES}"
    right_meta = f"ИЗДАНИЕ № {edition}"
    d.text((24, 18), left_meta, font=f_meta, fill=0)
    rb = d.textbbox((0, 0), right_meta, font=f_meta)
    d.text((W - 24 - (rb[2] - rb[0]), 18), right_meta, font=f_meta, fill=0)
    d.line([(24, 44), (W - 24, 44)], fill=0, width=2)

    # Headline
    y = 60
    for line in wrap_lines(d, story.get("short_headline", ""), f_hl, W - 48)[:2]:
        d.text((24, y), line, font=f_hl, fill=0)
        y += 28

    # Subtle divider below headline
    y += 12
    d.line([(24, y), (W - 24, y)], fill=0, width=1)
    y += 22

    # Paragraph with left vertical accent bar
    bar_x = 24
    text_x = 42
    max_text_w = W - text_x - 24
    line_h = 28

    paragraph_lines = wrap_lines(d, story.get("summary", ""), f_body, max_text_w)
    max_lines = max(1, (H - 24 - y) // line_h)
    visible_lines = paragraph_lines[:max_lines]

    if visible_lines:
        bar_bottom = y + (len(visible_lines) - 1) * line_h + 22
        d.line([(bar_x, y + 2), (bar_x, bar_bottom)], fill=0, width=3)

    for line in visible_lines:
        d.text((text_x, y), line, font=f_body, fill=0)
        y += line_h

    bw = img.point(lambda p: 255 if p > 128 else 0, mode="1")
    bw.save(out_path)

def render_trivia_page(trivia: dict, out_path: Path) -> None:
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)

    f_bar = pick_font(FONT_CANDIDATES_BOLD, 18)
    f_q = pick_font(FONT_CANDIDATES_BOLD, 28)
    f_body = pick_font(FONT_CANDIDATES_REG, 22)

    d.rectangle([0, 0, W, 46], fill=0)
    d.text((18, 12), f"ГЕОГРАФИЯ И ИСТОРИЯ • {TOTAL_PAGES}/{TOTAL_PAGES}", font=f_bar, fill=255)

    y = 74
    for line in wrap_lines(d, trivia.get("question", ""), f_q, W - 48)[:4]:
        d.text((24, y), line, font=f_q, fill=0)
        y += 38

    y += 16
    d.line([(24, y), (W - 24, y)], fill=0, width=2)
    y += 24

    for line in wrap_lines(d, trivia.get("story", ""), f_body, W - 48)[:7]:
        if y + 30 > H - 20:
            break
        d.text((24, y), line, font=f_body, fill=0)
        y += 30

    bw = img.point(lambda p: 255 if p > 175 else 0, mode="1")
    bw.save(out_path)


def main() -> None:
    state_path = Path("state.json")
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
    else:
        state = {"edition": 1}
    edition = int(state.get("edition", 1))

    econ_candidates = fetch_rss_candidates(ECONOMIST_FEEDS, max_items=20)
    cap_candidates = fetch_rss_candidates(CAPITAL_FEEDS, max_items=25)
    print(f"Fetched {len(econ_candidates)} Economist and {len(cap_candidates)} Capital candidates.")

    data = curate_with_gemini(econ_candidates, cap_candidates)
    validate_brief(data)

    sofia_now = datetime.now(timezone(timedelta(hours=2)))
    date_str = format_bg_date(sofia_now)

    out_dir = Path("out")
    out_dir.mkdir(parents=True, exist_ok=True)

    render_front_page(data, edition, date_str, out_dir / "page_01.png")

    for idx, story in enumerate(data["economist_stories"]):
        page_num = 2 + idx
        render_story_page(
            story, page_num, "БОНБОНЧО ИЗ СВЕТА", edition, out_dir / f"page_{page_num:02d}.png"
        )

    for idx, story in enumerate(data["capital_stories"]):
        page_num = 7 + idx
        render_story_page(
            story, page_num, "БОНБОНЧО ИЗ БЪЛГАРИЯ", edition, out_dir / f"page_{page_num:02d}.png"
        )

    Path("edition_latest.json").write_text(
        json.dumps({"edition": edition, "date": date_str, **data}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    state["edition"] = edition + 1
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"Successfully generated edition #{edition} (next edition will be #{state['edition']}).")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
