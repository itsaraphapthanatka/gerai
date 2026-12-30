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


OWNER_CODE_KEY = "line_owner_link_secret"   # เดิม line_link_code: เปลี่ยนชื่อ = รหัสเก่าที่ทีมงานเคยเห็นใช้ไม่ได้ · มีคำว่า secret = ประวัติทีมงานไม่โชว์ค่า


def link_code() -> str:
    """รหัสผูกเจ้าของ: พิมพ์รหัสนี้ใน OA ครั้งเดียว ระบบจำ userId ไว้ส่งแจ้งเตือน"""
    code = db.get_setting(OWNER_CODE_KEY)
    if not code:
        code = f"{secrets.randbelow(900000) + 100000}"
        db.set_setting(OWNER_CODE_KEY, code)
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
    db.set_setting(OWNER_CODE_KEY, f"{secrets.randbelow(900000) + 100000}")   # ใช้แล้วเปลี่ยนรหัส กันคนอื่นผูกทับ


# ---------- ทีมงานที่รับแจ้งเตือนเพิ่มจากเจ้าของ ----------
# ผูกกับบัญชีทีมงาน: เห็นเฉพาะเรื่องที่สิทธิ์ของบัญชีเปิดดูได้ · รับอย่างเดียว สั่งงาน CEO ในแชตไม่ได้ (เจ้าของเท่านั้น)
STAFF_KEY = "line_staff_uids"              # {tenant_id: userId}
STAFF_CODE_KEY = "line_staff_link_secret"  # {รหัส: {tid, exp}} · ชื่อมีคำว่า secret = ประวัติทีมงานไม่โชว์ค่า
STAFF_MAX = 10
STAFF_CODE_HOURS = 24
_UID = __import__("re").compile(r"U[0-9a-f]{32}")


