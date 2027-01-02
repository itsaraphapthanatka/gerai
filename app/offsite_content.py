"""โพสต์นอกเว็บของแบรนด์ลูกค้า (ระยะ 4) — เขียนแคปชันตามแผนช่องทาง แล้วเข้าคิว "พร้อมโพสต์"

ตอนนี้ (ก่อน Meta / Google อนุมัติสิทธิ์โพสต์แทนลูกค้า) = โหมดคัดลอกไปโพสต์เอง:
  ระบบเขียน → แจ้งเตือน → ลูกค้าคัดลอกไปโพสต์ → วางลิงก์โพสต์กลับมา → ลิงก์นั้นนับเป็น "อ้างเรา"
เขียนจาก: การ์ดรูปแบบโซเชียล (ระยะ 3) + facts ที่ลูกค้ากรอก + เนื้อหาเว็บจริง + คำถามเป้าหมาย + บทความของเราที่ตอบคำถามนั้น
กฎ (ผิด = ใช้แม่แบบแทน): ห้ามคำการันตี · ห้ามเอ่ยชื่อคู่แข่ง · ห้ามตัวเลขที่ไม่มีในข้อมูลจริง · ลิงก์กลับเว็บลูกค้าต้องอยู่ครบ
ฟังก์ชันไม่ยิงเน็ต ไม่แตะ DB (ยกเว้น llm ที่ส่งเข้ามา) — เทสต์ได้ตรง ๆ
"""
from __future__ import annotations

import datetime
import json
import math
import re

CHANNELS = {"facebook": "Facebook", "instagram": "Instagram", "gbp": "Google Business Profile", "line": "LINE OA"}
DEFAULT_CHANNEL = "facebook"
STATUSES = ("ready", "posted", "skipped")
GAP_DAYS = 2                  # เว้นระยะระหว่างโพสต์ (กันโพสต์ถี่จน Facebook ลดการมองเห็น)
WINDOW_DAYS = 28
MAX_CHARS = {"facebook": 1200, "instagram": 1500, "gbp": 1400, "line": 450}


def forbidden(text: str) -> bool:
    from .execs import FORBIDDEN
    return bool(FORBIDDEN.search(text or ""))


def _nums_in(s: str) -> set:
    return set(re.findall(r"\d[\d,\.]*\d|\d", s or ""))


def _norm_num(n: str) -> str:
    return n.replace(",", "").rstrip(".")


def new_numbers(text: str, sources: str) -> set:
    """ตัวเลขในแคปชันที่ไม่มีในข้อมูลจริงเลย (กันแต่งราคา/สถิติ) — ปี/เลขหลักเดียวไม่นับ"""
    have = {_norm_num(n) for n in _nums_in(sources)}
    out = set()
    for n in _nums_in(text):
        k = _norm_num(n)
        if len(k) <= 1 or k in have or re.fullmatch(r"(19|20|25)\d\d", k):
            continue
        out.add(k)
    return out


