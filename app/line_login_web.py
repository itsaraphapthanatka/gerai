"""เส้นทางของ LINE Login: ไป LINE → กลับที่ /auth/line/callback → เข้าระบบ / ผูก LINE / ปลดล็อกรายงาน (ตรรกะอยู่ที่ app/line_login.py)"""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import agents as A, db, line_login as LL, pipeline, staff
from .agents_web import _go, _render, _sign_in
from .csrf import require_csrf

router = APIRouter()
CSRF = [Depends(require_csrf)]
NOSTORE = {"Cache-Control": "no-store"}
BIND, BIND_MIN = "line_staff_bind", 15                 # LINE ของทีมงานที่ LINE ยืนยันแล้ว รอใส่รหัสผ่านครั้งแรก (เก็บใน session ที่ลงนาม)
CONFIRM_MIN = 30                                       # ยืนยันรหัสผ่านหนึ่งครั้งใช้ได้กี่นาที


def _need() -> None:
    if not LL.on():
        raise HTTPException(status_code=404)


def _page(request: Request, state: str, status: int = 200, **ctx):
    resp = _render(request, "mk/line_login.html", {"state": state, "agents_on": A.on(request), "email_off": LL.agent_email_off(), **ctx}, status)
    resp.headers.update(NOSTORE)
    return resp


def _leave(request: Request, kind: str, safe: bool = False, **ctx) -> RedirectResponse:
    try:
        return RedirectResponse(LL.begin(request.session, kind, safe=safe, **ctx), status_code=303, headers=NOSTORE)
    except LL.LoginError:
        raise HTTPException(status_code=404)


def safe_next(url: str, prefix: str) -> str:
    """ไปต่อได้เฉพาะหน้าในเว็บเราใต้ prefix เท่านั้น"""
    url = (url or "")[:300]
    ok = re.fullmatch(r"/[A-Za-z0-9_\-./]*(\?[A-Za-z0-9_\-.=&%]*)?(#[A-Za-z0-9_\-]*)?", url)
    return url if ok and "//" not in url and ".." not in url and (url == prefix or url.startswith(prefix + "/")) else ""


# ---------------------------------------------------------------- เข้าระบบ
@router.post("/auth/line/start", dependencies=CSRF)
def line_start(request: Request, kind: str = Form("main"), next: str = Form(""), safe: str = Form("")):
    _need()
    if kind not in ("agent", "main", "app"):
        raise HTTPException(status_code=404)
    return _leave(request, kind, bool(safe), next=next[:300])


CUSTOMER = ("/app", "/brands", "/account")


def customer_next(url: str) -> str:
    return next((x for x in (safe_next(url, p) for p in CUSTOMER) if x), "/app")


@router.get("/auth/line/app")
def line_app(request: Request, next: str = ""):
    """ปุ่มบนการ์ดของลูกค้า: เข้าอยู่แล้ว = ไปหน้านั้นเลย · ยังไม่เข้า = ไป LINE แล้วกลับมาหน้านั้น"""
    to = customer_next(next)
    if request.session.get("tenant_id"):
        return _go(to)
    return _leave(request, "app", next=to) if LL.on() else _go("/login")


def _menu_to(request: Request, to: str) -> tuple[str, str, dict]:
    """ปุ่มในเมนูล่าง → (หน้าที่ไปได้เลยเพราะเข้าอยู่แล้ว, ชนิดการเข้าระบบ, ctx) · 404 = ไม่มีปุ่มนี้"""
    from . import line_menu as M
    who, _, page = to.partition("-")
    s = request.session
    if to == "login":
        return "", "main", {}
    if who == "a" and page in M.AGENT_PAGES:
        p = db.get_partner(s.get(A.SESSION_KEY) or 0)
        return M.agent_path(p, page) if A.on(request) and A._can_login(p) else "", "agent", {"page": page}
    if who == "c" and page in M.CUSTOMER_PAGES:
        t = db.get_tenant(s.get("tenant_id") or 0)
        return M.customer_path(t, page) if t else "", "app", {"page": page}
    if who == "s" and page in M.STAFF_PAGES:
        return M.STAFF_PAGES[page] if s.get("is_admin") else "", "main", {"next": M.STAFF_PAGES[page]}
    raise HTTPException(status_code=404)


