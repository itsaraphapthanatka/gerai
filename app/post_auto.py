"""อนุมัติโพสต์นอกเว็บอัตโนมัติ ต่อแบรนด์ (รอบ 3 ของคลังภาพแบรนด์)

เปิดได้เมื่อไว้ใจแล้ว: คนอนุมัติเองและระบบโพสต์สำเร็จครบ NEED โพสต์ + มีภาพอนุมัติในคลังครบ MIN_ART ภาพ + เพจยังเชื่อมอยู่
เปิดแล้ว: โพสต์ใหม่ที่ผ่านทุกข้อตรวจ → อนุมัติเอง แจ้งเจ้าของ และรออย่างน้อย NOTICE ก่อนโพสต์ (มีเวลากดยกเลิก)
ไม่ผ่านข้อใดข้อหนึ่ง = ค้างรอคน พร้อมเหตุผล · ตรวจซ้ำอีกครั้งตอนจะโพสต์จริง (ข้อมูลแบรนด์/ภาพ/ลิงก์อาจเปลี่ยนไปแล้ว)
ปิดเอง: คนยกเลิกโพสต์ที่ระบบอนุมัติ CANCELS ครั้ง · เปลี่ยนหรือยกเลิกเพจที่เชื่อม (app/db.py)
คนยกเลิกอนุมัติ หรือโพสต์เคยล้ม → ระบบไม่อนุมัติโพสต์นั้นซ้ำ ต้องให้คนกด
"""
from __future__ import annotations

import datetime as _dt
import json
import re

from . import db, offsite_content as oc

NEED = 3                                   # โพสต์ที่คนอนุมัติแล้วออกจริง ก่อนเปิดได้
MIN_ART = 3                                # ภาพอนุมัติขั้นต่ำ (น้อยกว่านี้ภาพซ้ำติดกัน)
CANCELS = 2
NOTICE = _dt.timedelta(hours=24)
RECHECK = _dt.timedelta(hours=6)           # โพสต์ที่ค้างอยู่ ตรวจใหม่ทุกกี่ชั่วโมง
SAME = .6                                  # ข้อความคล้ายโพสต์ก่อนหน้าเกินนี้ = ซ้ำ
BY = "auto"

# เหตุผลที่ค้าง (เก็บเป็นรหัส แปลตอนแสดง)
WHY = {
    "template": "AI เขียนไม่ผ่านกติกา จึงเป็นข้อความแม่แบบ",
    "short": "ข้อความสั้นเกินไป",
    "forbidden": "มีคำการันตีผล",
    "competitor": "มีชื่อคู่แข่ง",
    "numbers": "มีตัวเลขที่ไม่พบในข้อมูลแบรนด์",
    "link": "ลิงก์กลับเว็บหายไป",
    "site": "ลิงก์ไม่ใช่เว็บของแบรนด์",
    "dead": "เปิดลิงก์ในโพสต์ไม่ได้",
    "claim": "มีคำอ้างที่ต้องให้คนตรวจ เช่น ดีที่สุด รักษา ลดราคา",
    "same": "ข้อความคล้ายโพสต์ก่อนหน้ามาก",
    "art": "ยังไม่มีภาพอนุมัติที่ใช้กับโพสต์นี้ได้",
    "channel": "ยังไม่เคยมีโพสต์ที่คนอนุมัติในช่องทางนี้",
    "failed": "โพสต์นี้เคยโพสต์ไม่สำเร็จ",
    "cancelled": "คนยกเลิกการอนุมัติไว้",
}
STICKY = ("failed", "cancelled")           # ตรวจใหม่กี่รอบก็ไม่อนุมัติเอง

_CLAIM = re.compile(r"ดีที่สุด|ถูกที่สุด|อันดับ\s*(?:1|หนึ่ง)|เบอร์\s*(?:1|หนึ่ง)|ที่\s*1\s*(?:ของ|ใน)|เจ้าเดียว|รายเดียว|เห็นผล|หายขาด|รักษา(?!ความ|การ|สภาพ|ระดับ|เวลา)"
                    r"|ปลอดภัย\s*100|ไม่มีผลข้างเคียง|กำไร|ผลตอบแทน|ลดราคา|ส่วนลด|ลด\s*\d|โปรโมชั?่น|แจกฟรี|วันนี้เท่านั้น|number\s*one|no\.?\s*1\b|\bbest\b|\bcure", re.I)


def LINK_OK(url: str) -> bool:
    """เปิดหน้าได้จริง (เทสต์แทนฟังก์ชันนี้)"""
    from . import netguard
    try:
        return netguard.get(url, follow_redirects=True, timeout=8, headers={"User-Agent": "Mozilla/5.0 (compatible; JeraiBot)"}).status_code < 400
    except Exception:
        return False


# ---------------------------------------------------------------- สถานะต่อแบรนด์
def conf(brand) -> dict | None:
    """ตั้งค่าที่เปิดไว้ {by, at, cancels} · None = ปิด"""
    try:
        return json.loads(brand["post_auto"]) if brand["post_auto"] else None
    except Exception:
        return None


