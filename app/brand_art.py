"""คลังภาพแบรนด์ — รูปจริงของลูกค้า + ฉากที่ OpenAI สร้าง → คนอนุมัติทีละภาพ → ใช้ซ้ำกับโพสต์นอกเว็บ

1) รูปต้นทาง: ดึงจากเว็บของแบรนด์เอง หรืออัปโหลด (ทีมงานเลือกเองว่าใช้รูปไหน)
2) ทีมงานสั่งสร้าง: ต้นทางละ 3 แนว + พื้นหลังแบรนด์ 3 ภาพ · ภาพไม่มีตัวอักษรเลย · มีเพดานเงินต่อแบรนด์ต่อ 30 วัน
3) อนุมัติ: เทียบกับรูปจริงข้าง ๆ กัน — โมเดลไม่รับประกันว่าสินค้าจะเหมือนต้นฉบับ จึงไม่มีทางลัดข้ามคน
4) โพสต์: เลือกภาพที่ใช้น้อยที่สุด แล้ววางข้อความ/โลโก้จริงด้วย HTML (6 แบบ) · ข้อความมาจากแคปชันเท่านั้น
ภาพที่จัดฉากเพิ่มมีข้อความกำกับบนการ์ดเสมอ (note ของแต่ละแนว) · ไม่มีภาพอนุมัติ = ใช้การ์ดเดิมของ brand_kit"""
from __future__ import annotations

import base64
import functools
import html as _html
import io
import json
import os
import re
import secrets
import threading
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

from . import db, brand_kit as BK, brand_art_check as CK

DIR = Path(__file__).parent / "static" / "gen" / "art"
MODEL = os.getenv("ART_MODEL", "gpt-image-2.6-sunburst")
SIZE = "1088x1360"                      # 4:5 ที่ใกล้ 1080×1350 ที่สุดซึ่งหารด้วย 16 ลงตัว
EST_USD = 0.09                          # กันเงินไว้ต่อภาพก่อนรู้ราคาจริง (ลองจริง สร้าง ~0.06 + ตรวจ ~0.01)
PRICE = {"text": 5, "image": 8, "out": 30}          # USD ต่อ 1M token
KEY_SPEC = {"db_key": "ai_key_openai_image", "env": "OPENAI_IMAGE_API_KEY"}
MAX_PICK, MAX_SOURCES, WORKERS, STALE_MIN = 3, 24, 3, 20
POST = None                             # เทสต์แทนได้: post(endpoint, body) -> (status, json)
SYNC = False                            # เทสต์: ทำในเธรดเดียวกัน

# ---------------------------------------------------------------- แนวภาพ
_KEEP = ("Use the product in the reference photo as the hero. Keep its exact shape, proportions, colours, material, label, logo and printed text; "
         "do not redraw, rename or restyle it, and do not invent packaging. If the photo shows several items keep the same set. "
         "Relight it so shadows, reflections and contact with the surface match the new scene. ")
_TRUE = ("This is a real place that customers will visit, so the image must stay truthful: keep the exact architecture, proportions, materials, "
         "openings, fixed equipment, signs, neighbouring buildings and camera perspective. Do not add, remove or redesign any part of it and do not hide defects. ")
_TOP = "Composition, tall 4:5: the subject sits in the lower 58 percent; the top 42 percent is clean, smooth and uncluttered for a headline. "
_BOT = "Composition, tall 4:5: the whole subject, including any label, sits in the upper 52 percent; the bottom 48 percent is calm, low-detail and even in tone for text. "
RECIPES = {
    "p_studio": ("สตูดิโอโทนสีแบรนด์", "product", "top", "",
                 _KEEP + "Scene: luxury studio still life on a honed stone or lacquered plinth chosen to suit this product category, seamless {bg} backdrop, "
                 "one large soft key light from upper left, a thin rim light from the right, long soft contact shadow. " + _TOP),
    "p_life": ("บรรยากาศใช้งานจริง", "product", "top", "ภาพจัดฉากเพื่อการโฆษณา",
               _KEEP + "Scene: the product in the place where its customers would really use it, in a tasteful contemporary Thai setting, with two or three "
               "unbranded props that belong to its use, natural window light, background softly out of focus and graded towards {bg}. " + _TOP),
    "p_detail": ("ระยะใกล้ เห็นรายละเอียด", "product", "bottom", "",
                 _KEEP + "Scene: close, low three-quarter view that shows the product's real surface and texture, raking side light, "
                 "shallow depth of field, falling away into {bg}. Show only details visible in the reference. " + _BOT),
    "s_light": ("สถานที่จริงในแสงสวย", "place", "top", "ปรับแสงและบรรยากาศจากภาพถ่ายจริง",
                "Retouch and extend this photograph. " + _TRUE + "Change only light and sky: blue hour just after sunset, a smooth sky graded towards {bg} with a thin "
                "warm glow at the horizon and existing lamps switched on. If it is an interior, use calm early-morning light instead. Extend the canvas upward. " + _TOP),
    "s_use": ("จำลองการใช้งาน", "place", "bottom", "ภาพจำลองการใช้งาน สิ่งของในภาพไม่รวมในข้อเสนอ",
              "Retouch and extend this photograph. " + _TRUE + "If it is an interior, stage it with movable unbranded furniture or equipment that suits how this space is "
              "used, in correct scale and perspective, leaving the centre open. If it is an exterior, add no objects and use soft early-morning sun. "
              "Extend the floor or ground downward, graded towards {bg}. " + _BOT),
    "s_model": ("โมเดลย่อส่วน", "place", "top", "ภาพโมเดลจำลองจากสถานที่จริง",
                "Use the place in this photograph as the reference for an exquisitely crafted architectural scale model of it, with the same form, "
                "materials and colours. If it is an interior, show it as a cut-away room model. The palm-sized model stands on a honed travertine plinth in a studio, "
                "like a luxury product shot, seamless {bg} backdrop, soft key light from upper left, warm rim light. " + _TOP),
    "b_form": ("พื้นหลัง: รูปทรงสถาปัตยกรรม", "", "left", "",
               "Abstract brand background: precisely folded matte planes forming quiet steps in {bg} and paler tints of it, one blade of {warm} light crossing low at the right. {left}"),
    "b_matter": ("พื้นหลัง: วัสดุและผิวสัมผัส", "", "left", "",
                 "Abstract brand background: a close, tactile still life of raw materials and surfaces that evoke this business, arranged along the right edge, "
                 "everything graded to {bg} with small {warm} accents, soft directional light. {left}"),
    "b_light": ("พื้นหลัง: แสงและเงา", "", "left", "",
                "Abstract brand background: a plain plaster wall in {bg} with soft-edged window light and shadow falling across the right side, "
                "a hint of {warm}, fine surface grain. {left}"),
}
_LEFT = "Composition, tall 4:5: detail is concentrated along the right edge and bottom; the left 65 percent is smooth, even in tone and empty for text."
_END = (" Photorealistic commercial photography for a national advertising campaign, art-directed by a top agency, believable optics, restrained colour grade. "
        "Do not add any text, letters, numbers, logos, watermarks or people.")
