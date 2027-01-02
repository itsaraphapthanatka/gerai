"""ชุดแบรนด์ของลูกค้า (โลโก้ · สีหลัก · สีรอง · ฟอนต์) + การ์ดรูปโพสต์ตามแบรนด์

ดึงอัตโนมัติจากเว็บของลูกค้าเอง (ไม่ดึงจากที่อื่น):
  โลโก้  ← JSON-LD "logo" · <img> ที่ชื่อ/คลาส/alt บอกว่าโลโก้ · apple-touch-icon · ไอคอนเว็บ (ความละเอียดต่ำ = เตือน)
  สี    ← meta theme-color · ตัวแปร CSS ชื่อ primary/brand/accent · สีสด (ไม่ใช่เทา) ที่ใช้บ่อยที่สุดในหน้าและไฟล์ CSS
  ฟอนต์ ← Google Fonts ที่เว็บโหลด · font-family ตัวแรกที่ไม่ใช่ฟอนต์ระบบ
เจ้าของ/แอดมินแก้เองได้ทุกค่า (source = manual) · ค่าที่หาไม่เจอใช้ค่ากลาง
การ์ด 3 แบบ หมุนตามเลขโพสต์: headline (พื้นสีหลัก) · list (พื้นอ่อน + ข้อ ๆ) · photo (รูปจริงจากหน้าที่โพสต์ลิงก์ไป)
ข้อความบนการ์ดมาจากแคปชันที่อนุมัติแล้วเท่านั้น (ไม่แต่งเพิ่ม) · การ์ด 3 แบบนี้ใช้รูปจริงเท่านั้น
แบรนด์ที่มีภาพอนุมัติแล้วในคลังภาพแบรนด์ (app/brand_art.py) ใช้ภาพจากคลังแทนการ์ด 3 แบบนี้
ฟังก์ชันตรวจ/สร้าง HTML ไม่ยิงเน็ต (ส่ง fetch เข้ามาได้) — เทสต์ได้ตรง ๆ"""
from __future__ import annotations

import base64
import colorsys
import html as _html
import json
import re
from collections import Counter
from urllib.parse import urljoin, urlparse, unquote_plus

DEFAULT = {"logo": "", "primary": "#0f172a", "accent": "#f97316", "font": "", "source": "default"}
TEMPLATES = {"headline": "พาดหัวบนสีแบรนด์", "list": "หัวข้อ + ข้อ ๆ", "photo": "รูปจริงจากเว็บ"}
FONTS = ["", "Sarabun", "Prompt", "Kanit", "Noto Sans Thai", "IBM Plex Sans Thai", "Mitr", "Bai Jamjuree", "Chakra Petch",
         "Anuphan", "Noto Serif Thai", "Taviraj", "Inter", "Poppins", "Montserrat", "Roboto"]
_SYSTEM_FONTS = {"sans-serif", "serif", "monospace", "system-ui", "-apple-system", "blinkmacsystemfont", "segoe ui", "arial",
                 "helvetica", "helvetica neue", "tahoma", "verdana", "times new roman", "georgia", "inherit", "initial",
                 "ui-sans-serif", "ui-serif", "apple color emoji", "segoe ui emoji", "noto color emoji", "var", "cursive",
                 "fontawesome", "font awesome 5 free", "font awesome 6 free", "dashicons", "icomoon", "eicons", "swiper-icons"}
FETCH_TEXT = None    # เทสต์แทนได้: fetch(url) -> str
FETCH_BYTES = None   # เทสต์แทนได้: fetch(url) -> bytes | None
HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