def is_auto(post) -> bool:
    return post["status"] == "approved" and post["approved_by"] == BY


def proven(brand_id: int) -> dict[str, int]:
    """ช่องทางที่ยังเชื่อมอยู่ → จำนวนโพสต์ที่คนอนุมัติแล้วระบบโพสต์สำเร็จ"""
    from . import social_connect as SC
    out = {ch: 0 for ch in SC.active_channels(brand_id)}
    for p in db.list_offsite_posts(brand_id, "posted"):
        if p["channel"] in out and p["approved_by"] and p["approved_by"] != BY:
            out[p["channel"]] += 1
    return out


def status(brand) -> dict:
    """ข้อมูลสำหรับหน้าโพสต์นอกเว็บ"""
    from . import brand_art as BA
    ok = proven(brand["id"])
    posts, arts = sum(ok.values()), len(BA.rows(brand["id"], "approved"))
    return {"on": conf(brand), "connected": bool(ok), "posts": min(posts, NEED), "need": NEED, "arts": min(arts, MIN_ART), "min_art": MIN_ART,
            "ready": bool(ok) and posts >= NEED and arts >= MIN_ART, "hours": int(NOTICE.total_seconds() // 3600), "cancels": CANCELS, "why": WHY}


def turn_on(brand, by: str) -> bool:
    if not status(brand)["ready"]:
        return False
    db.set_post_auto(brand["id"], json.dumps({"by": by, "at": db.now(), "cancels": 0}, ensure_ascii=False))
    return True


def turn_off(brand_id: int) -> None:
    """ปิด · โพสต์ที่ระบบอนุมัติไว้และยังไม่โพสต์ กลับไปรอคน"""
    db.set_post_auto(brand_id, None)


def cancelled(post) -> bool:
    """คนกดยกเลิกอนุมัติ: จำไว้ว่าห้ามอนุมัติเองซ้ำ · ยกเลิกโพสต์ที่ระบบอนุมัติครบ CANCELS ครั้ง = ปิดทั้งแบรนด์ (คืน True)"""
    auto = is_auto(post)
    db.unapprove_offsite_post(post["id"])
    db.hold_offsite_post(post["id"], "cancelled")
    brand = db.get_brand(post["brand_id"])
    c = conf(brand)
    if not auto or not c:
        return False
    c["cancels"] = int(c.get("cancels") or 0) + 1
    if c["cancels"] < CANCELS:
        db.set_post_auto(brand["id"], json.dumps(c, ensure_ascii=False))
        return False
    turn_off(brand["id"])
    _tell(brand, f"⏸️ {brand['name']}: ปิดอนุมัติอัตโนมัติแล้ว เพราะมีการยกเลิกโพสต์ที่ระบบอนุมัติ {CANCELS} ครั้ง", "")
    return True


# ---------------------------------------------------------------- ตรวจโพสต์
def _shingles(s: str) -> set:
    s = re.sub(r"https?://\S+|#\S+|\s+|[^\w\u0e00-\u0e7f]", "", s or "").lower()
    return {s[i:i + 5] for i in range(len(s) - 4)}


def _host(u: str) -> str:
    from .citation_types import host_of
    return re.sub(r"^www\.", "", (host_of(u or "") or "").lower())


def _context(brand) -> tuple[str, list]:
    """(ข้อมูลจริงของแบรนด์ ชุดเดียวกับที่ใช้เขียน, คู่แข่ง)"""
    from .main import brand_channel_plan
    return f"{brand['facts'] or ''}\n{(brand['site_context'] or '')[:2000]}", brand_channel_plan(brand["id"])[0]["profile"]["competitors"]


def problems(brand, post, ctx=None, net: bool = True) -> list[str]:
    """ข้อที่ไม่ผ่าน (ว่าง = อนุมัติเองได้) · ตรวจของถูกก่อน เปิดลิงก์จริงเป็นข้อสุดท้าย"""
    from . import brand_art as BA
    if post["auto_hold"] in STICKY:
        return [post["auto_hold"]]
    if post["error"]:
        return ["failed"]
    if post["source"] == "template":
        return ["template"]
    facts, rivals = ctx or _context(brand)
    text, link = post["text"] or "", post["link"] or ""
    bad = oc.check(text, "\n".join([facts, post["question"] or "", brand["name"] or "", link]), rivals, link)
    if not link and "link" not in bad:
        bad.append("link")
    own = _host(brand["domain"] if "//" in (brand["domain"] or "") else "https://" + (brand["domain"] or ""))
    links = set(re.findall(r"https?://[^\s<>\"')]+", text)) | ({link} if link else set())
    if any(not own or not (_host(u) == own or _host(u).endswith("." + own)) for u in links):
        bad.append("site")
    if _CLAIM.search(re.sub(r"https?://\S+", "", text)):
        bad.append("claim")
    me = _shingles(text)
    for o in db.list_offsite_posts(brand["id"]):
        if o["id"] != post["id"] and o["status"] in ("posted", "approved"):
            them = _shingles(o["text"])
            if me and them and len(me & them) / len(me | them) >= SAME:
                bad.append("same")
                break
    art = BA.assign(brand, post)
    if not art or not (BA.DIR / art["file"]).is_file():
        bad.append("art")
    if not bad and net and not LINK_OK(link):
        bad.append("dead")
    return bad


def slot(brand_id: int, due_at: str | None, now: _dt.datetime, skip: int = 0) -> str:
    """เวลาโพสต์: ไม่เร็วกว่า NOTICE จากตอนนี้ และห่างโพสต์อื่นของแบรนด์ GAP_DAYS วัน"""
    def at(v):
        try:
            return _dt.datetime.fromisoformat((v or "")[:19])
        except ValueError:
            return None
    first = now + NOTICE
    when = at(due_at)
    if not when or when < first:
        when = first.replace(hour=11, minute=0, second=0, microsecond=0)
        if when < first:
            when += _dt.timedelta(days=1)
    busy = [at(p["due_at"]) for p in db.list_offsite_posts(brand_id, "approved") if p["id"] != skip]
    busy += [at(p["posted_at"]) for p in db.list_offsite_posts(brand_id, "posted")]
    gap = {b.date() for b in busy if b}
    while any(abs((when.date() - d).days) < oc.GAP_DAYS for d in gap):
        when += _dt.timedelta(days=1)
    return when.isoformat(timespec="seconds")


# ---------------------------------------------------------------- รอบทำงาน (เรียกจากเธรด social-publish ทุกนาที)
def _tell(brand, msg: str, anchor: str) -> None:
    """แจ้งเจ้าของแบรนด์และทีมงาน (เจ้าของเป็นทีมงานอยู่แล้ว = ครั้งเดียว)"""
    link = f"/brands/{brand['id']}/offsite{anchor}"
    t = db.get_tenant(brand["tenant_id"])
    if t and not t["is_admin"]:
        db.add_notification(brand["tenant_id"], msg, link, "offsite")
    db.notify_admins(msg, link, "offsite")


def sweep(now: _dt.datetime | None = None, limit: int = 5) -> dict:
    now = now or _dt.datetime.now()
    done = {"approved": 0, "held": 0}
    for brand in db.post_auto_brands():
        ok = [ch for ch, n in proven(brand["id"]).items() if n]
        old = (now - RECHECK).isoformat(timespec="seconds")
        todo = [p for p in db.list_offsite_posts(brand["id"], "ready")
                if p["auto_hold"] not in STICKY and (not p["auto_at"] or p["auto_at"] <= old)][:limit]
        if not todo:
            continue
        ctx, yes, no = _context(brand), [], []
        for p in todo:
            ch = p["channel"] if p["channel"] in ok else ok[0] if ok else None
            bad = problems(brand, p, ctx) if ch else ["channel"]
            if bad:
                if p["auto_hold"] != ",".join(bad):                     # เหตุผลเดิม = ไม่แจ้งซ้ำ
                    no.append(p)
                db.hold_offsite_post(p["id"], ",".join(bad), now.isoformat(timespec="seconds"))
                continue
            due = slot(brand["id"], p["due_at"], now, p["id"])
            if db.auto_approve_offsite_post(p["id"], ch, BY, due):
                yes.append((p, due))
        if yes:
            p, due = yes[0]
            _tell(brand, f"🤖 {brand['name']}: ระบบอนุมัติ {len(yes)} โพสต์แล้ว จะโพสต์ {due[:16].replace('T', ' ')} ไม่ต้องการให้กดยกเลิกก่อนเวลานี้", f"#p{p['id']}")
        if no:
            _tell(brand, f"✋ {brand['name']}: มี {len(no)} โพสต์ที่ระบบไม่กล้าอนุมัติเอง รอคนตรวจ", f"#p{no[0]['id']}")
        done["approved"] += len(yes)
        done["held"] += len(no)
    return done


def before_publish(brand, post) -> str:
    """ตรวจซ้ำก่อนโพสต์จริง เฉพาะโพสต์ที่ระบบอนุมัติ · คืนรหัสเหตุผลที่ต้องหยุด ("" = โพสต์ได้)"""
    if post["approved_by"] != BY:
        return ""
    if not conf(brand):
        return "cancelled"
    return ",".join(problems(brand, post))


def stop(brand, post, why: str) -> None:
    db.unapprove_offsite_post(post["id"])
    db.hold_offsite_post(post["id"], why)
    _tell(brand, f"✋ {brand['name']}: ระบบหยุดโพสต์ที่ตั้งเวลาไว้ เพราะตรวจซ้ำแล้วไม่ผ่าน รอคนตรวจ", f"#p{post['id']}")