BACKDROPS = ("b_form", "b_matter", "b_light")
SUBJECTS = {"product": "สินค้า", "place": "สถานที่ / อสังหาฯ"}
LAYOUTS = {"launch": ("top", "bottom", "left"), "promo": ("top", "bottom"), "points": ("bottom", "left"),
           "checklist": ("left",), "qa": ("left", "top"), "statement": ("top",)}
STATUS = {"queued": "รอคิว", "making": "กำลังสร้าง", "review": "รออนุมัติ", "approved": "ใช้ได้", "rejected": "ไม่ใช้", "failed": "สร้างไม่สำเร็จ"}


def light_brand(kit: dict) -> bool:
    return BK.luminance(kit["primary"]) > .3


def _mix(a: str, b: str, t: float) -> str:
    return "#%02x%02x%02x" % tuple(round((x + (y - x) * t) * 255) for x, y in zip(BK._rgb(a), BK._rgb(b)))


def deep(kit: dict) -> str:
    """สีหลักฉบับเข้มพอให้ตัวอักษรขาวอ่านออก"""
    c, t = kit["primary"], 0.0
    while BK.luminance(_mix(c, "#000000", t)) > .06 and t < .9:
        t += .08
    return _mix(c, "#000000", t)


def own_accent(kit: dict) -> bool:
    """สีเน้นที่เจ้าของเลือกเอง · สีที่เดาจากเว็บมักไม่ใช่สีแบรนด์ (ปุ่ม/ไอคอน) จึงไม่เอาขึ้นภาพ"""
    return kit.get("source") == "manual" and BK._vivid(kit["accent"])


def prompt(recipe: str, kit: dict, brief: str = "", name: str = "") -> str:
    bg = f"pale {_mix(kit['primary'], '#ffffff', .78)}, a light airy tint of {kit['primary']}" if light_brand(kit) else f"deep {deep(kit)}"
    p = RECIPES[recipe][4].format(bg=bg, warm=kit["accent"] if own_accent(kit) else "warm amber", left=_LEFT)
    about = "; ".join(x for x in (re.sub(r"\s+", " ", brief).strip()[:200], re.sub(r"\s+", " ", name).strip()[:80]) if x)
    return p + _END + (f" Context only, never to be written in the image: {about}." if about else "")


# ---------------------------------------------------------------- ตั้งค่า + เพดานเงิน
def key() -> str:
    return (db.get_setting(KEY_SPEC["db_key"]) or os.getenv(KEY_SPEC["env"], "")).strip()


def budget() -> float:
    try:
        return max(0.0, min(100.0, float(db.get_setting("art_budget_usd") or 3)))
    except ValueError:
        return 3.0


def public_config() -> dict:
    from . import ai_visibility
    return {"set": bool(key()), "mask": ai_visibility.stored_key_preview(KEY_SPEC), "budget": f"{budget():g}", "model": MODEL}


def spent(brand_id: int) -> float:
    """ใช้ไปใน 30 วัน รวมเงินที่กันไว้ของภาพที่ยังไม่เสร็จ"""
    since = (dt.datetime.now() - dt.timedelta(days=30)).isoformat(timespec="seconds")
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT status, cost_usd FROM brand_art WHERE brand_id=? AND created_at>=?"), (brand_id, since)).fetchall()
    return sum(EST_USD if r["status"] in ("queued", "making") else float(r["cost_usd"] or 0) for r in rows)


