"""อ่านหน้าที่ AI อ้าง → การ์ดรูปแบบการเขียน (เดือนละครั้งต่อแบรนด์)

  1. pick_urls: เลือก URL ที่ถูกอ้างมากสุดต่อประเภท (ไม่รวมของเรา/อื่น ๆ)
  2. fetch: ดึงผ่าน netguard (กันยิงเข้าเครือข่ายภายใน) · โซเชียลอ่านเนื้อหาเต็มไม่ได้ → ใช้ og:description
     อ่านไม่ได้ = บันทึกว่าอ่านไม่ได้ ไม่เดา
  3. features: วัดโครงหน้า (ความยาว หัวข้อ ลิสต์ ตาราง FAQ ราคา รูป schema) — คำนวณเอง ไม่ใช้ AI
  4. card: AI สรุปลักษณะการเขียนต่อประเภท จากข้อความที่ตัดสั้น
**เก็บเฉพาะลักษณะ ไม่เก็บข้อความต้นฉบับ** (กันลอกงาน) — ข้อความใช้แค่ชั่วคราวตอนสรุป แล้วทิ้ง
ฟังก์ชันส่วนใหญ่ไม่ยิงเน็ต ไม่แตะ DB — fetch/llm รับตัวดึง/ตัวคุยเป็นพารามิเตอร์ เทสต์ได้ตรง ๆ
"""
from __future__ import annotations

import html as _html
import json
import re
import statistics

from . import citation_types as ct

PER_TYPE = 5                  # หน้าต่อประเภท
MIN_PAGES = 2                 # อ่านได้น้อยกว่านี้ = ไม่ทำการ์ดประเภทนั้น (สรุปจากหน้าเดียวพาไปผิดทาง)
REFRESH_DAYS = 28             # ทำการ์ดใหม่เดือนละครั้ง
EXCERPT = 1500                # ตัวอักษรต่อหน้าที่ส่งให้ AI (ชั่วคราว ไม่เก็บ)
MAX_BYTES = 2_000_000
TYPES = (ct.CORPORATE, ct.COMPETITOR, ct.SOCIAL, ct.EDITORIAL, ct.UGC, ct.REFERENCE, ct.INSTITUTIONAL)
WRITE_TYPES = (ct.CORPORATE, ct.COMPETITOR)     # การ์ดที่ Autopilot ใช้ตอนเขียนบทความบนเว็บ
UA = "Mozilla/5.0 (compatible; JerAI-Research/1.0; +https://jerai.net)"


def pick_urls(summary: dict, per_type: int = PER_TYPE) -> dict:
    """{ประเภท: [url ที่ถูกอ้างมากสุด]} — ไม่รวมของเรา/อื่น ๆ · ไม่ซ้ำข้ามประเภท"""
    out, seen = {}, set()
    for t in summary.get("types") or []:
        if t["type"] not in TYPES:
            continue
        urls = []
        for u in t.get("urls") or []:
            url = u["url"] if isinstance(u, dict) else u
            if url and url not in seen and url.startswith(("http://", "https://")):
                seen.add(url)
                urls.append(url)
            if len(urls) >= per_type:
                break
        if urls:
            out[t["type"]] = urls
    return out


# ---- อ่านหน้า ----
def _meta(html: str, name: str) -> str:
    for pat in (rf'<meta[^>]+(?:property|name)=["\']{name}["\'][^>]*content=["\']([^"\']*)',
                rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']{name}["\']'):
        m = re.search(pat, html, re.I)
        if m:
            return _html.unescape(m.group(1)).strip()
    return ""


def _text(html: str) -> str:
    h = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", " ", html)
    m = re.search(r"(?is)<(article|main)\b.*?</\1>", h)
    h = m.group(0) if m and len(m.group(0)) > 600 else h
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr)>", "\n", h)
    t = _html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return "\n".join(x.strip() for x in t.splitlines() if x.strip())


def _length(text: str) -> int:
    """ความยาวแบบ 'คำ' ที่ใช้ได้กับภาษาไทย (ไม่มีเว้นวรรค): คำอังกฤษ + อักษรไทย/4"""
    thai = len(re.findall(r"[\u0E00-\u0E7F]", text))
    latin = len(re.findall(r"[A-Za-z0-9]+", text))
    return latin + round(thai / 4)


_PRICE = re.compile(r"(฿|บาท|THB|\$|USD|ราคา|price)\s*[0-9]|[0-9][0-9,\.]*\s*(฿|บาท|THB|\$)", re.I)