def _json_setting(key: str) -> dict:
    import json
    try:
        v = json.loads(db.get_setting(key) or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _save_json(key: str, v: dict) -> None:
    import json
    db.set_setting(key, json.dumps(v))


def staff_links() -> dict:
    """{tenant_id: userId} ของทีมงานที่ผูก LINE รับแจ้งเตือน"""
    return {int(k): v for k, v in _json_setting(STAFF_KEY).items() if str(k).isdigit() and v}


def _staff_codes() -> dict:
    return {c: v for c, v in _json_setting(STAFF_CODE_KEY).items() if v.get("exp", "") > db.now()}


def _full(links: dict, tid: int) -> bool:
    return tid not in links and len(links) >= STAFF_MAX


def link_staff(tid: int, uid: str) -> None:
    links = {t: u for t, u in staff_links().items() if u != uid}      # LINE หนึ่งบัญชี = ทีมงานคนเดียว
    links[int(tid)] = uid
    _save_json(STAFF_KEY, links)
    _save_json(STAFF_CODE_KEY, {c: v for c, v in _staff_codes().items() if v["tid"] != int(tid)})


def unlink_staff(tid: int) -> None:
    _save_json(STAFF_KEY, {t: u for t, u in staff_links().items() if t != int(tid)})
    _save_json(STAFF_CODE_KEY, {c: v for c, v in _staff_codes().items() if v["tid"] != int(tid)})


def invite_staff(tid: int, uid: str = "") -> str:
    """เพิ่มผู้รับ · เว็บจริง = ออกรหัสให้คนนั้นพิมพ์ในแชต OA เอง · sandbox = ใส่ User ID ตรง (แชตเข้าเว็บจริง) · คืนข้อความผิดพลาด ("" = สำเร็จ)"""
    import datetime as _dt
    from . import staff
    t = db.get_tenant(int(tid))
    if not staff.is_staff(t):
        return "เลือกบัญชีทีมงานที่เปิดใช้งานอยู่"
    if _full(staff_links(), int(tid)):
        return f"เพิ่มผู้รับได้ไม่เกิน {STAFF_MAX} คน เอาคนที่ไม่ใช้แล้วออกก่อน"
    if send_only():
        uid = (uid or "").strip()
        if not _UID.fullmatch(uid):
            return "User ID ต้องขึ้นต้นด้วย U ตามด้วยอักขระ 32 ตัว"
        if uid == owner_id():
            return "LINE นี้เป็นของเจ้าของอยู่แล้ว ได้รับแจ้งเตือนทุกเรื่อง"
        link_staff(tid, uid)
        return ""
    codes = {c: v for c, v in _staff_codes().items() if v["tid"] != int(tid)}
    exp = (_dt.datetime.now() + _dt.timedelta(hours=STAFF_CODE_HOURS)).isoformat(timespec="seconds")
    codes[f"ST{secrets.randbelow(90000000) + 10000000}"] = {"tid": int(tid), "exp": exp}
    _save_json(STAFF_CODE_KEY, codes)
    return ""


def link_staff_code(uid: str, text: str) -> str | None:
    """พิมพ์รหัส STxxxxxxxx ในแชต OA = ผูก LINE ของทีมงานคนนั้น · คืนข้อความตอบ · None = ไม่ใช่รหัสที่ใช้ได้"""
    from . import staff
    v = _staff_codes().get((text or "").strip().upper())
    if not uid or not v:
        return None
    if uid == owner_id():
        return "LINE นี้ผูกเป็นเจ้าของอยู่แล้ว ได้รับแจ้งเตือนทุกเรื่อง ให้เจ้าของรหัสพิมพ์จาก LINE ของตัวเอง"
    if not staff.is_staff(db.get_tenant(v["tid"])) or _full(staff_links(), v["tid"]):
        return None
    link_staff(v["tid"], uid)
    return "ผูก LINE แล้ว ✓ แจ้งเตือนในส่วนที่คุณมีสิทธิ์ดูจะส่งมาที่นี่"


def staff_view(me: int | None = None) -> dict:
    """รายชื่อสำหรับหน้าตั้งค่า (เจ้าของเท่านั้น): rows = ผูกแล้ว/รอพิมพ์รหัส · choices = ทีมงานที่ยังเพิ่มได้ (ไม่รวม me = คนที่เปิดหน้านี้)"""
    from . import staff
    links, codes = staff_links(), {v["tid"]: (c, v["exp"]) for c, v in _staff_codes().items()}
    rows, choices = [], []
    for t in db.list_staff():
        uid, code = links.get(t["id"]), codes.get(t["id"])
        name = t["name"] or t["email"]
        if uid or code:
            rows.append({"id": t["id"], "name": name, "email": t["email"], "role": staff.role_label(t), "off": not staff.is_staff(t),
                         "mask": (uid[:4] + "…" + uid[-3:]) if uid else "", "code": code[0] if code else "", "exp": f"{code[1][8:10]}/{code[1][5:7]} {code[1][11:16]}" if code else "",
                         "digest": staff.receives(t, "/admin/decisions"), "is_owner": bool(uid) and uid == owner_id()})
        elif staff.is_staff(t) and t["id"] != me:
            choices.append({"id": t["id"], "name": name, "role": staff.role_label(t)})
    return {"rows": rows, "choices": choices, "linked": len(links), "max": STAFF_MAX, "hours": STAFF_CODE_HOURS}


def staff_targets(link: str | None = None) -> list[tuple[str, str]]:
    """[(userId, ชื่อ)] ของทีมงานที่รับเรื่องนี้ได้ · บัญชีปิดหรือไม่มีสิทธิ์ = ไม่ส่ง · ไม่ซ้ำกับเจ้าของ"""
    from . import staff
    out = []
    for tid, uid in staff_links().items():
        t = db.get_tenant(tid)
        if t and uid != owner_id() and staff.receives(t, link):
            out.append((uid, t["name"] or t["email"]))
    return out


def push_many(targets: list[tuple[str, str]], messages: list[dict]) -> tuple[list[str], list[str]]:
    """ส่งพร้อมกัน (LINE ช้าแล้วไม่ต้องรอทีละคน) · คืน (ชื่อที่ส่งได้, ชื่อที่ส่งไม่ได้)"""
    if not targets:
        return [], []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        res = list(ex.map(lambda x: push_messages(x[0], messages), targets))
    return [n for (_, n), ok in zip(targets, res) if ok], [n for (_, n), ok in zip(targets, res) if not ok]


def _notice(text: str, cards: list[dict] | None) -> tuple[list[dict], list[dict]]:
    """(การ์ด, ข้อความล้วนสำรอง) · sandbox ติดป้ายทั้งคู่"""
    from . import line_cards
    plain = _messages([("[sandbox] " if send_only() else "") + text])
    return ([line_cards.sandboxed(m) for m in cards] if send_only() else list(cards)) if cards else [], plain


def notify_staff(text: str, link: str | None, cards: list[dict] | None = None) -> int:
    """เรื่องเดียวกับที่ส่งเจ้าของ ถึงทีมงานที่เปิดลิงก์นั้นได้ · การ์ดส่งไม่ผ่าน = ข้อความล้วน · คืนจำนวนที่ส่งได้"""
    targets = staff_targets(link)
    rich, plain = _notice(text, cards)

    def one(t):
        return bool(rich and push_messages(t[0], rich)) or push_messages(t[0], plain)
    if not targets:
        return 0
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        return sum(ex.map(one, targets))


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


QUOTA_KEY, QUOTA_HOURS, QUOTA_RETRY_MIN = "line_quota", 3, 30
QUOTA_INLINE = False                                   # เทสต์ตั้ง True = ถามทันทีใน thread เดียวกัน


def quota() -> dict | None:
    """โควตาข้อความของเดือน {used, limit (None = ไม่จำกัด), pct, at} จากค่าที่จำไว้ · เก่าเกิน 3 ชม. → ถาม LINE ใหม่เบื้องหลัง หน้าเว็บไม่ต้องรอ"""
    import datetime as _dt
    import threading
    if not config() or send_only():
        return None
    v = _json_setting(QUOTA_KEY)
    now = _dt.datetime.now()
    age = lambda k: (now - _dt.datetime.fromisoformat(v[k])).total_seconds() / 60 if v.get(k) else 1e9
    if age("at") > QUOTA_HOURS * 60 and age("tried") > QUOTA_RETRY_MIN:
        _save_json(QUOTA_KEY, {**v, "tried": now.isoformat(timespec="seconds")})
        if QUOTA_INLINE:
            fetch_quota()
            v = _json_setting(QUOTA_KEY)
        else:
            threading.Thread(target=fetch_quota, daemon=True).start()
    if "used" not in v or (v.get("at") or "")[:7] != now.strftime("%Y-%m"):       # ค่าเดือนก่อน = ยังไม่รู้ยอดเดือนนี้
        return None
    lim = v.get("limit")
    return {"used": v["used"], "limit": lim, "pct": min(100, round(v["used"] * 100 / lim)) if lim else None, "at": v["at"]}


def fetch_quota() -> bool:
    import datetime as _dt
    c = config()
    if not c:
        return False
    try:
        h = {"Authorization": f"Bearer {c['token']}"}
        a, b = httpx.get(f"{API}/message/quota", timeout=5, headers=h), httpx.get(f"{API}/message/quota/consumption", timeout=5, headers=h)
        if a.status_code != 200 or b.status_code != 200:
            return False
        q, used = a.json(), int(b.json()["totalUsage"])
        t = _dt.datetime.now().isoformat(timespec="seconds")
        _save_json(QUOTA_KEY, {"used": used, "limit": int(q["value"]) if q.get("type") == "limited" else None, "at": t, "tried": t})
        return True
    except Exception as e:
        print(f"line · อ่านโควตาไม่สำเร็จ: {type(e).__name__}")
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


def _blocked(user_id: str) -> bool:
    try:
        return db.line_blocked(user_id)
    except Exception:
        return False


def push(user_id: str, texts: list[str]) -> bool:
    """บล็อก OA แล้ว = ไม่ส่ง (คืน False ให้ผู้เรียกใช้ช่องทางอื่น เช่น อีเมล)"""
    if not user_id or _blocked(user_id):
        return False
    return _post("/message/push", {"to": user_id, "messages": _messages(texts)})


def push_messages(user_id: str, messages: list[dict]) -> bool:
    """ส่งการ์ด (Flex) หรือหลายแบบถึงคนเดียว · หลายการ์ดในครั้งเดียวนับโควตาเป็น 1 ข้อความ"""
    if not user_id or not messages or _blocked(user_id):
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


def notify_owner(text: str, cards: list[dict] | None = None) -> bool:
    """cards = การ์ดของเรื่องนี้ (line_cards) · ส่งการ์ดไม่ผ่าน = ข้อความล้วน"""
    oid = owner_id()
    if not oid:
        return False
    rich, plain = _notice(text, cards)
    return bool(rich and push_messages(oid, rich)) or push_messages(oid, plain)


def reply_result(reply_token: str | None, title: str, text: str = "", tone: str = "green", mark: str = "") -> bool:
    """ตอบในแชตด้วยการ์ดยืนยันผล (T7)"""
    from . import line_cards
    return reply_messages(reply_token, [line_cards.result(title, text, tone, mark=mark)])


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