# ---------------------------------------------------------------- แถวในคลัง
def rows(brand_id: int, *status: str) -> list:
    with db.get_conn() as c:
        out = c.execute(db.q("SELECT * FROM brand_art WHERE brand_id=? ORDER BY id"), (brand_id,)).fetchall()
    return [r for r in out if not status or r["status"] in status]


def get(art_id: int):
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM brand_art WHERE id=?"), (art_id,)).fetchone()


def _set(art_id: int, **kw) -> None:
    with db.get_conn() as c:
        c.execute(db.q(f"UPDATE brand_art SET {', '.join(k + '=?' for k in kw)} WHERE id=?"), (*kw.values(), art_id))


def _add(brand_id: int, recipe: str, status: str, **kw) -> int:
    d = {"brand_id": brand_id, "recipe": recipe, "status": status, "created_at": db.now(), **kw}
    with db.get_conn() as c:
        return c.execute(db.q(f"INSERT INTO brand_art({','.join(d)}) VALUES({','.join('?' * len(d))}) RETURNING id"), tuple(d.values())).fetchone()["id"]


def url(art) -> str:
    return f"/static/gen/art/{art['file']}" if art and art["file"] else ""


def _save(im, prefix: str) -> str:
    DIR.mkdir(parents=True, exist_ok=True)
    name = f"{prefix}-{secrets.token_hex(10)}.jpg"
    im.convert("RGB").save(DIR / name, "JPEG", quality=92)
    return name


def _open(raw: bytes):
    """ภาพที่เปิดได้จริงและใหญ่พอ · พื้นใสวางบนขาว · None = ใช้ไม่ได้"""
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(raw))
        if im.format not in ("JPEG", "PNG", "WEBP") or im.width * im.height > 60_000_000:
            return None
        im = ImageOps.exif_transpose(im)
        if max(im.size) < 800 or min(im.size) < 500:
            return None
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, "white")
            bg.alpha_composite(im)
            im = bg
        im.thumbnail((2000, 2000))
        return im.convert("RGB")
    except Exception:
        return None