def features(html: str, url: str = "", social: bool = False) -> dict:
    """ลักษณะของหน้า — ตัวเลขกับ flag เท่านั้น ไม่มีข้อความต้นฉบับ"""
    html = html or ""
    desc = _meta(html, "og:description") or _meta(html, "description")
    text = desc if social else _text(html)
    types = sorted(set(re.findall(r'"@type"\s*:\s*"([A-Za-z]+)"', html)))[:8]
    return {
        "words": _length(text),
        "headings": len(re.findall(r"(?i)<h[23]\b", html)) if not social else 0,
        "lists": len(re.findall(r"(?i)<(ul|ol)\b", html)) if not social else len(re.findall(r"(?m)^\s*([-•✅✔️▪️]|\d+[\.\)])", text)),
        "tables": len(re.findall(r"(?i)<table\b", html)) if not social else 0,
        "images": min(len(re.findall(r"(?i)<img\b", html)), 99) if not social else int(bool(_meta(html, "og:image"))),
        "faq": int("FAQPage" in types or bool(re.search(r"(?i)คำถามที่พบบ่อย|\bFAQ\b", text))),
        "price": int(bool(_PRICE.search(text))),
        "hashtags": len(re.findall(r"#[\w\u0E00-\u0E7F]+", text)),
        "emoji": len(re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", text)),
        "schema": types,
        "has_title": int(bool(re.search(r"(?is)<title>\s*\S", html) or _meta(html, "og:title"))),
    }


def excerpt(html: str, social: bool = False) -> str:
    """ข้อความสั้นสำหรับส่ง AI สรุป (ใช้ครั้งเดียว ไม่เก็บ)"""
    title = _meta(html, "og:title") or (re.search(r"(?is)<title>(.*?)</title>", html or "") or [None, ""])[1]
    desc = _meta(html, "og:description") or _meta(html, "description")
    body = desc if social else _text(html)
    heads = [re.sub(r"<[^>]+>", "", h).strip() for h in re.findall(r"(?is)<h[23][^>]*>(.*?)</h[23]>", html or "")][:10]
    out = f"TITLE: {_html.unescape(title or '').strip()[:200]}\n"
    if heads and not social:
        out += "HEADINGS: " + " | ".join(_html.unescape(h)[:80] for h in heads) + "\n"
    return (out + "TEXT: " + body[:EXCERPT]).strip()


def fetch(url: str, get=None) -> dict:
    """ดึงหน้า → {url, status: ok|unreadable, features, excerpt} · get(url) -> (status_code, html) สำหรับเทสต์"""
    social = ct.rule_type(ct.host_of(url)) == ct.SOCIAL
    try:
        if get is None:
            from . import netguard
            with netguard.client(follow_redirects=True, timeout=15, headers={"User-Agent": UA}) as c:
                r = c.get(url)
                code, html = r.status_code, r.text[:MAX_BYTES] if "html" in r.headers.get("content-type", "html") else ""
        else:
            code, html = get(url)
    except Exception:
        return {"url": url, "status": "unreadable", "reason": "fetch"}
    if code >= 400 or not html:
        return {"url": url, "status": "unreadable", "reason": f"http {code}"}
    f = features(html, url, social)
    if f["words"] < (8 if social else 60):               # หน้าล็อกอิน/หน้าว่าง/JS ล้วน = อ่านไม่ได้ ไม่เดา
        return {"url": url, "status": "unreadable", "reason": "empty"}
    return {"url": url, "status": "ok", "social": social, "features": f, "excerpt": excerpt(html, social)}


# ---- สรุปเป็นการ์ด ----
def stats(pages: list) -> dict:
    """ตัวเลขกลางจากหน้าที่อ่านได้ (median + สัดส่วนหน้าที่มี) — ไม่ใช้ AI"""
    ok = [p["features"] for p in pages if p.get("status") == "ok"]
    if not ok:
        return {"pages": 0}
    pct = lambda k: round(100 * sum(1 for f in ok if f.get(k)) / len(ok))
    med = lambda k: int(statistics.median(f.get(k, 0) for f in ok))
    return {"pages": len(ok), "words": med("words"), "headings": med("headings"), "hashtags": med("hashtags"),
            "lists_pct": pct("lists"), "tables_pct": pct("tables"), "faq_pct": pct("faq"),
            "price_pct": pct("price"), "images_pct": pct("images"), "emoji_pct": pct("emoji")}


_PROMPT = """ด้านล่างคือข้อความย่อจาก {n} หน้าที่ AI (ChatGPT/Gemini/Perplexity ฯลฯ) อ้างอิงบ่อย ประเภท "{label}"
ในตลาด: {market}

สรุป "ลักษณะการเขียน" ที่หน้าเหล่านี้มีร่วมกัน เพื่อให้แบรนด์อื่นเขียนแบบเดียวกันได้ (ไม่ใช่ลอกเนื้อหา)
ตอบเป็น JSON อย่างเดียว:
{{"structure": ["ลำดับเนื้อหา 3-6 ขั้น เช่น เปิดด้วยปัญหา → ..."],
  "info": ["ข้อมูลที่ใส่เสมอ 3-6 อย่าง เช่น ชื่อรุ่น ราคา กลุ่มลูกค้า"],
  "tone": "น้ำเสียง 1 ประโยค",
  "opening": "วิธีเปิดเรื่อง 1 ประโยค",
  "tips": ["ข้อแนะนำการเขียน 2-4 ข้อ"]}}
ห้ามยกประโยคจากต้นฉบับ ห้ามใส่ชื่อแบรนด์/บริษัท/เว็บ ห้ามใส่ตัวเลขราคาจริง — เขียนเป็นลักษณะทั่วไปเท่านั้น
ภาษาไทย กระชับ

{pages}"""


def _clean_list(v, n=6) -> list:
    return [str(x).strip()[:160] for x in (v if isinstance(v, list) else []) if str(x).strip()][:n]


def card(type_: str, pages: list, market: str = "", chat=None) -> dict | None:
    """การ์ดรูปแบบของประเภทหนึ่ง: stats (คำนวณเอง) + style (AI สรุป) · หน้าอ่านได้ไม่ถึง MIN_PAGES = None"""
    ok = [p for p in pages if p.get("status") == "ok"]
    if len(ok) < MIN_PAGES:
        return None
    st = stats(ok)
    style = {}
    if chat is None:
        from . import ai_client
        chat = lambda prompt: ai_client._chat([{"role": "user", "content": prompt}], max_tokens=1200)
    try:
        raw = chat(_PROMPT.format(n=len(ok), label=ct.TYPES[type_]["label"], market=market or "-",
                                  pages="\n\n---\n\n".join(p["excerpt"] for p in ok)))
        m = re.search(r"\{.*\}", raw or "", re.S)
        d = json.loads(m.group(0)) if m else {}
        style = {} if not isinstance(d, dict) or not d else {"structure": _clean_list(d.get("structure")), "info": _clean_list(d.get("info")),
                 "tips": _clean_list(d.get("tips"), 4),
                 "tone": str(d.get("tone") or "").strip()[:200], "opening": str(d.get("opening") or "").strip()[:200]}
    except Exception:
        style = {}
    style = scrub(style, [p["url"] for p in ok])
    return {"type": type_, "stats": st, "style": style, "urls": [p["url"] for p in ok]}


def scrub(style: dict, urls: list) -> dict:
    """ตัดบรรทัดที่หลุดชื่อเว็บต้นฉบับออก (กันการ์ดกลายเป็นโฆษณาเว็บคนอื่น)"""
    names = set()
    for u in urls:
        h = ct.host_of(u)
        if h:
            names.add(h.lower())
            names.add(h.split(".")[0].lower())
    names = {n for n in names if len(n) >= 4}
    bad = lambda s: any(n in s.lower() for n in names)
    out = {}
    for k, v in style.items():
        if isinstance(v, list):
            out[k] = [x for x in v if not bad(x)]
        else:
            out[k] = "" if bad(v) else v
    return out


def writing_hint(cards: list) -> str:
    """ข้อความสั้นให้ตัวเขียนบทความ — จากการ์ดประเภทที่เกี่ยวกับบทความบนเว็บ (ภาษาอังกฤษสั้น ๆ + ลักษณะภาษาไทย)"""
    lines = []
    for c in cards or []:
        if c.get("type") not in WRITE_TYPES:
            continue
        st, sy = c.get("stats") or {}, c.get("style") or {}
        parts = [f"typical length ~{st.get('words', 0)} words", f"{st.get('headings', 0)} subheadings"]
        for k, label in (("tables_pct", "a table"), ("lists_pct", "bullet lists"), ("faq_pct", "an FAQ"), ("price_pct", "prices")):
            if st.get(k, 0) >= 50:
                parts.append(f"{st[k]}% include {label}")
        lines.append(f"- Pages AI cites ({c['type']}): " + ", ".join(parts))
        if sy.get("structure"):
            lines.append("  structure: " + " → ".join(sy["structure"]))
        if sy.get("info"):
            lines.append("  always include: " + ", ".join(sy["info"]))
        if sy.get("tone"):
            lines.append("  tone: " + sy["tone"])
    return "\n".join(lines)[:1500]


def build(summary: dict, market: str = "", get=None, chat=None, per_type: int = PER_TYPE) -> list:
    """ทั้งวงจร: เลือก URL → ดึง → การ์ดต่อประเภท · คืนการ์ด + รายการหน้าที่อ่านไม่ได้ (ไม่มีข้อความต้นฉบับ)"""
    cards = []
    for t, urls in pick_urls(summary, per_type).items():
        pages = [fetch(u, get) for u in urls]
        c = card(t, pages, market, chat)
        unread = [{"url": p["url"], "reason": p.get("reason", "")} for p in pages if p.get("status") != "ok"]
        if c:
            c["unreadable"] = unread
            cards.append(c)
        else:
            cards.append({"type": t, "stats": stats(pages), "style": {}, "urls": [p["url"] for p in pages if p.get("status") == "ok"],
                          "unreadable": unread, "skipped": True})
    return cards
