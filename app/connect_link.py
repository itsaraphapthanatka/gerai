"""ลิงก์เชื่อมเพจ: ส่งให้ลูกค้าเจ้าของเพจกดเชื่อมเอง ไม่ต้องล็อกอินเจอ.AI

ลำดับ: แอดมินหรือตัวแทนที่ดูแลแบรนด์กดปุ่มเดียว → ระบบสร้างลิงก์ → ส่งเข้า LINE ของลูกค้าแบรนด์นั้น (การ์ด + วิดีโอสอน)
→ ลูกค้าเปิดลิงก์ → กดเชื่อม Facebook/Google → อนุญาต → เลือกเพจ → ระบบแจ้งแอดมินและตัวแทนที่ดูแล
ไม่มี LINE ของลูกค้า = ได้ลิงก์ + ปุ่มแชร์ทาง LINE ไปส่งเอง

ความปลอดภัย: รหัสสุ่ม 32 ตัว · เก็บแฮช (หาเร็ว) + เข้ารหัส (แสดงซ้ำให้คนสร้าง) · ใช้ได้กับแบรนด์เดียว · อายุ 7 วัน
· เชื่อมสำเร็จแล้วปิดใน 2 ชั่วโมง (พอให้เชื่อม Google ต่อ) · สร้างลิงก์ใหม่ = ลิงก์เก่าของแบรนด์ใช้ไม่ได้ · ยกเลิกได้
· หน้าลิงก์ไม่แสดงข้อมูลอื่นของแบรนด์นอกจากชื่อและช่องทางที่เชื่อมแล้ว
"""
from __future__ import annotations
import datetime as _dt
import hashlib
import os
import secrets
from urllib.parse import quote

from . import db, wp_client

DAYS = 7
AFTER_USE = _dt.timedelta(hours=2)
RESEND_GAP = _dt.timedelta(minutes=10)          # กันกดส่งซ้ำรัว ๆ เข้า LINE ลูกค้า
VIDEO = "static/guide/connect-page.mp4"         # วิดีโอสอนลูกค้า (ไม่มีไฟล์ = ไม่แนบวิดีโอ)
POSTER = "static/guide/connect-page.jpg"
APP_DIR = os.path.dirname(os.path.abspath(__file__))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> _dt.datetime:
    return _dt.datetime.now()


def _base() -> str:
    from . import site_url
    return site_url.base().rstrip("/")


def url(token: str) -> str:
    return f"{_base()}/connect/k/{token}"


def video_url() -> str | None:
    return f"{_base()}/{VIDEO}" if os.path.exists(os.path.join(APP_DIR, VIDEO)) else None


def poster_url() -> str | None:
    return f"{_base()}/{POSTER}" if os.path.exists(os.path.join(APP_DIR, POSTER)) else None


# ---------------------------------------------------------------- สร้าง / ตรวจ
def create(brand_id: int, by: str) -> tuple[str, dict]:
    """ลิงก์ใหม่ของแบรนด์ (ลิงก์เก่าที่ยังเปิดอยู่ถูกยกเลิก) → (รหัส, แถว)"""
    token = secrets.token_urlsafe(24)
    exp = (_now() + _dt.timedelta(days=DAYS)).isoformat(timespec="seconds")
    lid = db.add_connect_link(brand_id, _hash(token), wp_client.encrypt(token), by, exp)
    db.revoke_connect_links(brand_id, except_id=lid)
    return token, dict(db.get_connect_link(_hash(token)))


def state(row) -> str:
    """active · used (เชื่อมแล้ว ยังเปิดอยู่) · expired · revoked"""
    if not row:
        return "missing"
    if row["revoked_at"]:
        return "revoked"
    if _now() > _dt.datetime.fromisoformat(row["expires_at"]):
        return "expired"
    return "used" if row["used_at"] else "active"


def lookup(token: str):
    """แถวของรหัส (ไม่ว่าสถานะไหน) · รหัสแปลก ๆ = None"""
    if not token or len(token) > 80:
        return None
    row = db.get_connect_link(_hash(token))
    return dict(row) if row else None