@router.get("/auth/line/menu/{to}")
def line_menu_go(request: Request, to: str):
    """ปุ่มในเมนูล่างของ LINE (เมนูเดียวใช้ทุกคน จึงไม่มีลิงก์ส่วนตัว): เข้าอยู่แล้ว = ไปหน้านั้นของคนนี้เลย · ยังไม่เข้า = ไป LINE แล้วกลับมาหน้านั้น"""
    path, kind, ctx = _menu_to(request, to)
    if path:
        return _go(path)
    return _leave(request, kind, **ctx) if LL.on() else _go("/agent/login" if kind == "agent" else "/login")


@router.get("/auth/line/menu")
def liff_page(request: Request):
    """Endpoint URL ของ LIFF ตัวเดียวที่ใช้ทุกปุ่ม (https://liff.line.me/{LIFF ID}?to=s-dash) · ห้าม redirect จากฝั่งเซิร์ฟเวอร์ก่อน liff.init() เสร็จ (ข้อกำหนด LIFF)"""
    from .main import templates
    if not (LL.on() and LL.liff_id()):
        return _go("/login")
    return templates.TemplateResponse(request, "line_liff.html", {"liff_id": LL.liff_id()}, headers={**NOSTORE, "Referrer-Policy": "no-referrer"})


@router.post("/auth/line/liff", dependencies=CSRF)
def liff_enter(request: Request, to: str = Form("login"), id_token: str = Form("")):
    _need()
    path, kind, ctx = _menu_to(request, to)
    if path:
        return _go(path)
    try:
        return _arrive(request, LL.from_liff(id_token, kind, ctx))
    except LL.LoginError as e:
        return _page(request, "error", 400, code=e.code, kind=e.kind)


@router.post("/account/line", dependencies=CSRF)
def account_line(request: Request, act: str = Form("on"), password: str = Form("")):
    """ลูกค้าผูก LINE กับบัญชีเอง (ต้องยืนยันรหัสผ่าน) หรือปิดการเข้าด้วย LINE"""
    from .main import account_page
    t = db.get_tenant(request.session.get("tenant_id") or 0)
    if not t or t["is_admin"]:
        return _go("/login")
    if act == "off":
        db.unlink_tenant_lines(t["id"])
        return account_page(request, t, "ปิดการเข้าด้วย LINE แล้ว")
    _need()
    err = _password_ok(request, t, password)
    return account_page(request, t, err, False) if err else _leave(request, "tenant_link", tid=t["id"])


def _enter_customer(request: Request, t, next: str) -> RedirectResponse:
    from .main import _open_session
    _open_session(request, t, via="line")
    return _go(customer_next(next))


@router.get("/auth/line/callback")
def line_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    try:
        who = LL.finish(request.session, code, state, error)
    except LL.LoginError as e:
        return _page(request, "error", 400, code=e.code, kind=e.kind)
    kind, ctx = who["kind"], who["ctx"]
    if kind == "test":
        ok, msg = LL.check_result(who)
        request.session["line_login_check"] = {"ok": ok, "msg": msg}
        return _go("/admin/settings#line-login")
    if kind == "report":
        lead = db.get_lead_by_token(ctx.get("token") or "")
        if not lead:
            return _go("/audit")
        LL.unlock_report(lead, who)
        return _go(f"/audit/{lead['token']}?line={'add' if who['friend'] is False else 'ok'}")
    if kind == "staff_link":
        return _staff_linked(request, ctx, who)
    if kind == "tenant_link":
        t = db.get_tenant(ctx.get("tid") or 0)
        if not t or t["is_admin"] or request.session.get("tenant_id") != t["id"]:
            return _go("/login")
        db.link_tenant_line(t["id"], who["uid"], "account")
        return _go("/account/password?line=1")
    if kind == "brand":
        from . import brand_line as BL
        src, tok = ctx.get("src") or "", ctx.get("tok") or ""
        bid = BL.resolve(src, tok)                                             # ตรวจซ้ำ: ลิงก์อาจถูกยกเลิกระหว่างอยู่ที่หน้า LINE
        return _go(f"/connect/{'k' if src == 'connect' else 'l'}/{tok}" + (f"?line={BL.link(bid, who, src)}" if bid else ""))
    if kind == "invite":
        p = LL.invite_partner(ctx.get("tok") or "")
        if not p:
            return _page(request, "invite_bad", 400)
        err = LL.link_agent(p, who["uid"], who["name"])
        if err:
            return _page(request, "stop", 409, title="ผูก LINE ไม่ได้", text=err)
        LL.use_invite(ctx["tok"])
        return _enter_agent(request, p)
    if kind == "agent_link":
        p = db.get_partner(ctx.get("pid") or 0)
        if not p or request.session.get(A.SESSION_KEY) != p["id"]:
            return _go("/agent/login")
        err = LL.link_agent(p, who["uid"], who["name"])
        return _go(f"/agent/{p['token']}/settings#notify", err or "ผูก LINE แล้ว ครั้งหน้ากด \"เข้าสู่ระบบด้วย LINE\" ได้เลย")
    return _arrive(request, who)