# ---------- สี ----------
def norm_hex(c: str) -> str:
    c = (c or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", c):
        c = "#" + "".join(ch * 2 for ch in c[1:])
    return c if re.fullmatch(r"#[0-9a-f]{6}", c) else ""


def _rgb(c: str) -> tuple[float, float, float]:
    c = norm_hex(c) or "#000000"
    return tuple(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _vivid(c: str) -> bool:
    """สีแบรนด์ = มีสีสัน ไม่ใช่ขาว/ดำ/เทา"""
    h, l, s = colorsys.rgb_to_hls(*_rgb(c))
    return s >= 0.25 and 0.12 <= l <= 0.85


def luminance(c: str) -> float:
    def ch(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in _rgb(c))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def text_on(c: str) -> str:
    """สีตัวอักษรที่อ่านออกบนพื้นสีนี้"""
    return "#111111" if luminance(c) > 0.42 else "#ffffff"


def _far(a: str, b: str) -> bool:
    return sum(abs(x - y) for x, y in zip(_rgb(a), _rgb(b))) > 0.45


def _tint(c: str, amount: float = 0.92) -> str:
    """สีจาง ๆ ของสีแบรนด์ สำหรับพื้นการ์ดแบบอ่อน"""
    r, g, b = _rgb(c)
    mix = lambda v: int(round((v + (1 - v) * amount) * 255))
    return "#%02x%02x%02x" % (mix(r), mix(g), mix(b))


# ---------- ตรวจจากหน้าเว็บ ----------
def _attr(tag: str, name: str) -> str:
    m = re.search(rf'\b{name}\s*=\s*["\']([^"\']*)', tag, re.I)
    return _html.unescape(m.group(1)).strip() if m else ""


def find_logo(html: str, base: str) -> tuple[str, str]:
    """(url, ที่มา) · ไม่เจอ = ("", "")"""
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                lg = d.get("logo")
                if isinstance(lg, dict):
                    lg = lg.get("url") or lg.get("contentUrl")
                if isinstance(lg, str) and lg.strip():
                    return urljoin(base, lg.strip()), "jsonld"
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
            elif isinstance(d, list):
                stack.extend(d)
    for m in re.finditer(r"<img\b[^>]*>", html, re.I):
        tag = m.group(0)
        src = _attr(tag, "src") or _attr(tag, "data-src")
        hint = " ".join((_attr(tag, "class"), _attr(tag, "id"), _attr(tag, "alt"), src)).lower()
        if src and not src.startswith("data:") and re.search(r"logo|โลโก้", hint):
            return urljoin(base, src), "img"
    for rel in ("apple-touch-icon", "apple-touch-icon-precomposed"):
        for m in re.finditer(r"<link\b[^>]*>", html, re.I):
            tag = m.group(0)
            if _attr(tag, "rel").lower() == rel and _attr(tag, "href"):
                return urljoin(base, _attr(tag, "href")), "touch-icon"
    best, size = "", -1
    for m in re.finditer(r"<link\b[^>]*>", html, re.I):
        tag = m.group(0)
        if "icon" in _attr(tag, "rel").lower() and _attr(tag, "href"):
            s = re.findall(r"\d+", _attr(tag, "sizes") or "0")
            n = int(s[0]) if s else 0
            if n > size:
                best, size = urljoin(base, _attr(tag, "href")), n
    return (best, "favicon") if best else ("", "")


def find_colors(html: str, css: str = "") -> list[str]:
    """สีแบรนด์เรียงตามความน่าจะเป็น (สีสด เท่านั้น)"""
    out: list[str] = []

    def add(c):
        c = norm_hex(c)
        if c and _vivid(c) and all(_far(c, x) for x in out):
            out.append(c)

    for m in re.finditer(r"<meta\b[^>]*>", html, re.I):
        tag = m.group(0)
        if _attr(tag, "name").lower() in ("theme-color", "msapplication-tilecolor"):
            add(_attr(tag, "content"))
    styles = css + "\n" + "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I))
    for m in re.finditer(r"--[\w-]*(?:primary|brand|accent|main|theme|secondary)[\w-]*\s*:\s*(#[0-9a-fA-F]{3,6})\b", styles, re.I):
        add(m.group(1))
    inline = " ".join(re.findall(r'style\s*=\s*["\']([^"\']+)', html, re.I))
    counts = Counter(norm_hex(c) for c in HEX.findall(styles + " " + inline))
    for c, _n in counts.most_common(40):
        add(c)
    return out[:4]


def find_font(html: str, css: str = "") -> str:
    for m in re.finditer(r"fonts\.googleapis\.com/css2?\?([^\"'\s>]+)", html, re.I):
        fam = re.search(r"family=([^:&]+)", _html.unescape(m.group(1)))
        if fam:
            return unquote_plus(fam.group(1)).strip()[:60]
    styles = css + "\n" + "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I))
    for m in re.finditer(r"font-family\s*:\s*([^;}{]+)", styles, re.I):
        for name in m.group(1).split(","):
            n = name.strip().strip("'\"").strip()
            if n and not n.startswith("var(") and n.lower() not in _SYSTEM_FONTS and len(n) < 50:
                return n
    return ""


def _stylesheets(html: str, base: str, limit: int = 2) -> list[str]:
    host = urlparse(base).hostname or ""
    out = []
    for m in re.finditer(r"<link\b[^>]*>", html, re.I):
        tag = m.group(0)
        if "stylesheet" in _attr(tag, "rel").lower() and _attr(tag, "href"):
            u = urljoin(base, _attr(tag, "href"))
            if (urlparse(u).hostname or "") == host:            # เฉพาะไฟล์ CSS ของเว็บลูกค้าเอง
                out.append(u)
    return out[:limit]


def detect(site_url: str, fetch=None) -> dict:
    """ตรวจชุดแบรนด์จากหน้าแรกของเว็บลูกค้า · fetch(url) -> str · logo_from บอกว่าโลโก้มาจากไหน · photo = รูปหน้าแรก (ใช้ในตัวอย่าง)"""
    fetch = fetch or FETCH_TEXT
    if fetch is None:
        from .image_finder import _fetch_text as fetch
    html = fetch(site_url) or ""
    if not html:
        return {**DEFAULT, "source": "default"}
    css = "\n".join((fetch(u) or "")[:400_000] for u in _stylesheets(html, site_url))
    logo, where = find_logo(html, site_url)
    colors = find_colors(html, css)
    font = find_font(html, css)
    photo = _og_image(html, site_url)
    return {"logo": logo, "photo": photo, "primary": colors[0] if colors else DEFAULT["primary"],
            "accent": colors[1] if len(colors) > 1 else DEFAULT["accent"], "font": font,
            "palette": colors, "source": "auto", "logo_from": where}


# ---------- เก็บ/อ่าน ----------
def get(brand) -> dict:
    raw = brand["brand_kit"] if "brand_kit" in brand.keys() else None
    try:
        kit = json.loads(raw) if raw else {}
    except Exception:
        kit = {}
    out = {**DEFAULT, **{k: v for k, v in kit.items() if v not in (None,)}}
    out["primary"] = norm_hex(out["primary"]) or DEFAULT["primary"]
    out["accent"] = norm_hex(out["accent"]) or DEFAULT["accent"]
    out["font"] = safe_font(out.get("font"))
    out["logo"] = out["logo"] if safe_src(out.get("logo")) else ""
    out["logo_dark"] = out.get("logo_dark") if safe_src(out.get("logo_dark")) else ""
    return out


def safe_font(f) -> str:
    """ชื่อฟอนต์ไปอยู่ใน CSS และลิงก์ Google Fonts — รับเฉพาะตัวอักษร ตัวเลข ช่องว่าง ขีด"""
    f = (f or "").strip()[:60]
    return f if re.fullmatch(r"[A-Za-z0-9 \-]*", f) else ""


def safe_src(u) -> str | None:
    """URL รูปที่ใส่ใน src / url() ได้: http(s) หรือ data:image · ไม่มีอักขระที่หลุดออกจาก attribute/CSS"""
    u = (u or "").strip()
    if not u or not re.match(r"(https?://|data:image/)", u) or re.search(r"[\s'\"()<>\\]", u):
        return None
    return u


def ensure(brand, fetch=None) -> dict:
    """ยังไม่เคยมีชุดแบรนด์ → ดึงจากเว็บครั้งแรกแล้วเก็บไว้ (เจ้าของแก้ทีหลังได้) · คืนชุดที่ใช้ได้"""
    from . import db
    if brand["brand_kit"] if "brand_kit" in brand.keys() else None:
        return get(brand)
    if not (brand["domain"] or "").strip():
        return get(brand)
    from .geo_content import _site_url
    kit = detect(_site_url(brand), fetch)
    store = {k: kit.get(k) for k in ("logo", "photo", "primary", "accent", "font", "source", "palette", "logo_from")}
    db.set_brand_kit(brand["id"], json.dumps(store, ensure_ascii=False))
    return {**DEFAULT, **store}


def clean(form: dict) -> dict:
    """ค่าที่เจ้าของแก้ → ตรวจก่อนเก็บ"""
    logo = (form.get("logo") or "").strip()[:500]
    if logo and not re.match(r"https?://", logo):
        logo = ""
    font = safe_font(form.get("font"))
    if logo and not safe_src(logo):
        logo = ""
    dark = (form.get("logo_dark") or "").strip()[:500]
    dark = dark if re.match(r"https?://", dark) and safe_src(dark) else ""
    return {"logo": logo, "logo_dark": dark, "primary": norm_hex(form.get("primary")) or DEFAULT["primary"],
            "accent": norm_hex(form.get("accent")) or DEFAULT["accent"], "font": font, "source": "manual"}


# ---------- ข้อความบนการ์ด (จากแคปชันที่อนุมัติ ไม่แต่งเพิ่ม) ----------
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]+")
_BULLET = re.compile(r"^\s*(?:[-•*·]|\d+[.)]|[\u2600-\u27BF\U0001F300-\U0001FAFF]\uFE0F?)\s*")


def _plain(s: str) -> str:
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"(?:^|\s)#[^\s#]+", "", s)
    return re.sub(r"\s+", " ", _EMOJI.sub("", s)).strip(" -·:")