def valid(token: str, brand_id: int | None = None):
    row = lookup(token)
    if state(row) not in ("active", "used"):
        return None
    if brand_id is not None and row["brand_id"] != brand_id:
        return None
    return row


def opened(row) -> None:
    if row and not row["opened_at"]:
        db.update_connect_link(row["id"], opened_at=db.now())


def latest(brand_id: int) -> dict | None:
    """ลิงก์ล่าสุดของแบรนด์ + สถานะ + URL (สำหรับหน้าแอดมิน/ตัวแทน)"""
    rows = db.connect_links_of_brand(brand_id, 1)
    if not rows:
        return None
    r = dict(rows[0])
    r["state"] = state(r)
    try:
        r["url"] = url(wp_client.decrypt(r["token_enc"])) if r["state"] in ("active", "used") else ""
    except Exception:
        r["url"] = ""
    r.pop("token_enc", None)
    r.pop("token_hash", None)
    return r


# ---------------------------------------------------------------- ข้อความที่ส่ง
def invite_text(brand_name: str, link: str, video: str | None) -> str:
    t = (f"เชื่อมเพจ {brand_name} ให้เจอ.AI โพสต์ให้อัตโนมัติ (ใช้เวลาประมาณ 1 นาที)\n\n"
         f"1) กดลิงก์นี้: {link}\n2) กด \"เชื่อม Facebook\" แล้วล็อกอิน Facebook ของคุณ\n3) กดอนุญาต แล้วเลือกเพจของแบรนด์\n\n"
         f"ระบบโพสต์เฉพาะโพสต์ที่อนุมัติแล้ว ไม่อ่านข้อความส่วนตัว และยกเลิกการเชื่อมได้ทุกเมื่อ · ลิงก์ใช้ได้ {DAYS} วัน")
    if video:
        t += f"\n\nวิดีโอสอนทีละขั้น: {video}"
    return t


def share_url(text: str) -> str:
    """เปิด LINE ให้เลือกแชตที่จะส่งข้อความนี้ (ใช้เมื่อระบบไม่มี LINE ของลูกค้า) · เฉพาะมือถือ บนคอมใช้ _line_share.html"""
    return "https://line.me/R/share?text=" + quote(text, safe="")


def line_messages(brand_name: str, link: str, days: int = DAYS, expired: str = "") -> list[dict]:
    """expired = ชื่อช่องทางที่การเชื่อมหมดอายุ (ชวนเชื่อมใหม่แทนการชวนครั้งแรก)"""
    from . import line_cards
    vid = video_url()
    out = [line_cards.connect_invite(brand_name, link, f"{link}#video" if vid else "", days, expired)]
    pos = poster_url()
    if vid and pos:
        out.append({"type": "video", "originalContentUrl": vid, "previewImageUrl": pos})
    return out


def for_line(brand, by: str) -> tuple[dict, list[dict]]:
    """ลิงก์ที่ลูกค้าถืออยู่ยังใช้ได้ = ใช้ลิงก์เดิม (ไม่ทำให้ลิงก์ที่ส่งไปแล้วเสีย) ไม่งั้นสร้างใหม่ → (แถว, ข้อความ LINE)"""
    r = latest(brand["id"])
    left = (_dt.datetime.fromisoformat(r["expires_at"]) - _now()).days if r and r["state"] == "active" and r["url"] else 0
    if left < 1:
        token, r = create(brand["id"], by)
        r["url"], left = url(token), DAYS
    return r, line_messages(brand["name"], r["url"], left)


def mark_sent(row: dict, n: int) -> None:
    db.update_connect_link(row["id"], sent_at=db.now(), sent_via="line", sent_count=(row.get("sent_count") or 0) + n)


def channel_expired(brand, label: str) -> bool:
    """การเชื่อมเพจใช้ไม่ได้แล้ว → ส่งลิงก์เชื่อมใหม่เข้า LINE ลูกค้าที่ผูกไว้ · ไม่มี LINE = ไม่สร้างลิงก์ทิ้งไว้"""
    from . import line_oa
    if not line_oa.config() or not db.line_users_of_brand(brand["id"]):
        return False
    return bool(send(brand["id"], "ระบบ", label).get("sent"))