def _same(im) -> bytes:
    """ลายนิ้วมือคร่าว ๆ ของรูป — เว็บมักเสิร์ฟรูปเดียวกันหลายที่อยู่"""
    return bytes(v // 24 for v in im.convert("L").resize((12, 12)).tobytes())


def add_upload(brand_id: int, raw: bytes, name: str = "") -> int | None:
    im = _open(raw)
    if im is None or len(rows(brand_id, "source")) >= MAX_SOURCES:
        return None
    return _add(brand_id, "source", "source", file=_save(im, f"{brand_id}-src"), name=name[:80])


def crop_bottom(art) -> None:
    """ตัดส่วนล่าง 28% (แถบโลโก้/เบอร์โทรที่แบรนด์แปะทับรูปของตัวเอง)"""
    from PIL import Image
    im = Image.open(DIR / art["file"])
    if im.height * .72 < 500:
        return
    _set(art["id"], file=_save(im.crop((0, 0, im.width, int(im.height * .72))), f"{art['brand_id']}-src"))


def remove_source(art) -> None:
    """เอารูปต้นทางออกจากหน้าเลือก · ไฟล์ยังอยู่เพราะภาพที่สร้างแล้วใช้เทียบ"""
    if art["status"] == "source":
        _set(art["id"], status="removed")


# ---------------------------------------------------------------- ดึงรูปจากเว็บของแบรนด์
_LINK_HINT = re.compile(r"product|shop|store|property|listing|project|portfolio|service|menu|gallery|room|สินค้า|ผลงาน|บริการ|เมนู", re.I)
_NOT_PHOTO = re.compile(r"logo|icon|favicon|sprite|avatar|placeholder|โลโก้|\.svg|\.gif", re.I)


def find_images(html: str, page: str) -> list[tuple[str, str]]:
    """(url รูป, alt) ในหน้า · แกะลิงก์ย่อรูปของ Next.js · ขอขนาดใหญ่ถ้าลิงก์มี ?w="""
    got = [(BK._og_image(html, page), "")]
    for m in re.finditer(r"<img\b[^>]*>", html, re.I):
        t = m.group(0)
        got.append((BK._attr(t, "data-src") or BK._attr(t, "src"), BK._attr(t, "alt")))
    out, seen = [], set()
    for u, alt in got:
        if not u or u.startswith("data:"):
            continue
        u = urljoin(page, u)
        if "/_next/image" in u:
            u = urljoin(page, (parse_qs(urlparse(u).query).get("url") or [""])[0])
        u = re.sub(r"([?&](?:w|width)=)\d+", r"\g<1>1600", u)
        if u.startswith("http") and u not in seen and not _NOT_PHOTO.search(u + " " + alt):
            seen.add(u)
            out.append((u, alt))
    return out


def pull(brand, limit: int = 12) -> int:
    """ดึงรูปจากหน้าแรก + หน้าในเว็บเดียวกันอีกไม่เกิน 6 หน้า → เก็บเป็นรูปต้นทางให้เลือก · คืนจำนวนที่ได้ใหม่"""
    from . import image_finder
    from .geo_content import _site_url
    if not (brand["domain"] or "").strip():
        return 0
    text, data = BK.FETCH_TEXT or image_finder._fetch_text, BK.FETCH_BYTES or image_finder._fetch_bytes
    home = _site_url(brand)
    html = text(home) or ""
    own, links = BK._host(home), []
    for h in re.findall(r"<a\b[^>]*\bhref=[\"']([^\"'#]+)", html, re.I):
        u = urljoin(home, _html.unescape(h))
        if u.startswith("http") and BK._host(u) == own and u.rstrip("/") != home.rstrip("/") and u not in links and not re.search(r"\.\w{2,4}$", urlparse(u).path):
            links.append(u)
    links.sort(key=lambda u: (not _LINK_HINT.search(u), -u.count("/")))
    links = links[:6]
    had = {r["origin"] for r in rows(brand["id"]) if r["origin"]}
    found: dict[str, tuple[str, str]] = {}
    from PIL import Image
    looks = {_same(Image.open(DIR / r["file"])) for r in rows(brand["id"], "source") if (DIR / r["file"]).is_file()}
    with ThreadPoolExecutor(6) as ex:
        pages = [(home, html), *zip(links, ex.map(text, links))]
        lists = [[(u, a, p) for u, a in find_images(h or "", p)] for p, h in pages]
        for i in range(max((len(x) for x in lists), default=0)):          # สลับหน้า จะได้รูปหลากหลาย ไม่ใช่จากหน้าเดียว
            for x in lists:
                if i < len(x) and x[i][0] not in had:
                    u, a, p = x[i]
                    if u not in found or found[u][1] == home:             # หน้าเฉพาะของสินค้าแม่นกว่าหน้าแรก
                        found[u] = (a, p)
        urls = list(found)[:36]
        room, n = min(limit, MAX_SOURCES - len(rows(brand["id"], "source"))), 0
        for u, raw in zip(urls, ex.map(data, urls)):
            im = _open(raw) if raw and n < room else None
            if im is not None and (look := _same(im)) not in looks:
                looks.add(look)
                _add(brand["id"], "source", "source", file=_save(im, f"{brand['id']}-src"), name=found[u][0][:80], origin=u[:900],
                     page_url="" if found[u][1] == home else found[u][1][:900])
                n += 1
    return n


# ---------------------------------------------------------------- สั่งสร้าง
def plan(brand_id: int, source_ids: list[int], subject: str) -> list[tuple[str, int | None]]:
    """[(แนว, ต้นทาง)] · พื้นหลังทำเฉพาะแบบที่ยังไม่มี"""
    subject = subject if subject in SUBJECTS else "product"
    ok = [r["id"] for r in rows(brand_id, "source") if r["id"] in source_ids][:MAX_PICK]
    have = {(r["recipe"], r["source_id"]) for r in rows(brand_id, "queued", "making", "review", "approved")}
    jobs = [(k, s) for s in ok for k, v in RECIPES.items() if v[1] == subject] + [(k, None) for k in BACKDROPS]
    return [j for j in jobs if j not in have]


def order(brand, jobs: list[tuple[str, int | None]], who: str) -> str:
    """เข้าคิว · คืนรหัสปัญหา ("" = เริ่มแล้ว)"""
    bid = brand["id"]
    sweep(bid)
    if not key():
        return "nokey"
    if not jobs:
        return "nothing"
    if rows(bid, "queued", "making"):
        return "busy"
    if spent(bid) + EST_USD * len(jobs) > budget() + 1e-9:
        return "budget"
    for recipe, src in jobs:
        _add(bid, recipe, "queued", source_id=src, made_by=who[:120])
    if SYNC:
        work(bid)
    else:
        threading.Thread(target=work, args=(bid,), daemon=True, name=f"brand-art-{bid}").start()
    return ""


def sweep(brand_id: int) -> None:
    """งานค้างจากการรีสตาร์ต → ไม่สำเร็จ · ภาพที่ส่งคำขอไปแล้วนับเงินไว้ก่อน (อาจถูกคิดเงินแล้ว)"""
    old = (dt.datetime.now() - dt.timedelta(minutes=STALE_MIN)).isoformat(timespec="seconds")
    for r in rows(brand_id, "queued", "making"):
        if r["created_at"] < old and r["file"]:                     # ภาพเสร็จแล้ว ค้างแค่ขั้นตรวจ
            _set(r["id"], status="review")
        elif r["created_at"] < old:
            _set(r["id"], status="failed", error="ระบบเริ่มใหม่ระหว่างสร้าง กดสร้างใหม่ได้", cost_usd=EST_USD if r["status"] == "making" else 0)


def work(brand_id: int) -> None:
    brand = db.get_brand(brand_id)
    if not brand:
        return
    kit, stop = BK.ensure(brand), threading.Event()
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(lambda r: _make(r, kit, brand, stop), rows(brand_id, "queued")))


def _call(endpoint: str, body: dict) -> tuple[int, dict]:
    if POST:
        return POST(endpoint, body)
    import httpx
    r = httpx.post("https://api.openai.com/v1/images/" + endpoint, json=body, headers={"Authorization": f"Bearer {key()}"}, timeout=300)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def cost_of(usage: dict | None) -> float:
    u = usage or {}
    d = u.get("input_tokens_details") or {}
    c = ((d.get("text_tokens") or 0) * PRICE["text"] + (d.get("image_tokens") or 0) * PRICE["image"] + (u.get("output_tokens") or 0) * PRICE["out"]) / 1e6
    return round(c, 4) if c else EST_USD