def card_text(caption: str, question: str = "") -> dict:
    lines = [ln for ln in (caption or "").splitlines() if ln.strip()]
    title, bullets = "", []
    for ln in lines:
        t = _plain(ln)
        if not t:
            continue
        if not title:
            title = t
        elif _BULLET.match(ln) and len(bullets) < 3:
            bullets.append(_plain(_BULLET.sub("", ln)))
    title = title or _plain(question)
    if len(title) > 90:
        title = title[:88].rsplit(" ", 1)[0] + "…"
    return {"title": title, "bullets": [b[:70] for b in bullets if b]}


def pick_template(post_id: int, has_photo: bool) -> str:
    names = ["headline", "list", "photo"] if has_photo else ["headline", "list"]
    return names[(post_id or 0) % len(names)]


# ---------- HTML การ์ด 1080×1080 ----------
def _font_css(font: str) -> tuple[str, str]:
    stack = "'Sarabun','IBM Plex Sans Thai','Noto Sans Thai',sans-serif"
    if not font:
        return "", stack
    link = ("<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family="
            + font.replace(" ", "+") + ":wght@400;600;700;800&display=swap'>")
    return link, f"'{font}'," + stack


def card_html(kit: dict, brand_name: str, domain: str, text: dict, template: str,
              logo_data: str | None = None, photo_data: str | None = None) -> str:
    """logo_data / photo_data = data: URL (ฝังในไฟล์ ไม่ให้เครื่องเรนเดอร์ไปดึงเว็บลูกค้าเอง)"""
    e = _html.escape
    p, a = norm_hex(kit["primary"]) or DEFAULT["primary"], norm_hex(kit["accent"]) or DEFAULT["accent"]
    logo_data, photo_data = safe_src(logo_data), safe_src(photo_data)
    link, stack = _font_css(safe_font(kit.get("font")))
    title = text.get("title") or brand_name
    size = 74 if len(title) < 40 else 60 if len(title) < 70 else 50
    logo = (f"<img class='logo' src='{logo_data}'>" if logo_data else f"<div class='wm'>{e(brand_name)}</div>")
    host = e((domain or "").replace("https://", "").replace("http://", "").strip("/"))
    if template == "photo" and photo_data:
        # รูปอยู่ส่วนบน ข้อความอยู่แถบสีแบรนด์ด้านล่าง — ไม่ทับรูป (รูปหน้าเว็บมักมีตัวอักษรอยู่แล้ว)
        bg, fg = p, text_on(p)
        size = min(size, 56)
        body = (f"<div class='ph' style=\"background-image:url('{photo_data}')\"></div>"
                f"<div class='top'><div class='chip'>{logo}</div></div>"
                f"<div class='band'><div class='bar'></div><h1>{e(title)}</h1><div class='host'>{host}</div></div>")
    elif template == "list":
        bg, fg = _tint(p), "#111111"
        items = "".join(f"<li>{e(b)}</li>" for b in text.get("bullets") or [])
        body = (f"<div class='top'>{logo}</div><div class='mid'><div class='bar'></div><h1>{e(title)}</h1><ul>{items}</ul></div>"
                f"<div class='foot'><span>{host}</span><span class='dot'></span></div>")
    else:
        template = "headline"
        bg, fg = p, text_on(p)
        body = (f"<div class='top'><div class='chip'>{logo}</div></div><div class='mid'><div class='bar'></div><h1>{e(title)}</h1></div>"
                f"<div class='foot'><span>{host}</span><span class='dot'></span></div>")
    return f"""<!doctype html><html><head><meta charset="utf-8">{link}<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:1080px;height:1080px;overflow:hidden;position:relative;font-family:{stack};background:{bg};color:{fg};
  display:flex;flex-direction:column;padding:80px}}
.top{{display:flex;align-items:center;min-height:110px;position:relative;z-index:2}}
.chip{{background:#fff;border-radius:22px;padding:16px 24px;display:inline-flex;align-items:center}}
.logo{{max-height:84px;max-width:420px;object-fit:contain;display:block}}
.wm{{font-size:40px;font-weight:800;color:{p}}}
.mid{{margin-top:auto;margin-bottom:auto;position:relative;z-index:2}}
.bar{{width:120px;height:14px;border-radius:7px;background:{a};margin-bottom:36px}}
h1{{font-size:{size}px;line-height:1.3;font-weight:800;letter-spacing:-.5px}}
ul{{list-style:none;margin-top:40px}}
li{{font-size:38px;line-height:1.4;padding-left:52px;position:relative;margin-bottom:20px;color:#1f2937}}
li:before{{content:"";position:absolute;left:0;top:16px;width:24px;height:24px;border-radius:8px;background:{p}}}
.foot{{display:flex;justify-content:space-between;align-items:center;font-size:30px;font-weight:600;opacity:.85;position:relative;z-index:2}}
.dot{{width:44px;height:44px;border-radius:50%;background:{a}}}
.ph{{position:absolute;left:0;right:0;top:0;height:640px;background-size:cover;background-position:center}}
.band{{position:absolute;left:0;right:0;bottom:0;height:440px;background:{p};color:{text_on(p)};padding:56px 80px 0;z-index:2}}
.band .bar{{margin-bottom:28px}}
.host{{font-size:30px;margin-top:22px;opacity:.85;font-weight:600}}
</style></head><body data-template="{template}">{body}</body></html>"""


