"""ผูก LINE ของลูกค้ากับแบรนด์ — ระบบจะได้ส่งลิงก์เชื่อมเพจและแจ้งเตือนถึงลูกค้าได้เอง แม้แบรนด์นั้นไม่มีใบเสนอราคาในระบบ

ลำดับ: แอดมินหรือตัวแทนที่ดูแลแบรนด์สร้างลิงก์ → ลูกค้าเปิด กด "ผูก LINE" → LINE Login ยืนยันตัว (ชวนเพิ่มเพื่อน OA ในหน้าเดียวกัน)
→ ส่งการ์ดยืนยัน + การ์ดเชื่อมเพจถ้ายังไม่ได้เชื่อม → แจ้งทีมงาน · หน้าลิงก์เชื่อมเพจ (/connect/k/…) มีปุ่มผูกแบบเดียวกัน

ขอบเขตสิทธิ์: LINE ที่ผูกทางนี้ "รับข้อความ" อย่างเดียว ไม่ได้เข้าบัญชีลูกค้า (สิทธิ์เข้าระบบอยู่ที่ tenant_lines ซึ่งต้องยืนยันรหัสผ่าน)
ลิงก์: รหัสสุ่ม เก็บแฮช + เข้ารหัส · ใช้กับแบรนด์เดียว · 7 วัน · หลายคนในร้านใช้ลิงก์เดียวกันได้ ไม่เกิน MAX คน · สร้างใหม่หรือยกเลิก = ลิงก์เก่าใช้ไม่ได้
ทุกครั้งที่มีคนผูก ทีมงานได้รับแจ้งพร้อมชื่อ LINE และเอาออกได้จากหน้าเชื่อมเพจของแบรนด์
"""
from __future__ import annotations

import datetime as dt
import secrets
from urllib.parse import quote

from . import connect_link as CL, db, wp_client

DAYS = 7
MAX = 10


def on() -> bool:
    from . import line_login, line_oa
    return line_login.on() and line_oa.available()


# ---------------------------------------------------------------- ลิงก์
def url(token: str) -> str:
    return f"{CL._base()}/connect/l/{token}"


def create(brand_id: int, by: str) -> str:
    token = secrets.token_urlsafe(24)
    exp = (dt.datetime.now() + dt.timedelta(days=DAYS)).isoformat(timespec="seconds")
    db.set_brand_line_link(brand_id, CL._hash(token), wp_client.encrypt(token), by, exp)
    return token


def lookup(token: str):
    """แถวของลิงก์ที่ยังใช้ได้ · ผิด/หมดอายุ/ถูกแทน = None"""
    row = db.get_brand_line_link(CL._hash(token)) if token and len(token) <= 80 else None
    return dict(row) if row and row["expires_at"] >= db.now() else None


def resolve(src: str, token: str) -> int | None:
    """ลิงก์นี้ผูกกับแบรนด์ไหน · src: line = ลิงก์ผูก LINE · connect = ลิงก์เชื่อมเพจ"""
    row = lookup(token) if src == "line" else CL.valid(token) if src == "connect" else None
    return row["brand_id"] if row else None


def share_text(brand_name: str, link: str) -> str:
    return (f"ผูก LINE กับแบรนด์ {brand_name} เพื่อรับลิงก์และแจ้งเตือนจากเจอ.AI ในแชตนี้ (ใช้เวลาไม่ถึง 1 นาที)\n\n"
            f"1) กดลิงก์นี้: {link}\n2) กด \"ผูก LINE\" แล้วกดอนุญาต\n3) เพิ่มเพื่อนเจอ.AI ถ้ายังไม่ได้เพิ่ม\n\n"
            f"ลิงก์ใช้ได้ {DAYS} วัน เฉพาะแบรนด์นี้")


def view(brand) -> dict:
    """ข้อมูลหน้าเชื่อมเพจ (แอดมิน/เจ้าของ/ตัวแทน) · ไม่มี LINE userId ในผลลัพธ์"""
    v = {"on": on(), "max": MAX, "days": DAYS, "url": "",
         "people": [{"id": r["id"], "name": r["display_name"] or "LINE", "at": r["created_at"], "reach": not db.line_blocked(r["line_user_id"])} for r in db.brand_lines(brand["id"])]}
    row = db.brand_line_link_of(brand["id"])
    if row and row["expires_at"] >= db.now():
        try:
            v["url"] = url(wp_client.decrypt(row["token_enc"]))
        except Exception:
            return v
        v.update(expires_at=row["expires_at"], opened_at=row["opened_at"], text=share_text(brand["name"], v["url"]))
        v["share"] = CL.share_url(v["text"])
    return v


