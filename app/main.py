"""GEO Platform — FastAPI app (MVP, monitoring-first)."""
from __future__ import annotations
from .redact import redact
import os
import json
import re
import secrets
import time
import logging
import datetime as _dt
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv

# โหลด .env ก่อน import db (db อ่าน GEO_DB_PATH ตอน import)
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from fastapi import FastAPI, Request, Form, UploadFile, File, Depends
from fastapi.responses import RedirectResponse, PlainTextResponse, Response, JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
import bcrypt

from . import db, geo_worker, geo_content, wp_client, billing, ai_client, image_finder, promptpay, site_health, ai_visibility, gsc, pagespeed, ai_serp, report, analytics_chat, mailer, campaigns, autopilot, staff, staff_audit, auto_content, leads, execs, pipeline, quotes, line_oa, prospecting, stripe_pay, marketing, skills, office, deep_audit, sms, hosted_theme, landing_i18n, netguard, config, security, citation_types, channel_plan, cited_patterns, offsite_content, review_requests

# ลิงก์ในอีเมล/งานเบื้องหลังที่ไม่มี request ให้อ่าน base_url
BASE_URL = os.getenv("GEO_BASE_URL", "https://geo.appreview.cloud").rstrip("/")


def hash_pw(password: str) -> str:
    # bcrypt อ่านได้สูงสุด 72 ไบต์ — ตัดให้พอดีกันมันโยน error
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt()).decode("utf-8")


def verify_pw(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], hashed.encode("utf-8"))
    except Exception:
        return False

class StaffDenied(Exception):
    """ทีมงานไม่มีสิทธิ์หมวดนี้ (area) · logout=True = บัญชีถูกปิด/ถอนสิทธิ์แล้ว ออกจากระบบ"""
    def __init__(self, area=None, logout=False):
        self.area, self.logout = area, logout


async def _staff_guard(request: Request):
    """ตรวจสิทธิ์ทีมงานจุดเดียวทุก route (dependency ระดับแอป) — route หลังบ้านยังเช็ค _is_admin ของตัวเองเหมือนเดิม
    อ่านแถว tenant จาก DB ทุกคำขอของทีมงาน → เปลี่ยนสิทธิ์/ปิดบัญชีมีผลทันทีโดยไม่ต้องรอ session หมด
    คำขอที่เปลี่ยนข้อมูล → เก็บประวัติการแก้ไข (ค่าก่อน/หลัง) ใน staff_log ผ่าน app/staff_audit.py · ถูกปฏิเสธก็เก็บ"""
    sess = request.session
    if not sess.get("is_admin"):
        yield
        return
    t = db.get_tenant(sess.get("tenant_id")) if sess.get("tenant_id") else None
    if not staff.is_staff(t):
        raise StaffDenied(logout=True)
    request.state.staff = t
    path, method = request.url.path, request.method
    area = staff.area_for(path)
    deny = None if staff.allowed(t, path, method) else area
    m = re.match(r"/admin/tenants/(\d+)/", path)       # แก้อีเมล/แผนของบัญชีทีมงานด้วยกัน = เจ้าของเท่านั้น (กันยึดบัญชีเจ้าของ)
    if deny is None and m and method not in ("GET", "HEAD") and not staff.is_owner(t):
        target = db.get_tenant(int(m.group(1)))
        if target and target["is_admin"]:
            deny = "staff"
    m = re.match(r"/admin/leads/(\d+)(/|$)", path)     # ฝ่ายขาย (scoped) เปิด/แก้ลีดที่ไม่ใช่ของตัวเองไม่ได้ ทุก route ย่อย
    if deny is None and m:
        from . import c360
        lead = db.get_lead(int(m.group(1)))
        if lead and not c360.lead_visible(t, lead):
            deny = "sales"
    if deny is not None:
        staff_audit.denied(t["id"], request)
        raise StaffDenied(deny)
    from .line_login_web import check_step_up
    check_step_up(request, area)                        # เข้าด้วย LINE: เรื่องเงิน/สิทธิ์/ตั้งค่า ต้องยืนยันรหัสผ่านก่อน
    if method in ("GET", "HEAD", "OPTIONS") or path == "/login":
        yield
        return
    entry = await staff_audit.begin(request, t["id"])
    try:
        yield
    except Exception:
        staff_audit.finish(entry, "error")
        raise
    staff_audit.finish(entry)

BASE = Path(__file__).resolve().parent
# /docs, /redoc, /openapi.json แจกแผนที่ทุก route (รวมหลังบ้าน) ให้ใครก็ได้ — ปิดไว้ เปิดเฉพาะตอนพัฒนาด้วย API_DOCS=1
_DOCS = os.getenv("API_DOCS", "") == "1"
app = FastAPI(title="GEO Platform", dependencies=[Depends(_staff_guard)],
              docs_url="/docs" if _DOCS else None, redoc_url="/redoc" if _DOCS else None,
              openapi_url="/openapi.json" if _DOCS else None)
app.add_middleware(SessionMiddleware, secret_key=config.session_secret())   # ไม่ได้ตั้ง/ยังเป็นค่าตัวอย่าง = ไม่เริ่มแอป
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.globals["step_up_left"] = lambda r: __import__("app.line_login_web", fromlist=["step_up_left"]).step_up_left(r)


@app.middleware("http")
async def _no_cache_html(request: Request, call_next):
    """หน้า HTML ที่เป็น dynamic (ไม่ได้ตั้ง Cache-Control เอง) → no-cache กัน browser โชว์ของเก่า
    (หน้า hosted/landing ที่ตั้ง max-age ไว้แล้วจะไม่โดน)"""
    resp = await call_next(request)
    ct = resp.headers.get("content-type", "")
    if ct.startswith("text/html") and "cache-control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    return resp


# stage 08A: หน้าที่เปิดด้วยลิงก์ลับ/หลังล็อกอิน (รายงาน ใบเสนอราคา บิล เอกสาร PDF แอปลูกค้า หลังบ้าน) — ห้ามเก็บเข้า index
# ห้ามแคชร่วม และไม่ส่ง URL ที่มี token ต่อไปเว็บอื่นทาง Referer · ใช้กับ PDF ด้วย (PDF ใส่ meta robots ไม่ได้)
# robots.txt / noindex ไม่ใช่การป้องกัน: ใครมีลิงก์ก็ยังเปิดได้ (ดู WEBSITE_RELEASE_CHECKLIST.md)
PRIVATE_PREFIXES = ("/audit/", "/q/", "/bill/", "/doc/", "/u/", "/partner/", "/contract", "/app", "/admin", "/account", "/brands",
                    "/preview", "/chat/", "/upgrade", "/notifications", "/pay")


# GEO_SITE_NOINDEX=1 ใช้บนเครื่อง sandbox/staging เท่านั้น — ทุกหน้า noindex + robots.txt ปิดทั้งเว็บ · ไม่ตั้ง = แบบเดิม
SITE_NOINDEX = os.getenv("GEO_SITE_NOINDEX", "").strip().lower() in ("1", "true", "yes", "on")
# robots.txt ตอน SITE_NOINDEX: ปิดทั้งเว็บ ยกเว้นบอทของ Meta อ่านหน้านโยบายกับหน้าแรกได้ — ไม่งั้น Meta สเครปได้ 403
# แล้วไม่รับ URL นโยบาย/การลบข้อมูลในการตั้งค่าแอป (เกิดจริง 24 ธ.ค. 2569 บน jerai.net) · เครื่องมือค้นหายังถูกกันเหมือนเดิม
NOINDEX_ROBOTS = ("User-agent: facebookexternalhit\nUser-agent: Facebot\n"
                  "Allow: /privacy\nAllow: /terms\nAllow: /data-deletion\nAllow: /$\nDisallow: /\n\n"
                  "User-agent: *\nDisallow: /\n")


def _is_private_path(path: str) -> bool:
    """"/audit/" = เฉพาะใต้ /audit/ (ไม่รวมหน้าฟอร์ม /audit) · "/app" = /app และใต้ /app/ (ไม่รวม /apple)"""
    return any(path.startswith(p) if p.endswith("/") else (path == p or path.startswith(p + "/")) for p in PRIVATE_PREFIXES)


@app.middleware("http")
async def _private_headers(request: Request, call_next):
    resp = await call_next(request)
    if SITE_NOINDEX:                                   # sandbox/staging: ห้ามทั้งโดเมนเข้า index (กันซ้ำกับเว็บจริง)
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    if _is_private_path(request.url.path):
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        cc = resp.headers.get("cache-control", "")
        if not cc or "public" in cc or "max-age" in cc and "no-store" not in cc:
            resp.headers["Cache-Control"] = "private, no-store"
    return resp


# stage 18: กัน CSRF ชั้นนอก (flag origin_check) — route เดิมหลายตัวยังไม่มีโทเคน CSRF จึงพึ่ง SameSite=Lax ของคุกกี้อย่างเดียว
# เปิด flag: POST/PUT/PATCH/DELETE ที่มีหัว Origin ไม่ตรงโฮสต์ของเรา (หรือ "null") = 403 · ไม่มี Origin (เซิร์ฟเวอร์/ฟอร์มเก่า) = ผ่าน
# ยกเว้น webhook ที่ตรวจลายเซ็นเอง และ API/วิดเจ็ตที่ตั้งใจให้เว็บลูกค้าเรียกข้ามโดเมน
ORIGIN_EXEMPT = ("/line/webhook", "/stripe/webhook", "/inbox/hook", "/api/", "/chat/")


def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        # หน้าส่วนตัวตั้ง Referrer-Policy: no-referrer → Chrome ส่ง Origin: null แม้ฟอร์มมาจากเว็บเราเอง
        # เชื่อ Sec-Fetch-Site ที่เบราว์เซอร์ตั้งเอง (สคริปต์ในหน้าเว็บปลอมค่านี้ไม่ได้) · ไม่มี header นี้ = ไม่ผ่าน
        return request.headers.get("sec-fetch-site", "").lower() == "same-origin"
    from urllib.parse import urlparse as _up
    o = _up(origin)
    allowed = {request.headers.get("host", "").lower()}
    from . import site_url as _su
    for extra in (os.getenv("PUBLIC_BASE_URL", ""), _su.saved(), *[x.strip() for x in (os.getenv("GEO_ALLOWED_ORIGINS", "")).split(",")]):
        if extra:
            allowed.add((_up(extra).netloc or extra).lower())
    return bool(o.netloc) and o.netloc.lower() in allowed


@app.middleware("http")
async def _canonical_host(request: Request, call_next):
    """เจ้าของตั้งโดเมนหลักใหม่ในหลังบ้าน → คนที่เปิดหน้าเว็บผ่านโดเมนเดิม (ตาม env) ถูกพาไปโดเมนใหม่ด้วย 301
    เฉพาะ GET/HEAD · ไม่แตะ webhook ตัวเชื่อมเว็บลูกค้า ปลั๊กอิน และ /healthz (ดู site_url.NO_REDIRECT)"""
    from . import site_url
    to = site_url.redirect_for(request.method, request.headers.get("x-forwarded-host") or request.headers.get("host", ""),
                               request.url.path, request.url.query)
    if to:
        return RedirectResponse(to, status_code=301)
    return await call_next(request)


@app.middleware("http")
async def _origin_check(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not any(request.url.path.startswith(p) for p in ORIGIN_EXEMPT):
        try:
            on = _flags.enabled("origin_check")
        except Exception:
            on = False
        if on and not _origin_ok(request):
            return Response("cross-origin request blocked", status_code=403)
    return await call_next(request)


MAX_BODY_BYTES = int(os.getenv("MAX_BODY_BYTES", str(25 * 1024 * 1024)))


@app.middleware("http")
async def _request_shield(request: Request, call_next):
    """ด่านแรกของทุกคำขอ (ลงทะเบียนหลัง SessionMiddleware = อยู่ชั้นนอก เห็น Set-Cookie ของ session):
    · body ใหญ่เกิน MAX_BODY_BYTES → 413 ก่อนอ่าน (ไม่ให้ไฟล์ยักษ์กินดิสก์/หน่วยความจำ)
    · คำขอเปลี่ยนข้อมูลที่มีคุกกี้ล็อกอินแต่มาจากเว็บอื่น → 403 (CSRF · ดู security.cross_site_write)
    · เข้าทาง HTTPS → คุกกี้ทุกตัวที่ตั้งในคำขอนี้ติด Secure (ไม่หลุดไปทาง HTTP ธรรมดา) — ดูจาก scheme ของคำขอ
      แบบเดียวกับคุกกี้ภาษา จึงไม่ต้องตั้งค่าเพิ่ม และ dev/เทสต์ที่เป็น http ยังล็อกอินได้"""
    try:
        too_big = int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES
    except ValueError:
        too_big = False
    if too_big:
        return PlainTextResponse("ไฟล์หรือข้อมูลที่ส่งมาใหญ่เกินไป", status_code=413)
    if security.cross_site_write(request):
        return PlainTextResponse("คำขอนี้ถูกส่งมาจากเว็บไซต์อื่น — เปิดหน้านี้จากเว็บของเราโดยตรงแล้วลองใหม่", status_code=403)
    resp = await call_next(request)
    if request.url.scheme == "https":
        resp.raw_headers = [(k, v + b"; Secure") if k == b"set-cookie" and b"secure" not in v.lower() else (k, v)
                            for k, v in resp.raw_headers]
    return resp


@app.get("/seminar", include_in_schema=False)
def seminar_stage():
    """หน้าจอเวทีงานสัมมนา (ชวนสแกน QR LINE OA) — ไฟล์เดียวจบ ไม่แตะฐานข้อมูล · ไฟล์อยู่ที่ app/static/seminar/index.html"""
    return Response((BASE / "static" / "seminar" / "index.html").read_bytes(), media_type="text/html; charset=utf-8",
                    headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "public, max-age=300"})


@app.get("/healthz", include_in_schema=False)
def healthz():
    """ให้ Docker / ตัวเฝ้าเซิร์ฟเวอร์ถาม: โปรเซสตอบได้ *และ* ฐานข้อมูลตอบได้ — ฐานล่ม = 503 (หน้า /login เปิดได้ทั้งที่ฐานล่ม)"""
    try:
        conn = db.get_conn()
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
    except Exception as e:
        return JSONResponse({"ok": False, "db": type(e).__name__}, status_code=503, headers={"Cache-Control": "no-store"})
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@app.middleware("http")
async def _remember_lang(request: Request, call_next):
    """?lang=xx บนหน้าใดก็ได้ = จำภาษาลงคุกกี้ (หน้าถัดไปทั้งเว็บใช้ภาษานี้) · หน้าแรก /en /zh /ja /ko ตั้งเอง"""
    from . import i18n
    want = i18n.valid(request.query_params.get("lang"))
    resp = await call_next(request)
    if want and request.cookies.get(i18n.COOKIE) != want:
        resp.set_cookie(i18n.COOKIE, want, max_age=365 * 86400, samesite="lax", secure=request.url.scheme == "https")
    if want:                                              # ลูกค้าที่ล็อกอินเลือกภาษา → อีเมลถึงเขาใช้ภาษานี้ด้วย
        try:
            tid = (request.scope.get("session") or {}).get("tenant_id")
            if tid:
                db.set_tenant_lang(int(tid), want)
        except Exception:
            pass
    return resp


def _explicit_lang(request: Request):
    """ภาษาที่ผู้เยี่ยมชมเลือกเองจริง ๆ (?lang= หรือคุกกี้) · None = ไม่ได้เลือก (ไม่เขียนทับภาษาที่บันทึกไว้ของลีดด้วยไทยค่าเริ่มต้น)"""
    from . import i18n
    return i18n.valid(request.query_params.get("lang")) or i18n.valid(request.cookies.get(i18n.COOKIE))


def _remember_lead_lang(request: Request, lead_id) -> None:
    lg = _explicit_lang(request)
    if lg and lead_id:
        db.update_lead(lead_id, lang=lg)


# Jinja2 globals ของ base.html — ลงทะเบียนตอน import ไม่ใช่ตอน startup: เป็น lambda ที่ค่อยอ่าน DB ตอน render
# จึงไม่ต้องรอ startup และ TestClient(app) ที่ไม่ได้เข้า lifespan (สเมอก์เทสต์ทุกตัว) render หน้าได้เหมือน production
from . import i18n as _i18n
_i18n.install(templates.env)   # _("ข้อความไทย") · |tr · html_lang() · lang_links() — แปลตามภาษาที่เลือก
from . import csrf as _csrf, flags as _flags, sales_assets as _sa
_csrf.install(templates.env)   # {{ csrf_input(request) }} สำหรับฟอร์มของ route ใหม่ที่ใช้ require_csrf
from . import analytics as _an
_an.install(templates.env)     # {{ att_fields(request) }} ที่มาของผู้ตรวจเว็บ (stage 08B · flag analytics)
templates.env.globals["flag_active"] = _flags.active   # {% if flag_active("marketing_v2", request) %}
templates.env.filters["urlpath"] = lambda u, n=60: deep_audit._path(u, n)   # รายงานเต็ม: path อ่านง่าย ไม่ล้นตาราง
templates.env.globals["sidebar_brands"] = lambda req: (
    db.list_brands(req.session["tenant_id"]) if req.session.get("tenant_id") else []   # sidebar ดึงแบรนด์ของ tenant ที่ล็อกอินอยู่
)
templates.env.globals["unread_count"] = lambda req: (
    db.count_unread(req.session["tenant_id"]) if req.session.get("tenant_id") else 0
)
templates.env.globals["trial_of"] = lambda req: (
    billing.trial(db.get_tenant(req.session["tenant_id"])) if req.session.get("tenant_id") else {"on": False}
)
templates.env.globals["trial_fn"] = billing.trial
templates.env.globals["q_payable"] = lambda q: quotes.baht(quotes.payable(q))
templates.env.globals["refund_days"] = lambda: int(execs.MANDATE["refund_days"] or 0)   # 0 = ไม่คืนเงิน
templates.env.globals["chat_on"] = lambda: (db.get_setting("salesbot_web") or "1") == "1"
from jinja2 import pass_context as _pass_ctx
templates.env.globals["managed"] = _pass_ctx(lambda ctx: ctx.get("request") is not None and _managed(ctx["request"]))   # ลูกค้า managed: ซ่อนปุ่มลงมือทำ
templates.env.globals["team_contact"] = lambda: _team_contact()
templates.env.globals["company_line"] = lambda lang="th": __import__("app.legal", fromlist=["footer_line"]).footer_line(lang)   # ท้ายหน้า: ชื่อบริษัทตามกฎหมาย + ที่อยู่
templates.env.globals["c360_on"] = lambda: __import__("app.c360", fromlist=["enabled"]).enabled()       # เมนู "วันนี้" (stage 09 flag)
templates.env.globals["nav_counts"] = lambda req: __import__("app.dashboard", fromlist=["nav_counts"]).nav_counts(_staff_row(req))       # ตัวเลขงานค้างบนเมนูหลังบ้าน
templates.env.globals["delivery_on"] = lambda: __import__("app.delivery", fromlist=["on"]).on()       # เมนู/หน้าพื้นที่งานส่งมอบ (stage 15 flag)
from . import guide as _guide
templates.env.globals["guide_data"] = _guide.data           # คู่มือวิดีโอของหน้า + วิดีโอต้อนรับ (_guide.html)
templates.env.globals["guide_ver"] = lambda: _guide.asset_version()
templates.env.globals["new_contacts_count"] = lambda req: (
    db.count_new_contacts() if req.session.get("is_admin") else 0
)


templates.env.globals["line_login_on"] = lambda: __import__("app.line_login", fromlist=["on"]).on()       # ปุ่มเข้าด้วย LINE (flag line_login)


@app.exception_handler(__import__("app.line_login_web", fromlist=["NeedPassword"]).NeedPassword)
def _need_password(request: Request, exc):
    from .line_login_web import ask_password
    return ask_password(request)


@app.exception_handler(StaffDenied)
def _staff_denied(request: Request, exc: StaffDenied):
    if exc.logout:
        request.session.clear()
        return _redirect("/login")
    label = staff.area_label(exc.area)
    if request.url.path.endswith(".json") or "application/json" in request.headers.get("accept", "") \
            or request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ok": False, "error": "forbidden", "area": exc.area}, status_code=403)
    write = request.method not in ("GET", "HEAD") and staff.can(request.state.staff, exc.area, "view")
    return templates.TemplateResponse(request, "admin_denied.html", {"area_label": label, "write": write,
                                      "role": staff.role_label(request.state.staff)}, status_code=403)


def _staff_row(req):
    """แถว tenant ของทีมงานที่ล็อกอิน (guard ใส่ไว้ใน request.state แล้ว) · None = ไม่ใช่ทีมงาน"""
    if not req.session.get("is_admin"):
        return None
    t = getattr(req.state, "staff", None)
    return t if t is not None else db.get_tenant(req.session.get("tenant_id"))


templates.env.globals["can"] = lambda req, area, level="view": staff.can(_staff_row(req), area, level)   # เมนู/ปุ่มหลังบ้านตามสิทธิ์
templates.env.globals["staff_badge"] = lambda req: (lambda t: "ADMIN" if staff.is_owner(t) else staff.role_label(t))(_staff_row(req))   # ป้ายข้างชื่อ


@app.on_event("startup")
def _startup():
    db.init_db()
    if db.get_setting("indexnow_on") is None:      # IndexNow (บอก Bing เมื่อมีบทความใหม่) เปิดใน production · เทสต์ไม่ผ่าน startup = ปิด
        db.set_setting("indexnow_on", "1")
    if db.get_setting("agency_mode") is None:      # ค่าเริ่มต้นของ production = โหมดเอเจนซี (แอดมินปิดได้ที่ /admin แล้วค่านี้คงอยู่)
        db.set_setting("agency_mode", "1")
    _maybe_start_scheduler()
    from . import people                           # ลูกค้าเดิมที่จ่ายก่อนมีช่องผู้ดูแล → ใช้ผู้ดูแลของลีด (ครั้งเดียว)
    people.backfill_owners()
    from . import agent_rollout                    # ตัวเตือนของตัวแทนขาย (ไม่มีค่าใช้จ่าย) วิ่งแม้ไม่เปิด GEO_AUTORUN
    agent_rollout.start_jobs()
    from . import social_connect                   # โพสต์ที่อนุมัติแล้วลงเพจลูกค้า (ไม่เรียก AI) วิ่งแม้ไม่เปิด GEO_AUTORUN
    social_connect.start_publisher()


def _topup_questions(b, n: int) -> list[dict]:
    """ปิดครบทุกคำถามแล้ว → ให้ AI คิดคำถามใหม่ที่ไม่ซ้ำของเดิม เพิ่มเข้าแบรนด์ (source=auto) — คืนรายการที่เพิ่มจริง
    ขอเผื่อ 2 เท่าแล้วค่อยกรองซ้ำ เพราะโมเดลชอบวนมุมเดิม"""
    existing = [qq["question"] for qq in db.list_questions(b["id"])]
    cands = ai_client.generate_questions(b["name"], b["domain"], b["market"] or "", n=n * 2, existing=existing)
    picked = auto_content.pick_new(cands, existing, n)
    for p in picked:
        p["id"] = db.add_question(b["id"], p["question"], p["lang"], source="auto")
    return picked


def _auto_content_tick(b, weekly: int, now_local):
    """สร้างร่างคอนเทนต์ปิด gap แบบมีจังหวะ (~weekly ชิ้น/สัปดาห์) — ร่างเท่านั้น ไม่ publish เอง
    ปิดครบทุกข้อแล้วไม่หยุดเงียบ: คิดคำถามใหม่เพิ่ม รอมอนิเตอร์วัด แล้วค่อยเขียน (กติกาทั้งหมดอยู่ใน auto_content)"""
    import datetime as _dt
    bid = b["id"]
    # ด่านเวลาก่อน (ถูก) — เพดานต่อสัปดาห์รวมทุกแหล่ง + เว้นระยะจากรอบก่อน
    week_ago = (now_local - _dt.timedelta(days=7)).isoformat(timespec="seconds")
    if auto_content.time_gate(weekly, db.count_content_since(bid, week_ago), b["last_auto_content_at"], now_local):
        return
    ok, _msg = billing.check(db.get_tenant(b["tenant_id"]), "content")
    d = auto_content.queue_state(db.get_content_gaps(bid), ok)
    if d["action"] == "topup":
        _topup_questions(b, d["n"])
        # นับเป็นรอบหนึ่ง — ไม่งั้นลูป 60 วิจะเรียก AI ซ้ำทุกนาทีถ้าโมเดลให้แต่ของซ้ำ
        db.touch_auto_content(bid, now_local.isoformat(timespec="seconds"))
        return
    if d["action"] != "write":
        return  # รอวัด / โควตาเต็ม / ถึงเพดานคำถาม — หน้าคอนเทนต์บอกเหตุผลเดียวกันนี้
    g = d["gap"]
    lang = g["lang"] or "th"
    b = _brand_grounded(b)
    # เลือกรูปแบบ AEO ตามลักษณะคำถาม (เทียบ → comparison, ลิสต์ → listicle)
    data = geo_content.generate_content(b, g["question"], lang, geo_content.pick_ctype(g["question"]))
    cid = db.create_content_item(
        bid, g["question_id"], lang, data["title"], data["meta_title"],
        data["meta_desc"], data["body_md"], data["schema_json"], "auto",  # มาร์คเป็น auto สำหรับ auto-publish
    )
    if b["auto_image"]:
        _attach_image(b, cid, g["question"])
    db.touch_auto_content(bid, now_local.isoformat(timespec="seconds"))


def _publish_item(item, conn, brand, status="publish"):
    """เผยแพร่คอนเทนต์ 1 ชิ้นเข้า WordPress (ใช้ร่วมกันระหว่าง route กับ auto-publish)"""
    if conn["mode"] == "connector" and conn["api_key"]:
        key = wp_client.decrypt(conn["api_key"])
        res = wp_client.connector_publish(
            conn["site_url"], key, item["title"], item["body_md"],
            schema_json=item["schema_json"], meta_title=item["meta_title"],
            meta_desc=item["meta_desc"], status=status, wp_post_id=item["wp_post_id"],
        )
        if res["ok"]:
            db.mark_content_published(item["id"], res["id"], res.get("link", ""))
            _indexnow_after(item["id"])
            wp_client.connector_push_settings(
                conn["site_url"], key,
                llms_txt=geo_content.llms_txt(brand, db.list_content(brand["id"])),
            )
        return res
    res = wp_client.publish_post(
        conn["site_url"], conn["auth_user"], wp_client.decrypt(conn["auth_secret"]),
        item["title"], item["body_md"], status=status, wp_post_id=item["wp_post_id"],
    )
    if res["ok"]:
        db.mark_content_published(item["id"], res["id"], res.get("link", ""))
        _indexnow_after(item["id"])
    return res


def _auto_publish_tick(b, days, now_local):
    """เผยแพร่ร่าง auto ที่ถึง review window (days) — มี WP → ดันเข้า WP, ไม่มี (เว็บ dev) → ขึ้นหน้า hosted"""
    from . import publishing
    if publishing.on():                            # stage 16: ไม่มีการเผยแพร่อัตโนมัติ — ต้องผ่านประตูและคนอนุมัติ
        return
    import datetime as _dt
    cutoff = (now_local - _dt.timedelta(days=days)).isoformat(timespec="seconds")
    drafts = db.due_auto_drafts(b["id"], cutoff)
    if not drafts:
        return
    conn = db.get_wp_connection(b["id"])
    brand = db.get_brand(b["id"])
    site = geo_content._site_url(brand)
    for it in drafts:
        try:
            if conn:
                _publish_item(it, conn, brand, status="publish")
            else:
                db.mark_content_published(it["id"], None, f"{site}/geo/{it['id']}")  # hosted
                _indexnow_after(it["id"])
        except Exception:
            pass


class _SkipTick(Exception):
    pass


def _maybe_start_scheduler():
    """(ออปชัน) auto-run มอนิเตอร์ในแอป เมื่อ GEO_AUTORUN=1 — ดีฟอลต์ปิด (ใช้ run_monitors.py + cron แทนได้)."""
    if os.getenv("GEO_AUTORUN", "").strip().lower() not in ("1", "true", "yes"):
        return
    import threading
    import time
    import datetime

    default_days = int(os.getenv("GEO_RUN_INTERVAL_DAYS", "7"))

    def _parse_hm(s):
        try:
            hh, mm = (s or "08:00").split(":")
            return max(0, min(23, int(hh))), max(0, min(59, int(mm)))
        except Exception:
            return 8, 0

    def _due(ts, interval, time_str, now_local):
        if not interval or interval <= 0:  # 0/None = ปิด auto-run แบรนด์นี้
            return False
        if not ts:
            return True  # ไม่เคยรัน → รัน bootstrap เลย
        try:
            last = datetime.datetime.fromisoformat(ts)  # naive = เวลาไทย (server TZ = Asia/Bangkok)
        except Exception:
            return True
        hh, mm = _parse_hm(time_str)
        # รอบถัดไป = (วันรันล่าสุด + interval วัน) เวลา HH:MM
        next_dt = (last + datetime.timedelta(days=interval)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return now_local >= next_dt

    def loop():
        while True:
            try:
                from . import scheduler_lease as _lease
                if not _lease.acquire():                   # stage 18: มีโปรเซสอื่นถือ lease อยู่ → ข้ามรอบแบรนด์ (คิวงานยังทำได้ เพราะ claim เป็น CAS)
                    raise _SkipTick()
                now_local = datetime.datetime.now()  # server TZ = Asia/Bangkok → เวลาไทย
                for b in db.list_all_brands():
                    try:
                        interval = b["auto_run_days"] if b["auto_run_days"] is not None else default_days
                        if _due(b["last_run_at"], interval, b["auto_run_time"], now_local):
                            geo_worker.run_for_brand(b["id"])
                        wk = b["auto_content_weekly"] or 0
                        if wk > 0:
                            _auto_content_tick(b, wk, now_local)
                        pub_days = b["auto_publish_days"]
                        if pub_days is not None and pub_days >= 0:
                            _auto_publish_tick(b, pub_days, now_local)
                    except Exception:
                        pass  # แบรนด์นี้พลาด ไม่ให้กระทบแบรนด์อื่น
            except Exception:
                pass
            try:                                           # stage 10: คิวงานถาวร (flag durable_jobs ปิด = ไม่ทำอะไร) · ชนกับ cron --jobs ได้ เพราะ claim เป็น CAS
                from . import jobs as _jobs
                _jobs.run_once(limit=5)
            except Exception:
                pass
            time.sleep(60)  # เช็คทุก 60 วิ → ยิงตรงเวลาเป๊ะระดับนาที

    threading.Thread(target=loop, daemon=True, name="geo-autorun").start()


def _tid(request: Request):
    return request.session.get("tenant_id")


def _is_admin(request: Request) -> bool:
    return bool(request.session.get("is_admin"))


def agency_mode() -> bool:
    """โหมดเอเจนซี: ทีมเราตั้งค่าและลงมือทำให้ ลูกค้าดูผลอย่างเดียว · สลับที่ /admin
    ไม่มีแถว setting = ปิด (สเมอก์เทสต์เดิม) · production: _startup ใส่ค่าเริ่มต้น "1" ให้ครั้งแรก"""
    return (db.get_setting("agency_mode") or "0") == "1"


def _managed(request: Request) -> bool:
    """ลูกค้าที่ทีมดูแลให้ (ไม่ใช่แอดมิน + โหมดเอเจนซีเปิด) — ดูผลได้ แต่ตั้งค่า/สั่งรัน/แก้คอนเทนต์เองไม่ได้"""
    if not _tid(request) or _is_admin(request):
        return False
    if getattr(request.state, "agency_mode", None) is None:   # หน้าเดียวเรียกหลายครั้ง (เทมเพลต) — อ่าน DB ครั้งเดียวต่อคำขอ
        # เอเจนซี/พันธมิตรที่ซื้อแพ็กเกจ Agency (หรือที่เจ้าของตั้งให้ใช้เอง) ดูแลเว็บลูกค้าของเขาเองได้เต็ม
        request.state.agency_mode = agency_mode() and not db.tenant_self_serve(db.get_tenant(_tid(request)))
    return request.state.agency_mode


def _managed_block(request: Request, back: str):
    """เรียกต้น route ที่เปลี่ยนข้อมูล: ลูกค้า managed → กลับหน้าเดิมพร้อมป้าย (?managed=1) · คนอื่น = None ทำต่อตามปกติ"""
    if not _managed(request):
        return None
    return _redirect(back + ("&" if "?" in back else "?") + "managed=1")


def _team_contact() -> list[dict]:
    """ช่องทางคุยกับทีม (อีเมล/โทรจากข้อมูลบริษัทใน /admin/settings) · ว่าง = เทมเพลตใช้หน้าแจ้งเตือนแทน"""
    out = []
    email = (db.get_setting("company_email") or "").strip()
    phone = (db.get_setting("company_phone") or "").strip()
    if email:
        out.append({"href": "mailto:" + email, "label": email})
    if phone:
        out.append({"href": "tel:" + re.sub(r"[^0-9+]", "", phone), "label": phone})
    return out


def _managed_stats(brand_id: int) -> dict:
    """ตัวเลขหลักต่อแบรนด์สำหรับแดชบอร์ดลูกค้า managed"""
    items = db.list_content(brand_id)
    ai = db.last_ai_visibility(brand_id)
    h = db.last_health_check(brand_id)
    return {"content": len(items), "published": sum(1 for i in items if i["status"] == "published"),
            "ai_rate": ai["rate"] if ai and ai["asked"] else None,
            "health": None if not h else (0 if h["ok"] else (h["n_fail"] or 0))}


def _brand_for(request: Request, brand_id: int):
    """แบรนด์ที่ผู้ใช้มีสิทธิ์ดู: เจ้าของเห็นของตัวเอง, admin เห็นทุกอัน."""
    tid = _tid(request)
    if not tid:
        return None
    if _is_admin(request):            # ทีมงาน: แบรนด์ลูกค้าทุกรายต้องมีสิทธิ์หมวด "ลูกค้าและผลงาน" (เปลี่ยนข้อมูล = ต้องแก้ไขได้)
        if staff.can(_staff_row(request), "customers.brands", "view" if request.method in ("GET", "HEAD") else "edit"):
            return db.get_brand(brand_id)
    return db.get_brand(brand_id, tid)


def _dashboard_ctx(request: Request, error=None):
    tid = _tid(request)
    tenant = db.get_tenant(tid)
    brands = db.list_brands(tid)
    brand_gaps = {b["id"]: db.get_content_gaps(b["id"]) for b in brands}
    return {"brands": brands, "brand_gaps": brand_gaps, "name": request.session.get("name"),
            "brand_stats": {b["id"]: _managed_stats(b["id"]) for b in brands} if _managed(request) else {},
            "plan": billing.plan_of(tenant), "usage": billing.usage(tid), "error": error,
            "is_admin": bool(tenant and tenant["is_admin"]), "delivery_ws": _deliv_banner(tid)}


def _deliv_banner(tid) -> list:
    """stage 15: ลูกค้าที่มีพื้นที่งาน → แถบสถานะ + ขั้นถัดไปบนหน้าหลัก (เครื่องมือเดิมยังอยู่ครบ)"""
    from . import delivery
    if not (tid and delivery.on()):
        return []
    out = []
    for w in delivery.list_all(tid):
        v = delivery.view(w["id"])
        out.append({"state_label": v["state_label"], "next": v["next"]})
    return out


def _brand_ctx(brand, error=None):
    bid = brand["id"]
    return {"brand": brand, "questions": db.list_questions(bid), "runs": db.list_runs(bid),
            "content": db.list_content(bid), "wp": db.get_wp_connection(bid), "error": error}


def _redirect(url: str):
    return RedirectResponse(url, status_code=303)


def _public_base() -> str:
    from . import site_url
    return site_url.base()


def _attach_image(brand, content_id: int, topic: str) -> str:
    """หา/สร้างรูปประกอบ แล้วแปะหัวบทความ — ได้หรือไม่ได้ก็บันทึกเหตุผลไว้ที่ชิ้นงาน (image_note) ไม่เงียบ · คืน note"""
    note = ""
    try:
        res = image_finder.image_for_article(brand, topic, geo_content._site_url(brand))
        note = res.get("note") or ""
        if res["mode"] == "none":
            db.set_image_note(content_id, "ไม่มีรูป — " + (note or "ไม่ทราบสาเหตุ"))
            return note
        if res["mode"] == "generated":
            gen_dir = BASE / "static" / "gen"
            gen_dir.mkdir(parents=True, exist_ok=True)
            (gen_dir / f"c{content_id}.png").write_bytes(res["png"])
            url = f"{_public_base()}/static/gen/c{content_id}.png"
        else:
            url = res["url"]
        item = db.get_content(content_id)
        if not item:
            return note
        alt = (res.get("alt") or topic).replace("\n", " ").replace("]", "").replace(")", "").strip()
        img = f"![{alt}]({url})"
        body = item["body_md"] or ""
        if body.lstrip().startswith(">"):
            # มี TL;DR (answer-first) อยู่บนสุด → แทรกรูปหลังบล็อก TL;DR ไม่ให้ answer-first ตก
            parts = body.split("\n\n", 1)
            body = (parts[0] + "\n\n" + img + "\n\n" + parts[1]) if len(parts) == 2 else (body + "\n\n" + img)
        else:
            body = f"{img}\n\n{body}"
        db.update_content_body(content_id, body)
        db.set_image_note(content_id, note)
    except Exception as e:
        note = f"ไม่มีรูป — ผิดพลาด {type(e).__name__}: {redact(e)[:80]}"
        try:
            db.set_image_note(content_id, note)
        except Exception:
            pass
    return note


def _brand_grounded(brand):
    """คืน brand ที่มี site_context (ดึงเนื้อหาเว็บจริงมา cache ครั้งแรก) เพื่อใช้ ground การเขียน"""
    try:
        if ai_client.context_stale(brand["site_context"]):        # ว่าง / หน้า placeholder ของเซิร์ฟเวอร์ / บางจนไม่มีข้อเท็จจริง → ดึงใหม่
            txt = ai_client.site_context(geo_content._site_url(brand))
            old = brand["site_context"] or ""
            if txt and (len(txt) > len(old) or ai_client.is_placeholder(old)):
                db.set_brand_site_context(brand["id"], txt)
                brand = db.get_brand(brand["id"])
            elif ai_client.is_placeholder(brand["site_context"]):
                db.set_brand_site_context(brand["id"], "")            # placeholder ห้ามใช้ ดีกว่าไม่มี
                brand = db.get_brand(brand["id"])
    except Exception:
        pass
    return brand


# ---------- auth ----------
def _open_session(request: Request, t, via: str = "password") -> None:
    """เปิด session ของลูกค้า/ทีมงาน (หลังตรวจตัวตนแล้วเท่านั้น) · via = password | line (LINE Login · app/line_login_web.py)"""
    if t["is_admin"]:
        db.log_staff(t["id"], "LOGIN", "/login", action="เข้าสู่ระบบด้วย LINE" if via == "line" else None)
    request.session.update({
        "tenant_id": t["id"], "email": t["email"],
        "name": t["name"] or t["email"], "is_admin": bool(t["is_admin"]), "auth_via": via,
    })
    request.session.pop("pw_at", None)
    if t["is_admin"]:
        request.session["guide_welcome"] = True     # หน้าแรกหลังเข้าสู่ระบบเด้งวิดีโอต้อนรับ (app/guide.py · ปิดถาวรได้ในป๊อปอัป)


@app.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None})


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    ip, who = _client_ip(request), email.strip().lower()[:200]
    if security.login_wait(ip, who):                       # ลองผิดถี่เกิน → ไม่ตรวจรหัสเลย (กันเดารหัส และกัน bcrypt กิน CPU)
        return templates.TemplateResponse(request, "login.html", {"error": "ลองเข้าสู่ระบบผิดหลายครั้งเกินไป รอ 15 นาทีแล้วลองใหม่"},
                                          status_code=429)
    t = db.get_tenant_by_email(email)
    if not t:                                              # ไม่ใช่บัญชีลูกค้า/ทีม: ตัวแทนขายที่หลงมาหน้านี้ (กดเข้าสู่ระบบจากหน้าแรก) → เข้าแดชบอร์ดตัวแทนได้เลย
        from . import agents as _ag
        if _ag.on(request):
            p, _err = _ag.password_login(email, password, ip)    # นับครั้งผิด/ล็อกแบบเดียวกับหน้า /agent/login
            if p:
                from .agents_web import _sign_in
                _sign_in(request, p)
                if _ag.pw_is_temp(p):
                    return _redirect(f"/agent/{p['token']}/settings#password")
                return _redirect(f"/agent/{p['token']}")
    if not t or not verify_pw(password, t["password_hash"]):
        security.login_failed(ip, who)
        return templates.TemplateResponse(request, "login.html", {"error": "อีเมลหรือรหัสผ่านไม่ถูกต้อง"})
    security.login_ok(ip, who)
    if t["disabled"]:
        return templates.TemplateResponse(request, "login.html", {"error": "บัญชีนี้ถูกปิดการใช้งานแล้ว ติดต่อเจ้าของระบบ"})
    _open_session(request, t)
    return _redirect("/admin" if t["is_admin"] else "/app")


# ปิดรับสมัครเอง — บัญชีลูกค้าสร้างโดยผู้ดูแลผ่านหน้า /admin เท่านั้น
@app.get("/register")
def register_page(request: Request):
    return _redirect("/login")


@app.post("/register")
def register(request: Request):
    return _redirect("/login")


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return _redirect("/login")


# ---------- landing (public) ----------
def _landing_ctx() -> dict:
    from . import partners as _pt
    return {"plans": {k: v for k, v in billing.PLANS.items() if k != "free" or billing.free_open()},
            "free_open": billing.free_open(), "addons": billing.ADDONS, "ai_live": _ai_live(),
            "yearly_pct": quotes.yearly_discount(), "refund_days": execs.MANDATE["refund_days"],
            "partner_pct": _pt.pct(), "partner_months": _pt.months(),
            "stripe_on": stripe_pay.available(),
            "start_price": f"{billing.PLANS['pro']['price']:,}", "vat_pct": f"{quotes.VAT_RATE:g}"}   # หน้าแรกแบบเอเจนซี: ราคาเริ่มต้นจากระบบ


def _landing_page(request: Request, lang: str):
    """หน้าแรก 5 ภาษา — template เดียว ข้อความจาก landing_i18n · ตัวเลข/ราคา/ผลจริงจากระบบเหมือนกันทุกภาษา"""
    from . import landing_i18n as L
    ctx = _landing_ctx()
    t = L.T[lang]
    live = ctx["ai_live"]
    base = str(request.base_url).rstrip("/")
    ctx["articles"] = _home_articles()
    ctx.update(T=t, lang=lang, html_lang=L.HTML_LANG[lang], og_locale=L.OG_LOCALE[lang],
               font=L.FONTS[lang][0], font_css=L.FONTS[lang][1], ai_text=live["text"] if live["n"] else t["ai_fallback"],
               langs=[{"code": c, "name": L.NAMES[c], "path": L.PATHS[c], "href": "/?lang=th" if c == "th" else L.PATHS[c], "hreflang": L.HTML_LANG[c]} for c in L.LANGS],
               canonical=base + L.PATHS[lang], base=base, src="home" if lang == "th" else f"home-{lang}",
               proof=_proof_view(_landing_proof(), lang), call_plan=L.CALL_PLAN, preview=False)
    resp = templates.TemplateResponse(request, "landing_v2.html", ctx)
    return _remember_home_lang(request, resp, lang)


def _home_articles(n: int = 3) -> list:
    """บทความล่าสุดของเจอ.AI — หน้าแรกต้องลิงก์หาคอนเทนต์ (Google ให้น้ำหนักหน้าที่มีลิงก์จริง) · ใช้ทั้งหน้าแรกเดิมและชุดใหม่"""
    sb = _self_brand()
    pub = sorted([i for i in db.list_content(sb["id"]) if i["status"] == "published"],
                 key=lambda i: i["published_at"] or i["created_at"] or "", reverse=True) if sb else []
    return [{"title": i["title"], "url": f"/geo/{i['id']}"} for i in pub[:n]]


def _remember_home_lang(request: Request, resp, lang: str):
    from . import i18n
    if request.cookies.get(i18n.COOKIE) != lang and (lang != "th" or i18n.valid(request.query_params.get("lang"))):
        resp.set_cookie(i18n.COOKIE, lang, max_age=365 * 86400, samesite="lax", secure=request.url.scheme == "https")
    return resp


@app.get("/")
def landing(request: Request):
    from . import i18n
    remembered = i18n.valid(request.cookies.get(i18n.COOKIE))
    if not i18n.valid(request.query_params.get("lang")) and remembered and remembered != "th":
        return _redirect(i18n.PATHS[remembered])          # เลือกภาษาไว้แล้ว → หน้าแรกภาษานั้น (เลือกไทยคืน = /?lang=th)
    from . import flags, marketing_web
    if flags.active("marketing_v2", request):             # หน้าแรกชุดใหม่ (stage 02) · flag ปิด = หน้าเดิมทุกอย่าง (รวม /en /zh /ja /ko)
        return _remember_home_lang(request, marketing_web.home(request), "th")
    return _landing_page(request, "th")


def _landing_lang(request: Request, lang: str):
    """หน้าแรกภาษาอื่น: flag marketing_v2 active = หน้าชุดใหม่ที่แปลแล้ว · ปิด = หน้าเดิม"""
    from . import flags, marketing_web
    if flags.active("marketing_v2", request):
        return _remember_home_lang(request, marketing_web.home(request, lang), lang)
    return _landing_page(request, lang)


@app.get("/en")
def landing_en(request: Request):
    return _landing_lang(request, "en")


@app.get("/zh")
def landing_zh(request: Request):
    return _landing_lang(request, "zh")


@app.get("/ja")
def landing_ja(request: Request):
    return _landing_lang(request, "ja")


@app.get("/ko")
def landing_ko(request: Request):
    return _landing_lang(request, "ko")


# หน้าแรกแบบเดิม — เก็บไว้เผื่อย้อนกลับ (ไม่ให้ Google เก็บ)
@app.get("/preview/landing-old")
def landing_old(request: Request):
    r = templates.TemplateResponse(request, "landing.html", _landing_ctx())
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


_PROOF = {"ts": 0.0, "val": None}


def _landing_proof() -> dict | None:
    """ผลจริงบนหน้าแรก: ลูกค้าที่อนุญาตใช้ชื่อ และผลถาม AI ดีขึ้นมากที่สุด (รอบแรก → ล่าสุด ชุดคำถามเดียวกัน)
    ไม่มีใครเข้าเกณฑ์ = ไม่โชว์ส่วนนี้ · ตัวเลขมาจาก ai_trend เท่านั้น ไม่มีตัวเลขในโค้ด · แคช 10 นาที
    เก็บเป็นข้อมูลดิบ (วันที่ ISO · เอนจินที่ขยับเป็นตัวเลข) แล้วค่อยแปลงตามภาษาใน _proof_view"""
    import time
    from . import marketing, results as RS
    if time.time() - _PROOF["ts"] < 600:
        return _PROOF["val"]
    best = None
    try:
        for b in RS.brands():
            if not b["case_study_ok"]:
                continue
            t = marketing.ai_trend(b["id"])
            if t and (best is None or t["last"]["hits"] - t["first"]["hits"] > best["last"] - best["first"]):
                fe, le = t["first"].get("eng") or {}, t["last"].get("eng") or {}
                moved = [(marketing.ENGINE_TH.get(k, k), fe.get(k, [0, 0])[0], v[0], v[1])
                         for k, v in le.items() if v[0] > fe.get(k, [0, 0])[0]]
                best = {"name": b["name"], "domain": RS._apex(b["domain"] or ""), "asked": t["asked"],
                        "first": t["first"]["hits"], "last": t["last"]["hits"],
                        "first_iso": t["first"]["at"], "last_iso": t["last"]["at"], "engines": t["engines"], "moved": moved[:3]}
    except Exception:
        best = None
    _PROOF.update(ts=time.time(), val=best)
    return best


def _proof_view(p: dict | None, lang: str) -> dict | None:
    """ผลจริงในภาษาของหน้า · ภาษาอื่นเรียกลูกค้าด้วยโดเมน (ชื่อบริษัทเป็นภาษาไทย)"""
    from . import landing_i18n as L
    if not p:
        return None
    t = L.T[lang]
    return {**p, "who": p["name"] if lang == "th" or not p["domain"] else p["domain"],
            "first_at": L.date(p["first_iso"], lang), "last_at": L.date(p["last_iso"], lang),
            "moved": [t["moved"].format(e=e, a=a, b=b, n=n) for e, a, b, n in p["moved"]]}


# หน้าแรกแบบใหม่ขึ้นเป็นหน้าแรกจริงแล้ว (25 ต.ค. 2569) — ลิงก์ทดลองเดิมพาไปหน้าแรก
@app.get("/preview/landing")
def landing_preview(request: Request):
    return _redirect("/")


@app.post("/api/contact")
async def api_contact(request: Request):
    """ฟอร์มติดต่อจากหน้า landing (public) → เก็บ lead + แจ้ง admin"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if (body.get("company") or "").strip():        # honeypot: บอทกรอก → เงียบ
        return JSONResponse({"ok": True})
    name = (body.get("name") or "").strip()[:120]
    contact = (body.get("contact") or "").strip()[:160]
    plan = (body.get("plan") or "").strip()[:60]
    message = (body.get("message") or "").strip()[:1000]
    if not name or not contact:
        return JSONResponse({"error": "กรุณากรอกชื่อและช่องทางติดต่อ"}, status_code=400)
    db.add_contact(name, contact, plan, message, _i18n.lang_of(request))
    pipeline.alert_admins(f"📩 คำขอนัดคุยใหม่: {name}" + (f" · สนใจ {plan}" if plan else "") + " — ผูกกับดีลที่หน้าดีล",
                          "/admin/deals#requests", "contact")          # กระดิ่ง + LINE (ไม่ส่งอีเมล) · ช่องทางติดต่อดูในแอป ไม่ส่งออกไปใน LINE
    return JSONResponse({"ok": True})


# ---------- ลูกค้าเป้าหมาย: ตรวจเว็บฟรี (public) + ผู้บริหารเอเจนต์โหมดเสนอ ----------
def _client_ip(request: Request) -> str:
    return security.client_ip(request)


async def _save_slip(slip, prefix: str) -> tuple[str | None, str]:
    """เก็บสลิปที่อัปโหลด → (path ใต้ uploads/ หรือ None ถ้าไม่ได้แนบ, ข้อความผิดพลาด)
    ชื่อไฟล์สุ่มเอง นามสกุลมาจากเนื้อไฟล์จริง — ไม่ใช้อะไรจากชื่อไฟล์ของผู้ใช้เลย"""
    data, ext, err = await security.read_slip(slip)
    if err or data is None:
        return None, err
    up = BASE.parent / "uploads" / "slips"
    up.mkdir(parents=True, exist_ok=True)
    fname = f"{prefix}{secrets.token_hex(8)}{ext}"
    (up / fname).write_bytes(data)
    return f"slips/{fname}", ""


def _slip_response(rel_path: str):
    """ส่งไฟล์สลิปให้ทีมงานดู — ชนิดตามนามสกุลที่เราตั้งเอง และห้ามเบราว์เซอร์เดาชนิดเอง (กันไฟล์ปลอมเป็น HTML)"""
    f = (BASE.parent / "uploads" / rel_path).resolve()
    if (BASE.parent / "uploads").resolve() not in f.parents or not f.is_file():
        return Response("not found", status_code=404)
    ext = f.suffix.lower()
    ct = security.SLIP_TYPES.get(".jpg" if ext == ".jpeg" else ext, "application/octet-stream")
    return Response(f.read_bytes(), media_type=ct, headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"})


def _run_lead_audit(lead_id: int, site: str, ip: str = "") -> str:
    return pipeline.run_lead_audit(lead_id, site, ip)


def _ceo_propose(lead) -> int | None:
    return pipeline.ceo_propose(lead)


def _src(v: str) -> str:
    import re as _re
    v = (v or "").strip().lower()[:24]
    return v if _re.fullmatch(r"[a-z0-9_-]{1,24}", v) else ""


def _ref(request: Request, ref: str = "") -> str:
    """รหัสพันธมิตร: คุกกี้ของลิงก์แรกที่ยัง active ชนะ (ลิงก์แรกได้) · ไม่มี = ?ref= ในลิงก์"""
    from . import agents
    first = agents.first_ref(_src(request.cookies.get("jr_ref", "")))
    return first["code"] if first else (_src(ref) or _src(request.cookies.get("jr_ref", "")))


@app.get("/p/{code}")
def partner_link(request: Request, code: str):
    """ลิงก์แนะนำของพันธมิตร → หน้าตรวจเว็บฟรี + จำรหัสไว้ 60 วัน"""
    from . import partners
    from . import agents
    code = _src(code)
    first = agents.first_ref(_src(request.cookies.get("jr_ref", "")))
    if first:                                              # ลิงก์แรกได้: เคยมาจากลิงก์ของคนอื่นที่ยัง active → ไม่ทับ
        code = first["code"]
    p = db.find_partner(code=code) if code else None
    resp = _redirect(f"/audit?src=partner&ref={code}" if p and p["status"] == "active" else "/audit")
    if p and p["status"] == "active" and not first:
        resp.set_cookie("jr_ref", code, max_age=partners.COOKIE_DAYS * 86400, httponly=True, samesite="lax")
    return resp


@app.get("/audit")
def audit_page(request: Request, src: str = "", ref: str = ""):
    return templates.TemplateResponse(request, "audit.html", {"error": "", "url": "", "src": _src(src), "ref": _ref(request, ref)})


@app.post("/audit")
def audit_run(request: Request, url: str = Form(""), website: str = Form(""), src: str = Form(""), ref: str = Form(""),
              utm_source: str = Form(""), ent: str = Form("")):
    src = _src(src)
    ref = _ref(request, ref)
    att = _an.classify(partner=bool(ref), utm_source=utm_source, src=src, entry=ent)   # stage 08B: ที่มาแบบ allowlist
    if website.strip():                                   # honeypot: บอทกรอก → เงียบ
        return _redirect("/audit")
    site = leads.normalize_url(url)
    if not site or not netguard.url_public(site):         # ชื่อที่ชี้เข้า IP ภายใน = ไม่ตรวจ (กัน SSRF — ดู app/netguard.py)
        return templates.TemplateResponse(request, "audit.html", {"error": "กรอกที่อยู่เว็บให้ถูกต้อง เช่น example.co.th", "url": url, "src": src})
    import datetime as _dt
    ip = _client_ip(request)
    since = (_dt.datetime.now() - _dt.timedelta(hours=leads.REUSE_AUDIT_HOURS)).isoformat(timespec="seconds")
    is_staff = getattr(request.state, "staff", None) is not None   # ทีมงานที่ล็อกอินตรวจเว็บให้ลูกค้าได้ไม่จำกัด
    by = request.session.get("tenant_id") or None                  # ล็อกอินแล้ว = นับต่อบัญชี · ไม่ได้ล็อกอิน = นับต่อ IP
    cap = None if is_staff else leads.AUDITS_PER_ACCOUNT_PER_DAY if by else leads.AUDITS_PER_IP_PER_DAY
    used = 0 if cap is None else db.count_account_audits_since(by, since) if by else db.count_audits_since(ip, since)
    if cap is not None and used >= cap:
        return templates.TemplateResponse(request, "audit.html", {"error": f"วันนี้ตรวจครบ {cap} เว็บแล้ว พรุ่งนี้ตรวจต่อได้", "url": url, "src": src})
    dom = leads.domain_of(site)
    recent = db.find_lead_by_domain(dom)
    if recent and not leads.reusable_for(recent, ip=ip):
        recent = None                                     # ลีดของคนอื่น → ไม่ส่งต่อ token/ข้อมูลของเขา สร้างลีดใหม่ให้ผู้ขอคนนี้
    if recent and recent["audit_json"] and recent["token"] and (recent["audit_at"] or "") >= since:
        _remember_lead_lang(request, recent["id"])
        _an.emit("audit_started", recent["id"], {"reused": True}, request=request, **att)
        return _redirect(f"/audit/{recent['token']}")   # คนเดิม โดเมนเดิม ภายใน 24 ชม. ใช้ผลเดิม
    lid = recent["id"] if recent else db.add_lead(site, dom, source="audit", ip=ip)
    _remember_lead_lang(request, lid)                     # ภาษาของหน้า = ภาษาอีเมลที่ลีดจะได้รับ
    if src and not (recent and recent["src"]):
        db.update_lead(lid, src=src)                      # ช่องทางที่ลีดมา (รหัสในลิงก์ที่ CMO โพสต์)
    if ref:
        from . import partners
        partners.attribute(lid, ref, "ลิงก์แนะนำ")              # มาจากพันธมิตร (ครั้งแรกเท่านั้น)
    _an.emit("audit_started", lid, {"reused": False}, request=request, **att)
    from . import flags, snapshot
    if flags.active("snapshot_v2", request):                # stage 04A: ตรวจเบื้องหลัง แล้วพาไปหน้าสถานะจริงทันที (ไม่ให้รอค้างที่ปุ่ม)
        token = db.get_lead(lid)["token"] or leads.new_token()
        db.update_lead(lid, token=token, audit_by=by, audit_at=db.now(), **({"ip": ip} if ip else {}))   # นับโควตาตั้งแต่เข้าคิว
        snapshot.start(lid, site, ip)
        return _redirect(f"/audit/{token}")
    try:
        token = _run_lead_audit(lid, site, ip)
        db.update_lead(lid, audit_by=by)                  # None = คนทั่วไป (นับรวมโควตาของ IP)
        _an.emit("audit_completed", lid, {"status": "completed"}, request=request)
    except Exception:
        _an.emit("audit_completed", lid, {"status": "failed"}, request=request)
        return templates.TemplateResponse(request, "audit.html", {"error": "ตรวจไม่สำเร็จ ลองใหม่อีกครั้ง หรือเช็กว่าเว็บเปิดได้", "url": url, "src": src})
    deep_audit.start(lid)                                 # รายงานเต็มชั้น 1 ทำต่อเบื้องหลัง หน้าผลจะอัปเดตเอง
    return _redirect(f"/audit/{token}")


def _audit_result_ctx(lead, sent=False, error="", replied=False):
    report = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {"checks": []}
    t1, t2 = deep_audit.tier1(lead), deep_audit.tier2(lead)
    return {"lead": lead, "report": report, "score": leads.score_audit(report), "summary": leads.public_summary(report),
            "sent": sent or bool(lead["consent"]), "error": error, "replied": replied,
            "deep": t1 if t1.get("state") == "done" else None, "ai": t2 if t2.get("state") == "done" else None, "ai_state": t2,
            "progress": deep_audit.progress(lead), "highlights": deep_audit.highlights(t1, t2), "benchmark": deep_audit.BENCHMARK}


def _report_locked(request: Request, lead) -> bool:
    from . import line_login
    return line_login.locked(request, lead)


def _report_v2(request: Request, lead, snap: dict, *, form: dict | None = None, errors: dict | None = None, status_code: int = 200,
               bc_form: dict | None = None, bc_errors: dict | None = None, bc_saved: bool = False, line_note: str = "",
               unlock_error: str = ""):
    """stage 05/06: รายงาน 4 ช่อง + ฟอร์มขอแผน (หน้าไทย · flag report_v2) · ข้อมูลทั้งหมดอ่านจากของเดิม ไม่เขียน DB"""
    from . import report_view, plan_request, flags
    from . import line_plan, business_context
    ctx_on = flags.active("context_v2", request)
    bc = business_context.view(lead) if ctx_on else None
    vm = report_view.build(lead, snap, bc)
    report_view.record(lead, vm, bc["version"] if bc else 0)             # stage 05-full: เก็บประวัติเมื่อผลวัดเปลี่ยน (เพิ่มอย่างเดียว)
    plan_on = flags.active("plan_request_v2", request)
    pr = plan_request.latest(lead["id"]) if plan_on else None
    if bc and bc_form is not None:
        bc["form"] = bc_form
    vm["history"] = report_view.history(lead)
    try:
        from . import appointments as _ap
        from . import meet as _mt
        if _mt.on():
            _cur = _mt.upcoming(lead["id"])
            _appt = _mt.info(*_cur) if _cur and _cur[1]["status"] == "confirmed" else _cur[1] if _cur else None
        else:
            _appt = _ap.active_for_lead(lead["id"]) if _flags.active("line_appointments", request) else None
    except Exception:
        _appt = None
    vm["next"] = report_view.next_step(ctx_on, bc, plan_on, pr, report_view.shown_quote(lead["id"]), _appt)
    lock = _report_locked(request, lead)
    if lock:                                             # ส่วนที่ล็อกไม่ส่งไปที่เบราว์เซอร์เลย (เบลอด้วย CSS อย่างเดียว = เปิดดูซอร์สได้)
        vm = {**vm, "has_ai": bool(vm.get("ai_tests")), "has_comp": bool(vm.get("competitor")), "has_draft": bool(vm.get("draft")),   # การ์ดปลดล็อกบอกเฉพาะของที่มีจริง
              "draft": None, "ai_tests": [], "history": [], "competitor": None}
    resp = templates.TemplateResponse(request, "mk/report.html", {
        "locked": lock, "unlock_error": unlock_error, "unlock_qr": __import__("app.agents", fromlist=["qr_data_uri"]).qr_data_uri(pipeline.result_url(lead)) if lock else "",
        "line_note": line_note if line_note in ("ok", "add") and lead["unlocked_at"] else "", "line_add": line_plan.add_friend_url() if line_note == "add" else "",
        "an_on": _an.enabled() and not _an._excluded(request), "ctx_on": ctx_on, "bc": bc, "bc_errors": bc_errors or {}, "bc_open": bool(bc_errors), "bc_saved": bc_saved,
        "bc_note": business_context.ai_comparability(lead, deep_audit.tier2(lead)) if ctx_on else None,
        "lead": lead, "vm": vm, "snap": snap, "preview": True, "plan_on": plan_on, "plan": pr, "line_on": plan_on and line_plan.active(request),
        "form": form or {"idem_key": plan_request.new_key()}, "errors": errors or {}, "pr": plan_request}, status_code=status_code)
    # รายงานส่วนตัว: เข้าถึงด้วยลิงก์ token เท่านั้น · ห้ามแคชร่วม/เก็บ · noindex ไม่ใช่การป้องกัน (ดู STATUS 05-full ข้อจำกัด)
    resp.headers.update({"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})
    return resp


@app.get("/audit/{token}")
def audit_result(request: Request, token: str, sent: int = 0, replied: int = 0, via: str = "", view: str = "", ctx: int = 0, line: str = ""):
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/audit")
    if via == "mail":
        pipeline.mark_opened(lead)
    from . import snapshot
    snap = snapshot.view(lead)
    if snap.get("state") in ("queued", "running", "failed"):   # stage 04A: ยังตรวจไม่เสร็จ/ล้ม → หน้าสถานะจริง (ลีดเดิมไม่มี snapshot_json → หน้าเดิม)
        resp = templates.TemplateResponse(request, "mk/snapshot.html", {"lead": lead, "snap": snap, "preview": True, "token": token})
        resp.headers.update({"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"})
        return resp
    if lead["audit_json"] and deep_audit.progress(lead)["tier1"] in ("none", "error"):
        deep_audit.start(lead["id"])                      # ลีดเก่า/หาเอง: เปิดหน้าครั้งแรกค่อยทำรายงานเต็ม
        lead = db.get_lead(lead["id"])
    if _i18n.lang_of(request) == "th" and _flags.active("report_v2", request) and (view != "full" or _report_locked(request, lead)):
        return _report_v2(request, lead, snap, bc_saved=bool(ctx), line_note=line)          # stage 05: รายงาน 4 ช่อง (ตารางละเอียดเดิมอยู่ที่ ?view=full)
    if _flags.active("report_v2", request):                     # รายงานฉบับเต็มหน้าตาเดียวกับหน้าแรก (ข้อมูล/ข้อความเหมือนเดิม) · flag ปิด = หน้าเดิม
        resp = templates.TemplateResponse(request, "mk/report_full.html",
                                          {**_audit_result_ctx(lead, sent=bool(sent), replied=bool(replied)), "snap": snap, "preview": True})
        resp.headers.update({"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})
        return resp
    return templates.TemplateResponse(request, "audit_result.html", {**_audit_result_ctx(lead, sent=bool(sent), replied=bool(replied)), "snap": snap})


@app.post("/audit/{token}/plan", dependencies=[Depends(_csrf.require_csrf)])
async def audit_plan_request(request: Request, token: str):
    """stage 06: ขอแผนจากรายงาน · บันทึกลง plan_requests ก่อน แล้วจึงแสดง "ได้รับแล้ว" · กดซ้ำ (idem_key เดิม) = ไม่สร้างซ้ำ"""
    from . import plan_request, snapshot
    if not _flags.active("plan_request_v2", request):
        from fastapi import HTTPException
        raise HTTPException(status_code=404)
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/audit")
    form = dict(await request.form())
    if (form.get("website") or "").strip():               # honeypot: บอทกรอก → เงียบ
        return _redirect(f"/audit/{token}")
    v, err = plan_request.validate(form)
    if err:
        return _report_v2(request, lead, snapshot.view(lead), form=v, errors=err, status_code=422)
    try:
        pid, created = plan_request.submit(lead, v, _client_ip(request))
    except Exception:
        return _report_v2(request, lead, snapshot.view(lead), form=v, status_code=500,
                          errors={"_": "บันทึกคำขอไม่สำเร็จ ยังไม่ได้ส่งถึงทีม ลองกดส่งอีกครั้ง หรือทัก LINE ของเจอ.AI"})
    if created:
        _remember_lead_lang(request, lead["id"])
    plan_request.after_submit(lead, pid, created, plan_request.CHANNELS[v["contact_channel"]])   # ช่องทางติดต่อดูในแอป ไม่ส่งออกไปในข้อความแจ้ง
    return _redirect(f"/audit/{token}#plan")


@app.post("/audit/{token}/context", dependencies=[Depends(_csrf.require_csrf)])
async def audit_context(request: Request, token: str):
    """stage 04B: ลูกค้ายืนยัน/แก้ข้อมูลธุรกิจ · บันทึกเป็นเวอร์ชันใหม่ · ข้อมูลผิด = แสดงฟอร์มพร้อมค่าที่กรอกไว้ (422)"""
    from . import business_context, snapshot
    from fastapi import HTTPException
    if not (_flags.active("report_v2", request) and _flags.active("context_v2", request)):
        raise HTTPException(status_code=404)
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/audit")
    form = dict(await request.form())
    if (form.get("website") or "").strip():
        return _redirect(f"/audit/{token}")
    v, err = business_context.validate(form, lead)
    shown = {**{k: v[k] for k, _ in business_context.FIELDS},
             "questions": "\n".join(v["questions"]) if not err.get("questions") else (form.get("questions") or "")}
    if err:
        return _report_v2(request, lead, snapshot.view(lead), bc_form=shown, bc_errors=err, status_code=422)
    try:
        ver = business_context.save(lead, v, "customer")
    except ValueError as e:
        return _report_v2(request, lead, snapshot.view(lead), bc_form=shown, bc_errors={"_": str(e)}, status_code=409)
    except Exception:
        return _report_v2(request, lead, snapshot.view(lead), bc_form=shown, status_code=500,
                          bc_errors={"_": "บันทึกไม่สำเร็จ ข้อมูลยังไม่ถูกเปลี่ยน ลองกดบันทึกอีกครั้ง"})
    _an.emit("business_context_confirmed", lead["id"], {"version": ver}, request=request)   # หลังบันทึกสำเร็จเท่านั้น
    return _redirect(f"/audit/{token}?ctx=1#context")


@app.get("/audit/{token}/line")
def audit_line(request: Request, token: str):
    """stage 06A-1: ปุ่ม "คุยต่อใน LINE" → ออกรหัสใช้ครั้งเดียว (ใช้ซ้ำถ้ายังไม่หมดอายุ) แล้วพาไปแชต OA พร้อมข้อความที่พิมพ์ไว้"""
    from . import line_plan
    from fastapi import HTTPException
    if not (_flags.active("plan_request_v2", request) and line_plan.active(request)):
        raise HTTPException(status_code=404)
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/audit")
    url = line_plan.oa_message_url(line_plan.prefill_text(lead, line_plan.code_for(lead)))
    _an.emit("booking_link_clicked", lead["id"], {"target": "line"}, request=request)   # นับฝั่งเซิร์ฟเวอร์ ไม่ต้องใช้ JS
    return RedirectResponse(url, status_code=303, headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.post("/audit/{token}/event", dependencies=[Depends(_csrf.require_csrf)])
async def audit_event(request: Request, token: str):
    """stage 08B: การกระทำจากเบราว์เซอร์ (เปิดหลักฐาน) · same-origin + CSRF · รับเฉพาะชื่อ/ค่าที่อยู่ในรายการ · flag ปิด = 404"""
    from fastapi import HTTPException
    if not _an.enabled():
        raise HTTPException(status_code=404)
    lead = db.get_lead_by_token(token)
    if not lead:
        raise HTTPException(status_code=404)
    form = await request.form()
    res = _an.emit_browser(str(form.get("name") or ""), lead["id"], {"section": form.get("section"), "lane": form.get("lane")}, request=request)
    return Response(status_code=204 if res in ("ok", "dup", "capped", "off") else 400)


@app.get("/audit/{token}/progress")
def audit_progress(request: Request, token: str):
    lead = db.get_lead_by_token(token)
    if not lead:
        return JSONResponse({"error": "not found"}, status_code=404)
    p = deep_audit.progress(lead)
    if p.get("step"):
        p["step"] = _i18n.tr(p["step"], _i18n.lang_of(request))      # ขั้นที่กำลังทำ ตามภาษาที่ลูกค้าเลือก
    return JSONResponse(p, headers={"Cache-Control": "no-store"})


@app.post("/audit/{token}/contact")
def audit_contact(request: Request, token: str, name: str = Form(""), email: str = Form(""), contact: str = Form(""),
                  consent: str = Form(""), website: str = Form(""), unlock: str = Form("")):
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/audit")
    if website.strip():
        return _redirect(f"/audit/{token}")
    if unlock and _report_locked(request, lead) and ("@" not in email or not consent):
        from . import snapshot
        return _report_v2(request, lead, snapshot.view(lead), unlock_error="กรอกอีเมลให้ถูกต้อง และติ๊กยินยอมก่อนเปิดรายงานเต็ม", status_code=422)
    if not (email.strip() or contact.strip()):
        return templates.TemplateResponse(request, "audit_result.html", _audit_result_ctx(lead, error="กรอกอีเมลหรือ LINE/เบอร์โทรอย่างน้อยหนึ่งอย่าง"))
    if not consent:
        return templates.TemplateResponse(request, "audit_result.html", _audit_result_ctx(lead, error="ติ๊กยินยอมให้ติดต่อกลับก่อน เราถึงจะส่งแผนให้ได้"))
    db.update_lead(lead["id"], name=name.strip()[:120] or None, email=email.strip().lower()[:160] or None,
                   contact=contact.strip()[:160] or None, consent=1)
    _remember_lead_lang(request, lead["id"])
    cust = leads.customer_brand(lead["domain"])
    if cust:                                              # ลูกค้าเดิมทิ้งช่องทางติดต่อ = อาจต้องการความช่วยเหลือ ไม่ใช่ลีดใหม่
        pipeline.alert_admins(f"👤 ลูกค้าเดิม {cust['name']} ({lead['domain']}) ทิ้งช่องทางติดต่อจากหน้าตรวจเว็บฟรี" + (f" · {name.strip()}" if name.strip() else ""),
                              f"/admin/leads/{lead['id']}", "lead", subject=f"👤 ลูกค้าเดิมติดต่อมา: {lead['domain']}")
    else:
        pipeline.alert_admins(f"🎯 ลูกค้าเป้าหมายใหม่จากตรวจเว็บฟรี: {lead['domain']}" + (f" · {name.strip()}" if name.strip() else ""),
                              f"/admin/leads/{lead['id']}", "lead", subject=f"🎯 ลูกค้าเป้าหมายใหม่: {lead['domain']}")
    try:
        _ceo_propose(db.get_lead(lead["id"]))
    except Exception:
        pass   # ข้อเสนอสร้างทีหลังได้จากหน้าแอดมิน ไม่ให้ลูกค้าเห็น error
    deep_audit.start(lead["id"], ai=True, reason="contact_form")   # ทิ้งช่องทางติดต่อ = สนใจจริง → วัด AI 20 คำถาม (ชั้น 2)
    return _redirect(f"/audit/{token}?sent=1")


@app.get("/admin/leads")
def admin_leads(request: Request, status: str = "", notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    all_rows = db.list_leads(None, 5000)
    from . import c360
    t = _staff_row(request)
    if c360.scoped(t):                                    # ฝ่ายขายเห็นเฉพาะลีดที่ยังไม่มอบหมายหรือของตัวเอง (เหมือนหน้า Today)
        all_rows = [l for l in all_rows if c360.lead_visible(t, l)]
    cmap = leads.customer_map()
    rows = []
    for l in all_rows:
        if status and l["status"] != status:
            continue
        d = dict(l)
        cb = leads.customer_brand(d["domain"], cmap)
        d["customer"] = {"id": cb["id"], "name": cb["name"]} if cb else None
        rep = json.loads(d["audit_json"]) if d.get("audit_json") else None
        d["sc"] = leads.score_audit(rep, leads.lead_ai(d)) if rep else None
        d["pending"] = db.count_decisions_for_lead(d["id"], "proposed")
        d["quote"] = next((dict(x) for x in db.list_quotes(d["id"], None, 5) if x["status"] in quotes.OPEN and x["status"] != "draft"), None)
        rows.append(d)
    return templates.TemplateResponse(request, "admin_leads.html",
        {"leads": rows, "statuses": leads.STATUSES, "status_label": leads.STATUS_LABEL, "pipeline": leads.PIPELINE,
         "funnel": leads.funnel(all_rows), "sources": leads.SOURCES, "qstatus": quotes.STATUS_LABEL, "filter": status, "notice": notice})


@app.post("/admin/leads/import")
def admin_leads_import(request: Request, text: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    added = skipped = 0
    for row in leads.parse_import(text):
        if db.find_lead_by_domain(row["domain"]):
            skipped += 1
            continue
        db.add_lead(row["url"], row["domain"], source="import", name=row["name"], email=row["email"])
        added += 1
    return _redirect(f"/admin/leads?notice=นำเข้า {added} ราย" + (f" ข้ามซ้ำ {skipped}" if skipped else ""))


@app.post("/admin/leads/{lead_id}/status")
def admin_lead_status(request: Request, lead_id: int, status: str = Form("new")):
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    who = request.session.get("email") or "admin"
    if lead and status in leads.STATUS_LABEL and status != lead["status"]:
        if status == "unsubscribed":
            pipeline.unsubscribe(lead, who)
        else:
            db.update_lead(lead_id, status=status)
            db.add_lead_event(lead_id, "status", f"{leads.STATUS_LABEL[lead['status']]} → {leads.STATUS_LABEL[status]}", who)
    ref = request.headers.get("referer") or ""
    return _redirect(f"/admin/leads/{lead_id}" if f"/admin/leads/{lead_id}" in ref else "/admin/leads")


@app.post("/admin/leads/{lead_id}/audit")
def admin_lead_audit(request: Request, lead_id: int):
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    try:
        _run_lead_audit(lead_id, lead["site_url"])
    except Exception as e:
        return _redirect(f"/admin/leads?notice=ตรวจ {lead['domain']} ไม่สำเร็จ: {type(e).__name__}")
    return _redirect(f"/admin/leads?notice=ตรวจ {lead['domain']} แล้ว")


@app.post("/admin/leads/{lead_id}/propose")
def admin_lead_propose(request: Request, lead_id: int):
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead or not lead["audit_json"]:
        return _redirect("/admin/leads?notice=ต้องตรวจเว็บก่อน CEO ถึงจะเสนอได้")
    did = _ceo_propose(lead)
    return _redirect("/admin/decisions" if did else "/admin/leads?notice=ไม่มีผลตรวจให้เสนอ")


def _execute_decision(d, who: str) -> str:
    return pipeline.execute_decision(d, who)


def _decisions_ctx(request: Request, notice: str = ""):
    pending = []
    for d in db.list_decisions("proposed", 50):
        x = dict(d)
        try:
            x["pl"] = json.loads(x.get("payload_json") or "{}")
        except Exception:
            x["pl"] = {}
        if x["pl"].get("quote_id"):
            qq = db.get_quote(x["pl"]["quote_id"])
            x["quote"] = dict(qq) if qq else None
        pending.append(x)
    history = [dict(d) for d in db.list_decisions(None, 60) if d["status"] != "proposed"]
    kpi = execs.kpis()
    awaiting = []                                            # ใบเสนอราคาที่ลูกค้ายืนยันแล้ว รอเงินเข้า/รอคุณยืนยัน
    for st in ("accepted", "claimed"):
        for qq in db.list_quotes(None, st, 50):
            x = dict(qq)
            l = db.get_lead(qq["lead_id"])
            x["domain"] = l["domain"] if l else "?"
            x["status_label"] = quotes.STATUS_LABEL.get(qq["status"], qq["status"])
            awaiting.append(x)
    return {"pending": pending, "history": history, "stats": db.decision_stats(), "mandate": execs.MANDATE,
            "agents": execs.AGENTS, "kinds": execs.KINDS, "notice": notice, "awaiting": awaiting,
            "kpi": kpi, "by_src": kpi["values"].get("audits_by_src") or {},
            "gates": [execs.auto_gate(k) for k in execs.KINDS if k != "digest"],
            "paused": execs.paused(), "mode": execs.mode_label()}


@app.get("/admin/decisions")
def admin_decisions(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_decisions.html", _decisions_ctx(request, notice))


@app.post("/admin/decisions/{did}/approve")
def admin_decision_approve(request: Request, did: int):
    if not _is_admin(request):
        return _redirect("/login")
    d = db.get_decision(did)
    if not d or d["status"] != "proposed":
        return _redirect("/admin/decisions")
    who = request.session.get("email") or "admin"
    try:
        result = _execute_decision(d, who)
        db.set_decision(did, "executed", who, result)
    except sms.QuietHours:
        return _redirect("/admin/decisions?notice=ตอนนี้นอกเวลาส่ง SMS (08:00–20:00) — ข้อเสนอยังค้างอยู่ กดอนุมัติอีกครั้งหลัง 08:00 (ถ้าเรื่องนี้ตัดสินเอง ระบบส่งให้รอบ 08:00)")
    except Exception as e:
        db.set_decision(did, "approved", who, f"อนุมัติแล้วแต่ทำไม่สำเร็จ: {type(e).__name__}: {redact(e)[:120]}")
        result = f"ทำไม่สำเร็จ: {type(e).__name__}"
    return _redirect(f"/admin/decisions?notice={result}")


@app.post("/admin/decisions/{did}/reject")
def admin_decision_reject(request: Request, did: int, reason: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    d = db.get_decision(did)
    if d and d["status"] == "proposed":
        db.set_decision(did, "rejected", request.session.get("email") or "admin", reason.strip()[:300] or None)
    return _redirect("/admin/decisions?notice=ปฏิเสธแล้ว — ระบบนับเป็นการตัดสินใจที่ไม่ตรงกัน")


@app.post("/admin/digest/run")
def admin_digest_run(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    res = execs.morning_digest(_public_base())
    note = "ทำสรุปเช้าแล้ว" + (f" · ส่งอีเมล {len(res['sent_to'])} ฉบับ" if res["sent_to"] else " · ไม่มีแอดมินที่อีเมลใช้ได้จริง เลยเก็บไว้ที่หน้านี้อย่างเดียว")
    return _redirect(f"/admin/decisions?notice={note}")


# ---------- เฟส 2: ตอบกลับ · ขอไม่รับการติดต่อ · ใบเสนอราคา · สัญญา · LINE · ด่าน/โหมดอัตโนมัติ ----------
def _company() -> dict:
    return {"name": db.get_setting("company_name") or "", "address": db.get_setting("company_address") or "",
            "tax_id": db.get_setting("company_tax_id") or "", "signer": db.get_setting("company_signer") or "",
            "phone": db.get_setting("company_phone") or "", "email": db.get_setting("company_email") or "",
            "branch": db.get_setting("company_branch") or "สำนักงานใหญ่", "vat": db.get_setting("company_vat") == "1",
            "contract_reviewed": db.get_setting("contract_reviewed") == "1",
            "signer_title": db.get_setting("company_signer_title") or "", "signature": db.get_setting("company_signature") or "",
            "name_en": db.get_setting("company_name_en") or "", "address_en": db.get_setting("company_address_en") or ""}


def _quote_ctx(q, lead, error: str = "", pdf: bool = False, lang: str = "th") -> dict:
    report = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {"checks": []}
    ppid, ppname = _promptpay_config()
    return {"q": dict(q), "lead": dict(lead), "plan": billing.PLANS[q["package"]], "setup": quotes.setup_addon(), "terms": quotes.terms_for(q, lang), "refund_days": quotes.refund_days(q),
            "yearly": quotes.cycle_of(q) == "year", "period_total": quotes.period_total(q), "yearly_pct": quotes.yearly_discount(),
            "alt": quotes.alternative(q),
            "summary": leads.public_summary(report), "company": _company(),
            "status_label": quotes.STATUS_LABEL.get(q["status"], q["status"]), "expired": quotes.is_expired(q),
            "ppid": ppid, "ppname": ppname,
            "qr": promptpay.qr_data_uri(ppid, quotes.payable(q)) if (ppid and q["status"] == "accepted" and not pdf) else None,
            "vat": quotes.vat_pct(q), "payable": quotes.payable(q), "baht": quotes.baht,
            "stripe_ready": stripe_pay.available() and not pdf and (not quotes.is_catalog(q) or stripe_pay.catalog_ready()), "stripe_mode": stripe_pay.mode(),
            "catalog": quotes.catalog_info(q) if quotes.is_catalog(q) else None, "cat_options": _cat_options(q),
            "work_plan": _sa.public_plan(q) if quotes.is_catalog(q) else None,
            "case_card": _sa.quote_card() if (quotes.is_catalog(q) and lang == "th") else None,
            "call_summary": _call_summary(q) if (quotes.is_catalog(q) and lang == "th") else "",
            "error": error, "pdf": pdf, "base": _public_base(), "lang": lang,
            "slip_fast": _flags.enabled("line_deal"),                      # แผน LINE OA รอบ 5: สัญญาตรวจสลิปภายใน 1 ชม. ทำการ ให้ตรงกับการ์ดใน LINE
            "custom": quotes.is_custom(q), "scope": quotes.scope_lines(q), "label": quotes.label_of(q, lang)}   # ใบราคาที่เจ้าของตั้งเอง


def _call_summary(q) -> str:
    from . import agent_deals
    return agent_deals.quote_summary(q)


def _cat_options(q) -> list:
    """ใบแคตตาล็อก: ราคาอีก 2 รอบจ่ายของภาษาชุดเดิม ให้ลูกค้าเทียบและสลับเองก่อนยืนยัน"""
    if not quotes.is_catalog(q):
        return []
    from . import catalog as _cat
    try:
        return _cat.options(q["languages"], _cat.get_promo(q["promo_id"]) if q["promo_id"] else None)
    except ValueError:
        return []


def _contract_ctx(q, lead, pdf: bool = False, lang: str = "th") -> dict:
    co = _company()
    return {"q": dict(q), "lead": dict(lead), "company": co, "pdf": pdf, "base": _public_base(), "refund_days": quotes.refund_days(q), "lang": lang, "catalog": quotes.is_catalog(q),
            "sections": quotes.contract_sections(co, {"name": lead["name"], "domain": lead["domain"], "email": lead["email"]}, q, lang)}


def _render_pdf(request: Request, template: str, ctx: dict, filename: str):
    html = templates.get_template(template).render({**ctx, "request": request})
    try:
        pdf = report.to_pdf(html)
    except Exception as e:
        return Response(f"สร้าง PDF ไม่ได้ตอนนี้ ({type(e).__name__}) — เปิดหน้าเว็บแทนได้", status_code=503, media_type="text/plain; charset=utf-8")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"'})


@app.post("/audit/{token}/reply")
def audit_reply(request: Request, token: str, message: str = Form(""), website: str = Form("")):
    """ลูกค้ากด 'นัดคุย 30 นาทีกับทีมเรา' บนหน้าผลตรวจ (ต้องให้ช่องทางติดต่อ+ยินยอมก่อน) → แจ้งเจ้าของนัดโทร + ขึ้นบนสุดของรายการโทร
    (ไม่สร้าง/ส่งใบเสนอราคาเอง — เจ้าของคุยแล้วตั้งราคาและส่งเอง) · หน้าผลตรวจตอบรับในภาษาของลูกค้า"""
    lead = db.get_lead_by_token(token)
    if not lead or website.strip():
        return _redirect("/audit")
    if not lead["consent"]:
        return _redirect(f"/audit/{token}")
    try:
        pipeline.lead_replied(lead, message, via="เว็บ")
    except Exception:
        pass
    return _redirect(f"/audit/{token}?replied=1")


@app.get("/u/{token}")
def unsubscribe_page(request: Request, token: str):
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/")
    return templates.TemplateResponse(request, "unsubscribe.html", {"lead": dict(lead), "done": lead["status"] == "unsubscribed"})


@app.post("/u/{token}")
def unsubscribe_do(request: Request, token: str):
    lead = db.get_lead_by_token(token)
    if not lead:
        return _redirect("/")
    if lead["status"] != "unsubscribed":
        pipeline.unsubscribe(lead)
    return templates.TemplateResponse(request, "unsubscribe.html", {"lead": dict(db.get_lead(lead["id"])), "done": True})


@app.get("/q/{token}.pdf")
def quote_pdf(request: Request, token: str):
    q = db.get_quote_by_token(token)
    if not q:
        return _redirect("/")
    return _render_pdf(request, "quote.html", _quote_ctx(q, db.get_lead(q["lead_id"]), pdf=True, lang=_i18n.lang_of(request)), f"{q['number']}.pdf")


@app.get("/q/{token}/contract.pdf")
def contract_pdf(request: Request, token: str):
    q = db.get_quote_by_token(token)
    if not q:
        return _redirect("/")
    return _render_pdf(request, "contract.html", _contract_ctx(q, db.get_lead(q["lead_id"]), pdf=True, lang=_i18n.lang_of(request)), f"{q['number']}-contract.pdf")


@app.get("/q/{token}/contract")
def contract_page(request: Request, token: str):
    q = db.get_quote_by_token(token)
    if not q:
        return _redirect("/")
    return templates.TemplateResponse(request, "contract.html", _contract_ctx(q, db.get_lead(q["lead_id"]), lang=_i18n.lang_of(request)))


@app.get("/q/{token}")
def quote_page(request: Request, token: str, paid: int = 0):
    q = db.get_quote_by_token(token)
    if not q or (q["status"] == "draft" and not _is_admin(request)):
        return _redirect("/")
    pipeline.view_quote(q)
    if paid and q["status"] != "paid":                      # กลับจาก Stripe แต่ webhook ยังไม่มา → ถาม Stripe ตรง ๆ
        stripe_pay.sync_session(db.get_quote(q["id"]))
    q = db.get_quote(q["id"])
    ctx = _quote_ctx(q, db.get_lead(q["lead_id"]), lang=_i18n.lang_of(request))
    ctx["just_paid"] = bool(paid) and q["status"] != "paid"
    return templates.TemplateResponse(request, "quote.html", ctx)


@app.get("/q/{token}/qr.png")
def quote_qr(token: str):
    """ภาพ QR PromptPay ของใบที่ยืนยันแล้วและยังไม่จ่าย — LINE โหลดไปแสดงในการ์ดชำระเงิน · sample = ตัวอย่างในแกลเลอรี จ่ายไม่ได้"""
    import base64
    from . import deal_line
    if token == deal_line.SAMPLE_QR:
        uri = promptpay.image_uri(_public_base())
    else:
        q, ppid = db.get_quote_by_token(token), _promptpay_config()[0]
        if not q or not ppid or q["status"] not in ("accepted", "claimed"):
            return Response("not found", status_code=404)
        uri = promptpay.qr_data_uri(ppid, quotes.payable(q))
    return Response(base64.b64decode(uri.split(",", 1)[1]), media_type="image/png", headers={"Cache-Control": "private, max-age=300", "X-Robots-Tag": "noindex"})


@app.post("/q/{token}/cycle")
def quote_cycle(request: Request, token: str, cycle: str = Form(""), website: str = Form("")):
    """ลูกค้าเลือกรายปี/รายเดือนเองก่อนยืนยัน"""
    q = db.get_quote_by_token(token)
    if not q or website.strip():
        return _redirect("/")
    err = pipeline.change_cycle(q, cycle, "customer")
    if err:
        return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, db.get_lead(q["lead_id"]), error=err, lang=_i18n.lang_of(request)))
    return _redirect(f"/q/{token}")


@app.post("/q/{token}/stripe")
def quote_stripe(request: Request, token: str):
    """ลูกค้าเลือกจ่ายด้วยบัตร → สร้าง Checkout แล้วพาไป Stripe · กลับมาที่หน้านี้พร้อม ?paid=1"""
    q = db.get_quote_by_token(token)
    if not q:
        return _redirect("/")
    if q["status"] not in ("accepted", "claimed") or (quotes.is_catalog(q) and not stripe_pay.catalog_ready()):   # ใบแคตตาล็อก: live ต้องให้เจ้าของเปิดก่อน
        return _redirect(f"/q/{token}")
    lead = db.get_lead(q["lead_id"])
    try:
        url = stripe_pay.create_checkout(q, lead, _public_base(), _company().get("name") or "เจอ.AI")
    except Exception as e:
        return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, lead, error=f"เปิดหน้าชำระเงินไม่ได้: {redact(e)[:160]}", lang=_i18n.lang_of(request)))
    pipeline.record(lead["id"], "note", f"ลูกค้าเปิดหน้าชำระ Stripe ({q['number']})", "customer")
    return _redirect(url)


_stripe_failed: set[str] = set()


@app.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    """Stripe ยิง event มาที่นี่ — ตรวจลายเซ็นก่อนเสมอ
    ทำสำเร็จ (รวม event ที่เราไม่สนใจ) → 200 · ทำไม่สำเร็จ → 500 ให้ Stripe ส่งใหม่เอง (ถอยห่างขึ้นเรื่อย ๆ นานสุด ~3 วัน)
    เดิมตอบ 200 เสมอ: ฐานสะดุดชั่วครู่ตอนลูกค้าจ่าย = Stripe ถือว่าส่งถึงแล้ว ไม่ส่งซ้ำ บัญชีลูกค้าไม่ถูกเปิดจนกว่าคนจะเห็นแจ้งเตือน
    handle_event ออกแบบให้รับ event ซ้ำได้อยู่แล้ว (จ่ายแล้ว = already-paid · ใบแจ้งหนี้ซ้ำ = อัปเดตแถวเดิม)"""
    body = await request.body()
    if not stripe_pay.verify(body, request.headers.get("stripe-signature", "")):
        return Response("bad signature", status_code=400)
    try:
        evt = json.loads(body or b"{}")
    except Exception:
        return Response("bad json", status_code=400)
    try:
        res = stripe_pay.handle_event(evt)
    except Exception as e:
        res = f"error:{type(e).__name__}: {redact(e)[:120]}"
        eid = str(evt.get("id") or "")
        if eid not in _stripe_failed:                      # แจ้งทีมงานครั้งเดียวต่อ event — Stripe จะส่งซ้ำอีกหลายรอบ
            _stripe_failed.add(eid)
            if len(_stripe_failed) > 500:
                _stripe_failed.clear()
            try:
                db.notify_admins(f"⚠️ Stripe webhook {evt.get('type')} ทำไม่สำเร็จ (Stripe จะส่งใหม่เอง): {res}", "/admin/decisions", "payment")
            except Exception:
                pass                                       # ฐานล่มอยู่ = แจ้งไม่ได้ แต่ยังต้องตอบ 500 ให้ Stripe ส่งใหม่
        return JSONResponse({"ok": False, "result": res}, status_code=500)
    return JSONResponse({"ok": True, "result": res})





@app.post("/q/{token}/accept")
def quote_accept(request: Request, token: str, name: str = Form(""), agree: str = Form(""), website: str = Form(""),
                 buyer_name: str = Form(""), buyer_tax_id: str = Form(""), buyer_branch: str = Form(""), buyer_address: str = Form("")):
    q = db.get_quote_by_token(token)
    if not q or website.strip():
        return _redirect("/")
    lead = db.get_lead(q["lead_id"])
    if not agree:
        return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, lead, error="ติ๊กยอมรับเงื่อนไขและสัญญาก่อน", lang=_i18n.lang_of(request)))
    if q["status"] in ("sent", "viewed") and (buyer_name or buyer_tax_id or buyer_address):
        from . import accounting
        err = accounting.save_buyer(q["id"], buyer_name, buyer_tax_id, buyer_branch, buyer_address)
        if err:
            return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, lead, error=err, lang=_i18n.lang_of(request)))
    err = pipeline.accept_quote(q, name, _client_ip(request))
    if err:
        return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, lead, error=err, lang=_i18n.lang_of(request)))
    return _redirect(f"/q/{token}")


@app.post("/q/{token}/pay")
async def quote_pay(request: Request, token: str, slip: UploadFile = File(None), website: str = Form("")):
    q = db.get_quote_by_token(token)
    if not q or website.strip():
        return _redirect("/")
    if q["status"] not in ("accepted", "claimed"):
        return _redirect(f"/q/{token}")
    slip_path, err = await _save_slip(slip, f"q{q['id']}-")
    if err:
        return templates.TemplateResponse(request, "quote.html", _quote_ctx(q, db.get_lead(q["lead_id"]), error=err, lang=_i18n.lang_of(request)),
                                          status_code=400)
    if q["status"] == "claimed":                       # แจ้งซ้ำ = อัปเดตสลิป ไม่สร้างข้อเสนอใหม่
        db.update_quote(q["id"], slip_path=slip_path or q["slip_path"], claimed_at=db.now())
    else:
        pipeline.claim_payment(q, slip_path)
    return _redirect(f"/q/{token}")


def _lead_ctx(lead, notice: str = "") -> dict:
    rep = json.loads(lead["audit_json"]) if lead["audit_json"] else None
    pending = [dict(d) for d in db.list_decisions("proposed", 300) if d["lead_id"] == lead["id"]]
    last_draft = None                                                   # ข้อความทักล่าสุดที่ CEO ร่าง (ให้คัดลอกไปส่งเองเมื่อมีแต่ LINE)
    for d in db.list_decisions(None, 300):
        if d["lead_id"] == lead["id"] and d["kind"] == "outreach":
            try:
                pl = json.loads(d["payload_json"] or "{}")
            except Exception:
                pl = {}
            if pl.get("body"):
                last_draft = {"subject": pl.get("subject", ""), "body": pl["body"], "when": d["created_at"]}
                break
    from . import followup as _fu
    _h = _fu.history(lead["id"])
    from . import success as _cs
    from . import accounting as _ac
    _qs = db.list_quotes(lead["id"])
    _bq = next((x for x in _qs if x["status"] in ("paid", "accepted", "claimed")), None)
    _cb = leads.customer_brand(lead["domain"])
    from . import crm as _crm
    try:                                                                # stage 06: สรุปก่อนโทร (มีเมื่อลูกค้าส่งคำขอแผนผ่านฟอร์มใหม่)
        from . import plan_request as _pr, report_view as _rv, snapshot as _snap
        _brief = _pr.brief(lead, _rv.build(lead, _snap.view(lead)))
    except Exception:
        _brief = None
    try:
        from . import line_plan as _lp
        _line_bot = _lp.lead_bot(lead["id"])
    except Exception:
        _line_bot = None
    try:                                                                # stage 06A-2: นัดคุยล่าสุดของลีด
        from . import appointments as _ap
        _appt = _ap.latest_for_lead(lead["id"])
    except Exception:
        _appt, _ap = None, None
    try:                                                                # stage 11: ขั้นโอกาสขาย + คะแนนคัดกรอง (flag sales_v2)
        from . import sales as _sl
        _opp = {"opp": _sl.opportunity(lead), "qual": _sl.qualify(lead), "basis": _sl.channel_basis(lead), "pick": _sl.pick_channel(lead),
                "S": _sl} if _sl.enabled() else None
    except Exception:
        _opp = None
    try:                                                                # ใบส่งต่อจากตัวแทนขาย (flag agent_closing)
        from . import agent_handoff as _ah, agent_deals as _ad, agents as _ag
        _hq = _ah.quote_of(lead["id"]) if _ag.closing_on() else None
        _hand = {**_ah.view(_hq), "token": _hq["token"], "call": _ad.call_of(lead)} if _hq else None
    except Exception:
        _hand = None
    return {**_crm.lead_panel(lead), "handoff": _hand, "brief": _brief, "line_bot": _line_bot, "appt": _appt, "AP": _ap, "MT": __import__("app.meet", fromlist=["info"]), "sales_v2": _opp, "customer": {"id": _cb["id"], "name": _cb["name"]} if _cb else None,
            "acct_docs": [dict(x) for x in db.list_acct_docs(lead_id=lead["id"], limit=50)], "acct_title": _ac.title,
            "acct_status": _ac.STATUS_TH, "buyer_quote": dict(_bq) if _bq else None,
            "cs": _cs.status(lead) if lead["status"] == "won" else None,
            "fu": {"n": _h["n"], "next": _fu.next_step(lead), "why": _fu.eligible(lead), "replied": _h["replied"], "steps": len(_fu.STEPS)},
            "deep": deep_audit.tier1(lead), "deep_ai": deep_audit.tier2(lead), "deep_progress": deep_audit.progress(lead),
            "ai_today": deep_audit.ai_today(), "ai_daily": deep_audit.ai_daily(),
            "lead": dict(lead), "sc": leads.score_audit(rep, leads.lead_ai(lead)) if rep else None, "summary": leads.public_summary(rep) if rep else [],
            "events": [dict(e) for e in db.list_lead_events(lead["id"])], "labels": leads.EVENT_LABEL, "last_draft": last_draft,
            "channel": pipeline.send_channel(lead),
            "quotes": [dict(x) for x in db.list_quotes(lead["id"])], "qstatus": quotes.STATUS_LABEL, "pending": pending,
            "statuses": leads.STATUSES, "sources": leads.SOURCES, "kinds": execs.KINDS, "packages": quotes.PACKAGES,
            "plans": billing.PLANS, "setup_price": quotes.setup_addon()["price"], "yearly_pct": "%g" % quotes.yearly_discount(),
            "needs_setup": quotes.needs_setup(rep) if rep else False, "mandate": execs.MANDATE, "notice": notice,
            "default_cycle": quotes.default_cycle(),
            "wants_call": pipeline.wants_call_pending(lead["id"]), "custom_label": quotes.CUSTOM_LABEL,   # โหมดเอเจนซี: ลีดขอนัดคุย · ใบราคาตั้งเอง
            "is_custom": quotes.is_custom, "scope_of": quotes.scope_lines, "label_of": quotes.label_of}


@app.get("/admin/leads/{lead_id}")
def admin_lead(request: Request, lead_id: int, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    edits = [staff_audit.view(r) for r in db.list_staff_log(30, target=f"leads:{lead_id}")]   # ประวัติการแก้ไขลีดนี้โดยทีมงาน
    return templates.TemplateResponse(request, "admin_lead.html", {**_lead_ctx(lead, notice), "staff_edits": edits})


@app.post("/admin/leads/{lead_id}/line-bot", dependencies=[Depends(_csrf.require_csrf)])
def admin_lead_line_bot(request: Request, lead_id: int, action: str = Form("")):
    """stage 06A-1: พักบอทในห้องแชต LINE ของลีดนี้ (ทีมตอบเอง) หรือเปิดกลับ"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import line_plan
    if not db.get_lead(lead_id) or action not in ("pause", "resume"):
        return _redirect(f"/admin/leads/{lead_id}")
    n = line_plan.set_lead_pause(lead_id, action == "pause")
    db.add_lead_event(lead_id, "note", ("พักบอท LINE" if action == "pause" else "เปิดบอท LINE กลับ") + f" ({n} ห้องแชต)", request.session.get("email") or "admin")
    msg = (f"พักบอทแล้ว {line_plan.PAUSE_HOURS} ชม. — ตอบลูกค้าเองใน LINE OA Manager" if action == "pause" else "เปิดบอทกลับแล้ว") if n else "ลีดนี้ยังไม่มีแชต LINE ที่ผูกไว้"
    return _redirect(f"/admin/leads/{lead_id}?notice={quote(msg)}#brief")


@app.post("/admin/leads/{lead_id}/handoff", dependencies=[Depends(_csrf.require_csrf)])
def admin_lead_handoff(request: Request, lead_id: int, action: str = Form(""), note: str = Form("")):
    """ใบส่งต่อจากตัวแทนขาย: ทีมรับงาน / ส่งงานชิ้นแรกแล้ว → แจ้งตัวแทน"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import agent_handoff as AH, agents as A
    if not A.closing_on() or not db.get_lead(lead_id) or action not in ("receive", "first-work"):
        return _redirect(f"/admin/leads/{lead_id}")
    who = request.session.get("email") or "admin"
    msg = AH.receive(lead_id, who) if action == "receive" else AH.first_work(lead_id, who, note)
    return _redirect(f"/admin/leads/{lead_id}?notice={quote(msg)}#handoff")


@app.post("/admin/appointments/{appt_id}/{action}", dependencies=[Depends(_csrf.require_csrf)])
def admin_appointment_action(request: Request, appt_id: int, action: str, version: int = Form(0), reason: str = Form(""),
                             url: str = Form(""), recap: str = Form("")):
    """stage 06A-2: ทีมยืนยัน (= นัดสำเร็จ) / ยกเลิก / คุยแล้ว / ลูกค้าไม่มา · รอบ 4: ลิงก์ประชุมของนัด / สรุปหลังคุยถึงลูกค้า"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import appointments as ap, meet
    a = ap.get(appt_id)
    if not a or action not in ("confirm", "cancel", "complete", "no-show", "url", "recap"):
        return _redirect("/admin/appointments")
    who = request.session.get("email") or "admin"
    if action == "confirm":
        ok, why = ap.confirm(appt_id, who, version)
        msg = f"ยืนยันนัด {ap.label(a['slot_start'])} แล้ว — " + ("ระบบส่งข้อความยืนยันให้ลูกค้าทาง LINE เอง" if ap.auto_message(a) else "ระบบส่ง LINE ให้นัดนี้ไม่ได้ แจ้งลูกค้าเองด้วย") if ok else why
    elif action == "cancel":
        ok = ap.cancel(appt_id, who, reason)
        msg = "ยกเลิกนัดแล้ว — " + ("ระบบแจ้งลูกค้าทาง LINE เอง" if a["status"] == "confirmed" and ap.auto_message(a) else "แจ้งลูกค้าเองด้วย") if ok else "ยกเลิกไม่ได้ (นัดไม่ได้อยู่ในสถานะที่ยกเลิกได้)"
    elif action == "url":
        msg = meet.set_team_url(appt_id, url)
    elif action == "recap":
        msg = meet.send_recap("t", a, recap, who) or "พิมพ์สรุปก่อนส่ง"
    else:
        ok, why = ap.mark(appt_id, "completed" if action == "complete" else "no_show", who)
        msg = "บันทึกแล้ว" if ok else why
        if ok and action == "complete" and recap.strip():
            msg += " · " + meet.send_recap("t", ap.get(appt_id), recap, who)
    back = request.headers.get("referer") or ""
    dest = "/admin/appointments" if "/admin/appointments" in back else f"/admin/leads/{a['lead_id']}"
    return _redirect(f"{dest}?notice={quote(msg)}#appointment")


@app.post("/admin/leads/{lead_id}/opportunity", dependencies=[Depends(_csrf.require_csrf)])
def admin_lead_opportunity(request: Request, lead_id: int, action: str = Form(""), reason: str = Form(""), expected_status: str = Form("")):
    """stage 11: ตั้งรอจังหวะ / ปิดเป็นไม่ได้ดีล (ต้องมีเหตุผล) / ล้าง · compare-and-set กับสถานะที่ทีมเห็นอยู่"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import sales
    if not sales.enabled() or not db.get_lead(lead_id):
        return _redirect(f"/admin/leads/{lead_id}")
    ok, why = sales.set_opportunity(lead_id, action, reason or None, request.session.get("email") or "staff", expected_status)
    return _redirect(f"/admin/leads/{lead_id}?notice={quote('บันทึกแล้ว' if ok else why)}#opportunity")


@app.get("/admin/sales/policy")
def admin_sales_policy(request: Request, saved: int = 0):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import sales
    return templates.TemplateResponse(request, "admin_sales_policy.html", {"S": sales, "w": sales.weights(), "saved": saved, "on": sales.enabled(),
                                                                         "public_email": (db.get_setting("allow_public_email_outreach") or "0") == "1"})


@app.post("/admin/sales/policy", dependencies=[Depends(_csrf.require_csrf)])
async def admin_sales_policy_save(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    from . import sales
    form = await request.form()
    w = {}
    for k in sales.DEFAULT_WEIGHTS:
        try:
            w[k] = max(0.0, min(10.0, float(form.get(f"w_{k}") or sales.DEFAULT_WEIGHTS[k])))
        except ValueError:
            w[k] = sales.DEFAULT_WEIGHTS[k]
    db.set_setting("qual_weights", json.dumps(w))
    db.set_setting("allow_public_email_outreach", "1" if form.get("public_email") == "1" else "0")
    return _redirect("/admin/sales/policy?saved=1")


@app.post("/admin/leads/{lead_id}/note")
def admin_lead_note(request: Request, lead_id: int, note: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    if note.strip() and db.get_lead(lead_id):
        db.add_lead_event(lead_id, "note", note.strip()[:500], request.session.get("email") or "admin")
    return _redirect(f"/admin/leads/{lead_id}")


@app.post("/admin/leads/{lead_id}/unsubscribe")
def admin_lead_unsubscribe(request: Request, lead_id: int):
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if lead and lead["status"] != "unsubscribed":
        pipeline.unsubscribe(lead, request.session.get("email") or "admin")
    return _redirect(f"/admin/leads/{lead_id}?notice=บันทึกว่าลูกค้าขอไม่รับการติดต่อแล้ว")


@app.post("/admin/leads/{lead_id}/find-email")
def admin_lead_find_email(request: Request, lead_id: int):
    """หาอีเมลซ้ำ (เว็บ + ผลค้นหา) — เจอแล้ว CEO เสนอ/ส่งต่อเอง"""
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    try:
        r = prospecting.refind_contact(lead)
    except Exception as e:
        return _redirect(f"/admin/leads/{lead_id}?notice=หาไม่สำเร็จ: {type(e).__name__}")
    if r["email"]:
        note = f"พบอีเมล {r['email']} (จาก{r['source']})" + (" — CEO ดำเนินการต่อแล้ว" if r["proposed"] else "")
    else:
        note = "ยังไม่พบอีเมลธุรกิจทั้งบนเว็บและผลค้นหา — ส่งข้อความด้านล่างทาง LINE เองได้" + (f" · LINE: {r['line']}" if r["line"] else "")
    return _redirect(f"/admin/leads/{lead_id}?notice={note}")


@app.post("/admin/leads/{lead_id}/mark-contacted")
def admin_lead_mark_contacted(request: Request, lead_id: int, via: str = Form("LINE")):
    """เจ้าของส่งข้อความเองทางช่องทางที่ระบบส่งไม่ได้ (เช่น LINE ของลูกค้า) → บันทึกว่าทักแล้ว"""
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if lead and lead["status"] in ("new", "lost"):
        db.update_lead(lead_id, status="contacted", last_contacted_at=db.now())
        db.add_lead_event(lead_id, "contacted", f"ส่งเองทาง {via.strip()[:40] or 'LINE'}", request.session.get("email") or "admin")
    return _redirect(f"/admin/leads/{lead_id}?notice=บันทึกว่าทักแล้วทาง {via.strip()[:40] or 'LINE'}")


@app.post("/admin/leads/{lead_id}/quote")
def admin_lead_quote(request: Request, lead_id: int, package: str = Form("pro"), discount_pct: str = Form("0"),
                     setup: str = Form(""), send: str = Form(""), cycle: str = Form(""), price: str = Form(""),
                     year_total: str = Form(""), setup_amount: str = Form(""), scope: str = Form(""), pricing: str = Form("")):
    """แอดมินสร้างใบเสนอราคาเอง = การตัดสินใจของเจ้าของ ส่งได้ทันที (CFO ยังบอกว่าอยู่ในกรอบไหม)
    · price = ราคา/เดือนที่เจ้าของตั้งเอง (โหมดเอเจนซี ≥ 0 ไม่ผูกตาราง/เพดานส่วนลด — CFO เตือนอย่างเดียว) · year_total = ยอดทั้งปีที่ใส่เอง
    · setup_amount = ค่า AI SEO Setup · scope = ขอบเขตงานบรรทัดละข้อ · package "custom" = แบบกำหนดเอง · price ว่าง = ราคาตารางแบบเดิม"""
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    if lead["status"] == "unsubscribed":
        return _redirect(f"/admin/leads/{lead_id}?notice=ลูกค้าขอไม่รับการติดต่อ — สร้างใบเสนอราคาไม่ได้")
    try:
        disc = float(discount_pct or 0)
    except ValueError:
        disc = 0.0
    who = request.session.get("email") or "admin"
    cyc = cycle if cycle in quotes.CYCLES else quotes.default_cycle()
    if pricing == "package":                     # เลือกแพ็กเกจมาตรฐาน = ราคาตาราง ไม่สนช่องราคาตั้งเอง
        price = year_total = setup_amount = scope = ""
        package = package if package in quotes.PACKAGES else "pro"
    custom = package == "custom" or price.replace(",", "").strip() != ""
    try:
        if custom:
            num = lambda v: float(v.replace(",", "").strip()) if v and v.replace(",", "").strip() else None
            if num(price) is None:
                raise ValueError("ใส่ราคาต่อเดือน (แบบกำหนดเองต้องตั้งราคาเอง)")
            q = pipeline.create_quote(lead, quotes.CUSTOM_BASE if package == "custom" else package, created_by=who, cycle=cyc,
                                      custom=num(price), custom_setup=num(setup_amount) or 0, custom_year=num(year_total) if cyc == "year" else None,
                                      custom_label=quotes.CUSTOM_LABEL if package == "custom" else None, scope=quotes.parse_scope(scope))
        else:
            q = pipeline.create_quote(lead, package, disc, bool(setup), created_by=who, cycle=cyc)
    except ValueError as e:
        return _redirect(f"/admin/leads/{lead_id}?notice={e}")
    cfo = (execs.cfo_custom(q["net"]) if custom else
           execs.cfo_check({"price": q["price"], "discount_pct": q["discount_pct"], "cycle": quotes.cycle_of(q)}))
    note = (pipeline.send_quote(q, who) if send else f"สร้าง {q['number']} เป็นร่างแล้ว — เปิดดูแล้วกดส่งเมื่อพร้อม") + f" · CFO: {cfo['note']}"
    return _redirect(f"/admin/leads/{lead_id}?notice={note}")


@app.post("/admin/quotes/{qid}/send")
def admin_quote_send(request: Request, qid: int):
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q:
        return _redirect("/admin/leads")
    if (q["approval"] if "approval" in q.keys() else None) == "pending":     # ใบของตัวแทนที่ยังไม่ได้ใบรับรอง (ไม่มีหัวหน้าทีม) — ผู้ดูแลอนุมัติด้วยการกดส่ง
        db.update_quote(qid, approval="approved", approved_by=request.session.get("email") or "admin", approved_at=db.now())
    note = pipeline.send_quote(q, request.session.get("email") or "admin")
    for d in db.list_decisions("proposed", 300):                     # ข้อเสนอ 'ใบเสนอราคา' ของใบนี้ถือว่าอนุมัติแล้ว
        if d["kind"] == "quote" and json.loads(d["payload_json"] or "{}").get("quote_id") == qid:
            db.set_decision(d["id"], "executed", request.session.get("email") or "admin", note)
    return _redirect(f"/admin/leads/{q['lead_id']}?notice={note}")


@app.post("/admin/quotes/{qid}/confirm")
def admin_quote_confirm(request: Request, qid: int):
    """เจ้าของเช็กบัญชีแล้วยืนยันยอดเข้า → เปิดบัญชี+แบรนด์ (ข้อเสนอ 'ยืนยันยอดเข้า' ของ CFO ถือว่าอนุมัติ)"""
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q:
        return _redirect("/admin/leads")
    who = request.session.get("email") or "admin"
    if q["status"] != "paid" and not q["slip_path"] and stripe_pay.session_paid(q) is False:
        # ลูกค้าเปิดหน้าจ่าย Stripe แล้วแต่ยังไม่จ่าย — ห้ามยืนยันด้วยมือ (เคยเกิด: กดยืนยันแล้วระบบเปิดบัญชี + ส่งแผน 30 วันให้คนที่ยังไม่จ่าย)
        note = "ยืนยันไม่ได้ — Stripe ยังไม่ได้รับเงินใบนี้ (ลูกค้าเปิดหน้าจ่ายแต่ยังไม่จ่าย) ถ้าลูกค้าโอนทางอื่น ให้แนบสลิปก่อนแล้วค่อยยืนยัน"
        return _redirect(f"/admin/leads/{q['lead_id']}?notice={note}")
    try:
        note = pipeline.confirm_payment(q, who)
    except Exception as e:
        note = f"ยืนยันไม่สำเร็จ: {type(e).__name__}: {redact(e)[:120]}"
    for d in db.list_decisions("proposed", 300):
        if d["kind"] == "payment" and json.loads(d["payload_json"] or "{}").get("quote_id") == qid:
            db.set_decision(d["id"], "executed", who, note)
    return _redirect(f"/admin/leads/{q['lead_id']}?notice={note}")


@app.post("/admin/quotes/{qid}/renewal", dependencies=[Depends(_csrf.require_csrf)])
def admin_quote_renewal(request: Request, qid: int, renew: str = Form("0")):
    """ลูกค้า PromptPay ขอไม่ต่ออายุ หรือเปลี่ยนใจต่อตามเดิม"""
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q:
        return _redirect("/admin/customers")
    note = accounting.set_renewal(q, renew == "1", request.session.get("email") or "admin")
    return _redirect(f"/admin/leads/{q['lead_id']}?notice={quote(note)}#tab-quote")


@app.post("/admin/quotes/{qid}/reject", dependencies=[Depends(_csrf.require_csrf)])
def admin_quote_reject(request: Request, qid: int, reason: str = Form(""), other: str = Form("")):
    """สลิปหรือยอดไม่ผ่าน → กลับไปรอชำระ แจ้งลูกค้าพร้อมเหตุผล"""
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q:
        return _redirect("/admin/payments")
    return _redirect("/admin/payments?notice=" + quote(pipeline.reject_payment(q, other.strip() or reason, request.session.get("email") or "admin")))


@app.post("/admin/quotes/{qid}/cancel")
def admin_quote_cancel(request: Request, qid: int):
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q:
        return _redirect("/admin/leads")
    who = request.session.get("email") or "admin"
    db.update_quote(qid, status="cancelled")
    db.add_lead_event(q["lead_id"], "note", f"ยกเลิกใบเสนอราคา {q['number']}", who)
    for d in db.list_decisions("proposed", 300):
        if json.loads(d["payload_json"] or "{}").get("quote_id") == qid:
            db.set_decision(d["id"], "cancelled", who, "ยกเลิกใบเสนอราคา")
    return _redirect(f"/admin/leads/{q['lead_id']}?notice=ยกเลิก {q['number']} แล้ว")


@app.get("/admin/quotes/{qid}/slip")
def admin_quote_slip(request: Request, qid: int):
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(qid)
    if not q or not q["slip_path"]:
        return Response("not found", status_code=404)
    return _slip_response(q["slip_path"])


@app.post("/admin/decisions/auto")
def admin_decisions_auto(request: Request, kind: str = Form(""), on: str = Form("0"), override: str = Form("")):
    """สลับเรื่องหนึ่งเป็น 'ตัดสินเองในกรอบ' — โค้ดตรวจด่าน (≥ 20 เรื่อง · ≥ 95%) · override = เจ้าของปลดล็อกเองโดยไม่รอด่าน"""
    if not _is_admin(request):
        return _redirect("/login")
    if kind not in execs.KINDS or kind == "digest":
        return _redirect("/admin/decisions?notice=ไม่รู้จักเรื่องนี้")
    ok, reason = execs.set_auto(kind, on == "1", override=bool(override))
    note = (f"{execs.KINDS[kind]}: {'ตัดสินเองในกรอบตั้งแต่ตอนนี้' + (' (ปลดล็อกโดยเจ้าของ ไม่รอด่าน)' if override else '') if on == '1' else 'กลับเป็นโหมดเสนอ'}" if ok else f"สลับไม่ได้ — {reason}")
    if ok and on == "1":
        done = pipeline.run_pending_auto(kind)                 # ข้อเสนอที่ค้างอยู่ก่อนสลับ → ทำให้เลย
        if done:
            note += f" · ทำข้อเสนอที่ค้าง {done} เรื่องให้แล้ว"
    return _redirect(f"/admin/decisions?notice={note}")


@app.post("/admin/agents/pause")
def admin_agents_pause(request: Request, on: str = Form("1")):
    if not _is_admin(request):
        return _redirect("/login")
    execs.set_paused(on == "1")
    return _redirect("/admin/decisions?notice=" + ("หยุดฉุกเฉินแล้ว — ทุกเรื่องรอคุณ" if on == "1" else "เริ่มทำงานต่อแล้ว"))


@app.post("/line/webhook")
async def line_webhook(request: Request):
    """LINE ส่ง event มาที่นี่ — ตรวจลายเซ็นก่อนเสมอ (ไม่ตรง = ไม่ใช่ LINE) · Verify ของ LINE ส่ง events ว่างต้องได้ 200"""
    body = await request.body()
    if not line_oa.verify(body, request.headers.get("x-line-signature", "")):
        return Response("bad signature", status_code=403)
    try:
        data = json.loads(body or b"{}")
    except Exception:
        return Response("bad json", status_code=400)
    try:
        handled = pipeline.handle_line_webhook(data)
    except Exception as e:
        handled = [f"error:{type(e).__name__}"]
    return JSONResponse({"ok": True, "handled": handled})


@app.get("/account/password")
def account_password_page(request: Request, line: str = ""):
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    return account_page(request, db.get_tenant(tid), "ผูก LINE แล้ว ครั้งหน้ากด เข้าด้วย LINE ได้เลย" if line == "1" else "")


def account_page(request: Request, t, notice: str = "", ok: bool = True):
    from . import line_login
    return templates.TemplateResponse(request, "account_password.html", {"email": t["email"], "notice": notice, "ok": ok, "line_ready": line_login.on() and not t["is_admin"],
                                                                         "line_linked": bool(db.tenant_line_uids(t["id"]))})


@app.post("/account/password")
def account_password(request: Request, current: str = Form(""), new: str = Form(""), confirm: str = Form("")):
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    t = db.get_tenant(tid)
    if not verify_pw(current, t["password_hash"]):
        notice, ok = "รหัสผ่านปัจจุบันไม่ถูกต้อง", False
    elif len(new) < 8:
        notice, ok = "รหัสผ่านใหม่ต้องยาวอย่างน้อย 8 ตัวอักษร", False
    elif new != confirm:
        notice, ok = "รหัสผ่านใหม่สองช่องไม่ตรงกัน", False
    else:
        db.set_password(tid, hash_pw(new))
        notice, ok = "เปลี่ยนรหัสผ่านแล้ว", True
    return account_page(request, t, notice, ok)


# ---------- PWA (manifest + service worker) ----------
@app.get("/manifest.webmanifest")
def pwa_manifest():
    return JSONResponse({
        "name": "เจอ.AI — AI SEO",
        "short_name": "เจอ.AI",
        "description": "ตรวจความพร้อมของเว็บ วัดการปรากฏในผลค้นเว็บ และสร้างคอนเทนต์ AI SEO",
        "lang": "th",
        "start_url": "/app",
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#0a0a0a",
        "icons": [
            {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json")


_SW_JS = """
const CACHE = 'geo-v3';
const ASSETS = ['/static/icon-192.png', '/static/icon-512.png', '/manifest.webmanifest'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
// respondWith ต้องได้ Response เสมอ — เดิม catch แล้วคืน caches.match() ซึ่งเป็น undefined สำหรับหน้าเว็บ
// (เราแคชแค่ /static) พอเซิร์ฟเวอร์รีสตาร์ท/เน็ตสะดุด เบราว์เซอร์จึงฟ้อง "Failed to convert value to 'Response'"
// และ "network error response: the promise was rejected" ทุกครั้ง แทนที่จะเห็นหน้าออฟไลน์ธรรมดา
function offline(req) {
  if (req.mode === 'navigate') {
    return new Response('<!doctype html><html lang="th"><meta charset="utf-8"><title>เชื่อมต่อไม่ได้</title>'
      + '<p style="font-family:system-ui,sans-serif;padding:40px;line-height:1.7">เชื่อมต่อเซิร์ฟเวอร์ไม่ได้ชั่วคราว — ลองรีเฟรชอีกครั้ง</p>',
      {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8'}});
  }
  return Response.error();
}
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;                 // ไม่แตะ POST
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;       // เฉพาะ same-origin
  if (url.pathname.startsWith('/static/')) {        // static: cache-first
    e.respondWith(caches.match(req).then(c => c || fetch(req).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
      return r;
    })).catch(() => offline(req)));
    return;
  }
  e.respondWith(fetch(req).catch(() => caches.match(req).then(c => c || offline(req))));  // page: network-first
});
"""


@app.get("/sw.js")
def pwa_service_worker():
    return Response(_SW_JS, media_type="application/javascript",
                    headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


# ---------- dashboard (ต้อง login) ----------
@app.get("/app")
def dashboard(request: Request):
    if not _tid(request):
        return _redirect("/login")
    return templates.TemplateResponse(request, "dashboard.html", _dashboard_ctx(request))


def _item_label(item: str) -> str:
    if item in billing.PLANS:
        return billing.PLANS[item]["label"]
    for a in billing.ADDONS:
        if a["key"] == item:
            return a["label"]
    return item


@app.get("/notifications")
def notifications_page(request: Request):
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    items = db.list_notifications(tid)
    db.mark_all_read(tid)  # เปิดดู = อ่านแล้ว
    return templates.TemplateResponse(request, "notifications.html", {"items": items})


def _upgrade_ctx(request, notice=None):
    tid = _tid(request)
    tenant = db.get_tenant(tid)
    return {"plans": billing.PLANS, "free_open": billing.free_open(), "addons": billing.ADDONS, "current": billing.plan_key(tenant),
            "usage": billing.usage(tid), "requested": tenant["requested_plan"], "notice": notice,
            "is_admin": bool(tenant and tenant["is_admin"]),
            "stripe_portal": bool(tenant and tenant["stripe_customer_id"] and stripe_pay.available()),
            "stripe_invoices": [dict(r) for r in db.list_stripe_invoices(tid)],
            "acct_docs": [dict(r) for r in db.list_acct_docs(tenant_id=tid, limit=50) if r["status"] != "void"]}


@app.get("/account/billing")
def account_billing(request: Request):
    """ลูกค้าที่จ่ายผ่าน Stripe → Customer Portal (เปลี่ยนบัตร ดูใบแจ้งหนี้ ยกเลิก) · ต้องเปิด portal ใน Stripe Dashboard ครั้งเดียว"""
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    t = db.get_tenant(tid)
    if not (t and t["stripe_customer_id"] and stripe_pay.available()):
        return _redirect("/upgrade")
    try:
        return _redirect(stripe_pay.portal_url(t["stripe_customer_id"], f"{_public_base()}/upgrade"))
    except Exception as e:
        return templates.TemplateResponse(request, "upgrade.html", _upgrade_ctx(request, notice=f"เปิดหน้าจัดการการสมัครไม่ได้: {redact(e)[:160]}"))


@app.get("/upgrade")
def upgrade_page(request: Request):
    if not _tid(request):
        return _redirect("/login")
    return templates.TemplateResponse(request, "upgrade.html", _upgrade_ctx(request))


def _pay_item(item: str):
    """คืน dict {label, price, period, sub, is_plan} สำหรับ plan หรือ add-on — None ถ้าไม่พบ"""
    if item in billing.PLANS and item != "free" and not billing.PLANS[item].get("hidden"):
        p = billing.PLANS[item]
        return {"label": "แผน " + p["label"], "price": p["price"], "period": p["period"],
                "sub": p["tagline"], "is_plan": True}
    for a in billing.ADDONS:
        if a["key"] == item:
            return {"label": a["label"], "price": a["price"], "period": a["period"],
                    "sub": a["desc"], "is_plan": False}
    return None


def _promptpay_config():
    """บัญชีรับเงิน: ใช้ค่าจาก DB (ตั้งผ่านหน้า admin) ก่อน ถ้าไม่มี fallback ไป .env"""
    ppid = (db.get_setting("promptpay_id") or os.getenv("PROMPTPAY_ID", "")).strip()
    ppname = db.get_setting("promptpay_name") or os.getenv("PROMPTPAY_NAME", "เจอ.AI")
    return ppid, ppname


@app.get("/upgrade/pay/{item}")
def pay_page(request: Request, item: str):
    if not _tid(request):
        return _redirect("/login")
    if _managed(request) and item != billing.plan_key(db.get_tenant(_tid(request))):
        return _redirect("/upgrade?managed=1")   # ทีมงานปรับแพ็กเกจให้ — จ่ายเองได้เฉพาะค่าแผนปัจจุบัน
    it = _pay_item(item)
    if not it:
        return _redirect("/upgrade")
    ppid, ppname = _promptpay_config()
    return templates.TemplateResponse(request, "pay.html", {
        "item": item, "p": it, "ppid": ppid, "ppname": ppname,
        "qr": promptpay.qr_data_uri(ppid, it["price"]) if ppid else None,
        "notice": None,
    })


@app.post("/upgrade/pay/{item}")
async def pay_submit(request: Request, item: str, slip: UploadFile = File(None)):
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    if _managed(request) and item != billing.plan_key(db.get_tenant(_tid(request))):
        return _redirect("/upgrade?managed=1")   # ทีมงานปรับแพ็กเกจให้ — จ่ายเองได้เฉพาะค่าแผนปัจจุบัน
    it = _pay_item(item)
    if not it:
        return _redirect("/upgrade")
    slip_path, err = await _save_slip(slip, "")
    if err:
        ppid, ppname = _promptpay_config()
        return templates.TemplateResponse(request, "pay.html", {
            "item": item, "p": it, "ppid": ppid, "ppname": ppname,
            "qr": promptpay.qr_data_uri(ppid, it["price"]) if ppid else None, "notice": err}, status_code=400)
    db.create_payment(tid, item, it["price"], slip_path)
    if it["is_plan"]:
        db.set_requested_plan(tid, item)
    tn = db.get_tenant(tid)
    db.notify_admins(f"💳 {tn['email']} แจ้งชำระเงิน {it['label']} ฿{it['price']:,}", "/admin/payments", "payment")
    msg = ("ได้รับแจ้งชำระเงินแล้ว ✓ ทีมงานจะตรวจสอบสลิปและเปิดใช้แผนให้"
           if it["is_plan"] else
           "ได้รับแจ้งชำระเงินแพ็กเกจเสริมแล้ว ✓ ทีมงานจะตรวจสอบและดำเนินการให้")
    _ppid, _ppname = _promptpay_config()
    return templates.TemplateResponse(request, "pay.html", {
        "item": item, "p": it, "ppid": _ppid, "ppname": _ppname, "qr": None, "notice": msg,
    })


@app.post("/upgrade")
def upgrade_request(request: Request, plan: str = Form(...)):
    if blk := _managed_block(request, "/upgrade"):
        return blk
    if not _tid(request):
        return _redirect("/login")
    notice = None
    if plan in billing.PLANS:
        tid = _tid(request)
        db.set_requested_plan(tid, plan)
        tn = db.get_tenant(tid)
        db.notify_admins(f"⭐ {tn['email']} ขอแผน {billing.PLANS[plan]['label']}", "/admin/accounts", "request")
        notice = f"ส่งคำขอแผน {billing.PLANS[plan]['label']} แล้ว — ทีมงานจะติดต่อกลับ"
    return templates.TemplateResponse(request, "upgrade.html", _upgrade_ctx(request, notice=notice))


@app.post("/api/classify-market")
async def api_classify_market(request: Request):
    if not _tid(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    if _managed(request):
        return JSONResponse({"error": "managed"}, status_code=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    url = (body.get("url") or "").strip()
    name = (body.get("name") or "").strip()
    if not url:
        return JSONResponse({"error": "กรอกโดเมนเว็บไซต์ก่อน แล้วกดอีกครั้ง"}, status_code=400)
    try:
        market = ai_client.classify_market(url, name)
    except Exception:
        return JSONResponse({"error": "วิเคราะห์ไม่สำเร็จ ลองใหม่ หรือกรอกเอง"}, status_code=502)
    if not market:
        return JSONResponse({"error": "อ่านเว็บไซต์ไม่ได้ — กรอกเองได้เลย"}, status_code=200)
    return JSONResponse({"market": market})


@app.post("/brands")
def create_brand(request: Request, name: str = Form(...), domain: str = Form(...), market: str = Form("")):
    if blk := _managed_block(request, "/app"):
        return blk
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    ok, msg = billing.check(db.get_tenant(tid), "brands")
    if not ok:
        return templates.TemplateResponse(request, "dashboard.html", _dashboard_ctx(request, error=msg))
    if netguard.literal_blocked(site_health.host_of(domain)):      # เราจะไปดึงเว็บนี้เป็นประจำ — ต้องเป็นโดเมนสาธารณะ (กัน SSRF)
        return templates.TemplateResponse(request, "dashboard.html", _dashboard_ctx(request, error="กรอกโดเมนเว็บไซต์ให้ถูกต้อง เช่น example.co.th"))
    bid = db.create_brand(tid, name, domain, market)
    return _redirect(f"/brands/{bid}")


@app.post("/seed-demo")
def seed_demo(request: Request, industry: str = Form("property")):
    if blk := _managed_block(request, "/app"):
        return blk
    tid = _tid(request)
    if not tid:
        return _redirect("/login")
    demos = {
        "property": {
            "name": "ธุรกิจอสังหาริมทรัพย์ (ตัวอย่าง)",
            "domain": "example-property.com",
            "market": "โกดัง/โรงงานให้เช่า กทม.+ปริมณฑล",
            "questions": [
                ("โกดังให้เช่า ราคาถูก สมุทรปราการ", "th"),
                ("โรงงานให้เช่า บางนา ลาดกระบัง", "th"),
                ("นายหน้าโกดัง โรงงาน ให้เช่า", "th"),
                ("warehouse for rent Bangkok Thailand", "en"),
            ],
        },
        "restaurant": {
            "name": "ร้านอาหาร (ตัวอย่าง)",
            "domain": "example-restaurant.com",
            "market": "ร้านอาหารไทย กรุงเทพ",
            "questions": [
                ("ร้านอาหารไทยอร่อย ใกล้ฉัน", "th"),
                ("ร้านอาหาร แนะนำ สีลม", "th"),
                ("Thai restaurant Bangkok", "en"),
            ],
        },
        "service": {
            "name": "ธุรกิจบริการ (ตัวอย่าง)",
            "domain": "example-service.com",
            "market": "บริการทำความสะอาด กรุงเทพ",
            "questions": [
                ("บริษัททำความสะอาด ราคาถูก", "th"),
                ("จ้างแม่บ้าน รายวัน กรุงเทพ", "th"),
                ("cleaning service Bangkok", "en"),
            ],
        },
    }
    d = demos.get(industry, demos["property"])
    bid = db.create_brand(tid, d["name"], d["domain"], d["market"])
    for q, lang in d["questions"]:
        db.add_question(bid, q, lang)
    return _redirect(f"/brands/{bid}")


@app.get("/brands/{brand_id}")
def brand_detail(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    runs = [r for r in db.list_runs(brand_id) if r["status"] == "done"]   # รอบที่ค้นไม่สำเร็จทั้งหมดไม่ใช่ผลล่าสุด
    last_run = runs[0] if runs else None
    content_count = len(db.list_content(brand_id))
    q_count = len(db.list_questions(brand_id))
    base_url = str(request.base_url).rstrip("/")
    embed_key = brand["embed_key"] or ""
    return templates.TemplateResponse(request, "brand.html",
        {"brand": brand, "last_run": last_run, "content_count": content_count,
         "q_count": q_count, "error": None,
         "last_rank": db.last_rank_check(brand_id),
         "health": db.last_health_check(brand_id),
         "ai": db.last_ai_visibility(brand_id),
         "gsc": db.last_gsc(brand_id),
         "speed": db.last_pagespeed(brand_id),
         "aiserp": db.last_ai_serp(brand_id),
         "autopilot_last": db.last_autopilot_run(brand_id),
         "gaps": db.get_content_gaps(brand_id),
         "wp": db.get_wp_connection(brand_id),
         "embed_js_url": f"{base_url}/e/{embed_key}.js",
         "embed_head_url": f"{base_url}/e/{embed_key}/head.html",
         "embed_head_html": _head_html(brand),
         "embed_llms_url": f"{base_url}/e/{embed_key}/llms.txt",
         "embed_robots_url": f"{base_url}/e/{embed_key}/robots.txt",
         "embed_sitemap_url": f"{base_url}/e/{embed_key}/sitemap.xml",
         "embed_articles_url": f"{base_url}/e/{embed_key}/a/",
         "embed_content_json_url": f"{base_url}/e/{embed_key}/content.json",
         "embed_host": request.url.hostname or "geo.appreview.cloud",
         **_hosting_snippets(f"{base_url}/e/{embed_key}")})


def _hosting_snippets(ev: str) -> dict:
    """สร้าง config สำหรับ hosting ที่ไม่มี nginx (Vercel/Netlify/Next.js) — ev = {base}/e/{key}"""
    SITEMAP_PATH = geo_content.SITEMAP_PATH
    vercel = (
        '{\n'
        '  "rewrites": [\n'
        f'    {{ "source": "/geo",        "destination": "{ev}/a/" }},\n'
        f'    {{ "source": "/geo/:path*", "destination": "{ev}/a/:path*" }},\n'
        f'    {{ "source": "/llms.txt",   "destination": "{ev}/llms.txt" }},\n'
        f'    {{ "source": "{SITEMAP_PATH}", "destination": "{ev}/sitemap.xml" }}\n'
        '  ]\n'
        '}'
    )
    netlify = (
        f"/geo/*     {ev}/a/:splat     200\n"
        f"/llms.txt  {ev}/llms.txt      200\n"
        f"{SITEMAP_PATH}  {ev}/sitemap.xml  200"
    )
    nextjs = (
        "// next.config.js\n"
        "module.exports = {\n"
        "  async rewrites() {\n"
        "    return [\n"
        f"      {{ source: '/geo/:path*', destination: '{ev}/a/:path*' }},\n"
        f"      {{ source: '/llms.txt',   destination: '{ev}/llms.txt' }},\n"
        f"      {{ source: '{SITEMAP_PATH}', destination: '{ev}/sitemap.xml' }},\n"
        "    ]\n"
        "  },\n"
        "}"
    )
    return {"embed_vercel_json": vercel, "embed_netlify": netlify, "embed_next_config": nextjs}


@app.get("/brands/{brand_id}/questions")
def brand_questions(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "brand_questions.html",
        {"brand": brand, "questions": db.list_questions(brand_id), "error": None})


@app.get("/brands/{brand_id}/monitor")
def brand_monitor(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "brand_monitor.html",
        {"brand": brand, "runs": db.list_runs(brand_id), "schedule_choices": SCHEDULE_CHOICES})


# ค่าความถี่ auto-run ที่อนุญาต (วัน) — 0 = ปิด
SCHEDULE_CHOICES = [(0, "ปิด (รันเอง)"), (1, "ทุกวัน"), (3, "ทุก 3 วัน"),
                    (7, "ทุกสัปดาห์"), (14, "ทุก 2 สัปดาห์"), (30, "ทุกเดือน")]

# จำนวนร่างคอนเทนต์ auto ต่อสัปดาห์ — 0 = ปิด
AUTO_CONTENT_CHOICES = [(0, "ปิด (เขียนเอง)"), (2, "2 ชิ้น/สัปดาห์"), (3, "3 ชิ้น/สัปดาห์")]

# โหมดเผยแพร่ร่าง auto — -1 = ร่างเท่านั้น, 0 = ทันที, N = หลัง N วัน
AUTO_PUBLISH_CHOICES = [(-1, "ร่างเท่านั้น (review เอง)"), (3, "auto หลัง 3 วัน"),
                        (1, "auto หลัง 1 วัน"), (7, "auto หลัง 7 วัน"), (0, "เผยแพร่ทันที")]


@app.post("/brands/{brand_id}/auto-content")
def set_auto_content(request: Request, brand_id: int, weekly: int = Form(0)):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    allowed = {n for n, _ in AUTO_CONTENT_CHOICES}
    db.set_auto_content(brand_id, weekly if weekly in allowed else 0)
    return _redirect(f"/brands/{brand_id}/content")


@app.post("/brands/{brand_id}/auto-publish")
def set_auto_publish(request: Request, brand_id: int, days: int = Form(-1)):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    allowed = {n for n, _ in AUTO_PUBLISH_CHOICES}
    db.set_auto_publish(brand_id, days if days in allowed else -1)
    return _redirect(f"/brands/{brand_id}/content")


@app.post("/brands/{brand_id}/auto-image")
def set_auto_image(request: Request, brand_id: int, on: int = Form(0)):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if on and not billing.feature(db.get_tenant(brand["tenant_id"]), "images"):
        return _redirect("/upgrade")  # แผนนี้ใช้รูปอัตโนมัติไม่ได้ → ชวนอัปเกรด
    db.set_auto_image(brand_id, on)
    return _redirect(f"/brands/{brand_id}/content")


@app.post("/brands/{brand_id}/schema-type")
def save_schema_type(request: Request, brand_id: int, schema_type: str = Form("")):
    """เลือก schema.org @type ขององค์กร — ว่าง = ให้ระบบเดาจากชื่อ/ตลาด"""
    if blk := _managed_block(request, f"/brands/{brand_id}/assets"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    t = (schema_type or "").strip()
    db.set_schema_type(brand_id, t if t in geo_content.SCHEMA_TYPE_VALUES else None)
    return _redirect(f"/brands/{brand_id}/assets?saved=1")


@app.post("/brands/{brand_id}/facts")
def save_brand_facts(request: Request, brand_id: int, facts: str = Form(""), refresh_site: str = Form("")):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    db.set_brand_facts(brand_id, facts.strip()[:4000])
    if refresh_site:   # ดึงเนื้อหาเว็บจริงใหม่ (grounding)
        try:
            txt = ai_client.site_context(geo_content._site_url(brand))
            db.set_brand_site_context(brand_id, txt or "")
        except Exception:
            pass
    return _redirect(f"/brands/{brand_id}/content?saved=1")


def _valid_hm(t: str) -> str:
    """ตรวจ 'HH:MM' → คืนแบบ zero-pad, ถ้าผิดคืน '08:00'"""
    try:
        hh, mm = (t or "").strip().split(":")
        hh, mm = int(hh), int(mm)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}:{mm:02d}"
    except Exception:
        pass
    return "08:00"


@app.post("/brands/{brand_id}/schedule")
def set_schedule(request: Request, brand_id: int, auto_run_days: int = Form(...), auto_run_time: str = Form("08:00")):
    if blk := _managed_block(request, f"/brands/{brand_id}/monitor"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    allowed = {d for d, _ in SCHEDULE_CHOICES}
    days = auto_run_days if auto_run_days in allowed else 7
    db.set_auto_schedule(brand_id, days, _valid_hm(auto_run_time))
    return _redirect(f"/brands/{brand_id}/monitor")


@app.get("/brands/{brand_id}/content")
def brand_content_list(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    import datetime as _dt
    questions = db.list_questions(brand_id)
    ok, limit_msg = billing.check(db.get_tenant(brand["tenant_id"]), "content")
    content = db.list_content(brand_id)
    # countdown: ร่าง auto เหลืออีกกี่วันจะเผยแพร่เอง
    pub_days = brand["auto_publish_days"]
    publish_eta = {}
    if pub_days is not None and pub_days >= 0:
        now = _dt.datetime.now()
        for ci in content:
            if ci["status"] == "draft" and ci["source"] == "auto" and ci["created_at"]:
                try:
                    left = pub_days - (now - _dt.datetime.fromisoformat(ci["created_at"])).total_seconds() / 86400
                    publish_eta[ci["id"]] = max(0.0, left)
                except Exception:
                    pass
    # คะแนน AEO ต่อชิ้น + สรุปรวม
    aeo_scores = {ci["id"]: geo_content.aeo_report_item(ci) for ci in content}
    aeo_summary = None
    if aeo_scores:
        vals = list(aeo_scores.values())
        aeo_summary = {
            "avg": round(sum(r["score"] for r in vals) / len(vals), 1),
            "max": vals[0]["max"],
            "full": sum(1 for r in vals if r["score"] == r["max"]),
            "low": sum(1 for r in vals if r["score"] < r["max"]),
        }
    # สถานะจริงของ auto สร้างร่าง — สัปดาห์นี้กี่ชิ้น, คิวถัดไปคืออะไร, ติดอะไร (กติกาเดียวกับตัวที่รันจริง)
    auto_status = None
    wk = brand["auto_content_weekly"] or 0
    if wk > 0:
        now = _dt.datetime.now()
        gaps = db.get_content_gaps(brand_id)
        n_week = db.count_content_since(brand_id, (now - _dt.timedelta(days=7)).isoformat(timespec="seconds"))
        run_days = brand["auto_run_days"] if brand["auto_run_days"] is not None else int(os.getenv("GEO_RUN_INTERVAL_DAYS", "7"))
        # last_run_at ไม่ใช่คอลัมน์ของ brands (list_all_brands คำนวณให้) — ใช้รอบล่าสุดจาก gaps แทน
        nxt = auto_content.next_monitor_at(gaps["last_run_at"], run_days, brand["auto_run_time"], now)
        last_item = max((ci["created_at"] for ci in content if ci["source"] in ("auto", "autopilot") and ci["created_at"]), default=None)
        auto_status = auto_content.status(wk, n_week, brand["last_auto_content_at"], gaps, ok, now, next_run_at=nxt, last_item_at=last_item)
    return templates.TemplateResponse(request, "brand_content.html",
        {"brand": brand, "questions": questions, "content": content,
         "can_generate": ok, "limit_msg": limit_msg if not ok else None,
         "publish_eta": publish_eta, "aeo_scores": aeo_scores, "aeo_summary": aeo_summary,
         "can_images": billing.feature(db.get_tenant(brand["tenant_id"]), "images"),
         "auto_status": auto_status, "auto_topup": (auto_content.TOPUP_N, auto_content.TOPUP_MAX_Q),
         "image_cap": image_finder.describe(image_finder.capabilities()) if brand["auto_image"] else None,
         "auto_content_choices": AUTO_CONTENT_CHOICES, "auto_publish_choices": AUTO_PUBLISH_CHOICES})


@app.get("/brands/{brand_id}/wp")
def brand_wp(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "brand_wp.html",
        {"brand": brand, "wp": db.get_wp_connection(brand_id), "notice": None})


@app.post("/brands/{brand_id}/delete")
def delete_brand(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    db.delete_brand(brand_id)
    return _redirect("/app")


@app.post("/brands/{brand_id}/questions")
def add_question(request: Request, brand_id: int, question: str = Form(...), lang: str = Form("th")):
    if blk := _managed_block(request, f"/brands/{brand_id}/questions"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    if question.strip():
        db.add_question(brand_id, question, lang)
    return _redirect(f"/brands/{brand_id}/questions")


@app.post("/brands/{brand_id}/questions/generate")
def generate_questions(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/questions"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    try:
        existing = [qq["question"] for qq in db.list_questions(brand_id)]
        items = ai_client.generate_questions(
            brand["name"], brand["domain"], brand["market"] or "", existing=existing
        )
        picked = auto_content.pick_new(items, existing, len(items))  # ตัดที่ซ้ำของเดิม/ซ้ำกันเอง
        for item in picked:
            db.add_question(brand_id, item["question"], item["lang"])
        added = len(picked)
    except Exception as e:
        added = 0
    return _redirect(f"/brands/{brand_id}/questions")


@app.post("/questions/{qid}/delete")
def del_question(request: Request, qid: int, brand_id: int = Form(...)):
    if blk := _managed_block(request, f"/brands/{brand_id}/questions"):
        return blk
    if _brand_for(request, brand_id):
        db.delete_question(qid)
    return _redirect(f"/brands/{brand_id}/questions")


# sync def -> Starlette runs it in a threadpool (ddgs is blocking)
@app.post("/brands/{brand_id}/run")
def run_brand(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    ok, msg = billing.check(db.get_tenant(brand["tenant_id"]), "runs")
    if not ok:
        return _redirect(f"/brands/{brand_id}")
    summary = geo_worker.run_for_brand(brand_id)
    return _redirect(f"/runs/{summary['run_id']}")


@app.get("/runs/{run_id}")
def run_report(request: Request, run_id: int):
    if not _tid(request):
        return _redirect("/login")
    run = db.get_run(run_id)
    if not run:
        return _redirect("/app")
    brand = _brand_for(request, run["brand_id"])
    if not brand:
        return _redirect("/app")
    results = db.get_results(run_id)
    # aggregate competitors from stored top_domains
    bd = (brand["domain"] or "").lower()
    if bd.startswith("www."):
        bd = bd[4:]
    comp: dict[str, int] = {}
    parsed = []
    for r in results:
        doms = json.loads(r["top_domains"] or "[]")
        for d in doms:
            if d and bd not in d and d not in bd:
                comp[d] = comp.get(d, 0) + 1
        parsed.append({"row": r, "domains": doms})
    top_comp = sorted(comp.items(), key=lambda kv: -kv[1])[:8]
    return templates.TemplateResponse(
        request,
        "run.html",
        {"run": run, "brand": brand, "results": parsed, "top_comp": top_comp},
    )


@app.get("/brands/{brand_id}/progress")
def brand_progress(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    runs = [r for r in db.list_runs(brand_id) if r["status"] == "done"]  # ใหม่→เก่า · ไม่เอารอบที่ค้นไม่สำเร็จทั้งหมด

    def _pct(r):
        if r["share_of_voice"] is not None:
            return round(r["share_of_voice"] * 100)
        t = r["questions_total"] or 0
        return round((r["brand_hits"] or 0) / t * 100) if t else 0

    # กราฟแท่ง: เก่า→ใหม่, เอา 12 รันล่าสุด
    BW, GAP, left, base, maxh = 38, 16, 44, 150, 110
    bars = []
    for i, r in enumerate(list(reversed(runs))[-12:]):
        h = round(_pct(r) / 100 * maxh)
        bars.append({"x": left + i * (BW + GAP), "y": base - h, "h": h,
                     "pct": _pct(r), "date": (r["started_at"] or "")[:10]})
    chart_w = max(320, left + len(bars) * (BW + GAP) + 10)

    delta, compare = None, []
    if runs:
        baseline, latest = runs[-1], runs[0]
        base_res = {x["question"]: x for x in db.get_results(baseline["id"]) if not x["error"]}
        late_res = {x["question"]: x for x in db.get_results(latest["id"]) if not x["error"]}
        for q in db.list_questions(brand_id):
            qt = q["question"]
            bp = bool(base_res[qt]["brand_present"]) if qt in base_res else False
            lp = bool(late_res[qt]["brand_present"]) if qt in late_res else False
            change = "up" if (lp and not bp) else ("down" if (bp and not lp) else "same")
            compare.append({"q": qt, "base": bp, "late": lp, "change": change})
        delta = {
            "base_pct": _pct(baseline), "late_pct": _pct(latest), "diff": _pct(latest) - _pct(baseline),
            "base_label": f'{baseline["brand_hits"]}/{baseline["questions_total"]}',
            "late_label": f'{latest["brand_hits"]}/{latest["questions_total"]}',
            "same_run": baseline["id"] == latest["id"],
        }
    return templates.TemplateResponse(
        request, "progress.html",
        {"brand": brand, "bars": bars, "chart_w": chart_w, "base_y": base, "delta": delta, "compare": compare},
    )


# ---------- ตรวจสุขภาพเว็บ ----------
_checking_brands: set = set()


def _wp_probe(conn) -> dict:
    """ยิงถาม WordPress ของแบรนด์ว่ายังรับงานได้ไหม ด้วยข้อมูลล็อกอินที่เก็บไว้ — ทำที่นี่
    เพราะ site_health ไม่แตะ DB/ความลับ แล้วส่งผลให้ judge_wp ตัดสิน (ไม่เก็บ/ไม่พิมพ์คีย์)"""
    try:
        if conn["mode"] == "connector" and conn["api_key"]:
            r = wp_client.connector_ping(conn["site_url"], wp_client.decrypt(conn["api_key"]))
        else:
            r = wp_client.test_connection(conn["site_url"], conn["auth_user"],
                                          wp_client.decrypt(conn["auth_secret"]))
    except Exception as e:
        r = {"ok": False, "msg": f"ตรวจไม่ได้: {e}"}
    return {"mode": conn["mode"], "ok": bool(r.get("ok")), "msg": r.get("msg", "")}


def run_health_check(brand_id: int, notify_tenant: int | None = None) -> dict:
    """ตรวจเว็บ 1 แบรนด์ + เก็บผล — ใช้ได้ทั้งจาก route, cron และ worker เบื้องหลัง"""
    brand = db.get_brand(brand_id)
    published = [c for c in db.list_content(brand_id) if c["status"] == "published"]
    conn = db.get_wp_connection(brand_id)
    snap = db.last_gsc(brand_id)       # index จริงจาก Search Console ถ้าเคยซิงค์และเชื่อมได้ — แทนการเดาผ่าน Serper
    res = site_health.run_checks(
        geo_content._site_url(brand),
        last_published=db.last_published_at(brand_id),
        n_published=len(published),
        wp=_wp_probe(conn) if conn else None,
        gsc=gsc.health_summary(json.loads(snap["report"])) if snap and snap["report"] else None,
    )
    db.add_health_check(brand_id, res)
    if notify_tenant and not res["ok"]:
        bad = [c["label"] for c in res["checks"] if c["status"] == "fail"][:3]
        db.add_notification(
            notify_tenant,
            f"🩺 {brand['name']}: ตรวจเจอ {res['n_fail']} ปัญหา — " + ", ".join(bad),
            f"/brands/{brand_id}/health", "warn")
    return res


def _health_worker(brand_id: int, tenant_id: int):
    try:
        run_health_check(brand_id, notify_tenant=tenant_id)
    except Exception:
        pass
    finally:
        _checking_brands.discard(brand_id)


def run_ai_visibility(brand_id: int) -> dict:
    """ถาม AI ผู้ช่วยจริงว่าแบรนด์ถูกเอ่ยถึงไหม + เก็บผล

    ยังไม่แจ้งเตือนโดยตั้งใจ — ตอนนี้แทบทุกแบรนด์ยังไม่ถูกเอ่ยถึงเลย ถ้าแจ้งทุกรอบ
    จะกลายเป็นเสียงรบกวนที่ทุกคนเลิกอ่าน เหมือนที่กันไว้ในเช็ค uptime
    ค่อยเพิ่มเมื่อมีฐานให้เทียบว่า "ตกลงจากเดิม" ได้
    """
    brand = db.get_brand(brand_id)
    qs = ai_visibility.pick_questions(db.list_questions(brand_id), [r["report"] for r in db.list_ai_visibility(brand_id, 12)],
                                      db.published_question_ids(brand_id))
    res = ai_visibility.check_brand(brand, qs)
    db.add_ai_visibility(brand_id, res)
    try:
        _alert_ai_engines(brand, res)
    except Exception as e:                    # แจ้งเตือนพลาดต้องไม่ทำให้ผลวัดที่จ่ายเงินไปแล้วล้มตาม
        print("ai engine alert:", type(e).__name__)
    return res


def _alert_ai_engines(brand, res: dict) -> None:
    """AI เจ้าใดล้มทุกข้อทั้งรอบ = คีย์/เครดิต/รุ่นโมเดลมีปัญหา ไม่ใช่เรื่องของแบรนด์ → แจ้งแอดมิน
    คีย์ใช้ร่วมกันทุกแบรนด์ จึงเตือนครั้งเดียวต่อเจ้า และเตือนซ้ำถ้ารอบสัปดาห์ถัดไปยังล้ม · ตอบได้เมื่อไรล้างสถานะ
    (พบ ธ.ค. 2026: ChatGPT ล้ม 3 สัปดาห์ติดโดยไม่มีใครรู้)"""
    errs = ai_visibility.engine_errors(res.get("rows"))
    for spec in ai_visibility.ENGINES.values():
        label, key = spec["label"], f"ai_down:{spec['label']}"
        d, prev = errs.get(label), db.get_setting(key)
        if d and d["all"]:
            if prev and _days_since(prev) < 6:            # รอบสัปดาห์ห่างกัน 7 วันลบไม่กี่วินาที — ใช้ 7 จะเตือนเว้นสัปดาห์
                continue
            db.notify_admins(f"🔴 ถาม {label} ไม่สำเร็จทุกข้อ ({d['n']} ข้อ) — {d['reason'][:200]}", f"/brands/{brand['id']}/ai", "warn")
            db.set_setting(key, db.now())
        elif prev and any(r.get("status") not in (ai_visibility.SKIP, ai_visibility.ERROR) and r.get("engine") in ai_visibility.ENGINES
                          and ai_visibility.ENGINES[r["engine"]]["label"] == label for r in res.get("rows") or []):
            db.set_setting(key, "")


UPTIME_REMIND_DAYS = 7    # ล่มค้างนานเท่านี้ เตือนซ้ำหนึ่งครั้ง กันเรื่องหล่นหาย


def _uptime_state(brand_id: int) -> dict:
    try:
        return json.loads(db.get_setting(f"uptime:{brand_id}") or "{}")
    except Exception:
        return {}


def _days_since(iso) -> int:
    import datetime as _dt
    try:
        return (_dt.datetime.now() - _dt.datetime.fromisoformat(iso)).days
    except Exception:
        return 0


def _notify_outage(tenant_id, message: str, link: str, type_: str) -> None:
    """เว็บเข้าไม่ได้ทั้งเว็บเป็นเรื่องด่วน — แจ้งทั้งเจ้าของแบรนด์และแอดมิน
    (ถ้าเจ้าของเป็นแอดมินอยู่แล้วไม่ต้องส่งซ้ำ)"""
    owner = db.get_tenant(tenant_id) if tenant_id else None
    if tenant_id:
        db.add_notification(tenant_id, message, link, type_)
    if not (owner and owner["is_admin"]):
        db.notify_admins(message, link, type_)


def run_uptime_check(brand_id: int, notify_tenant: int | None = None) -> dict:
    """เช็คเร็ว ๆ ว่าเว็บยังเปิดได้ไหม — แจ้งเตือนเฉพาะตอนสถานะ "เปลี่ยน" ไม่ใช่ทุกวัน
    ไม่งั้นเว็บที่ล่มยาวจะยิงแจ้งเตือนซ้ำทุกวันจนคนเลิกอ่าน แล้วของจริงก็หลุด"""
    brand = db.get_brand(brand_id)
    res = site_health.probe_uptime(geo_content._site_url(brand))
    prev = _uptime_state(brand_id)
    was_up = prev.get("up", True)   # ครั้งแรกถือว่าเคยปกติ ถ้าล่มอยู่แล้วจะได้แจ้งทันที
    now = db.now()
    link = f"/brands/{brand_id}/health"

    changed = res["up"] != was_up
    since = now if changed else (prev.get("since") or now)
    state = {"up": res["up"], "since": since, "alerted_at": prev.get("alerted_at"),
             "reason": res["reason"], "code": res["code"], "checked_at": now}

    if res["up"]:
        if changed:
            d = _days_since(prev.get("since") or now)
            _notify_outage(notify_tenant,
                           f"🟢 {brand['name']}: เว็บกลับมาเข้าได้แล้ว"
                           + (f" — ล่มไป {d} วัน" if d else ""), link, "info")
    elif changed:
        _notify_outage(notify_tenant,
                       f"🔴 {brand['name']}: เข้าเว็บไม่ได้ — {res['reason']}", link, "warn")
        state["alerted_at"] = now
    elif _days_since(prev.get("alerted_at") or since) >= UPTIME_REMIND_DAYS:
        _notify_outage(notify_tenant,
                       f"🔴 {brand['name']}: ยังเข้าเว็บไม่ได้ ({_days_since(since)} วันแล้ว)"
                       f" — {res['reason']}", link, "warn")
        state["alerted_at"] = now

    db.set_setting(f"uptime:{brand_id}", json.dumps(state, ensure_ascii=False))
    res["was_up"] = was_up
    res["down_since"] = None if res["up"] else since
    return res


@app.post("/brands/{brand_id}/health/run")
def run_brand_health(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/health"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _checking_brands:      # ยิงเน็ตหลายสิบครั้ง — กันกดรัว
        _checking_brands.add(brand_id)
        import threading
        threading.Thread(target=_health_worker, args=(brand_id, brand["tenant_id"]), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/health?running=1")


@app.get("/brands/{brand_id}/health")
def brand_health(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    row = db.last_health_check(brand_id)
    report = json.loads(row["report"]) if row and row["report"] else None
    up = _uptime_state(brand_id)
    # รายงานที่ดึงหน้าแรกไม่ได้ เชื่อไม่ได้ทั้งฉบับ — ข้ออื่นตกตามกันเพราะตัวตรวจเข้าเว็บไม่ได้
    # ไม่ใช่เพราะเว็บมีปัญหาหลายอย่าง ถ้าไม่บอกไว้คนจะไล่แก้ทีละข้อที่ไม่ได้เสีย
    # ตัดสินจากตัวรายงานเอง ไม่ใช่จากเวลาของ uptime state — เว็บอาจล่มมาก่อนที่จะเริ่มเช็ครายวัน
    stale = bool(report and any(c.get("key") == "home" and c.get("status") == "fail"
                                for c in report.get("checks", [])))
    return templates.TemplateResponse(request, "health.html", {
        "brand": brand, "report": report, "uptime": up, "report_stale": stale,
        "down_days": _days_since(up.get("since")) if up.get("up") is False else 0,
        "running": brand_id in _checking_brands,
    })


# ---------- การมองเห็นบน AI (ถามผู้ช่วยจริง) ----------
_ai_running: set = set()


def _ai_worker(brand_id: int):
    try:
        run_ai_visibility(brand_id)
    except Exception:
        pass
    finally:
        _ai_running.discard(brand_id)


@app.post("/brands/{brand_id}/ai/run")
def run_brand_ai(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/ai"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _ai_running:          # ทุกคำถามมีค่าใช้จ่าย — กันกดรัวซ้ำซ้อน
        _ai_running.add(brand_id)
        import threading
        threading.Thread(target=_ai_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/ai?running=1")


@app.get("/brands/{brand_id}/ai/history")
def brand_ai_history(request: Request, brand_id: int):
    """ผลถาม AI ทุกรอบที่เก็บไว้ (อ่านอย่างเดียว ไม่ถามใหม่ ไม่มีค่าใช้จ่าย)"""
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    h = ai_visibility.history([r["report"] for r in db.list_ai_visibility(brand_id, 200)], geo_content._site_url(brand))
    return templates.TemplateResponse(request, "ai_history.html", {"brand": brand, "h": h, "staff_view": _is_admin(request)})


@app.get("/brands/{brand_id}/ai")
def brand_ai(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    row = db.last_ai_visibility(brand_id)
    report = json.loads(row["report"]) if row and row["report"] else None
    matrix, rivals = [], []
    if report:
        from collections import Counter
        # แถว = คำถาม (คงลำดับ) · คอลัมน์ = เจ้า — เรียงใน Python ให้ template เรียบ
        order, cells, links = [], {}, {}
        for r in report["rows"]:
            if r["question"] not in cells:
                order.append(r["question"]); cells[r["question"]] = {}; links[r["question"]] = {}
            cells[r["question"]][r["engine"]] = r["status"]
            # รายงานเก่า (ก่อนเก็บ URL เต็ม) ไม่มี citations — ให้เป็นลิสต์ว่าง หน้าเว็บจะไม่พัง
            links[r["question"]][r["engine"]] = r.get("citations") or []
        matrix = [{"q": qq, "cells": cells[qq], "links": links[qq]} for qq in order]
        cnt = Counter(h for r in report["rows"] for h in (r.get("others") or []))
        rivals = cnt.most_common(8)
    available = ai_visibility.available_engines()
    # คอลัมน์/แถวของเจ้าที่ไม่มีคีย์และไม่เคยมีข้อมูลในรายงานนี้ เป็นแค่ช่อง "ข้าม" เต็มหน้า — เอาออก
    # แล้วบอกเป็นบรรทัดเดียวว่าเจ้าไหนยังไม่ได้ถาม (เจ้าที่เคยถามได้/เคยพังในรายงานยังโชว์ เพื่อให้เห็นประวัติ)
    by = (report or {}).get("by_engine") or {}
    shown = {e: spec for e, spec in ai_visibility.ENGINES.items()
             if e in available or (by.get(e) or {}).get("asked") or (by.get(e) or {}).get("errors")}
    return templates.TemplateResponse(request, "ai.html", {
        "brand": brand, "report": report, "matrix": matrix, "rivals": rivals,
        "engine_errors": ai_visibility.engine_errors((report or {}).get("rows")) if _is_admin(request) else {},   # ข้อความดิบ — ทีมงานเท่านั้น
        "engines": shown,
        "hidden": [spec["label"] for e, spec in ai_visibility.ENGINES.items() if e not in shown],
        "ai_live": _ai_live(fresh=True),
        "available": available,
        "routes": {e: ai_visibility.route(e) for e in ai_visibility.ENGINES},
        # เก็บเป็น USD (ค่าจริงจาก API) — บาทเป็นแค่การแสดงผล อัตราตั้งทับได้ด้วย GEO_FX_THB
        "cost_30d": db.ai_cost_30d(brand_id),
        "fx": float(os.getenv("GEO_FX_THB", "33.6")),
        "running": brand_id in _ai_running,
    })


_AI_LIVE: dict = {"ts": 0.0, "val": None}


def _ai_live(fresh: bool = False) -> dict:
    """เจ้า AI ที่ถามได้จริงตอนนี้ (มีคีย์) — ข้อความโฆษณาและหัวหน้าใช้ชุดนี้ ไม่ใช่รายชื่อเต็ม 4 เจ้า
    เคยโฆษณา "ChatGPT, Claude, Perplexity" และ "4+ AI engines" ทั้งที่ไม่มีคีย์ Claude — ของที่วัดไม่ได้
    ต้องไม่อยู่ในหน้าขาย · landing เป็นสาธารณะ จึงแคช 5 นาที ไม่ให้ทุก hit ไปอ่าน settings"""
    import time
    if fresh or _AI_LIVE["val"] is None or time.time() - _AI_LIVE["ts"] > 300:
        keys = ai_visibility.available_engines()
        labels = [ai_visibility.ENGINES[e]["label"] for e in keys]
        _AI_LIVE.update(ts=time.time(), val={
            "keys": keys, "labels": labels, "n": len(labels),
            "text": ", ".join(labels) if labels else "ผู้ช่วย AI",     # "ChatGPT, Perplexity, Gemini"
            "short": "/".join(labels),                                  # "ChatGPT/Perplexity/Gemini"
            "missing": [spec["label"] for e, spec in ai_visibility.ENGINES.items() if e not in keys],
        })
    return _AI_LIVE["val"]


# ---------- Google Search Console ----------
def run_gsc_sync(brand_id: int) -> dict:
    """ซิงค์ Search Console ของแบรนด์ + เก็บผล — ส่ง sitemap ถ้ายังไม่ได้ส่ง ตรวจ index รายหน้า ดึงคลิก 28 วัน
    ยังไม่แจ้งเตือน (เหมือน AI) — ค่อยเพิ่มเมื่อมีฐานให้เทียบว่า "ตกจากเดิม" ได้"""
    brand = db.get_brand(brand_id)
    pages = [{"title": it["title"], "url": geo_content.content_url(brand, it)}
             for it in db.list_content(brand_id) if it["status"] == "published"]
    res = gsc.sync_brand(geo_content._site_url(brand), pages)
    db.add_gsc_snapshot(brand_id, res)
    return res


_gsc_running: set = set()


def _gsc_worker(brand_id: int):
    try:
        run_gsc_sync(brand_id)
    except Exception:
        pass
    finally:
        _gsc_running.discard(brand_id)


@app.post("/brands/{brand_id}/gsc/run")
def run_brand_gsc(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/gsc"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _gsc_running:         # ตรวจรายหน้าหลายสิบครั้งต่อรอบ — กันกดรัว
        _gsc_running.add(brand_id)
        import threading
        threading.Thread(target=_gsc_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/gsc?running=1")


@app.get("/brands/{brand_id}/gsc")
def brand_gsc(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    row = db.last_gsc(brand_id)
    report = json.loads(row["report"]) if row and row["report"] else None
    return templates.TemplateResponse(request, "gsc.html", {
        "brand": brand, "report": report,
        "info": gsc.key_info(),                     # อีเมลบัญชีบริการที่ลูกค้าต้องเอาไปเพิ่ม — ไม่มีส่วนลับ
        "labels": gsc.GROUP_LABELS,
        "perm_label": gsc.PERM_LABELS.get(report.get("permission"), report.get("permission")) if report else "",
        "running": brand_id in _gsc_running,
    })


# ---------- Page Speed (PageSpeed Insights) ----------
def run_pagespeed(brand_id: int) -> dict:
    """สแกนความเร็วหน้าแรก mobile + desktop แล้วเก็บผล — ใช้จาก route, cron (--speed) และ autopilot"""
    brand = db.get_brand(brand_id)
    res = pagespeed.scan(geo_content._site_url(brand))
    db.add_pagespeed(brand_id, res)
    return res


_speed_running: set = set()


def _speed_worker(brand_id: int):
    try:
        run_pagespeed(brand_id)
    except Exception:
        pass
    finally:
        _speed_running.discard(brand_id)


@app.post("/brands/{brand_id}/speed/run")
def run_brand_speed(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/speed"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _speed_running:        # Lighthouse ใช้เวลาเป็นนาที — กันกดรัว
        _speed_running.add(brand_id)
        import threading
        threading.Thread(target=_speed_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/speed?running=1")


@app.get("/brands/{brand_id}/speed")
def brand_speed(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    row = db.last_pagespeed(brand_id)
    report = json.loads(row["report"]) if row and row["report"] else None
    return templates.TemplateResponse(request, "speed.html", {
        "brand": brand, "report": report, "history": db.pagespeed_history(brand_id),
        "categories": pagespeed.CATEGORIES, "grade": pagespeed.grade,
        "running": brand_id in _speed_running,
    })


# ---------- Google AI Overview / AI Mode (SerpApi) ----------
def run_ai_serp(brand_id: int) -> dict:
    """ถาม AI Overview + AI Mode ของ Google ด้วยคำถามเป้าหมาย แล้วเก็บผล — ไม่มีคีย์ SerpApi = skip"""
    brand = db.get_brand(brand_id)
    qs = ai_visibility.pick_questions(db.list_questions(brand_id), [r["report"] for r in db.list_ai_serp(brand_id, 12)],
                                      db.published_question_ids(brand_id), n=ai_serp.MAX_Q)
    res = ai_serp.check_brand(brand, qs)
    db.add_ai_serp(brand_id, res)
    return res


_aiserp_running: set = set()


def _aiserp_worker(brand_id: int):
    try:
        run_ai_serp(brand_id)
    except Exception:
        pass
    finally:
        _aiserp_running.discard(brand_id)


@app.post("/brands/{brand_id}/ai-serp/run")
def run_brand_ai_serp(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/ai-serp"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _aiserp_running:       # ทุกคำถามกินโควตา SerpApi — กันกดรัว
        _aiserp_running.add(brand_id)
        import threading
        threading.Thread(target=_aiserp_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/ai-serp?running=1")


@app.post("/brands/{brand_id}/ai-serp/auto")
def set_brand_ai_serp_auto(request: Request, brand_id: int, on: str = Form("")):
    """เปิด/ปิดเช็ค Google AI อัตโนมัติรายแบรนด์ — ทุกคำถามกินโควตา SerpApi จึงไม่เปิดให้ทุกแบรนด์โดยอัตโนมัติ"""
    if blk := _managed_block(request, f"/brands/{brand_id}/ai-serp"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    db.set_aiserp_auto(brand_id, bool(on))
    return _redirect(f"/brands/{brand_id}/ai-serp?saved=1")


@app.get("/brands/{brand_id}/ai-serp")
def brand_ai_serp(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    row = db.last_ai_serp(brand_id)
    report = json.loads(row["report"]) if row and row["report"] else None
    matrix, rivals = [], []
    if report:
        from collections import Counter
        order, cells = [], {}
        for r in report["rows"]:
            if r["question"] not in cells:
                order.append(r["question"]); cells[r["question"]] = {}
            cells[r["question"]][r["kind"]] = r
        matrix = [{"q": qq, "cells": cells[qq]} for qq in order]
        rivals = Counter(h for r in report["rows"] for h in (r.get("others") or [])).most_common(8)
    auto_brands = db.aiserp_auto_brands()
    return templates.TemplateResponse(request, "aiserp.html", {
        "brand": brand, "report": report, "matrix": matrix, "rivals": rivals,
        "kinds": ai_serp.KINDS, "available": ai_serp.available(),
        "running": brand_id in _aiserp_running, "saved": request.query_params.get("saved"),
        # โควตา: รอบนี้ของแบรนด์นี้ + รวมทุกแบรนด์ที่เปิด auto (×4 รอบ/เดือน) ให้ตัดสินใจเทียบแผน SerpApi ได้
        "est_round": ai_serp.searches_per_round(len(db.list_questions(brand_id))),
        "auto_brands": auto_brands,
        "auto_month": 4 * sum(ai_serp.searches_per_round(b["n_questions"]) for b in auto_brands),
        "max_q": ai_serp.MAX_Q,
    })


# ---------- แหล่งอ้างอิงของ AI: ประเภท + สัดส่วน (app/citation_types.py) ----------
def _citation_profile(brand, rows) -> dict:
    """ข้อมูลที่ใช้จัดประเภทของแบรนด์นี้: โดเมน · เพจโซเชียล · คู่แข่ง (ที่ลูกค้าตั้ง หรือที่ระบบเดาถ้ายังไม่เคยตั้ง)"""
    apex = site_health.host_of(geo_content._site_url(brand))
    own = ai_visibility.brand_social_urls(brand)
    ht = db.host_types()
    saved = brand["competitors"] if "competitors" in brand.keys() else None
    if saved is None:
        comps, guessed = citation_types.suggest_competitors(rows, apex, own, ht), True
    else:
        comps, guessed = citation_types.parse_domains(saved), False
    return {"apex": apex, "own": own, "competitors": comps, "competitors_guessed": guessed, "host_types": ht}


def citation_summary(brand_id: int, days: int = citation_types.WINDOW_DAYS) -> dict:
    """สัดส่วนประเภทแหล่งอ้างอิงในช่วง N วันล่าสุด — ดึงรายงานเก่าเข้าตารางก่อน (ไม่เสียค่า API)"""
    brand = db.get_brand(brand_id)
    db.backfill_citations(brand_id)
    since = (_dt.datetime.now() - _dt.timedelta(days=days)).isoformat(timespec="seconds")
    rows = [dict(r) for r in db.list_citations(brand_id, since)]
    prof = _citation_profile(brand, rows)
    s = citation_types.summarize(rows, prof["apex"], prof["own"], prof["competitors"], prof["host_types"])
    return {**s, "days": days, "since": since, "profile": prof}


def refresh_citations(brand_id: int) -> dict:
    """ขั้น citations ของ Autopilot: ดึงรายงานเก่า + ให้ LLM จัดประเภทโดเมนที่ยังเดาอยู่ (ครั้งเดียวต่อโดเมน)"""
    s = citation_summary(brand_id)
    got = citation_types.llm_classify(s["guessed"]) if s["guessed"] else {}
    for host, t in got.items():
        db.set_host_type(host, t, "llm")
    if got:
        s = citation_summary(brand_id)
    s["classified"] = len(got)
    return s


def refresh_patterns(brand_id: int) -> dict:
    """ขั้น patterns ของ Autopilot: อ่านหน้าที่ AI อ้างบ่อย → การ์ดรูปแบบต่อประเภท (เดือนละครั้ง · ข้อมูลน้อย = ข้าม)"""
    s = citation_summary(brand_id)
    if not s.get("enough"):
        return {"skip": "ข้าม — ข้อมูลแหล่งอ้างอิงยังน้อย"}
    brand = db.get_brand(brand_id)
    cards = cited_patterns.build(s, market=(brand["market"] or "") if brand else "")
    if not cards:
        return {"skip": "ข้าม — ยังไม่มีหน้าที่ AI อ้างให้อ่าน"}
    db.add_pattern_cards(brand_id, cards)
    return {"pages": sum((c.get("stats") or {}).get("pages", 0) for c in cards),
            "cards": sum(1 for c in cards if not c.get("skipped"))}


def _pattern_hint(brand_id: int) -> str:
    try:
        last = db.last_pattern_cards(brand_id)
        return cited_patterns.writing_hint(last["cards"]) if last else ""
    except Exception:
        return ""


def _offsite_link(brand, question: str) -> str:
    """ลิงก์กลับเว็บลูกค้า: บทความที่เผยแพร่แล้วของคำถามนี้ (ล่าสุด) ไม่มีก็หน้าแรก"""
    qids = {r["id"] for r in db.list_questions(brand["id"]) if r["question"] == question}
    for item in db.list_content(brand["id"]):
        if item["status"] == "published" and item["question_id"] in qids:
            return geo_content.content_url(brand, item)
    return geo_content._site_url(brand)


def run_offsite(brand_id: int, llm=None, now: _dt.datetime | None = None) -> dict:
    """ขั้น offsite ของ Autopilot: เขียนแคปชันโซเชียลตามแผนเดือน → คิว "พร้อมโพสต์" + แจ้งเจ้าของ
    (ยังไม่มีสิทธิ์โพสต์แทนลูกค้า → ลูกค้าคัดลอกไปโพสต์เอง แล้ววางลิงก์โพสต์กลับมา)"""
    now = now or _dt.datetime.now()
    brand = db.get_brand(brand_id)
    if "autopilot_content" in brand.keys() and brand["autopilot_content"] == 0:
        return {"skip": "ตั้งไว้วัดอย่างเดียว"}
    s, plan = brand_channel_plan(brand_id)
    if not plan.get("ready"):
        return {"skip": "ข้าม — ยังไม่มีแผนช่องทาง"}
    since = (now - _dt.timedelta(days=offsite_content.WINDOW_DAYS)).isoformat(timespec="seconds")
    n = offsite_content.to_make(plan, len(db.list_offsite_posts(brand_id, since=since)))
    if n <= 0:
        return {"skip": "ครบตามแผนเดือนนี้แล้ว" if offsite_content.wanted(plan) else "แผนเดือนนี้ไม่มีโพสต์โซเชียล"}
    done = {r["question"] for r in db.list_offsite_posts(brand_id)}
    qs = offsite_content.pick_questions(plan, done, n)
    if not qs:
        return {"skip": "โพสต์ครบทุกคำถามในแผนแล้ว"}
    last = db.last_pattern_cards(brand_id)
    card = next((c for c in (last or {}).get("cards") or [] if c.get("type") == citation_types.SOCIAL), None)
    b = _brand_grounded(brand)
    facts = "\n".join(x for x in ((b["facts"] if "facts" in b.keys() else "") or "",
                                   ((b["site_context"] if "site_context" in b.keys() else "") or "")[:2000]) if x)
    pending = db.list_offsite_posts(brand_id, status="ready")
    due = offsite_content.schedule(len(qs), now, max((r["due_at"] for r in pending if r["due_at"]), default=None))
    made = []
    for q, when in zip(qs, due):
        link = _offsite_link(brand, q)
        res = offsite_content.write(dict(b), q, link, facts, card, s["profile"]["competitors"], llm=llm)
        db.add_offsite_post(brand_id, offsite_content.DEFAULT_CHANNEL, q, res["text"], link, res["source"], when)
        made.append(res["source"])
    db.add_notification(brand["tenant_id"], f"📣 {brand['name']}: โพสต์ใหม่ {len(made)} ชิ้นพร้อมให้คัดลอกไปโพสต์",
                        f"/brands/{brand_id}/offsite", "offsite")
    return {"made": len(made), "llm": made.count("llm")}


def send_review_requests(brand_id: int, limit: int | None = None, send=None, now: _dt.datetime | None = None) -> dict:
    """ส่งอีเมลชวนรีวิวให้รายชื่อที่ยินยอมและยังไม่เคยขอ · ต่อรอบ/ต่อวันมีเพดาน · ต้องมีลิงก์รีวิวและ SMTP
    send(to, subject, text, unsub_url, from_name) สำหรับเทสต์ — ปกติใช้ mailer.send_plain"""
    now = now or _dt.datetime.now()
    brand = db.get_brand(brand_id)
    url = brand["review_url"] if "review_url" in brand.keys() else None
    if not url or not review_requests.valid_review_url(url):
        return {"skip": "ยังไม่ได้ใส่ลิงก์หน้ารีวิว"}
    if send is None:
        if not mailer.config():
            return {"skip": "ยังไม่ได้ตั้งค่าอีเมลของระบบ"}
        send = lambda to, subj, text, unsub, name: mailer.send_plain(to, subj, text, unsub_url=unsub, from_name=name)
    counts = db.review_contact_counts(brand_id)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    n = review_requests.batch_size(db.review_sent_since(brand_id, day), counts["pending"],
                                   per_run=limit or review_requests.PER_RUN)
    if n <= 0:
        return {"skip": "ไม่มีรายชื่อที่ยังไม่ได้ขอรีวิว" if not counts["pending"] else "ครบเพดานของวันนี้แล้ว"}
    sent = failed = 0
    for ct_ in db.list_review_contacts(brand_id, "pending", n):
        unsub = f"{mailer._base_url()}/ru/{ct_['token']}"
        subject, text = review_requests.message(brand["name"], ct_["name"] or "", url, unsub)
        try:
            send(ct_["email"], subject, text, unsub, brand["name"])
            db.set_review_contact(ct_["id"], "sent", at=now.isoformat(timespec="seconds"))   # นาฬิกาเดียวกับเพดานรายวัน
            sent += 1
        except Exception as e:
            db.set_review_contact(ct_["id"], "failed", redact(e)[:200])
            failed += 1
    return {"sent": sent, "failed": failed}


def run_reviews(brand_id: int) -> dict:
    """ขั้น reviews ของ Autopilot: ส่งเฉพาะเมื่อเจ้าของเปิด "ส่งอัตโนมัติ" ไว้"""
    brand = db.get_brand(brand_id)
    if not ("review_auto" in brand.keys() and brand["review_auto"]):
        return {"skip": "ปิดการส่งอัตโนมัติไว้"}
    return send_review_requests(brand_id)


def brand_channel_plan(brand_id: int) -> tuple[dict, dict]:
    """(ผลสรุปแหล่งอ้างอิง, แผนช่องทางของเดือน) — งบชิ้นงานไม่เกินโควตาคอนเทนต์ของแพ็กเกจเจ้าของแบรนด์"""
    s = citation_summary(brand_id)
    brand = db.get_brand(brand_id)
    tenant = db.get_tenant(brand["tenant_id"]) if brand else None
    budget = channel_plan.budget_for(billing.plan_of(tenant).get("content_month") if tenant else None)
    return s, channel_plan.make(s, budget)


@app.get("/brands/{brand_id}/citations")
def brand_citations(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    s, plan = brand_channel_plan(brand_id)
    prof = s["profile"]
    return templates.TemplateResponse(request, "citations.html", {
        "brand": brand, "s": s, "cplan": plan,
        "round_n": channel_plan.content_count(plan, brand["autopilot_content"] if "autopilot_content" in brand.keys() else None), "types": [t for t in s["types"] if t["links"]],
        "all_types": citation_types.TYPES, "global_types": citation_types.GLOBAL_TYPES,
        "competitors": prof["competitors"], "competitors_guessed": prof["competitors_guessed"],
        "social_urls": brand["social_urls"] if "social_urls" in brand.keys() else "",
        "is_admin": _is_admin(request), "saved": request.query_params.get("saved"),
        "patterns": db.last_pattern_cards(brand_id), "patterns_running": brand_id in _patterns_running,
        "patterns_queued": request.query_params.get("patterns"),
    })


_patterns_running: set = set()
PATTERNS_MANUAL_HOURS = 24          # กดอ่านใหม่เองได้วันละครั้ง (เสียค่า AI ทุกครั้ง)


def _patterns_worker(brand_id: int):
    try:
        refresh_patterns(brand_id)
    except Exception:
        pass
    finally:
        _patterns_running.discard(brand_id)


@app.post("/brands/{brand_id}/citations/patterns", dependencies=[Depends(_csrf.require_csrf)])
def run_patterns_now(request: Request, brand_id: int):
    """อ่านหน้าที่ AI อ้างใหม่ตอนนี้ (เบื้องหลัง) · วันละครั้ง · ข้อมูลน้อย = ไม่ทำ"""
    if blk := _managed_block(request, f"/brands/{brand_id}/citations"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    last = db.last_pattern_cards(brand_id)
    age = autopilot._age_hours(last["created_at"], _dt.datetime.now()) if last else None
    if brand_id in _patterns_running or (age is not None and age < PATTERNS_MANUAL_HOURS):
        return _redirect(f"/brands/{brand_id}/citations?patterns=wait#patterns")
    if not citation_summary(brand_id).get("enough"):
        return _redirect(f"/brands/{brand_id}/citations?patterns=few#patterns")
    import threading
    _patterns_running.add(brand_id)
    threading.Thread(target=_patterns_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/citations?patterns=started#patterns")


@app.get("/brands/{brand_id}/offsite")
def brand_offsite(request: Request, brand_id: int):
    """คิวโพสต์นอกเว็บ: คัดลอกไปโพสต์ → วางลิงก์โพสต์กลับมา (นับเป็น "อ้างเรา" เมื่อ AI อ้าง)"""
    from . import social_connect
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    _s, plan = brand_channel_plan(brand_id)
    since = (_dt.datetime.now() - _dt.timedelta(days=offsite_content.WINDOW_DAYS)).isoformat(timespec="seconds")
    return templates.TemplateResponse(request, "offsite.html", {
        "brand": brand, "ready": db.list_offsite_posts(brand_id, status="ready"),
        "posted": list(reversed(db.list_offsite_posts(brand_id, status="posted")))[:20],
        "wanted": offsite_content.wanted(plan), "made_month": len(db.list_offsite_posts(brand_id, since=since)),
        "plan_ready": plan.get("ready"), "channels": offsite_content.CHANNELS,
        "msg": request.query_params.get("msg"),
        "auto": social_connect.active_channels(brand_id), "has_art": bool(__import__("app.brand_art", fromlist=["rows"]).rows(brand_id, "approved")),
        "approved": db.list_offsite_posts(brand_id, status="approved"),
        "pa": __import__("app.post_auto", fromlist=["status"]).status(brand), "staff": _is_admin(request),
    })


def _offsite_post_for(request: Request, brand_id: int, post_id: int):
    if not _brand_for(request, brand_id):
        return None
    p = db.get_offsite_post(post_id)
    return p if p and p["brand_id"] == brand_id else None


@app.post("/brands/{brand_id}/offsite/{post_id}/posted", dependencies=[Depends(_csrf.require_csrf)])
def offsite_mark_posted(request: Request, brand_id: int, post_id: int, post_url: str = Form(""), channel: str = Form("")):
    """ลูกค้าโพสต์แล้ว → วางลิงก์โพสต์ · ลิงก์ต้องเป็นของช่องทางนั้นและระบุโพสต์ได้"""
    if blk := _managed_block(request, f"/brands/{brand_id}/offsite"):
        return blk
    p = _offsite_post_for(request, brand_id, post_id)
    if not p:
        return _redirect("/login")
    ch = channel if channel in offsite_content.CHANNELS else p["channel"]
    url = (post_url or "").strip()[:1000]
    if not offsite_content.valid_post_url(url, ch):
        return _redirect(f"/brands/{brand_id}/offsite?msg=badurl#p{post_id}")
    if ch != p["channel"]:
        with db.get_conn() as c:
            c.execute(db.q("UPDATE offsite_posts SET channel=? WHERE id=?"), (ch, post_id))
    db.set_offsite_post(post_id, "posted", url)
    return _redirect(f"/brands/{brand_id}/offsite?msg=posted")


@app.post("/brands/{brand_id}/offsite/{post_id}/skip", dependencies=[Depends(_csrf.require_csrf)])
def offsite_skip(request: Request, brand_id: int, post_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/offsite"):
        return blk
    if not _offsite_post_for(request, brand_id, post_id):
        return _redirect("/login")
    db.set_offsite_post(post_id, "skipped")
    return _redirect(f"/brands/{brand_id}/offsite?msg=skipped")


# ---------- เชื่อมเพจ/โปรไฟล์ของลูกค้า แล้วโพสต์ให้อัตโนมัติ (app/social_connect.py) ----------
# เจ้าของเชื่อม/ยกเลิก/อนุมัติได้แม้อยู่ในโหมดทีมดูแล — เป็นการยินยอมของเจ้าของบัญชีเอง (เหมือนให้สิทธิ์ตัวแทน)
def _who_owner(request: Request) -> str:
    return ("staff:" if _is_admin(request) else "owner:") + (request.session.get("email") or str(_tid(request)))


@app.get("/brands/{brand_id}/channels")
def brand_channels_page(request: Request, brand_id: int):
    from . import social_connect as SC
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "brand_channels.html", {
        "brand": brand, "conns": SC.connections(brand_id), "avail": SC.available(), "labels": SC.CHANNELS,
        "choices": SC.public_choices(brand_id), "msg": request.query_params.get("msg"), "err": request.query_params.get("err"),
        "approved": db.list_offsite_posts(brand_id, status="approved"),
        "clink": _clink_view(brand), "lsent": request.query_params.get("lsent"),
        "bline": __import__("app.brand_line", fromlist=["view"]).view(brand), "bl": request.query_params.get("bl"),
    })


def _clink_view(brand) -> dict | None:
    """ลิงก์เชื่อมเพจล่าสุดของแบรนด์ + ลิงก์แชร์ LINE · จำนวนบัญชี LINE ลูกค้าที่ระบบส่งถึงได้"""
    from . import connect_link as CL, line_oa
    v = CL.latest(brand["id"]) or {}
    if v.get("url"):
        v["text"] = CL.invite_text(brand["name"], v["url"], CL.video_url())
        v["share"] = CL.share_url(v["text"])
    v["line_targets"] = len(db.line_users_of_brand(brand["id"])) if line_oa.config() else 0
    return v


@app.post("/brands/{brand_id}/channels/link/send", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_link_send(request: Request, brand_id: int):
    """ปุ่มเดียว: สร้างลิงก์เชื่อมเพจ แล้วส่งเข้า LINE ลูกค้าแบรนด์นี้ (ไม่มี LINE = ได้ลิงก์ไปแชร์เอง)"""
    from . import connect_link as CL
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    r = CL.send(brand_id, _who_owner(request))
    code = str(r["sent"]) if r.get("sent") else (r.get("reason") or "made")
    return _redirect(f"/brands/{brand_id}/channels?lsent={code}#clink")


@app.post("/brands/{brand_id}/channels/link/revoke", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_link_revoke(request: Request, brand_id: int):
    from . import connect_link as CL
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    CL.revoke(brand_id)
    return _redirect(f"/brands/{brand_id}/channels?lsent=revoked#clink")


@app.post("/brands/{brand_id}/channels/line/{act}", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_line(request: Request, brand_id: int, act: str, row: int = Form(0)):
    """ลิงก์ผูก LINE ของลูกค้ากับแบรนด์: new = สร้าง (ลิงก์เก่าใช้ไม่ได้) · revoke = ยกเลิกลิงก์ · remove = เอา LINE ที่ผูกไว้ออก"""
    from . import brand_line as BL
    if not _brand_for(request, brand_id) or act not in ("new", "revoke", "remove"):
        return _redirect("/login")
    if act == "new" and BL.on():
        BL.create(brand_id, _who_owner(request))
    elif act == "revoke":
        db.drop_brand_line_link(brand_id)
    elif act == "remove":
        db.unlink_brand_line(brand_id, row)
    return _redirect(f"/brands/{brand_id}/channels?bl={act}#bline")


# ---------- ลิงก์เชื่อมเพจ: หน้าลูกค้า (ไม่ต้องล็อกอิน · app/connect_link.py) ----------
def _clink_page(request: Request, token: str, row, **extra):
    from . import connect_link as CL, social_connect as SC
    st = CL.state(row)
    brand = db.get_brand(row["brand_id"]) if row else None
    ctx = {"token": token, "state": st if brand else "missing", "brand": brand, "video": CL.video_url(), "poster": CL.poster_url(),
           "days": CL.DAYS, "err": request.query_params.get("err"), "done": request.query_params.get("done")}
    if brand and st in ("active", "used"):
        from . import brand_line as BL
        conns = SC.connections(brand["id"])
        ctx.update(line_on=BL.on(), line=request.query_params.get("line") or "", friend_url=BL.add_friend_url() if BL.on() else "")
        ctx.update(avail=SC.available(), labels=SC.CHANNELS, choices=SC.public_choices(brand["id"]),
                   conns={ch: {"name": r["account_name"] or r["account_id"], "active": r["status"] == "active"} for ch, r in conns.items()})
    ctx.update(extra)
    resp = templates.TemplateResponse(request, "connect_link.html", ctx, status_code=200 if ctx["state"] in ("active", "used") else 410)
    resp.headers["Referrer-Policy"] = "no-referrer"          # รหัสในลิงก์ไม่หลุดไปเว็บอื่น
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@app.get("/connect/k/{token}")
def connect_link_page(request: Request, token: str):
    from . import connect_link as CL
    row = CL.lookup(token)
    if CL.state(row) == "active":
        CL.opened(row)
    return _clink_page(request, token, row)


@app.post("/connect/k/{token}/{kind}/start", dependencies=[Depends(_csrf.require_csrf)])
def connect_link_start(request: Request, token: str, kind: str):
    from . import connect_link as CL, social_connect as SC
    row = CL.valid(token)
    if not row or kind not in ("meta", "google"):
        return _redirect(f"/connect/k/{token}")
    if not SC.available()[kind]:
        return _redirect(f"/connect/k/{token}?err=noapp")
    state = SC.new_state()
    request.session["oauth_connect"] = {"state": state, "brand": row["brand_id"], "kind": kind, "at": int(time.time()), "link": token}
    return RedirectResponse(SC.auth_url(kind, state), status_code=303)


@app.post("/connect/k/{token}/meta/choose", dependencies=[Depends(_csrf.require_csrf)])
def connect_link_choose_meta(request: Request, token: str, page_id: str = Form(""), with_ig: str = Form("")):
    from . import connect_link as CL, social_connect as SC
    row = CL.valid(token)
    if not row:
        return _redirect(f"/connect/k/{token}")
    try:
        note = SC.choose_meta(row["brand_id"], page_id.strip(), bool(with_ig), f"link:{row['id']}")
    except SC.PublishError:
        return _redirect(f"/connect/k/{token}?err=expired")
    CL.connected(row, note)
    return _redirect(f"/connect/k/{token}?done=meta")


@app.post("/connect/k/{token}/google/choose", dependencies=[Depends(_csrf.require_csrf)])
def connect_link_choose_google(request: Request, token: str, location: str = Form("")):
    from . import connect_link as CL, social_connect as SC
    row = CL.valid(token)
    if not row:
        return _redirect(f"/connect/k/{token}")
    try:
        note = SC.choose_google(row["brand_id"], location.strip(), f"link:{row['id']}")
    except SC.PublishError:
        return _redirect(f"/connect/k/{token}?err=expired")
    CL.connected(row, note)
    return _redirect(f"/connect/k/{token}?done=google")


@app.post("/brands/{brand_id}/channels/{kind}/start", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_start(request: Request, brand_id: int, kind: str):
    from . import social_connect as SC
    if not _brand_for(request, brand_id) or kind not in ("meta", "google"):
        return _redirect("/login")
    if not SC.available()[kind]:
        return _redirect(f"/brands/{brand_id}/channels?err=noapp")
    state = SC.new_state()
    request.session["oauth_connect"] = {"state": state, "brand": brand_id, "kind": kind, "at": int(time.time())}
    return RedirectResponse(SC.auth_url(kind, state), status_code=303)


@app.get("/connect/{kind}/callback")
def connect_callback(request: Request, kind: str, code: str = "", state: str = "", error: str = ""):
    """Meta/Google ส่งกลับมาที่นี่ (ต้องตรงกับ Redirect URI ที่ลงทะเบียนไว้) · ตรวจ state กับ session ก่อนทุกครั้ง"""
    from . import social_connect as SC
    pend = request.session.pop("oauth_connect", None) or {}
    bid, ltok = pend.get("brand"), pend.get("link")
    back = f"/connect/k/{ltok}" if ltok else f"/brands/{bid}/channels"          # มาจากลิงก์ลูกค้า → กลับหน้าลิงก์
    if (kind not in ("meta", "google") or not state or not secrets.compare_digest(str(pend.get("state") or ""), state)
            or pend.get("kind") != kind or int(time.time()) - int(pend.get("at") or 0) > 1800):
        return _redirect(f"{back}?err=state" if bid else "/app")
    if ltok:
        from . import connect_link as CL
        if not CL.valid(ltok, bid):
            return _redirect(back)
    elif not _brand_for(request, bid):
        return _redirect("/login")
    if error or not code:
        return _redirect(f"{back}?err=denied")
    try:
        if kind == "meta":
            pages = SC.meta_candidates(code)
            if not pages:
                return _redirect(f"{back}?err=nopages")
            SC.stash(bid, "meta", pages)
        else:
            g = SC.google_candidates(code)
            if not g["locations"]:
                return _redirect(f"{back}?err=nolocations")
            SC.stash(bid, "google", g)
    except Exception as e:
        logging.getLogger("geo.connect").warning("connect %s brand %s: %s", kind, bid, type(e).__name__)
        return _redirect(f"{back}?err=exchange")
    return _redirect(f"{back}#choose")


@app.post("/brands/{brand_id}/channels/meta/choose", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_choose_meta(request: Request, brand_id: int, page_id: str = Form(""), with_ig: str = Form("")):
    from . import social_connect as SC
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    try:
        SC.choose_meta(brand_id, page_id.strip(), bool(with_ig), _who_owner(request))
    except SC.PublishError:
        return _redirect(f"/brands/{brand_id}/channels?err=expired")
    return _redirect(f"/brands/{brand_id}/channels?msg=connected")


@app.post("/brands/{brand_id}/channels/google/choose", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_choose_google(request: Request, brand_id: int, location: str = Form("")):
    from . import social_connect as SC
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    try:
        SC.choose_google(brand_id, location.strip(), _who_owner(request))
    except SC.PublishError:
        return _redirect(f"/brands/{brand_id}/channels?err=expired")
    return _redirect(f"/brands/{brand_id}/channels?msg=connected")


@app.post("/brands/{brand_id}/channels/{channel}/disconnect", dependencies=[Depends(_csrf.require_csrf)])
def brand_channels_disconnect(request: Request, brand_id: int, channel: str):
    from . import social_connect as SC
    if not _brand_for(request, brand_id) or channel not in SC.CHANNELS:
        return _redirect("/login")
    db.delete_brand_channel(brand_id, channel)
    return _redirect(f"/brands/{brand_id}/channels?msg=disconnected")


@app.post("/brands/{brand_id}/offsite/{post_id}/approve", dependencies=[Depends(_csrf.require_csrf)])
def offsite_approve(request: Request, brand_id: int, post_id: int, channel: str = Form("")):
    """อนุมัติให้ระบบโพสต์เองเมื่อถึงวันที่ควรโพสต์ — ต้องเชื่อมช่องทางนั้นแล้ว"""
    from . import social_connect as SC
    p = _offsite_post_for(request, brand_id, post_id)
    if not p or p["status"] not in ("ready", "approved"):
        return _redirect("/login" if not p else f"/brands/{brand_id}/offsite")
    if channel not in SC.active_channels(brand_id):
        return _redirect(f"/brands/{brand_id}/offsite?msg=noconn#p{post_id}")
    db.approve_offsite_post(post_id, channel, _who_owner(request))
    return _redirect(f"/brands/{brand_id}/offsite?msg=approved#p{post_id}")


@app.post("/brands/{brand_id}/offsite/{post_id}/unapprove", dependencies=[Depends(_csrf.require_csrf)])
def offsite_unapprove(request: Request, brand_id: int, post_id: int):
    p = _offsite_post_for(request, brand_id, post_id)
    if not p:
        return _redirect("/login")
    if p["status"] == "approved":
        from . import post_auto
        if post_auto.cancelled(p):
            return _redirect(f"/brands/{brand_id}/offsite?msg=autopaused#auto")
    return _redirect(f"/brands/{brand_id}/offsite?msg=unapproved#p{post_id}")


@app.post("/brands/{brand_id}/offsite-auto", dependencies=[Depends(_csrf.require_csrf)])
def offsite_auto(request: Request, brand_id: int, on: str = Form(""), consent: str = Form("")):
    """เปิด/ปิดอนุมัติโพสต์อัตโนมัติ (app/post_auto.py) · เจ้าของแบรนด์หรือทีมงาน — ทีมงานต้องยืนยันว่าลูกค้ายินยอม · ตัวแทนเปิดไม่ได้"""
    from . import post_auto
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    back = f"/brands/{brand_id}/offsite?msg="
    if not on:
        post_auto.turn_off(brand_id)
        return _redirect(back + "autooff#auto")
    if not consent:
        return _redirect(back + "autoconsent#auto")
    if not post_auto.turn_on(brand, _who_owner(request)):
        return _redirect(back + "autonotyet#auto")
    if _is_admin(request) and brand["tenant_id"] != _tid(request):
        db.add_notification(brand["tenant_id"], f"🤖 {brand['name']}: ทีมงานเปิดอนุมัติโพสต์อัตโนมัติแล้ว ปิดได้ทุกเมื่อในหน้าโพสต์นอกเว็บ",
                            f"/brands/{brand_id}/offsite#auto", "offsite")
    return _redirect(back + "autoon#auto")


def _kit_sample(brand_id: int, brand) -> dict:
    """ข้อความตัวอย่างบนการ์ดในหน้าชุดแบรนด์: โพสต์ล่าสุดที่รออยู่ · ไม่มี = ชื่อแบรนด์"""
    from . import brand_kit as BK
    posts = db.list_offsite_posts(brand_id, status="ready") or db.list_offsite_posts(brand_id, status="approved")
    if posts:
        p = posts[0]
        return BK.card_text(p["text"], p["question"] or "")
    return {"title": brand["name"], "bullets": []}


@app.get("/brands/{brand_id}/brand-kit")
def brand_kit_page(request: Request, brand_id: int):
    """ชุดแบรนด์ (โลโก้ สี ฟอนต์) ที่ใช้ทำการ์ดรูปโพสต์อัตโนมัติ · ครั้งแรกดึงจากเว็บของแบรนด์ให้เอง"""
    from . import brand_kit as BK
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    kit = BK.ensure(brand)
    brand = db.get_brand(brand_id)
    raw = json.loads(brand["brand_kit"] or "{}") if brand["brand_kit"] else {}
    sample = _kit_sample(brand_id, brand)
    photo = raw.get("photo") or ""                    # รูปหน้าแรกที่เก็บไว้ตอนดึงจากเว็บ (ไม่ดึงเว็บซ้ำทุกครั้งที่เปิดหน้า)
    previews = [(t, label, BK.card_html(kit, brand["name"], brand["domain"] or "", sample, t, kit["logo"] or None, photo or None))
                for t, label in BK.TEMPLATES.items() if t != "photo" or photo]
    return templates.TemplateResponse(request, "brand_kit.html", {
        "brand": brand, "kit": kit, "palette": raw.get("palette") or [], "logo_from": raw.get("logo_from") or "",
        "source": raw.get("source") or "",
        "previews": previews, "fonts": BK.FONTS, "msg": request.query_params.get("msg"),
    })


@app.post("/brands/{brand_id}/brand-kit", dependencies=[Depends(_csrf.require_csrf)])
def brand_kit_save(request: Request, brand_id: int, logo: str = Form(""), primary: str = Form(""),
                   accent: str = Form(""), font: str = Form(""), logo_dark: str = Form("")):
    from . import brand_kit as BK
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    old = json.loads(brand["brand_kit"] or "{}") if brand["brand_kit"] else {}
    kit = BK.clean({"logo": logo, "logo_dark": logo_dark, "primary": primary, "accent": accent, "font": font})
    kit["palette"] = old.get("palette") or []
    kit["photo"] = old.get("photo") or ""
    kit["logo_from"] = old.get("logo_from") if kit["logo"] == old.get("logo") else ("manual" if kit["logo"] else "")
    db.set_brand_kit(brand_id, json.dumps(kit, ensure_ascii=False))
    db.clear_offsite_images(brand_id)
    return _redirect(f"/brands/{brand_id}/brand-kit?msg=saved")


@app.post("/brands/{brand_id}/brand-kit/detect", dependencies=[Depends(_csrf.require_csrf)])
def brand_kit_detect(request: Request, brand_id: int):
    """ดึงจากเว็บใหม่ (ทับค่าที่แก้เอง)"""
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    db.set_brand_kit(brand_id, None)
    db.clear_offsite_images(brand_id)
    return _redirect(f"/brands/{brand_id}/brand-kit?msg=detected")


@app.get("/brands/{brand_id}/offsite/{post_id}/card", response_class=HTMLResponse)
def offsite_card_preview(request: Request, brand_id: int, post_id: int):
    """ตัวอย่างการ์ดรูปของโพสต์นี้ (หน้าตาเดียวกับที่จะโพสต์) · รูปที่ทำแล้ว = แสดงรูปนั้น"""
    from . import brand_kit as BK
    p = _offsite_post_for(request, brand_id, post_id)
    if not p:
        return HTMLResponse("", status_code=404)
    import html as _h
    from . import brand_art as BA
    cw, ch = 1080, 1080
    if p["image_url"]:
        inner = f"<img src='{_h.escape(p['image_url'], quote=True)}' style='width:100%;height:100%;object-fit:contain;display:block'>"
        if p["art_id"]:
            cw, ch = BA.size_for(p["channel"])
    elif art := BA.card_for(db.get_brand(brand_id), p):
        cw, ch = art[2], art[3]
        inner = (f"<iframe srcdoc=\"{_h.escape(art[0], quote=True)}\" sandbox='' scrolling='no' "
                 f"style='width:{cw}px;height:{ch}px;border:0;transform-origin:0 0' id='c'></iframe>")
    else:
        brand = db.get_brand(brand_id)
        kit = BK.ensure(brand)
        photo = BK.post_photo(db.get_brand(brand_id), p)
        tpl = BK.pick_template(p["id"], bool(photo))
        card = BK.card_html(kit, brand["name"], brand["domain"] or "", BK.card_text(p["text"], p["question"] or ""),
                            tpl, kit["logo"] or None, photo or None)
        inner = (f"<iframe srcdoc=\"{_h.escape(card, quote=True)}\" sandbox='' scrolling='no' "
                 "style='width:1080px;height:1080px;border:0;transform-origin:0 0' id='c'></iframe>")
    # ย่อการ์ด 1080×1080 ให้พอดีหน้าจอ (ตัวการ์ดอยู่ใน iframe sandbox ไม่รันสคริปต์)
    return HTMLResponse("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                        "<style>body{margin:0;background:#e5e7eb;display:flex;align-items:center;justify-content:center;height:100vh}"
                        f"#w{{width:min(92vw,{92 * cw / ch:.2f}vh);aspect-ratio:{cw}/{ch}}}" "#w{overflow:hidden;border-radius:12px;box-shadow:0 8px 30px rgba(0,0,0,.18);background:#fff}</style>"
                        f"</head><body><div id='w'>{inner}</div><script>(function(){{var w=document.getElementById('w'),c=document.getElementById('c');"
                        "function f(){if(c)c.style.transform='scale('+(w.clientWidth/1080)+')';}f();addEventListener('resize',f);})();</script></body></html>")


# ---------- คลังภาพแบรนด์ (รูปจริง + ฉากจาก OpenAI) ----------
def _art_page(brand_id: int, msg: str = ""):
    return _redirect(f"/brands/{brand_id}/art" + (f"?msg={msg}" if msg else ""))


@app.get("/brands/{brand_id}/art")
def brand_art_page(request: Request, brand_id: int):
    """สั่งสร้าง/จัดรูปต้นทาง = ทีมงานเท่านั้น (ใช้เงินและสิทธิ์รูป) · อนุมัติ/ไม่ใช้ = เจ้าของแบรนด์ได้ด้วย"""
    from . import brand_art as BA
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    BA.sweep(brand_id)
    rows = BA.rows(brand_id)
    pick = lambda *st: [r for r in rows if r["status"] in st]
    return templates.TemplateResponse(request, "brand_art.html", {
        "brand": brand, "BA": BA, "staff": _is_admin(request), "by_id": {r["id"]: r for r in rows}, "msg": request.query_params.get("msg"),
        "sources": pick("source"), "busy": pick("queued", "making"), "waiting": pick("review"), "approved": pick("approved"),
        "off": pick("rejected", "failed")[-12:], "spent": BA.spent(brand_id), "budget": BA.budget(), "has_key": bool(BA.key()),
    })


@app.post("/brands/{brand_id}/art/pull", dependencies=[Depends(_csrf.require_csrf)])
def brand_art_pull(request: Request, brand_id: int):
    from . import brand_art as BA
    brand = _brand_for(request, brand_id) if _is_admin(request) else None
    if not brand:
        return _redirect("/login")
    return _art_page(brand_id, "pulled" if BA.pull(brand) else "nopull")


@app.post("/brands/{brand_id}/art/upload", dependencies=[Depends(_csrf.require_csrf)])
async def brand_art_upload(request: Request, brand_id: int, photos: list[UploadFile] = File(default=[])):
    from . import brand_art as BA
    from starlette.concurrency import run_in_threadpool
    if not _is_admin(request) or not _brand_for(request, brand_id):
        return _redirect("/login")
    n = 0
    for f in photos[:6]:
        n += bool(await run_in_threadpool(BA.add_upload, brand_id, await f.read()))
    return _art_page(brand_id, "uploaded" if n else "badfile")


@app.post("/brands/{brand_id}/art/make", dependencies=[Depends(_csrf.require_csrf)])
def brand_art_make(request: Request, brand_id: int, src: list[int] = Form(default=[]), subject: str = Form(""),
                   brief: str = Form(""), rights: str = Form("")):
    from . import brand_art as BA
    brand = _brand_for(request, brand_id) if _is_admin(request) else None
    if not brand:
        return _redirect("/login")
    if len(src) > BA.MAX_PICK:
        return _art_page(brand_id, "toomany")
    if src and subject not in BA.SUBJECTS:
        return _art_page(brand_id, "nosubject")
    if src and not rights:
        return _art_page(brand_id, "norights")
    BA.set_brief(brand_id, brief)
    return _art_page(brand_id, BA.order(db.get_brand(brand_id), BA.plan(brand_id, src, subject), _who_owner(request)) or "making")


@app.post("/brands/{brand_id}/art/check", dependencies=[Depends(_csrf.require_csrf)])
def brand_art_check(request: Request, brand_id: int):
    """ให้ AI เทียบภาพที่รออนุมัติกับรูปจริง (ภาพที่สร้างก่อนมีตัวตรวจ หรือตรวจไม่สำเร็จ)"""
    from . import brand_art as BA
    if not _is_admin(request) or not _brand_for(request, brand_id):
        return _redirect("/login")
    return _art_page(brand_id, BA.check_waiting(brand_id))


@app.post("/brands/{brand_id}/art/{art_id}/{act}", dependencies=[Depends(_csrf.require_csrf)])
def brand_art_act(request: Request, brand_id: int, art_id: int, act: str):
    from . import brand_art as BA
    ok = _is_admin(request) or act in ("approve", "reject")
    brand = _brand_for(request, brand_id) if ok else None
    a = BA.get(art_id) if brand else None
    if not a or a["brand_id"] != brand_id:
        return _redirect("/login")
    if act in ("approve", "reject"):
        BA.review(a, act == "approve", _who_owner(request))
    elif act == "crop" and a["status"] == "source":
        BA.crop_bottom(a)
    elif act == "remove":
        BA.remove_source(a)
    elif act == "again" and a["status"] in ("review", "rejected", "failed"):
        bad = BA.order(brand, [(a["recipe"], a["source_id"])], _who_owner(request))
        if not bad:
            BA.retire(a)
        return _art_page(brand_id, bad or "making")
    return _art_page(brand_id)


@app.post("/brands/{brand_id}/offsite/{post_id}/art", dependencies=[Depends(_csrf.require_csrf)])
def offsite_change_art(request: Request, brand_id: int, post_id: int):
    """เปลี่ยนเป็นภาพอื่นจากคลัง (เฉพาะโพสต์ที่ยังไม่อนุมัติ)"""
    from . import brand_art as BA
    p = _offsite_post_for(request, brand_id, post_id)
    if not p:
        return _redirect("/login")
    if p["status"] == "ready":
        BA.assign(db.get_brand(brand_id), p, avoid=p["art_id"] or 0)
    return _redirect(f"/brands/{brand_id}/offsite/{post_id}/card")


@app.post("/admin/settings/art", dependencies=[Depends(_csrf.require_csrf)])
def admin_settings_art(request: Request, ai_key_openai_image: str = Form(""), art_budget_usd: str = Form("")):
    """คีย์ OpenAI สำหรับสร้างภาพ (แยกจากคีย์วัดผล AI) + เพดานเงินต่อแบรนด์"""
    if not _is_admin(request):
        return _redirect("/login")
    if ai_key_openai_image.strip():
        db.set_setting("ai_key_openai_image", ai_key_openai_image.strip())
    try:
        db.set_setting("art_budget_usd", f"{max(0.0, min(100.0, float(art_budget_usd))):g}")
    except ValueError:
        pass
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.get("/admin/settings/social")
def admin_social_apps(request: Request):
    """ข้อมูลแอป Meta / Google สำหรับให้ลูกค้าเชื่อมเพจ + Redirect URI ที่ต้องลงทะเบียน (ส่งให้คนยื่นขอสิทธิ์)"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import social_connect as SC, marketing
    return templates.TemplateResponse(request, "admin_social.html", {
        "meta_redirect": SC.redirect_uri("meta"), "google_redirect": SC.redirect_uri("google"),
        "meta_app_id": db.get_setting("fb_app_id") or "", "meta_has_secret": bool(marketing.fb_app()),
        "meta_config_id": db.get_setting("meta_config_id") or "", "google_client_id": db.get_setting("google_oauth_client_id") or "",
        "google_has_secret": bool(SC.google_app()), "scopes": SC.META_SCOPES, "google_scope": SC.GOOGLE_SCOPE,
        "saved": request.query_params.get("saved"),
    })


@app.post("/admin/settings/social", dependencies=[Depends(_csrf.require_csrf)])
def admin_social_apps_save(request: Request, meta_app_id: str = Form(""), meta_app_secret: str = Form(""), meta_config_id: str = Form(""),
                           google_client_id: str = Form(""), google_client_secret: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import social_connect as SC
    if meta_app_id.strip():
        db.set_setting("fb_app_id", meta_app_id.strip()[:40])
    if meta_app_secret.strip():
        db.set_setting("fb_app_secret", wp_client.encrypt(meta_app_secret.strip()))
    SC.save_google_app(google_client_id, google_client_secret, meta_config_id)
    return _redirect("/admin/settings/social?saved=1")


@app.get("/brands/{brand_id}/reviews")
def brand_reviews(request: Request, brand_id: int):
    """ขอรีวิวจากลูกค้าตัวจริง: ลิงก์หน้ารีวิว · รายชื่อที่ยินยอม · ส่งอีเมลชวนรีวิว"""
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    url = (brand["review_url"] if "review_url" in brand.keys() else None) or ""
    subject, text = review_requests.message(brand["name"], "", url or "https://g.page/r/…/review", f"{mailer._base_url()}/ru/…")
    return templates.TemplateResponse(request, "reviews.html", {
        "brand": brand, "review_url": url, "auto": bool(brand["review_auto"]) if "review_auto" in brand.keys() else False,
        "counts": db.review_contact_counts(brand_id), "contacts": list(reversed(db.list_review_contacts(brand_id, limit=500)))[:100],
        "mask": review_requests.mask, "preview_subject": subject, "preview_text": text,
        "smtp": bool(mailer.config()), "per_run": review_requests.PER_RUN, "daily": review_requests.DAILY,
        "msg": request.query_params.get("msg"), "n": request.query_params.get("n"),
        "skip_texts": ("ยังไม่ได้ใส่ลิงก์หน้ารีวิว", "ยังไม่ได้ตั้งค่าอีเมลของระบบ", "ไม่มีรายชื่อที่ยังไม่ได้ขอรีวิว", "ครบเพดานของวันนี้แล้ว"),
    })


@app.post("/brands/{brand_id}/reviews/settings", dependencies=[Depends(_csrf.require_csrf)])
def save_review_settings(request: Request, brand_id: int, review_url: str = Form(""), auto: str = Form("")):
    if blk := _managed_block(request, f"/brands/{brand_id}/reviews"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    url = review_url.strip()
    if url and not review_requests.valid_review_url(url):
        return _redirect(f"/brands/{brand_id}/reviews?msg=badurl")
    db.set_brand_reviews(brand_id, url, bool(auto) and bool(url))
    return _redirect(f"/brands/{brand_id}/reviews?msg=saved")


@app.post("/brands/{brand_id}/reviews/contacts", dependencies=[Depends(_csrf.require_csrf)])
def add_review_contacts(request: Request, brand_id: int, contacts: str = Form(""), consent_source: str = Form(""),
                        consent_ok: str = Form("")):
    """เพิ่มรายชื่อ — ต้องติ๊กยืนยันความยินยอม และบอกว่าได้ความยินยอมมาจากไหน (PDPA)"""
    # ลูกค้า managed ทำเองได้: รายชื่อและความยินยอม (PDPA) เป็นของเจ้าของแบรนด์ ทีมหรือตัวแทนยืนยันแทนไม่ได้
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    src = consent_source.strip()
    if not consent_ok or len(src) < 5:
        return _redirect(f"/brands/{brand_id}/reviews?msg=consent")
    rows, _bad = review_requests.parse_contacts(contacts)
    added = db.add_review_contacts(brand_id, rows, src)
    return _redirect(f"/brands/{brand_id}/reviews?msg=added&n={added}")


@app.post("/brands/{brand_id}/reviews/send", dependencies=[Depends(_csrf.require_csrf)])
def send_reviews_now(request: Request, brand_id: int):
    # ลูกค้า managed ทำเองได้: รายชื่อและความยินยอม (PDPA) เป็นของเจ้าของแบรนด์ ทีมหรือตัวแทนยืนยันแทนไม่ได้
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    res = send_review_requests(brand_id)
    if res.get("skip"):
        return _redirect(f"/brands/{brand_id}/reviews?msg=skip&n={quote(res['skip'])}")
    return _redirect(f"/brands/{brand_id}/reviews?msg=sent&n={res['sent']}")


@app.post("/brands/{brand_id}/reviews/contacts/{contact_id}/delete", dependencies=[Depends(_csrf.require_csrf)])
def delete_review_contact(request: Request, brand_id: int, contact_id: int):
    """ลบรายชื่อออกถาวร (สิทธิ์ขอลบข้อมูลตาม PDPA)"""
    # ลูกค้า managed ทำเองได้: รายชื่อและความยินยอม (PDPA) เป็นของเจ้าของแบรนด์ ทีมหรือตัวแทนยืนยันแทนไม่ได้
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    db.delete_review_contact(brand_id, contact_id)
    return _redirect(f"/brands/{brand_id}/reviews?msg=deleted")


@app.get("/ru/{token}")
def review_unsub_page(request: Request, token: str):
    c = db.review_contact_by_token(token)
    if not c:
        return _redirect("/")
    brand = db.get_brand(c["brand_id"])
    return templates.TemplateResponse(request, "review_unsub.html", {"brand_name": brand["name"] if brand else "",
                                                                     "token": token, "done": c["status"] == "unsubscribed"})


@app.post("/ru/{token}")
def review_unsub_do(request: Request, token: str):
    """เลิกรับ — คลิกเดียวจากกล่องจดหมาย (RFC 8058) หรือปุ่มในหน้า"""
    c = db.review_contact_by_token(token)
    if not c:
        return _redirect("/")
    db.unsubscribe_review_contact(token)
    brand = db.get_brand(c["brand_id"])
    return templates.TemplateResponse(request, "review_unsub.html", {"brand_name": brand["name"] if brand else "",
                                                                     "token": token, "done": True})


@app.post("/brands/{brand_id}/citations/profile", dependencies=[Depends(_csrf.require_csrf)])
def save_citation_profile(request: Request, brand_id: int, social_urls: str = Form(""),
                          competitors: str = Form(""), auto_competitors: str = Form("")):
    """เพจโซเชียลของแบรนด์ + คู่แข่ง · ติ๊ก "ให้ระบบเดา" = ล้างรายชื่อที่ตั้งไว้"""
    if blk := _managed_block(request, f"/brands/{brand_id}/citations"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    social = "\n".join(citation_types.parse_urls(social_urls))[:2000]
    comps = None if auto_competitors else "\n".join(citation_types.parse_domains(competitors))[:2000]
    db.set_brand_citation_profile(brand_id, social, comps)
    return _redirect(f"/brands/{brand_id}/citations?saved=1")


@app.post("/brands/{brand_id}/citations/host-type", dependencies=[Depends(_csrf.require_csrf)])
def save_host_type(request: Request, brand_id: int, host: str = Form(...), type: str = Form(...)):
    """แอดมินแก้ประเภทของโดเมน — มีผลกับทุกแบรนด์ และ LLM เขียนทับไม่ได้"""
    if not _is_admin(request) or not _brand_for(request, brand_id):
        return _redirect("/login")
    h = site_health.host_of(host)
    if h and type in citation_types.GLOBAL_TYPES:
        db.set_host_type(h, type, "admin")
    return _redirect(f"/brands/{brand_id}/citations?saved=1")


# ---------- รายงานสรุป + ส่งออกไฟล์ ----------
@app.get("/brands/{brand_id}/publishing")
def brand_publishing(request: Request, brand_id: int, notice: str = ""):
    """stage 16: คำขอเผยแพร่ (ประตูตรวจ สถานะจริงจากปลายทาง คืนเวอร์ชัน) + ผลรายเดือนแยก 4 หมวด"""
    from . import publishing, retention
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    if not publishing.on():
        return Response("ไม่พบหน้า", status_code=404)
    reqs = [{**r, "checks": json.loads(r["checks_json"] or "[]"), "title": (db.get_content(r["content_id"]) or {"title": "—"})["title"]}
            for r in publishing.list_brand(brand_id)]
    return templates.TemplateResponse(request, "brand_publishing.html", {"brand": brand, "reqs": reqs, "P": publishing, "rv": retention.review(brand_id),
                                                                         "notice": notice})


@app.post("/brands/{brand_id}/publishing/{rid}/{action}", dependencies=[Depends(_csrf.require_csrf)])
def brand_publishing_action(request: Request, brand_id: int, rid: int, action: str):
    from . import publishing
    brand = _brand_for(request, brand_id)
    r = publishing.get(rid) if publishing.on() else None
    if not brand or not r or r["brand_id"] != brand_id:
        return _redirect("/app" if _tid(request) else "/login")
    who = request.session.get("email") or "customer"
    if action == "reconcile":
        st, msg = publishing.reconcile(rid)
    elif action == "rollback":
        st, msg = publishing.rollback(rid, who)
    else:
        st, msg = r["status"], "ไม่รู้จักคำสั่ง"
    return _redirect(f"/brands/{brand_id}/publishing?notice=" + quote(f"{publishing.STATES.get(st, st)} — {msg}"))


@app.get("/brands/{brand_id}/report")
def brand_report(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    data = report.collect(brand_id)
    return templates.TemplateResponse(request, "report.html", {"d": data, "pdf": False, "exports": report.EXPORTS})


@app.get("/brands/{brand_id}/report.pdf")
def brand_report_pdf(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    data = report.collect(brand_id)
    try:
        pdf = report.to_pdf(report.render_html(data, pdf=True, lang=_i18n.lang_of(request)))
    except Exception as e:
        # บริการ PDF (container pdf) ล่ม — ให้คนยังเอารายงานไปได้ด้วย Print ของเบราว์เซอร์
        return templates.TemplateResponse(request, "report.html",
            {"d": data, "pdf": False, "exports": report.EXPORTS,
             "pdf_error": f"สร้าง PDF ไม่ได้ตอนนี้ ({type(e).__name__}) — ใช้ Print → Save as PDF ของเบราว์เซอร์แทนได้"}, status_code=503)
    fname = f"geo-report-{(brand['name'] or 'brand').replace(' ', '_')[:30]}-{data['period']['to']}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{__import__('urllib.parse').parse.quote(fname)}"})


@app.get("/brands/{brand_id}/export/{kind}.csv")
def brand_export_csv(request: Request, brand_id: int, kind: str):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    ex = report.export(brand_id, kind)
    if not ex:
        return PlainTextResponse("ไม่รู้จักชนิดไฟล์ — ใช้ " + ", ".join(report.EXPORTS), status_code=404)
    fname, header, rows = ex
    return Response(report.csv_bytes(header, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{__import__('urllib.parse').parse.quote(fname)}"})


# ---------- ถามข้อมูลแบรนด์ (analytics chat) ----------
@app.get("/brands/{brand_id}/chat")
def brand_chat(request: Request, brand_id: int, error: str = ""):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "chat.html", {
        "brand": brand, "messages": db.list_chat_messages(brand_id), "suggestions": analytics_chat.SUGGESTIONS,
        "llm_ready": bool(ai_client.API_KEY), "error": error or None,
    })


@app.post("/brands/{brand_id}/chat")
def brand_chat_ask(request: Request, brand_id: int, message: str = Form(...)):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    msg = (message or "").strip()[:600]
    if not msg:
        return _redirect(f"/brands/{brand_id}/chat")
    history = [dict(m) for m in db.list_chat_messages(brand_id, limit=analytics_chat.HISTORY_TURNS)]
    try:
        reply = analytics_chat.answer(report.collect(brand_id), history, msg)
    except Exception as e:
        return _redirect(f"/brands/{brand_id}/chat?error=" + __import__("urllib.parse").parse.quote(f"ถามโมเดลไม่สำเร็จ: {type(e).__name__}: {redact(e)[:120]}"))
    db.add_chat_message(brand_id, "user", msg)
    db.add_chat_message(brand_id, "assistant", reply or "(โมเดลไม่ตอบ)")
    return _redirect(f"/brands/{brand_id}/chat")


@app.post("/brands/{brand_id}/chat/clear")
def brand_chat_clear(request: Request, brand_id: int):
    if _brand_for(request, brand_id):
        db.clear_chat(brand_id)
    return _redirect(f"/brands/{brand_id}/chat")


# ---------- Autopilot ----------
def _autopilot_content(brand, n: int, mode: str) -> list:
    """เขียนคอนเทนต์ให้คำถามที่ยังไม่มีคอนเทนต์ (critical) สูงสุด n ชิ้น แล้วเผยแพร่ตามโหมด — เคารพโควตาแพ็กเกจ"""
    gaps = db.get_content_gaps(brand["id"])
    try:
        plan = brand_channel_plan(brand["id"])[1]
    except Exception:
        plan = {"ready": False}
    # มีแผน = คำถามที่ AI ใช้เว็บธุรกิจ/คู่แข่งตอบตอนไม่มีเรามากสุดก่อน · ไม่มีแผน = ลำดับเดิม
    todo = channel_plan.order_gaps([g for g in gaps["gaps"] if g["level"] == "critical"], plan)[:n]
    tenant = db.get_tenant(brand["tenant_id"])
    if not todo:
        # ไม่มีข้อที่ยังไม่มีคอนเทนต์ → กติกาเดียวกับ auto รายสัปดาห์: ปิดครบจริง = คิดคำถามใหม่เพิ่ม, ไม่งั้นบอกว่าติดอะไร
        qs = auto_content.queue_state(gaps, billing.check(tenant, "content")[0])
        if qs["action"] == "topup":
            added = _topup_questions(brand, qs["n"])
            return [{"status": "topup", "questions": [a["question"] for a in added]}]
        return [{"status": qs["action"], "msg": qs["text"]}]
    conn = db.get_wp_connection(brand["id"])
    site = geo_content._site_url(brand)
    b = _brand_grounded(brand)
    hint = _pattern_hint(brand["id"])        # ลักษณะหน้าที่ AI อ้าง (ระยะ 3) → ตัวเขียนบทความใช้เป็นแนว
    if hint:
        b = dict(b)
        b["cited_pattern"] = hint
    made = []
    for g in todo:
        ok, msg = billing.check(tenant, "content")
        if not ok:
            made.append({"question": g["question"], "status": "quota", "msg": msg})
            break
        lang = g["lang"] or "th"
        ctype = channel_plan.ctype_for(g["question"], plan, geo_content.pick_ctype(g["question"]))
        data = geo_content.generate_content(b, g["question"], lang, ctype)
        cid = db.create_content_item(brand["id"], g["question_id"], lang, data["title"], data["meta_title"],
                                     data["meta_desc"], data["body_md"], data["schema_json"], "autopilot")
        if b["auto_image"]:
            _attach_image(b, cid, g["question"])
        status = "draft"
        if mode == "publish" and billing.feature(tenant, "auto_publish"):
            item = db.get_content(cid)
            if conn:
                res = _publish_item(item, conn, brand, status="publish")
                status = "published" if res["ok"] else f"เผยแพร่ไม่สำเร็จ: {res['msg'][:80]}"
            else:
                db.mark_content_published(cid, None, f"{site}/geo/{cid}")
                _indexnow_after(cid)
                status = "published"
        made.append({"question": g["question"], "id": cid, "title": data["title"], "status": status})
    return made


def _autopilot_report(brand, log) -> str:
    """รายงานสรุป → อีเมลเจ้าของแบรนด์พร้อม PDF ถ้ามี SMTP · ไม่มีก็บอกว่าดูในระบบ"""
    tenant = db.get_tenant(brand["tenant_id"])
    rep = report.collect(brand["id"])
    if not mailer.config():
        return "ไม่มี SMTP — ดูรายงานได้ที่หน้า รายงาน & ส่งออก"
    if not (tenant and mailer.is_deliverable(tenant["email"])):
        return f"ไม่ได้ส่งอีเมล — อีเมลเจ้าของแบรนด์ ({tenant['email'] if tenant else '-'}) ยังเป็นที่อยู่สมมติ แก้ที่แผงผู้ดูแล → ลูกค้า"
    lang = db.row_lang(tenant)                            # ภาษาของลูกค้า (อีเมล + PDF)
    t = lambda x, **kw: _i18n.tr(x, lang, **kw)
    vals = campaigns.values_for(rep, tenant["name"] or "", _public_base(), lang)
    subject = campaigns.render_body(t("Autopilot รายสัปดาห์ — {brand}"), vals)
    body_md = campaigns.render_body(t(campaigns.DEFAULT_BODY), vals)
    done = [s for s in log["steps"] if s["status"] == "ok" and s["step"] not in ("report", "notify")]
    body_md += "\n\n**" + t("Autopilot รอบนี้ทำ") + "**\n" + "\n".join(f"- {t(s['label'])}: {t(s['detail'])}" for s in done)
    attachments = []
    try:
        attachments.append((f"geo-report-{brand['name'][:30].replace(' ', '_')}-{rep['period']['to']}.pdf",
                            report.to_pdf(report.render_html(rep, pdf=True, lang=lang)), "application/pdf"))
    except Exception:
        pass
    mailer.send(tenant["email"], subject, mailer.wrap_html(subject, wp_client.md_to_html(body_md), t("Autopilot ของ เจอ.AI · {url}", url=f"{_public_base()}/brands/{brand['id']}/autopilot"), lang=lang),
                body_md, attachments)
    db.add_email_log(None, tenant["id"], tenant["email"], brand["id"], True, "")
    return f"ส่งอีเมลรายงานถึง {tenant['email']}" + (" พร้อม PDF" if attachments else "")


def _autopilot_notify(brand, log) -> bool:
    db.add_notification(brand["tenant_id"], autopilot.notify_text(brand, log), f"/brands/{brand['id']}/autopilot",
                        "warn" if log.get("errors") else "info")
    return True


@office.track("delivery", lambda brand_id: f"รอบ Autopilot แบรนด์ #{brand_id}")
def run_autopilot(brand_id: int) -> dict:
    """รอบ Autopilot ของแบรนด์ — ต่อสายทุกขั้นเข้ากับฟังก์ชันจริง แล้วเก็บ log"""
    from . import delivery
    allowed, forced_mode, why = delivery.autopilot_gate(brand_id)          # stage 15: พื้นที่งานยังไม่พร้อม = ไม่วิ่ง · ไม่ได้รับอนุญาตเผยแพร่ = ร่างเท่านั้น
    if not allowed:
        return {"ok": True, "errors": 0, "skipped": True, "summary": "ข้าม: " + why, "steps": []}
    brand = dict(db.get_brand(brand_id))
    last = {
        "sov": brand.get("last_run_at"),
        "rank": db.last_rank_check(brand_id),
        "gsc": (db.last_gsc(brand_id) or {}).get("synced_at") if db.last_gsc(brand_id) else None,
        "health": (db.last_health_check(brand_id) or {}).get("checked_at") if db.last_health_check(brand_id) else None,
        "speed": (db.last_pagespeed(brand_id) or {}).get("checked_at") if db.last_pagespeed(brand_id) else None,
        "ai": (db.last_ai_visibility(brand_id) or {}).get("checked_at") if db.last_ai_visibility(brand_id) else None,
        "aiserp": (db.last_ai_serp(brand_id) or {}).get("checked_at") if db.last_ai_serp(brand_id) else None,
        "patterns": (db.last_pattern_cards(brand_id) or {}).get("created_at"),
    }
    actions = {
        "sov": geo_worker.run_for_brand, "rank": geo_worker.check_rank_for_brand, "gsc": run_gsc_sync,
        "health": lambda bid: run_health_check(bid, notify_tenant=None), "speed": run_pagespeed,
        "ai": run_ai_visibility, "aiserp": run_ai_serp, "citations": refresh_citations,
        "plan": lambda bid: brand_channel_plan(bid)[1],
        "patterns": refresh_patterns,
        "content": _autopilot_content, "offsite": run_offsite, "reviews": run_reviews, "report": _autopilot_report, "notify": _autopilot_notify,
    }
    # มีแผนช่องทาง (ข้อมูลพอ) = จำนวนบทความต่อรอบตามแผน · ลูกค้าตั้ง 0 = วัดอย่างเดียวเสมอ
    try:
        plan = brand_channel_plan(brand_id)[1]
    except Exception:
        plan = {"ready": False}
    n = channel_plan.content_count(plan, brand.get("autopilot_content"))
    log = autopilot.run(brand, actions, last, content_n=int(n), mode=forced_mode or brand.get("autopilot_mode") or "draft")
    db.add_autopilot_run(brand_id, log)
    return log


_autopilot_running: set = set()


def _autopilot_worker(brand_id: int):
    try:
        run_autopilot(brand_id)
    except Exception:
        pass
    finally:
        _autopilot_running.discard(brand_id)


@app.post("/brands/{brand_id}/autopilot/run")
def run_brand_autopilot(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/autopilot"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    if brand_id not in _autopilot_running:
        _autopilot_running.add(brand_id)
        import threading
        threading.Thread(target=_autopilot_worker, args=(brand_id,), daemon=True).start()
    return _redirect(f"/brands/{brand_id}/autopilot?running=1")


@app.post("/brands/{brand_id}/autopilot/settings")
def save_autopilot(request: Request, brand_id: int, on: str = Form(""), mode: str = Form("draft"), content_n: int = Form(1)):
    if blk := _managed_block(request, f"/brands/{brand_id}/autopilot"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    db.set_autopilot(brand_id, bool(on), mode if mode in autopilot.MODES else "draft", max(0, min(3, content_n)))
    return _redirect(f"/brands/{brand_id}/autopilot?saved=1")


@app.get("/brands/{brand_id}/autopilot")
def brand_autopilot(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    runs = db.list_autopilot_runs(brand_id, 10)
    logs = {r["id"]: json.loads(r["report"]) for r in runs if r["report"]}
    return templates.TemplateResponse(request, "autopilot.html", {
        "brand": brand, "runs": runs, "logs": logs, "modes": autopilot.MODES,
        "can_publish": billing.feature(db.get_tenant(brand["tenant_id"]), "auto_publish"),
        "saved": request.query_params.get("saved"),
        "running": brand_id in _autopilot_running,
    })


# ---------- Google rank tracking ----------
@app.post("/brands/{brand_id}/rank/run")
def run_rank(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/rank"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    ok, _msg = billing.check(db.get_tenant(brand["tenant_id"]), "runs")
    if not ok:
        return _redirect(f"/brands/{brand_id}")
    geo_worker.check_rank_for_brand(brand_id)
    return _redirect(f"/brands/{brand_id}/rank")


@app.get("/brands/{brand_id}/rank")
def brand_rank(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    batches = db.rank_batches(brand_id)          # ใหม่→เก่า
    rows, delta = [], None
    if batches:
        latest = db.rank_results_at(brand_id, batches[0]["checked_at"])
        prev = {r["question"]: r["position"] for r in
                db.rank_results_at(brand_id, batches[1]["checked_at"])} if len(batches) > 1 else {}
        for r in latest:
            before, after = prev.get(r["question"]), r["position"]
            if before is None and after is None:
                change, diff = "same", None
            elif before is None:
                change, diff = "new", None           # เพิ่งติดอันดับครั้งแรก
            elif after is None:
                change, diff = "lost", None          # หลุดจาก top N
            else:
                diff = before - after                # +ve = อันดับดีขึ้น (เลขน้อยลง)
                change = "up" if diff > 0 else ("down" if diff < 0 else "same")
            rows.append({"q": r["question"], "pos": after, "url": r["url"],
                         "change": change, "diff": abs(diff) if diff else None})
        b0 = batches[0]
        delta = {"checked_at": b0["checked_at"], "engine": latest[0]["engine"] if latest else "",
                 "total": b0["total"], "ranked": b0["ranked"] or 0,
                 "avg_pos": round(b0["avg_pos"], 1) if b0["avg_pos"] else None}

    # แนวโน้ม: จำนวนคำถามที่ติด top N ต่อรอบ (เก่า→ใหม่)
    BW, GAP, left, base, maxh = 38, 16, 44, 150, 110
    bars = []
    for i, b in enumerate(list(reversed(batches))[-12:]):
        pct = round((b["ranked"] or 0) / b["total"] * 100) if b["total"] else 0
        h = round(pct / 100 * maxh)
        bars.append({"x": left + i * (BW + GAP), "y": base - h, "h": h,
                     "pct": pct, "date": (b["checked_at"] or "")[:10]})
    return templates.TemplateResponse(
        request, "rank.html",
        {"brand": brand, "rows": rows, "delta": delta, "bars": bars,
         "chart_w": max(320, left + len(bars) * (BW + GAP) + 10), "base_y": base,
         "rank_limit": geo_worker.RANK_LIMIT, "rank_pages": geo_worker.RANK_PAGES,
         "is_google": geo_worker.rank_backend() == "serper"},
    )


# ---------- content (execution layer — Phase A) ----------
@app.post("/brands/{brand_id}/content")
def gen_content(request: Request, brand_id: int, question_id: int = Form(...), lang: str = Form("th"),
                ctype: str = Form("qa")):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    ok, msg = billing.check(db.get_tenant(brand["tenant_id"]), "content")
    if not ok:
        return _redirect(f"/brands/{brand_id}/content")
    q = next((row for row in db.list_questions(brand_id) if row["id"] == question_id), None)
    if not q:
        return _redirect(f"/brands/{brand_id}/content")
    if ctype == "auto":  # ให้ระบบเลือกรูปแบบ AEO ตามลักษณะคำถาม
        ctype = geo_content.pick_ctype(q["question"])
    brand = _brand_grounded(brand)
    data = geo_content.generate_content(brand, q["question"], lang, ctype)
    cid = db.create_content_item(
        brand_id, question_id, lang, data["title"], data["meta_title"],
        data["meta_desc"], data["body_md"], data["schema_json"], data["source"],
    )
    if brand["auto_image"]:
        _attach_image(brand, cid, q["question"])
    return _redirect(f"/content/{cid}")


_fixing_brands = set()  # กันกดซ้ำระหว่างซ่อม batch อยู่


def _fix_all_worker(brand_id: int, tenant_id: int, publish_drafts: bool):
    """ซ่อม AEO ทุกชิ้นที่ยังไม่เต็ม (regenerate) — รันเบื้องหลัง แล้วแจ้งเตือนเมื่อเสร็จ"""
    fixed = published = 0
    try:
        brand = _brand_grounded(db.get_brand(brand_id))
        conn = db.get_wp_connection(brand_id)
        site = geo_content._site_url(brand)
        for it in db.list_content(brand_id):
            rep = geo_content.aeo_report_item(it)
            if rep["score"] >= rep["max"]:
                continue
            q = next((r for r in db.list_questions(brand_id) if r["id"] == it["question_id"]), None)
            question = q["question"] if q else (it["title"] or "")
            try:
                data = geo_content.generate_content(brand, question, it["lang"] or "th",
                                                    geo_content.pick_ctype(question))
                db.update_content(it["id"], data["title"], data["meta_title"], data["meta_desc"],
                                  data["body_md"], data["schema_json"], data["source"])
                if brand["auto_image"]:
                    _attach_image(brand, it["id"], question)
                fixed += 1
                do_pub = (it["status"] == "published") or publish_drafts
                from . import publishing
                if publishing.on():
                    do_pub = False                 # stage 16: เขียนใหม่แล้ว = เวอร์ชันใหม่ ต้องผ่านประตูและอนุมัติก่อนขึ้นจริง
                if do_pub:
                    if conn:
                        _publish_item(db.get_content(it["id"]), conn, brand, status="publish")
                    else:
                        db.mark_content_published(it["id"], it["wp_post_id"],
                                                  it["wp_link"] or f"{site}/geo/{it['id']}")
                    published += 1
            except Exception:
                pass
        db.add_notification(
            tenant_id,
            f"🔧 ซ่อม AI SEO เสร็จแล้ว — ปรับปรุง {fixed} ชิ้น" + (f" · เผยแพร่ {published} ชิ้น" if published else ""),
            f"/brands/{brand_id}/content", "info")
    finally:
        _fixing_brands.discard(brand_id)


@app.post("/brands/{brand_id}/content/fix-all")
def fix_all_content(request: Request, brand_id: int, publish_drafts: str = Form("")):
    if blk := _managed_block(request, f"/brands/{brand_id}/content"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    if brand_id not in _fixing_brands:
        _fixing_brands.add(brand_id)
        import threading
        threading.Thread(target=_fix_all_worker,
                         args=(brand_id, brand["tenant_id"], bool(publish_drafts)),
                         daemon=True).start()
    return _redirect(f"/brands/{brand_id}/content?fixing=1")


@app.post("/content/{content_id}/regenerate")
def regenerate_content(request: Request, content_id: int):
    if blk := _managed_block(request, f"/content/{content_id}"):
        return blk
    item = db.get_content(content_id)
    if not item:
        return _redirect("/app")
    brand = _brand_for(request, item["brand_id"])
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    q = next((r for r in db.list_questions(item["brand_id"]) if r["id"] == item["question_id"]), None)
    question = q["question"] if q else (item["title"] or "")
    lang = item["lang"] or "th"
    brand = _brand_grounded(brand)
    # เขียนทับด้วยฟอร์แมต AEO เต็ม (เลือก comparison/listicle ตามคำถามอัตโนมัติ) — ไม่คิดโควตา (แก้ของเดิม)
    data = geo_content.generate_content(brand, question, lang, geo_content.pick_ctype(question))
    db.update_content(content_id, data["title"], data["meta_title"], data["meta_desc"],
                      data["body_md"], data["schema_json"], data["source"])
    if brand["auto_image"]:
        _attach_image(brand, content_id, question)
    # ถ้าเคยเผยแพร่แล้ว → sync เวอร์ชัน public (WP อัปเดตโพสต์เดิม / hosted อัปเดตสดอยู่แล้ว)
    if item["status"] == "published":
        conn = db.get_wp_connection(item["brand_id"])
        if conn:
            try:
                _publish_item(db.get_content(content_id), conn, brand, status="publish")
            except Exception:
                pass
    return _redirect(f"/content/{content_id}")


@app.get("/content/{content_id}")
def view_content(request: Request, content_id: int):
    item = db.get_content(content_id)
    if not item:
        return _redirect("/app")
    brand = _brand_for(request, item["brand_id"])
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(
        request, "content.html",
        {"item": item, "brand": brand, "wp": db.get_wp_connection(item["brand_id"]), "notice": None,
         "aeo": geo_content.aeo_report_item(item),
         "hosted_url": f"{geo_content._site_url(brand)}/geo/{item['id']}", "dest": _publish_dest(item["brand_id"])},
    )


@app.post("/content/{content_id}/delete")
def del_content(request: Request, content_id: int):
    if blk := _managed_block(request, f"/content/{content_id}"):
        return blk
    item = db.get_content(content_id)
    if item and _brand_for(request, item["brand_id"]):
        db.delete_content(content_id)
        return _redirect(f"/brands/{item['brand_id']}")
    return _redirect("/app")


@app.get("/brands/{brand_id}/assets")
def brand_assets(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    items = db.list_content(brand_id)
    return templates.TemplateResponse(
        request,
        "assets.html",
        {"brand": brand, "llms_txt": geo_content.llms_txt(brand, items),
         "robots": geo_content.robots_snippet(brand), "org_schema": geo_content.org_schema(brand),
         "sitemap": geo_content.sitemap_xml(brand, items),
         "sitemap_path": geo_content.SITEMAP_PATH,
         "sitemap_src": f"{str(request.base_url).rstrip('/')}/e/{brand['embed_key'] or ''}/sitemap.xml",
         "published_count": len([i for i in items if i["status"] == "published"]),
         "wp": db.get_wp_connection(brand_id),
         "schema_types": geo_content.SCHEMA_TYPES,
         "schema_type": geo_content.schema_type_of(brand),
         "schema_type_is_guess": not brand["schema_type"],
         "saved": request.query_params.get("saved")},
    )


# ---------- ธีมหน้าบทความใต้โดเมนลูกค้า (/geo) ----------
@app.get("/brands/{brand_id}/theme")
def brand_theme(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    th = hosted_theme.theme_for(brand)
    return templates.TemplateResponse(
        request,
        "brand_theme.html",
        {"brand": brand, "th": th, "fonts": hosted_theme.FONTS,
         "font_preset": hosted_theme.font_preset_of(th),
         "nums": {k: hosted_theme.px(th[k]) for k in ("foot_round", "radius", "logo_h")},
         "has_theme": bool(brand["theme"]),
         "geo_url": geo_content._site_url(brand) + "/geo",
         "saved": request.query_params.get("saved")},
    )


@app.post("/brands/{brand_id}/theme")
async def save_brand_theme(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/theme"):
        return blk
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    form = await request.form()
    # ช่องเยอะและเพิ่มได้เรื่อย ๆ — อ่านทั้งฟอร์มทีเดียว แล้วให้ hosted_theme คัดค่าที่ใช้ได้
    db.set_brand_theme(brand_id, None if form.get("reset") else hosted_theme.from_form(form))
    return _redirect(f"/brands/{brand_id}/theme?saved=" + ("2" if form.get("reset") else "1"))


# ---------- WordPress publish (execution layer — Phase B) ----------
@app.post("/brands/{brand_id}/wp")
def save_wp(request: Request, brand_id: int, site_url: str = Form(...), user: str = Form(""), app_password: str = Form(""), api_key: str = Form("")):
    if blk := _managed_block(request, f"/brands/{brand_id}/wp"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    api_key = (api_key or "").strip()
    if api_key:
        test = wp_client.connector_ping(site_url, api_key)
        mode = "connector"
        if test["ok"]:
            # auto: push org schema + llms.txt + เปิด AI bots เข้าปลั๊กอินทันที
            org = geo_content.org_schema(brand)
            llms = geo_content.llms_txt(brand, db.list_content(brand_id))
            push = wp_client.connector_push_settings(site_url, api_key, org_schema=org, llms_txt=llms, ai_bots=True)
            test["msg"] = test["msg"] + " · " + push["msg"]
    elif user.strip() and app_password.strip():
        test = wp_client.test_connection(site_url, user, app_password)
        mode = "rest"
    else:
        notice = {"ok": False, "msg": "กรอก Connector API Key หรือ (ชื่อผู้ใช้ + Application Password) อย่างใดอย่างหนึ่ง"}
        return templates.TemplateResponse(request, "brand_wp.html",
            {"brand": brand, "wp": db.get_wp_connection(brand_id), "notice": notice})
    db.upsert_wp_connection(
        brand_id, site_url.strip(), user.strip(), wp_client.encrypt(app_password),
        test["msg"], mode, wp_client.encrypt(api_key) if api_key else None,
    )
    return _redirect(f"/brands/{brand_id}/wp")


@app.post("/brands/{brand_id}/wp/delete")
def del_wp(request: Request, brand_id: int):
    if blk := _managed_block(request, f"/brands/{brand_id}/wp"):
        return blk
    if _brand_for(request, brand_id):
        db.delete_wp_connection(brand_id)
    return _redirect(f"/brands/{brand_id}/wp")


@app.post("/brands/{brand_id}/wp/sync")
def sync_wp(request: Request, brand_id: int):
    """ซิงค์ org schema + llms.txt เข้าปลั๊กอินอีกครั้ง + re-ping อัปเดตเวอร์ชัน โดยใช้ API key ที่เก็บไว้"""
    if blk := _managed_block(request, f"/brands/{brand_id}/wp"):
        return blk
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    conn = db.get_wp_connection(brand_id)
    if conn and conn["mode"] == "connector" and conn["api_key"]:
        key = wp_client.decrypt(conn["api_key"])
        ping = wp_client.connector_ping(conn["site_url"], key)
        if ping["ok"]:
            push = wp_client.connector_push_settings(
                conn["site_url"], key,
                org_schema=geo_content.org_schema(brand),
                llms_txt=geo_content.llms_txt(brand, db.list_content(brand_id)),
                ai_bots=True,
            )
            # อัปเดตสถานะที่เก็บไว้ให้สะท้อนเวอร์ชันล่าสุด + ผลซิงค์ (ค่า encrypted คงเดิม)
            db.upsert_wp_connection(
                brand_id, conn["site_url"], conn["auth_user"], conn["auth_secret"],
                ping["msg"] + " · " + push["msg"], "connector", conn["api_key"],
            )
            notice = {"ok": push["ok"], "msg": push["msg"]}
        else:
            notice = {"ok": False, "msg": ping["msg"]}
    else:
        notice = {"ok": False, "msg": "ต้องเชื่อมต่อแบบ Connector ก่อนจึงจะซิงค์ได้"}
    return templates.TemplateResponse(request, "brand_wp.html",
        {"brand": brand, "wp": db.get_wp_connection(brand_id), "notice": notice})


def _publish_dest(brand_id: int) -> str | None:
    """ปลายทางเผยแพร่ตามจริง (stage 16) — ให้หน้าคอนเทนต์บอกถูกว่ากดแล้วจะเกิดอะไร"""
    from . import publishing
    try:
        return publishing.destination(brand_id) if publishing.on() else None
    except Exception:
        return None


@app.post("/content/{content_id}/publish")
def publish_content(request: Request, content_id: int, status: str = Form("draft")):
    if blk := _managed_block(request, f"/content/{content_id}"):
        return blk
    item = db.get_content(content_id)
    if not item:
        return _redirect("/app")
    brand = _brand_for(request, item["brand_id"])
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    wp_status = "publish" if status == "publish" else "draft"  # validate
    conn = db.get_wp_connection(item["brand_id"])
    from . import publishing
    if publishing.on() and wp_status == "publish":   # stage 16: ผ่านประตู → อนุมัติผูกเวอร์ชัน → ส่ง → ปลายทางยืนยัน
        own = item["brand_id"] in [b["id"] for b in db.list_brands(_tid(request) or 0)]
        st, msg = publishing.publish_now(content_id, request.session.get("email") or "customer", "customer" if own else "staff")
        item = db.get_content(content_id)
        notice = {"ok": st == "published", "msg": f"{publishing.STATES.get(st, st)} — {msg}"}
    elif not conn:
        # เว็บ dev (ไม่มี WP) → เผยแพร่ = ขึ้นหน้า hosted ของแพลตฟอร์ม
        if wp_status == "publish":
            site = geo_content._site_url(brand)
            db.mark_content_published(content_id, None, f"{site}/geo/{content_id}")
            _indexnow_after(content_id)
            item = db.get_content(content_id)
            notice = {"ok": True, "msg": f"เผยแพร่บนหน้า hosted แล้ว → {site}/geo/{content_id}"}
        else:
            notice = {"ok": False, "msg": "เว็บนี้ไม่ได้เชื่อม WordPress — กด \"เผยแพร่ (public)\" เพื่อขึ้นหน้า hosted"}
    else:
        res = _publish_item(item, conn, brand, status=wp_status)
        if res["ok"]:
            item = db.get_content(content_id)
        notice = {"ok": res["ok"], "msg": res["msg"]}
    return templates.TemplateResponse(
        request, "content.html",
        {"item": item, "brand": brand, "wp": conn, "notice": notice,
         "aeo": geo_content.aeo_report_item(item),
         "hosted_url": f"{geo_content._site_url(brand)}/geo/{item['id']}", "dest": _publish_dest(item["brand_id"])},
    )


# ---------- Embed (public — ไม่ต้อง login) ----------
def _published_faqs(brand) -> list[dict]:
    """schema (FAQPage/HowTo) ของคอนเทนต์ที่เผยแพร่แล้ว — รองรับทั้ง dict เดิม และ array ใหม่"""
    out = []
    for item in db.list_content(brand["id"]):
        if item["status"] == "published" and item["schema_json"]:  # แถว SQLite ไม่มี .get() — ใช้ [] ซึ่งทั้ง sqlite3.Row และ dict_row รองรับ
            try:
                s = json.loads(item["schema_json"])
                for o in (s if isinstance(s, list) else [s]):
                    if isinstance(o, dict) and o.get("@type") in ("FAQPage", "HowTo", "ItemList"):
                        out.append(o)
            except Exception:
                pass
    return out


def _head_html(brand) -> str:
    """บล็อก <script type=application/ld+json> สำเร็จรูปสำหรับวางใน <head> ฝั่งเซิร์ฟเวอร์"""
    blocks = []
    org = geo_content.org_schema(brand)  # indent=2 อยู่แล้ว
    if org:
        blocks.append(f'<script type="application/ld+json">\n{org}\n</script>')
    for s in _published_faqs(brand):
        pretty = json.dumps(s, ensure_ascii=False, indent=2)
        blocks.append(f'<script type="application/ld+json">\n{pretty}\n</script>')
    return "\n".join(blocks)


@app.api_route("/e/{key}.js", methods=["GET", "HEAD"])
def embed_js(key: str):
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return Response("/* brand not found */", media_type="application/javascript")
    org_schema = geo_content.org_schema(brand)
    faq_schemas = [json.dumps(s, ensure_ascii=False) for s in _published_faqs(brand)]
    org_json = json.dumps(json.loads(org_schema), ensure_ascii=False) if org_schema else "{}"
    faq_block = "\n".join(
        f'  _injectSchema({s});' for s in faq_schemas
    )
    js = f"""(function(){{
  function _injectSchema(data){{
    var s=document.createElement('script');
    s.type='application/ld+json';
    s.textContent=JSON.stringify(data);
    (document.head||document.documentElement).appendChild(s);
  }}
  _injectSchema({org_json});
{faq_block}
  /* เจอ.AI Embed — {brand['name']} | อัปเดตอัตโนมัติ */
}})();"""
    return Response(js, media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=3600"})


# FastAPI ไม่เติม HEAD ให้ route GET อัตโนมัติ (ต่างจาก Starlette) — endpoint สาธารณะ
# ต้องระบุเอง ไม่งั้น crawler ที่ยิง HEAD ตรวจก่อน (รวม Search Console) เจอ 405
@app.api_route("/e/{key}/llms.txt", methods=["GET", "HEAD"])
def embed_llms(key: str, dl: int = 0):
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return PlainTextResponse("# not found", status_code=404)
    items = db.list_content(brand["id"])
    txt = geo_content.llms_txt(brand, items)
    headers = {"Cache-Control": "public, max-age=3600"}
    if dl:
        headers["Content-Disposition"] = 'attachment; filename="llms.txt"'
    return PlainTextResponse(txt, headers=headers)


@app.api_route("/e/{key}/robots.txt", methods=["GET", "HEAD"])
def embed_robots(key: str, dl: int = 0):
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return PlainTextResponse("", status_code=404)
    headers = {"Cache-Control": "public, max-age=86400"}
    if dl:
        headers["Content-Disposition"] = 'attachment; filename="robots.txt"'
    return PlainTextResponse(geo_content.robots_snippet(brand), headers=headers)


@app.api_route("/e/{key}/sitemap.xml", methods=["GET", "HEAD"])
def embed_sitemap(key: str, dl: int = 0):
    """XML sitemap — ต้อง rewrite มาที่ {domain}/geo-sitemap.xml ถึงจะใช้ได้จริง (Google ไม่รับข้ามโดเมน)"""
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return Response("", media_type="application/xml", status_code=404)
    xml = geo_content.sitemap_xml(brand, db.list_content(brand["id"]))
    headers = {"Cache-Control": "public, max-age=3600", "Access-Control-Allow-Origin": "*"}
    if dl:
        headers["Content-Disposition"] = 'attachment; filename="geo-sitemap.xml"'
    return Response(xml, media_type="application/xml; charset=utf-8", headers=headers)


@app.api_route("/e/{key}/head.html", methods=["GET", "HEAD"])
def embed_head(key: str):
    """JSON-LD ดิบสำหรับ dev วางใน <head> ฝั่งเซิร์ฟเวอร์ (หรือให้เซิร์ฟเวอร์ fetch มา inline)"""
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return Response("<!-- not found -->", media_type="text/html", status_code=404)
    return Response(_head_html(brand), media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600",
                             "Access-Control-Allow-Origin": "*"})


# ---------- Hosted article pages (สำหรับเว็บ dev — platform โฮสต์หน้าจริงให้) ----------
def _published_items(brand):
    return [c for c in db.list_content(brand["id"]) if c["status"] == "published"]


def _indexnow_after(content_id) -> None:
    """หลังเผยแพร่: บอก Bing ผ่าน IndexNow (เบื้องหลัง ล้มเงียบ)"""
    try:
        from . import indexnow
        indexnow.notify_content(int(content_id))
    except Exception:
        pass


@app.api_route("/e/{key}/a/indexnow.txt", methods=["GET", "HEAD"])
def hosted_indexnow_key(key: str):
    """ไฟล์ยืนยันคีย์ IndexNow — เว็บลูกค้าเห็นเป็น {เว็บ}/geo/indexnow.txt ผ่าน proxy /geo"""
    from . import indexnow
    if not db.get_brand_by_embed_key(key):
        return PlainTextResponse("", status_code=404)
    return PlainTextResponse(indexnow.key(), headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/geo/indexnow.txt", methods=["GET", "HEAD"])
def self_indexnow_key():
    from . import indexnow
    return PlainTextResponse(indexnow.key(), headers={"Cache-Control": "public, max-age=86400"})


def _hosted_ctx(brand, site: str, lang: str = "th") -> dict:
    """บริบทที่โครงหน้า (_hosted_shell.html) ต้องใช้ — ธีม ป้าย และลิงก์กลับเว็บลูกค้า"""
    th = hosted_theme.theme_for(brand)
    L = hosted_theme.labels(lang)
    return {"th": th, "L": L, "css_vars": hosted_theme.css_vars(th), "lang": lang,
            "brand_name": brand["name"], "site_url": site,
            "domain": re.sub(r"^https?://|/$", "", site),
            "index_url": f"{site}/geo", "year": _dt.date.today().year,
            "lede": L["lede"].format(brand=brand["name"]),
            "is_self": bool((_self_brand() or {"id": None})["id"] == brand["id"])}


@app.api_route("/e/{key}/a/", methods=["GET", "HEAD"])
def hosted_index(request: Request, key: str):
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return Response("not found", status_code=404)
    site = geo_content._site_url(brand)
    articles = [{"title": it["title"], "url": f"{site}/geo/{it['id']}", "desc": it["meta_desc"] or ""} for it in _published_items(brand)]
    item_list = json.dumps({"@context": "https://schema.org", "@type": "ItemList", "name": f"บทความ — {brand['name']}",
                            "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": a["url"], "name": a["title"]}
                                                for i, a in enumerate(articles)]}, ensure_ascii=False)
    ctx = _hosted_ctx(brand, site)
    ctx.update({"articles": articles, "canonical": f"{site}/geo", "item_list": item_list,
                "count_label": ctx["L"]["count"].format(n=len(articles))})
    return templates.TemplateResponse(request, "hosted_index.html", ctx,
        headers={"Cache-Control": "public, max-age=600", "Access-Control-Allow-Origin": "*"})


@app.api_route("/e/{key}/a/{cid}", methods=["GET", "HEAD"])
def hosted_article(request: Request, key: str, cid: int):
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return Response("not found", status_code=404)
    it = db.get_content(cid)
    if not it or it["brand_id"] != brand["id"] or it["status"] != "published":
        return Response("not found", status_code=404)
    site = geo_content._site_url(brand)
    schemas = []
    org = geo_content.org_schema(brand)
    if org:
        schemas.append(org)
    if it["schema_json"]:
        schemas.append(it["schema_json"])
    lang = it["lang"] or "th"
    ctx = _hosted_ctx(brand, site, lang)
    when = (it["published_at"] or it["created_at"] or "")[:10]
    ctx.update({
        "title": it["title"],
        "meta_title": (it["meta_title"] or it["title"]), "meta_desc": it["meta_desc"] or "",
        "body_html": wp_client.md_to_html(it["body_md"]), "schemas": schemas,
        "canonical": f"{site}/geo/{cid}",
        # วันที่เผยแพร่ — คนอ่านบทความแนะนำทำเล/ราคา ต้องรู้ว่าข้อมูลเก่าแค่ไหน
        "published": landing_i18n.date(when, lang) if when else "", "published_iso": when,
        # ลิงก์ภายใน: บทความอื่นของแบรนด์ + หน้ารวม — Google ไต่ต่อและให้น้ำหนักหน้าที่มีลิงก์จริง
        "related": [{"title": x["title"], "url": f"{site}/geo/{x['id']}"} for x in
                    sorted([x for x in _published_items(brand) if x["id"] != cid],
                           key=lambda x: x["published_at"] or x["created_at"] or "", reverse=True)[:5]],
        # เส้นทางบนหน้า (หน้าแรก / บทความ / ชื่อเรื่อง) บอกบอทด้วย ไม่ใช่แค่คนอ่าน
        "crumb_schema": json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": ctx["L"]["home"], "item": site},
            {"@type": "ListItem", "position": 2, "name": ctx["L"]["eyebrow"], "item": f"{site}/geo"},
            {"@type": "ListItem", "position": 3, "name": it["title"], "item": f"{site}/geo/{cid}"}]}, ensure_ascii=False),
    })
    return templates.TemplateResponse(request, "hosted_article.html", ctx,
        headers={"Cache-Control": "public, max-age=600", "Access-Control-Allow-Origin": "*"})


def _self_brand():
    """แบรนด์ของเจอ.AI เอง (settings self_brand_id) — ให้โดเมนแพลตฟอร์มมีหน้า GEO เหมือนลูกค้า"""
    bid = db.get_setting("self_brand_id")
    try:
        return db.get_brand(int(bid)) if bid else None
    except Exception:
        return None


@app.api_route("/geo", methods=["GET", "HEAD"])
def self_geo_index(request: Request):
    b = _self_brand()
    return hosted_index(request, b["embed_key"]) if b else Response("not found", status_code=404)


@app.api_route("/geo/{cid}", methods=["GET", "HEAD"])
def self_geo_article(request: Request, cid: int):
    b = _self_brand()
    return hosted_article(request, b["embed_key"], cid) if b else Response("not found", status_code=404)


# หน้าในโดเมนของเจอ.AI ที่ไม่ควรถูกค้นเจอ (หลังบ้าน · แอปลูกค้า · ลิงก์ลับที่มี token)
SELF_DISALLOW = ("/admin", "/app$", "/app/", "/brands", "/account", "/upgrade", "/notifications", "/q/", "/contract", "/bill/",
                 "/doc/", "/audit/", "/u/", "/ru/", "/p/", "/partner/", "/e/", "/chat/", "/pay", "/preview/", "/s/", "/agent/", "/join/", "/meet/")


def _self_summary() -> str:
    """คำสรุปเจอ.AI ใน llms.txt — สร้างสดจากระบบ (ราคา Pro · AI ที่วัดได้จริง) ไม่ให้ AI จำข้อความเก่า"""
    live = _ai_live()
    ais = live["text"] if live["n"] else "ผู้ช่วย AI"
    return (f"เอเจนซี่ AI SEO สำหรับธุรกิจไทย — ทีมเจอ.AI ถาม {ais} และ Google AI ด้วยคำถามแบบที่ลูกค้าของคุณถามจริงทุกสัปดาห์ "
            f"แล้วแก้เว็บและเขียนคำตอบลงเว็บของคุณให้ จนกว่า AI จะหยิบไปแนะนำ · เริ่มจากตรวจเว็บฟรี คุยกัน 30 นาที "
            f"แล้วส่งข้อเสนอตามขอบเขตงาน เริ่มต้น {billing.PLANS['pro']['price']:,} บาท/เดือน (ยังไม่รวม VAT) · "
            "ไม่รับประกันอันดับหรือการถูกแนะนำ รายงานผลจริงทุกเดือน · เอเจนซี่และฟรีแลนซ์ร่วมเป็นพันธมิตรได้")


def _self_pages(base: str) -> list:
    from . import landing_i18n as L
    alts = {L.HTML_LANG[c]: base + L.PATHS[c] for c in L.LANGS}
    alts["x-default"] = base + "/"
    home = [{"loc": base + L.PATHS[c], "alternates": alts} for c in L.LANGS]
    extra = []
    try:                                               # stage 03: หน้าใหม่เข้า sitemap เมื่อเปิด marketing_v2 จริงเท่านั้น (บริการ: เมื่อยืนยันขอบเขตแล้ว)
        from . import flags as _fl, service_pages as _sp
        if _fl.enabled("marketing_v2"):
            extra = [{"loc": base + p} for p in _sp.PATHS if _sp.SCOPE_STATUS == "confirmed" or not p.startswith("/services")]
    except Exception:
        extra = []
    return home + [{"loc": base + "/audit"}, {"loc": base + "/partners"}, {"loc": base + "/geo"}] + extra + [{"loc": base + p} for p in ("/privacy", "/terms")]


@app.api_route("/llms.txt", methods=["GET", "HEAD"])
def self_llms():
    b = _self_brand()
    if not b:
        return PlainTextResponse("# not found", status_code=404)
    site = geo_content._site_url(b)
    pages = [("หน้าแรก (ไทย)", site + "/", "บริการ วิธีทำงาน ราคาเริ่มต้น คำถามที่พบบ่อย"),
             ("English · 中文 · 日本語 · 한국어", f"{site}/en · {site}/zh · {site}/ja · {site}/ko", ""),
             ("ตรวจเว็บฟรี", site + "/audit", "รายงาน Ranking · AI Visibility · Site Audit ในราว 2 นาที ไม่ต้องสมัคร"),
             ("โปรแกรมพันธมิตร", site + "/partners", "เอเจนซี่และฟรีแลนซ์แนะนำลูกค้า รับค่าแนะนำ"),
             ("บทความทั้งหมด", site + "/geo", "")]
    txt = geo_content.llms_txt(b, db.list_content(b["id"]), summary=_self_summary(), pages=pages)
    return PlainTextResponse(txt, headers={"Cache-Control": "public, max-age=3600"})


@app.api_route(geo_content.SITEMAP_PATH, methods=["GET", "HEAD"])
@app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def self_sitemap():
    b = _self_brand()
    if not b:
        return PlainTextResponse("not found", status_code=404)
    xml = geo_content.sitemap_xml(b, db.list_content(b["id"]), pages=_self_pages(geo_content._site_url(b)))
    return Response(xml, media_type="application/xml; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"})


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def self_robots():
    """robots.txt ของโดเมนแพลตฟอร์ม — เปิดให้บอท AI และชี้ sitemap · กันหลังบ้าน/แอปลูกค้า/ลิงก์ลับ ไม่ให้ถูกค้นเจอ"""
    if SITE_NOINDEX:                                   # ยกเว้นบอทของ Meta เฉพาะหน้านโยบาย + หน้าแรก: App Review ดึง URL เหล่านี้ไปตรวจ
        return PlainTextResponse(NOINDEX_ROBOTS, headers={"Cache-Control": "public, max-age=300"})
    b = _self_brand()
    if b:
        return PlainTextResponse(geo_content.robots_snippet(b, own_site=True, disallow=SELF_DISALLOW),
                                 headers={"Cache-Control": "public, max-age=86400"})
    return PlainTextResponse("User-agent: *\nAllow: /\n")


@app.api_route("/e/{key}/content.json", methods=["GET", "HEAD"])
def content_feed(key: str):
    """ฟีดคอนเทนต์ที่เผยแพร่แล้ว — ให้เว็บ dev ดึงไป render เองในสแตกตัวเอง"""
    brand = db.get_brand_by_embed_key(key)
    if not brand:
        return JSONResponse([], status_code=404)
    site = geo_content._site_url(brand)
    out = []
    for it in _published_items(brand):
        out.append({
            "id": it["id"], "title": it["title"], "lang": it["lang"],
            "url": f"{site}/geo/{it['id']}",
            "meta_title": it["meta_title"], "meta_desc": it["meta_desc"],
            "body_markdown": it["body_md"], "body_html": wp_client.md_to_html(it["body_md"]),
            "schema_json": it["schema_json"], "published_at": it["published_at"],
        })
    return JSONResponse(out, headers={"Cache-Control": "public, max-age=600", "Access-Control-Allow-Origin": "*"})


@app.get("/plugin/jor-ai-connector.zip")
def download_plugin():
    """แพ็กปลั๊กอิน WordPress Connector เป็น .zip ให้ติดตั้งได้เลย"""
    import io, zipfile
    root = BASE.parent / "wordpress-plugin"
    pkg = root / "jor-ai-connector"
    if not pkg.exists():
        return Response("plugin not found", status_code=404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(pkg.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(root))  # เก็บโฟลเดอร์ jor-ai-connector/ ไว้ในซิป
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="jor-ai-connector.zip"'})


# ---------- M4: SoV impact ----------
@app.get("/brands/{brand_id}/impact")
def brand_impact(request: Request, brand_id: int):
    brand = _brand_for(request, brand_id)
    if brand is None:
        return _redirect("/app")
    data = db.get_sov_impact(brand_id)
    return templates.TemplateResponse(
        request, "impact.html",
        {"brand": brand, "runs": data["runs"], "publishes": data["publishes"],
         "question_results": json.dumps(data["question_results"], ensure_ascii=False)},
    )


# ---------- admin (operator god-view) ----------
def _admin_ctx(error=None):
    tenants = db.list_all_tenants()
    all_brands = db.list_all_brands()
    # สรุปบริการเสริม (add-on ที่จ่าย+ยืนยันแล้ว) ต่อ tenant
    from collections import Counter
    addon_labels = {a["key"]: a["label"] for a in billing.ADDONS}
    _raw = {}
    for pay in db.list_confirmed_payments():
        if pay["plan"] not in billing.PLANS:  # เป็น add-on ไม่ใช่แผน
            _raw.setdefault(pay["tenant_id"], []).append(pay["plan"])
    addon_summary = {}
    for tid, keys in _raw.items():
        addon_summary[tid] = [f"{addon_labels.get(k, k)}{(' ×' + str(n)) if n > 1 else ''}"
                              for k, n in Counter(keys).items()]
    return {
        "tenants": tenants, "all_brands": all_brands, "plans": billing.PLANS, "error": error, "trial_days": billing.TRIAL_DAYS, "free_open": billing.free_open(), "agency_mode": agency_mode(),
        "pending_payments": db.list_pending_payments(),
        "addon_labels": addon_labels, "addon_summary": addon_summary,
        "stats": {
            "customers": sum(1 for t in tenants if not t["is_admin"]),
            "admins": sum(1 for t in tenants if t["is_admin"]),
            "brands": len(all_brands),
            "brands_run": sum(1 for b in all_brands if b["last_run_at"]),
        },
    }


@app.get("/admin/slip/{pid}")
def admin_slip(request: Request, pid: int):
    if not _is_admin(request):
        return _redirect("/login")
    pay = db.get_payment(pid)
    if not pay or not pay["slip_path"]:
        return Response("not found", status_code=404)
    return _slip_response(pay["slip_path"])


@app.post("/admin/payments/{pid}/confirm")
def admin_confirm_payment(request: Request, pid: int):
    if not _is_admin(request):
        return _redirect("/login")
    pay = db.get_payment(pid)
    if pay and pay["status"] == "pending":
        if pay["plan"] in billing.PLANS:        # แผน → เปิดให้อัตโนมัติ
            db.set_plan(pay["tenant_id"], pay["plan"])
            db.add_notification(pay["tenant_id"], f"✅ เปิดใช้แผน {_item_label(pay['plan'])} แล้ว — ขอบคุณที่ใช้บริการ", "/upgrade", "plan")
        else:                                   # add-on → ยืนยัน (admin ทำให้เองตามแพ็กเกจ)
            db.add_notification(pay["tenant_id"], f"✅ ยืนยันแพ็กเกจ {_item_label(pay['plan'])} แล้ว ทีมงานจะดำเนินการให้", "/app", "addon")
        db.confirm_payment(pid)
    return _redirect("/admin/payments")


@app.get("/admin/guide")
def admin_guide(request: Request):
    """คู่มือการใช้งานทุกโมดูล — สรุป ทำอะไร/ใครทำ/ทำเพื่ออะไร/ได้อะไร + ปุ่มเปิดวิดีโอบนหน้าจริง (?guide=1)"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_guide.html", {"guides": _guide.index()})


@app.post("/admin/tenants")
def admin_create_tenant(request: Request, email: str = Form(...), password: str = Form(...), name: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    if db.get_tenant_by_email(email):
        return templates.TemplateResponse(request, "admin_accounts.html", _admin_ctx(error=f"อีเมล {email} ถูกใช้แล้ว"))
    db.create_tenant(email, hash_pw(password), name, is_admin=False)
    return _redirect("/admin/accounts")


@app.post("/admin/tenants/{tid}/email")
def admin_set_email(request: Request, tid: int, email: str = Form(...)):
    """แก้อีเมลบัญชีลูกค้า/แอดมิน — บัญชีที่สร้างตอนตั้งระบบใช้ @geo.local ฯลฯ ซึ่งแคมเปญ/Autopilot ส่งไปแล้วไม่มีใครได้รับ"""
    if not _is_admin(request):
        return _redirect("/login")
    import re as _re
    e = (email or "").strip().lower()
    if not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        return _redirect("/admin/accounts?error=" + __import__("urllib.parse").parse.quote("รูปแบบอีเมลไม่ถูกต้อง"))
    if not db.set_email(tid, e):
        return _redirect("/admin/accounts?error=" + __import__("urllib.parse").parse.quote(f"อีเมล {e} ถูกใช้กับบัญชีอื่นแล้ว"))
    return _redirect("/admin/accounts")


@app.post("/admin/free-plan")
def admin_free_plan(request: Request, on: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    db.set_setting("free_plan_on", "1" if on else "0")
    return _redirect("/admin/accounts")


@app.post("/admin/agency-mode")
def admin_agency_mode(request: Request, on: str = Form("")):
    """เปิด = ลูกค้าดูผลอย่างเดียว ทีมตั้งค่า/ลงมือทำให้ · ปิด = ลูกค้าใช้เครื่องมือเองแบบ SaaS"""
    if not _is_admin(request):
        return _redirect("/login")
    db.set_setting("agency_mode", "1" if on else "0")
    return _redirect("/admin/accounts")


@app.post("/admin/tenants/{tid}/trial")
def admin_extend_trial(request: Request, tid: int, days: int = Form(14)):
    """ต่อเวลาทดลองใช้แผนฟรี — นับต่อจากวันหมดเดิม (หรือจากวันนี้ถ้าหมดไปแล้ว)"""
    import datetime as _dt
    if not _is_admin(request):
        return _redirect("/login")
    t = db.get_tenant(tid)
    if not t:
        return _redirect("/admin/accounts")
    tr = billing.trial(t)
    base = max(_dt.date.today(), _dt.date.fromisoformat(tr["ends"])) if tr.get("ends") else _dt.date.today()
    new = base + _dt.timedelta(days=max(1, min(90, int(days))))
    db.set_trial_until(tid, new.isoformat())
    db.add_notification(tid, f"ต่อเวลาทดลองใช้ฟรีถึง {new.strftime('%d/%m/')}{new.year + 543} แล้ว", "/upgrade", "plan")
    return _redirect("/admin/accounts")


@app.post("/admin/tenants/{tid}/self-serve")
def admin_set_self_serve(request: Request, tid: int, mode: str = Form("auto")):
    """โหมดเอเจนซี: บัญชีนี้ใช้แอปเอง (เอเจนซี/พันธมิตร) หรือทีมดูแลให้ (ดูผลอย่างเดียว) · auto = ตามแผน"""
    if not _is_admin(request):
        return _redirect("/login")
    db.set_tenant_self_serve(tid, {"self": True, "managed": False}.get(mode))
    return _redirect("/admin/accounts?notice=" + quote("อัปเดตการใช้งานของบัญชีแล้ว"))


@app.post("/admin/tenants/{tid}/plan")
def admin_set_plan(request: Request, tid: int, plan: str = Form(...)):
    if not _is_admin(request):
        return _redirect("/login")
    if plan in billing.PLANS:
        db.set_plan(tid, plan)
        db.add_notification(tid, f"แผนของคุณถูกตั้งเป็น {billing.PLANS[plan]['label']}", "/upgrade", "plan")
    return _redirect("/admin/accounts")


def _settings_ctx(request: Request, saved=False, error=None):
    ppid, ppname = _promptpay_config()
    from . import followup as _fu
    own = staff.is_owner(_staff_row(request))
    return {
        "followup_on": _fu.enabled(),
        "sms": sms.public_config(), "sms_balance": sms.balance() if sms.config() else "",
        "cs_on": (db.get_setting("cs_on") or "1") == "1",
        "ppid": ppid, "ppname": ppname,
        "qr": promptpay.qr_data_uri(ppid, 100) if ppid else None,
        "from_env": bool(not db.get_setting("promptpay_id") and os.getenv("PROMPTPAY_ID", "").strip()),
        # search backend (วัด SoV)
        "search_backend": (db.get_setting("search_backend") or os.getenv("GEO_SEARCH_BACKEND", "ddgs")).lower(),
        "serper_set": bool(db.get_setting("serper_key") or os.getenv("SERPER_API_KEY")),
        "brave_set": bool(db.get_setting("brave_key") or os.getenv("BRAVE_API_KEY")),
        "active_backend": geo_worker.active_backend(),
        # คีย์ AI ผู้ช่วย (วัดการมองเห็นจริง) — บอกแค่ว่าตั้งแล้วหรือยัง ไม่ส่งค่าออกไปหน้าเว็บ
        "ai_engines": ai_visibility.ENGINES,
        "ai_set": {e: bool(db.get_setting(spec["db_key"]) or os.getenv(spec["env"]))
                   for e, spec in ai_visibility.ENGINES.items()},
        "openrouter": ai_visibility.OPENROUTER,
        "or_set": bool(db.get_setting(ai_visibility.OPENROUTER["db_key"])
                       or os.getenv(ai_visibility.OPENROUTER["env"])),
        # รูปปิดกลางของคีย์ที่บันทึกไว้ (หัว 4 ท้าย 4) — ให้ยืนยันได้ว่าใส่ตัวไหน ไม่ส่งคีย์เต็มออกไป
        "ai_mask": {e: ai_visibility.stored_key_preview(spec) for e, spec in ai_visibility.ENGINES.items()},
        "or_mask": ai_visibility.stored_key_preview(ai_visibility.OPENROUTER),
        # Search Console — โชว์แค่อีเมล/โปรเจกต์ของบัญชีบริการ + ผลทดสอบตอนบันทึก ไม่ส่ง JSON กลับหน้าเว็บ
        "gsc_info": gsc.key_info(), "gsc_status": gsc.status(),
        # SerpApi (AI Overview / AI Mode) + PageSpeed key — โชว์แค่รูปปิดกลาง
        "serpapi": ai_serp.SPEC, "serpapi_set": ai_serp.available(), "serpapi_mask": ai_serp.key_preview(),
        "psi": pagespeed.SPEC, "psi_set": bool(pagespeed._key()), "psi_mask": pagespeed.key_preview(),
        # โมเดลต่องาน — ตอนนี้มีแค่ตัวคิดคำถาม (local | gemini)
        "llm_tasks": ai_client.TASKS, "llm_choices": ai_client.MODEL_CHOICES,
        "llm_status": {t: ai_client.task_status(t) for t in ai_client.TASKS},
        # เฟส 2: LINE OA + ข้อมูลบริษัทบนใบเสนอราคา/สัญญา
        "line_login": __import__("app.line_login", fromlist=["public_config"]).public_config(), "line_check": request.session.pop("line_login_check", None),
        "line": {**line_oa.public_config(), **({} if own else {"link_code": ""})},      # รหัสผูกเจ้าของ: ใครพิมพ์ในแชตก็สั่งงาน CEO ได้ → เห็นเฉพาะเจ้าของ
        "line_staff": line_oa.staff_view(_staff_row(request)["id"]) if own else None, "company": _company(), "public_base": _public_base(), "prospect": prospecting.public_config(),
        "pool": __import__("app.agent_pool", fromlist=["public_config"]).public_config(),
        "stripe": stripe_pay.public_config(), "art": __import__("app.brand_art", fromlist=["public_config"]).public_config(),
        "domain": {"saved": __import__("app.site_url", fromlist=["saved"]).saved(), "active": __import__("app.site_url", fromlist=["canonical"]).canonical(), "own": own,
                   "env_host": __import__("app.site_url", fromlist=["host_of"]).host_of(__import__("app.site_url", fromlist=["env_base"]).env_base())},
        "saved": saved, "error": error,
    }


def _c360_guard(request: Request):
    """stage 09: flag ปิด = 404 · ต้องเป็นทีมงาน (middleware ตรวจสิทธิ์รายหมวดแล้ว) → คืนแถวทีมงาน"""
    from fastapi import HTTPException
    from . import c360
    if not c360.enabled():
        raise HTTPException(status_code=404)
    t = getattr(request.state, "staff", None)
    if t is None:
        raise HTTPException(status_code=404)
    return t


@app.get("/admin/today")
def admin_today(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    t = _staff_row(request)                              # เปิดเสมอ ไม่ผูก flag customer360 (หน้าลูกค้า 360 ยังผูก)
    from . import c360
    return templates.TemplateResponse(request, "admin_today.html", {"sections": c360.today(t), "t": t, "role": staff.role_label(t),
                                                                     "scoped": c360.scoped(t), "now": db.now()[:16].replace("T", " ")})


@app.get("/admin/c360")
def admin_c360_search(request: Request, q: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    _c360_guard(request)
    from . import c360
    k = c360.account_key((q or "").strip())
    return _redirect(f"/admin/c360/{quote(k)}" if k else "/admin/today")


@app.get("/admin/c360/{key}")
def admin_c360(request: Request, key: str, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    t = _c360_guard(request)
    from . import c360, appointments as ap
    v = c360.view(c360.account_key(key), t)
    if v is None:                                          # ไม่มี หรือมองไม่เห็น — ตอบเหมือนกัน ไม่บอกว่ามีลีดนี้อยู่
        return templates.TemplateResponse(request, "admin_c360.html", {"v": None, "key": key, "notice": notice, "AP": ap}, status_code=404)
    return templates.TemplateResponse(request, "admin_c360.html", {"v": v, "key": v["key"], "notice": notice, "AP": ap, "t": t,
                                                                    "staff_list": [s_ for s_ in db.list_staff() if not s_["disabled"]]})


@app.post("/admin/c360/{key}/assign", dependencies=[Depends(_csrf.require_csrf)])
def admin_c360_assign(request: Request, key: str, lead_id: int = Form(0), owner: str = Form(""), expected: int = Form(0)):
    if not _is_admin(request):
        return _redirect("/login")
    t = _c360_guard(request)
    from . import c360
    lead = db.get_lead(lead_id)
    if not lead or c360.account_key(lead["domain"]) != c360.account_key(key) or not c360.lead_visible(t, lead):
        return _redirect(f"/admin/c360/{quote(key)}?notice={quote('ไม่พบลีดนี้')}")
    if owner == "me":
        new = t["id"]
    elif owner == "none":
        new = None
    elif owner.isdigit() and not c360.scoped(t) and any(s_["id"] == int(owner) and not s_["disabled"] for s_ in db.list_staff()):
        new = int(owner)                                   # ฝ่ายขายมอบหมายได้แค่ตัวเอง/ปล่อยคืน · หัวหน้าเลือกคนได้
    else:
        return _redirect(f"/admin/c360/{quote(key)}?notice={quote('มอบหมายแบบนี้ไม่ได้')}")
    if c360.scoped(t) and new is None and lead["owner_staff_id"] != t["id"]:
        return _redirect(f"/admin/c360/{quote(key)}?notice={quote('ปล่อยคืนได้เฉพาะลีดของตัวเอง')}")
    ok = c360.assign(lead_id, new, expected or None, request.session.get("email") or "staff")
    msg = "มอบหมายแล้ว" if ok else "มีคนเปลี่ยนผู้รับผิดชอบก่อนหน้า โหลดหน้าใหม่แล้วลองอีกครั้ง"
    return _redirect(f"/admin/c360/{quote(key)}?notice={quote(msg)}")


@app.get("/admin/staff/identity")
def admin_identity(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    _c360_guard(request)
    from . import c360
    return templates.TemplateResponse(request, "admin_identity.html", {"r": c360.identity_report()})


def _meet_ctx() -> dict:
    from . import meet
    return {"MT": meet, "meet_on": meet.flag_on(), "agent_meets": meet.agent_list()}


@app.post("/admin/appointments/switch", dependencies=[Depends(_csrf.require_csrf)])
def admin_appointments_switch(request: Request, on: str = Form("")):
    """เปิด/ปิดนัดชุดเดียวใน LINE (flag line_meet)"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import line_oa, meet
    if on == "1" and not line_oa.available():
        return _redirect("/admin/appointments?notice=" + quote("ยังเปิดไม่ได้: ตั้งค่า LINE OA ก่อน"))
    _flags.set_enabled(meet.FLAG, on == "1")
    return _redirect("/admin/appointments?notice=" + quote("เปิดนัดผ่าน LINE แล้ว ลูกค้าเลือกเวลาแล้วนัดสำเร็จทันที" if on == "1" else "ปิดนัดผ่าน LINE แล้ว นัดที่จองไว้ยังอยู่ แต่ระบบหยุดส่งการ์ดและตัวเตือนของทีม"))


@app.get("/admin/appointments")
def admin_appointments(request: Request, notice: str = "", saved: int = 0):
    """stage 06A-2: นัดคุยทั้งหมด (รอยืนยันก่อน) + ตั้งช่องเวลาที่เปิดให้ลูกค้าเลือก"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import appointments as ap, line_plan
    return templates.TemplateResponse(request, "admin_appointments.html", {
        "AP": ap, **_meet_ctx(), "rows": ap.list_upcoming(), "cfg": ap.config(), "preview": ap.slots(limit=8), "notice": notice, "saved": saved,
        "errors": {}, "flag_on": _flags.enabled("line_appointments"), "line_ready": line_plan.ready()})


@app.post("/admin/appointments/settings", dependencies=[Depends(_csrf.require_csrf)])
async def admin_appointments_settings(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    from . import appointments as ap, line_plan
    form = await request.form()
    c, err = ap.validate_config({**dict(form), "days": form.getlist("days")})
    if err:
        return templates.TemplateResponse(request, "admin_appointments.html", {
            "AP": ap, **_meet_ctx(), "rows": ap.list_upcoming(), "cfg": c, "preview": [], "notice": "", "saved": 0, "errors": err,
            "flag_on": _flags.enabled("line_appointments"), "line_ready": line_plan.ready()}, status_code=422)
    ap.save_config(c)
    return _redirect("/admin/appointments?saved=1")


@app.get("/admin/jobs")
def admin_jobs(request: Request, status: str = "", notice: str = ""):
    """stage 10: คิวงานถาวร — สถานะ งานที่ล้ม (dead-letter) จุดหยุด งบวันนี้ outbox ทดสอบ"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import jobs, ai_tests
    st = status if status in jobs.STATUS_LABEL else ""
    return templates.TemplateResponse(request, "admin_jobs.html", {
        "on": jobs.enabled(), "jobs": jobs.list_jobs(st or None, 100), "counts": jobs.counts(), "status": st, "J": jobs,
        "pauses": jobs.pauses(), "budget": jobs.budget_used("ai_usd"), "outbox": jobs.outbox_list(20), "notice": notice,
        "ai_live": ai_tests.live(), "est": ai_tests.estimate(),
        "schema": db.list_schema_versions()})


@app.post("/admin/jobs/{job_id}/retry", dependencies=[Depends(_csrf.require_csrf)])
def admin_job_retry(request: Request, job_id: int):
    if not _is_admin(request):
        return _redirect("/login")
    from . import jobs
    ok = jobs.retry(job_id)
    if ok:
        jobs.kick()
    return _redirect(f"/admin/jobs?notice={quote('สั่งงาน #%d ใหม่แล้ว' % job_id if ok else 'สั่งใหม่ได้เฉพาะงานที่ล้ม')}")


@app.post("/admin/jobs/{job_id}/cancel", dependencies=[Depends(_csrf.require_csrf)])
def admin_job_cancel(request: Request, job_id: int):
    if not _is_admin(request):
        return _redirect("/login")
    from . import jobs
    r = jobs.cancel(job_id, request.session.get("email") or "admin")
    msg = {"cancelled": "ยกเลิกแล้ว", "requested": "ขอให้หยุดแล้ว (งานกำลังทำอยู่ จะหยุดก่อนทำผลภายนอก)", "noop": "ยกเลิกไม่ได้ (เสร็จไปแล้ว)"}[r]
    return _redirect(f"/admin/jobs?notice={quote(f'งาน #{job_id}: {msg}')}")


@app.post("/admin/jobs/ai-live", dependencies=[Depends(_csrf.require_csrf)])
def admin_jobs_ai_live(request: Request, on: str = Form("")):
    """stage 04C: สวิตช์ทดสอบ AI แบบเสียเงิน (ค่าเริ่มต้นปิด) — มีผลกับเส้นทางคิวงานเท่านั้น"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import ai_tests
    ai_tests.set_live(on == "1")
    return _redirect(f"/admin/jobs?notice={quote('เปิดการทดสอบ AI แบบเสียเงินแล้ว' if on == '1' else 'ปิดการทดสอบ AI แบบเสียเงินแล้ว')}")


@app.post("/admin/jobs/pause", dependencies=[Depends(_csrf.require_csrf)])
def admin_jobs_pause(request: Request, scope: str = Form(""), key: str = Form(""), on: str = Form(""), reason: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import jobs
    if scope not in jobs.PAUSE_SCOPES or (scope == "workflow" and key not in jobs.HANDLERS) or (scope in ("channel", "account") and not key.strip()):
        return _redirect(f"/admin/jobs?notice={quote('จุดหยุดไม่ถูกต้อง')}")
    jobs.set_pause(scope, key.strip()[:80], on == "1", reason, request.session.get("email") or "admin")
    return _redirect(f"/admin/jobs?notice={quote(('หยุด' if on == '1' else 'เปิด') + ' ' + scope + ':' + (key or '*') + ' แล้ว')}")


@app.get("/admin/analytics")
def admin_analytics(request: Request, days: int = 30):
    """stage 08B: funnel ภายในจาก analytics_events (อ่านอย่างเดียว)"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    labels = {"audit_started": "เริ่มตรวจเว็บ", "audit_completed": "ตรวจเสร็จ (รวมบางส่วน/ล้ม)", "business_context_confirmed": "ยืนยันข้อมูลธุรกิจ",
              "evidence_opened": "เปิดดูหลักฐาน", "plan_requested": "ขอแผน", "booking_link_clicked": "กดคุยต่อใน LINE",
              "meeting_booked": "นัดคุยสำเร็จ"}
    return templates.TemplateResponse(request, "admin_analytics.html",
                                      {"f": _an.funnel(max(1, min(days, 365))), "labels": labels, "on": _an.enabled()})


@app.get("/admin/settings")
def admin_settings(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request))


@app.post("/admin/settings")
def admin_settings_save(request: Request, promptpay_id: str = Form(""), promptpay_name: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    raw = promptpay_id.strip().replace("-", "").replace(" ", "")
    # ตรวจรูปแบบ: เบอร์มือถือ 10 หลัก หรือเลขบัตรปชช./taxid 13 หลัก (ว่าง = ล้างค่า)
    if raw and not (raw.isdigit() and len(raw) in (10, 13)):
        return templates.TemplateResponse(request, "admin_settings.html",
            _settings_ctx(request, error="รูปแบบไม่ถูกต้อง — ใส่เบอร์พร้อมเพย์ 10 หลัก หรือเลขบัตรประชาชน/ภาษี 13 หลัก"))
    db.set_setting("promptpay_id", raw)
    db.set_setting("promptpay_name", promptpay_name.strip() or "เจอ.AI")
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/search")
def admin_settings_search(request: Request, search_backend: str = Form("ddgs"),
                          serper_key: str = Form(""), brave_key: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    if search_backend not in ("ddgs", "serper", "brave"):
        search_backend = "ddgs"
    db.set_setting("search_backend", search_backend)
    if serper_key.strip():           # เว้นว่าง = คงคีย์เดิม (ไม่ล้าง)
        db.set_setting("serper_key", serper_key.strip())
    if brave_key.strip():
        db.set_setting("brave_key", brave_key.strip())
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/ai")
def admin_settings_ai(request: Request, ai_key_openai: str = Form(""), ai_key_anthropic: str = Form(""),
                      ai_key_pplx: str = Form(""), ai_key_gemini: str = Form(""),
                      ai_key_openrouter: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    # เว้นว่าง = คงคีย์เดิม (ไม่ล้าง) — แบบเดียวกับ serper/brave
    for k, v in (("ai_key_openai", ai_key_openai), ("ai_key_anthropic", ai_key_anthropic),
                 ("ai_key_pplx", ai_key_pplx), ("ai_key_gemini", ai_key_gemini),
                 ("ai_key_openrouter", ai_key_openrouter)):
        if v.strip():
            db.set_setting(k, v.strip())
    _AI_LIVE["ts"] = 0.0          # ข้อความโฆษณาบน landing อ้างอิงเจ้าที่มีคีย์ — ให้สะท้อนคีย์ใหม่ทันที
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/gsc")
def admin_settings_gsc(request: Request, gsc_json: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    if not gsc_json.strip():
        return templates.TemplateResponse(request, "admin_settings.html",
            _settings_ctx(request, error="ยังไม่ได้วาง service account JSON"))
    # ทดสอบจริงก่อนเก็บ (ขอ token + ดึง property) — คีย์ที่ใช้ไม่ได้จะไม่ทับของเดิม
    r = gsc.save_key(gsc_json)
    if not r["ok"]:
        return templates.TemplateResponse(request, "admin_settings.html",
            _settings_ctx(request, error="Search Console: " + r["msg"]))
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/serp")
def admin_settings_serp(request: Request, serpapi_key: str = Form(""), pagespeed_key: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    for k, v in (("serpapi_key", serpapi_key), ("pagespeed_key", pagespeed_key)):
        if v.strip():                           # เว้นว่าง = คงคีย์เดิม
            db.set_setting(k, v.strip())
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/llm")
def admin_settings_llm(request: Request, task: str = Form(""), model: str = Form("local")):
    """เลือกโมเดลต่องาน — ค่าอยู่ใน settings llm_<task> มีผลทันทีกับทั้งปุ่มสร้างคำถามและการเติมคำถามอัตโนมัติ"""
    if not _is_admin(request):
        return _redirect("/login")
    if task in ai_client.TASKS and model in dict(ai_client.MODEL_CHOICES):
        db.set_setting(f"llm_{task}", model)
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/line")
def admin_settings_line(request: Request, token: str = Form(""), secret: str = Form(""), unlink: str = Form(""), bot_name: str = Form(""),
                        oa_id: str | None = Form(None), owner_uid: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    if owner_uid.strip() and (not staff.is_owner(_staff_row(request)) or not line_oa.set_owner_by_id(owner_uid)):
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="ผูกเจ้าของไม่สำเร็จ: ต้องเป็นบัญชีเจ้าของ และ User ID ต้องขึ้นต้นด้วย U ตามด้วยอักขระ 32 ตัว"))
    if unlink and not staff.is_owner(_staff_row(request)):
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="ยกเลิกการผูกเจ้าของได้เฉพาะเจ้าของ"))
    if unlink:
        db.set_setting("line_owner_user_id", "")
    else:
        line_oa.save_config(token, secret)
        db.set_setting("line_bot_name", bot_name.strip()[:60])
        if oa_id is not None and not line_oa.save_oa_id(oa_id):
            return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="LINE ID ของ OA ต้องเป็นแบบ @jorai (ตัวอักษรอังกฤษ ตัวเลข . _ -)"))
        if not db.get_setting("line_oa_id") and line_oa.available() and not line_oa.send_only():
            line_oa.fetch_basic_id(force=True)            # ใช้ OA ที่เชื่อมอยู่: ถาม LINE ID จาก LINE ให้เลย (อ่านอย่างเดียว)
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/line-staff", dependencies=[Depends(_csrf.require_csrf)])
def admin_settings_line_staff(request: Request, tid: int = Form(...), act: str = Form("add"), uid: str = Form("")):
    """ทีมงานที่รับแจ้งเตือนทาง LINE เพิ่มจากเจ้าของ — เพิ่ม/เอาออก (เจ้าของเท่านั้น)"""
    if not _is_admin(request):
        return _redirect("/login")
    if not staff.is_owner(_staff_row(request)):
        err = "เพิ่มหรือเอาผู้รับแจ้งเตือนออกได้เฉพาะเจ้าของ"
    elif act == "remove":
        line_oa.unlink_staff(tid); err = ""
    else:
        err = line_oa.invite_staff(tid, uid)
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=not err, error=err or None))


@app.get("/admin/line/cards")
def admin_line_cards(request: Request, notice: str = "", err: str = ""):
    """แกลเลอรีการ์ด LINE: แม่แบบ T1–T8 ข้อมูลสมมติ + ปุ่มส่งเข้า LINE ของคนที่กด"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import deal_line, line_cards, line_preview, renew_line, team_line
    cards = [{**g, "html": line_preview.render(g["message"]), "alt": g["message"]["altText"]} for g in line_cards.gallery()]
    return templates.TemplateResponse(request, "admin_line_cards.html", {"cards": cards, "to": line_cards.my_line(_staff_row(request)), "notice": notice[:200], "err": err[:200],
                                                                       "sandbox": line_oa.send_only(), "deal_on": deal_line.flag_on(), "renew_on": renew_line.flag_on(), "agent_on": team_line.flag_on(), "can_switch": staff.can(_staff_row(request), "settings", "edit")})


@app.post("/admin/line/cards/switch", dependencies=[Depends(_csrf.require_csrf)])
def admin_line_cards_switch(request: Request, on: str = Form(""), what: str = Form("deal")):
    """เปิด/ปิดชุดการ์ด: deal = ใบเสนอราคาถึงเริ่มงาน (line_deal) · renew = บิลและต่ออายุ (line_renew) · agent = ตัวแทนและหัวหน้าทีม (line_agent)"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import deal_line, renew_line, team_line
    if on == "1" and not line_oa.available():
        return _redirect("/admin/line/cards?err=" + quote("ยังเปิดไม่ได้: ตั้งค่า LINE OA ก่อน"))
    if what == "agent":
        team_line.switch(on == "1")
        return _redirect("/admin/line/cards?notice=" + quote("เปิดแล้ว ตัวแทนและหัวหน้าทีมได้แจ้งเตือนใน LINE ตั้งแต่ตอนนี้" if on == "1" else "ปิดแล้ว ตัวแทนได้เฉพาะแจ้งเตือนชุดเดิม"))
    if what == "renew":
        renew_line.switch(on == "1")
        return _redirect("/admin/line/cards?notice=" + quote("เปิดแล้ว บิล การต่ออายุ และสถานะบริการต่อจากนี้ส่งเป็นการ์ดใน LINE ด้วย" if on == "1" else "ปิดแล้ว บิลและการต่ออายุกลับไปส่งทางอีเมลอย่างเดียว"))
    deal_line.switch(on == "1")
    return _redirect("/admin/line/cards?notice=" + quote("เปิดแล้ว ใบเสนอราคาและเรื่องชำระเงินต่อจากนี้ส่งเป็นการ์ดใน LINE" if on == "1" else "ปิดแล้ว ใบเสนอราคากลับไปส่งเป็นข้อความแบบเดิม"))


@app.get("/admin/line/menu")
def admin_line_menu(request: Request, notice: str = "", err: str = ""):
    """เมนูล่างในแชต LINE 6 แบบ: ดูรูป ลองใน LINE ของตัวเอง แล้วเปิดใช้"""
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import line_cards, line_menu
    me = _staff_row(request)
    return templates.TemplateResponse(request, "admin_line_menu.html", {"m": line_menu.view(line_cards.my_line(me)), "notice": notice[:200], "err": err[:200],
                                                                      "can_switch": staff.can(me, "settings", "edit")})


@app.post("/admin/line/menu/{act}", dependencies=[Depends(_csrf.require_csrf)])
def admin_line_menu_do(request: Request, act: str, on: str = Form(""), key: str = Form("")):
    """switch = เปิด/ปิดให้ทุกคน · resync = ตั้งใหม่ให้ทุกคน · try = ลองใน LINE ของคนที่กด (key ว่าง = เลิกลอง)"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import line_cards, line_menu
    back = lambda ok, msg: _redirect(f"/admin/line/menu?{'notice' if ok else 'err'}={quote(msg)}")
    if act == "try":
        uid = line_cards.my_line(_staff_row(request))
        return back(*(line_menu.try_mine(uid, key) if key else line_menu.try_end(uid)))
    if act == "switch":
        e = line_menu.switch(on == "1")
        return back(not e, e or ("เปิดแล้ว ทุกคนเห็นเมนูตามสถานะของตัวเอง และเปลี่ยนให้เองภายใน 1 นาทีเมื่อสถานะเปลี่ยน" if on == "1" else "ปิดแล้ว แชตกลับไปใช้เมนูที่ตั้งใน LINE OA Manager (ถ้ามี)"))
    if act == "resync":
        e = line_menu.resync()
        return back(not e, e or "ตั้งเมนูให้ทุกคนใหม่แล้ว")
    return _redirect("/admin/line/menu")


@app.post("/admin/line/cards/{key}/send", dependencies=[Depends(_csrf.require_csrf)])
def admin_line_cards_send(request: Request, key: str):
    if not _is_admin(request):
        return _redirect("/login")
    from . import line_cards
    ok, msg = line_cards.send_sample(key, _staff_row(request))
    return _redirect(f"/admin/line/cards?{'notice' if ok else 'err'}={quote(msg)}#c-{key if ok else ''}")


@app.post("/admin/settings/line-scan-sample", dependencies=[Depends(_csrf.require_csrf)])
def admin_settings_line_scan_sample(request: Request):
    """ส่งการ์ดตัวอย่าง 3 ใบ (ต้อนรับ · รายงาน · รับเรื่อง) เข้า LINE เจ้าของ ให้เห็นหน้าตาจริงในแชต"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import line_scan
    msg = line_scan.send_samples()
    ok = msg.startswith("ส่งการ์ดตัวอย่าง")
    ctx = _settings_ctx(request, saved=False, error=None if ok else msg)
    ctx["scan_msg"] = msg
    return templates.TemplateResponse(request, "admin_settings.html", ctx)


@app.post("/admin/settings/prospect")
def admin_settings_prospect(request: Request, segments: str = Form(""), daily: str = Form("10"), enabled: str = Form(""), followup_on: str = Form(""), cs_on: str = Form(""),
                            maps: str = Form(""), pool_on: str = Form(""), pool_daily: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    prospecting.save_config(segments, daily, bool(enabled), maps=bool(maps) if prospecting.maps_available() else None)
    from . import agent_pool as _pool
    _pool.save_config(bool(pool_on), pool_daily)
    from . import followup as _fu
    _fu.set_enabled(bool(followup_on))
    from . import success as _cs
    _cs.set_enabled(bool(cs_on))
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/prospect/run")
def admin_prospect_run(request: Request, limit: str = Form("")):
    """หาลูกค้าตอนนี้ — รันเบื้องหลัง (ตรวจเว็บละราวครึ่งนาที) แล้วดูผลที่หน้าลูกค้าเป้าหมาย"""
    if not _is_admin(request):
        return _redirect("/login")
    try:
        n = int(limit or 0) or None
    except ValueError:
        n = None
    pipeline._spawn(lambda: prospecting.run(n))
    return _redirect("/admin/leads?notice=เริ่มหาลูกค้าแล้ว ใช้เวลาราวครึ่งนาทีต่อเว็บ รีเฟรชหน้านี้สักครู่ · ข้อเสนอทักจะไปรอที่หน้าการตัดสินใจ")


@app.post("/admin/leads/{lead_id}/contact")
def admin_lead_contact(request: Request, lead_id: int, name: str = Form(""), email: str = Form(""), contact: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    import re as _re
    e = email.strip().lower()
    if e and not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        return _redirect(f"/admin/leads/{lead_id}?notice=รูปแบบอีเมลไม่ถูกต้อง")
    old = db.get_lead(lead_id)
    db.update_lead(lead_id, name=name.strip()[:120] or None, email=e[:160] or None, contact=contact.strip()[:160] or None,
                   **({"email_src": "manual" if e else None} if old and (e or None) != (old["email"] or None) else {}))   # คนกรอกเอง = ไม่ใช่อีเมลเดา
    db.add_lead_event(lead_id, "note", f"แก้ช่องทางติดต่อ: {e or '—'} · {contact.strip() or '—'}", request.session.get("email") or "admin")
    return _redirect(f"/admin/leads/{lead_id}?notice=บันทึกช่องทางติดต่อแล้ว")


def _marketing_ctx(request: Request, notice: str = "", error: str = ""):
    sb = marketing.self_brand()
    posts = []
    for x in db.list_posts(60):
        d = dict(x)
        d["channel_label"] = marketing.CHANNELS.get(d["channel"], d["channel"])
        d["kind_label"] = marketing.POST_KINDS.get(d["kind"], d["kind"])
        posts.append(d)
    brands = [dict(b) for b in db.list_all_brands() if not (sb and b["id"] == sb["id"])]
    drafts = [i for i in (db.list_content(sb["id"]) if sb else []) if i["status"] == "draft"]
    return {"cfg": marketing.public_config(), "posts": posts, "brands": brands, "self_brand": dict(sb) if sb else None,
            "self_drafts": len(drafts), "attr7": marketing.attribution(7), "attr28": marketing.attribution(28),
            "gate": execs.auto_gate("post"), "notice": notice, "error": error, "base": _public_base()}


@app.get("/admin/marketing")
def admin_marketing(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_marketing.html", _marketing_ctx(request, notice))


@app.post("/admin/marketing/settings")
def admin_marketing_settings(request: Request, enabled: str = Form(""), weekly: str = Form("3"), line: str = Form(""),
                             fb_page_id: str = Form(""), fb_token: str = Form(""), fb_app_id: str = Form(""), fb_app_secret: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    note = marketing.save_config(bool(enabled), weekly, bool(line), fb_page_id, fb_token, fb_app_id, fb_app_secret)
    return _redirect(f"/admin/marketing?notice={note}")


@app.post("/admin/marketing/run")
def admin_marketing_run(request: Request):
    """รันรอบ CMO ตอนนี้ (เบื้องหลัง: เผยแพร่ร่างที่ผ่าน QA · เสนอโพสต์ · เคสศึกษา)"""
    if not _is_admin(request):
        return _redirect("/login")
    pipeline._spawn(lambda: marketing.run())
    return _redirect("/admin/marketing?notice=เริ่มรอบการตลาดแล้ว รีเฟรชหน้านี้สักครู่ · โพสต์ที่เสนอจะไปรอที่หน้าการตัดสินใจ (หรือโพสต์เองถ้าเปิดโหมดตัดสินเอง)")


@app.post("/admin/marketing/fb-test")
def admin_marketing_fb_test(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    return _redirect(f"/admin/marketing?notice=Facebook: {marketing.fb_test_post()}")


@app.post("/admin/marketing/brand/{brand_id}/case-study")
def admin_marketing_case_study(request: Request, brand_id: int, ok: str = Form("0")):
    if not _is_admin(request):
        return _redirect("/login")
    db.set_brand_case_study(brand_id, ok == "1")
    return _redirect("/admin/marketing?notice=อัปเดตการอนุญาตใช้ชื่อในเคสศึกษาแล้ว")


def _skills_ctx(request: Request, notice: str = "", error: str = "", edit: str = ""):
    items = skills.summary()
    for it in items:
        it["text"] = skills.load(it["name"])
    return {"skills": items, "edit": edit, "mandate": execs.MANDATE.as_dict(), "mandate_default": execs.MANDATE_DEFAULT,
            "mandate_label": execs.MANDATE_LABEL, "task_skill": skills.TASK_SKILL, "tasks": ai_client.TASKS, "notice": notice, "error": error}


@app.get("/admin/skills")
def admin_skills(request: Request, notice: str = "", edit: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_skills.html", _skills_ctx(request, notice, edit=edit))


@app.post("/admin/skills/mandate")
async def admin_skills_mandate(request: Request):
    """แก้กรอบอำนาจทุกช่องที่มีในตาราง (ส่วนลด วงเงิน คืนเงิน เพดาน AI กำไรขั้นต่ำ ส่วนลดรายปี …) — มีผลทันที · บันทึกเป็นการตัดสินใจของบอร์ด"""
    if not _is_admin(request):
        return _redirect("/login")
    form = await request.form()
    changed = []
    for key in execs.MANDATE_DEFAULT:                    # อ่านทุกช่องของกรอบอำนาจ — ช่องที่เพิ่มทีหลังไม่ตกหล่น
        val = str(form.get(key) or "")
        if val.strip() == "":
            continue
        try:
            old_v = execs.MANDATE[key]
            execs.set_mandate(key, val)
            if execs.MANDATE[key] != old_v:
                changed.append(f"{execs.MANDATE_LABEL[key]}: {old_v} → {execs.MANDATE[key]}")
        except ValueError as e:
            return _redirect(f"/admin/skills?notice=ค่าไม่ถูกต้อง ({execs.MANDATE_LABEL.get(key, key)}): {e}")
    if changed:
        db.add_decision("ceo", "digest", "บอร์ดแก้กรอบอำนาจ", "\n".join(changed), {"mandate": execs.MANDATE.as_dict()}, status="auto")
    return _redirect("/admin/skills?notice=" + ("แก้กรอบอำนาจแล้ว: " + " · ".join(changed) if changed else "ไม่มีค่าที่เปลี่ยน"))


@app.post("/admin/skills/{name}/reset")
def admin_skill_reset(request: Request, name: str):
    if not _is_admin(request):
        return _redirect("/login")
    if name in skills.AGENTS:
        skills.reset(name)
    return _redirect(f"/admin/skills?notice=คืนค่าเริ่มต้นของทักษะ {skills.AGENTS.get(name, name)} แล้ว")


@app.post("/admin/skills/{name}")
def admin_skill_save(request: Request, name: str, text: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    try:
        skills.save(name, text)
    except ValueError as e:
        return _redirect(f"/admin/skills?notice={e}")
    return _redirect(f"/admin/skills?notice=บันทึกทักษะ {skills.AGENTS.get(name, name)} แล้ว มีผลกับงานถัดไปทันที")


@app.post("/admin/settings/stripe")
def admin_settings_stripe(request: Request, secret: str = Form(""), whsec: str = Form(""), catalog_live: str = Form("")):
    """บันทึกคีย์ · ถ้าใส่ secret key แล้วยังไม่มี webhook secret → ตั้ง webhook ให้เองทันที"""
    if not _is_admin(request):
        return _redirect("/login")
    stripe_pay.save_config(secret, whsec)
    db.set_setting("stripe_catalog_live", "1" if catalog_live == "1" else "")   # ใบแคตตาล็อกจ่ายบัตรในโหมด live (test เปิดเสมอ)
    error = None
    if stripe_pay.available() and not stripe_pay.webhook_secret():
        try:
            stripe_pay.ensure_webhook(_public_base())
        except Exception as e:
            error = f"บันทึกคีย์แล้ว แต่ตั้ง webhook อัตโนมัติไม่สำเร็จ: {redact(e)[:160]} — กด \"ตั้ง webhook ให้อัตโนมัติ\" อีกครั้ง หรือสร้างเองใน Dashboard"
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=not error, error=error))


@app.post("/admin/settings/stripe/webhook")
def admin_settings_stripe_webhook(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    try:
        note = stripe_pay.ensure_webhook(_public_base())
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True) | {"stripe_note": note})
    except Exception as e:
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error=f"ตั้ง webhook ไม่สำเร็จ: {redact(e)[:160]}"))


@app.post("/admin/settings/domain", dependencies=[Depends(_csrf.require_csrf)])
def admin_settings_domain(request: Request, domain: str = Form("")):
    """โดเมนหลักของระบบ — เจ้าของเท่านั้น (เปลี่ยนแล้วลิงก์ทุกจุดและการพาจากโดเมนเดิมเปลี่ยนตาม)"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import site_url
    if not staff.is_owner(_staff_row(request)):
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="เปลี่ยนโดเมนได้เฉพาะเจ้าของ"))
    note = site_url.save(domain)
    if note.startswith("ใส่แค่"):
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error=f"ยังไม่ได้บันทึก · {note}"))
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/company")
def admin_settings_company(request: Request, name: str = Form(""), address: str = Form(""), tax_id: str = Form(""),
                           signer: str = Form(""), contract_reviewed: str = Form(""), phone: str = Form(""), email: str = Form(""),
                           branch: str = Form(""), vat: str = Form(""), name_en: str = Form(""), address_en: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import accounting
    tax_digits = "".join(ch for ch in tax_id if ch.isdigit())
    bad = ("เลขประจำตัวผู้เสียภาษีของบริษัทไม่ถูกต้อง (13 หลัก)" if tax_digits and not accounting.valid_tax_id(tax_digits)
           else "เปิด VAT ต้องใส่เลขประจำตัวผู้เสียภาษี 13 หลักก่อน" if vat and not tax_digits else "")
    if bad:                                                                          # ยังไม่บันทึก แต่คืนค่าที่พิมพ์ไว้ให้แก้ต่อ
        ctx = _settings_ctx(request, error=f"ยังไม่ได้บันทึก · {bad}")
        ctx["company"] = {**ctx["company"], "unsaved": True, "name": name, "address": address, "tax_id": tax_id, "branch": branch, "vat": bool(vat), "phone": phone,
                          "email": email, "signer": signer, "contract_reviewed": bool(contract_reviewed), "name_en": name_en, "address_en": address_en}
        return templates.TemplateResponse(request, "admin_settings.html", ctx)
    tax_id = tax_digits
    db.set_setting("company_branch", branch.strip()[:60] or "สำนักงานใหญ่")
    db.set_setting("company_vat", "1" if vat else "0")
    db.set_setting("company_name", name.strip()[:160])
    db.set_setting("company_address", address.strip()[:300])
    db.set_setting("company_name_en", name_en.strip()[:160])
    db.set_setting("company_address_en", address_en.strip()[:300])
    db.set_setting("company_tax_id", tax_id.strip()[:20])
    db.set_setting("company_signer", signer.strip()[:160])
    db.set_setting("company_phone", phone.strip()[:40])                 # ท้ายอีเมลถึงลูกค้า
    db.set_setting("company_email", email.strip()[:120])
    db.set_setting("contract_reviewed", "1" if contract_reviewed else "0")
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/company/signature", dependencies=[Depends(_csrf.require_csrf)])
async def admin_settings_signature(request: Request, signature: UploadFile = File(None), remove: str = Form("")):
    """ลายเซ็น/ตราบริษัทสำหรับใบเสนอราคา PDF แบบบริษัท — เก็บเป็น data URI (Gotenberg ไม่มีเน็ต ต้องฝังในเอกสาร)"""
    if not _is_admin(request):
        return _redirect("/login")
    import base64
    if remove:
        db.set_setting("company_signature", "")
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))
    data = await signature.read() if signature is not None else b""
    if not data:
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="เลือกไฟล์ลายเซ็นก่อน"))
    if len(data) > 300 * 1024:
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="ไฟล์ลายเซ็นใหญ่เกิน 300 KB"))
    mime = "image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else ("image/jpeg" if data.startswith(b"\xff\xd8\xff") else "")
    if not mime:
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, error="รองรับเฉพาะ PNG หรือ JPG"))
    db.set_setting("company_signature", f"data:{mime};base64," + base64.b64encode(data).decode())
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


# ---------- อีเมล: SMTP + แคมเปญ ----------
def _email_ctx(request: Request, notice=None):
    import datetime as _dt
    tenants = [dict(t) for t in db.list_all_tenants()]
    brands = [dict(b) for b in db.list_all_brands()]
    camps = db.list_campaigns()
    me = db.get_tenant(_tid(request))
    return {
        "smtp": mailer.public_config(), "me_email": me["email"] if me else "",
        "campaigns": camps, "labels": {c["id"]: campaigns.audience_label(c["audience"], tenants, brands) for c in camps},
        "tenants": tenants, "brands": brands, "schedules": campaigns.SCHEDULES, "placeholders": campaigns.PLACEHOLDERS,
        "default_subject": campaigns.DEFAULT_SUBJECT, "default_body": campaigns.DEFAULT_BODY,
        "default_first_at": (_dt.datetime.now() + _dt.timedelta(days=1)).replace(hour=8, minute=0).strftime("%Y-%m-%dT%H:%M"),
        "log": db.list_email_log(30), "notice": notice,
    }


@app.get("/admin/email")
def admin_email(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_email.html", _email_ctx(request))


@app.post("/admin/email/smtp")
def admin_email_smtp(request: Request, host: str = Form(""), port: str = Form(""), user: str = Form(""), password: str = Form(""),
                     from_: str = Form(""), from_name: str = Form(""), tls: str = Form("starttls")):
    if not _is_admin(request):
        return _redirect("/login")
    mailer.save_config(host, port, user, password, from_, from_name, tls)
    return templates.TemplateResponse(request, "admin_email.html", _email_ctx(request, {"ok": True, "msg": "บันทึก SMTP แล้ว — กด \"ส่งอีเมลทดสอบ\" เพื่อยืนยันว่าส่งออกได้จริง"}))


@app.post("/admin/email/test")
def admin_email_test(request: Request, host: str = Form(""), port: str = Form(""), user: str = Form(""), password: str = Form(""),
                     from_: str = Form(""), from_name: str = Form(""), tls: str = Form("starttls"), test_to: str = Form("")):
    """บันทึกค่าที่กรอกไว้ก่อน แล้วส่งทดสอบถึงที่อยู่ที่กรอก (ดีฟอลต์ = อีเมลแอดมินที่ล็อกอิน) — รู้ทันทีว่า host/port/รหัส/โดเมนผู้ส่งถูก"""
    if not _is_admin(request):
        return _redirect("/login")
    mailer.save_config(host, port, user, password, from_, from_name, tls)
    me = db.get_tenant(_tid(request))
    to = (test_to or "").strip() or me["email"]
    try:
        mailer.send(to, "ทดสอบ SMTP จาก เจอ.AI",
                    mailer.wrap_html("SMTP ใช้งานได้", "<p>ถ้าคุณได้รับอีเมลนี้ แปลว่าการตั้งค่า SMTP ถูกต้อง แคมเปญและ Autopilot จะส่งรายงานผ่านช่องทางนี้</p>",
                                     f"ส่งจาก {_public_base()}/admin/email"))
        notice = {"ok": True, "msg": f"ส่งอีเมลทดสอบถึง {to} แล้ว — เช็คกล่องจดหมาย (และ Spam)"}
        db.add_email_log(None, me["id"], to, None, True, "")
    except Exception as e:
        notice = {"ok": False, "msg": f"ส่งไม่สำเร็จ: {type(e).__name__}: {redact(e)[:200]}"}
    return templates.TemplateResponse(request, "admin_email.html", _email_ctx(request, notice))


@app.post("/admin/email/campaigns")
def admin_email_create(request: Request, name: str = Form(...), subject: str = Form(...), body_md: str = Form(...),
                       audience: str = Form("all"), schedule: str = Form("monthly"), first_at: str = Form(""), attach_report: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    import datetime as _dt
    try:
        nxt = _dt.datetime.fromisoformat(first_at).isoformat(timespec="seconds")
    except Exception:
        nxt = (_dt.datetime.now() + _dt.timedelta(minutes=5)).isoformat(timespec="seconds")
    if schedule not in campaigns.SCHEDULES:
        schedule = "monthly"
    db.create_campaign(name.strip()[:120], subject.strip()[:200], body_md.strip()[:8000], audience.strip()[:40], schedule, bool(attach_report), nxt)
    return _redirect("/admin/email")


@app.post("/admin/email/campaigns/{cid}/send")
def admin_email_send_now(request: Request, cid: int):
    if not _is_admin(request):
        return _redirect("/login")
    camp = db.get_campaign(cid)
    if not camp:
        return _redirect("/admin/email")
    res = campaigns.send_campaign(dict(camp), _public_base())
    msg = f"ส่ง \"{res['campaign']}\" แล้ว {res['sent']}/{res['recipients']} ฉบับ" + (f" · ล้ม {res['failed']}: {'; '.join(res['errors'])}" if res["failed"] else "") \
          + (f" · รอบถัดไป {res['next_at'].replace('T', ' ')}" if res.get("next_at") else " · แคมเปญครั้งเดียว — จบแล้ว")
    return templates.TemplateResponse(request, "admin_email.html", _email_ctx(request, {"ok": res["failed"] == 0, "msg": msg}))


@app.post("/admin/email/campaigns/{cid}/pause")
def admin_email_pause(request: Request, cid: int):
    if _is_admin(request):
        db.set_campaign_status(cid, "paused")
    return _redirect("/admin/email")


@app.post("/admin/email/campaigns/{cid}/resume")
def admin_email_resume(request: Request, cid: int):
    if _is_admin(request):
        db.set_campaign_status(cid, "active")
    return _redirect("/admin/email")


@app.post("/admin/email/campaigns/{cid}/delete")
def admin_email_delete(request: Request, cid: int):
    if _is_admin(request):
        db.delete_campaign(cid)
    return _redirect("/admin/email")


@app.get("/admin/contacts")
def admin_contacts(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_contacts.html", {"contacts": db.list_contacts()})


@app.post("/admin/contacts/{cid}/handled")
def admin_contact_handled(request: Request, cid: int):
    if not _is_admin(request):
        return _redirect("/login")
    db.set_contact_status(cid, "handled")
    return _redirect("/admin/contacts")


# ---------- ออฟฟิศเอเจนต์: ภาพ 3D ของทีมที่ขยับตามงานจริง (เจ้าของดู หรือเปิดค้างบนทีวีด้วย ?tv=1) ----------
@app.get("/admin/office")
def admin_office(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_office.html", {"actors": office.ACTORS})


@app.get("/admin/office/pending.json")
def admin_office_pending(request: Request):
    """ถาดเรื่องรออนุมัติในออฟฟิศ: เรื่องที่เสนอไว้ทั้งหมด พร้อมข้อเสนอให้อ่านและกดอนุมัติได้เลย"""
    if not _is_admin(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    out = []
    for d in db.list_decisions("proposed", 100):
        try:
            pl = json.loads(d["payload_json"] or "{}")
        except Exception:
            pl = {}
        lead = db.get_lead(d["lead_id"]) if d["lead_id"] else None
        out.append({"id": d["id"], "agent": execs.AGENTS.get(d["agent"], d["agent"]), "kind": d["kind"], "kind_th": execs.KINDS.get(d["kind"], d["kind"]),
                    "title": d["title"], "proposal": (d["proposal"] or "")[:1500], "at": d["created_at"], "escalate": bool(pl.get("escalate")),
                    "risky": bool(pl.get("risky_email")), "money": d["kind"] == "payment",
                    "lead_id": d["lead_id"], "domain": lead["domain"] if lead else ""})
    return JSONResponse({"items": out}, headers={"Cache-Control": "no-store"})


@app.get("/admin/office/state.json")
def admin_office_state(request: Request):
    if not _is_admin(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return JSONResponse(office.state(), headers={"Cache-Control": "no-store"})


@app.post("/admin/leads/{lead_id}/deep")
def admin_lead_deep(request: Request, lead_id: int, ai: str = Form("")):
    """แอดมินสั่งรายงานเต็ม: ชั้น 1 ใหม่ หรือวัด AI 20 คำถาม (ไม่นับเพดานต่อวัน เพราะคนตัดสินใจเอง)"""
    if not _is_admin(request):
        return _redirect("/login")
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/leads")
    if ai:
        st = deep_audit.start(lead_id, ai=True, force_ai=True, reason="staff")
        note = "เริ่มถาม AI 20 คำถามแล้ว (ราว 3 นาที ≈ ฿40)" if st == "started" else "กำลังทำอยู่แล้ว"
    else:
        db.update_lead(lead_id, deep_json=None)
        st = deep_audit.start(lead_id)
        note = "เริ่มไต่เว็บใหม่แล้ว (ราว 2 นาที)" if st == "started" else "กำลังทำอยู่แล้ว"
    return _redirect(f"/admin/leads/{lead_id}?notice={note}")


# ---------- ฝ่ายพันธมิตร ----------
def _partner_public_ctx(**kw) -> dict:
    from . import partners
    return {"pct": partners.pct(), "months": partners.months(), "cookie_days": partners.COOKIE_DAYS, "error": "", "done": False,
            "form": {}, "plans": billing.PLANS, **kw}


@app.get("/partners")
def partners_page(request: Request, src: str = ""):
    return templates.TemplateResponse(request, "partners.html", _partner_public_ctx(src=_src(src)))


@app.post("/partners")
def partners_apply(request: Request, name: str = Form(""), company: str = Form(""), email: str = Form(""), phone: str = Form(""),
                   website: str = Form(""), clients: str = Form(""), agree: str = Form(""), src: str = Form(""), hp: str = Form("")):
    from . import partners
    form = {"name": name, "company": company, "email": email, "phone": phone, "website": website, "clients": clients}
    if hp.strip():
        return _redirect("/partners")
    if not agree:
        return templates.TemplateResponse(request, "partners.html", _partner_public_ctx(error="ติ๊กยอมรับกติกาพันธมิตรก่อน", form=form))
    err, _ = partners.apply(name, company, email, phone, website, clients, src=_src(src), lang=_i18n.lang_of(request))
    if err:
        return templates.TemplateResponse(request, "partners.html", _partner_public_ctx(error=err, form=form))
    return templates.TemplateResponse(request, "partners.html", _partner_public_ctx(done=True))


def _deliv_partner(pid: int) -> list:
    """stage 15: พันธมิตรเห็นเฉพาะสถานะ/ขั้นถัดไปของลูกค้าที่ตัวเองแนะนำ"""
    from . import delivery
    return delivery.partner_rows(pid) if delivery.on() else []


def _partner_dash(request: Request, p, notice: str = "", error: str = ""):
    from . import partners
    st = partners.stats(p)
    return templates.TemplateResponse(request, "partner_dash.html", {"p": dict(p), "st": st, "ref_url": partners.ref_url(p) if p["code"] else "",
                                      "notice": notice, "error": error, "cst": partners.CSTATUS_TH, "lst": leads.STATUS_LABEL,
                                      "pct": partners.pct(), "months": partners.months(),
                                      "deliv": _deliv_partner(p["id"])})


@app.get("/partner/{token}")
def partner_dashboard(request: Request, token: str, notice: str = ""):
    p = db.find_partner(token=token)
    if not p or p["status"] not in ("active", "paused"):
        return _redirect("/partners")
    from . import agents
    if agents.is_agent(p) and agents.on(request):         # ตัวแทนขาย → แดชบอร์ดตัวแทน
        return _redirect(f"/agent/{token}")
    return _partner_dash(request, p, notice)


@app.post("/partner/{token}/client")
def partner_client(request: Request, token: str, website: str = Form(""), email: str = Form(""), name: str = Form(""), consent: str = Form("")):
    from . import partners
    p = db.find_partner(token=token)
    if not p or p["status"] != "active":
        return _redirect("/partners")
    err = partners.submit_client(p, website, email, name, bool(consent), lang=_explicit_lang(request))
    if err:
        return _partner_dash(request, p, error=err)
    return _redirect(f"/partner/{token}?notice=รับชื่อลูกค้าแล้ว — ตรวจเว็บและทีมขายจะติดต่อพร้อมบอกว่าคุณแนะนำมา")


# ---------- ตัวแทนดูแลแบรนด์ (ระยะ 6): เจ้าของให้สิทธิ์ด้วยรหัสตัวแทน · ถอนได้ทุกเมื่อ · ทุกการกระทำบันทึกไว้ ----------
PARTNER_ACTIONS = {"facts": "แก้ข้อมูลธุรกิจ", "posted": "บันทึกลิงก์โพสต์", "skip": "ข้ามโพสต์", "review_url": "ตั้งลิงก์หน้ารีวิว"}


@app.get("/brands/{brand_id}/partner")
def brand_partner_page(request: Request, brand_id: int, msg: str = ""):
    """เจ้าของแบรนด์: ให้/ถอนสิทธิ์ตัวแทน และดูว่าตัวแทนทำอะไรไปบ้าง
    ตัวแทนที่ปิดการขายลูกค้ารายนี้ = ขึ้นชื่อให้กดยืนยันได้เลย · ตัวแทนคนอื่น = ใส่รหัสตัวแทน"""
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/app" if _tid(request) else "/login")
    current = db.partners_of_brand(brand_id)
    own = db.owner_agent_of_tenant(brand["tenant_id"])
    if own and any(x["id"] == own["id"] for x in current):
        own = None
    return templates.TemplateResponse(request, "brand_partner.html", {
        "brand": brand, "partners": current, "log": db.partner_actions(brand_id), "suggest": own,
        "labels": PARTNER_ACTIONS, "msg": msg if msg in ("granted", "already", "nocode", "revoked") else ""})


@app.post("/brands/{brand_id}/partner/grant", dependencies=[Depends(_csrf.require_csrf)])
def brand_partner_grant(request: Request, brand_id: int, code: str = Form(""), suggested: str = Form("")):
    """ให้สิทธิ์ได้เฉพาะตัวแทนขาย (kind=agent) ที่ active · ปุ่มยืนยันรับได้แค่ตัวแทนที่ปิดการขายลูกค้ารายนี้จริง"""
    # ลูกค้า managed ทำเองได้: การให้/ถอนสิทธิ์ตัวแทนเป็นการตัดสินใจของเจ้าของแบรนด์ ไม่ใช่งานตั้งค่า
    brand = _brand_for(request, brand_id)
    if not brand:
        return _redirect("/login")
    p = None
    if suggested:
        own = db.owner_agent_of_tenant(brand["tenant_id"])
        p = own if own and str(own["id"]) == suggested.strip() else None
    elif (code or "").strip():
        p = db.find_partner(code=code.strip()[:40])
    if not p or p["status"] != "active" or (p["kind"] if "kind" in p.keys() else "") != "agent":
        return _redirect(f"/brands/{brand_id}/partner?msg=nocode")
    return _redirect(f"/brands/{brand_id}/partner?msg=" + ("granted" if db.grant_brand_partner(brand_id, p["id"]) else "already"))


@app.post("/brands/{brand_id}/partner/{partner_id}/revoke", dependencies=[Depends(_csrf.require_csrf)])
def brand_partner_revoke(request: Request, brand_id: int, partner_id: int):
    # ลูกค้า managed ทำเองได้: การให้/ถอนสิทธิ์ตัวแทนเป็นการตัดสินใจของเจ้าของแบรนด์ ไม่ใช่งานตั้งค่า
    if not _brand_for(request, brand_id):
        return _redirect("/login")
    db.revoke_brand_partner(brand_id, partner_id)
    return _redirect(f"/brands/{brand_id}/partner?msg=revoked")


@app.get("/partner/{token}/unsubscribe")
def partner_unsub_page(request: Request, token: str):
    p = db.find_partner(token=token)
    if not p:
        return _redirect("/")
    return HTMLResponse("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>ไม่รับการติดต่อ</title>"
                        "<body style='font-family:system-ui,sans-serif;max-width:520px;margin:60px auto;padding:0 16px'>"
                        "<h2>ไม่รับการติดต่อเรื่องพันธมิตรจากเจอ.AI</h2>"
                        f"<form method='post'><button style='padding:10px 18px;font-size:15px'>ยืนยัน ไม่รับการติดต่ออีก</button></form></body>")


@app.post("/partner/{token}/unsubscribe")
def partner_unsub(request: Request, token: str):
    from . import partners
    p = db.find_partner(token=token)
    if p and p["status"] != "unsubscribed":
        partners.unsubscribe(p)
    return HTMLResponse("<!doctype html><meta charset='utf-8'><body style='font-family:system-ui,sans-serif;max-width:520px;margin:60px auto;padding:0 16px'>"
                        "<h2>เรียบร้อย — เราจะไม่ติดต่อเรื่องนี้อีก</h2></body>")


@app.post("/chat/ask")
async def chat_ask(request: Request):
    """กล่องแชตบนหน้าเว็บ → ตัวตอบแชตขาย · จำกัดต่อ IP ต่อวัน · token = ลีดที่กำลังดูรายงานของตัวเอง"""
    from . import salesbot
    if not salesbot.enabled("web"):
        return JSONResponse({"answer": "ตอนนี้ปิดแชตชั่วคราว ส่งคำถามมาที่อีเมลในหน้าเว็บได้เลยครับ", "escalate": None})
    try:
        data = await request.json()
    except Exception:
        data = {}
    q = str(data.get("q") or "").strip()[:500]
    if len(q) < 2:
        return JSONResponse({"answer": "พิมพ์คำถามมาได้เลยครับ", "escalate": None})
    tok = str(data.get("token") or "")[:64]
    lead = db.get_lead_by_token(tok) if tok else None
    ip = _client_ip(request)
    if lead:
        _remember_lead_lang(request, lead["id"])
    res = salesbot.handle("web", f"ip:{ip}", q, lead)               # ตอบตามภาษาที่ลีดเลือกไว้ (ไม่มีลีด = แบบเดิม)
    return JSONResponse({"answer": res["answer"], "escalate": bool(res.get("escalate")), "id": res.get("id")})


@app.post("/chat/contact")
async def chat_contact(request: Request):
    from . import salesbot
    import re as _re
    try:
        data = await request.json()
    except Exception:
        data = {}
    c = str(data.get("contact") or "").strip()[:120]
    if not data.get("consent"):
        return JSONResponse({"ok": False, "message": "ติ๊กยินยอมก่อน เราถึงจะติดต่อกลับได้"})
    if not (_re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", c, _re.I) or _re.search(r"\d{9,}", _re.sub(r"\D", "", c)) or _re.fullmatch(r"@?[\w.\-]{3,40}", c)):
        return JSONResponse({"ok": False, "message": "ขออีเมล เบอร์โทร หรือ LINE ID ที่ติดต่อได้"})
    ok = salesbot.add_contact(int(data.get("id") or 0), c, _explicit_lang(request))
    return JSONResponse({"ok": ok, "message": "ได้รับแล้วครับ ผู้ดูแลจะติดต่อกลับภายในวันทำการนี้" if ok else "ส่งไม่สำเร็จ ลองใหม่อีกครั้ง"})


@app.get("/admin/salesbot")
def admin_salesbot(request: Request, notice: str = ""):
    from . import salesbot
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import agents as _ag, c360
    see_agents = not c360.scoped(_staff_row(request))     # ฝ่ายขายภายในไม่เห็นแชตจากหน้า sale page ของตัวแทน (ของใครของมัน)
    chats = salesbot.recent(150, agents=see_agents)
    agent_names = {}
    for pid in {c["partner_id"] for c in chats if c["partner_id"]}:
        p = db.get_partner(pid)
        agent_names[pid] = _ag.name_of(p) if p else f"#{pid}"
    return templates.TemplateResponse(request, "admin_salesbot.html", {"chats": chats, "s7": salesbot.stats(7, agents=see_agents), "notice": notice,
                                      "agent_names": agent_names,
                                      "on": {ch: salesbot.enabled(ch) for ch in ("line", "web", "email")}, "facts": salesbot.knowledge()})


@app.post("/admin/salesbot/settings")
def admin_salesbot_settings(request: Request, line: str = Form(""), web: str = Form(""), email: str = Form("")):
    from . import salesbot
    if not _is_admin(request):
        return _redirect("/login")
    for ch, v in (("line", line), ("web", web), ("email", email)):
        salesbot.set_enabled(ch, bool(v))
    return _redirect("/admin/salesbot?notice=" + quote("บันทึกแล้ว"))


@app.get("/admin/results")
def admin_results(request: Request, notice: str = ""):
    from . import results as RS
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_results.html", {
        "rows": RS.summary(), "on": RS.enabled(), "notice": notice, "every": RS.REVIEW_EVERY_DAYS, "nudge": RS.NUDGE_AFTER_DAYS,
        "state_th": RS.STATE_TH, "kind_th": RS.KIND_TH, "check_kinds": RS.CHECK_KINDS})


@app.post("/admin/results/run")
def admin_results_run(request: Request, bid: str = Form("")):
    from . import results as RS
    if not _is_admin(request):
        return _redirect("/login")
    if bid.isdigit() and db.get_brand(int(bid)):
        pipeline._spawn(lambda: RS.run_one(int(bid)))
    else:
        pipeline._spawn(lambda: RS.run(force=True))
    return _redirect("/admin/results?notice=" + quote("เริ่มรีวิวแล้ว ใช้เวลาราวครึ่งนาทีต่อแบรนด์ (ตรวจรูปและลิงก์ในบทความ) รีเฟรชหน้านี้สักครู่"))


@app.post("/admin/results/settings")
def admin_results_settings(request: Request, on: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    db.set_setting("results_on", "1" if on else "0")
    return _redirect("/admin/results?notice=" + quote("บันทึกแล้ว"))


@app.post("/admin/results/task")
def admin_results_task(request: Request, bid: str = Form(...), title: str = Form(...), detail: str = Form(""),
                       check_kind: str = Form("manual"), check_url: str = Form(""), check_text: str = Form("")):
    from . import results as RS
    if not _is_admin(request):
        return _redirect("/login")
    if not bid.isdigit() or not db.get_brand(int(bid)) or not title.strip():
        return _redirect("/admin/results?notice=" + quote("ข้อมูลไม่ครบ"))
    kind = check_kind if check_kind in RS.CHECK_KINDS else "manual"
    url = check_url.strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    if kind != "manual" and not url:
        kind = "manual"
    db.add_result_task(int(bid), title.strip()[:200], detail=detail.strip()[:2000] or None, check_kind=kind,
                       check_url=url[:500] or None, check_text=check_text.strip()[:200] or None)
    return _redirect("/admin/results?notice=" + quote("เพิ่มงานแล้ว — ระบบตรวจให้ทุกรอบรีวิว"))


@app.post("/admin/results/task/{tid}/{action}")
def admin_results_task_action(request: Request, tid: int, action: str):
    from . import results as RS
    if not _is_admin(request):
        return _redirect("/login")
    t = db.get_result_task(tid)
    if not t:
        return _redirect("/admin/results")
    note = ""
    if action == "done":
        db.update_result_task(tid, status="done", done_at=db.now(), last_check_note="เจ้าของกดเสร็จ")
        pipeline._spawn(lambda: RS._remeasure(t["brand_id"]))
        note = "บันทึกว่าเสร็จแล้ว และสั่งวัดผลซ้ำ"
    elif action == "reopen":
        db.update_result_task(tid, status="open", done_at=None)
        note = "เปิดงานใหม่แล้ว"
    elif action == "delete":
        db.delete_result_task(tid)
        note = "ลบงานแล้ว"
    elif action == "check":
        ok, n = RS.check_task(t)
        db.update_result_task(tid, last_check_at=db.now(), last_check_note=n)
        if ok:
            db.update_result_task(tid, status="done", done_at=db.now())
            pipeline._spawn(lambda: RS._remeasure(t["brand_id"]))
        note = ("ขึ้นแล้ว — ปิดงานและสั่งวัดผลซ้ำ" if ok else f"ยังไม่เสร็จ: {n}")
    return _redirect("/admin/results?notice=" + quote(note or "ไม่รู้จักคำสั่ง"))


@app.get("/admin/partners")
def admin_partners(request: Request, notice: str = ""):
    from . import partners
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import agents as _ag
    ps = [dict(p) for p in db.list_partners() if not (_ag.on(request) and _ag.is_agent(p))]   # ตัวแทนขายอยู่หน้า /admin/sales-agents
    for p in ps:
        st = partners.stats(p)
        p.update(n_leads=st["leads"], n_won=st["won"], due=st["approved"], pending=st["pending"], paid=st["paid"])
    try:
        last = json.loads(db.get_setting("partner_last") or "{}")
    except Exception:
        last = {}
    return templates.TemplateResponse(request, "admin_partners.html", {"ps": ps, "s": partners.summary(), "sth": partners.STATUS_TH, "notice": notice,
                                      "pct": partners.pct(), "months": partners.months(), "on": partners.enabled(), "daily": partners.daily_limit(),
                                      "daily_max": partners.DAILY_MAX, "last": last, "base": _public_base(),
                                      "comms": [dict(c) for c in db.list_commissions(limit=100)], "cst": partners.CSTATUS_TH})


@app.post("/admin/partners/{action}")
def admin_partners_action(request: Request, action: str, pid: int = Form(0), name: str = Form(""), company: str = Form(""), email: str = Form(""),
                          phone: str = Form(""), website: str = Form(""), on: str = Form(""), daily: str = Form("")):
    from . import partners
    if not _is_admin(request):
        return _redirect("/login")
    who = request.session.get("email") or "admin"
    p = db.get_partner(pid) if pid else None
    if action == "run":
        r = partners.run(force=True)
        note = f"หาพันธมิตร: พบ {r['found']} เพิ่ม {r['added']} เสนอคำชวน {r['proposed']} ติดตาม {r['followups']}" + (f" · {', '.join(r['domains'])}" if r["domains"] else "")
    elif action == "add":
        err, did = partners.apply(name, company, email, phone, website, "", src="เพิ่มโดยผู้ดูแล")
        note = err or "เพิ่มแล้ว — อนุมัติได้ที่ตารางด้านล่างหรือหน้าการตัดสินใจ"
    elif action == "activate" and p:
        note = partners.activate(p, who)
        for d in db.list_decisions("proposed", 300):
            if d["kind"] == "partner_apply" and json.loads(d["payload_json"] or "{}").get("partner_id") == p["id"]:
                db.set_decision(d["id"], "executed", who, note)
    elif action == "pause" and p:
        db.update_partner(p["id"], status="paused" if p["status"] == "active" else "active")
        note = "พักพันธมิตรแล้ว (ลิงก์ไม่นับลีดใหม่)" if p["status"] == "active" else "เปิดใช้งานอีกครั้งแล้ว"
    elif action == "invite" and p:
        partners.propose_invite(p)
        note = "ร่างคำชวนแล้ว — อนุมัติที่หน้าการตัดสินใจ"
    elif action == "paid" and p:
        note = partners.mark_paid(p["id"], who)
    elif action == "settings":
        db.set_setting("partner_on", "1" if on else "0")
        if daily.strip():
            db.set_setting("partner_daily", str(max(1, min(partners.DAILY_MAX, int(float(daily))))))
        note = "บันทึกการตั้งค่าแล้ว"
    else:
        note = "ไม่รู้จักคำสั่ง"
    return _redirect(f"/admin/partners?notice={note}")


# ---------- ฝ่ายส่งอีเมล: โดเมนผู้ส่ง · ทดสอบกล่อง · กันสแปม · ทดลองข้อความ ----------
@app.post("/resend/webhook")
async def resend_webhook(request: Request):
    """Resend ยิง event (เด้ง · ร้องเรียนสแปม · ส่งถึง) — ตรวจลายเซ็น Svix ก่อนเสมอ"""
    from . import deliverability
    body = await request.body()
    if not deliverability.verify_svix(body, {k.lower(): v for k, v in request.headers.items()}):
        return Response("bad signature", status_code=400)
    try:
        res = deliverability.handle_resend(json.loads(body or b"{}"))
    except Exception as e:
        res = f"error:{type(e).__name__}"
    return JSONResponse({"ok": True, "result": res})


def _deliv_ctx(notice: str = "", error: str = "") -> dict:
    from . import deliverability as D, prospecting
    e = D.active_experiment()
    try:
        last = json.loads(db.get_setting("deliv_last") or "{}")
    except Exception:
        last = {}
    m = D.metrics()
    ok, why = D.healthy(m)
    return {"notice": notice, "error": error, "dns": D._json("deliv_dns", {}), "m": m, "gm": D.guard_metrics(), "released_at": D.released_at(), "healthy": ok, "healthy_why": why,
            "hold": D.hold_reason(), "seeds": D.public_seeds(), "tests": list(reversed(D._json("deliv_tests", [])))[:6], "place_th": D.PLACE_TH,
            "exp_on": D.exp_on(), "exp": e, "exp_stats": D.exp_stats(e["key"]) if e else None, "experiments": D.EXPERIMENTS,
            "adopted": [D.EXP[k] for k in D.adopted() if k in D.EXP], "results": list(reversed(D._json("deliv_exp_results", []))),
            "min_arm": D.MIN_ARM, "max_arm": D.MAX_ARM, "limits": D.LIMITS, "ramp_on": (db.get_setting("deliv_ramp") or "1") == "1",
            "daily": prospecting.daily_limit(), "daily_max": prospecting.DAILY_MAX, "webhook_set": bool(D.webhook_secret()),
            "webhook_url": f"{_public_base()}/resend/webhook", "last": last, "domain": D.sender_domain(),
            "sender": D.outreach_sender(), "signer": D.signer(), "llm_write": D.llm_writes_outreach(), "system_from": (mailer.config() or {}).get("smtp_from", "")}


@app.get("/admin/deliverability")
def admin_deliverability(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_deliverability.html", _deliv_ctx(notice))


@app.post("/admin/deliverability/{action}")
def admin_deliverability_action(request: Request, action: str, label: str = Form(""), host: str = Form(""), user: str = Form(""),
                                password: str = Form(""), sid: str = Form(""), secret: str = Form(""), on: str = Form(""), key: str = Form(""),
                                addr: str = Form(""), name: str = Form(""), signer: str = Form(None), llm_write: str = Form(None)):
    from . import deliverability as D
    if not _is_admin(request):
        return _redirect("/login")
    note, err = "", ""
    if action == "run":
        r = D.run()
        note = "ตรวจแล้ว" + (f" · หยุดส่ง: {r['hold']}" if r.get("hold") else "") + (f" · เพิ่มหาลูกค้า {r['ramp']}" if r.get("ramp") else "")
    elif action == "test":
        t = D.send_placement_test()
        note = t.get("error") or f"ส่งอีเมลทดสอบ {len(t['results'])} กล่องแล้ว — ระบบตรวจผลเองภายใน 10 นาที หรือกด \"ตรวจผลทดสอบ\""
    elif action == "check":
        note = f"ตรวจผลทดสอบแล้ว ({D.check_placement()} รายการเปลี่ยน)"
    elif action == "seed":
        err = D.save_seed(label, host, user, password)
        note = "" if err else f"บันทึกกล่องทดสอบ {user} แล้ว (รหัสผ่านเข้ารหัสเก็บ ไม่แสดงอีก)"
    elif action == "seed_remove":
        D.remove_seed(sid)
        note = "ลบกล่องทดสอบแล้ว"
    elif action == "webhook":
        err = D.save_webhook_secret(secret)
        note = "" if err else "บันทึกรหัสลับ webhook ของ Resend แล้ว"
    elif action == "sender":
        err = D.save_outreach_sender(addr, name, signer, (llm_write == "1") if signer is not None else None)
        if not err:
            s = D.outreach_sender()
            note = ("เลิกใช้ที่อยู่แยก — อีเมลทักกลับไปส่งจากที่อยู่ระบบ" if not s["addr"] else
                    f"บันทึก {s['addr']} แล้ว" + ("" if s["ok"] else " — ตั้ง Cloudflare ตามขั้นตอนแล้วกด \"ตรวจเส้นทางตอบกลับ\" ระบบจะเริ่มใช้เมื่อตรวจผ่าน"))
    elif action == "route":
        note = D.send_route_check()
    elif action == "release":
        D.release_hold()
        note = "ปลดการหยุดส่งแล้ว — ข้อความทัก/ติดตามผลกลับไปทำตามโหมดเดิม"
    elif action == "exp":
        db.set_setting("deliv_exp_on", "1" if on else "0")
        note = "เปิดการทดลองข้อความแล้ว" if on else "ปิดการทดลองข้อความแล้ว — ทุกอีเมลใช้แนวที่ชนะแล้ว"
    elif action == "ramp":
        db.set_setting("deliv_ramp", "1" if on else "0")
        note = "เปิดการเพิ่มจำนวนทักอัตโนมัติแล้ว" if on else "ปิดการเพิ่มจำนวนทักอัตโนมัติแล้ว"
    elif action == "unadopt":
        D.reset_adopted(key)
        note = "เลิกใช้แนวนี้แล้ว"
    else:
        err = "ไม่รู้จักคำสั่ง"
    if err:
        return templates.TemplateResponse(request, "admin_deliverability.html", _deliv_ctx(error=err))
    return _redirect(f"/admin/deliverability?notice={note}")


# ---------- ฝ่ายบัญชี: ใบเสร็จ/ใบกำกับภาษี · ใบแจ้งหนี้รอบถัดไป · ทวงชำระ ----------
def _acct_page(request: Request, doc, error: str = ""):
    from . import accounting
    extra = {"error": error, "qr": None, "ppname": ""}
    if doc["kind"] == "invoice" and doc["status"] == "open":
        ppid, ppname = _promptpay_config()
        extra.update(qr=promptpay.qr_data_uri(ppid, doc["total"]) if ppid else None, ppname=ppname if ppid else "")
    return HTMLResponse(accounting.render(doc, extra=extra))


def _acct_pdf(doc):
    from . import accounting
    pdf = accounting.pdf_bytes(doc)
    if not pdf:
        return Response("สร้าง PDF ไม่ได้ตอนนี้ — เปิดหน้าเว็บแล้วสั่งพิมพ์แทนได้", status_code=503, media_type="text/plain; charset=utf-8")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{doc["number"]}.pdf"'})


@app.get("/doc/{token}.pdf")
def acct_doc_pdf(token: str):
    doc = db.get_acct_doc_by_token(token)
    return _acct_pdf(doc) if doc and doc["kind"] == "receipt" else _redirect("/")


@app.get("/doc/{token}")
def acct_doc_page(request: Request, token: str):
    doc = db.get_acct_doc_by_token(token)
    return _acct_page(request, doc) if doc and doc["kind"] == "receipt" else _redirect("/")


@app.get("/bill/{token}.pdf")
def acct_bill_pdf(token: str):
    doc = db.get_acct_doc_by_token(token)
    return _acct_pdf(doc) if doc and doc["kind"] == "invoice" else _redirect("/")


@app.get("/bill/{token}/qr.png")
def acct_bill_qr(token: str):
    """ภาพ QR PromptPay ของใบแจ้งหนี้ที่รอชำระ — LINE โหลดไปแสดงในการ์ด"""
    import base64
    doc, ppid = db.get_acct_doc_by_token(token), _promptpay_config()[0]
    if not doc or doc["kind"] != "invoice" or doc["status"] not in ("open", "claimed") or not ppid:
        return Response("not found", status_code=404)
    return Response(base64.b64decode(promptpay.qr_data_uri(ppid, doc["total"]).split(",", 1)[1]), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300", "X-Robots-Tag": "noindex"})


@app.get("/bill/{token}")
def acct_bill_page(request: Request, token: str):
    doc = db.get_acct_doc_by_token(token)
    return _acct_page(request, doc) if doc and doc["kind"] == "invoice" else _redirect("/")


@app.post("/bill/{token}/pay")
async def acct_bill_pay(request: Request, token: str, slip: UploadFile = File(None), website: str = Form("")):
    from . import accounting
    doc = db.get_acct_doc_by_token(token)
    if not doc or doc["kind"] != "invoice" or website.strip():
        return _redirect("/")
    if doc["status"] not in ("open", "claimed"):
        return _redirect(f"/bill/{token}")
    slip_path, err = await _save_slip(slip, f"inv{doc['id']}-")
    if err:
        resp = _acct_page(request, doc, error=err)
        resp.status_code = 400
        return resp
    if doc["status"] == "claimed":
        db.update_acct_doc(doc["id"], slip_path=slip_path or doc["slip_path"])
    else:
        accounting.claim(doc, slip_path)
    return _redirect(f"/bill/{token}")


def _accounting_ctx(month: str = "", notice: str = "") -> dict:
    import datetime as _dt
    from . import accounting
    month = month if (len(month) == 7 and month[4] == "-") else _dt.date.today().strftime("%Y-%m")
    docs = [dict(d) for d in db.list_acct_docs(limit=300)]
    doms = {}
    for d in docs:
        if d["lead_id"] not in doms:
            l = db.get_lead(d["lead_id"]) if d["lead_id"] else None
            doms[d["lead_id"]] = l["domain"] if l else "-"
    today = _dt.date.today().isoformat()
    try:
        last = json.loads(db.get_setting("acct_last") or "{}")
    except Exception:
        last = {}
    return {"s": accounting.summary(month), "month": month, "docs": docs, "doms": doms, "today": today, "notice": notice,
            "title": accounting.title, "status_th": accounting.STATUS_TH, "source_th": accounting.SOURCE_TH, "seller": accounting.seller(),
            "on": accounting.enabled(), "last": last, "customers": len(accounting.customers()), "wht_rate": accounting.WHT_RATE,
            "lead_days": accounting.INVOICE_LEAD}


@app.get("/admin/accounting")
def admin_accounting(request: Request, month: str = "", notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_accounting.html", _accounting_ctx(month, notice))


@app.get("/admin/accounting.csv")
def admin_accounting_csv(request: Request, month: str = ""):
    import datetime as _dt
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    month = month if (len(month) == 7 and month[4] == "-") else _dt.date.today().strftime("%Y-%m")
    return Response(accounting.csv_month(month), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="jerai-accounting-{month}.csv"'})


# ---- ลูกค้า (CRM): ลูกค้าที่จ่ายเงินทุกราย · รายได้ประจำ · ครบรอบ · ใครต้องดูแล — อ่านอย่างเดียว (app/crm_customers.py) ----
@app.get("/admin/customers")
def admin_customers(request: Request, q: str = "", plan: str = "", attention: str = "", renewing: str = ""):
    from . import crm_customers
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_customers.html",
                                      crm_customers.context(q[:100], plan[:20], attention == "1", renewing == "1"))


@app.get("/admin/customers.csv")
def admin_customers_csv(request: Request, q: str = "", plan: str = "", attention: str = "", renewing: str = ""):
    import datetime as _dt
    from . import crm_customers
    if not _is_admin(request):
        return _redirect("/login")
    rs = crm_customers.apply_filters(crm_customers.rows(), q[:100], plan[:20], attention == "1", renewing == "1")
    return Response(crm_customers.csv_text(rs), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="jerai-customers-{_dt.date.today().isoformat()}.csv"'})


@app.post("/admin/accounting/run")
def admin_accounting_run(request: Request):
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    res = accounting.run()
    note = res.get("skipped") or f"ออกใบแจ้งหนี้ {len(res['invoiced'])} ใบ · เตือน/แจ้งค้าง {len(res['actions'])} รายการ"
    return _redirect(f"/admin/accounting?notice={note}")


@app.post("/admin/accounting/toggle")
def admin_accounting_toggle(request: Request, on: str = Form("")):
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    accounting.set_enabled(bool(on))
    return _redirect("/admin/accounting?notice=" + ("เปิดฝ่ายบัญชีแล้ว" if on else "ปิดฝ่ายบัญชีแล้ว — ไม่ออกเอกสาร ไม่ทวง"))


@app.post("/admin/acct/{did}/reject", dependencies=[Depends(_csrf.require_csrf)])
def admin_acct_reject(request: Request, did: int, reason: str = Form(""), other: str = Form("")):
    """สลิปของใบแจ้งหนี้ไม่ผ่าน → กลับไปรอชำระ แจ้งลูกค้าพร้อมเหตุผล"""
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    doc = db.get_acct_doc(did)
    if not doc:
        return _redirect("/admin/payments")
    return _redirect("/admin/payments?notice=" + quote(accounting.reject_claim(doc, other.strip() or reason, request.session.get("email") or "admin")))


@app.post("/admin/acct/{did}/{action}")
def admin_acct_action(request: Request, did: int, action: str, wht: str = Form(""), reason: str = Form("")):
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    doc = db.get_acct_doc(did)
    if not doc:
        return _redirect("/admin/accounting?notice=ไม่พบเอกสาร")
    who = request.session.get("email") or "admin"
    if action == "paid":
        note = accounting.mark_paid(doc, who, wht=bool(wht))
    elif action == "send":
        note = accounting.send(doc)
    elif action == "void":
        note = accounting.void(doc, reason, who)
    elif action == "reissue":
        note = accounting.reissue(doc, who)
    elif action == "suspend":
        note = accounting.suspend(db.get_quote(doc["quote_id"]), who)
    else:
        note = "ไม่รู้จักคำสั่ง"
    return _redirect(f"/admin/accounting?notice={note}")


@app.post("/admin/leads/{lead_id}/buyer")
def admin_lead_buyer(request: Request, lead_id: int, quote_id: int = Form(0), name: str = Form(""), tax_id: str = Form(""),
                     branch: str = Form(""), address: str = Form("")):
    from . import accounting
    if not _is_admin(request):
        return _redirect("/login")
    q = db.get_quote(quote_id) if quote_id else None
    if not q or q["lead_id"] != lead_id:
        return _redirect(f"/admin/leads/{lead_id}?notice=ไม่พบใบเสนอราคา")
    err = accounting.save_buyer(q["id"], name, tax_id, branch, address)
    return _redirect(f"/admin/leads/{lead_id}?notice=" + (err or "บันทึกข้อมูลออกเอกสารแล้ว — ใบเสร็จที่ออกแล้วกด \"ออกใหม่\" ที่หน้าบัญชีถ้าต้องการแก้"))


# ---------- บทโทรปิดดีล: เอเจนต์คัดลีดที่ควรโทรและเตรียมบท คุณโทรเองแล้วจดผล ----------
@app.get("/admin/calls")
def admin_calls(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import closer
    return templates.TemplateResponse(request, "admin_calls.html", {"items": closer.call_list(limit=30), "notice": notice, "fmt_phone": closer.fmt_phone})


@app.get("/admin/calls/{lead_id}")
def admin_call(request: Request, lead_id: int, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import closer
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/calls")
    d = closer.prepare(lead)
    return templates.TemplateResponse(request, "admin_call.html", {"lead": lead, "s": closer.script(db.get_lead(lead_id)), "phone": d.get("phone") or "",
                                                                   "calls": d.get("calls") or [], "outcomes": closer.OUTCOMES, "notice": notice,
                                                                   "fmt_phone": closer.fmt_phone})


@app.post("/admin/calls/{lead_id}/log")
def admin_call_log(request: Request, lead_id: int, outcome: str = Form(""), note: str = Form(""), phone: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import closer
    lead = db.get_lead(lead_id)
    if not lead:
        return _redirect("/admin/calls")
    if phone.strip():
        d = closer._data(lead); d["phone"] = closer.norm_phone(phone) or phone.strip()[:20]; closer._save(lead_id, d); lead = db.get_lead(lead_id)
    if not outcome:
        return _redirect(f"/admin/calls/{lead_id}?notice=บันทึกเบอร์แล้ว")
    try:
        note_ = closer.log_call(lead, outcome, note, request.session.get("email") or "owner")
    except ValueError as e:
        note_ = str(e)
    return _redirect(f"/admin/calls?notice={lead['domain']}: {note_}")


# ---------- SMS (ThaiBulkSMS): ช่องทางสุดท้ายถึงลีดที่มีแต่เบอร์มือถือ ----------
@app.post("/admin/settings/sms")
def admin_settings_sms(request: Request, api_key: str = Form(""), api_secret: str = Form(""), sender: str = Form(""), daily: str = Form("30"), on: str = Form(""),
                       prospects: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    sms.save_config(api_key, api_secret, sender, daily, bool(on), bool(prospects))
    return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True))


@app.post("/admin/settings/sms/test")
def admin_settings_sms_test(request: Request, phone: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    try:
        msg = sms.send(phone, "เจอ.AI: ทดสอบส่ง SMS จากระบบ — ถ้าได้รับข้อความนี้ แปลว่าตั้งค่าถูกต้องแล้ว")
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request, saved=True) | {"sms_test": "✓ " + msg})
    except Exception as e:
        return templates.TemplateResponse(request, "admin_settings.html", _settings_ctx(request) | {"sms_test": f"✗ {e}"})


# ---------- สั่งงาน CEO (หน้าแชต · ทาง LINE ของเจ้าของใช้ ceo_chat เดียวกัน) ----------
@app.get("/admin/ceo")
def admin_ceo(request: Request):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import ceo_chat, line_oa
    return templates.TemplateResponse(request, "admin_ceo.html", {"log": ceo_chat.log()[-40:], "pending": ceo_chat._pending(),
                                                                  "line_owner": bool(line_oa.owner_id()), "actions": ceo_chat.ACTIONS})


@app.post("/admin/ceo")
def admin_ceo_send(request: Request, text: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import ceo_chat
    ceo_chat.handle(text[:500], request.session.get("email") or "owner")
    return _redirect("/admin/ceo#end")


@app.post("/admin/ceo/send.json")
async def admin_ceo_send_json(request: Request):
    """ช่องแชตในออฟฟิศ 3D — ส่งคำสั่งแล้วได้คำตอบกลับทันที (ไม่ reload หน้า)"""
    if not _is_admin(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    from . import ceo_chat
    import asyncio
    try:
        body = await request.json()
    except Exception:
        body = {}
    text = str(body.get("text") or "")[:500]
    reply = await asyncio.to_thread(ceo_chat.handle, text, request.session.get("email") or "owner") if text.strip() else ""
    return JSONResponse({"reply": reply, "pending": bool(ceo_chat._pending()), "log": ceo_chat.log()[-20:]}, headers={"Cache-Control": "no-store"})


@app.get("/admin/ceo/log.json")
def admin_ceo_log_json(request: Request):
    if not _is_admin(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    from . import ceo_chat
    return JSONResponse({"log": ceo_chat.log()[-20:], "pending": bool(ceo_chat._pending())}, headers={"Cache-Control": "no-store"})


# ---------- งานที่ CEO แจกให้เอเจนต์ ----------
@app.get("/admin/tasks")
def admin_tasks(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    from . import orchestrator
    from . import agent_policy as AP
    ctx = {"tasks": db.list_tasks(None, None, 100), "names": orchestrator.NAME, "notice": notice, "paused": execs.paused(), "policy": AP.on()}
    if AP.on():                                    # stage 14: ที่มา ระดับ ผลการตัดสิน (ปิดข้อมูลส่วนตัวแล้ว) · กฎประจำ · สั่งใหม่
        ctx.update(AP=AP, actions=AP.recent(80), rules={n: AP.standing_rule(n) for n in sorted(AP.STANDING_ELIGIBLE)},
                   attempts={t["id"]: AP.attempts(t["id"]) for t in ctx["tasks"]}, prio=AP.priorities(), capacity=AP.capacity())
    return templates.TemplateResponse(request, "admin_tasks.html", ctx)


@app.post("/admin/tasks/{tid}/approve", dependencies=[Depends(_csrf.require_csrf)])
def admin_tasks_approve(request: Request, tid: int):
    """stage 14: อนุมัติงานที่แจกแบบผูกงาน+ข้อมูล+id (ใช้ครั้งเดียว ภายใน 24 ชม.) แล้วสั่งทำ"""
    if not _is_admin(request):
        return _redirect("/login")
    from . import agent_policy as AP, orchestrator
    t = db.get_task(tid)
    if not AP.on() or not t or t["status"] != "blocked":
        return _redirect("/admin/tasks?notice=" + quote("งานนี้ไม่ได้รออนุมัติ"))
    AP.approve_task(tid, request.session.get("email") or "owner")
    orchestrator.dispatch([tid], notify=False)
    return _redirect("/admin/tasks?notice=" + quote(f"อนุมัติงาน #{tid} แล้ว กำลังทำ"))


@app.post("/admin/tasks/{tid}/retry", dependencies=[Depends(_csrf.require_csrf)])
def admin_tasks_retry(request: Request, tid: int):
    if not _is_admin(request):
        return _redirect("/login")
    from . import agent_policy as AP, orchestrator
    t = db.get_task(tid)
    if not AP.on() or not t or t["status"] not in ("failed", "skipped", "denied", "held"):
        return _redirect("/admin/tasks?notice=" + quote("งานนี้สั่งใหม่ไม่ได้"))
    if AP.attempts(tid) > AP.MAX_RETRIES:
        return _redirect("/admin/tasks?notice=" + quote(f"ลองครบ {AP.MAX_RETRIES + 1} ครั้งแล้ว — ต้องดูสาเหตุก่อน"))
    db.update_task(tid, status="queued", result="สั่งใหม่")
    orchestrator.dispatch([tid], notify=False)
    return _redirect("/admin/tasks?notice=" + quote(f"สั่งงาน #{tid} ใหม่แล้ว"))


# ---------- stage 17: รายได้ ที่มา ต้นทุน (flag revenue_v2 · สิทธิ์หมวดบัญชี) ----------
def _rev_period(start: str, end: str):
    import datetime as _dt
    t = _dt.date.today()
    try:
        s = _dt.date.fromisoformat(start) if start else t.replace(day=1)
        e = _dt.date.fromisoformat(end) if end else t
    except ValueError:
        s, e = t.replace(day=1), t
    return (s, e) if s <= e else (e, s)


@app.get("/admin/revenue")
def admin_revenue(request: Request, start: str = "", end: str = "", notice: str = "", error: str = ""):
    from . import revenue as R
    if not _is_admin(request):
        return _redirect("/login")
    if not R.on():
        return Response("ไม่พบหน้า", status_code=404)
    s, e = _rev_period(start, end)
    period = e.strftime("%Y-%m")
    return templates.TemplateResponse(request, "admin_revenue.html", {
        "R": R, "s": s, "e": e, "period": period, "fin": R.finance(s, e), "fu": R.funnel(), "att": R.attribution_report(s, e),
        "cst": R.costs(period), "mg": R.margin(period), "pub": R.public_summary(s, e), "notice": notice, "error": error})


@app.post("/admin/revenue/cost", dependencies=[Depends(_csrf.require_csrf)])
def admin_revenue_cost(request: Request, category: str = Form(""), alloc: str = Form(""), amount_thb: str = Form(""), period: str = Form(""),
                       basis: str = Form("actual"), note: str = Form("")):
    from . import revenue as R
    if not _is_admin(request) or not R.on():
        return _redirect("/login")
    try:
        R.add_cost(category, alloc, float(amount_thb), period=period, basis=basis, note=note, by=request.session.get("email") or "owner")
    except ValueError as ex:
        return _redirect("/admin/revenue?error=" + quote(str(ex)))
    return _redirect("/admin/revenue?notice=" + quote("บันทึกต้นทุนแล้ว"))


@app.post("/admin/revenue/adjustment", dependencies=[Depends(_csrf.require_csrf)])
def admin_revenue_adjustment(request: Request, kind: str = Form("refund"), amount: str = Form(""), receipt_number: str = Form(""), note: str = Form("")):
    from . import revenue as R
    if not _is_admin(request) or not R.on():
        return _redirect("/login")
    doc = next((d for d in db.list_acct_docs(kind="receipt", limit=100000) if d["number"] == receipt_number.strip()), None)
    if not doc or doc["status"] == "void":
        return _redirect("/admin/revenue?error=" + quote("ไม่พบใบเสร็จที่ใช้ได้เลขนี้"))
    try:
        rid = R.record_adjustment(kind, float(amount), ref=f"manual:{doc['number']}:{kind}:{amount}", lead_id=doc["lead_id"], receipt_id=doc["id"],
                                  note=note, by=request.session.get("email") or "owner")
    except ValueError as ex:
        return _redirect("/admin/revenue?error=" + quote(str(ex)))
    return _redirect("/admin/revenue?" + ("notice=" + quote("บันทึกแล้ว") if rid else "error=" + quote("รายการนี้บันทึกไว้แล้ว")))


@app.post("/admin/revenue/source/{lead_id}", dependencies=[Depends(_csrf.require_csrf)])
def admin_revenue_source(request: Request, lead_id: int, source: str = Form("")):
    from . import revenue as R, analytics
    if not _is_admin(request) or not R.on() or not db.get_lead(lead_id):
        return _redirect("/login")
    v = source if source in analytics.SOURCES else None
    with db.get_conn() as c:
        c.execute(db.q("UPDATE leads SET self_reported_source=? WHERE id=?"), (v, lead_id))
    return _redirect("/admin/revenue?notice=" + quote("บันทึกที่มาที่ลูกค้าบอกแล้ว"))


# ---------- stage 15: ส่งมอบตามขอบเขต + พื้นที่งานลูกค้า (flag delivery_v2) ----------
def _ws_of_tenant(request: Request, wid: int):
    from . import delivery
    ws = delivery.get(wid) if delivery.on() else None
    return ws if (ws and _tid(request) and ws["tenant_id"] == _tid(request)) else None


@app.get("/app/delivery")
def app_delivery(request: Request, notice: str = "", error: str = ""):
    from . import delivery
    if not _tid(request):
        return _redirect("/login")
    if not delivery.on():
        return Response("ไม่พบหน้า", status_code=404)
    views = [delivery.view(w["id"]) for w in delivery.list_all(_tid(request))]
    return templates.TemplateResponse(request, "app_delivery.html", {"views": views, "D": delivery, "notice": notice, "error": error, "admin": False})


@app.post("/app/delivery/{wid}/facts", dependencies=[Depends(_csrf.require_csrf)])
async def app_delivery_facts(request: Request, wid: int):
    from . import delivery, business_context as BC
    ws = _ws_of_tenant(request, wid)
    if not ws:
        return _redirect("/app/delivery")
    form = dict(await request.form())
    lead = db.get_lead(ws["lead_id"])
    v, err = BC.validate(form, lead)
    if err:
        return _redirect("/app/delivery?error=" + quote(" · ".join(err.values())))
    cur = delivery.facts(ws)["fields"]
    if any((cur.get(k) or "") != (v.get(k) or "") for k, _ in BC.FIELDS) or not delivery.facts(ws)["confirmed"]:
        BC.save(lead, v, "customer")
    ok, msg = delivery.confirm_facts(wid, form.get("approver") or "")
    return _redirect("/app/delivery?" + ("notice=" + quote("ยืนยันข้อมูลแล้ว") if ok else "error=" + quote(msg)))


@app.post("/app/delivery/{wid}/setup", dependencies=[Depends(_csrf.require_csrf)])
async def app_delivery_setup(request: Request, wid: int):
    """ฟอร์มเดียวของลูกค้า: ข้อมูลธุรกิจ + ผู้อนุมัติ + ใครแก้เว็บ · ไม่ผ่าน = แสดงหน้าเดิมพร้อมค่าที่กรอกไว้ (ไม่ต้องกรอกใหม่)"""
    from . import delivery, business_context as BC
    ws = _ws_of_tenant(request, wid)
    if not ws:
        return _redirect("/app/delivery")
    form = {k: str(v) for k, v in (await request.form()).items()}
    lead = db.get_lead(ws["lead_id"])
    v, err = BC.validate(form, lead)
    msg = " · ".join(err.values()) if err else ""
    if not msg:
        mode = form.get("mode") or "existing_team"
        if mode == "existing_team" and not (form.get("team_contact") or "").strip():
            msg = "ระบุชื่อและเบอร์/อีเมลของคนที่ดูแลเว็บ"
        elif not (form.get("approver") or "").strip():
            msg = "ระบุผู้อนุมัติงาน"
    if not msg:
        cur = delivery.facts(ws)
        if any((cur["fields"].get(k) or "") != (v.get(k) or "") for k, _ in BC.FIELDS) or not cur["confirmed"]:
            BC.save(lead, v, "customer")
        ok, msg = delivery.setup(wid, form.get("approver") or "", form.get("mode") or "existing_team", form.get("team_contact") or "", form.get("publish") == "1")
        if ok:
            return _redirect("/app/delivery?notice=" + quote("บันทึกแล้ว — ทีมเจอ.AI จะวัดผลและส่งแผนให้คุณอนุมัติ"))
    views = [delivery.view(w["id"]) for w in delivery.list_all(_tid(request))]
    return templates.TemplateResponse(request, "app_delivery.html", {"views": views, "D": delivery, "notice": "", "error": msg, "admin": False,
                                                                     "prefill": {wid: form}}, status_code=400)


@app.post("/app/delivery/{wid}/access", dependencies=[Depends(_csrf.require_csrf)])
def app_delivery_access(request: Request, wid: int, mode: str = Form(""), team_contact: str = Form(""), publish: str = Form("")):
    from . import delivery
    if not _ws_of_tenant(request, wid):
        return _redirect("/app/delivery")
    ok, msg = delivery.set_access(wid, mode, team_contact, publish_allowed=publish == "1")
    return _redirect("/app/delivery?" + ("notice=" + quote("บันทึกสิทธิ์เข้าถึงแล้ว") if ok else "error=" + quote(msg)))


@app.post("/app/delivery/{wid}/approve-plan", dependencies=[Depends(_csrf.require_csrf)])
def app_delivery_approve(request: Request, wid: int):
    from . import delivery
    ws = _ws_of_tenant(request, wid)
    if not ws:
        return _redirect("/app/delivery")
    ok, msg = delivery.approve_plan(wid, ws.get("approver") or request.session.get("email") or "customer")
    return _redirect("/app/delivery?" + ("notice=" + quote("อนุมัติแผนแล้ว") if ok else "error=" + quote(msg)))


@app.post("/app/delivery/items/{iid}/accept", dependencies=[Depends(_csrf.require_csrf)])
def app_delivery_accept(request: Request, iid: int):
    from . import delivery
    it = delivery.item(iid) if delivery.on() else None
    if not it or not _ws_of_tenant(request, it["workspace_id"]):
        return _redirect("/app/delivery")
    ok, msg = delivery.move(iid, "accept", "ลูกค้ารับงาน")
    return _redirect("/app/delivery?" + ("notice=" + quote("รับงานแล้ว") if ok else "error=" + quote(msg)))


@app.get("/admin/delivery")
def admin_delivery(request: Request, notice: str = "", error: str = ""):
    from . import delivery
    if not _is_admin(request):
        return _redirect("/login")
    if not delivery.on():
        return Response("ไม่พบหน้า", status_code=404)
    views = [delivery.view(w["id"]) for w in delivery.list_all()]
    return templates.TemplateResponse(request, "app_delivery.html", {"views": views, "D": delivery, "notice": notice, "error": error, "admin": True,
                                                                     "can_edit": staff.allowed(getattr(request.state, "staff", None), "/admin/delivery/items/0/start", "POST"),
                                                                     "offers": delivery.offer_drafts()})


@app.post("/admin/delivery/items/{iid}/{action}", dependencies=[Depends(_csrf.require_csrf)])
def admin_delivery_item(request: Request, iid: int, action: str, note: str = Form("")):
    from . import delivery
    if not _is_admin(request) or not delivery.on():
        return _redirect("/login")
    ok, msg = delivery.move(iid, action, note)
    return _redirect("/admin/delivery?" + ("notice=" + quote("อัปเดตงานแล้ว") if ok else "error=" + quote(msg)))


@app.post("/admin/delivery/{wid}/{action}", dependencies=[Depends(_csrf.require_csrf)])
def admin_delivery_ws(request: Request, wid: int, action: str, reason: str = Form(""), version: int = Form(0)):
    from . import delivery
    if not _is_admin(request) or not delivery.on() or not delivery.get(wid):
        return _redirect("/login")
    ok, msg = True, ""
    if action == "prepare":
        ok, msg = delivery.prepare(wid)
    elif action == "baseline":
        delivery.take_baseline(wid)
    elif action == "plan":
        ok, msg = delivery.plan(wid)
    elif action == "accept-scope":
        ok = delivery.accept_scope(wid, version, request.session.get("email") or "owner")
        msg = "" if ok else "ยอมรับขอบเขตเวอร์ชันนี้ไม่ได้"
    elif action == "block":
        delivery.set_blocked(wid, reason or "ติดปัญหา")
    elif action == "unblock":
        delivery.set_blocked(wid, "")
    elif action == "cancel":
        delivery.cancel(wid, reason)
    else:
        ok, msg = False, "ไม่รู้จักคำสั่ง"
    return _redirect("/admin/delivery?" + ("notice=" + quote("บันทึกแล้ว") if ok else "error=" + quote(msg)))


@app.post("/admin/tasks/rules", dependencies=[Depends(_csrf.require_csrf)])
def admin_tasks_rules(request: Request, tool: str = Form(""), on: str = Form("")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import agent_policy as AP
    ok, err = AP.set_standing_rule(tool, on == "1")
    return _redirect("/admin/tasks?notice=" + quote(err if not ok else (f"เปิดกฎประจำ {tool} แล้ว — เอเจนต์ทำงานนี้ได้โดยไม่ต้องอนุมัติทีละงาน" if on == "1" else f"ปิดกฎประจำ {tool} แล้ว")))


@app.post("/admin/tasks/plan")
def admin_tasks_plan(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    from . import orchestrator
    res = orchestrator.plan_and_run()
    note = f"CEO แจก {len(res['tasks'])} งาน" + (" (พักไว้ — หยุดฉุกเฉินอยู่)" if res["held"] else " กำลังทำ") if res["tasks"] else "วันนี้ไม่มีงานใหม่ที่ต้องแจก"
    return _redirect(f"/admin/tasks?notice={note}")


# ---------- Inbox: อีเมลที่ลีดตอบกลับ ----------
def _inbox_ctx(notice: str = "") -> dict:
    from . import inbox
    with db.get_conn() as c:
        rows = c.execute("SELECT * FROM inbox_messages ORDER BY id DESC LIMIT 100").fetchall()
    cfg = inbox.config()
    try:
        last = json.loads(db.get_setting("inbox_last") or "null")
    except Exception:
        last = None
    return {"rows": rows, "cats": inbox.CATS, "notice": notice, "imap": {"host": db.get_setting("imap_host") or "", "user": db.get_setting("imap_user") or "",
            "folder": db.get_setting("imap_folder") or "INBOX", "ready": bool(cfg)}, "addr": inbox.our_address(), "last": last,
            "hook_url": f"{_public_base()}/inbox/hook?secret={inbox.hook_secret()}",
            "pending": [d for d in db.list_decisions("proposed", 200) if d["kind"] == "reply"]}


@app.get("/admin/inbox")
def admin_inbox(request: Request, notice: str = ""):
    if not _is_admin(request):
        return _redirect("/app" if _tid(request) else "/login")
    return templates.TemplateResponse(request, "admin_inbox.html", _inbox_ctx(notice))


@app.post("/admin/inbox/settings")
def admin_inbox_settings(request: Request, host: str = Form(""), user: str = Form(""), password: str = Form(""), folder: str = Form("INBOX")):
    if not _is_admin(request):
        return _redirect("/login")
    from . import inbox
    inbox.save_config(host, user, password, folder)
    return _redirect("/admin/inbox?notice=บันทึกแล้ว — กด \"อ่านตอนนี้\" เพื่อทดสอบ")


@app.post("/admin/inbox/poll")
def admin_inbox_poll(request: Request):
    if not _is_admin(request):
        return _redirect("/login")
    from . import inbox
    try:
        r = inbox.poll()
        note = r.get("skipped") or f"ตรวจ {r['checked']} ฉบับ · ใหม่ {r['processed']}"
    except Exception as e:
        note = f"อ่านกล่องอีเมลไม่สำเร็จ: {type(e).__name__}: {redact(e)[:120]}"
    return _redirect(f"/admin/inbox?notice={note}")


@app.post("/inbox/hook")
async def inbox_hook(request: Request, secret: str = ""):
    """Cloudflare Email Worker ส่งอีเมลดิบมา (message.raw) · ต้องมีรหัสลับ"""
    from . import inbox
    import hmac as _hm
    if not secret or not _hm.compare_digest(secret, inbox.hook_secret()):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    raw = await request.body()
    if not raw or len(raw) > 5_000_000:
        return JSONResponse({"error": "empty or too large"}, status_code=400)
    m = inbox.parse_raw(raw)
    return JSONResponse(inbox.process(m))


# ---------- CRM งานขาย: กระดานดีล /admin/deals และฟอร์มบนหน้าลูกค้าเป้าหมาย (app/crm_web.py) ----------
from .crm_web import router as _crm_router   # noqa: E402
app.include_router(_crm_router)

# ---------- ทีมงานและสิทธิ์ /admin/staff (app/staff_web.py · กฎสิทธิ์ app/staff.py) ----------
from .staff_web import router as _staff_router   # noqa: E402
app.include_router(_staff_router)

# ---------- หน้าเว็บสาธารณะชุดใหม่ หลัง flag marketing_v2 (app/marketing_web.py · เทมเพลต app/templates/mk/) ----------
from .marketing_web import router as _mk_router   # noqa: E402
app.include_router(_mk_router)

# ---------- หน้านโยบาย /privacy /terms /data-deletion (app/legal.py) — เปิดเสมอ ไม่ขึ้นกับ flag ----------
from .legal import router as _legal_router   # noqa: E402
app.include_router(_legal_router)

# ---------- LINE Login หลัง flag line_login (app/line_login_web.py · logic app/line_login.py) ----------
from .line_login_web import router as _line_login_router   # noqa: E402
app.include_router(_line_login_router)

# ---------- ตัวแทนขายอิสระ หลัง flag sales_agents (app/agents_web.py · logic app/agents.py) ----------
from .agents_web import router as _agents_router   # noqa: E402
app.include_router(_agents_router)

# ---------- แดชบอร์ด · ผู้ใช้ทั้งหมด · ทีมขาย · บัญชีและแพ็กเกจ · รอยืนยันสลิป (app/people_web.py) ----------
from .people_web import router as _people_router   # noqa: E402
app.include_router(_people_router)