def _why(status: int, data: dict) -> tuple[str, bool]:
    """(ข้อความไทย, หยุดทั้งชุดไหม)"""
    e = data.get("error") or {}
    code = str(e.get("code") or e.get("type") or "")
    if status == 401:
        return "คีย์ OpenAI ใช้ไม่ได้ ตรวจคีย์ในหน้าตั้งค่า", True
    if "billing" in code or "quota" in code:
        return "เครดิต OpenAI หมดหรือถึงวงเงินที่ตั้งไว้", True
    if status == 403:
        return "บัญชี OpenAI ยังไม่มีสิทธิ์ใช้โมเดลภาพ อาจต้องยืนยันตัวตนองค์กร", True
    if "moderation" in code or "safety" in code:
        return "OpenAI ไม่รับรูปนี้ตามนโยบายเนื้อหา ลองรูปอื่น", False
    return f"OpenAI ตอบกลับผิดพลาด ({status}) ลองใหม่ได้", False


def _make(r, kit: dict, brand, stop: threading.Event) -> None:
    with db.get_conn() as c:                                        # จองก่อน กันสองโปรเซสสร้างภาพเดียวกัน (จ่ายซ้ำ)
        if c.execute(db.q("UPDATE brand_art SET status='making' WHERE id=? AND status='queued'"), (r["id"],)).rowcount != 1:
            return
    if stop.is_set():
        return _set(r["id"], status="failed", error="หยุดทั้งชุดเพราะภาพก่อนหน้าสร้างไม่ได้", cost_usd=0)
    sent = False
    try:
        src = get(r["source_id"]) if r["source_id"] else None
        body = {"model": MODEL, "prompt": prompt(r["recipe"], kit, brand["art_brief"] or "", src["name"] or "" if src else ""),
                "size": SIZE, "quality": "high", "output_format": "png"}
        if src:
            body.update(complexity="low", images=[{"image_url": "data:image/jpeg;base64," + base64.b64encode((DIR / src["file"]).read_bytes()).decode()}])
        sent = True
        status, data = _call("edits" if src else "generations", body)
        if status != 200:
            why, halt = _why(status, data)
            if halt:
                stop.set()
            return _set(r["id"], status="failed", error=why, cost_usd=0)
        from PIL import Image
        im = Image.open(io.BytesIO(base64.b64decode(data["data"][0]["b64_json"]))).convert("RGB")
        _set(r["id"], file=_save(im, f"{r['brand_id']}-art"), tone=tone_of(im, RECIPES[r["recipe"]][2]), cost_usd=cost_of(data.get("usage")), error=None)
    except Exception as e:
        return _set(r["id"], status="failed", error=f"สร้างภาพไม่สำเร็จ ({type(e).__name__}) ลองใหม่ได้", cost_usd=EST_USD if sent else 0)
    check(get(r["id"]))
    _set(r["id"], status="review")


def check(art) -> bool:
    """ให้ AI เทียบกับรูปจริง แล้วเก็บผลไว้ให้คนอนุมัติดู · ล้ม = ไม่มีผล ภาพยังรออนุมัติตามปกติ"""
    try:
        src = get(art["source_id"]) if art["source_id"] else None
        res, cost = CK.compare(key(), DIR / art["file"], DIR / src["file"] if src else None, RECIPES[art["recipe"]][1])
    except Exception:
        return False
    _set(art["id"], cost_usd=round(float(art["cost_usd"] or 0) + cost, 4), **({"check_json": json.dumps(res, ensure_ascii=False)} if res else {}))
    return bool(res)


def check_waiting(brand_id: int) -> str:
    """ตรวจภาพที่รออนุมัติและยังไม่มีผล · คืนรหัสข้อความ"""
    todo = [a for a in rows(brand_id, "review") if a["file"] and not a["check_json"]]
    if not key():
        return "nokey"
    if spent(brand_id) + CK.EST_USD * len(todo) > budget() + 1e-9:
        return "budget"
    with ThreadPoolExecutor(WORKERS) as ex:
        done = sum(ex.map(check, todo))
    return "checked" if done or not todo else "nocheck"


def tone_of(im, space: str) -> str:
    """พื้นที่วางข้อความสว่างหรือเข้ม → เลือกสีตัวอักษร"""
    w, h = im.size
    box = {"top": (0, 0, w, int(h * .4)), "bottom": (0, int(h * .62), w, h)}.get(space, (0, 0, int(w * .6), int(h * .8)))
    return "light" if im.convert("L").crop(box).resize((1, 1)).getpixel((0, 0)) > 140 else "dark"


def set_brief(brand_id: int, brief: str) -> None:
    with db.get_conn() as c:
        c.execute(db.q("UPDATE brands SET art_brief=? WHERE id=?"), (brief.strip()[:200], brand_id))


def retire(art) -> None:
    """สั่งสร้างใหม่แทนแล้ว → เอาภาพเก่าออกจากหน้า"""
    _set(art["id"], status="removed")


def review(art, ok: bool, who: str) -> None:
    if art["status"] not in ("review", "approved", "rejected") or not art["file"]:
        return
    _set(art["id"], status="approved" if ok else "rejected", reviewed_by=who[:120])
    if not ok:
        _release(art["id"])