def _arrive(request: Request, who: dict):
    """LINE ยืนยันตัวแล้ว (หน้าเข้าระบบหรือ LIFF) → เข้าบัญชีที่ผูกไว้"""
    kind, ctx = who["kind"], who["ctx"]
    if kind == "app":
        t = LL.tenant_for(who["uid"], ctx.get("next") or "")
        if t and ctx.get("page"):                                              # มาจากเมนูล่าง: เพิ่งรู้ว่าเป็นบัญชีไหน
            from .line_menu import customer_path
            return _enter_customer(request, t, customer_path(t, ctx["page"]))
        return _enter_customer(request, t, ctx.get("next") or "") if t else _page(request, "unknown", 404, name=who["name"], kind=kind)
    # เข้าระบบ: หน้าเข้าสู่ระบบหลัก = ทีมงานก่อน แล้วตัวแทน · หน้าตัวแทน = ตัวแทนเท่านั้น
    if kind == "main":
        t = LL.staff_for(who["uid"])
        if t:
            from .main import _open_session
            _open_session(request, t, via="line")
            return _go(safe_next(ctx.get("next") or "", "/admin") or "/admin")
        to = safe_next(ctx.get("next") or "", "/admin")
        if to or (LL.staff_line(who["uid"]) and not LL.tenant_for(who["uid"]) and not (A.on(request) and LL.agent_for(who["uid"])[0])):
            request.session[BIND] = {"uid": who["uid"], "name": who["name"], "next": to, "at": int(time.time())}      # มาจากเมนูทีมงาน หรือเป็น LINE ที่รับแจ้งเตือนทีมงาน
            return _go("/auth/line/staff")
        t = LL.tenant_for(who["uid"])
        if t and not (A.on(request) and LL.agent_for(who["uid"])[0]):          # เป็นทั้งตัวแทนและลูกค้า = เข้าหน้าตัวแทนเหมือนเดิม (ปุ่มบนการ์ดลูกค้าเข้าบัญชีลูกค้า)
            return _enter_customer(request, t, "")
    if not A.on(request):
        return _page(request, "unknown", 404, name=who["name"], kind=kind)
    p, why = LL.agent_for(who["uid"])
    if p:
        from .line_menu import agent_path
        return _enter_agent(request, p, agent_path(p, ctx["page"]) if ctx.get("page") else ctx.get("next") or "")
    if why == "unknown":
        cur = db.get_partner(request.session.get(A.SESSION_KEY) or 0) if kind == "agent" else None
        if A._can_login(cur) and not A._get(cur, "line_uid"):       # เพิ่งเข้าแบบเดิมในเบราว์เซอร์นี้ และยังไม่เคยผูก = ผูกให้เลย
            err = LL.link_agent(cur, who["uid"], who["name"])
            return _enter_agent(request, cur) if not err else _page(request, "stop", 409, title="ผูก LINE ไม่ได้", text=err)
        return _page(request, "unknown", 404, name=who["name"], kind=kind)
    if why == "duplicate":
        return _page(request, "stop", 409, title="เข้าไม่ได้: LINE นี้ผูกกับตัวแทนมากกว่าหนึ่งคน", text="เราแจ้งผู้ดูแลให้แล้ว ทักผู้ดูแลทาง LINE เพื่อเลือกบัญชีที่ถูกต้อง")
    return _page(request, "stop", 403, title="บัญชีตัวแทนนี้ใช้งานไม่ได้", text="บัญชียังไม่ได้รับอนุมัติหรือถูกปิด ทักผู้ดูแลทาง LINE")


# ---------------------------------------------------------------- ทีมงานเข้าด้วย LINE ครั้งแรก: ใส่รหัสผ่านครั้งเดียว ผูกแล้วไปหน้าที่กดเลย
def _bind(request: Request) -> dict | None:
    b = request.session.get(BIND)
    if b and int(time.time()) - int(b.get("at") or 0) <= BIND_MIN * 60:
        return b
    request.session.pop(BIND, None)
    return None