def mentions(text: str, competitors) -> list:
    """ชื่อคู่แข่งที่หลุดมาในแคปชัน (เทียบทั้งโดเมนและชื่อหน้าโดเมน)"""
    low = (text or "").lower()
    hits = []
    for d in competitors or []:
        d = d.lower().strip()
        name = d.split(".")[0]
        if d and (d in low or (len(name) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", low))):
            hits.append(d)
    return hits


def check(text: str, sources: str, competitors, link: str) -> list:
    """ปัญหาของแคปชัน (ว่าง = ผ่าน)"""
    bad = []
    if len((text or "").strip()) < 40:
        bad.append("short")
    if forbidden(text):
        bad.append("forbidden")
    if mentions(text, competitors):
        bad.append("competitor")
    if new_numbers(text, sources):
        bad.append("numbers")
    if link and link not in text:
        bad.append("link")
    return bad


def template(brand_name: str, question: str, link: str, channel: str = DEFAULT_CHANNEL) -> str:
    """แคปชันสำรองที่ไม่แต่งอะไรเลย — ใช้เมื่อ AI ล้มหรือเขียนผิดกติกา"""
    q = question.strip().rstrip("?？")
    return (f"❓ {q}?\n\n{brand_name} สรุปคำตอบไว้ให้แล้ว อ่านต่อได้ที่ลิงก์นี้ 👇\n{link}"
            + ("" if channel == "line" else "\n\n#" + re.sub(r"\s+", "", brand_name)[:30]))


_PROMPT = """เขียนแคปชันโพสต์ {channel} ของธุรกิจ "{name}" ภาษาไทย ไม่เกิน {limit} ตัวอักษร
หัวข้อ = ตอบคำถามที่ลูกค้าถาม AI: "{question}"

ใช้ได้เฉพาะข้อเท็จจริงต่อไปนี้ (ห้ามเพิ่มราคา ตัวเลข สถิติ หรือผลลัพธ์ที่ไม่มีในนี้):
{facts}

{style}
กติกา: ห้ามคำว่า การันตี/รับประกันผล · ห้ามเอ่ยชื่อบริษัทหรือแบรนด์อื่น · ห้ามบอกว่าดีที่สุด/อันดับ 1 ถ้าไม่มีในข้อเท็จจริง
ใส่ลิงก์นี้ตรงตัวในโพสต์: {link}
ตอบเป็น JSON: {{"text": "แคปชันทั้งหมด"}}"""


def style_text(card: dict | None) -> str:
    """แนวการเขียนจากการ์ดรูปแบบโซเชียล (ระยะ 3) — ไม่มีการ์ด = ว่าง"""
    if not card or card.get("skipped"):
        return ""
    st, sy = card.get("stats") or {}, card.get("style") or {}
    lines = ["โพสต์ที่ AI อ้างบ่อยในตลาดนี้เขียนแบบนี้ (เขียนตามแนว ห้ามลอก):"]
    if st.get("words"):
        lines.append(f"- ยาวประมาณ {st['words']} คำ" + (f" · แฮชแท็ก {st['hashtags']} อัน" if st.get("hashtags") else ""))
    if sy.get("structure"):
        lines.append("- ลำดับ: " + " → ".join(sy["structure"]))
    if sy.get("info"):
        lines.append("- ใส่ข้อมูล: " + ", ".join(sy["info"]))
    if sy.get("opening"):
        lines.append("- เปิดเรื่อง: " + sy["opening"])
    if sy.get("tone"):
        lines.append("- น้ำเสียง: " + sy["tone"])
    return "\n".join(lines) if len(lines) > 1 else ""


def write(brand: dict, question: str, link: str, facts: str, card: dict | None = None,
          competitors=(), channel: str = DEFAULT_CHANNEL, llm=None) -> dict:
    """แคปชันหนึ่งโพสต์ → {text, source: llm|template, problems}"""
    name = brand.get("name") or ""
    limit = MAX_CHARS.get(channel, 1200)
    sources = "\n".join([facts or "", question, name, link])
    fallback = {"text": template(name, question, link, channel), "source": "template", "problems": []}
    if llm is None:
        from . import ai_client
        llm = lambda msgs: ai_client.chat_for("marketing", msgs, max_tokens=900, json_mode=True)
    try:
        raw = llm([{"role": "user", "content": _PROMPT.format(
            channel=CHANNELS.get(channel, channel), name=name, limit=limit, question=question,
            facts=(facts or "-").strip()[:3000], style=style_text(card), link=link)}])
        m = re.search(r"\{[\s\S]*\}", raw or "")
        text = str((json.loads(m.group(0)) if m else {}).get("text") or "").strip()[:limit + 200]
    except Exception:
        return fallback
    if text and link not in text:
        text += f"\n\n{link}"
    bad = check(text, sources, competitors, link)
    if bad:
        return {**fallback, "problems": bad}
    return {"text": text, "source": "llm", "problems": []}


def wanted(plan: dict) -> int:
    """จำนวนโพสต์โซเชียลของเดือนตามแผน (ระยะ 2) · ไม่มีแผน = 0"""
    if not plan or not plan.get("ready"):
        return 0
    return sum(c["pieces"] for c in plan.get("channels") or [] if c.get("key") == "social")


def to_make(plan: dict, made_in_window: int, weeks: int = 4) -> int:
    """ทำกี่โพสต์รอบนี้: ของเดือน ÷ 4 สัปดาห์ (ปัดขึ้น) แต่ไม่เกินที่เหลือของเดือน"""
    month = wanted(plan)
    left = max(0, month - made_in_window)
    return min(left, math.ceil(month / weeks)) if month else 0


def pick_questions(plan: dict, done: set, n: int) -> list:
    """คำถามที่ AI ใช้โซเชียลตอบตอนไม่มีเรามากสุด และยังไม่เคยโพสต์"""
    social = next((c for c in plan.get("channels") or [] if c.get("key") == "social"), None) if plan else None
    qs = [q["question"] for q in (social or {}).get("questions") or [] if q["question"] not in done]
    return qs[:n]


def schedule(n: int, start: datetime.datetime, last_due: str | None = None) -> list:
    """วันที่ควรโพสต์: เว้น GAP_DAYS วันต่อโพสต์ ต่อจากโพสต์ล่าสุดที่ยังรออยู่ · เวลา 11:00"""
    base = start
    if last_due:
        try:
            base = max(start, datetime.datetime.fromisoformat(last_due[:19]) + datetime.timedelta(days=GAP_DAYS))
        except Exception:
            pass
    base = base.replace(hour=11, minute=0, second=0, microsecond=0)
    return [(base + datetime.timedelta(days=GAP_DAYS * i)).isoformat(timespec="seconds") for i in range(n)]


# path ที่ระบุโพสต์ด้วย query (?story_fbid=…) — ตัด query แล้วจะกลายเป็นทุกโพสต์ในโลก ห้ามรับ
_GENERIC_PATHS = {"permalink.php", "story.php", "photo.php", "photo", "profile.php", "watch", "maps", "search", "share"}


def valid_post_url(url: str, channel: str) -> bool:
    """ลิงก์โพสต์ที่ลูกค้าวางกลับมา ต้องเป็นโดเมนของช่องทางนั้น และระบุโพสต์ได้โดยไม่ต้องพึ่ง query"""
    from .citation_types import host_of, _norm_url
    h = host_of(url or "") or ""
    path = _norm_url(url or "").partition("/")[2]
    if not path or path in _GENERIC_PATHS or path.split("/")[0] in ("permalink.php", "story.php", "photo.php", "profile.php"):
        return False
    ok = {"facebook": ("facebook.com", "fb.com", "fb.watch"), "instagram": ("instagram.com",),
          "gbp": ("google.com", "g.page", "maps.app.goo.gl", "goo.gl"), "line": ("line.me", "lin.ee")}.get(channel, ())
    return bool(re.match(r"https?://", url or "")) and any(h == d or h.endswith("." + d) for d in ok)