def _release(art_id: int) -> None:
    """ภาพไม่ใช้แล้ว → โพสต์ที่ยังไม่ได้โพสต์เลือกภาพใหม่"""
    with db.get_conn() as c:
        c.execute(db.q("UPDATE offsite_posts SET art_id=NULL, image_url=NULL WHERE art_id=? AND status IN ('ready','approved')"), (art_id,))


# ---------------------------------------------------------------- ข้อความบนภาพ (จากแคปชันเท่านั้น)
_ASK = re.compile(r"[?？]\s*$|(?:ไหม|หรือไม่|อย่างไร|ยังไง|เท่าไหร่|เท่าไร|ที่ไหน|อะไร|ดี)\s*$")
_PRICE = re.compile(r"^(?P<label>.{0,34}?(?:ราคา|ค่าเช่า|เริ่มต้น|เพียง|ลด|ค่าบริการ).{0,16}?)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>(?:บาท|%|฿).{0,24})$")


def art_text(caption: str, question: str = "") -> dict:
    t = {**BK.card_text(caption, question), "bullets": [], "sub": "", "price": None}
    head = False
    for ln in (caption or "").splitlines():
        s = BK._plain(ln)
        if not s:
            continue
        is_b = bool(BK._BULLET.match(ln))
        item = BK._plain(BK._BULLET.sub("", ln)) if is_b else s
        if not t["price"] and (m := _PRICE.match(item)):
            t["price"] = {k: v.strip() for k, v in m.groupdict().items()}
        if not head:
            head = True
        elif is_b:
            if item and len(item) <= 64 and len(t["bullets"]) < 4:
                t["bullets"].append(item)
        elif not t["sub"] and not t["bullets"] and len(s) <= 120 and s == BK._plain(re.sub(r"https?://.*", "", ln)) and "http" not in ln:
            t["sub"] = s
    return t


def layouts(t: dict) -> list[str]:
    """แบบที่ข้อความพอ เรียงจากเหมาะสุด"""
    n, out = len(t["bullets"]), []
    if t["price"]:
        out.append("promo")
    if n >= 3:
        out.append("checklist")
    if _ASK.search(t["title"]) and t["sub"]:
        out.append("qa")
    if 2 <= n:
        out.append("points")
    return out + (["launch", "statement"] if len(t["title"]) > 30 else ["statement", "launch"])


def layout_for(t: dict, space: str) -> str:
    return next(x for x in layouts(t) if space in LAYOUTS[x])