@router.get("/auth/line/staff")
def staff_bind(request: Request):
    _need()
    b = _bind(request)
    return _page(request, "staff", name=b["name"]) if b else _go("/login")


@router.post("/auth/line/staff", dependencies=CSRF)
def staff_bind_save(request: Request, email: str = Form(""), password: str = Form("")):
    """การรับแจ้งเตือนทาง LINE ไม่ใช่สิทธิ์เข้าหลังบ้าน จึงต้องพิสูจน์ด้วยรหัสผ่านก่อนผูกเสมอ"""
    from . import security
    from .main import _open_session, verify_pw
    _need()
    b = _bind(request)
    if not b:
        return _go("/login")
    fail = lambda msg, st: _page(request, "staff", st, name=b["name"], error=msg, email=email[:200])
    ip, key = security.client_ip(request), email.strip().lower()[:200]
    if security.login_wait(ip, key):
        return fail("ลองผิดหลายครั้งเกินไป รอ 15 นาทีแล้วลองใหม่", 429)
    t = db.get_tenant_by_email(email.strip())
    if not staff.is_staff(t) or not verify_pw(password, t["password_hash"]):
        security.login_failed(ip, key)
        return fail("อีเมลหรือรหัสผ่านทีมงานไม่ถูกต้อง", 400)
    security.login_ok(ip, key)
    err = LL.link_staff(t["id"], b["uid"])
    if err:
        return fail(err, 409)
    request.session.pop(BIND, None)
    _open_session(request, t)
    db.log_staff(t["id"], "LINE", "/admin/my-line")
    return _go(safe_next(b.get("next") or "", "/admin") or "/admin")


def _enter_agent(request: Request, p, next: str = "") -> RedirectResponse:
    from . import partners
    _sign_in(request, p)
    partners._record(p["id"], "เข้าสู่ระบบด้วย LINE")
    return _go(safe_next(next, f"/agent/{p['token']}") or f"/agent/{p['token']}")