def add_friend_url() -> str:
    from . import line_oa
    oid = line_oa.oa_id()
    return f"https://line.me/R/ti/p/{quote(oid, safe='')}" if oid else ""


# ---------------------------------------------------------------- ผูก
def link(brand_id: int, who: dict, src: str) -> str:
    """LINE ยืนยันตัวแล้ว → ผูกกับแบรนด์ · คืน ok | add (ยังไม่ได้เพิ่มเพื่อน) | full"""
    from . import pipeline
    uid, brand = who["uid"], db.get_brand(brand_id)
    have = {r["line_user_id"] for r in db.brand_lines(brand_id)}
    if uid not in have and len(have) >= MAX:
        return "full"
    new = db.link_brand_line(brand_id, uid, who["name"], src)
    if new:
        pipeline._spawn(lambda: _tell_team(brand, who["name"]))
    if who["friend"] is False:
        return "add"                                          # ส่งหาคนที่ยังไม่เป็นเพื่อนไม่ได้ → ส่งตอนเพิ่มเพื่อน (on_follow)
    pipeline._spawn(lambda: welcome(brand_id, uid))
    return "ok"


def _tell_team(brand, name: str) -> None:
    from . import pipeline
    msg, path = f"ลูกค้า {brand['name']} ผูก LINE แล้ว" + (f" ({name})" if name else ""), f"/brands/{brand['id']}/channels"
    t = db.get_tenant(brand["tenant_id"])
    if t and not t["is_admin"]:                                # แอดมินได้กระดิ่งจาก alert_admins อยู่แล้ว
        db.add_notification(t["id"], msg, path + "#bline", "success")
    pipeline.alert_admins(msg + " ถ้าไม่ใช่คนของแบรนด์นี้ เอาออกได้ในหน้าเชื่อมเพจ", path, "success")
    for p in db.partners_of_brand(brand["id"]):
        db.log_partner_action(brand["id"], p["id"], "line_linked", "")


def welcome(brand_id: int, uid: str, reply_token: str | None = None) -> bool:
    """การ์ดยืนยัน + การ์ดเชื่อมเพจ (ถ้ายังไม่มีเพจที่เชื่อมอยู่) ครั้งเดียวต่อการผูก · ส่งไม่ผ่าน = คืนสิทธิ์ให้ส่งใหม่ตอนเพิ่มเพื่อน"""
    from . import line_cards, line_oa, social_connect
    brand, row = db.get_brand(brand_id), db.claim_brand_line_welcome(brand_id, uid)
    if not brand or not row:
        return False
    ok, used = False, None
    try:
        msgs = [line_cards.result("ผูก LINE แล้ว", f"จากนี้ลิงก์และแจ้งเตือนของ {brand['name']} จะส่งมาที่แชตนี้")]
        paged = any(c["status"] == "active" for c in db.list_brand_channels(brand_id))
        if row["via"] != "connect" and not paged and social_connect.available()["meta"]:      # มาจากหน้าเชื่อมเพจ = เปิดหน้านั้นอยู่แล้ว ไม่ส่งซ้ำ
            used, cards = CL.for_line(brand, "ระบบ")
            msgs += cards
        ok = bool(reply_token and line_oa.reply_messages(reply_token, msgs)) or line_oa.push_messages(uid, msgs)
        if ok and used:
            CL.mark_sent(used, 1)
    except Exception as e:
        print(f"brand-line · ต้อนรับแบรนด์ {brand_id} ล้ม: {type(e).__name__}")
    finally:
        if not ok:
            db.reset_brand_line_welcome(brand_id, uid)
    return ok


def on_follow(uid: str, reply_token: str | None) -> bool:
    """เพิ่งเพิ่มเพื่อนหลังผูก → ส่งการ์ดที่ค้าง · คืน False = ให้ส่งการ์ดทักทายตามปกติ"""
    sent = False
    for r in db.brand_lines_waiting(uid):
        sent = welcome(r["brand_id"], uid, None if sent else reply_token) or sent
    return sent