# ---------- รูปที่ฝังในการ์ด ----------
def to_data_url(url: str, fetch_bytes=None) -> str | None:
    if not url:
        return None
    fetch_bytes = fetch_bytes or FETCH_BYTES
    if fetch_bytes is None:
        from .image_finder import _fetch_bytes as fetch_bytes
    raw = fetch_bytes(url)
    if not raw:
        return None
    from .image_finder import _mime, _shrink
    head = raw[:300].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in raw[:2000].lower()):
        return "data:image/svg+xml;base64," + base64.b64encode(raw[:500_000]).decode()
    if raw[:4] == b"\x00\x00\x01\x00":
        return "data:image/x-icon;base64," + base64.b64encode(raw[:300_000]).decode()
    mime = _mime(raw)
    if not mime:
        return None
    if len(raw) > 900_000:
        raw, mime = _shrink(raw, 1400), "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def _og_image(html: str, url: str) -> str:
    for m in re.finditer(r"<meta\b[^>]*>", html or "", re.I):
        tag = m.group(0)
        if _attr(tag, "property").lower() in ("og:image", "og:image:url") or _attr(tag, "name").lower() == "twitter:image":
            u = urljoin(url, _attr(tag, "content"))
            if u and not re.search(r"logo|icon|favicon|placeholder", u, re.I):
                return u
    return ""


