"""แดชบอร์ดหลังบ้าน (/admin) — แผน LINE OA รอบ 3

8 กล่องเรียงตามความเร่งด่วน · จำนวนคนทุกตัวนับจาก people.rows() ชุดเดียวกับหน้า "ผู้ใช้ทั้งหมด" → กดตัวเลขแล้วได้รายชื่อเท่ากันเสมอ
แต่ละกล่องโชว์เฉพาะคนที่มีสิทธิ์หมวดนั้น · หน้าเดียวนี้อ่านอย่างเดียว ยกเว้นจำยอด MRR ของเดือน (ไว้เทียบเดือนถัดไป)"""
from __future__ import annotations

import datetime as dt
import json

from . import agents as A, c360, db, people

MRR_KEY, TARGET_KEY = "mrr_months", "revenue_target"
GROWTH = 1.10                                          # เป้าอัตโนมัติ = MRR สิ้นเดือนก่อน + 10%
TH_MONTH = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]


def _one(sql: str, args: tuple = ()) -> int:
    with db.get_conn() as c:
        return int(c.execute(db.q(sql), args).fetchone()["n"] or 0)


# ---------- ตัวเลขแจ้งบนเมนู (เบา เรียกทุกหน้า) ----------
def nav_counts(t) -> dict:
    """{slips, appts, agents, jobs} เฉพาะหมวดที่คนนี้เปิดได้"""
    out = {"slips": 0, "appts": 0, "agents": 0, "jobs": 0}
    try:
        if c360.can(t, "finance"):
            out["slips"] = _one("SELECT (SELECT COUNT(*) FROM payments WHERE status='pending') + (SELECT COUNT(*) FROM quotes WHERE status='claimed') + "
                                "(SELECT COUNT(*) FROM acct_docs WHERE kind='invoice' AND status='claimed') AS n")
        if c360.can(t, "sales.close"):
            out["appts"] = _one("SELECT COUNT(*) AS n FROM appointments WHERE status IN ('requested','pending_confirmation')")
        if c360.can(t, "partners.program"):
            out["agents"] = _one("SELECT COUNT(*) AS n FROM partners WHERE kind='agent' AND status='applied'")
        if c360.can(t, "agents"):
            out["jobs"] = _one("SELECT COUNT(*) AS n FROM jobs WHERE status='dead'")
    except Exception as e:
        print(f"dashboard · นับเมนูไม่สำเร็จ: {type(e).__name__}")
    return out


