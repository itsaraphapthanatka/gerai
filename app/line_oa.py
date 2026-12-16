"""LINE Messaging API (เฟส 2) — ช่องทางที่ลูกค้าทักเข้ามาเอง + แจ้งเตือนเจ้าของ
ลูกค้าส่งที่อยู่เว็บมาในแชต → ระบบตรวจฟรีแล้วส่งผลกลับ (ลูกค้าเป้าหมายแหล่ง "line") · เจ้าของผูกบัญชีด้วยรหัส 6 หลักจากหน้าตั้งค่า
แล้วรับสรุปเช้า/lead ใหม่/ข้อเสนอรอทาง LINE · คีย์เก็บเข้ารหัส (Fernet) ใน settings · ไม่มีคีย์ = เงียบและบอกสถานะ "ยังไม่มีคีย์\""""
from __future__ import annotations
import base64
import hashlib
import hmac
import secrets

import httpx

from . import db, wp_client

API = "https://api.line.me/v2/bot"
TIMEOUT = 10
KEYS = ("line_channel_token", "line_channel_secret")


def send_only() -> bool:
    """sandbox ใช้ OA ตัวเดียวกับเว็บจริงได้ แต่ส่งออกอย่างเดียว: webhook ยังชี้เว็บจริง · ห้าม broadcast ถึงผู้ติดตามจริง · ผูกเจ้าของด้วย User ID แทนรหัสในแชต"""
    import os
    return (os.getenv("GEO_ENV") or "").strip().lower() == "sandbox"


def _get(key: str) -> str:
    v = (db.get_setting(key) or "").strip()
    if not v:
        return ""
    try:
        return wp_client.decrypt(v)
    except Exception:
        return ""


def config() -> dict | None:
    token, secret = _get("line_channel_token"), _get("line_channel_secret")
    return {"token": token, "secret": secret} if token and secret else None


def save_config(token: str, secret: str) -> None:
    """เว้นว่าง = คงค่าเดิม (เหมือนคีย์อื่นในหน้าตั้งค่า)"""
    if token.strip() and token.strip() != _get("line_channel_token"):
        db.set_setting("line_channel_token", wp_client.encrypt(token.strip()))
        db.set_setting("line_oa_id_auto", "")          # เปลี่ยน OA → ลืม LINE ID ที่ถามไว้ ถามใหม่ครั้งถัดไป
        db.set_setting("line_oa_info_tried", "")
    if secret.strip():
        db.set_setting("line_channel_secret", wp_client.encrypt(secret.strip()))


def bot_name() -> str:
    """ชื่อที่บอทใช้แนะนำตัวในแชต — ตั้งตามชื่อ OA ที่ผูก (ปัจจุบัน "LINE OA เจอ.AI") · ว่าง = เจอ.AI"""
    return (db.get_setting("line_bot_name") or "").strip() or "เจอ.AI"


_OA_ID = __import__("re").compile(r"^@[A-Za-z0-9._\-]{2,40}$")


INFO_RETRY_MIN = 60          # ถาม LINE ไม่สำเร็จ → เว้น 1 ชม. ก่อนถามใหม่ (ไม่ยิงทุกครั้งที่เปิดรายงาน)


def oa_id(fetch: bool = True) -> str:
    """LINE ID ของ OA (Basic ID เช่น @jorai) ใช้สร้างลิงก์ "คุยต่อใน LINE"
    ลำดับ: env GEO_LINE_OA_ID → ค่าที่แอดมินใส่เอง → ค่าที่ถามจาก OA ที่เชื่อมอยู่ (GET /v2/bot/info · เก็บไว้ ไม่ถามซ้ำ) · รูปแบบผิด = ว่าง"""
    import os
    if send_only():                                    # ลูกค้าที่กดจาก sandbox จะไปโผล่ในแชตของเว็บจริง → ใช้เฉพาะค่าที่ใส่เอง
        v = (os.getenv("GEO_LINE_OA_ID") or db.get_setting("line_oa_id") or "").strip()
        return v if _OA_ID.match(v) else ""
    v = (os.getenv("GEO_LINE_OA_ID") or db.get_setting("line_oa_id") or db.get_setting("line_oa_id_auto") or "").strip()
    if not v and fetch and config():
        v = fetch_basic_id()
    return v if _OA_ID.match(v) else ""


def fetch_basic_id(force: bool = False) -> str:
    """ถาม LINE ว่า OA ที่ใช้ token นี้มี Basic ID อะไร (อ่านอย่างเดียว) · สำเร็จ = เก็บไว้ใน settings line_oa_id_auto"""
    import datetime as _dt
    c = config()
    if not c:
        return ""
    last = db.get_setting("line_oa_info_tried") or ""
    if not force and last and last >= (_dt.datetime.now() - _dt.timedelta(minutes=INFO_RETRY_MIN)).isoformat(timespec="seconds"):
        return ""
    db.set_setting("line_oa_info_tried", db.now())
    try:
        r = httpx.get(f"{API}/info", timeout=5, headers={"Authorization": f"Bearer {c['token']}"})
        bid = (r.json().get("basicId") or "").strip() if r.status_code < 300 else ""
    except Exception:
        bid = ""
    if _OA_ID.match(bid):
        db.set_setting("line_oa_id_auto", bid)
        return bid
    return ""


def oa_id_source() -> str:
    import os
    if os.getenv("GEO_LINE_OA_ID"):
        return "env"
    if db.get_setting("line_oa_id"):
        return "manual"
    return "auto" if db.get_setting("line_oa_id_auto") else ""


def save_oa_id(v: str) -> bool:
    v = (v or "").strip()
    if v and not v.startswith("@"):
        v = "@" + v
    if v and not _OA_ID.match(v):
        return False
    db.set_setting("line_oa_id", v)
    return True


