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
    """เปิด LINE ให้เลือกแชตที่จะส่งข้อความนี้ (ใช้เมื่อระบบไม่มี LINE ของลูกค้า)"""
    return "https://line.me/R/share?text=" + quote(text, safe="")


def line_messages(brand_name: str, link: str) -> list[dict]:
    from . import agent_line as L
    steps = [("1", "กดปุ่ม \"เชื่อมเพจ\" ด้านล่าง"), ("2", "ล็อกอิน Facebook ของคุณ แล้วกดอนุญาต"), ("3", "เลือกเพจของแบรนด์ เสร็จแล้ว")]
    rows = [L._box("horizontal", [L._box("vertical", [L._t(n, "xs", L.WHITE, True, align="center")], width="22px", height="22px", cornerRadius="11px",
                                         justifyContent="center", backgroundColor=L.ORANGE, flex=0), L._t(s, "sm", L.TEXT)], spacing="md", alignItems="center")
            for n, s in steps]
    vid = video_url()
    btns = [L._btn("เชื่อมเพจ", L._uri("เชื่อมเพจ", link), main=True)]
    if vid:
        btns.append(L._btn("ดูวิดีโอสอน", L._uri("ดูวิดีโอสอน", f"{link}#video")))
    bubble = {"type": "bubble", "size": "mega",
              "header": L._box("vertical", [L._brand("เชื่อมเพจ"), L._t(brand_name, "xl", L.WHITE, True, margin="lg"),
                                            L._t("ให้เจอ.AI โพสต์ Facebook / Instagram ให้อัตโนมัติ", "sm", L.FAINT, margin="sm")],
                                 backgroundColor=L.INK, paddingAll="20px"),
              "body": L._box("vertical", rows + [L._t(f"ใช้เวลาประมาณ 1 นาที · ลิงก์ใช้ได้ {DAYS} วัน · ระบบโพสต์เฉพาะโพสต์ที่อนุมัติแล้ว และยกเลิกได้ทุกเมื่อ",
                                                     "xs", L.SOFT, margin="md")], spacing="md", paddingAll="18px", backgroundColor=L.CREAM),
              "footer": L._box("horizontal", btns, spacing="sm", paddingAll="14px", paddingTop="4px", backgroundColor=L.CREAM)}
    out = [L._flex(f"เชื่อมเพจ {brand_name} ให้เจอ.AI โพสต์อัตโนมัติ", bubble)]
    pos = poster_url()
    if vid and pos:
        out.append({"type": "video", "originalContentUrl": vid, "previewImageUrl": pos})
    return out


# ---------------------------------------------------------------- ปุ่มเดียว: สร้าง + ส่ง
def send(brand_id: int, by: str) -> dict:
    """สร้างลิงก์ใหม่แล้วส่งเข้า LINE ลูกค้าแบรนด์นี้ทันที (ถ้ามี) · คืนผลให้หน้าจอบอกคนกด
    {"ok", "sent": จำนวนบัญชีที่ส่งถึง, "url", "share": ลิงก์แชร์ LINE, "text", "reason"}"""
    from . import line_oa
    brand = db.get_brand(brand_id)
    if not brand:
        return {"ok": False, "reason": "nobrand"}
    last = db.connect_links_of_brand(brand_id, 1)
    if last and last[0]["sent_via"] == "line" and last[0]["sent_at"] and state(dict(last[0])) == "active" \
            and _now() - _dt.datetime.fromisoformat(last[0]["sent_at"]) < RESEND_GAP:
        return {"ok": False, "reason": "recent", **latest(brand_id)}
    token, row = create(brand_id, by)
    link = url(token)
    text = invite_text(brand["name"], link, video_url())
    targets = db.line_users_of_brand(brand_id) if line_oa.config() else []
    sent = 0
    if targets:
        msgs = line_messages(brand["name"], link)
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
        line_oa.notify_staff(msg, _base() + path)
    except Exception:
        pass
    for p in db.partners_of_brand(brand["id"]):
        try:
            db.log_partner_action(brand["id"], p["id"], "connected", note)
            full = db.get_partner(p["id"])
            uid = full["line_uid"] if full and "line_uid" in full.keys() else None
            if uid:
                from . import line_oa
                line_oa.push(uid, [msg + f"\n{_base()}/agent/{full['token']}/care/{brand['id']}"])
        except Exception:
            pass
