"""หน้าหลังบ้านรอบ 3: แดชบอร์ด /admin · ผู้ใช้ทั้งหมด /admin/people · ทีมขาย /admin/teams · บัญชีและแพ็กเกจ /admin/accounts · รอยืนยันสลิป /admin/payments
สิทธิ์: main._staff_guard ตรวจตาม staff.RULES ก่อนถึงที่นี่ · รายแถว/รายกล่องกรองใน people.py และ dashboard.py"""
from __future__ import annotations

import datetime as dt
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from . import dashboard, db, deal_line, people, staff
from .csrf import require_csrf

router = APIRouter()
CSRF = [Depends(require_csrf)]
HOME = "/admin/people"


def _m():
    from . import main
    return main


def _staff(request: Request):
    """แถวทีมงาน หรือ None (ลูกค้า/ยังไม่ล็อกอิน)"""
    return _m()._staff_row(request) if request.session.get("is_admin") else None


def _out(request: Request) -> RedirectResponse:
    return RedirectResponse("/app" if request.session.get("tenant_id") else "/login", status_code=303)


def _by(request: Request) -> str:
    return request.session.get("email") or "ทีมงาน"


def _page(request: Request, name: str, **ctx):
    return _m().templates.TemplateResponse(request, name, {"notice": request.query_params.get("notice", "")[:300], "error": request.query_params.get("error", "")[:300], **ctx})


def _back(url: str, ok: bool, msg: str) -> RedirectResponse:
    """กลับหน้าผู้ใช้ทั้งหมดพร้อมตัวกรองเดิม (รับเฉพาะ path นี้ กันพาออกนอกเว็บ)"""
    from urllib.parse import parse_qsl, urlsplit
    u = urlsplit((url or "")[:500])
    keep = [(k, v) for k, v in parse_qsl(u.query) if k not in ("notice", "error")] if not u.netloc and u.path == HOME else []
    return RedirectResponse(f"{HOME}?{urlencode(keep + [('notice' if ok else 'error', msg)])}", status_code=303)


@router.get("/admin")
def home(request: Request):
    t = _staff(request)
    if t is None:
        return _out(request)
    return _page(request, "admin_dashboard.html", d=dashboard.build(t), can_target=staff.can(t, "finance", "edit"), ST=people.STAGES)


@router.post("/admin/dashboard/target", dependencies=CSRF)
def set_target(request: Request, target: str = Form("")):
    if _staff(request) is None:
        return _out(request)
    ok, msg = dashboard.save_target(target[:20])
    return RedirectResponse(f"/admin?{'notice' if ok else 'error'}={quote(msg)}", status_code=303)


@router.get("/admin/people")
def people_page(request: Request, page: int = 1):
    t = _staff(request)
    if t is None:
        return _out(request)
    c = people.context(t, dict(request.query_params), page)
    qs = lambda **k: HOME + "?" + urlencode({a: b for a, b in {**c["f"], **k}.items() if b and not (a == "tab" and b == "all")})
    return _page(request, "admin_people.html", **c, link=qs, here=qs(page=c["page"] if c["page"] > 1 else ""), templates_=people.TEMPLATES, note_max=people.NOTE_MAX,
                 csv=qs().replace(HOME + "?", HOME + ".csv?", 1), otext=people.text)


@router.get("/admin/people.csv")
def people_csv(request: Request):
    t = _staff(request)
    if t is None:
        return _out(request)
    f = people.clean(dict(request.query_params))
    rs = [r for r in people.match(people.rows(t), f) if people.in_tab(r, f["tab"])]
    return Response(people.csv_text(rs), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="jerai-people-{dt.date.today().isoformat()}.csv"', "Cache-Control": "no-store"})


@router.post("/admin/people/assign", dependencies=CSRF)
def people_assign(request: Request, key: str = Form(""), to: str = Form(""), expected: str = Form(""), reason: str = Form(""), back: str = Form("")):
    t = _staff(request)
    if t is None:
        return _out(request)
    return _back(back, *people.transfer(t, key[:40], to[:12], expected[:12], reason[:200], _by(request)))


@router.post("/admin/people/send", dependencies=CSRF)
def people_send(request: Request, key: str = Form(""), tpl: str = Form(""), note: str = Form(""), back: str = Form("")):
    t = _staff(request)
    if t is None:
        return _out(request)
    return _back(back, *people.send(t, key[:40], tpl[:10], note[:1000], _by(request)))


@router.get("/admin/teams")
def teams_page(request: Request):
    t = _staff(request)
    if t is None:
        return _out(request)
    return _page(request, "admin_teams.html", teams=people.teams(people.rows(t)), idle=people.IDLE_DAYS, money=staff.can(t, "customers.list"))


@router.get("/admin/accounts")
def accounts_page(request: Request):
    if _staff(request) is None:
        return _out(request)
    return _page(request, "admin_accounts.html", **{k: v for k, v in _m()._admin_ctx().items() if k != "error"})


@router.get("/admin/payments")
def payments_page(request: Request):
    if _staff(request) is None:
        return _out(request)
    m = _m()
    quotes = [{"q": q, "lead": db.get_lead(q["lead_id"])} for q in db.list_quotes(status="claimed", limit=200)]
    invs = [{"i": i, "lead": db.get_lead(i["lead_id"]) if i["lead_id"] else None} for i in db.list_acct_docs("invoice", "claimed", limit=200)]
    ctx = m._admin_ctx()
    return _page(request, "admin_payments.html", reasons=deal_line.REASONS, pending=ctx["pending_payments"], plans=ctx["plans"], addon_labels=ctx["addon_labels"], quotes=quotes, invs=invs)