def page_photo(url: str, fetch=None) -> str:
    """รูปหลัก (og:image) ของหน้าที่โพสต์ลิงก์ไป — เป็นรูปจริงของลูกค้า · ไม่ใช่โลโก้/ไอคอน"""
    if not url:
        return ""
    fetch = fetch or FETCH_TEXT
    if fetch is None:
        from .image_finder import _fetch_text as fetch
    return _og_image(fetch(url) or "", url)


def _host(u: str) -> str:
    h = (urlparse(u if "://" in (u or "") else "https://" + (u or "")).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def post_photo(brand, post, fetch=None) -> str:
    """รูปจริงสำหรับการ์ด: รูปหลักของหน้าที่โพสต์ลิงก์ไป (เฉพาะหน้าในเว็บของแบรนด์เอง) · ไม่มี = รูปหน้าแรกที่เก็บไว้
    ไม่เอารูปจากเว็บคนอื่น (ลิขสิทธิ์) · รูปต้องอยู่บนเว็บแบรนด์หรือโดเมนย่อย/CDN ที่หน้าเว็บแบรนด์อ้างเอง"""
    own = _host(brand["domain"] or "")
    link = post["link"] or ""
    if own and link and (_host(link) == own or _host(link).endswith("." + own)):
        u = page_photo(link, fetch)
        if u:
            return u
    raw = brand["brand_kit"] if "brand_kit" in brand.keys() else None
    try:
        return (json.loads(raw) if raw else {}).get("photo") or ""
    except Exception:
        return ""


def render_card(brand, post, template: str | None = None, fetch=None, fetch_bytes=None) -> tuple[bytes, str]:
    """(png, แม่แบบที่ใช้) — เรนเดอร์ผ่าน Gotenberg ตัวเดียวกับการ์ดของเจอ.AI"""
    from . import post_studio, db
    kit = ensure(brand, fetch)
    brand = db.get_brand(brand["id"]) or brand
    if template is None:
        from . import brand_art
        if art := brand_art.card_for(brand, post, embed=True):       # มีภาพอนุมัติแล้วในคลังภาพแบรนด์ → ใช้ก่อนการ์ดเดิม
            return post_studio.render_png(art[0], art[2], art[3]), art[1]
    photo = to_data_url(post_photo(brand, post, fetch), fetch_bytes) if (template in (None, "photo")) else None
    tpl = template or pick_template(post["id"], bool(photo))
    html = card_html(kit, brand["name"], brand["domain"] or "", card_text(post["text"], post["question"] or ""), tpl,
                     to_data_url(kit["logo"], fetch_bytes), photo)
    return post_studio.render_png(html), tpl