# ---------- รายได้ ----------
def _months() -> dict:
    try:
        v = json.loads(db.get_setting(MRR_KEY) or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def note_mrr(mrr: float, today: dt.date) -> None:
    """จำ MRR ล่าสุดของเดือนนี้ (ค่าสุดท้ายของเดือน = ฐานเทียบเดือนหน้า)"""
    m, k = _months(), today.strftime("%Y-%m")
    if m.get(k) != round(mrr, 2):
        m[k] = round(mrr, 2)
        db.set_setting(MRR_KEY, json.dumps(dict(sorted(m.items())[-24:])))


def prev_mrr(today: dt.date) -> float | None:
    k = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    return _months().get(k)


def target(mrr: float, today: dt.date) -> dict:
    """เป้ารายได้ประจำเดือนนี้: ตั้งเอง หรือ MRR เดือนก่อน + 10% (ยังไม่มีเดือนก่อน = ใช้ยอดวันนี้เป็นฐาน)"""
    raw = (db.get_setting(TARGET_KEY) or "").strip()
    if raw.isdigit() and int(raw):
        return {"value": int(raw), "auto": False}
    base = prev_mrr(today)
    base = mrr if base is None else base
    return {"value": int(round(base * GROWTH / 100.0) * 100) if base else 0, "auto": True}


def save_target(v: str) -> tuple[bool, str]:
    v = (v or "").replace(",", "").strip()
    if v and not (v.isdigit() and 0 < int(v) <= 100_000_000):
        return False, "ใส่เป้ารายได้เป็นตัวเลขบาทต่อเดือน หรือเว้นว่างเพื่อให้ระบบคิดให้"
    db.set_setting(TARGET_KEY, v)
    return True, f"ตั้งเป้ารายได้ {int(v):,} บาทต่อเดือนแล้ว" if v else "ให้ระบบคิดเป้าเอง: รายได้ประจำเดือนก่อน + 10%"


# ---------- กล่อง ----------
def _todo(t, rs, now) -> list[dict]:
    can = lambda a: c360.can(t, a)
    n = nav_counts(t)
    out = []

    def add(k, count, label, href, tone="orange"):
        if count:
            out.append({"key": k, "n": count, "label": label, "href": href, "tone": tone})
    add("slips", n["slips"], "สลิปรอยืนยัน", "/admin/payments", "red")
    if can("partners.program"):
        add("approve", sum(1 for r in rs if r.get("approve")), "ใบเสนอราคารออนุมัติ", "/admin/people?need=approve")
    if can("sales.close"):
        lo, hi = now.isoformat(timespec="minutes"), (now + dt.timedelta(hours=2)).isoformat(timespec="minutes")
        soon = _one("SELECT COUNT(*) AS n FROM appointments WHERE status='pending_confirmation' AND slot_start>=? AND slot_start<=?", (lo, hi))
        add("soon", soon, "นัดใน 2 ชม. ที่ยังไม่ยืนยัน", "/admin/appointments", "red")
        add("appts", n["appts"] - soon, "คำขอนัดใหม่", "/admin/appointments")
    add("agents", n["agents"], "ใบสมัครตัวแทน", "/admin/sales-agents")
    add("overdue", sum(1 for r in rs if r["stage"] == "overdue" and r.get("overdue_days", 0) > 7), "ลูกค้าค้างชำระเกิน 7 วัน", "/admin/people?tab=overdue", "red")
    f = people.clean({"owner": "none"})
    add("owner", len(people.match(rs, f)), "ยังไม่มีผู้ดูแล", "/admin/people?owner=none")
    add("jobs", n["jobs"], "งานระบบที่ล้ม", "/admin/jobs?status=dead", "red")
    return out


def _money(crm, today) -> dict:
    from . import accounting, crm_customers
    k = crm_customers.kpis(crm, today)
    s = accounting.summary(today.strftime("%Y-%m"))
    prev, tg = prev_mrr(today), target(k["mrr"], today)
    note_mrr(k["mrr"], today)
    return {"mrr": k["mrr"], "prev": prev, "diff": None if prev is None else round(k["mrr"] - prev), "got": s["received"], "got_n": s["receipts"], "overdue": k["overdue_amount"],
            "overdue_n": k["overdue_n"], "renew": k["renew_amount"], "renew_n": k["renew_n"], "target": tg, "manual": "" if tg["auto"] else tg["value"],
            "pct": min(100, round(k["mrr"] * 100 / tg["value"])) if tg["value"] else None, "active": k["active"]}


STEPS = [("audit", "ตรวจเว็บ"), ("line", "เพื่อน LINE"), ("meet", "นัดคุย"), ("quote", "เสนอราคา"), ("paid", "จ่ายเงิน")]


def _funnel(rs) -> dict:
    """คนที่ตรวจเว็บใน 30 วัน ไปได้ไกลถึงขั้นไหน (ข้ามขั้นได้ = นับว่าผ่านขั้นก่อนหน้าแล้ว)"""
    def side(v):
        out, prev = [], None
        for k, label in STEPS:
            n = len(people.match(rs, people.clean({"reach": k, "side": v})))
            out.append({"key": k, "label": label, "n": n, "drop": round((prev - n) * 100 / prev) if prev else None})
            prev = n
        return out
    allp, system, agent = side(""), side("system"), side("agent")
    top = allp[0]["n"] or 1
    return {"rows": [{**a, "pct": round(a["n"] * 100 / top), "system": s["n"], "agent": g["n"]} for a, s, g in zip(allp, system, agent)], "total": allp[0]["n"]}


def _sales(rs, now) -> dict:
    from . import agent_pool
    tm = people.teams(rs, now)
    m0 = now.date().replace(day=1).isoformat()
    with db.get_conn() as c:
        top = c.execute(db.q("SELECT l.partner_id AS pid, COUNT(*) AS n, SUM(q.net) AS v FROM quotes q JOIN leads l ON l.id=q.lead_id JOIN partners p ON p.id=l.partner_id "
                             "WHERE q.status='paid' AND q.paid_at>=? AND p.kind='agent' GROUP BY l.partner_id ORDER BY v DESC LIMIT 5"), (m0,)).fetchall()
    names = {r["pid"]: r["name"] for r in rs if r["pid"]}
    return {"active": sum(g["active"] for g in tm), "members": sum(g["members"] for g in tm), "pool": len(agent_pool.pool_leads()) if agent_pool.on() else None,
            "top": [{"name": names.get(r["pid"], f"ตัวแทน #{r['pid']}"), "n": r["n"], "v": r["v"], "href": f"/admin/sales-agents/{r['pid']}"} for r in top],
            "help": sorted((g for g in tm if g["help"]), key=lambda g: -len(g["help"]))[:4], "teams": len([g for g in tm if g["id"]])}


def _customers(rs) -> dict:
    cs = [r for r in rs if r["role"] == "customer"]
    ai = [r["ai"] for r in cs if r.get("ai") and r["ai"]["asked"]]
    return {"n": sum(1 for r in cs if r["stage"] in people.CUSTOMER_STAGES), "by": [(k, people.STAGES[k], sum(1 for r in cs if r["stage"] == k)) for k in people.CUSTOMER_STAGES],
            "ai": round(sum(a["last"] * 100 / a["asked"] for a in ai) / len(ai)) if ai else None, "ai_n": len(ai)}


def _line(now) -> dict:
    from . import line_oa
    cut = (now - dt.timedelta(days=7)).isoformat(timespec="seconds")
    return {"on": bool(line_oa.config()), "friends": _one("SELECT COUNT(*) AS n FROM line_friends WHERE is_friend=1"),
            "new": _one("SELECT COUNT(*) AS n FROM line_friends WHERE is_friend=1 AND followed_at>=?", (cut,)),
            "blocked": _one("SELECT COUNT(*) AS n FROM line_friends WHERE is_friend=0 AND blocked_at>=?", (cut,)), "quota": line_oa.quota()}


def _academy(now) -> dict:
    m0 = now.date().replace(day=1).isoformat()
    with db.get_conn() as c:
        ex = c.execute("SELECT e.*, p.display_name, p.name FROM academy_exams e JOIN partners p ON p.id=e.partner_id WHERE e.graded_at IS NOT NULL ORDER BY e.graded_at DESC LIMIT 1").fetchone()
    return {"learning": _one("SELECT COUNT(DISTINCT a.partner_id) AS n FROM academy_progress a JOIN partners p ON p.id=a.partner_id WHERE p.kind='agent' AND a.at>=?",
                             ((now - dt.timedelta(days=30)).isoformat(),)),
            "passed": _one("SELECT COUNT(DISTINCT partner_id) AS n FROM academy_exams WHERE passed=1 AND graded_at>=?", (m0,)),
            "last": {"name": ex["display_name"] or ex["name"], "score": ex["score"], "passed": bool(ex["passed"]), "at": str(ex["graded_at"])[:10], "href": f"/admin/sales-agents/{ex['partner_id']}"} if ex else None}


def _system() -> dict:
    from . import ai_visibility as AV, jobs
    import os
    n = jobs.counts()
    has = lambda spec: bool(db.get_setting(spec["db_key"]) or os.getenv(spec["env"]))
    router_ = has(AV.OPENROUTER)
    return {"engines": [{"label": e["label"], "on": has(e) or router_} for e in AV.ENGINES.values()], "queued": n.get("queued", 0) + n.get("running", 0), "dead": n.get("dead", 0),
            "waiting": _one("SELECT COUNT(*) AS n FROM decisions WHERE status='proposed'")}


def build(t, now: dt.datetime | None = None) -> dict:
    from . import crm_customers
    now = now or dt.datetime.now()
    can = lambda a: c360.can(t, a)
    crm = crm_customers.rows(now.date(), now)
    rs = people.rows(t, now, crm)
    out = {"todo": _todo(t, rs, now), "now": now, "scoped": c360.scoped(t), "month": f"{TH_MONTH[now.month]} {now.year + 543}"}
    for k, ok, fn in (("money", can("finance"), lambda: _money(crm, now.date())), ("funnel", can("sales"), lambda: _funnel(rs)),
                      ("sales", can("partners.program"), lambda: _sales(rs, now)), ("customers", can("customers.list"), lambda: _customers(rs)),
                      ("line", can("marketing") or can("settings"), lambda: _line(now)), ("academy", can("marketing"), lambda: _academy(now)), ("system", can("agents"), _system)):
        out[k] = fn() if ok else None
    return out