# ---------------------------------------------------------------- เลือกภาพให้โพสต์
def _page(u: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", (u or "").split("#")[0].split("?")[0]).rstrip("/").lower()


def choose(brand, post, avoid: int | None = None):
    """ภาพอนุมัติที่เหมาะกับโพสต์: รูปจากหน้าที่โพสต์ลิงก์ไปก่อน → ใช้น้อยสุด → ไม่ได้ใช้นานสุด → แบบเหมาะกับข้อความ"""
    arts = [a for a in rows(brand["id"], "approved") if a["id"] != avoid]
    if not arts:
        return None
    src = {r["id"]: r for r in rows(brand["id"])}
    link = _page(post["link"])
    same = [a for a in arts if link and a["source_id"] and _page((src.get(a["source_id"]) or {"page_url": ""})["page_url"]) == link]
    with db.get_conn() as c:
        used = {r["art_id"]: (r["n"], r["last"]) for r in c.execute(
            db.q("SELECT art_id, COUNT(*) AS n, MAX(id) AS last FROM offsite_posts WHERE brand_id=? AND art_id IS NOT NULL GROUP BY art_id"), (brand["id"],)).fetchall()}
    order_ = layouts(art_text(post["text"], post["question"] or ""))
    fit = lambda a: next(i for i, x in enumerate(order_) if RECIPES[a["recipe"]][2] in LAYOUTS[x])
    return min(same or arts, key=lambda a: (*used.get(a["id"], (0, 0)), fit(a), a["id"]))


def assign(brand, post, avoid: int | None = None):
    """ภาพของโพสต์นี้ (จำไว้ — ตัวอย่างที่คนอนุมัติ = ภาพที่โพสต์จริง) · None = ยังไม่มีภาพในคลัง"""
    now = get(post["art_id"]) if post["art_id"] and avoid is None else None
    if now and now["status"] == "approved" and now["brand_id"] == brand["id"]:
        return now
    art = choose(brand, post, avoid)
    if art:
        with db.get_conn() as c:
            c.execute(db.q("UPDATE offsite_posts SET art_id=?, image_url=NULL WHERE id=?"), (art["id"], post["id"]))
    return art


def size_for(channel: str) -> tuple[int, int]:
    return (1080, 1080) if channel == "gbp" else (1080, 1350)


def card_for(brand, post, embed: bool = False) -> tuple[str, str, int, int] | None:
    """(html, แบบ, กว้าง, สูง) · embed = ฝังภาพในไฟล์ให้เครื่องเรนเดอร์ · None = ไม่มีภาพในคลัง ใช้การ์ดเดิม"""
    if not rows(brand["id"], "approved"):
        return None
    art = assign(brand, post)
    if not art or not (DIR / art["file"]).is_file():
        return None
    bg = "data:image/jpeg;base64," + base64.b64encode((DIR / art["file"]).read_bytes()).decode() if embed else url(art)
    w, h = size_for(post["channel"])
    t = art_text(post["text"], post["question"] or "")
    lay = layout_for(t, RECIPES[art["recipe"]][2])
    return card_html(BK.ensure(brand), brand["name"], brand["domain"] or "", t, lay, art["recipe"], art["tone"] or "dark", bg, w, h), lay, w, h


# ---------------------------------------------------------------- โลโก้บนภาพ
@functools.lru_cache(maxsize=128)
def _logo(src: str) -> tuple[str, str]:
    d = BK.to_data_url(src)
    if not d:
        raise LookupError(src)                                      # ไม่จำผลที่ล้ม
    return d, logo_kind(d)


def logo_kind(data_url: str) -> str:
    """dark / light = พื้นใส สีเข้ม/อ่อน · box = มีพื้นทึบหรืออ่านไม่ได้ → วางบนป้ายขาว"""
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGBA")
        im.thumbnail((200, 200))
        px = list(im.getdata())
        ink = [p for p in px if p[3] > 128]
        if not ink or len(ink) > len(px) * .9:
            return "box"
        return "light" if sum(.3 * p[0] + .59 * p[1] + .11 * p[2] for p in ink) / len(ink) > 150 else "dark"
    except Exception:
        return "box"


def logo_html(kit: dict, name: str, tone: str) -> str:
    """พื้นเข้ม: โลโก้พื้นเข้มของแบรนด์ → โลโก้สีอ่อน → โลโก้เข้มพื้นใสทำเป็นสีขาว → ป้ายขาว · ไม่มีโลโก้ = ชื่อแบรนด์"""
    for src, on_dark in ((kit.get("logo_dark") if tone == "dark" else "", True), (kit.get("logo"), False)):
        if not BK.safe_src(src):
            continue
        try:
            d, kind = _logo(src)
        except Exception:
            continue
        cls = "" if (on_dark and kind != "box") or kind != "box" and kind != tone else "mono" if tone == "dark" and kind == "dark" else "chip"
        return f"<div class='logo {cls}'><img src='{d}'></div>"
    return f"<div class='logo wm'>{_html.escape(name)}</div>"


# ---------------------------------------------------------------- การ์ด
def _phrases(s: str) -> str:
    """ตัดบรรทัดตรงช่องว่างระหว่างวลีก่อน (เบราว์เซอร์ชอบตัดกลางวลีไทย) · ตัวเลขติดกับคำข้าง ๆ"""
    out: list[str] = []
    for w in str(s or "").split():
        if out and (w[:1].isdigit() or out[-1][-1:].isdigit()) and len(out[-1]) < 14:
            out[-1] += "\u00a0" + w
        else:
            out.append(w)
    return " ".join(f"<span class='w'>{_html.escape(w)}</span>" for w in out)


def _len(s: str) -> int:
    return sum(1 for ch in s or "" if not (ch == "\u0e31" or "\u0e34" <= ch <= "\u0e3a" or "\u0e47" <= ch <= "\u0e4e"))


def card_html(kit: dict, brand_name: str, domain: str, t: dict, layout: str, recipe: str, tone: str, bg: str, w: int = 1080, h: int = 1350) -> str:
    e, sq = _html.escape, h <= w
    space, note = RECIPES[recipe][2], RECIPES[recipe][3]
    dark = tone == "dark"
    base = deep(kit) if dark else _mix(kit["primary"], "#ffffff", .9)
    ink = "#ffffff" if dark else _mix(kit["primary"], "#0b0c0e", .82)
    acc = kit["accent"] if own_accent(kit) else ink
    while abs(BK.luminance(acc) - BK.luminance(base)) < (.3 if dark else .45) and acc not in ("#ffffff", "#000000"):      # สีเน้นต้องอ่านออกบนพื้น
        nxt = _mix(acc, "#ffffff" if dark else "#000000", .15)
        if nxt == acc:
            break
        acc = nxt
    link, stack = BK._font_css(BK.safe_font(kit.get("font")) or "Noto Sans Thai")
    title, n = t["title"] or brand_name, _len(t["title"] or brand_name)
    px = 100 if n <= 24 else 84 if n <= 42 else 70 if n <= 62 else 58
    if space == "left":
        px = min(px, 92)
    if sq:
        px = round(px * (.84 if space == "left" else .76))
    host = e(re.sub(r"^https?://", "", domain or "").strip("/"))
    sub = f"<p class='s'>{_phrases(t['sub'])}</p>" if t["sub"] else ""
    h1 = f"<h1 style='font-size:{px}px'>{_phrases(title)}</h1>"
    items = t["bullets"][:3 if sq or space == "bottom" else 4]
    price = t["price"]
    if sq and space == "top" and n > 20:                            # 1:1 พื้นที่บนเหลือน้อย ข้อความรองจะทับตัวแบบ
        sub = ""
    main, low = h1 + (sub if layout in ("qa", "launch", "statement") else ""), ""
    if layout == "promo" and price:
        low = f"<div class='pl'>{e(price['label'])}</div><div class='pn'>{e(price['num'])} <small>{e(price['unit'])}</small></div>"
        if BK._plain(title).endswith(price["unit"]) and price["num"] in title:       # พาดหัวคือราคาอยู่แล้ว ไม่พูดซ้ำ
            low = ""
    elif layout == "points":
        main += "<ul class='pt'>" + "".join(f"<li>{_phrases(b)}</li>" for b in items) + "</ul>"
    elif layout == "checklist":
        main += "<ol class='ck'>" + "".join(f"<li>{_phrases(b)}</li>" for b in items) + "</ol>"
    foot = f"<div class='ft'>{f'<div>{low}</div>' if low else ''}<div class='r'><b>{host}</b>{f'<i>{e(note)}</i>' if note else ''}</div></div>"
    to = {"top": "to bottom", "bottom": "to top", "left": "to right"}[space]
    shade = f"<div class='sh' style='background:linear-gradient({to},{base}{'e0' if space != 'top' else 'b8'} {'24%' if space != 'bottom' else '30%'},{base}00 {'52%' if space == 'top' else '56%' if space == 'bottom' else '82%'})'></div>"
    shade += f"<div class='sh' style='background:linear-gradient(to top,{base}e6 6%,{base}00 {30 if low else 22}%)'></div>"
    if space == "bottom":
        shade += f"<div class='sh' style='background:radial-gradient(ellipse 620px 380px at 0% 0%,{base}e6 20%,{base}00)'></div>"
    # 1:1: วางภาพ 4:5 เต็มความสูง ไม่ครอปตัวแบบ · ด้านข้างยืดจากขอบซ้ายของภาพแบบเบลอ ขอบไล่จาง
    full = f"<img class='fit' src='{bg}'>" if sq and space != "left" else ""
    return f"""<!doctype html><html><head><meta charset="utf-8">{link}<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{width:{w}px;height:{h}px;overflow:hidden;position:relative;font-family:{stack};color:{ink};background:{base}}}
.bg,.sh{{position:absolute;inset:0;width:100%;height:100%}}.bg{{object-fit:{'cover' if not full else 'fill;filter:blur(36px);' + ('transform:scale(1.08)' if layout == 'statement' else 'width:1000%;max-width:none')}}}
.fit{{position:absolute;top:0;height:100%;left:{'50%;transform:translateX(-50%)' if layout == 'statement' else 'auto;right:0'};-webkit-mask-image:linear-gradient(to right,transparent,#000 22%{',#000 78%,transparent' if layout == 'statement' else ''});mask-image:linear-gradient(to right,transparent,#000 22%{',#000 78%,transparent' if layout == 'statement' else ''})}}
.in{{position:absolute;inset:{52 if sq else 62}px 64px {46 if sq else 54}px;display:flex;flex-direction:column}}
.logo{{align-self:flex-start;flex:none;margin-bottom:{30 if sq else 44}px}}.logo img{{display:block;max-height:{84 if sq else 100}px;max-width:340px;object-fit:contain}}
.logo.mono img{{filter:brightness(0) invert(1)}}.logo.chip{{background:#fff;border-radius:14px;padding:14px 20px}}.logo.chip img{{max-height:72px}}
.wm{{font-size:36px;font-weight:700;line-height:1.3}}
.m{{max-width:{'100%' if space != 'left' else '800px'}}}.grow{{flex:1}}
h1{{font-weight:700;line-height:1.24;letter-spacing:-.01em}}.w{{display:inline-block;max-width:100%}}h1,.w,.s{{text-wrap:balance}}
.s{{font-size:{28 if sq else 33}px;line-height:1.5;margin-top:20px;opacity:.9;max-width:860px}}
ul,ol{{list-style:none}}li{{font-size:{29 if sq else 34}px;font-weight:500;line-height:1.4}}
.pt{{margin-top:28px}}.pt li{{padding-left:34px;position:relative;margin-top:12px}}.pt li:before{{content:"";position:absolute;left:0;top:.56em;width:16px;height:3px;background:{acc}}}
.ck{{margin-top:{22 if sq else 40}px;max-width:690px}}.ck li{{padding:{14 if sq else 22}px 0;border-top:1px solid {ink}40}}
.ft{{display:flex;justify-content:space-between;align-items:flex-end;gap:32px;margin-top:{24 if sq else 32}px}}.ft b{{font-size:25px;font-weight:600}}.ft i{{display:block;font-style:normal;font-size:18px;opacity:.8;margin-top:4px}}
.r{{text-align:{'right' if low else 'left'}}}.pl{{font-size:27px;opacity:.9}}.pn{{font-size:{70 if sq else 84}px;font-weight:700;line-height:1.16;color:{acc};white-space:nowrap}}.pn small{{font-size:36px;font-weight:500}}
.statement{{text-align:center}}.statement .logo{{align-self:center}}.statement .s{{margin-left:auto;margin-right:auto}}.statement .ft{{justify-content:center}}.statement .r{{text-align:center}}.left .s{{font-size:{34 if sq else 44}px;margin-top:{24 if sq else 36}px;line-height:1.55}}.left li{{font-size:{33 if sq else 42}px}}.left .ck li{{padding:{18 if sq else 30}px 0}}
</style></head><body data-template="{layout}" class="{layout} {space}"><img class="bg" src="{bg}">{full}{shade}<div class="in">{logo_html(kit, brand_name, tone)}{
    ('<div class="grow"></div><div class="m">' + main + '</div>') if space == 'bottom' else ('<div class="m">' + main + '</div><div class="grow"></div>')}{foot}</div></body></html>"""
