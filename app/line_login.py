"""LINE Login: ปุ่มเดียวเข้าระบบ และผูก LINE กับตัวแทน / ทีมงาน / ลีด (แผนข้อความ LINE OA รอบ 2)

ใช้ LINE userId เดียวกับ LINE OA (Login channel ต้องอยู่ใต้ provider เดียวกับ Messaging API) จึงจับคู่กับคนที่ผูกด้วยรหัสไว้แล้วได้ทันที
· ตัวแทน: ดูจาก partners.line_uid (ที่เดียวกับที่ใช้ส่งแจ้งเตือน)   · ลีด: leads.line_user_id
· ทีมงาน: ต้องเปิดเองทีละคนด้วยรหัสผ่าน (line_identities.staff_tenant_id) — การรับแจ้งเตือนทาง LINE อย่างเดียวไม่ทำให้เข้าหลังบ้านได้

ความปลอดภัย: state + nonce + PKCE เก็บใน session ที่ลงนามแล้ว ใช้ครั้งเดียว · ID token ให้ LINE ตรวจ แล้วเทียบ aud/nonce ซ้ำ
· ลิงก์ผูก LINE (ทางอีเมล/แอดมิน) ใช้ครั้งเดียว และคนที่เปิดลิงก์ต้องเข้า LINE ของตัวเอง — พิมพ์อีเมลคนอื่นแล้วเอา LINE ตัวเองไปผูกแทนไม่ได้
flag line_login ปิด หรือยังไม่ใส่ Channel ID/Secret = ไม่มีปุ่ม ทุกอย่างเหมือนเดิม
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import logging
import re
import secrets
import time
from urllib.parse import urlencode

import httpx

from . import db, flags, wp_client

AUTHORIZE = "https://access.line.me/oauth2/v2.1/authorize"
TOKEN = "https://api.line.me/oauth2/v2.1/token"
VERIFY = "https://api.line.me/oauth2/v2.1/verify"
FRIEND = "https://api.line.me/friendship/v1/status"
TIMEOUT = 10
SESSION = "line_login"
TTL = 900                                              # กดปุ่มแล้วต้องกลับมาภายใน 15 นาที
KINDS = {"agent": "a", "main": "m", "agent_link": "g", "invite": "i", "staff_link": "s", "report": "r", "test": "t", "app": "c", "tenant_link": "k", "brand": "b"}
INVITE_DAYS = 7
UID = re.compile(r"U[0-9a-f]{32}")
log = logging.getLogger("geo.line_login")


class LoginError(Exception):
    """code: denied | state | exchange | off"""
    def __init__(self, code: str, kind: str = ""):
        super().__init__(code)
        self.code, self.kind = code, kind


# ---------------------------------------------------------------- ตั้งค่า
def config() -> dict | None:
    cid = (db.get_setting("line_login_channel_id") or "").strip()
    sec = (db.get_setting("line_login_channel_secret") or "").strip()
    if not cid or not sec:
        return None
    try:
        return {"id": cid, "secret": wp_client.decrypt(sec)}
    except Exception:
        return None


def save_config(channel_id: str, secret: str) -> str:
    """"" = บันทึกแล้ว · secret เว้นว่าง = คงเดิม"""
    channel_id, secret = channel_id.strip(), secret.strip()
    if channel_id and not re.fullmatch(r"\d{6,20}", channel_id):
        return "Channel ID ของ LINE Login เป็นตัวเลขล้วน คัดลอกจากแท็บ Basic settings"
    if secret and not re.fullmatch(r"[0-9a-fA-F]{32}", secret):
        return "Channel secret ของ LINE Login ยาว 32 ตัวอักษร คัดลอกจากแท็บ Basic settings"
    if channel_id:
        db.set_setting("line_login_channel_id", channel_id)
    if secret:
        db.set_setting("line_login_channel_secret", wp_client.encrypt(secret))
    return ""


def liff_id() -> str:
    """LIFF ID (ไม่ใช่ความลับ) · ใส่แล้ว ปุ่มเมนูล่างเปิดในแอป LINE เลย · ว่าง = เปิดในเบราว์เซอร์แบบเดิม"""
    v = (db.get_setting("line_liff_id") or "").strip()
    c = config()
    return v if v and c and v.startswith(c["id"] + "-") else ""          # เปลี่ยน Login channel แล้ว LIFF เดิมใช้ไม่ได้


def save_liff(v: str) -> str:
    v = v.strip()
    v = v.removeprefix("https://liff.line.me/").strip("/")
    if v:
        if not re.fullmatch(r"\d{6,20}-[A-Za-z0-9]{6,20}", v):
            return "LIFF ID หน้าตาแบบ 1234567890-AbCdEfGh คัดลอกจากแท็บ LIFF"
        if v.split("-")[0] != (db.get_setting("line_login_channel_id") or "").strip():
            return "LIFF ID นี้อยู่คนละ channel กับ LINE Login ที่ใช้อยู่ ต้องสร้าง LIFF ใน channel เดียวกัน"
    db.set_setting("line_liff_id", v)
    return ""


def on() -> bool:
    return flags.enabled("line_login") and config() is not None


def redirect_uri() -> str:
    from . import site_url
    return site_url.base().rstrip("/") + "/auth/line/callback"


def public_config() -> dict:
    return {"id": (db.get_setting("line_login_channel_id") or "").strip(), "secret_set": bool(db.get_setting("line_login_channel_secret")),
            "ready": config() is not None, "on": on(), "gate": gate_on(), "callback": redirect_uri(), "liff": (db.get_setting("line_liff_id") or "").strip(), "liff_endpoint": redirect_uri().removesuffix("callback") + "menu",
            "status": "เปิดใช้อยู่" if on() else "ใส่ข้อมูลแล้ว ยังไม่เปิดปุ่ม" if config() else "ยังไม่ตั้ง"}


# ---------------------------------------------------------------- ไป LINE และกลับมา
def begin(session: dict, kind: str, *, safe: bool = False, **ctx) -> str:
    """เตรียม state แล้วคืนที่อยู่หน้า LINE · safe = ปิดเข้าอัตโนมัติผ่านแอป (ใช้ตอนลองใหม่หลังแอปเด้งกลับคนละเบราว์เซอร์)"""
    c = config()
    if not c or kind not in KINDS:
        raise LoginError("off", kind)
    state = f"{KINDS[kind]}.{secrets.token_urlsafe(24)}"
    nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    session[SESSION] = {"state": state, "nonce": nonce, "verifier": verifier, "kind": kind, "at": int(time.time()), "ctx": ctx}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    p = {"response_type": "code", "client_id": c["id"], "redirect_uri": redirect_uri(), "state": state, "scope": "profile openid", "nonce": nonce,
         "code_challenge": challenge, "code_challenge_method": "S256", "bot_prompt": "aggressive", "ui_locales": "th"}
    if safe:
        p["disable_auto_login"] = "true"
    return AUTHORIZE + "?" + urlencode(p)


def _http(method: str, url: str, **kw) -> tuple[int, dict]:
    r = httpx.request(method, url, timeout=TIMEOUT, **kw)
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def kind_of_state(state: str) -> str:
    return next((k for k, v in KINDS.items() if v == (state or "").split(".")[0]), "")


def finish(session: dict, code: str, state: str, error: str) -> dict:
    """ตรวจทุกอย่างแล้วคืน {kind, ctx, uid, name, picture, friend} · friend None = LINE ไม่บอก (ยังไม่ได้ผูก OA กับ Login channel)"""
    pend = session.pop(SESSION, None) or {}
    if (not state or not pend or not secrets.compare_digest(str(pend.get("state") or "").encode(), state.encode())
            or int(time.time()) - int(pend.get("at") or 0) > TTL):
        raise LoginError("state", kind_of_state(state))
    kind = pend["kind"]
    if error or not code:
        raise LoginError("denied", kind)
    c = config()
    if not c:
        raise LoginError("off", kind)
    try:
        st, tok = _http("POST", TOKEN, data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(), "client_id": c["id"],
                                             "client_secret": c["secret"], "code_verifier": pend["verifier"]})
        if st != 200 or not tok.get("id_token"):
            log.warning("line login token: HTTP %s %s", st, str(tok.get("error") or "")[:60])
            raise LoginError("exchange", kind)
        st, who = _http("POST", VERIFY, data={"id_token": tok["id_token"], "client_id": c["id"], "nonce": pend["nonce"]})
        if (st != 200 or str(who.get("aud")) != c["id"] or not secrets.compare_digest(str(who.get("nonce") or "").encode(), pend["nonce"].encode())
                or not UID.fullmatch(str(who.get("sub") or ""))):
            log.warning("line login verify: HTTP %s %s", st, str(who.get("error") or "")[:60])
            raise LoginError("exchange", kind)
        friend = None
        try:
            st, fr = _http("GET", FRIEND, headers={"Authorization": f"Bearer {tok.get('access_token') or ''}"})
            friend = bool(fr["friendFlag"]) if st == 200 and "friendFlag" in fr else None
        except httpx.HTTPError:
            pass
    except httpx.HTTPError as e:
        log.warning("line login: %s", type(e).__name__)
        raise LoginError("exchange", kind)
    who = _who(who, kind, pend.get("ctx") or {}, friend)
    if friend is not None:
        db.note_line_friendship(who["uid"], friend)
    return who


def _who(v: dict, kind: str, ctx: dict, friend) -> dict:
    pic = str(v.get("picture") or "")
    who = {"kind": kind, "ctx": ctx, "uid": v["sub"], "name": str(v.get("name") or "")[:120], "picture": pic[:500] if pic.startswith("https://") else "", "friend": friend}
    db.save_line_identity(who["uid"], who["name"], who["picture"])
    return who


def from_liff(id_token: str, kind: str, ctx: dict) -> dict:
    """หน้าต่าง LIFF ส่ง ID token มา → ให้ LINE ตรวจ (ลายเซ็น วันหมดอายุ) และต้องออกให้ channel ของเรา · ไม่เชื่อ userId หรือชื่อจากหน้าเว็บ"""
    c = config()
    if not c:
        raise LoginError("off", kind)
    try:
        st, v = _http("POST", VERIFY, data={"id_token": id_token[:4000], "client_id": c["id"]})
    except httpx.HTTPError as e:
        log.warning("line liff: %s", type(e).__name__)
        raise LoginError("exchange", kind)
    if st != 200 or str(v.get("aud")) != c["id"] or not UID.fullmatch(str(v.get("sub") or "")):
        log.warning("line liff verify: HTTP %s %s", st, str(v.get("error") or "")[:60])
        raise LoginError("exchange", kind)
    return _who(v, kind, ctx, None)


# ---------------------------------------------------------------- ตัวแทน
def agents_of(uid: str) -> list:
    """ตัวแทนทุกคน (รวมที่ถูกพักหรือยกเลิก) ที่ใช้ LINE นี้"""
    from . import agents as A
    return [p for p in db.partners_by_line(uid) if A.is_agent(p)] if uid else []


def agent_for(uid: str) -> tuple[object | None, str]:
    """(ตัวแทน, "") · (None, unknown | duplicate | blocked)"""
    from . import agents as A
    ps = agents_of(uid)
    ok = [p for p in ps if A._can_login(p)]
    if len(ok) == 1:
        return ok[0], ""
    if len(ok) > 1:
        _alert_duplicate(ok)
        return None, "duplicate"
    return None, "blocked" if ps else "unknown"


def _alert_duplicate(ps: list) -> None:
    from . import agents as A, pipeline
    pipeline.alert_admins("⚠️ LINE เดียวกันถูกใช้กับตัวแทนมากกว่าหนึ่งคน: " + " · ".join(A.name_of(p) for p in ps[:3]) + " — ตรวจว่าเป็นคนเดียวกันไหม แล้วเลิกผูกบัญชีที่ไม่ใช่",
                          "/admin/sales-agents", "partner")


def link_agent(p, uid: str, name: str) -> str:
    """ผูก (หรือเปลี่ยน) LINE ของตัวแทน · "" = สำเร็จ"""
    from . import agents as A, line_cards, line_oa, partners
    if not A._can_login(p):
        return "บัญชีตัวแทนนี้ใช้งานไม่ได้ ติดต่อผู้ดูแล"
    other = [x for x in agents_of(uid) if x["id"] != p["id"] and A._can_login(x)]
    if other:
        _alert_duplicate([p, *other])
        return "LINE นี้ผูกกับตัวแทนอีกคนอยู่แล้ว เราแจ้งผู้ดูแลให้แล้ว ถ้าเป็นบัญชีของคุณทั้งสองบัญชี ให้เลิกผูกบัญชีเดิมก่อน"
    old = A._get(p, "line_uid")
    if old == uid:
        return ""
    db.update_partner(p["id"], line_uid=uid)
    partners._record(p["id"], ("เปลี่ยน LINE ที่ใช้เข้าระบบ" if old else "ผูก LINE เข้าระบบและรับแจ้งเตือนแล้ว") + (f" ({name})" if name else ""))
    line_oa.push_messages(uid, [line_cards.result("ผูก LINE สำเร็จ", f"บัญชีตัวแทน {A.name_of(p)} เข้าระบบด้วย LINE นี้ได้แล้ว และแจ้งเตือนงานจะมาที่แชตนี้")])
    return ""


def _hash(tok: str) -> str:
    return hashlib.sha256((tok or "").encode()).hexdigest()


def new_invite(pid: int, via: str, minutes: int = INVITE_DAYS * 24 * 60) -> str:
    """ลิงก์ผูก LINE ใช้ครั้งเดียว · ออกใหม่ = ลิงก์เก่าของคนนี้ใช้ไม่ได้"""
    from . import partners
    tok = secrets.token_urlsafe(32)
    db.add_line_invite(_hash(tok), pid, via, (dt.datetime.now() + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds"))
    return f"{partners._base()}/auth/line/invite/{tok}?openExternalBrowser=1"


def invite_partner(tok: str):
    from . import agents as A
    r = db.get_line_invite(_hash(tok)) if tok and len(tok) >= 20 else None
    p = db.get_partner(r["partner_id"]) if r else None
    return p if A._can_login(p) else None


def use_invite(tok: str) -> bool:
    return db.use_line_invite(_hash(tok))


def admin_invite(p, who: str) -> dict:
    """แอดมินส่งลิงก์ผูก LINE: อีเมลให้เลยถ้าส่งได้ และคืนลิงก์ไว้คัดลอก"""
    from . import agents as A, partners
    url = new_invite(p["id"], "admin")
    partners._record(p["id"], f"ส่งลิงก์ผูก LINE ({who})")
    return {"name": A.name_of(p), "url": url, "days": INVITE_DAYS, "emailed": A.mail_line_invite(p, url, f"{INVITE_DAYS} วัน")}


def invite_all(who: str) -> str:
    """ชวนตัวแทนที่ใช้งานอยู่ทุกคน: ผูกแล้ว = การ์ดใน LINE · ยังไม่ผูก = อีเมลลิงก์ส่วนตัว · กดซ้ำได้หลัง 24 ชม."""
    from . import agents as A, line_cards, line_oa, partners
    last = db.get_setting("line_invite_all_at") or ""
    if last > (dt.datetime.now() - dt.timedelta(hours=24)).isoformat(timespec="seconds"):
        return "ชวนครั้งล่าสุดยังไม่ครบ 24 ชั่วโมง รอก่อนแล้วค่อยส่งซ้ำ"
    db.set_setting("line_invite_all_at", db.now())
    card = line_cards.agent_login_invite(line_cards.open_url(f"{partners._base()}/agent/login"))
    line = mail = miss = 0
    for p in A.list_agents():
        if p["status"] != "active":
            continue
        if A._get(p, "line_uid"):
            ok = line_oa.push_messages(A._get(p, "line_uid"), [card])
            line += ok
        else:
            ok = admin_invite(p, who)["emailed"]
            mail += ok
        miss += not ok
    return f"ส่งการ์ดใน LINE {line} คน · ส่งอีเมลลิงก์ผูก LINE {mail} คน" + (f" · ส่งไม่ได้ {miss} คน ใช้ปุ่ม \"ส่งลิงก์ผูก LINE\" แล้วคัดลอกลิงก์ให้เอง" if miss else "")


def agent_stats() -> dict:
    """ตัวแทนที่ใช้งานอยู่ ผูก LINE แล้วกี่คน (เงื่อนไขปิดการเข้าด้วยอีเมล)"""
    from . import agents as A
    act = [p for p in A.list_agents() if p["status"] == "active"]
    left = [A.name_of(p) for p in act if not A._get(p, "line_uid")]
    return {"on": on(), "total": len(act), "linked": len(act) - len(left), "left": left, "pct": round((len(act) - len(left)) * 100 / len(act)) if act else 0,
            "email_off": agent_email_off()}


def agent_email_off() -> bool:
    """ปิดการเข้าระบบด้วยอีเมล/รหัสผ่านของตัวแทนอยู่ไหม · LINE Login ใช้ไม่ได้เมื่อไร อีเมลกลับมาใช้ได้เอง (ไม่ให้ทุกคนถูกล็อกออก)"""
    return db.get_setting("agent_email_login_off") == "1" and on()


def set_agent_email_off(off: bool) -> str:
    if not off:
        db.set_setting("agent_email_login_off", "0")
        return "เปิดให้ตัวแทนเข้าด้วยอีเมลอีกครั้งแล้ว"
    s = agent_stats()
    if not s["on"]:
        return "ปิดไม่ได้: ยังไม่ได้เปิด LINE Login"
    if not s["total"] or s["left"]:
        return f"ปิดไม่ได้: ยังมีตัวแทนที่ไม่ได้ผูก LINE {len(s['left'])} คน"
    db.set_setting("agent_email_login_off", "1")
    return "ปิดการเข้าด้วยอีเมลแล้ว ตัวแทนเข้าด้วย LINE เท่านั้น"


# ---------------------------------------------------------------- ทีมงาน
def staff_for(uid: str):
    from . import staff
    i = db.get_line_identity(uid)
    t = db.get_tenant(i["staff_tenant_id"]) if i and i["staff_tenant_id"] else None
    return t if staff.is_staff(t) else None


def staff_line(uid: str) -> bool:
    """LINE นี้รับแจ้งเตือนทีมงานอยู่ไหม (ยังไม่ได้แปลว่าเข้าหลังบ้านได้)"""
    from . import line_oa, staff
    return bool(uid) and (uid == line_oa.owner_id() or any(u == uid and staff.is_staff(db.get_tenant(t)) for t, u in line_oa.staff_links().items()))


def link_staff(tid: int, uid: str) -> str:
    i = db.get_line_identity(uid)
    if i and i["staff_tenant_id"] and i["staff_tenant_id"] != tid and db.get_tenant(i["staff_tenant_id"]):
        return "LINE นี้ใช้เข้าหลังบ้านของทีมงานอีกคนอยู่ ปิดที่บัญชีนั้นก่อน"
    db.set_line_staff(uid, tid)
    return ""


# ---------------------------------------------------------------- ลูกค้า
def tenant_for(uid: str, path: str = ""):
    """บัญชีลูกค้าที่ LINE นี้เข้าได้ · มีหลายบัญชี = บัญชีเจ้าของแบรนด์ในลิงก์ ไม่งั้นที่ผูกล่าสุด"""
    ts = db.tenants_of_line(uid)
    m = re.match(r"/brands/(\d{1,12})(?:/|$)", path or "")
    b = db.get_brand(int(m.group(1))) if m else None
    return next((t for t in ts if b and t["id"] == b["tenant_id"]), None) or (ts[0] if ts else None)


# ---------------------------------------------------------------- รายงานตรวจเว็บ
def gate_on(request=None) -> bool:
    return on() and flags.active("line_report_gate", request)


def gate_since() -> str:
    """รายงานที่ตรวจก่อนเปิดใช้ไม่ถูกล็อกย้อนหลัง"""
    v = db.get_setting("line_gate_since")
    if not v:
        v = db.now()
        db.set_setting("line_gate_since", v)
    return v


def locked(request, lead) -> bool:
    """ลีดนี้เห็นแค่สรุป + 3 เรื่องแรกไหม · ล็อกเฉพาะคนตรวจเว็บเองที่ยังไม่ทิ้งช่องทางติดต่อ"""
    if not gate_on(request):
        return False
    s = request.session
    if s.get("is_admin"):
        return request.query_params.get("lock") == "1"           # แอดมินดูตัวอย่างหน้าที่ล็อก
    if s.get("tenant_id") or s.get("agent_id"):
        return False
    known = any(lead[k] for k in ("unlocked_at", "email", "contact", "line_user_id", "consent", "unsub_at"))
    return not known and lead["source"] == "audit" and lead["status"] == "new" and (lead["created_at"] or "") >= gate_since()


def unlock_report(lead, who: dict) -> None:
    """กลับจาก LINE: ผูก LINE กับลีด ปลดล็อก แจ้งทีมครั้งแรก แล้วส่งรายงานเข้า LINE (ถ้าเป็นเพื่อนแล้ว)"""
    from . import leads, pipeline
    first = not lead["unlocked_at"]
    fill = {"unlocked_at": lead["unlocked_at"] or db.now()}
    if not lead["line_user_id"]:                                  # มี LINE ของคนอื่นอยู่แล้ว = ไม่เขียนทับ แค่ปลดล็อก
        fill |= {"line_user_id": who["uid"], "contact": lead["contact"] or "LINE", "name": lead["name"] or who["name"] or None}
    db.update_lead(lead["id"], **fill)
    lead = db.get_lead(lead["id"])
    if first:
        db.add_lead_event(lead["id"], "line", "ปลดล็อกรายงานเต็มด้วย LINE", "customer")
        cust = leads.customer_brand(lead["domain"])
        pipeline.alert_admins((f"👤 ลูกค้าเดิม {cust['name']} ({lead['domain']})" if cust else f"🎯 ลูกค้าเป้าหมายใหม่จากตรวจเว็บฟรี: {lead['domain']}")
                              + " · รับรายงานทาง LINE" + (f" · {who['name']}" if who["name"] else ""), f"/admin/leads/{lead['id']}", "lead")
    if lead["line_user_id"] == who["uid"] and who["friend"] is not False:
        pipeline._spawn(lambda: send_report(lead["id"], who["name"]))


def report_messages(lead, name: str = "") -> list[dict]:
    from . import line_scan
    hi = f"สวัสดีครับ คุณ{name} 👋" if name else "สวัสดีครับ 👋"
    return [{"type": "text", "text": f"{hi} นี่คือรายงานตรวจเว็บ {lead['domain']} ฉบับเต็มที่ขอไว้ครับ"}, *line_scan.report_messages(lead)]


def send_report(lead_id: int, name: str = "", reply_token: str | None = None) -> bool:
    """ส่งรายงานเข้า LINE ครั้งเดียวต่อลีด (callback กับ follow มาพร้อมกันได้ จึงจองก่อนส่ง) · ส่งไม่ผ่าน = คืนสิทธิ์ให้ส่งใหม่"""
    from . import line_oa
    if not db.claim_line_report(lead_id):
        return False
    ok = False
    try:
        lead = db.get_lead(lead_id)
        msgs = report_messages(lead, name)
        ok = bool(reply_token and line_oa.reply_messages(reply_token, msgs)) or line_oa.push_messages(lead["line_user_id"], msgs)
    finally:
        if not ok:
            db.update_lead(lead_id, line_report_at=None)
    return ok


def on_follow(uid: str, reply_token: str | None) -> bool:
    """เพิ่งเพิ่มเพื่อนจากปุ่มรับรายงาน → ส่งรายงานแทนการ์ดต้อนรับทั่วไป · คืน False = ให้ส่งการ์ดต้อนรับตามปกติ"""
    since = (dt.datetime.now() - dt.timedelta(days=1)).isoformat(timespec="seconds")
    lead = db.lead_unlocked_by_line(uid, since)
    if not lead:
        return False
    if not lead["line_report_at"]:
        i = db.get_line_identity(uid)
        send_report(lead["id"], (i["display_name"] or "") if i else "", reply_token)
    return True


# ---------------------------------------------------------------- ตรวจการตั้งค่า
def check_result(who: dict) -> tuple[bool, str]:
    """กดทดสอบจากหน้าตั้งค่า: userId ใช้กับ OA ได้จริงไหม (อยู่ provider เดียวกัน) และผูก OA แล้วหรือยัง"""
    from . import line_oa
    c = line_oa.config()
    if not c:
        return False, "เข้า LINE ได้แล้ว แต่ยังไม่ได้เชื่อม LINE OA (ใส่ Channel access token ในหัวข้อ LINE Official Account)"
    if who["friend"] is None:
        return False, "เข้า LINE ได้แล้ว แต่ Login channel ยังไม่ได้ผูก OA: LINE Developers → LINE Login channel → Basic settings → Linked LINE Official Account"
    if not who["friend"]:
        return False, "เข้า LINE ได้แล้ว แต่บัญชีนี้ยังไม่ได้เพิ่ม OA เป็นเพื่อน เพิ่มเพื่อนแล้วกดทดสอบอีกครั้ง"
    try:
        st, _ = _http("GET", f"{line_oa.API}/profile/{who['uid']}", headers={"Authorization": f"Bearer {c['token']}"})
    except httpx.HTTPError:
        return False, "เข้า LINE ได้แล้ว แต่ติดต่อ LINE OA ไม่ได้ ลองทดสอบอีกครั้ง"
    if st == 200:
        return True, f"ใช้ได้ครบ: เข้าด้วย LINE ได้ ({who['name'] or 'ไม่มีชื่อ'}) และ LINE OA รู้จักบัญชีเดียวกัน"
    if st == 404:
        return False, "Login channel อยู่คนละ provider กับ LINE OA ระบบจะจับคู่คนไม่ได้ ต้องสร้าง LINE Login channel ใหม่ใต้ provider เดียวกับ OA"
    return False, f"เข้า LINE ได้แล้ว แต่ LINE OA ตอบผิดปกติ (HTTP {st}) เช็ก Channel access token"