# ---------------------------------------------------------------- ลูกค้าผูก LINE กับแบรนด์ (app/brand_line.py)
@router.get("/connect/l/{token}")
def brand_line_page(request: Request, token: str):
    from . import brand_line as BL
    from .main import templates
    row = BL.lookup(token) if BL.on() else None
    brand = db.get_brand(row["brand_id"]) if row else None
    if brand:
        db.open_brand_line_link(brand["id"])
    return templates.TemplateResponse(request, "brand_line.html", {"brand": brand, "token": token, "line": request.query_params.get("line") or "", "friend_url": BL.add_friend_url() if brand else ""},
                                      status_code=200 if brand else 410, headers={**NOSTORE, "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})


@router.post("/connect/{at}/{token}/line", dependencies=CSRF)
def brand_line_go(request: Request, at: str, token: str):
    from . import brand_line as BL
    src = {"l": "line", "k": "connect"}.get(at)
    if not src:
        raise HTTPException(status_code=404)
    if not BL.on() or not BL.resolve(src, token):
        return _go(f"/connect/{at}/{token}")
    again = (request.session.get(LL.SESSION) or {}).get("kind") == "brand"     # รอบก่อนไปแล้วไม่ได้กลับมาที่เบราว์เซอร์นี้ → ปิดเข้าอัตโนมัติผ่านแอป
    return _leave(request, "brand", safe=again, src=src, tok=token)


# ---------------------------------------------------------------- ลิงก์ผูก LINE ของตัวแทน
@router.post("/auth/line/request", dependencies=CSRF)
def line_request(request: Request, email: str = Form("")):
    """ไม่รู้จัก LINE นี้ → ส่งลิงก์ผูก LINE ไปที่อีเมลที่สมัคร · ข้อความเดียวกันทุกกรณี ไม่บอกว่ามีอีเมลนี้ไหม"""
    _need()
    if not A.on(request):
        raise HTTPException(status_code=404)
    A.request_login(email, to_line=True)
    return _page(request, "sent")


@router.get("/auth/line/invite/{tok}")
def line_invite(request: Request, tok: str):
    _need()
    p = LL.invite_partner(tok)
    return _page(request, "invite", name=A.name_of(p), tok=tok) if p else _page(request, "invite_bad", 404)


@router.post("/auth/line/invite/{tok}", dependencies=CSRF)
def line_invite_go(request: Request, tok: str):
    _need()
    if not LL.invite_partner(tok):
        return _page(request, "invite_bad", 404)
    return _leave(request, "invite", tok=tok)


@router.post("/auth/line/invite/{tok}/enter", dependencies=CSRF)
def line_invite_enter(request: Request, tok: str):
    """เข้าแดชบอร์ดจากลิงก์เลย ไม่ผ่านหน้า LINE (ซึ่งอาจถามอีเมล/รหัสของ LINE) · ใช้ลิงก์ครั้งเดียวเหมือนกัน · ปิดการเข้าด้วยอีเมลแล้ว = ต้องผูก LINE เท่านั้น"""
    from . import partners
    _need()
    p = LL.invite_partner(tok)
    if not p:
        return _page(request, "invite_bad", 404)
    if LL.agent_email_off():
        return _go(f"/auth/line/invite/{tok}")
    if not LL.use_invite(tok):                             # กดพร้อมกันสองเครื่อง = เข้าได้เครื่องเดียว
        return _page(request, "invite_bad", 404)
    _sign_in(request, p)
    partners._record(p["id"], "เข้าสู่ระบบด้วยลิงก์จากคำเชิญผูก LINE")
    return _go(f"/agent/{p['token']}", "" if A._get(p, "line_uid") else "เข้าสู่ระบบแล้ว · ผูก LINE หรือตั้งรหัสผ่านที่หน้า \"ตั้งค่า\" ครั้งหน้าจะได้เข้าเองโดยไม่ต้องขอลิงก์")


@router.post("/agent/{token}/line-connect", dependencies=CSRF)
def agent_line_connect(request: Request, token: str):
    from .agents_web import _agent
    _need()
    p = _agent(request, token)
    return _leave(request, "agent_link", pid=p["id"])


# ---------------------------------------------------------------- ทีมงาน: เปิดเข้าหลังบ้านด้วย LINE ของตัวเอง
def _me(request: Request):
    t = db.get_tenant(request.session.get("tenant_id") or 0) if request.session.get("is_admin") else None
    if not staff.is_staff(t):
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return t


def _password_ok(request: Request, t, password: str) -> str:
    """"" = ถูก · นับครั้งผิดร่วมกับหน้าเข้าสู่ระบบ กันเดารหัสจากเครื่องที่เข้าค้างไว้"""
    from . import security
    from .main import verify_pw
    ip = security.client_ip(request)
    if security.login_wait(ip, t["email"]):
        return "ลองผิดหลายครั้งเกินไป รอ 15 นาทีแล้วลองใหม่"
    if not verify_pw(password, t["password_hash"]):
        security.login_failed(ip, t["email"])
        return "รหัสผ่านไม่ถูกต้อง"
    security.login_ok(ip, t["email"])
    return ""


def _my_line(request: Request, t, error: str = "", notice: str = "", status: int = 200):
    from .main import templates
    return templates.TemplateResponse(request, "admin_my_line.html", {"on": LL.on(), "row": db.line_staff_identities().get(t["id"]), "error": error,
                                                                       "notice": notice, "minutes": CONFIRM_MIN}, status_code=status)


@router.get("/admin/my-line")
def my_line(request: Request, done: str = ""):
    return _my_line(request, _me(request), notice="เปิดแล้ว ครั้งหน้ากด \"เข้าด้วย LINE\" ที่หน้าเข้าสู่ระบบได้เลย" if done == "1" else "")


@router.post("/admin/my-line", dependencies=CSRF)
def my_line_save(request: Request, act: str = Form("on"), password: str = Form("")):
    t = _me(request)
    if act == "off":                                      # ปิดได้เสมอ แม้ LINE Login ถูกปิดทั้งระบบอยู่
        db.set_line_staff(None, t["id"])
        return _my_line(request, t, notice="ปิดการเข้าด้วย LINE ของคุณแล้ว")
    _need()
    err = _password_ok(request, t, password)
    if err:
        return _my_line(request, t, error=err, status=400)
    return _leave(request, "staff_link", tid=t["id"], at=int(time.time()))


def _staff_linked(request: Request, ctx: dict, who: dict):
    t = _me(request)
    if t["id"] != ctx.get("tid"):
        raise HTTPException(status_code=403)
    err = LL.link_staff(t["id"], who["uid"])
    if err:
        return _my_line(request, t, error=err, status=409)
    db.log_staff(t["id"], "LINE", "/admin/my-line")
    return _go("/admin/my-line?done=1")


# ---------------------------------------------------------------- เข้าด้วย LINE แล้วทำเรื่องเงิน/สิทธิ์ = ยืนยันรหัสผ่านก่อน
SENSITIVE = ("finance", "staff", "settings", "accounts", "partners.payouts")


class NeedPassword(Exception):
    pass


def step_up_left(request: Request) -> int | None:
    """ทีมงานที่เข้าด้วย LINE: เหลือเวลาที่ยืนยันรหัสไว้กี่วินาที (0 = ต้องยืนยันใหม่) · None = ไม่ต้องยืนยันเลย"""
    s = request.session
    if not s.get("is_admin") or s.get("auth_via") != "line":
        return None
    return max(0, int(s.get("pw_at") or 0) + CONFIRM_MIN * 60 - int(time.time()))


def check_step_up(request: Request, area: str | None) -> None:
    if area in SENSITIVE and request.method not in ("GET", "HEAD", "OPTIONS") and step_up_left(request) == 0:
        raise NeedPassword()


def ask_password(request: Request):
    if request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"ok": False, "error": "confirm_password", "url": "/admin/confirm-password"}, status_code=403)
    from urllib.parse import quote, urlsplit
    back = safe_next(urlsplit(request.headers.get("referer") or "").path, "/admin") or "/admin"
    return RedirectResponse("/admin/confirm-password?next=" + quote(back), status_code=303)