def link_code() -> str:
    """รหัสผูกเจ้าของ: พิมพ์รหัสนี้ใน OA ครั้งเดียว ระบบจำ userId ไว้ส่งแจ้งเตือน"""
    code = db.get_setting("line_link_code")
    if not code:
        code = f"{secrets.randbelow(900000) + 100000}"
        db.set_setting("line_link_code", code)
    return code


def owner_id() -> str | None:
    return db.get_setting("line_owner_user_id") or None


def set_owner_by_id(uid: str) -> bool:
    """ผูกเจ้าของด้วย User ID (LINE Developers → Basic settings → Your user ID) · เฉพาะ sandbox · คืน False เมื่อรูปแบบผิด"""
    uid = (uid or "").strip()
    if not send_only() or not __import__("re").fullmatch(r"U[0-9a-f]{32}", uid):
        return False
    set_owner(uid)
    return True


def set_owner(uid: str) -> None:
    db.set_setting("line_owner_user_id", uid)
    db.set_setting("line_link_code", f"{secrets.randbelow(900000) + 100000}")   # ใช้แล้วเปลี่ยนรหัส กันคนอื่นผูกทับ


def public_config() -> dict:
    c = config()
    oid = owner_id()
    return {"token_set": bool(_get("line_channel_token")), "secret_set": bool(_get("line_channel_secret")), "ready": bool(c), "bot_name": bot_name(),
            "owner_set": bool(oid), "owner_mask": (oid[:4] + "…" + oid[-3:]) if oid else "", "link_code": link_code(),
            "webhook_path": "/line/webhook", "send_only": send_only(), "status": status(), "oa_id": oa_id(fetch=False),
            "oa_id_manual": (db.get_setting("line_oa_id") or ""), "oa_id_source": oa_id_source()}


def status() -> str:
    if not config():
        return "ยังไม่มีคีย์"
    return "พร้อม" if owner_id() else "พร้อม (ยังไม่ผูกเจ้าของ)"


def available() -> bool:
    return config() is not None


def verify(body: bytes, signature: str) -> bool:
    """X-Line-Signature = base64(HMAC-SHA256(channel secret, body)) — ไม่ตรง = ไม่ใช่ LINE ทิ้งทั้งก้อน"""
    c = config()
    if not c or not signature:
        return False
    mac = hmac.new(c["secret"].encode("utf-8"), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(mac).decode("ascii"), signature.strip())


def _post(path: str, payload: dict) -> bool:
    c = config()
    if not c:
        return False
    try:
        r = httpx.post(f"{API}{path}", json=payload, timeout=TIMEOUT,
                       headers={"Authorization": f"Bearer {c['token']}", "Content-Type": "application/json"})
        return r.status_code < 300
    except Exception:
        return False


def _messages(texts: list[str]) -> list[dict]:
    return [{"type": "text", "text": t[:5000]} for t in texts if t][:5]


def reply(reply_token: str | None, texts: list[str]) -> bool:
    if not reply_token:
        return False
    return _post("/message/reply", {"replyToken": reply_token, "messages": _messages(texts)})


def reply_messages(reply_token: str | None, messages: list[dict]) -> bool:
    """ตอบหลายแบบ (ข้อความ + ปุ่มตอบเร็ว) · สูงสุด 5 ข้อความต่อครั้งตามข้อกำหนดของ LINE"""
    if not reply_token or not messages:
        return False
    return _post("/message/reply", {"replyToken": reply_token, "messages": messages[:5]})


def push(user_id: str, texts: list[str]) -> bool:
    if not user_id:
        return False
    return _post("/message/push", {"to": user_id, "messages": _messages(texts)})


def push_messages(user_id: str, messages: list[dict]) -> bool:
    """ส่งการ์ด (Flex) หรือหลายแบบถึงคนเดียว · หลายการ์ดในครั้งเดียวนับโควตาเป็น 1 ข้อความ"""
    if not user_id or not messages:
        return False
    return _post("/message/push", {"to": user_id, "messages": messages[:5]})


def broadcast_messages(messages: list[dict]) -> bool:
    """ส่งข้อความหลายแบบ (รูป + ข้อความ) ถึงผู้ติดตามทุกคน · sandbox = ไม่ส่ง"""
    if send_only():
        return False
    return _post("/message/broadcast", {"messages": messages[:5]})


def broadcast(texts: list[str]) -> bool:
    """ส่งถึงผู้ติดตาม OA ทุกคน (นับโควตาต่อผู้รับ — แผนฟรี 200 ข้อความ/เดือน) · sandbox = ไม่ส่ง"""
    if send_only():
        return False
    return _post("/message/broadcast", {"messages": _messages(texts)})


def notify_owner(text: str) -> bool:
    oid = owner_id()
    return push(oid, [("[sandbox] " if send_only() else "") + text]) if oid else False


def parse_events(body: dict) -> list[dict]:
    """ย่อ event ของ LINE ให้เหลือที่ใช้: type (follow|message|unfollow|postback) · user_id · text · reply_token · data (postback)"""
    out = []
    for ev in (body or {}).get("events") or []:
        src = ev.get("source") or {}
        msg = ev.get("message") or {}
        out.append({"type": ev.get("type"), "user_id": src.get("userId") or "", "reply_token": ev.get("replyToken"),
                    "text": (msg.get("text") or "").strip() if msg.get("type") == "text" else "",
                    "event_id": ev.get("webhookEventId") or "",
                    "data": ((ev.get("postback") or {}).get("data") or "")[:300],
                    "redelivery": bool((ev.get("deliveryContext") or {}).get("isRedelivery"))})
    return out