# ---------------------------------------------------------------- ปุ่มเดียว: สร้าง + ส่ง
def send(brand_id: int, by: str, expired: str = "") -> dict:
    """สร้างลิงก์ใหม่แล้วส่งเข้า LINE ลูกค้าแบรนด์นี้ทันที (ถ้ามี) · คืนผลให้หน้าจอบอกคนกด
    {"ok", "sent": จำนวนบัญชีที่ส่งถึง, "url", "share": ลิงก์แชร์ LINE, "text", "reason"}"""
    from . import line_oa
    brand = db.get_brand(brand_id)
    if not brand:
        return {"ok": False, "reason": "nobrand"}
    last = db.connect_links_of_brand(brand_id, 1)
    if not expired and last and last[0]["sent_via"] == "line" and last[0]["sent_at"] and state(dict(last[0])) == "active" \
            and _now() - _dt.datetime.fromisoformat(last[0]["sent_at"]) < RESEND_GAP:
        return {"ok": False, "reason": "recent", **latest(brand_id)}
    token, row = create(brand_id, by)
    link = url(token)
    text = invite_text(brand["name"], link, video_url())
    targets = db.line_users_of_brand(brand_id) if line_oa.config() else []
    sent = 0
    if targets:
        msgs = line_messages(brand["name"], link, expired=expired)
        for uid in targets:
            try:
                if line_oa.push_messages(uid, msgs):
                    sent += 1
            except Exception as e:
                print(f"connect-link · ส่ง LINE แบรนด์ {brand_id} ล้ม: {type(e).__name__}")
    db.update_connect_link(row["id"], sent_at=db.now() if sent else None, sent_via="line" if sent else "copy", sent_count=sent)
    return {"ok": True, "sent": sent, "url": link, "share": share_url(text), "text": text, "reason": "" if sent else ("noline" if not targets else "linefail")}


def revoke(brand_id: int) -> int:
    return db.revoke_connect_links(brand_id)


# ---------------------------------------------------------------- เชื่อมสำเร็จ
def _done_card(brand: str, note: str, url: str) -> dict:
    from . import line_cards as LC
    return LC.event("เชื่อมเพจ", "ลูกค้าเชื่อมเพจแล้ว", tone="green", who=brand, body=f"{note} · โพสต์ที่อนุมัติจะออกอัตโนมัติ", buttons=[LC.btn_url("เปิดแบรนด์", LC.open_url(url), True, "green")])


def connected(row, note: str) -> None:
    """ลูกค้าเชื่อมผ่านลิงก์สำเร็จ: ปิดลิงก์ใน 2 ชั่วโมง · แจ้งเจ้าของบัญชี ทีมงาน และตัวแทนที่ดูแลแบรนด์"""
    exp = min(_dt.datetime.fromisoformat(row["expires_at"]), _now() + AFTER_USE).isoformat(timespec="seconds")
    db.update_connect_link(row["id"], used_at=db.now(), used_note=((row.get("used_note") or "") + " · " + note).strip(" ·")[:300], expires_at=exp)
    brand = db.get_brand(row["brand_id"])
    if not brand:
        return
    msg = f"ลูกค้า {brand['name']} {note} ผ่านลิงก์เชื่อมเพจ — โพสต์ที่อนุมัติจะออกอัตโนมัติ"
    path = f"/brands/{brand['id']}/channels"
    try:
        db.add_notification(brand["tenant_id"], msg, path, "success")
    except Exception:
        pass
    try:
        from . import line_oa
        line_oa.notify_staff(f"{msg}\n{_base()}{path}", path, [_done_card(brand["name"], note, _base() + path)])
    except Exception:
        pass
    for p in db.partners_of_brand(brand["id"]):
        try:
            db.log_partner_action(brand["id"], p["id"], "connected", note)
            full = db.get_partner(p["id"])
            uid = full["line_uid"] if full and "line_uid" in full.keys() else None
            if uid:
                from . import line_oa
                care = f"{_base()}/agent/{full['token']}/care/{brand['id']}"
                if not line_oa.push_messages(uid, [_done_card(brand["name"], note, care)]):
                    line_oa.push(uid, [f"{msg}\n{care}"])
        except Exception:
            pass
