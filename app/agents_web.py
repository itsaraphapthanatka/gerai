"""หน้าเว็บของตัวแทนขาย (logic อยู่ app/agents.py) — ทุก route อยู่หลัง flag `sales_agents` · ปิด = 404 เหมือนไม่มีหน้า
สาธารณะ: /s/<slug> (sale page + แชต) · /join/<code> (สมัครเข้าทีม)
ตัวแทน: /agent/<token> (แดชบอร์ด · โปรไฟล์ · อคาเดมี่ · เครื่องมือ) — ลิงก์ลับแบบเดียวกับแดชบอร์ดพาร์ตเนอร์ · POST ต้องมี CSRF
หลังบ้าน: /admin/sales-agents (หมวดพาร์ตเนอร์) · /admin/academy (หมวดการตลาด) — สิทธิ์ตรวจที่ main._staff_guard
ทุกหน้า noindex (หน้าซ้ำกันหลายหน้า ไม่แย่งอันดับเว็บหลัก · หน้าของตัวแทนเป็นลิงก์ลับ)"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from . import agents as A, db
from .csrf import require_csrf

router = APIRouter()
NOINDEX = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer"}
CSRF = [Depends(require_csrf)]


def _404():
    raise HTTPException(status_code=404)


def _need(request: Request) -> None:
    if not A.on(request):
        _404()


def _render(request: Request, name: str, ctx: dict, status: int = 200):
    from .main import templates
    resp = templates.TemplateResponse(request, name, {"preview": True, "lang": "th", "no_lang": True, **ctx}, status_code=status)
    resp.headers.update(NOINDEX)
    return resp


def _go(url: str, notice: str = "") -> RedirectResponse:
    path, _, frag = url.partition("#")                  # ข้อความต้องอยู่ก่อน #ส่วนของหน้า ไม่งั้นเซิร์ฟเวอร์ไม่เห็น
    if frag and re.fullmatch(r"/agent/[^/?#]+", path):
        path += A.dash_sub(frag)                        # ส่วนในหน้าเดียวเดิม → หน้าใหม่ของเมนู CRM
    if notice:
        path += ("&" if "?" in path else "?") + "notice=" + quote(notice)
    return RedirectResponse(path + ("#" + frag if frag else ""), status_code=303)


def _agent(request: Request, token: str, api: bool = False):
    """แดชบอร์ดตัวแทน: ต้องเข้าสู่ระบบด้วยลิงก์ใช้ครั้งเดียวแล้ว (session) และเป็นเจ้าของแดชบอร์ดนี้ · token ใน URL เป็นแค่ที่อยู่ ไม่ใช่รหัสผ่าน"""
    p = db.find_partner(token=token) if token and len(token) >= 16 else None
    if not A.is_agent(p) or p["status"] not in ("active", "paused"):
        _404()
    if request.session.get(A.SESSION_KEY) != p["id"]:
        if api:
            raise HTTPException(status_code=401, detail="เข้าสู่ระบบก่อน")
        from . import line_login
        back = "?next=" + quote(request.url.path) if request.method == "GET" and line_login.on() else ""     # เข้าด้วย LINE แล้วกลับมาหน้าที่กดจากการ์ด
        raise HTTPException(status_code=303, headers={"Location": "/agent/login" + back})   # หลุดจากระบบ/ยังไม่เข้า = หน้าเข้าสู่ระบบหน้าเดียว
    if A.welcome_due(p) and not _WELCOME_OK.fullmatch(f"{request.method} {request.url.path}"):
        # ยังไม่ได้ดูวิดีโอต้อนรับจนจบ: เปิดได้แค่หน้าแดชบอร์ด (ซึ่งมีหน้าต่างวิดีโอบังคับดู) · อย่างอื่นกลับไปดูให้จบก่อน
        if api:
            raise HTTPException(status_code=403, detail="ดูวิดีโอต้อนรับให้จบก่อน")
        raise HTTPException(status_code=303, headers={"Location": f"/agent/{p['token']}"})
    return p



def _clock() -> float:
    """เวลาที่ใช้นับการดูวิดีโอต้อนรับ (แยกไว้ให้ smoke test เลื่อนเวลาได้โดยไม่กระทบคุกกี้ session)"""
    return time.time()

# ระหว่างยังไม่ได้ดูวิดีโอต้อนรับจนจบ: GET หน้าแดชบอร์ดทุกแท็บ (แสดงหน้าต่างวิดีโอ) · ไฟล์วิดีโอ · ปุ่ม "ดูจบแล้ว"
_WELCOME_OK = re.compile(r"(?:(?:GET|HEAD) /agent/[^/]+(?:/(?:find|deals|meet|money|page|team|settings|academy|care(?:/\d+)?|lead/\d+|welcome-video))?"
                         r"|POST /agent/[^/]+/(?:welcome-done|password))")   # ตั้งรหัสผ่านได้ก่อนดูวิดีโอจบ (เรื่องบัญชี)


def _admin(request: Request) -> str:
    from .main import _is_admin
    if not _is_admin(request):                      # ยังไม่เข้าระบบ → ไปหน้าเข้าสู่ระบบ เหมือนหน้าหลังบ้านอื่น
        if request.method in ("GET", "HEAD"):
            from .main import _tid
            raise HTTPException(status_code=303, headers={"Location": "/app" if _tid(request) else "/login"})
        raise HTTPException(status_code=404)
    return request.session.get("email") or "admin"


def _can_pay(request: Request) -> bool:
    """เห็นเลขบัญชี/เลขภาษีตัวแทน = สิทธิ์จ่ายเงินพาร์ตเนอร์ระดับแก้ไข (ฝ่ายขายที่ดูได้อย่างเดียวไม่เห็น)"""
    from . import staff
    from .main import _staff_row
    return staff.can(_staff_row(request), "partners.payouts", "edit")


def _scoped(request: Request) -> bool:
    """ฝ่ายขายภายใน (เห็นหมวดพาร์ตเนอร์แบบดูอย่างเดียว) = ไม่เห็นลีด/แชตลูกค้าของตัวแทน"""
    from . import c360
    from .main import _staff_row
    return c360.scoped(_staff_row(request))


# ---------- หน้า sale page ----------
@router.get("/s/{slug}")
def sale_page(request: Request, slug: str):
    _need(request)
    p = A.by_slug(slug)
    if not p:
        old = A.old_slug(slug)                                  # ชื่อลิงก์เก่าที่แชร์ไปแล้ว → พาไปชื่อใหม่
        if old and old["slug"]:
            return RedirectResponse(f"/s/{old['slug']}", status_code=301)
        return _render(request, "mk/sale_closed.html", {}, status=404)
    if not A.live(p):
        mine = request.session.get(A.SESSION_KEY) == p["id"]
        from .main import _is_admin
        if not (mine or _is_admin(request)):
            return _render(request, "mk/sale_closed.html", {}, status=404)
        why = ("รอทีมเจอ.AI อนุมัติตัวแทน" if p["status"] != "active"
               else "เรียนบท \"กติกา จริยธรรม PDPA\" ในอคาเดมีให้ผ่านแล้วหน้าจะเปิดเอง")
        return _render(request, "mk/sale_page.html", {**A.page_ctx(p), "ref": "", "src": "agent", "slug": p["slug"], "owner_preview": why})
    first = A.first_ref(request.cookies.get("jr_ref", ""))
    ref = first["code"] if first else p["code"]                 # ลิงก์แรกได้: ลูกค้าเคยมาจากลิงก์อื่นที่ยัง active = เครดิตคนแรก
    resp = _render(request, "mk/sale_page.html", {**A.page_ctx(p), "ref": ref, "src": "agent", "slug": p["slug"]})
    if not first:
        resp.set_cookie("jr_ref", p["code"], max_age=A.lock_days() * 86400, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return resp


def _visitor(request: Request) -> str:
    v = request.session.get("ag_vis")
    if not v:
        import secrets
        v = request.session["ag_vis"] = "v" + secrets.token_hex(8)
    return v


@router.post("/s/{slug}/chat", dependencies=CSRF)
async def sale_chat(request: Request, slug: str):
    _need(request)
    p = A.by_slug(slug)
    if not p or not A.live(p):
        _404()
    try:
        body = await request.json()
    except Exception:
        body = {}
    res = A.chat(p, _visitor(request), str(body.get("q") or ""))
    return JSONResponse({"answer": res["answer"], "id": res.get("id"), "ask_contact": bool(res.get("escalate")), "limited": bool(res.get("limited"))})


@router.post("/s/{slug}/contact", dependencies=CSRF)
async def sale_contact(request: Request, slug: str):
    _need(request)
    p = A.by_slug(slug)
    if not p or not A.live(p):
        _404()
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not body.get("consent"):
        return JSONResponse({"ok": False, "error": "ติ๊กยินยอมให้ติดต่อกลับก่อน"})
    ok = A.chat_contact(p, int(body.get("id") or 0), str(body.get("contact") or ""), visitor=_visitor(request))
    return JSONResponse({"ok": ok})


@router.get("/s/{slug}/thread")
def sale_thread(request: Request, slug: str):
    """บทสนทนาของผู้เยี่ยมชมคนนี้ (ตามคุกกี้ session) บนหน้านี้ + คำตอบจากตัวแทน · ไม่สร้างรหัสผู้เยี่ยมชมใหม่"""
    _need(request)
    p = A.by_slug(slug)
    if not p or not A.live(p):
        _404()
    resp = JSONResponse({"items": A.visitor_thread(p, request.session.get("ag_vis") or "")})
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- สมัครเข้าทีม ----------
@router.get("/join/{code}")
def join_page(request: Request, code: str, notice: str = ""):
    _need(request)
    lead = A.by_invite(code)
    if not lead:
        _404()
    return _render(request, "mk/agent_join.html", {"lead_name": A.name_of(lead), "code": code, "industries": A.INDUSTRIES, "notice": notice, "contract": A.contract(),
                                                    "done": False, "error": "", "form": {}})


@router.post("/join/{code}", dependencies=CSRF)
def join_submit(request: Request, code: str, name: str = Form(""), email: str = Form(""), phone: str = Form(""), line_id: str = Form(""),
                industries: list[str] = Form([]), agree: str = Form(""), website: str = Form("")):
    _need(request)
    lead = A.by_invite(code)
    if not lead:
        _404()
    ctx = {"lead_name": A.name_of(lead), "code": code, "industries": A.INDUSTRIES, "notice": "", "done": False, "contract": A.contract(),
           "form": {"name": name, "email": email, "phone": phone, "line_id": line_id}}
    if website.strip():                                   # honeypot
        return _render(request, "mk/agent_join.html", {**ctx, "done": True, "error": ""})
    if not agree:
        return _render(request, "mk/agent_join.html", {**ctx, "error": "ยอมรับกติกาตัวแทนก่อนสมัคร"})
    err, _ = A.apply(name, email, phone, line_id, industries, team_code=code)
    if not err:
        p = db.find_partner(email=A.clean_email(email))
        if A.is_agent(p):
            A.accept_contract(p["id"], _ip(request), request.headers.get("user-agent", ""))
    return _render(request, "mk/agent_join.html", {**ctx, "error": err, "done": not err})


# ---------- เข้าสู่ระบบตัวแทน (ลิงก์ใช้ครั้งเดียวทางอีเมล / ผู้ดูแลออกให้) ----------
LOGIN_SENT = "ถ้าอีเมลนี้เป็นตัวแทนที่ใช้งานอยู่ เราส่งลิงก์เข้าสู่ระบบให้แล้ว (ใช้ได้ครั้งเดียว ภายใน 15 นาที) · ไม่ได้รับ ขอลิงก์จากผู้ดูแลทาง LINE ได้"


KNOWN_KEY = "ag_known"     # เบราว์เซอร์นี้เคยเข้าสู่ระบบเป็นตัวแทนคนไหน (อยู่ต่อหลังออกจากระบบ) → กลับมากรอกอีเมลเข้าได้เลย ไม่ต้องขอลิงก์


def _known(request: Request):
    p = db.get_partner(request.session.get(KNOWN_KEY) or 0)
    return p if A._can_login(p) else None


def _sign_in(request: Request, p):
    request.session[A.SESSION_KEY] = p["id"]
    request.session[KNOWN_KEY] = p["id"]


@router.get("/agent/login")
def agent_login_page(request: Request, other: str = "", link: str = "", email: str = "", next: str = ""):
    """หน้าเข้าสู่ระบบ: อีเมล + รหัสผ่าน (เข้าได้ทุกเครื่อง) · ?link=1 = ขอลิงก์ทางอีเมล (ลืม/ยังไม่ตั้งรหัส)
    เบราว์เซอร์ที่เคยเข้าแล้วออกจากระบบ = กรอกแค่อีเมลก็เข้าได้"""
    _need(request)
    from . import line_login
    if other:
        request.session.pop(KNOWN_KEY, None)
    if line_login.on() and not (other or link or email) or line_login.agent_email_off():
        return _render(request, "mk/agent_login.html", {"state": "line", "next": next[:300], "email_off": line_login.agent_email_off()})
    if link:
        return _render(request, "mk/agent_login.html", {"state": "link"})
    p = _known(request)
    if p and not other:
        return _render(request, "mk/agent_login.html", {"state": "email", "action": "/agent/login/known", "known_name": A.name_of(p)})
    return _render(request, "mk/agent_login.html", {"state": "form"})


@router.post("/agent/login/password", dependencies=CSRF)
def agent_login_password(request: Request, email: str = Form(""), password: str = Form("")):
    _need(request)
    p, err = A.password_login(email, password, _ip(request))
    if not p:
        return _render(request, "mk/agent_login.html", {"state": "form", "error": err, "email": email})
    _sign_in(request, p)
    if A.pw_is_temp(p):                                   # รหัสชั่วคราวจากผู้ดูแล → ตั้งรหัสของตัวเองก่อน
        return _go(f"/agent/{p['token']}/settings#password", "คุณเข้าด้วยรหัสชั่วคราว ตั้งรหัสผ่านของคุณเองด้านล่างก่อน")
    return _go(f"/agent/{p['token']}")


@router.post("/agent/login", dependencies=CSRF)
def agent_login_request(request: Request, email: str = Form("")):
    _need(request)
    A.request_login(email)                                # ข้อความเดียวกันทุกกรณี ไม่บอกว่ามีอีเมลนี้ในระบบไหม
    return _render(request, "mk/agent_login.html", {"state": "sent", "msg": LOGIN_SENT})


@router.get("/agent/login/{tok}")
def agent_login_confirm(request: Request, tok: str):
    """หน้ายืนยัน (ปุ่ม) — ไม่ใช้ลิงก์ตอน GET กันระบบสแกนอีเมลกดลิงก์แทนเจ้าของ · ลิงก์ที่ใช้ไปแล้ว = กรอกอีเมลเข้าต่อ"""
    _need(request)
    if A.login_valid(tok):
        return _render(request, "mk/agent_login.html", {"state": "confirm", "tok": tok})
    if A.link_partner(tok):
        return _render(request, "mk/agent_login.html", {"state": "email", "action": f"/agent/login/{tok}/email"})
    return _render(request, "mk/agent_login.html", {"state": "invalid", "tok": tok})


def _email_signin(request: Request, p, email: str, via: str, action: str):
    err = A.email_login(p, email, via)
    if err:
        return _render(request, "mk/agent_login.html", {"state": "email", "action": action, "error": err, "email": email})
    _sign_in(request, p)
    return _go(f"/agent/{p['token']}")


@router.post("/agent/login/known", dependencies=CSRF)
def agent_login_known(request: Request, email: str = Form("")):
    """เคยเข้าสู่ระบบในเบราว์เซอร์นี้ แล้วออกจากระบบ → กรอกอีเมลที่สมัครเข้าใหม่ได้เลย"""
    _need(request)
    p = _known(request)
    if not p:
        return _go("/agent/login")
    return _email_signin(request, p, email, "เบราว์เซอร์ที่เคยเข้าสู่ระบบ", "/agent/login/known")


@router.post("/agent/login/{tok}/email", dependencies=CSRF)
def agent_login_email(request: Request, tok: str, email: str = Form("")):
    _need(request)
    p = A.link_partner(tok)
    if not p:
        return _render(request, "mk/agent_login.html", {"state": "invalid"})
    return _email_signin(request, p, email, "ลิงก์เข้าสู่ระบบเดิม", f"/agent/login/{tok}/email")


@router.post("/agent/login/{tok}", dependencies=CSRF)
def agent_login_use(request: Request, tok: str):
    _need(request)
    p = A.consume_login(tok)
    if not p:
        return _render(request, "mk/agent_login.html", {"state": "invalid"})
    _sign_in(request, p)
    return _go(f"/agent/{p['token']}")


def _dash_owner(token: str):
    p = db.find_partner(token=token) if token and len(token) >= 16 else None
    if not A._can_login(p):
        _404()
    return p


@router.get("/agent/{token}/signin")
def agent_dash_signin(request: Request, token: str):
    """ลิงก์เก่า (/agent/<token>/signin ที่เคยส่งต่อกัน) → เข้าแล้ว = แดชบอร์ด · ยังไม่เข้า = หน้าเข้าสู่ระบบ /agent/login เท่านั้น"""
    _need(request)
    p = _dash_owner(token)
    return _go(f"/agent/{p['token']}" if request.session.get(A.SESSION_KEY) == p["id"] else "/agent/login")


@router.get("/agent/me")
def agent_me(request: Request):
    _need(request)
    p = db.get_partner(request.session.get(A.SESSION_KEY) or 0)
    return _go(f"/agent/{p['token']}" if A._can_login(p) else "/agent/login")


@router.post("/agent/logout", dependencies=CSRF)
def agent_logout(request: Request):
    _need(request)
    pid = request.session.pop(A.SESSION_KEY, None)
    if pid:
        request.session[KNOWN_KEY] = pid                  # จำไว้ กลับมากรอกอีเมลเข้าได้เลย (ใช้เครื่องคนอื่น = กด "ไม่ใช่คุณ" ลบได้)
    return _go("/agent/login")


# ---------- แดชบอร์ดตัวแทน ----------
def _dash_ctx(p) -> dict:
    is_lead = bool(A._get(p, "is_team_lead"))
    from . import leads as L, partners
    return {"p": p, "has_pw": A.has_password(p), "pw_temp": A.pw_is_temp(p), "name": A.name_of(p), "page_url": A.page_url(p) if p["slug"] else "", "live": A.live(p), "gate": A.gate_ok(p["id"]),
            "leads": A.lead_rows(p), "lead_status": A.lead_statuses(p), "closing": A.closing_for(p),
            "qmenu": A.quote_menu() if A.closing_for(p) else None, "certified": A.certified(p["id"]), "lost_reasons": A.LOST_REASONS,
            "approvals": A.pending_approvals(p) if (is_lead and A.closing_for(p)) else [],
            "cases": _published_cases() if A.closing_for(p) else [],
            "my_help": _AD().my_help(p["id"]) if A.closing_for(p) else [], "help_kinds": _AD().HELP_KINDS,
            **(_meet_ctx(p) if A.closing_for(p) else {}),
            "lines": A.lines(p["id"]), "tot": A.totals(p["id"]), "lst": A.LINE_STATUS_TH, "chats": A.chats_of(p["id"], 50), "threads": A.agent_threads(p),
            "team": A.team_summary(p) if is_lead else None, "is_lead": is_lead,
            "join_url": (f"{partners._base()}/join/{p['invite_code']}" if is_lead and A._get(p, "invite_code") else ""),
            "course": A.course_view(p["id"]), "templates": A.TEMPLATES, "industries": A.INDUSTRIES, "photo_ai_on": A.photo_ai_on(), "line": A.line_info(p), "contract": A.contract(p), "contract_ok": bool(A.contract_accepted(p["id"])), "payout": A.payout_view(p), "banks": A.BANKS, "photo_daily": A.photo_daily(),
            "my_inds": (A._get(p, "industries") or "").split(","), "s": A.settings(), "pool": _pool().view(p), "audit_url": f"/audit?src=agent&ref={p['code']}" if p["code"] else ""}


def _pool():
    from . import agent_pool
    return agent_pool


@router.post("/agent/{token}/pool/{lead_id}/claim", dependencies=CSRF)
def agent_pool_claim(request: Request, token: str, lead_id: int):
    """รับลีดจากกองกลาง (ใครกดก่อนได้ไป · เพดานต่อวัน · ต้องผ่านบทบังคับ)"""
    _need(request)
    p = _agent(request, token)
    msg = _pool().claim(p, lead_id)
    return _go(f"/agent/{token}#lead{lead_id}" if msg.startswith("รับ ") else f"/agent/{token}#pool", msg)


# ---------- เมนู CRM: วันนี้ · ลูกค้าของฉัน · หาลูกค้า · นัดคุย · รายได้ · หน้าขายของฉัน · อคาเดมี่ · ★ ทีมของฉัน · ตั้งค่า ----------
BOARD = [("new", "ใหม่", "ทักครั้งแรก · AI ช่วยร่างข้อความ"), ("contacted", "ติดต่อแล้ว", "จดโน้ต · ชวนนัดคุย"),
         ("meeting", "นัดคุย", "เปิดใบเตรียมคุยก่อนถึงเวลา"), ("met", "คุยแล้ว", "บันทึกหลังคุย แล้วส่งข้อเสนอภายใน 24 ชม."),
         ("quote", "เสนอราคา", "ใบเสนอราคา + แผน 12 เดือน · ระบบเลื่อนให้เอง"),
         ("waiting", "รอลูกค้าตอบ", "ติดตามวันที่ 1-3-7-14 · ระบบเลื่อนให้เอง"), ("won", "ปิดได้ ✓", "ส่งต่องานให้ทีม · ค่าคอม")]
SIDE = [("nurture", "รอจังหวะ"), ("lost", "ไม่ได้ดีล")]
COL_OF = {"draft": "quote", "pending": "quote", "sent": "waiting", "viewed": "waiting", "accepted": "waiting", "claimed": "waiting", "paid": "won"}


def _hint(l) -> tuple[str, bool]:
    """บรรทัดเล็กบนการ์ดดีล + ร้อน (ต้องทำวันนี้) ไหม"""
    m, today = l.get("meet"), dt.date.today().isoformat()
    if l.get("follow"):
        return ("ถึงรอบตัดสินใจ" if l["follow"]["step"] == "decide" else f"ถึงรอบติดตามวันที่ {l['follow']['step']}"), True
    if m and m["status"] == "confirmed":
        return f"นัด {m['when']}", (m.get("start") or "")[:10] == today
    if m and m["status"] == "offered":
        return "รอลูกค้าเลือกเวลานัด", False
    if l["stage"] == "nurture" and l.get("follow_at"):
        return f"กลับมาคุย {l['follow_at'][:10]}", l["follow_at"][:10] <= today
    if l.get("quote") and l["stage"] in COL_OF:
        return f"{l['stage_label']} · {l['quote']['first']:,.0f} บาท" if l["quote"].get("first") else l["stage_label"], False
    return "", l["stage"] == "new"


def _board(rows) -> dict:
    cols = {k: [] for k, _, _ in BOARD} | {k: [] for k, _ in SIDE}
    for l in rows:
        col = COL_OF.get(l["stage"], l["stage"])
        if col not in cols:
            col = "contacted" if col in ("quote_req", "quote") else "new"
        hint, hot = _hint(l)
        cols[col].append({"id": l["id"], "domain": l["domain"] or f"ลีด #{l['id']}", "hint": hint, "hot": hot})
    return {"cols": [{"key": k, "label": lb, "help": h, "cards": cols[k], "auto": k in ("quote", "waiting", "won")} for k, lb, h in BOARD],
            "side": [{"key": k, "label": lb, "cards": cols[k]} for k, lb in SIDE],
            "open": sum(len(cols[k]) for k, _, _ in BOARD if k != "won")}


def _today(p, ctx) -> dict:
    """หน้าแรกของตัวแทน 5 กล่อง: งานด่วนวันนี้ → เส้นทางลูกค้า → ลูกค้าที่ดูแล → รายได้ → ขั้นเริ่มต้น/อคาเดมี่ (มือใหม่ที่ยังไม่ผ่านบทบังคับเห็นขั้นเริ่มต้นก่อน)"""
    from . import agent_home as H
    base, rows, today = f"/agent/{p['token']}", ctx["leads"], dt.date.today().isoformat()
    steps = [("ยอมรับสัญญาตัวแทน", ctx["contract_ok"], f"{base}#contract")] if ctx["contract"]["required"] else []
    steps += [("ผ่านบทบังคับในอคาเดมี่", ctx["gate"] or bool(A._get(p, "gate_waived")), f"{base}/academy"),
             ("ตั้งหน้าขายของคุณ (รูป ข้อความแนะนำตัว กลุ่มธุรกิจ)", bool(p["slug"]) and bool(A._get(p, "bio") or A._get(p, "bio_pending")), f"{base}/page"),
             ("กรอกข้อมูลรับเงิน", ctx["payout"]["set"], f"{base}/money#payout")]
    if ctx["line"]["on"]:
        steps.append(("ผูก LINE รับแจ้งเตือน", ctx["line"]["linked"], f"{base}/settings#notify"))
    steps.append(("รับลีดแรกจากกอง หรือเพิ่มลีดที่หาเอง", bool(rows), f"{base}/find"))
    nxt = next((s for s in steps if not s[1]), None)
    tasks, mine = [], {m["id"] for m in ctx["pool"]["mine"]}
    quiet = {l["id"] for l in A.own_leads(p) if l["status"] == "unsubscribed" or l["unsub_at"]}          # ขอหยุดติดต่อแล้ว = ไม่ชวนให้ทัก
    for m in ctx["pool"]["mine"]:
        tasks.append((0 if m["days_left"] <= 2 else 2, f"บันทึกว่าติดต่อ {m['domain']} แล้ว ภายใน {max(m['days_left'], 0)} วัน ไม่งั้นลีดคืนกอง", f"{base}/lead/{m['id']}", "เปิดดีล"))
    for l in rows:
        dom, mt = l["domain"] or f"ลีด #{l['id']}", l.get("meet")
        if l.get("follow"):
            tasks.append((0, f"ถึงรอบติดตาม {dom} (ข้อเสนอส่งไป {l['follow']['days']} วัน) ข้อความร่างไว้ให้แล้ว", f"{base}/lead/{l['id']}", "เปิดดีล"))
        if mt and mt["status"] == "confirmed":
            tasks.append((0 if (mt.get("start") or "")[:10] == today else 1, f"นัดคุย {dom} {mt['when']}", f"{base}/lead/{l['id']}/prep", "ใบเตรียมคุย"))
        if l["stage"] == "met":
            tasks.append((1, f"คุยกับ {dom} แล้ว ส่งข้อเสนอภายใน 24 ชม.", f"{base}/lead/{l['id']}", "ออกใบเสนอราคา"))
        if l["stage"] == "nurture" and (l.get("follow_at") or "9")[:10] <= today:
            tasks.append((1, f"ถึงวันกลับมาคุยกับ {dom}", f"{base}/lead/{l['id']}", "เปิดดีล"))
        if l["stage"] == "new" and l["id"] not in mine and l["id"] not in quiet:
            tasks.append((2, f"ทัก {dom} ครั้งแรก", f"{base}/lead/{l['id']}" if ctx["closing"] else f"{base}/deals", "เปิดดีล"))
    waiting = sum(1 for t in ctx["threads"] if t.get("waiting"))
    if waiting:
        tasks.append((0, f"มีแชตจากหน้าขายรอคุณตอบ {waiting} ราย", f"{base}/find#chats", "ตอบแชต"))
    if ctx["approvals"]:
        tasks.append((0, f"ใบเสนอราคาของลูกทีมรอคุณอนุมัติ {len(ctx['approvals'])} ใบ", f"{base}/team#approvals", "ตรวจ"))
    tasks.sort(key=lambda t: t[0])
    ps = H.people(p)
    n, mine_c = H.counts(ps), [r for r in ps if r["tenant_id"]]
    care = [{**r, "href": H.href(p, r, ctx["closing"])} for r in mine_c if r["issue"]]
    month = today[:7]
    return {"steps": [{"label": a, "done": b, "href": c} for a, b, c in steps], "next": {"label": nxt[0], "href": nxt[2]} if nxt else None,
            "n_done": sum(1 for s in steps if s[1]), "tasks": [{"urgent": u == 0, "text": t, "href": h, "btn": b} for u, t, h, b in tasks],
            "setup_first": nxt is not None and not (ctx["gate"] or A._get(p, "gate_waived")), "funnel": [{"key": k, "label": lb, "n": n[k], "tone": H.P.STAGES[k][1]} for k, lb in H.FUNNEL],
            "n_cust": len(mine_c), "care": care, "issues": {k: sum(r["issue"]["kind"] == k for r in care) for k in ("renew", "overdue", "risk")},
            "month": round(sum(x["amount"] for x in ctx["lines"] if x["status"] != "void" and (x["created_at"] or "")[:7] == month), 2),
            "pool_left": max(ctx["pool"]["cap"] - ctx["pool"]["used"], 0) if (ctx["pool"]["on"] and not ctx["pool"]["why"]) else None}


CUST_SHOW = 20


def _cust(p, ctx, stage: str, all_: bool) -> dict:
    """รายชื่อ "ลูกค้าของฉัน" แยกแท็บตามขั้น (แท็บที่ไม่มีใครซ่อนไว้ ยกเว้น 5 ขั้นหลัก)"""
    from . import agent_home as H
    ps = H.people(p)
    n = H.counts(ps)
    tab = stage if stage in n else ""
    rs = [r for r in ps if H.in_tab(r["stage"], tab)]
    show = rs if all_ else rs[:CUST_SHOW]
    main = {k for k, _ in H.FUNNEL} | {"", tab}
    return {"tab": tab, "tabs": [{"key": k, "label": lb, "n": n[k]} for k, lb in H.TABS if k in main or n[k]],
            "rows": [{**r, "href": H.href(p, r, ctx["closing"])} for r in show], "more": len(rs) - len(show)}


def _show(request: Request, token: str, tab: str, notice: str = "", lead_id: int | None = None, stage: str = "", all_: bool = False):
    _need(request)
    p = _agent(request, token)
    ctx = {**_dash_ctx(p), "tab": tab, "notice": notice}
    if A.welcome_due(p) and not (tab == "settings" and A.pw_is_temp(p)):   # ครั้งแรกหลังเข้าสู่ระบบ: หน้าต่างวิดีโอต้อนรับกลางจอ ปิดไม่ได้จนกว่าจะดูจบ
        # (ยกเว้นหน้าตั้งค่าตอนยังใช้รหัสชั่วคราว — ให้ตั้งรหัสของตัวเองได้ก่อน แล้วค่อยดูวิดีโอ)
        A.welcome_start(request.session, p["id"], _clock())
        ctx["welcome"] = {"secs": int(A.welcome_seconds() + 0.5)}
    if tab == "today":
        ctx["today"] = _today(p, ctx)
    elif tab == "deals":
        ctx.update(cust=_cust(p, ctx, stage, all_), care=[dict(b) for b in db.brands_of_partner(p["id"])])
        if ctx["closing"]:
            ctx["board"] = _board(ctx["leads"])
        else:                                           # โหมดแนะนำลูกค้าไม่มีหน้าดีลเดียว ปุ่มลบอยู่ในรายการนี้
            by_id = {l["id"]: l for l in A.own_leads(p) if l["source"] == "agent"}
            for l in ctx["leads"]:
                l["del_block"] = A.delete_block(p, by_id.get(l["id"]))
    elif tab == "page":
        ctx.update(qr=A.qr_data_uri(ctx["page_url"]) if ctx["page_url"] else "", assets=[A.asset_for(a, p) for a in A.assets()])
    elif tab == "find":
        ctx["channels"] = A.CHANNELS
    elif tab == "team":
        if not ctx["is_lead"]:
            return _go(f"/agent/{token}", notice)
        from . import agent_home as H
        ctx.update(team_view=H.team(p), join_qr=A.qr_data_uri(ctx["join_url"]) if ctx["join_url"] else "")
    elif tab == "meet":
        if not ctx["closing"]:                          # โหมดแนะนำลูกค้าไม่มีนัดของตัวเอง → ไม่โชว์หน้าว่าง
            return _go(f"/agent/{token}", notice)
        ctx["meetings"] = sorted((l for l in ctx["leads"] if l.get("meet") and l["meet"]["status"] in ("offered", "confirmed") and not l["meet"]["past"]),
                                 key=lambda l: l["meet"].get("start") or "9")
    elif tab == "care":                                 # แบรนด์ลูกค้าที่เจ้าของให้สิทธิ์ดูแล (ระยะ 6)
        ctx.update(care=[dict(b) for b in db.brands_of_partner(p["id"])], care_labels=CARE_LABELS)
        if lead_id is not None:                         # lead_id = brand id ของหน้าแบรนด์เดียว
            b = _care_brand(p, lead_id)
            ctx["cb"] = _care_view(b)
    elif tab == "lead":
        one = [l for l in ctx["leads"] if l["id"] == lead_id]
        if not one:
            _404()
        ctx.update(leads=one, lead=one[0], del_block=A.delete_block(p, db.get_lead(lead_id)))
    return _render(request, "mk/agent_dash.html", ctx)


# ---------- แบรนด์ลูกค้าที่ตัวแทนดูแล (ระยะ 6) ----------
# เจ้าของแบรนด์ให้สิทธิ์เอง (หน้าแบรนด์ → ตัวแทนดูแลแบรนด์) · ถอนได้ทุกเมื่อ · ทุกการกระทำบันทึกให้เจ้าของเห็น
# ตัวแทนทำได้: บันทึก/ข้ามโพสต์นอกเว็บ · แก้ข้อมูลธุรกิจ · ตั้งลิงก์หน้ารีวิว
# ทำไม่ได้: เห็นรายชื่อลูกค้า/ส่งคำขอรีวิว (ความยินยอม PDPA เป็นของเจ้าของ) · การชำระเงิน · แบรนด์ที่ไม่ได้รับสิทธิ์
def _care_brand(p, brand_id: int):
    if not db.brand_partner_ok(brand_id, p["id"]):
        _404()
    b = db.get_brand(brand_id)
    if not b:
        _404()
    return b


def _social_mod():
    from . import social_connect
    return social_connect


def _care_view(b) -> dict:
    from .offsite_content import CHANNELS
    bid = b["id"]
    return {"id": bid, "name": b["name"], "domain": b["domain"], "facts": b["facts"] or "",
            "review_url": (b["review_url"] if "review_url" in b.keys() else None) or "",
            "posts": [dict(x) | {"channel_label": CHANNELS.get(x["channel"], x["channel"])} for x in db.list_offsite_posts(bid, "ready")][:20],
            "posted": len(db.list_offsite_posts(bid, "posted")), "reviews_sent": db.review_contact_counts(bid)["sent"],
            "auto": [(ch, CHANNELS.get(ch, ch)) for ch in _social_mod().active_channels(bid)],
            "approved": [dict(x) | {"channel_label": CHANNELS.get(x["channel"], x["channel"])} for x in db.list_offsite_posts(bid, "approved")][:20],
            "log": [dict(a) for a in db.partner_actions(bid, 20)], "clink": _clink(b)}


def _clink(b) -> dict:
    """ลิงก์เชื่อมเพจล่าสุด + ช่องทางที่เชื่อมแล้ว + จำนวน LINE ลูกค้าที่ระบบส่งถึง (ตัวแทนไม่เห็นตัวบัญชี LINE)"""
    from . import brand_line as BL, connect_link as CL, line_oa
    v = CL.latest(b["id"]) or {}
    if v.get("url"):
        v["text"] = CL.invite_text(b["name"], v["url"], CL.video_url())
        v["share"] = CL.share_url(v["text"])
    v["line_targets"] = len(db.line_users_of_brand(b["id"])) if line_oa.config() else 0
    bl = BL.view(b)
    v["bl"] = {**bl, "people": len(bl["people"])}                               # จำนวนเท่านั้น ไม่บอกชื่อ
    v["conns"] = [(SC_LABELS.get(r["channel"], r["channel"]), r["account_name"] or r["account_id"], r["status"] == "active") for r in db.list_brand_channels(b["id"])]
    return v


SC_LABELS = {"facebook": "Facebook", "instagram": "Instagram", "gbp": "Google Business Profile"}


CARE_LABELS = {"line_link": "สร้างลิงก์ผูก LINE", "line_linked": "ลูกค้าผูก LINE แล้ว", "connect_link": "ส่งลิงก์เชื่อมเพจ", "connected": "ลูกค้าเชื่อมเพจแล้ว", "facts": "แก้ข้อมูลธุรกิจ", "posted": "บันทึกลิงก์โพสต์", "skip": "ข้ามโพสต์", "review_url": "ตั้งลิงก์หน้ารีวิว",
               "approve": "อนุมัติโพสต์อัตโนมัติ", "unapprove": "ยกเลิกอนุมัติโพสต์"}


def _care_write(request: Request, token: str, brand_id: int):
    """ตัวแทนที่ active เท่านั้นที่แก้ได้ (พักไว้ = ดูอย่างเดียว)"""
    _need(request)
    p = _agent(request, token)
    if p["status"] != "active":
        raise HTTPException(status_code=303, headers={"Location": f"/agent/{token}/care/{brand_id}"})
    return p, _care_brand(p, brand_id)


@router.get("/agent/{token}/care")
def agent_care(request: Request, token: str, notice: str = ""):
    """เมนูเดิม "แบรนด์ลูกค้า" รวมอยู่ในหน้าลูกค้าของฉันแล้ว"""
    _need(request)
    _agent(request, token)
    return _go(f"/agent/{token}/deals#care", notice)


@router.get("/agent/{token}/care/{brand_id}")
def agent_care_brand(request: Request, token: str, brand_id: int, notice: str = ""):
    return _show(request, token, "care", notice, lead_id=brand_id)


@router.post("/agent/{token}/care/{brand_id}/facts", dependencies=CSRF)
def agent_care_facts(request: Request, token: str, brand_id: int, facts: str = Form("")):
    p, b = _care_write(request, token, brand_id)
    new = facts.strip()[:4000]
    db.set_brand_facts(brand_id, new)
    db.log_partner_action(brand_id, p["id"], "facts", new[:120] + ("…" if len(new) > 120 else ""))
    return _go(f"/agent/{token}/care/{brand_id}", "บันทึกข้อมูลธุรกิจแล้ว")


@router.post("/agent/{token}/care/{brand_id}/offsite/{post_id}/{act}", dependencies=CSRF)
def agent_care_offsite(request: Request, token: str, brand_id: int, post_id: int, act: str, post_url: str = Form(""), channel: str = Form("")):
    from . import offsite_content
    p, b = _care_write(request, token, brand_id)
    post = db.get_offsite_post(post_id)
    if not post or post["brand_id"] != brand_id or act not in ("posted", "skip", "approve", "unapprove"):
        _404()
    if act == "approve":                                  # โพสต์ผ่านบัญชีที่เจ้าของเชื่อมไว้ (ตัวแทนเชื่อมบัญชีแทนไม่ได้)
        ch = channel.strip()
        if post["status"] != "ready" or ch not in _social_mod().active_channels(brand_id):
            return _go(f"/agent/{token}/care/{brand_id}", "ช่องทางนี้ยังไม่ได้เชื่อม — ให้เจ้าของแบรนด์เชื่อมเพจก่อน")
        db.approve_offsite_post(post_id, ch, f"agent:{p['id']}")
        db.log_partner_action(brand_id, p["id"], "approve", f"#{post_id} {ch}")
        return _go(f"/agent/{token}/care/{brand_id}", "อนุมัติแล้ว ระบบจะโพสต์ให้เมื่อถึงวันที่กำหนด")
    if act == "unapprove":
        if post["status"] == "approved":
            from . import post_auto
            post_auto.cancelled(post)
            db.log_partner_action(brand_id, p["id"], "unapprove", f"#{post_id}")
        return _go(f"/agent/{token}/care/{brand_id}", "ยกเลิกการอนุมัติแล้ว")
    if act == "skip":
        db.set_offsite_post(post_id, "skipped")
        db.log_partner_action(brand_id, p["id"], "skip", f"#{post_id}")
        return _go(f"/agent/{token}/care/{brand_id}", "ข้ามโพสต์แล้ว")
    url = (post_url or "").strip()[:1000]
    if not offsite_content.valid_post_url(url, post["channel"]):
        return _go(f"/agent/{token}/care/{brand_id}", "ลิงก์โพสต์ไม่ถูกต้อง — ใช้ลิงก์ของโพสต์นั้นจากช่องทางเดียวกัน")
    db.set_offsite_post(post_id, "posted", url)
    db.log_partner_action(brand_id, p["id"], "posted", url)
    return _go(f"/agent/{token}/care/{brand_id}", "บันทึกลิงก์โพสต์แล้ว")


@router.post("/agent/{token}/care/{brand_id}/review-url", dependencies=CSRF)
def agent_care_review_url(request: Request, token: str, brand_id: int, review_url: str = Form("")):
    from . import review_requests
    p, b = _care_write(request, token, brand_id)
    url = (review_url or "").strip()[:500]
    if url and not review_requests.valid_review_url(url):
        return _go(f"/agent/{token}/care/{brand_id}", "ลิงก์หน้ารีวิวไม่ถูกต้อง — ใช้ลิงก์ขอรีวิวจาก Google Business Profile หรือหน้ารีวิวของเพจ Facebook")
    db.set_brand_reviews(brand_id, url or None, bool(b["review_auto"]) if "review_auto" in b.keys() else False)
    db.log_partner_action(brand_id, p["id"], "review_url", url or "-")
    return _go(f"/agent/{token}/care/{brand_id}", "บันทึกลิงก์หน้ารีวิวแล้ว")


@router.post("/agent/{token}/care/{brand_id}/connect-link", dependencies=CSRF)
def agent_care_connect_link(request: Request, token: str, brand_id: int):
    """ปุ่มเดียว: ส่งลิงก์เชื่อมเพจ + วิดีโอสอน เข้า LINE ลูกค้าแบรนด์นี้ (ไม่มี LINE = ได้ลิงก์ไปแชร์เอง)"""
    from . import connect_link as CL
    p, b = _care_write(request, token, brand_id)
    r = CL.send(brand_id, f"agent:{p['id']}")
    if r.get("ok"):
        db.log_partner_action(brand_id, p["id"], "connect_link", f"ส่ง LINE {r['sent']} บัญชี" if r["sent"] else "สร้างลิงก์")
    if r.get("sent"):
        msg = f"ส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้าแล้ว {r['sent']} บัญชี — ระบบแจ้งคุณเมื่อลูกค้าเชื่อมเสร็จ"
    elif r.get("reason") == "linefail":
        msg = "สร้างลิงก์แล้ว แต่ส่งเข้า LINE ไม่สำเร็จ ลูกค้าอาจยังไม่ได้เพิ่มเพื่อนหรือบล็อกอยู่ — กด \"แชร์ทาง LINE\" แล้วเลือกแชตของลูกค้า"
    elif r.get("reason") == "recent":
        msg = "เพิ่งส่งเข้า LINE ไปไม่ถึง 10 นาที — รอลูกค้าเปิดก่อน"
    else:
        msg = "สร้างลิงก์แล้ว แต่ระบบยังไม่มี LINE ของลูกค้า — กด \"แชร์ทาง LINE\" แล้วเลือกแชตของลูกค้า"
    return _go(f"/agent/{token}/care/{brand_id}#connect", msg)


@router.post("/agent/{token}/care/{brand_id}/line-link", dependencies=CSRF)
def agent_care_line_link(request: Request, token: str, brand_id: int):
    """ลิงก์ให้ลูกค้าผูก LINE กับแบรนด์ (ตัวแทนเห็นจำนวนที่ผูก ไม่เห็นชื่อ และเอาออกไม่ได้)"""
    from . import brand_line as BL
    p, b = _care_write(request, token, brand_id)
    if not BL.on():
        return _go(f"/agent/{token}/care/{brand_id}#connect", "ยังผูก LINE ไม่ได้ ติดต่อผู้ดูแล")
    BL.create(brand_id, f"agent:{p['id']}")
    db.log_partner_action(brand_id, p["id"], "line_link", "")
    return _go(f"/agent/{token}/care/{brand_id}#bline", "สร้างลิงก์ผูก LINE แล้ว ส่งให้ลูกค้าในแชตได้เลย")


@router.get("/agent/{token}")
def agent_home(request: Request, token: str, notice: str = ""):
    return _show(request, token, "today", notice)


@router.get("/agent/{token}/find")
def agent_find(request: Request, token: str, notice: str = ""):
    return _show(request, token, "find", notice)


@router.get("/agent/{token}/deals")
def agent_deals(request: Request, token: str, notice: str = "", stage: str = "", all: str = ""):
    """ลูกค้าของฉัน: รายชื่อตามขั้น + กระดานดีล + แบรนด์ที่ได้สิทธิ์ดูแล"""
    return _show(request, token, "deals", notice, stage=stage, all_=all == "1")


@router.get("/agent/{token}/meet")
def agent_meetings(request: Request, token: str, notice: str = ""):
    return _show(request, token, "meet", notice)


@router.get("/agent/{token}/money")
def agent_money(request: Request, token: str, notice: str = ""):
    return _show(request, token, "money", notice)


@router.get("/agent/{token}/page")
def agent_salepage(request: Request, token: str, notice: str = ""):
    return _show(request, token, "page", notice)


@router.get("/agent/{token}/team")
def agent_team(request: Request, token: str, notice: str = ""):
    """★ ทีมของฉัน (หัวหน้าทีมเท่านั้น): ตัวเลขลูกทีม · ธงต้องช่วย · อนุมัติใบเสนอราคา · ลิงก์ชวน/QR"""
    return _show(request, token, "team", notice)


@router.post("/agent/{token}/team/{pid}/card", dependencies=CSRF)
def agent_team_card(request: Request, token: str, pid: int, kind: str = Form(""), note: str = Form("")):
    """หัวหน้าทีมส่งการ์ดให้กำลังใจ/ชวนคุยหาลูกทีม (LINE ก่อน ไม่ได้ผูกส่งอีเมล · แบบละ 1 ครั้งต่อวัน)"""
    from . import agent_home as H
    _need(request)
    return _go(f"/agent/{token}#team", H.send_member(_agent(request, token), pid, kind, note))


@router.get("/agent/{token}/settings")
def agent_settings(request: Request, token: str, notice: str = ""):
    return _show(request, token, "settings", notice)


@router.post("/agent/{token}/name", dependencies=CSRF)
def agent_rename(request: Request, token: str, name: str = Form("")):
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}/settings#account", A.rename(p, name, "ตัวแทน")[1])


@router.post("/agent/{token}/password", dependencies=CSRF)
def agent_set_password(request: Request, token: str, password: str = Form(""), password2: str = Form("")):
    """ตั้ง/เปลี่ยนรหัสผ่าน (เข้าสู่ระบบอยู่แล้ว · ลืมรหัส = เข้าด้วยลิงก์ทางอีเมลแล้วตั้งใหม่ที่นี่)"""
    _need(request)
    p = _agent(request, token)
    err = A.set_password(p, password, password2)
    return _go(f"/agent/{token}/settings#account", err or "ตั้งรหัสผ่านแล้ว · ครั้งหน้าเข้าสู่ระบบด้วยอีเมล + รหัสผ่านได้ทุกเครื่อง")


@router.get("/agent/{token}/lead/{lead_id}")
def agent_lead_page(request: Request, token: str, lead_id: int, notice: str = ""):
    """หน้าดีลเดียวที่มีทุกอย่างครบ (สถานะ โน้ต นัด ใบเตรียมคุย ใบเสนอราคา ติดตาม ส่งต่องาน) — เปิดจากการ์ดบนกระดาน"""
    _need(request)
    p = _agent(request, token)
    lead = db.get_lead(lead_id)
    if not A.closing_for(p) or not lead or lead["partner_id"] != p["id"]:
        return _go(f"/agent/{token}/deals", notice)        # ดีลของคนอื่น/ถูกโอนไปแล้ว → กลับกระดาน พร้อมข้อความแจ้งผล
    return _show(request, token, "lead", notice, lead_id)


def _start_audit(p, lead_id: int) -> str:
    """เริ่มตรวจไม่ได้ = ลีดยังอยู่ครบ แค่บอกให้กดตรวจเอง"""
    try:
        return A.start_audit(p, lead_id)[1]
    except Exception:
        return "เริ่มตรวจเว็บไม่สำเร็จ กดตรวจเว็บที่ดีลอีกครั้ง"


@router.post("/agent/{token}/lead/{lead_id}/audit", dependencies=CSRF)
def agent_lead_audit(request: Request, token: str, lead_id: int, back: str = Form("")):
    _need(request)
    p = _agent(request, token)
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        _404()
    msg = _start_audit(p, lead_id)
    return _go(f"/agent/{token}/lead/{lead_id}/prep" if back == "prep" else f"/agent/{token}#lead{lead_id}", msg)


@router.post("/agent/{token}/lead/{lead_id}/delete", dependencies=CSRF)
def agent_lead_delete(request: Request, token: str, lead_id: int):
    """ลบลีดที่ตัวแทนเพิ่มเอง (เพิ่มผิด/ซ้ำ) — มีใบเสนอราคา นัด หรือลูกค้าติดต่อเข้ามาแล้ว = ลบไม่ได้"""
    _need(request)
    p = _agent(request, token)
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return _go(f"/agent/{token}/deals", "ไม่พบดีลนี้ อาจถูกลบหรือโอนไปแล้ว")
    ok, msg = A.delete_lead(p, lead_id)
    return _go(f"/agent/{token}/deals" if ok else f"/agent/{token}#lead{lead_id}", msg)


@router.get("/agent/{token}/lead/{lead_id}/audit-state")
def agent_lead_audit_state(request: Request, token: str, lead_id: int):
    _need(request)
    p = _agent(request, token, api=True)
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        _404()
    return JSONResponse(A.audit_state(lead), headers={"Cache-Control": "no-store"})


@router.post("/agent/{token}/leads/new", dependencies=CSRF)
def agent_add_lead(request: Request, token: str, site: str = Form(""), name: str = Form(""), contact: str = Form(""),
                   note: str = Form(""), consent: str = Form("")):
    _need(request)
    p = _agent(request, token)
    lid, msg = A.add_own_lead(p, site, name, contact, note, bool(consent))
    if lid:
        msg += " · " + _start_audit(p, lid)
    return _go(f"/agent/{token}#lead{lid}" if lid else f"/agent/{token}#addlead", msg)


@router.post("/agent/{token}/profile", dependencies=CSRF)
async def agent_profile(request: Request, token: str, bg: BackgroundTasks, display_name: str = Form(""), phone: str = Form(""), line_id: str = Form(""),
                        bio: str = Form(""), template: str = Form(""), industries: list[str] = Form([]), photo: UploadFile | None = File(None)):
    _need(request)
    p = _agent(request, token)
    msg = A.update_profile(p, display_name, phone, line_id, bio, template, industries)
    if photo is not None and photo.filename:
        data = await photo.read(A.PHOTO_UPLOAD_MAX + 1)
        msg += " · " + A.save_photo(p, data)
        if (db.get_partner(p["id"])["photo_ai_status"] or "") == "queued":
            bg.add_task(A.run_photo_ai, p["id"])           # แต่งรูปหลังส่งหน้ากลับ (ใช้เวลาหลายวินาที)
    return _go(f"/agent/{token}#profile", msg)


@router.post("/agent/{token}/lead/{lead_id}", dependencies=CSRF)
def agent_lead(request: Request, token: str, lead_id: int, status: str = Form(""), note: str = Form(""),
               follow_at: str = Form(""), reason: str = Form("")):
    _need(request)
    p = _agent(request, token)
    if A.closing_for(p):
        return _go(f"/agent/{token}#lead{lead_id}", A.set_deal(p, lead_id, status, note, follow_at, reason))
    return _go(f"/agent/{token}#leads", A.update_lead(p, lead_id, status, note))


@router.post("/agent/{token}/lead/{lead_id}/quote", dependencies=CSRF)
def agent_quote(request: Request, token: str, lead_id: int, cycle: str = Form(""), langs: list[str] = Form([]), promo_id: str = Form("")):
    """ตัวแทนออกใบเสนอราคาจากแคตตาล็อก — ไม่มีช่องราคา (ระบบคำนวณจากตาราง)"""
    _need(request)
    p = _agent(request, token)
    _, msg = A.make_quote(p, lead_id, cycle, langs, int(promo_id) if promo_id.isdigit() else None)
    return _go(f"/agent/{token}#lead{lead_id}", msg)


@router.post("/agent/{token}/quote/{qid}/cancel", dependencies=CSRF)
def agent_quote_cancel(request: Request, token: str, qid: int):
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#leads", A.cancel_quote(p, qid))


def _AD():
    from . import agent_deals
    return agent_deals


@router.get("/agent/{token}/lead/{lead_id}/call")
def agent_call(request: Request, token: str, lead_id: int, notice: str = ""):
    """ขั้น ③ — แบบฟอร์มหลังคุย 5 ช่อง → แนะนำภาษา/รอบจ่าย + ร่างสรุปการคุย"""
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        _404()
    return _call_page(request, p, lead, notice)


def _call_page(request: Request, p, lead, notice: str = "", form: dict | None = None):
    """form = ค่าที่เพิ่งกรอกแต่ไม่ผ่านการตรวจ → โชว์กลับให้แก้ ไม่ต้องพิมพ์ใหม่"""
    from . import catalog as C
    from . import agent_meet as AM, meet as MT
    call = _AD().call_of(lead)
    return _render(request, "mk/agent_call.html", {"recap": MT.recap_state("a", AM.latest(lead["id"], p["id"])), "recap_max": MT.RECAP_MAX, "p": p, "lead": dict(lead), "call": call, "f": form or call, "failed": form is not None,
                                                   "rec": _AD().recommend(call) if (call and form is None) else None,
                                                   "budget": _AD().BUDGET, "langs": C.LANGS, "max_langs": C.MAX_LANGS, "notice": notice,
                                                   "has_quote": A.open_quote(lead["id"]) is not None}, 422 if form is not None else 200)


@router.post("/agent/{token}/lead/{lead_id}/call", dependencies=CSRF)
def agent_call_save(request: Request, token: str, lead_id: int, goal: str = Form(""), langs: list[str] = Form([]), decider: str = Form(""),
                    budget: str = Form(""), concerns: str = Form(""), summary: str | None = Form(None), share: str = Form(""),
                    recap: str = Form("")):
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    form = {"goal": goal, "langs": langs, "decider": decider, "budget": budget, "concerns": concerns, "summary": summary, "share": share == "1", "recap": recap}
    call, note = _AD().save_call(p, lead_id, form, f"agent:{A.name_of(p)}")
    if call is None:
        lead = db.get_lead(lead_id)
        if not lead or lead["partner_id"] != p["id"]:
            _404()
        return _call_page(request, p, lead, note, form)
    if recap.strip():
        from . import agent_meet as AM, meet as MT
        note += " · " + MT.send_recap("a", AM.latest(lead_id, p["id"]), recap, f"agent:{A.name_of(p)}")
    return _go(f"/agent/{token}/lead/{lead_id}/call", note)


@router.post("/agent/{token}/lead/{lead_id}/followed", dependencies=CSRF)
def agent_followed(request: Request, token: str, lead_id: int, qid: int = Form(0), step: int = Form(0), note: str = Form("")):
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    return _go(f"/agent/{token}#lead{lead_id}", _AD().mark_followed(p, lead_id, qid, step, note))


@router.post("/agent/{token}/lead/{lead_id}/close", dependencies=CSRF)
def agent_close_deal(request: Request, token: str, lead_id: int, qid: int = Form(0), status: str = Form(""), follow_at: str = Form(""),
                     reason: str = Form(""), note: str = Form("")):
    """ลูกค้ายังไม่พร้อม/ไม่เอา → ยกเลิกใบที่เปิดอยู่ + ตั้งสถานะในครั้งเดียว"""
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    return _go(f"/agent/{token}#lead{lead_id}", _AD().close_deal(p, lead_id, qid, status, follow_at, reason, note))


@router.post("/agent/{token}/help", dependencies=CSRF)
def agent_help(request: Request, token: str, kind: str = Form(""), body: str = Form(""), lead_id: int = Form(0)):
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    return _go(f"/agent/{token}#help", _AD().ask_help(p, kind, body, lead_id))


# ---------- ช่วง C: นัดคุย · ใบเตรียมคุย · ใบส่งต่อ ----------
def _meet_ctx(p) -> dict:
    from . import agent_meet as AM, agent_handoff as AH
    g = AM.cfg(p)
    return {"cal": g, "cal_ready": AM.ready(p), "meet_formats": AM.FORMATS, "weekdays": AM.AP.WEEKDAY_TH, "kpi": AH.metrics(p),
            "open_slots": [(x, AM.AP.label(x)) for x in AM.slots(p)], "slot_pick": AM.suggest(p)}


def _closing_agent(request: Request, token: str):
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    return p


def _closing_lead(request: Request, token: str, lead_id: int):
    p = _closing_agent(request, token)
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        _404()
    return p, lead


@router.post("/agent/{token}/calendar", dependencies=CSRF)
def agent_calendar(request: Request, token: str, days: list[str] = Form([]), times: str = Form(""), duration_min: str = Form("30"), lead_hours: str = Form("4"),
                   horizon_days: str = Form("14"), blackout: str = Form(""), fmt: str = Form("video", alias="format"), url: str = Form(""), place: str = Form("")):
    """ปฏิทินนัดคุยของตัวแทน"""
    p = _closing_agent(request, token)
    from . import agent_meet as AM
    return _go(f"/agent/{token}#calendar", AM.save_cfg(p, {"days": days, "times": times, "duration_min": duration_min, "lead_hours": lead_hours,
                                                           "horizon_days": horizon_days, "blackout": blackout, "format": fmt, "url": url, "place": place}))


@router.post("/agent/{token}/lead/{lead_id}/meet", dependencies=CSRF)
def agent_meet_action(request: Request, token: str, lead_id: int, action: str = Form(""), slot: list[str] = Form([]), when: str = Form(""),
                      url: str = Form(""), reason: str = Form("")):
    """นัดของดีลนี้: ส่งลิงก์ · บันทึกนัดที่ตกลงแล้ว · ใส่ลิงก์ประชุม · ยกเลิก · ลูกค้าไม่มา"""
    p, _lead = _closing_lead(request, token, lead_id)
    from . import agent_meet as AM
    if action == "offer":
        note = AM.offer(p, lead_id, slot)
    elif action == "set":
        note = AM.book_by_agent(p, lead_id, when)
    elif action == "url":
        note = AM.set_url(p, lead_id, url)
    elif action == "cancel":
        note = AM.agent_cancel(p, lead_id, reason)
    elif action == "no-show":
        note = AM.result(p, lead_id, True)
    else:
        note = "ไม่รู้จักคำสั่ง"
    return _go(f"/agent/{token}#lead{lead_id}", note)


@router.get("/agent/{token}/lead/{lead_id}/prep")
def agent_prep_page(request: Request, token: str, lead_id: int, notice: str = "", ind: str = ""):
    """ขั้น ② — ใบเตรียมคุย"""
    p, lead = _closing_lead(request, token, lead_id)
    from . import agent_meet as AM, agent_prep as PR, partners
    return _render(request, "mk/agent_prep.html", {"p": p, "lead": dict(lead), "v": PR.build(p, lead, ind), "meet": AM.card(p, lead), "industries": A.INDUSTRIES,
                                                   "max_pick": PR.MAX_PICK, "notice": notice, "cases": _published_cases(),
                                                   "audit": A.audit_state(lead),
                                                   "report": f"{partners._base()}/audit/{lead['token']}" if lead["token"] and lead["audit_at"] else ""})


@router.post("/agent/{token}/lead/{lead_id}/prep", dependencies=CSRF)
def agent_prep_save(request: Request, token: str, lead_id: int, ind: str = Form(""), picks: list[str] = Form([])):
    p, _lead = _closing_lead(request, token, lead_id)
    from . import agent_prep as PR
    return _go(f"/agent/{token}/lead/{lead_id}/prep", PR.save(p, lead_id, ind, picks))


def _handoff_page(request: Request, p, lead, notice: str = "", form: dict | None = None):
    from . import agent_handoff as AH
    v = AH.view(AH.quote_of(lead["id"]))
    if not v:
        _404()
    return _render(request, "mk/agent_handoff.html", {"p": p, "lead": dict(lead), "v": v, "f": form or (v if v.get("at") else AH.prefill(lead)), "failed": form is not None,
                                                      "channels": AH.CHANNELS, "notice": notice}, 422 if form is not None else 200)


@router.get("/agent/{token}/lead/{lead_id}/handoff")
def agent_handoff_page(request: Request, token: str, lead_id: int, notice: str = ""):
    """ขั้น ⑧ — ใบส่งต่อทีมส่งมอบ (เปิดหลังยืนยันยอด)"""
    return _handoff_page(request, *_closing_lead(request, token, lead_id), notice)


@router.post("/agent/{token}/lead/{lead_id}/handoff", dependencies=CSRF)
def agent_handoff_save(request: Request, token: str, lead_id: int, promises: str = Form(""), contact_name: str = Form(""), contact_value: str = Form(""),
                       channel: str = Form(""), best_time: str = Form(""), web_owner: str = Form(""), notes: str = Form(""), kickoff: str = Form("")):
    p, lead = _closing_lead(request, token, lead_id)
    from . import agent_handoff as AH
    form = {"promises": promises, "contact_name": contact_name, "contact_value": contact_value, "channel": channel, "best_time": best_time,
            "web_owner": web_owner, "notes": notes, "kickoff": kickoff == "1"}
    ok, note = AH.save(p, lead_id, form)
    if not ok:
        return _handoff_page(request, p, lead, note, form)
    return _go(f"/agent/{token}#lead{lead_id}", note)


def _meeting(request: Request, tok: str):
    from . import agent_meet as AM
    m = (AM.by_token(tok) if A.on(request) and A.closing_on() else None) or AM.AP.by_token(tok)       # นัดของตัวแทน หรือนัดของทีม (app/meet.py)
    if not m:
        _404()
    return m


def _team(m) -> bool:
    return "partner_id" not in m.keys()


def _team_page(request: Request, a, errors: dict | None = None, notice: str = "", move: bool = False):
    from . import meet as MT
    x, why, moving = MT.info("t", a), MT.team_state(a), move or bool(errors)
    lead = db.get_lead(a["lead_id"])
    open_ = [(s, MT.AP.label(s)) for s in MT.all_slots(lead) if s != a["slot_start"]] if moving and not why else []
    by = (MT.AP.history(a) or [{}])[-1].get("by")
    return _render(request, "mk/meet.html", {
        "m": {**dict(a), "cancelled_by": by}, "team": True, "agent": x["host"], "photo": "", "why": why, "when": x["when"], "offered": [], "other": open_, "fmt": x["fmt"],
        "where": x["where"], "meet_url": x["url"], "consent": "", "form": {}, "errors": errors or {}, "notice": notice, "move": moving, "has_phone": True, "has_email": True}, 422 if errors else 200)


def _meet_page(request: Request, m, form: dict | None = None, errors: dict | None = None, notice: str = "", move: bool = False):
    from . import agent_meet as AM
    lead, p, why = AM.page_state(m)
    lb = AM.AP.label
    ch = AM.choices(m, p) if not why else {"offered": [], "other": []}
    return _render(request, "mk/meet.html", {
        "m": dict(m), "agent": A.name_of(p) if p else "", "photo": (p["photo"] if p else "") or "", "why": why, "when": lb(m["slot_start"]) if m["slot_start"] else "",
        "offered": [(x, lb(x)) for x in ch["offered"]], "other": [(x, lb(x)) for x in ch["other"]], "fmt": AM.FORMATS.get(m["format"], ""),
        "where": AM._where(m, p) if p else "", "meet_url": AM.meet_url(m, p) if p else "", "consent": AM.CONSENT, "form": form or {}, "errors": errors or {},
        "notice": notice, "move": move or (bool(errors) and m["status"] == "confirmed"), "has_phone": bool(lead and lead["contact"]), "has_email": bool(lead and lead["email"])}, 422 if errors else 200)


@router.get("/meet/{tok}")
def meet_page(request: Request, tok: str, notice: str = "", move: int = 0):
    """หน้าเลือกเวลานัดของลูกค้า (ลิงก์ลับต่อดีล)"""
    m = _meeting(request, tok)
    return (_team_page if _team(m) else _meet_page)(request, m, notice=notice, move=bool(move))


@router.post("/meet/{tok}", dependencies=CSRF)
def meet_book(request: Request, tok: str, slot: str = Form(""), name: str = Form(""), email: str = Form(""), phone: str = Form(""), consent: str = Form("")):
    m = _meeting(request, tok)
    from . import agent_meet as AM, meet as MT
    if _team(m):
        if MT.team_state(m):
            return _team_page(request, m)
        err = MT.team_move(m, slot)
        return _team_page(request, m, {"slot": err}) if err else _go(f"/meet/{tok}", "เลื่อนนัดแล้ว")
    form = {"slot": slot, "name": name, "email": email, "phone": phone, "consent": consent == "1"}
    ok, errors = AM.book(m, form)
    if not ok:
        return _meet_page(request, AM.by_token(tok), form, errors)
    return _go(f"/meet/{tok}", "ยืนยันเวลาแล้ว")


@router.post("/meet/{tok}/cancel", dependencies=CSRF)
def meet_cancel(request: Request, tok: str, reason: str = Form("")):
    m = _meeting(request, tok)
    from . import agent_meet as AM, meet as MT
    if _team(m):
        if not MT.team_state(m):
            MT.cancel_by_customer("t", m)
        return _go(f"/meet/{tok}")
    if not AM.page_state(m)[2] and m["status"] == "confirmed":
        AM.cancel(m, "customer", " ".join(reason.split())[:300])
    return _go(f"/meet/{tok}")


@router.get("/meet/{tok}/invite.ics")
def meet_ics(request: Request, tok: str):
    m = _meeting(request, tok)
    from . import agent_meet as AM, meet as MT
    if _team(m):
        if MT.team_state(m):
            _404()
        x = MT.info("t", m)
        body = AM.ics_text(f"teammeet-{x['id']}", x["start"], x["minutes"], f"นัดคุยกับเจอ.AI ({x['host']})", (x["url"] or x["where"]) + "\nเลื่อนหรือยกเลิก: " + MT.page_url(x), x["url"] or x["place"])
    else:
        _l, p, why = AM.page_state(m)
        if why or m["status"] != "confirmed":
            _404()
        body = AM.ics(m, p)
    return Response(body, media_type="text/calendar; charset=utf-8", headers={**NOINDEX, "Content-Disposition": 'attachment; filename="jorai-meeting.ics"'})


def _own_quote(p, qid: int):
    """ใบของลีดที่เป็นของตัวแทนคนนี้เท่านั้น"""
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"]) if q else None
    if not q or not lead or lead["partner_id"] != p["id"]:
        _404()
    return q, lead


@router.get("/agent/{token}/quote/{qid}/plan")
def agent_plan(request: Request, token: str, qid: int, notice: str = ""):
    """ขั้น ③½ — แผนงาน 12 เดือนแนบใบเสนอราคา"""
    from . import sales_assets as SA, quotes as Q
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    q, lead = _own_quote(p, qid)
    return _render(request, "mk/agent_plan.html", {"p": p, "q": dict(q), "lead_site": lead["site_url"], "plan": SA.get_plan(q),
                                                   "locked": SA._editable(q), "cat": Q.catalog_info(q) if Q.is_catalog(q) else None,
                                                   "note": SA.PLAN_NOTE, "max_q": SA.MAX_Q, "max_do": SA.MAX_DO, "notice": notice,
                                                   "quote_url": f"/q/{q['token']}"})


@router.post("/agent/{token}/quote/{qid}/plan", dependencies=CSRF)
async def agent_plan_save(request: Request, token: str, qid: int):
    from . import sales_assets as SA
    _need(request)
    p = _agent(request, token)
    if not A.closing_for(p):
        _404()
    q, lead = _own_quote(p, qid)
    form = await request.form()
    act = form.get("act") or "save"
    who = f"agent:{A.name_of(p)}"
    if act == "create":
        _, note = SA.make_plan(q, lead, who)
    else:
        dos = {k[3:]: str(v) for k, v in form.items() if k.startswith("do_")}
        note = SA.save_plan(q, str(form.get("questions") or ""), dos, who, confirm=(act == "confirm"))
        if act == "confirm" and note.startswith("ยืนยันแผนแล้ว"):
            db.add_lead_event(lead["id"], "agent_quote", f"ตัวแทน {A.name_of(p)} ยืนยันแผน 12 เดือนของใบ {q['number']}", who)
    return _go(f"/agent/{token}/quote/{qid}/plan", note)


@router.post("/agent/{token}/quote/{qid}/approve", dependencies=CSRF)
def agent_quote_approve(request: Request, token: str, qid: int, ok: str = Form(""), note: str = Form("")):
    """หัวหน้าทีมอนุมัติ/ไม่อนุมัติใบของลูกทีมที่ยังไม่ได้ใบรับรอง"""
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#approvals", A.approve_quote(p, qid, ok == "1", note))


@router.post("/agent/{token}/contract", dependencies=CSRF)
def agent_contract(request: Request, token: str, agree: str = Form("")):
    _need(request)
    p = _agent(request, token)
    if not agree:
        return _go(f"/agent/{token}#contract", "ติ๊กยอมรับก่อน")
    return _go(f"/agent/{token}", A.accept_contract(p["id"], _ip(request), request.headers.get("user-agent", "")))


def _ip(request: Request) -> str:
    from .security import client_ip
    return client_ip(request)


@router.post("/agent/{token}/payout", dependencies=CSRF)
def agent_payout(request: Request, token: str, holder: str = Form(""), bank: str = Form(""), account: str = Form(""),
                 tax_id: str = Form(""), address: str = Form("")):
    _need(request)
    return _go(f"/agent/{token}#payout", A.set_payout(_agent(request, token), holder, bank, account, tax_id, address))


@router.post("/agent/{token}/line-unlink", dependencies=CSRF)
def agent_line_unlink(request: Request, token: str):
    _need(request)
    return _go(f"/agent/{token}#notify", A.unlink_line(_agent(request, token)))


@router.post("/agent/{token}/reply", dependencies=CSRF)
def agent_reply(request: Request, token: str, chat_id: int = Form(0), body: str = Form("")):
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#chats", A.reply(p, chat_id, body))


@router.post("/agent/{token}/photo-ai", dependencies=CSRF)
def agent_photo_ai(request: Request, token: str):
    """ลองให้ AI แต่งรูปใหม่อีกครั้ง (นับโควตาต่อวัน)"""
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#profile", A.run_photo_ai(p["id"]))


@router.post("/agent/{token}/photo-choose", dependencies=CSRF)
def agent_photo_choose(request: Request, token: str, which: str = Form("")):
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#profile", A.choose_photo(p, which))


@router.post("/agent/{token}/slug", dependencies=CSRF)
def agent_slug(request: Request, token: str, slug: str = Form("")):
    _need(request)
    p = _agent(request, token)
    return _go(f"/agent/{token}#link", A.set_slug(p, slug) or "ชื่อลิงก์เดิม ไม่ได้เปลี่ยน")


@router.get("/agent/{token}/academy")
def agent_academy(request: Request, token: str, notice: str = ""):
    _need(request)
    p = _agent(request, token)
    return _show(request, token, "academy", notice)


@router.get("/agent/{token}/lesson/{lid}")
def agent_lesson(request: Request, token: str, lid: int, notice: str = ""):
    _need(request)
    p = _agent(request, token)
    l = A.lesson(lid, p=p)
    if not l or not l["published"]:
        _404()
    pr = A.progress(p["id"]).get(lid)
    wrong = {int(x) for x in request.query_params.get("wrong", "").split(",") if x.isdigit()}
    ls = A.lessons(p=p)
    idx = next((i for i, x in enumerate(ls) if x["id"] == lid), -1)
    nxt = ls[idx + 1] if 0 <= idx < len(ls) - 1 else None
    return _render(request, "mk/agent_lesson.html", {"p": p, "l": l, "quiz": A.quiz_of(l), "embed": A.embed_url(l["video_url"]),
                                                     "video": bool(A.video_file(l)), "level": A.level_of(l["module"]), "wrong": wrong,
                                                     "done": bool(pr and pr["passed"]), "notice": notice, "next": nxt, "total": max((x["module"] for x in ls), default=0),
                                                     "is_exam": l["module"] == A.EXAM_EP, "gate": A.gate_ok(p["id"])})


@router.get("/agent/{token}/video/{lid}")
def agent_video(request: Request, token: str, lid: int):
    """วิดีโอบทเรียนจากไฟล์ของเราเอง (รองรับ Range ให้กรอวิดีโอได้) · ดูได้เฉพาะตัวแทนเจ้าของลิงก์ที่เข้าสู่ระบบ
    หลุดจากระบบ = 401 (ไม่ใช่ 303 ไปหน้าเว็บ ซึ่ง <video> เล่นไม่ได้และไม่บอกอะไร) → หน้าบทเรียนพาไป /agent/login เอง"""
    _need(request)
    p = _agent(request, token, api=True)
    l = A.lesson(lid, p=p)
    f = A.video_file(l) if l and l["published"] else None
    if not f:
        _404()
    return FileResponse(f, media_type="video/mp4", headers={**NOINDEX, "Cache-Control": "private, max-age=86400"})


@router.get("/agent/{token}/welcome-video")
def agent_welcome_video(request: Request, token: str):
    """วิดีโอต้อนรับตัวแทน (ไฟล์ welcome.mp4 ใน uploads/academy หรือ app/academy_media) · หลุดจากระบบ = 401 เหมือนวิดีโอบทเรียน"""
    _need(request)
    _agent(request, token, api=True)
    f = A.welcome_file()
    if not f:
        _404()
    return FileResponse(f, media_type="video/mp4", headers={**NOINDEX, "Cache-Control": "private, max-age=3600"})


@router.post("/agent/{token}/welcome-done", dependencies=CSRF)
def agent_welcome_done(request: Request, token: str):
    """ปุ่มหลังวิดีโอต้อนรับจบ · เซิร์ฟเวอร์เช็กเวลาเองว่าเปิดดูนานพอ (ข้ามด้วยการแก้หน้าเว็บไม่ได้)"""
    _need(request)
    p = _agent(request, token, api=True)
    ok, msg = A.welcome_finish(p, request.session, _clock())
    return JSONResponse({"ok": ok, "msg": msg}, status_code=200 if ok else 409)


@router.post("/agent/{token}/lesson/{lid}", dependencies=CSRF)
async def agent_lesson_submit(request: Request, token: str, lid: int):
    _need(request)
    p = _agent(request, token)
    form = await request.form()
    l = A.lesson(lid, p=p)
    n = len(A.quiz_of(l)) if l else 0
    answers = []
    for i in range(n):
        try:
            answers.append(int(form.get(f"q{i}", -1)))
        except ValueError:
            answers.append(-1)
    ok, right, total = A.submit_lesson(p["id"], lid, answers)
    if not total:
        msg = "บันทึกว่าเรียนจบแล้ว" if ok else "บันทึกไม่ได้"
    else:
        msg = f"ผ่านแล้ว ถูก {right}/{total} ข้อ · ดูเฉลยด้านล่าง" if ok else f"ถูก {right}/{total} ข้อ — ต้องถูกทุกข้อ ดูวิดีโอช่วงที่เกี่ยวข้องแล้วทำใหม่"
    if ok and A.gate_passed(p["id"]) and l and l["required"]:
        msg += " · หน้า sale page ของคุณเปิดได้แล้ว และเข้าสอบ Roleplay ได้"
    if total and not ok and l:
        bad = ",".join(str(i) for i, g in enumerate(A.grade_quiz(l, answers)) if not g)
        return _go(f"/agent/{token}/lesson/{lid}?wrong={bad}#quiz", msg)
    return _go(f"/agent/{token}/lesson/{lid}#quiz", msg)


@router.get("/agent/{token}/exam")
def agent_exam(request: Request, token: str, notice: str = ""):
    _need(request)
    p = _agent(request, token)
    return _render(request, "mk/agent_exam.html", {"p": p, "gate": A.gate_ok(p["id"]), "cur": A.exam_current(p["id"]),
                                                   "history": A.exam_history(p["id"]), "course": A.course_view(p["id"]),
                                                   "rubric": A.exam_rubric(p=p), "rubric_of": A.exam_rubric, "closing": A.closing_for(p), "critical": A.EXAM_CRITICAL, "pass_mark": A.EXAM_PASS,
                                                   "scenarios": A.EXAM_SCENARIOS, "min_turns": A.EXAM_MIN_TURNS, "max_turns": A.EXAM_MAX_TURNS,
                                                   "notice": notice})


@router.post("/agent/{token}/exam/start", dependencies=CSRF)
def agent_exam_start(request: Request, token: str):
    _need(request)
    p = _agent(request, token)
    _, msg = A.exam_start(p)
    return _go(f"/agent/{token}/exam", msg)


@router.post("/agent/{token}/exam/say", dependencies=CSRF)
async def agent_exam_say(request: Request, token: str):
    _need(request)
    p = _agent(request, token, api=True)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    return JSONResponse(A.exam_say(p, str(body.get("text") or "")), headers=NOINDEX)


@router.post("/agent/{token}/exam/grade", dependencies=CSRF)
def agent_exam_grade(request: Request, token: str):
    _need(request)
    p = _agent(request, token)
    _, msg = A.exam_grade(p)
    return _go(f"/agent/{token}/exam#result", msg)


@router.get("/agent/{token}/certificate")
def agent_certificate(request: Request, token: str):
    _need(request)
    p = _agent(request, token)
    cert = A.certificate(p)
    if not cert:
        return _go(f"/agent/{token}/academy", "ใบรับรองออกให้เมื่อผ่านตอนที่ 7 และสอบ Roleplay ผ่าน")
    return _render(request, "mk/agent_certificate.html", {"p": p, "cert": cert})


@router.get("/agent/{token}/tools")
def agent_tools(request: Request, token: str):
    """เมนูเดิม "เครื่องมือขาย" แยกไปอยู่ หาลูกค้า (AI ร่างข้อความ) · หน้าขายของฉัน (QR คลังสื่อ) · อคาเดมี่ (ฝึกขายกับ AI)"""
    return RedirectResponse(f"/agent/{token}/find#draft", status_code=303)


@router.post("/agent/{token}/draft", dependencies=CSRF)
async def agent_draft(request: Request, token: str):
    _need(request)
    p = _agent(request, token, api=True)
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        variant = max(0, min(50, int(body.get("variant") or 0)))
    except (TypeError, ValueError):
        variant = 0
    return JSONResponse(A.draft(p, str(body.get("industry") or ""), str(body.get("channel") or ""), variant=variant))


@router.post("/agent/{token}/roleplay", dependencies=CSRF)
async def agent_roleplay(request: Request, token: str):
    _need(request)
    p = _agent(request, token, api=True)
    try:
        body = await request.json()
    except Exception:
        body = {}
    hist = body.get("history") if isinstance(body.get("history"), list) else []
    return JSONResponse(A.roleplay(p, str(body.get("industry") or ""), hist))


# ---------- หลังบ้าน ----------
@router.get("/admin/sales-agents")
def admin_agents(request: Request, notice: str = ""):
    _need(request)
    _admin(request)
    return _agents_page(request, notice)


def _is_error(note: str) -> bool:
    """ข้อความผลของหน้าตัวแทนขายเป็นข้อผิดพลาดไหม (แถบแดง) — ฟังก์ชันที่บันทึกคืนเป็นข้อความล้วน"""
    return any(x in note for x in ("ไม่ได้", "ติ๊กยืนยัน", "ไม่ถูกต้อง", "สั้นเกินไป", "อยู่แล้ว —", "ต้องเล่าผล")) or note.startswith(
        ("ไม่พบ", "ไม่ใช่", "ไม่รู้จัก", "ใส่", "กรอก", "เลือก", "ต้อง", "ตั้งชื่อ", "ส่วนลดต้อง", "วันหมดเขตต้อง", "วันเริ่มต้อง"))


def _agents_page(request: Request, notice: str = "", login_link: dict | None = None, temp_pw: dict | None = None, line_invite: dict | None = None):
    rows = []
    names = {}
    ags = A.list_agents()
    for a in ags:
        names[a["id"]] = A.name_of(a)
    for a in ags:
        rows.append({"a": a, "name": A.name_of(a), "lead": names.get(A._get(a, "team_lead_id")), "gate": A.gate_passed(a["id"]),
                     "leads": len(A.own_leads(a)), "tot": A.totals(a["id"]), "chats": A.chat_count(a["id"]),
                     "contract": bool(A.contract_accepted(a["id"])),
                     "signin": "LINE" if A._get(a, "line_uid") else "อีเมล" if A.has_password(a) or A.has_signed_in(a["id"]) else "ยังไม่เคย"})
    rows.sort(key=lambda r: r["a"]["status"] != "applied")          # รออนุมัติขึ้นก่อน
    leads_ = [] if _scoped(request) else [l for l in db.list_leads(None, 5000) if l["partner_id"] and l["partner_id"] in names]
    return _render(request, "admin_sales_agents.html", {"rows": rows, "reviews": A.pending_reviews(), "s": A.settings(), "notice": notice, "notice_bad": _is_error(notice),
                                                        "heads": [a for a in ags if A._get(a, "is_team_lead")], "names": names,
                                                        "agent_leads": leads_, "lines": A.lines()[:200], "lst": A.LINE_STATUS_TH,
                                                        "login_link": login_link, "temp_pw": temp_pw, "line_invite": line_invite, "line_stats": _line_stats(), "contract": A.contract(), "contract_closing": A.contract(closing=True), "closing": A.closing_on(), "rollout": _rollout(request),
                                                        "promos": _promos(), "cat_cycles": _cat_cycles(), **_case_ctx(request), "help_rows": _help_rows(request),
                                                        "contract_count": sum(1 for r in rows if r["contract"])})


def _line_stats() -> dict:
    from . import line_login
    return line_login.agent_stats()


def _rollout(request: Request) -> dict | None:
    from . import agent_rollout as RO, staff
    from .main import _staff_row
    return RO.view() if staff.is_owner(_staff_row(request)) else None


def _promos() -> list[dict]:
    from . import catalog
    return [{"p": p, "usable": catalog.promo_usable(p), "cycles": catalog.promo_cycles_text(p)} for p in catalog.list_promos()[:30]]


def _published_cases() -> list[dict]:
    from . import sales_assets as SA
    return SA.published()


@router.get("/case/{cid}")
def case_page(request: Request, cid: str):
    """การ์ดเคสที่ตัวแทนแชร์ — เปิดได้เมื่อเจ้าของบันทึกหนังสือยินยอมแล้ว และมีผลตรวจจริงเท่านั้น"""
    from . import sales_assets as SA
    if not A.closing_on():
        _404()
    c = SA.get_case(cid)
    card = SA.build_card(c) if (c and c.get("consent")) else None
    if not card:
        _404()
    return _render(request, "mk/case_card.html", {"card": card})


def _help_rows(request: Request) -> list[dict]:
    """คำขอความช่วยเหลือจากตัวแทน — ชื่อเว็บลูกค้าเห็นเฉพาะคนที่ดูลีดของตัวแทนได้ (เหมือนหน้าตัวแทน)"""
    from . import agent_deals as AD
    rows = AD.open_help()
    if _scoped(request):
        for r in rows:
            r["domain"] = ""
    return rows


def _case_ctx(request: Request) -> dict:
    """การ์ดเคสแสดงชื่อ/โดเมนแบรนด์ลูกค้า → เจ้าของเท่านั้น (ฝ่ายขายไม่เห็นเว็บลูกค้า)"""
    from . import staff
    from .main import _staff_row
    if not staff.is_owner(_staff_row(request)):
        return {"cases": [], "case_brands": [], "case_owner": False}
    return {"cases": _cases(), "case_brands": _case_brands(), "case_owner": True}


def _cases() -> list[dict]:
    from . import sales_assets as SA
    return [{"c": c, "card": SA.build_card(c)} for c in SA.list_cases()]


def _case_brands() -> list[dict]:
    from . import sales_assets as SA
    return SA.brand_options()


def _cat_cycles() -> dict:
    from . import catalog
    return {k: f"{catalog.SHORT[k]} · {v[2]:,} บาท/เดือน/ภาษา" for k, v in catalog.CYCLES.items()}


@router.get("/admin/sales-agents/pnd3.csv")
def admin_agents_pnd3(request: Request, month: str = ""):
    """ส่งออกค่าคอมที่จ่ายในเดือนนั้นสำหรับกรอก ภ.ง.ด.3 (สิทธิ์จ่ายเงินพาร์ตเนอร์เท่านั้น — ตั้งใน staff.RULES)"""
    _need(request)
    _admin(request)
    if not _can_pay(request):
        raise HTTPException(status_code=403)
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}", month or ""):
        return _go("/admin/sales-agents#lines", "เลือกเดือนก่อนส่งออก")
    return Response(A.pnd3_csv(month), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pnd3-agents-{month}.csv"', "Cache-Control": "no-store", **NOINDEX})


@router.get("/admin/sales-agents/{pid}")
def admin_agent(request: Request, pid: int, notice: str = ""):
    _need(request)
    _admin(request)
    p = db.get_partner(pid)
    if not A.is_agent(p):
        _404()
    hide = _scoped(request)
    return _render(request, "admin_sales_agent.html", {**_dash_ctx(p), "notice": notice, "chats": [] if hide else A.chats_of(pid, 200),
                                                       "leads_full": [] if hide else A.own_leads(p), "hidden": hide,
                                                       "payout_full": A.payout(p) if _can_pay(request) else {}, "payout_any": bool(A._get(p, "payout_enc"))})


@router.post("/admin/sales-agents/{action}", dependencies=CSRF)
def admin_agents_action(request: Request, action: str, pid: int = Form(0), name: str = Form(""), email: str = Form(""), phone: str = Form(""),
                        to: str = Form(""), lead_id: int = Form(0), reason: str = Form(""), agent_pct: str = Form(""),
                        agent_override_pct: str = Form(""), agent_override_mode: str = Form(""), agent_lock_days: str = Form(""),
                        agent_chat_daily: str = Form(""), agent_ai_daily: str = Form(""), agent_welcome: str = Form("0"), text: str = Form(""), required: str = Form(""),
                        label: str = Form(""), pct: str = Form(""), ends_on: str = Form(""), starts_on: str = Form(""),
                        cycles: list[str] = Form([]), promo_id: int = Form(0), brand_id: int = Form(0), case_id: str = Form(""),
                        consent: str = Form(""), consent_note: str = Form(""), claim: str = Form(""), claim_ok: str = Form(""),
                        on_quote: str = Form(""), help_id: int = Form(0), answer: str = Form(""), mode: str = Form(""), force: str = Form(""), edition: str = Form(""),
                        confirm_email: str = Form("")):
    _need(request)
    who = _admin(request)
    from . import partners
    p = db.get_partner(pid) if pid else None
    if action == "add":
        err, did = A.apply(name, email, phone)
        note = err or "เพิ่มแล้ว — กดอนุมัติตัวแทนในรายชื่อ"
    elif action == "activate" and A.is_agent(p):
        note = partners.activate(p, who)
        for d in db.list_decisions("proposed", 300):
            if d["kind"] == "partner_apply" and json.loads(d["payload_json"] or "{}").get("partner_id") == p["id"]:
                db.set_decision(d["id"], "executed", who, note)
    elif action == "pause" and A.is_agent(p):
        db.update_partner(p["id"], status="paused" if p["status"] == "active" else "active")
        from . import team_line
        team_line.account(p["id"], "paused" if p["status"] == "active" else "resumed")
        note = "พักตัวแทนแล้ว (หน้า sale page ปิด ลิงก์ไม่นับลีดใหม่)" if p["status"] == "active" else "เปิดใช้งานอีกครั้งแล้ว"
    elif action in ("bio-ok", "bio-no", "photo-ok", "photo-no") and p:
        what, ok = action.split("-")
        note = A.review(p["id"], what, ok == "ok", who)
    elif action == "reset-test" and p:                                 # ลบความคืบหน้าของบัญชีทดลอง = เจ้าของเท่านั้น
        from . import staff
        from .main import _staff_row
        if not staff.is_owner(_staff_row(request)):
            return _go(f"/admin/sales-agents/{p['id']}", "รีเซ็ตบัญชีได้เฉพาะเจ้าของ")
        return _go(f"/admin/sales-agents/{p['id']}", A.reset_test(p["id"], confirm_email, who))
    elif action == "rename" and A.is_agent(p):
        return _go(f"/admin/sales-agents/{p['id']}", A.rename(p, name, who)[1])
    elif action == "photo-reset" and p:
        note = A.reset_photo_quota(p["id"], who)
    elif action in ("lead-on", "lead-off") and p:
        note = A.set_team_lead(p["id"], action == "lead-on", who)
    elif action == "move" and p:
        note = A.move_member(p["id"], int(to) if to.isdigit() else None, who)
    elif action == "transfer":
        note = A.transfer_lead(lead_id, int(to) if to.isdigit() else None, reason, who)
    elif action == "settings":
        A.save_settings(agent_pct=agent_pct, agent_override_pct=agent_override_pct, agent_override_mode=agent_override_mode,
                        agent_lock_days=agent_lock_days, agent_chat_daily=agent_chat_daily, agent_ai_daily=agent_ai_daily,
                        agent_welcome="1" if agent_welcome == "1" else "0")
        note = "บันทึกการตั้งค่าแล้ว"
    elif action == "temp-password" and p:
        pw = A.issue_temp_password(p["id"], who)
        if not pw:
            return _go("/admin/sales-agents", "ตั้งรหัสชั่วคราวไม่ได้: ตัวแทนยังไม่ได้อนุมัติ ถูกพัก หรือไม่มีอีเมล")
        return _agents_page(request, "", temp_pw={"name": A.name_of(p), "email": p["email"], "pw": pw,
                                                    "url": f"{partners._base()}/agent/login"})   # แสดงครั้งเดียวในหน้า ไม่ใส่ใน URL
    elif action in ("line-invite", "line-invite-all", "email-off", "email-on"):
        from . import line_login as LL, staff
        from .main import _staff_row
        if not LL.on():
            return _go("/admin/sales-agents", "ยังไม่ได้เปิด LINE Login (ตั้งค่า → LINE และ SMS → LINE Login)")
        if action == "line-invite":
            if not A._can_login(p):
                return _go("/admin/sales-agents", "ตัวแทนนี้ยังไม่ได้อนุมัติหรือถูกปิดไว้")
            return _agents_page(request, "", line_invite=LL.admin_invite(p, who))   # แสดงในหน้า ไม่ใส่ใน URL
        if not staff.is_owner(_staff_row(request)):
            return _go("/admin/sales-agents", "ชวนทุกคนและปิดการเข้าด้วยอีเมลได้เฉพาะเจ้าของ")
        note = LL.invite_all(who) if action == "line-invite-all" else LL.set_agent_email_off(action == "email-off")
    elif action == "login-link" and p:
        url = A.issue_login(p["id"], who)
        if not url:
            return _go("/admin/sales-agents", "ตัวแทนนี้ยังไม่ได้อนุมัติหรือถูกพักไว้")
        return _agents_page(request, "", login_link={"name": A.name_of(p), "url": url, "hours": A.ISSUED_TTL_HOURS})   # แสดงในหน้า ไม่ใส่ใน URL
    elif action in ("gate-waive", "gate-require") and p:
        note = A.waive_gate(p["id"], action == "gate-waive", who, reason)
    elif action == "contract":
        note = A.save_contract(text, required == "1", who, closing=edition == "closing")
    elif action == "paid" and p:
        note = A.mark_paid(p["id"], who)
    elif action in ("promo-add", "promo-on", "promo-off"):           # โปรที่ตัวแทนเลือกได้ = ราคา → เจ้าของเท่านั้น
        from . import catalog, staff
        from .main import _staff_row
        if not staff.is_owner(_staff_row(request)):
            return _go("/admin/sales-agents#promos", "เปิด/ปิดโปรได้เฉพาะเจ้าของ")
        if action == "promo-add":
            _, err = catalog.add_promo(label, pct, ends_on, cycles, starts_on, who)
            note = err or "เปิดโปรแล้ว — ตัวแทนเลือกใช้ได้จนถึงวันหมดเขต"
        else:
            catalog.set_promo_active(promo_id, action == "promo-on")
            note = "เปิดโปรอีกครั้งแล้ว" if action == "promo-on" else "ปิดโปรแล้ว (ใบที่ออกไปแล้วยังใช้ราคาเดิม)"
    elif action in ("rollout", "rollout-test", "contract-require", "pilot-on", "pilot-team", "pilot-off"):   # ใครปิดการขายเองได้ = เจ้าของเท่านั้น
        from . import agent_rollout as RO, staff
        from .main import _staff_row
        if not staff.is_owner(_staff_row(request)):
            return _go("/admin/sales-agents", "เลือกกลุ่มที่ปิดการขายเองได้เฉพาะเจ้าของ")
        if action == "rollout-test":                                    # ส่งหาเจ้าของคนเดียว ข้อมูลสมมติ
            from . import agent_line
            return _go("/admin/sales-agents#rollout", agent_line.send_test(_staff_row(request)["email"]))
        if action == "contract-require":
            return _go("/admin/sales-agents#rollout", RO.require_contract())
        note = (RO.set_mode(mode, who, force == "1") if action == "rollout" else
                RO.remove(p, who) if action == "pilot-off" else RO.add(p, who, team=action == "pilot-team"))
        return _go("/admin/sales-agents#rollout", note)
    elif action == "help-answer":
        from . import agent_deals as AD
        return _go("/admin/sales-agents#help", AD.answer_help(help_id, answer, who))
    elif action in ("case-add", "case-save", "case-del"):              # หลักฐานลูกค้าจริง = สิทธิ์เผยแพร่ → เจ้าของเท่านั้น
        from . import sales_assets as SA, staff
        from .main import _staff_row
        if not staff.is_owner(_staff_row(request)):
            return _go("/admin/sales-agents#cases", "จัดการการ์ดเคสได้เฉพาะเจ้าของ")
        if action == "case-add":
            _, note = SA.add_case(brand_id, label, who)
        elif action == "case-del":
            note = SA.delete_case(case_id)
        else:
            note = SA.update_case(case_id, who, consent=consent == "1", consent_note=consent_note, claim=claim,
                                  claim_ok=claim_ok == "1", on_quote=on_quote == "1")
        return _go("/admin/sales-agents#cases", note)
    else:
        note = "ไม่รู้จักคำสั่ง"
    at = ("#promos" if action.startswith("promo-") else "#settings" if action == "settings" else           # กลับมาแท็บเดิม
          "#contract-closing" if action == "contract" and edition == "closing" else "#contract-text" if action == "contract" else "")
    return _go("/admin/sales-agents" + at, note)


@router.get("/admin/academy")
def admin_academy(request: Request, notice: str = "", edit: int = 0, asset: int = 0):
    _need(request)
    _admin(request)
    ls = A.lessons(published_only=False)
    cur = A.lesson(edit, raw=True) if edit else None
    cur_a = next((a for a in A.assets(False) if a["id"] == asset), None) if asset else None
    with db.get_conn() as c:
        exams = c.execute(db.q("SELECT e.id, e.partner_id, e.scenario, e.score, e.passed, e.critical_json, e.graded_at, p.name FROM academy_exams e "
                               "LEFT JOIN partners p ON p.id = e.partner_id WHERE e.status='graded' ORDER BY e.id DESC LIMIT 30")).fetchall()
    return _render(request, "admin_academy.html", {"lessons": ls, "cur": cur, "quiz_text": A.quiz_to_text(cur) if cur else "", "notice": notice,
                                                   "exams": [{**dict(e), "role": A.EXAM_SCENARIOS.get(e["scenario"], ("",))[0],
                                                              "crit": [A.EXAM_CRITICAL.get(k, k) for k in json.loads(e["critical_json"] or "{}")]} for e in exams],
                                                   "nq": {l["id"]: len(A.quiz_of(l)) for l in ls}, "lead_eps": A.LEAD_EPS, "closing_eps": sorted(A._closing_eps()) if A.closing_on() else [],
                                                   "assets": A.assets(False), "cur_a": cur_a})


@router.post("/admin/academy/lesson", dependencies=CSRF)
def admin_academy_lesson(request: Request, lid: int = Form(0), module: int = Form(1), title: str = Form(""), video_url: str = Form(""),
                         summary: str = Form(""), quiz: str = Form(""), required: str = Form(""), published: str = Form("")):
    _need(request)
    _admin(request)
    note = A.save_lesson(lid or None, module, title, video_url, summary, quiz, bool(required), bool(published))
    return _go("/admin/academy" + (f"?edit={lid}" if lid and not note.startswith("บันทึก") else ""), note)


@router.post("/admin/academy/asset", dependencies=CSRF)
def admin_academy_asset(request: Request, aid: int = Form(0), title: str = Form(""), kind: str = Form("text"), body: str = Form(""),
                        url: str = Form(""), active: str = Form("")):
    _need(request)
    _admin(request)
    return _go("/admin/academy", A.save_asset(aid or None, title, kind, body, url, bool(active)))