def _confirm(request: Request, next: str, error: str = "", status: int = 200):
    from .main import templates
    return templates.TemplateResponse(request, "admin_confirm_password.html", {"next": safe_next(next, "/admin") or "/admin", "error": error, "minutes": CONFIRM_MIN},
                                      status_code=status)


@router.get("/admin/confirm-password")
def confirm_page(request: Request, next: str = "/admin", check: str = ""):
    _me(request)
    if check:                                              # หน้าเว็บถามก่อนส่งฟอร์ม (_step_up.html)
        from . import staff
        return JSONResponse({"need": staff.area_for(check) in SENSITIVE and step_up_left(request) == 0})
    return _confirm(request, next)


@router.post("/admin/confirm-password", dependencies=CSRF)
def confirm_save(request: Request, password: str = Form(""), next: str = Form("/admin")):
    err = _password_ok(request, _me(request), password)
    js = request.headers.get("x-requested-with") == "fetch"
    if err:
        return JSONResponse({"ok": False, "error": err}, status_code=400) if js else _confirm(request, next, err, 400)
    request.session["pw_at"] = int(time.time())
    if js:
        return JSONResponse({"ok": True, "left": CONFIRM_MIN * 60})
    return _go(safe_next(next, "/admin") or "/admin")


# ---------------------------------------------------------------- ตั้งค่า
@router.post("/admin/settings/line-login", dependencies=CSRF)
def settings_save(request: Request, channel_id: str = Form(""), secret: str = Form(""), login_on: str = Form(""), gate: str = Form(""), liff_id: str = Form("")):
    from . import flags
    from .main import _settings_ctx, templates
    _me(request)
    err = LL.save_config(channel_id, secret) or LL.save_liff(liff_id)
    if not err and (login_on or gate) and not LL.config():
        err = "ใส่ Channel ID และ Channel secret ก่อนเปิดใช้"
    if not err:
        flags.set_enabled("line_login", bool(login_on))
        flags.set_enabled("line_report_gate", bool(login_on and gate))
        if login_on and gate:
            LL.gate_since()
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=not err, error=err or None), status_code=400 if err else 200)


@router.post("/admin/settings/line-login/test", dependencies=CSRF)
def settings_test(request: Request):
    _me(request)
    if not LL.config():
        return _go("/admin/settings#line-login")
    return _leave(request, "test")


# ---------------------------------------------------------------- รายงานตรวจเว็บ
@router.post("/audit/{token}/line-unlock", dependencies=CSRF)
def report_unlock(request: Request, token: str):
    _need()
    lead = db.get_lead_by_token(token)
    if not lead:
        return _go("/audit")
    return _leave(request, "report", token=token)


@router.get("/audit/{token}/unlock-state")
def report_unlock_state(token: str):
    """หน้าคอมพิวเตอร์ถามว่ามือถือปลดล็อกแล้วหรือยัง"""
    lead = db.get_lead_by_token(token)
    if not lead:
        raise HTTPException(status_code=404)
    return JSONResponse({"open": bool(lead["unlocked_at"])}, headers=NOSTORE)
