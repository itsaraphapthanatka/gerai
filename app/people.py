"""ผู้ใช้ทั้งหมด (/admin/people) + ขั้นเส้นทางชุดเดียว + ป้ายผู้ดูแล — แผน LINE OA รอบ 3

- `stage_of_lead` / `stage_of_customer` = ที่เดียวที่บอกว่าใครอยู่ขั้นไหน · แดชบอร์ด (app/dashboard.py) นับจาก `rows()` ชุดเดียวกัน ตัวเลขจึงตรงกับรายชื่อเสมอ
- 1 แถว = 1 ลูกค้า/ธุรกิจ: ลีดของโดเมนเดียวกันรวมเป็นแถวเดียว (ยกเว้นคนละตัวแทนดูแล) · ลีดที่จ่ายแล้วรวมกับบัญชีลูกค้า
- เห็นตามสิทธิ์เดิม: ลีด = c360.lead_visible (ฝ่ายขายเห็นเฉพาะที่ว่างหรือของตัวเอง) · ลูกค้า = customers.list · ตัวแทน = partners.program · ทีมงาน = staff
- ไม่ส่ง LINE user id ออกหน้าเว็บ (เพื่อนที่ยังไม่มีลีดใช้รหัสย่อทางเดียว)
- เจ้าของลูกค้าเก็บที่ tenants.owner_partner_id / owner_staff_id บันทึกตอนจ่ายเงิน · การย้ายเก็บใน owner_history · ไม่กระทบค่าคอม (คิดจากลีดเดิม)"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io

from . import agents as A, c360, db, leads as L, quotes as Q, staff

STAGES = {  # key: (ชื่อ, สี)
    "friend": ("เพื่อนใหม่", "grey"), "new": ("ลีดใหม่", "peach"), "talk": ("กำลังคุย", "orange"), "meet": ("นัดแล้ว", "blue"),
    "quote": ("เสนอราคา", "purple"), "onboard": ("ลูกค้าเริ่มงาน", "mint"), "customer": ("ลูกค้า", "green"), "renew": ("ใกล้ต่ออายุ", "yellow"),
    "overdue": ("ค้างชำระ", "red"), "paused": ("พักบริการ", "darkred"), "gone": ("ออกไปแล้ว", "darkgrey")}
CUSTOMER_STAGES = ("onboard", "customer", "renew", "overdue", "paused")
OPEN_STAGES = ("friend", "new", "talk", "meet", "quote")
TABS = [("all", "ทั้งหมด"), ("lead", "ลีด"), ("talk", "กำลังคุย"), ("quote", "เสนอราคา"), ("customer", "ลูกค้า"), ("renew", "ใกล้ต่ออายุ"),
        ("overdue", "ค้างชำระ"), ("agent", "ตัวแทน"), ("lead_agent", "หัวหน้าทีม"), ("staff", "ทีมงาน"), ("gone", "ออกไปแล้ว")]
COLD_SOURCES = ("prospect", "import")                 # ระบบหาเอง/นำเข้า: ยังไม่ได้ติดต่อเรา → ไม่นับเป็น "ยังไม่มีผู้ดูแล" จนกว่าจะเริ่มคุย
RENEW_DAYS, ONBOARD_DAYS, PER_PAGE = 30, 30, 50
REACH = {"audit": 1, "line": 2, "meet": 3, "quote": 4, "paid": 5}   # ช่องทางขาย 30 วันบนแดชบอร์ด
NOTE_MAX = 300
LEAD_COLS = ("id,created_at,updated_at,site_url,domain,name,email,contact,source,src,status,score,audit_at,token,package,monthly_thb,deal_value,partner_id,"
             "owner_staff_id,pool_at,pool_claimed_at,line_user_id,next_action,next_at,agent_status,agent_follow_at,last_contacted_at,unsub_at")


def _g(row, k, default=None):
    try:
        v = row[k]
        return default if v is None else v
    except (KeyError, IndexError):
        return default


def _date(s):
    try:
        return dt.datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def ukey(uid: str) -> str:
    """รหัสย่อทางเดียวของเพื่อน LINE (ใช้ในหน้าเว็บแทน user id)"""
    return "f" + hashlib.sha256(uid.encode()).hexdigest()[:20]


# ---------- ขั้นเส้นทาง ----------
def quote_open(q, today: str) -> bool:
    """ใบเสนอราคาที่ลูกค้าถืออยู่: ส่งแล้วและยังไม่หมดอายุ (ลูกค้ายืนยัน/แจ้งโอนแล้ว = ยังนับแม้เลยวัน)"""
    if q["status"] in ("accepted", "claimed"):
        return True
    return q["status"] in ("sent", "viewed") and (not q["valid_until"] or str(q["valid_until"])[:10] >= today)


def stage_of_lead(l, quotes=(), met: bool = False, blocked: bool = False, today: str | None = None) -> str:
    """met = มีนัดที่ยืนยันแล้วและยังไม่ถึงวัน · blocked = บล็อก OA อยู่ (นับว่าออกไปแล้วเมื่อไม่มีช่องทางอื่น)"""
    today = today or dt.date.today().isoformat()
    st, ag = l["status"], _g(l, "agent_status", "new")
    if st == "won":
        return "customer"
    if st in ("lost", "unsubscribed") or _g(l, "unsub_at") or ag in ("not_interested", "lost"):
        return "gone"
    if any(quote_open(q, today) for q in quotes):
        return "quote"
    if met:
        return "meet"
    if blocked and not _g(l, "email"):
        return "gone"
    if st in ("contacted", "replied", "call", "met", "quoted") or ag != "new" or _g(l, "last_contacted_at"):
        return "talk"
    return "new"


def stage_of_customer(r: dict, disabled: bool = False) -> str:
    """r = แถวจาก crm_customers.rows()"""
    if disabled:
        return "paused"
    if not r["active"]:
        return "paused" if r["pay"]["key"] == "overdue" else "gone"
    if r["pay"]["key"] == "overdue":
        return "overdue"
    if r["next_in"] is not None and r["next_in"] <= RENEW_DAYS and r["days"] > ONBOARD_DAYS:
        return "renew"
    return "onboard" if r["days"] <= ONBOARD_DAYS else "customer"


# ---------- ผู้ดูแล ----------
class Owners:
    """แปลง partner_id / owner_staff_id / กองลีด เป็นป้ายผู้ดูแล 2 ส่วน"""

    def __init__(self, partners=None):
        from . import agent_pool
        self.p = {p["id"]: p for p in (partners if partners is not None else db.list_partners(limit=100000))}
        self.staff = c360.staff_names()
        self.off = {s["id"] for s in db.list_staff() if s["disabled"]}
        self.pool_on, self.pool_days = agent_pool.on(), agent_pool.POOL_DAYS

    def agent(self, pid) -> dict:
        p = self.p[pid]
        lead = self.p.get(_g(p, "team_lead_id"))
        name = A.name_of(p) + (" (พักอยู่)" if p["status"] != "active" else "")
        team = f"ทีม {A.name_of(lead)}" if lead is not None else ("หัวหน้าทีม" if _g(p, "is_team_lead") else "")
        return {"kind": "agent", "side": "ตัวแทน", "name": name, "team": team, "pid": pid, "sid": None, "token": f"a{pid}",
                "team_id": lead["id"] if lead is not None else (pid if _g(p, "is_team_lead") else None), "note": "", "none": False}

    def system(self, sid, note: str = "", cold: bool = False) -> dict:
        d = {"kind": "staff" if sid else "none", "side": "เจ้าของระบบ", "team": "", "pid": None, "sid": sid, "team_id": None, "note": note,
             "token": f"s{sid}" if sid else "none", "none": not sid and not cold}
        d["name"] = (self.staff.get(sid, f"ทีมงาน #{sid}") + (" (ปิดบัญชี)" if sid in self.off else "")) if sid else ("ระบบหาเอง ยังไม่ทัก" if cold else "ยังไม่มอบหมาย")
        return d

    def lead(self, l, cold: bool = False) -> dict:
        p = self.p.get(_g(l, "partner_id"))
        if p is not None and A.is_agent(p):
            o = self.agent(p["id"])
            if _g(l, "pool_claimed_at") and _g(l, "agent_status", "new") == "new":
                due = (_date(l["pool_claimed_at"]) + dt.timedelta(days=self.pool_days)).date()
                o["note"] = f"รับจากกอง เหลือ {max(0, (due - dt.date.today()).days)} วันก่อนคืน"
            return o
        note = f"พันธมิตร {A.name_of(p)} แนะนำ" if p is not None else ""
        if _g(l, "owner_staff_id"):
            return self.system(l["owner_staff_id"], note)
        if self.pool_on and _g(l, "pool_at") and p is None:
            return {**self.system(None), "kind": "pool", "side": "พูล", "name": "รอตัวแทนรับ", "token": "pool", "none": False}
        return self.system(None, note, cold)

    def tenant(self, t) -> dict:
        p = self.p.get(_g(t, "owner_partner_id"))
        if p is not None and A.is_agent(p):
            return self.agent(p["id"])
        return self.system(_g(t, "owner_staff_id"))


def text(o: dict) -> str:
    return f"{o['side']} · {o['name']}" + (f" ({o['team']})" if o["team"] else "")


def save_owner(tenant_id: int, lead, by: str = "ระบบ") -> bool:
    """ลูกค้าจ่ายเงินแล้ว → จำว่าใครดูแล (ตัวแทนของลีด หรือพนักงานที่รับลีด) · ตั้งไว้แล้วไม่ทับ"""
    t = db.get_tenant(tenant_id)
    if t is None or t["is_admin"] or _g(t, "owner_partner_id") or _g(t, "owner_staff_id"):
        return False
    p = db.get_partner(lead["partner_id"]) if _g(lead, "partner_id") else None
    pid = p["id"] if p is not None and A.is_agent(p) else None
    sid = None if pid else _g(lead, "owner_staff_id")
    if not pid and not sid:
        return False
    return _set_tenant_owner(t, pid, sid, "ผู้ดูแลตอนจ่ายเงิน", by)


def _set_tenant_owner(t, pid, sid, reason: str, by: str) -> bool:
    ow = Owners()
    old = ow.tenant(t)
    with db.get_conn() as c:                           # เปลี่ยนเฉพาะเมื่อผู้ดูแลยังเป็นคนที่ผู้กดเห็นอยู่
        n = c.execute(db.q("UPDATE tenants SET owner_partner_id=?, owner_staff_id=? WHERE id=? AND COALESCE(owner_partner_id,0)=? AND COALESCE(owner_staff_id,0)=?"),
                      (pid, sid, t["id"], _g(t, "owner_partner_id", 0), _g(t, "owner_staff_id", 0))).rowcount
        if n:
            c.execute(db.q("INSERT INTO owner_history(created_at,tenant_id,from_label,to_label,reason,by_who) VALUES(?,?,?,?,?,?)"),
                      (db.now(), t["id"], text(old), text(ow.agent(pid) if pid else ow.system(sid)), reason[:200], by))
    return bool(n)


def owner_history(tenant_id: int, limit: int = 20) -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM owner_history WHERE tenant_id=? ORDER BY id DESC LIMIT ?"), (tenant_id, limit)).fetchall()


def backfill_owners() -> int:
    """ครั้งเดียวตอนเปิดระบบ: ลูกค้าที่จ่ายก่อนมีคอลัมน์ผู้ดูแล → ใช้ผู้ดูแลของลีดในใบที่จ่ายล่าสุด"""
    if db.get_setting("owner_backfill") == "1":
        return 0
    n, seen = 0, set()
    for q in db.list_quotes(status="paid", limit=100000):
        if q["tenant_id"] and q["tenant_id"] not in seen:
            seen.add(q["tenant_id"])
            lead = db.get_lead(q["lead_id"])
            n += bool(lead and save_owner(q["tenant_id"], lead, "ระบบ (ข้อมูลเดิม)"))
    db.set_setting("owner_backfill", "1")
    return n


# ---------- รวมทุกคน ----------
def _group(rows, k) -> dict:
    out: dict = {}
    for r in rows:
        out.setdefault(r[k], []).append(r)
    return out


def _next(text_: str, at: str | None = None, now: str = "") -> dict:
    return {"text": text_, "at": (at or "")[:16].replace("T", " "), "late": bool(at and now and at < now)}


def _row(**k) -> dict:
    d = {"key": "", "role": "lead", "name": "", "sub": "", "stage": "new", "owner": None, "line": "none", "email": False, "next": _next(""), "value": None,
         "unit": "", "last": "", "created": "", "source": "", "href": "", "lead_id": None, "tenant_id": None, "pid": None, "reach": 0, "cohort": False,
         "more": 0, "can_send": False, "can_assign": False, "trial": False, "find": ""}
    d.update(k)
    d["stage_label"], d["tone"] = STAGES.get(d["stage"], ("", "grey")) if d["stage"] else ("", "grey")
    return d


def rows(t, now: dt.datetime | None = None, crm: list | None = None) -> list[dict]:
    """ทุกคนที่ผู้ดูคนนี้มีสิทธิ์เห็น · เรียงตามความเคลื่อนไหวล่าสุด"""
    from . import crm_customers
    now = now or dt.datetime.now()
    nowi, today = now.isoformat(timespec="seconds"), now.date().isoformat()
    see = {"lead": c360.can(t, "sales"), "cust": c360.can(t, "customers.list"), "agent": c360.can(t, "partners.program"),
           "staff": c360.can(t, "staff"), "acc": c360.can(t, "accounts")}
    c360_on = c360.enabled()
    with db.get_conn() as c:
        leads = c.execute(f"SELECT {LEAD_COLS} FROM leads ORDER BY id DESC").fetchall()
        quotes = c.execute("SELECT * FROM quotes ORDER BY id DESC").fetchall()
        meets = {r["lead_id"] for r in c.execute(db.q("SELECT lead_id FROM appointments WHERE status='confirmed' AND slot_start>=? UNION "
                                                      "SELECT lead_id FROM agent_meetings WHERE status='confirmed' AND slot_start>=?"), (today, today)).fetchall()}
        ever = {r["lead_id"] for r in c.execute("SELECT lead_id FROM appointments WHERE status IN ('confirmed','completed','no_show') UNION "
                                                "SELECT lead_id FROM agent_meetings WHERE status IN ('confirmed','held','no_show')").fetchall()}
        ev = {r["lead_id"]: r["t"] for r in c.execute("SELECT lead_id, MAX(created_at) AS t FROM lead_events GROUP BY lead_id").fetchall()}
        friends = {r["user_id"]: r for r in c.execute("SELECT * FROM line_friends").fetchall()}
        idents = {r["line_user_id"]: r for r in c.execute("SELECT * FROM line_identities").fetchall()}
    partners = db.list_partners(limit=100000)
    ow = Owners(partners)
    tenants = {x["id"]: x for x in db.list_all_tenants()}
    ql = _group(quotes, "lead_id")
    crm = crm_customers.rows(now.date(), now) if crm is None else crm
    crm_by = {r["tenant_id"]: r for r in crm}
    by_domain = {c360.account_key(r["domain"]): r["tenant_id"] for r in crm if r["domain"]}
    tenant_of = {q["lead_id"]: q["tenant_id"] for q in reversed(quotes) if q["status"] == "paid" and q["tenant_id"]}
    by_email = {(x["email"] or "").lower(): x["id"] for x in tenants.values() if not x["is_admin"]}
    month_ago = (now - dt.timedelta(days=30)).isoformat(timespec="seconds")
    sales_edit, cust_edit, agent_edit = c360.can(t, "sales.inbound", "edit"), c360.can(t, "customers.list", "edit"), c360.can(t, "partners.program", "edit")

    def line_of(uid):
        if not uid:
            return "none"
        f = friends.get(uid)
        return "blocked" if f is not None and not f["is_friend"] else "friend"

    def reach_of(l):
        qs = ql.get(l["id"], ())
        if l["status"] == "won" or any(q["status"] == "paid" for q in qs):
            return 5
        if any(q["status"] in ("sent", "viewed", "accepted", "claimed", "expired") for q in qs):
            return 4
        return 3 if l["id"] in ever else 2 if _g(l, "line_user_id") else 1

    out, groups, used, trial_used = [], {}, set(), set()
    for l in leads:
        if _g(l, "line_user_id"):
            used.add(l["line_user_id"])                # เพื่อนคนนี้มีลีดแล้ว (แม้ผู้ดูจะไม่มีสิทธิ์เห็นลีดนั้น)
        dom = c360.account_key(l["domain"])
        tid = tenant_of.get(l["id"]) or by_domain.get(dom)
        if tid not in crm_by:
            tid = None
        if tid and see["cust"]:
            groups.setdefault(("c", tid), []).append(l)
        elif see["lead"] and c360.lead_visible(t, l):
            groups.setdefault(("l", dom or l["id"], l["partner_id"] if _g(l, "partner_id") in ow.p and A.is_agent(ow.p[l["partner_id"]]) else 0), []).append(l)

    def cohort(ls):
        return any((x["created_at"] or "") >= month_ago and _g(x, "audit_at") and x["source"] not in COLD_SOURCES for x in ls)

    def last_of(ls):
        return max([str(v) for x in ls for v in (ev.get(x["id"]), _g(x, "last_contacted_at"), _g(x, "audit_at"), x["created_at"]) if v] or [""])

    if see["cust"]:
        for r in crm:
            tn, ls = tenants.get(r["tenant_id"]), groups.pop(("c", r["tenant_id"]), [])
            if tn is None:
                continue
            trial_used.add(tn["id"])
            st = stage_of_customer(r, bool(tn["disabled"]))
            uid = next((x["line_user_id"] for x in ls if _g(x, "line_user_id")), None)
            pay = r["pay"]
            nx = (_next(f"ตามยอดค้าง ฿{pay['amount']:,.0f}" if pay["amount"] else pay["label"], (now - dt.timedelta(days=max(1, pay["overdue_days"]))).isoformat(), nowi)
                  if pay["key"] == "overdue" else _next("ตรวจยอดที่แจ้งชำระ") if pay["key"] == "claimed"
                  else _next("ต่ออายุ", r["next_date"].isoformat()) if st == "renew" else _next(r["flags"][0]["label"]) if r["flags"] else _next("ดูแลตามรอบ"))
            nx["at"] = "" if pay["key"] == "overdue" else nx["at"]
            out.append(_row(key=f"c{tn['id']}", role="customer", name=r["name"], sub=r["domain"] or r["email"], stage=st, owner=ow.tenant(tn), line=line_of(uid),
                            email=not (tn["email"] or "").endswith(".local"), next=nx, value=round(r["mrr"]) if r["has_quote"] else None, unit="/เดือน",
                            last=last_of(ls) or tn["created_at"], created=r["since"].isoformat() if r["since"] else tn["created_at"][:10],
                            source=L.SOURCES.get(ls[0]["source"], ls[0]["source"]) if ls else "", src=ls[0]["source"] if ls else "", tenant_id=tn["id"],
                            lead_id=r["lead_id"] if see["lead"] else None, reach=5, cohort=cohort(ls), overdue_days=pay["overdue_days"], plan=r["plan_label"], ai=r["ai"],
                            href=(f"/admin/c360/{r['domain']}" if c360_on and r["domain"] else f"/admin/customers?q={tn['email']}"),
                            can_send=bool(uid) and cust_edit, can_assign=cust_edit, find=f"{tn['email']} {(r['brand'] or {}).get('name', '')}"))
    for key, ls in groups.items():
        l = next((x for x in ls if x["status"] not in ("lost", "unsubscribed")), ls[0])     # ใหม่สุดที่ยังเดินอยู่
        qs = [q for x in ls for q in ql.get(x["id"], ())]
        uid = _g(l, "line_user_id") or next((x["line_user_id"] for x in ls if _g(x, "line_user_id")), None)
        ln = line_of(uid)
        st = stage_of_lead(l, qs, any(x["id"] in meets for x in ls), ln == "blocked", today)
        cold = l["source"] in COLD_SOURCES and st == "new"
        at = _g(l, "next_at") if _g(l, "next_action") else _g(l, "agent_follow_at")
        oq = next((q for q in qs if quote_open(q, today)), None)
        nx = (_next("") if st == "gone" else _next(l["next_action"], at, nowi) if _g(l, "next_action") else _next("กลับมาคุย", at, nowi) if at
              else _next("ตรวจสลิป") if oq is not None and oq["status"] == "claimed"
              else _next("ตามใบเสนอราคา", str(oq["valid_until"] or "")[:10]) if oq is not None and st == "quote"
              else _next({"new": "ทักครั้งแรก", "talk": "ตั้งงานถัดไป", "meet": "เตรียมคุยตามนัด", "customer": "ดูแลลูกค้า"}.get(st, "")))
        val = _deal(l, qs)
        tid = by_email.get((_g(l, "email", "") or "").lower())
        if tid and tid not in crm_by:
            trial_used.add(tid)
        out.append(_row(key=f"l{l['id']}", role="lead", name=_g(l, "name") or l["domain"], sub=l["domain"] if _g(l, "name") else (_g(l, "email") or ""), stage=st,
                        owner=ow.lead(l, cold), line=ln, email=bool(_g(l, "email")), next=nx, value=val, unit="/เดือน" if val else "", last=last_of(ls),
                        created=min(x["created_at"] for x in ls), approve=any(q["status"] == "draft" and _g(q, "approval") == "pending" for q in qs), source=L.SOURCES.get(l["source"], l["source"]), src=l["source"], lead_id=l["id"], more=len(ls) - 1,
                        reach=max(reach_of(x) for x in ls), cohort=cohort(ls), trial=bool(tid and tid not in crm_by), stale=st == "new" and not cold and l["created_at"] < (now - dt.timedelta(days=2)).isoformat(),
                        href=f"/admin/c360/{c360.account_key(l['domain'])}" if c360_on else f"/admin/leads/{l['id']}",
                        can_send=bool(uid) and sales_edit and st != "gone" and not _g(l, "unsub_at"), can_assign=sales_edit,
                        find=" ".join(str(x) for x in (l["domain"], _g(l, "email", ""), _g(l, "contact", "")))))
    if see["acc"]:                                     # บัญชีทดลองที่ไม่ได้มาจากลีดและยังไม่เคยจ่าย
        for tn in tenants.values():
            if not tn["is_admin"] and tn["id"] not in crm_by and tn["id"] not in trial_used:
                out.append(_row(key=f"c{tn['id']}", role="trial", name=tn["name"] or tn["email"], sub=tn["email"], stage="gone" if tn["disabled"] else "new", owner=ow.tenant(tn),
                                email=not (tn["email"] or "").endswith(".local"), next=_next("ชวนเลือกแพ็กเกจ"), last=tn["created_at"], created=tn["created_at"], source="บัญชีทดลอง",
                                src="trial", tenant_id=tn["id"], trial=True, href="/admin/accounts", can_assign=cust_edit))
    ag_uids = {p["line_uid"]: p for p in partners if _g(p, "line_uid")}
    from . import line_oa
    st_uids = set(line_oa.staff_links().values()) | {line_oa.owner_id() or ""}
    if see["lead"]:
        for uid in {*friends, *idents} - used - set(ag_uids) - st_uids:
            f, i = friends.get(uid), idents.get(uid)
            if i is not None and _g(i, "staff_tenant_id"):
                continue
            ln = line_of(uid)
            at = str((f["blocked_at"] if ln == "blocked" else f["followed_at"]) or f["updated_at"]) if f is not None else i["created_at"]
            out.append(_row(key=ukey(uid), role="friend", name=(i["display_name"] if i is not None else "") or "เพื่อน LINE (ยังไม่ทราบชื่อ)", sub="ยังไม่ได้ส่งเว็บมาตรวจ",
                            stage="gone" if ln == "blocked" else "friend", owner=ow.system(None, cold=True) | {"name": "ยังไม่มีลีด"}, line=ln, last=at, created=at,
                            next=_next("" if ln == "blocked" else "ชวนตรวจเว็บฟรี"), source="LINE OA", src="line", can_send=sales_edit and ln == "friend" and f is not None))
    if see["agent"]:
        last = agent_activity()
        for p in partners:
            if A.is_agent(p) and p["status"] not in ("rejected", "prospect"):
                o = ow.agent(p["id"])
                st = {"applied": "รออนุมัติ", "active": "ใช้งานอยู่", "paused": "พักอยู่"}.get(p["status"], p["status"])
                r = _row(key=f"p{p['id']}", role="lead_agent" if _g(p, "is_team_lead") else "agent", name=A.name_of(p), sub=_g(p, "email", ""), stage=None,
                         owner={**o, "side": "ทีม", "name": o["team"].removeprefix("ทีม ") if _g(p, "team_lead_id") else "หัวหน้าทีม" if _g(p, "is_team_lead") else "ไม่มีหัวหน้า", "team": ""},
                         line=line_of(_g(p, "line_uid")), email=bool(_g(p, "email")), last=last.get(p["id"]) or p["created_at"], created=p["created_at"], source="ตัวแทน", src="agent_self",
                         next=_next("ตรวจใบสมัคร" if p["status"] == "applied" else ""), href=f"/admin/sales-agents/{p['id']}", pid=p["id"],
                         can_send=bool(_g(p, "line_uid")) and agent_edit and p["status"] == "active", active=last.get(p["id"]))
                r["stage_label"], r["tone"] = st, {"active": "green", "applied": "orange"}.get(p["status"], "darkgrey")
                out.append(r)
    if see["staff"]:
        by_line = db.line_staff_identities()
        links = line_oa.staff_links()
        for s in db.list_staff():
            r = _row(key=f"s{s['id']}", role="staff", name=s["name"] or s["email"], sub=s["email"], stage=None, owner={**ow.system(s["id"]), "name": staff.role_label(s)},
                     line="friend" if s["id"] in links or s["id"] in by_line else "none", email=True, last=s["last_seen"] or s["created_at"], created=s["created_at"],
                     source="ทีมงาน", src="staff", href="/admin/staff")
            r["stage_label"], r["tone"] = ("ปิดบัญชี", "darkgrey") if s["disabled"] else ("ใช้งานอยู่", "green")
            out.append(r)
    out.sort(key=lambda r: (r["role"] != "staff", str(r["last"] or "")), reverse=True)
    return out


def _deal(l, qs):
    """มูลค่าต่อเดือนที่มีที่มา (ตั้งเอง/ใบเสนอราคา/ยอดที่จ่าย) · ไม่เดาจากราคาแพ็กเกจ"""
    from . import crm
    v = crm.deal_value(l, qs)
    return v["value"] if v["src"] != "list" else None


def agent_activity() -> dict:
    """{partner_id: เวลาเคลื่อนไหวล่าสุด} นิยามเดียวกับ agents.last_active แต่ถามครั้งเดียวทุกคน"""
    out: dict = {}
    with db.get_conn() as c:
        got = [(str(r["k"])[6:], r["t"]) for r in c.execute(db.q("SELECT actor AS k, MAX(created_at) AS t FROM lead_events WHERE actor LIKE ? GROUP BY actor"), ("agent:%",)).fetchall()]
        for tb, col in (("academy_progress", "at"), ("agent_replies", "created_at"), ("agent_ai_log", "created_at")):
            got += [(str(r["k"]), r["t"]) for r in c.execute(f"SELECT partner_id AS k, MAX({col}) AS t FROM {tb} GROUP BY partner_id").fetchall()]
    for k, v in got:
        if k.isdigit() and v and str(v) > out.get(int(k), ""):
            out[int(k)] = str(v)
    return out


# ---------- แท็บ ตัวกรอง ----------
def in_tab(r: dict, tab: str) -> bool:
    if tab == "all":
        return True
    if tab == "lead":
        return r["role"] in ("lead", "friend", "trial") and r["stage"] in ("friend", "new")
    if tab == "talk":
        return r["stage"] in ("talk", "meet")
    if tab == "customer":
        return r["stage"] in CUSTOMER_STAGES
    if tab == "overdue":
        return r["stage"] in ("overdue", "paused")
    if tab == "agent":
        return r["role"] in ("agent", "lead_agent")
    if tab in ("lead_agent", "staff"):
        return r["role"] == tab
    return r["stage"] == tab


def _owner_ok(r: dict, v: str) -> bool:
    o = r["owner"]
    if v == "none":                                    # ต้องมอบหมาย: ยังเดินอยู่และไม่มีคนดูแล
        return r["role"] in ("lead", "customer", "trial") and o["none"] and r["stage"] != "gone"
    if r["role"] in ("agent", "lead_agent", "staff"):
        return v[:1] == "t" and o.get("team_id") == int(v[1:]) if v[1:].isdigit() else False
    if v == "system":
        return o["side"] == "เจ้าของระบบ"
    if v in ("agent", "pool"):
        return o["kind"] == v
    if v[:1] == "t" and v[1:].isdigit():
        return o.get("team_id") == int(v[1:])
    return o["token"] == v


def clean(f: dict) -> dict:
    """ตัวกรองจาก URL → ค่าที่รู้จักเท่านั้น"""
    g = lambda k, n=60: str(f.get(k) or "").strip()[:n]
    out = {"tab": g("tab") if g("tab") in dict(TABS) else "all", "q": g("q", 100), "owner": g("owner", 12), "src": g("src", 20), "line": g("line", 10),
           "days": g("days", 3) if g("days", 3) in ("7", "30", "90") else "", "stage": g("stage", 12) if g("stage", 12) in STAGES else "",
           "need": g("need", 8) if g("need", 8) == "approve" else "",
           "reach": g("reach", 6) if g("reach", 6) in REACH else "", "side": g("side", 6) if g("side", 6) in ("system", "agent") else ""}
    if out["owner"] not in ("none", "system", "agent", "pool") and not (out["owner"][:1] in "ast" and out["owner"][1:].isdigit()):
        out["owner"] = ""
    if out["line"] not in ("friend", "blocked", "none"):
        out["line"] = ""
    return out


def match(rs: list[dict], f: dict, now: dt.datetime | None = None) -> list[dict]:
    """ทุกตัวกรองยกเว้นแท็บ"""
    s = f["q"].lower()
    cut = ((now or dt.datetime.now()) - dt.timedelta(days=int(f["days"]))).isoformat() if f["days"] else ""
    return [r for r in rs if (not s or s in f"{r['name']} {r['sub']} {r['find']} {r['owner']['name']}".lower())
            and (not f["owner"] or _owner_ok(r, f["owner"])) and (not f["src"] or r.get("src") == f["src"]) and (not f["line"] or r["line"] == f["line"])
            and (not cut or str(r["created"]) >= cut[:10]) and (not f["stage"] or r["stage"] == f["stage"])
            and (not f["need"] or r.get(f["need"]))
            and (not f["reach"] or (r["cohort"] and r["reach"] >= REACH[f["reach"]]))
            and (not f["side"] or r["role"] in ("lead", "customer") and (r["owner"]["kind"] == "agent") == (f["side"] == "agent"))]


def context(t, params: dict, page: int = 1) -> dict:
    f = clean(params)
    rs = rows(t)
    got = match(rs, f)
    counts = {k: sum(1 for r in got if in_tab(r, k)) for k, _ in TABS}
    shown = [r for r in got if in_tab(r, f["tab"])]
    pages = max(1, -(-len(shown) // PER_PAGE))
    page = min(max(1, page), pages)
    partners = [p for p in db.list_partners(limit=100000) if A.is_agent(p) and p["status"] == "active"] if c360.can(t, "partners.program") else []
    return {"rows": shown[(page - 1) * PER_PAGE:page * PER_PAGE], "n": len(shown), "total": len(rs), "counts": counts, "tabs": [x for x in TABS if counts[x[0]] or x[0] in ("all", f["tab"])],
            "f": f, "page": page, "pages": pages, "sources": sorted({(r["src"], r["source"]) for r in rs if r.get("src") and r["source"]}, key=lambda x: x[1]),
            "agents": [(p["id"], A.name_of(p)) for p in partners], "teams": [(p["id"], A.name_of(p)) for p in partners if _g(p, "is_team_lead")],
            "staff": [(s["id"], s["name"] or s["email"]) for s in db.list_staff() if not s["disabled"]], "scoped": c360.scoped(t), "me": t["id"],
            "stages": STAGES, "to_agent": c360.can(t, "partners.program", "edit"), "any": any(v for k, v in f.items() if k != "tab")}


# ---------- CSV ----------
def _cell(v) -> str:
    s = str(v if v is not None else "")
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s          # กันสูตรในไฟล์ตาราง


LINE_LABEL = {"friend": "เพื่อน LINE", "blocked": "บล็อกแล้ว", "none": ""}


def csv_text(rs: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ชื่อ", "เว็บหรืออีเมล", "สถานะ", "ผู้ดูแล", "LINE", "มีอีเมล", "ที่มา", "ขั้นถัดไป", "กำหนด", "มูลค่าต่อเดือน (บาท)", "ล่าสุด", "เข้ามาเมื่อ"])
    for r in rs:
        w.writerow([_cell(x) for x in (r["name"], r["sub"], r["stage_label"], text(r["owner"]), LINE_LABEL[r["line"]], "มี" if r["email"] else "", r["source"],
                                       r["next"]["text"], r["next"]["at"], r["value"] if r["value"] is not None else "", str(r["last"])[:16].replace("T", " "), str(r["created"])[:10])])
    return "\ufeff" + buf.getvalue()


# ---------- มอบหมาย / ย้ายผู้ดูแล ----------
def find(t, key: str) -> dict | None:
    return next((r for r in rows(t) if r["key"] == key), None)


def transfer(t, key: str, to: str, expected: str, reason: str, by: str) -> tuple[bool, str]:
    """to = me | none | s<พนักงาน> | a<ตัวแทน> · expected = ผู้ดูแลที่ผู้กดเห็นบนจอ"""
    r = find(t, key)
    if r is None or not r["can_assign"]:
        return False, "ไม่พบรายการนี้ หรือคุณไม่มีสิทธิ์ย้ายผู้ดูแล"
    o, reason = r["owner"], (reason or "").strip()
    if o["token"] != expected:
        return False, f"มีคนเปลี่ยนผู้ดูแลเป็น {text(o)} ไปก่อนแล้ว ตรวจแล้วลองใหม่"
    to = f"s{t['id']}" if to == "me" else to
    if to == o["token"]:
        return False, "คนนี้ดูแลอยู่แล้ว"
    n = int(to[1:]) if to[1:].isdigit() else 0
    if to[:1] == "s" and n:
        s = next((x for x in db.list_staff() if x["id"] == n and not x["disabled"]), None)
        if s is None or (c360.scoped(t) and n != t["id"]):
            return False, "ฝ่ายขายรับได้เฉพาะให้ตัวเอง" if s is not None else "ไม่พบพนักงานคนนี้"
    elif to[:1] == "a" and n:
        p = db.get_partner(n)
        if not c360.can(t, "partners.program", "edit"):
            return False, "คุณไม่มีสิทธิ์มอบงานให้ตัวแทน"
        if not A.is_agent(p) or p["status"] != "active":
            return False, "มอบได้เฉพาะตัวแทนที่ใช้งานอยู่"
    elif to != "none":
        return False, "เลือกผู้ดูแลก่อน"
    if o["kind"] == "agent" and not c360.can(t, "partners.program", "edit"):
        return False, "ลีดของตัวแทนย้ายได้เฉพาะคนที่ดูแลตัวแทน"
    if (o["kind"] == "agent" or r["role"] == "customer" and not o["none"]) and len(reason) < 5:
        return False, "ใส่เหตุผลการย้ายอย่างน้อย 5 ตัวอักษร"
    if c360.scoped(t) and to == "none" and o["sid"] != t["id"]:
        return False, "ปล่อยคืนได้เฉพาะงานของตัวเอง"
    ow = Owners()
    label = text(ow.agent(n) if to[:1] == "a" else ow.system(n or None))
    if r["role"] in ("customer", "trial"):
        ok = _set_tenant_owner(db.get_tenant(r["tenant_id"]), n if to[:1] == "a" else None, n if to[:1] == "s" else None, reason or "มอบหมาย", by)
        if ok:
            from . import team_line
            if o["token"][:1] == "a" and o["token"][1:].isdigit():
                team_line.moved(int(o["token"][1:]), r["name"], False, customer=True)
            if to[:1] == "a":
                team_line.moved(n, r["name"], True, customer=True)
        return (True, f"{r['name']} ดูแลโดย {label} แล้ว") if ok else (False, "มีคนเปลี่ยนผู้ดูแลไปก่อนแล้ว โหลดหน้าใหม่แล้วลองอีกครั้ง")
    lead = db.get_lead(r["lead_id"])
    if to[:1] == "a":
        cur = db.get_partner(lead["partner_id"]) if lead["partner_id"] else None
        if cur is not None and not A.is_agent(cur):
            return False, "ลีดนี้มาจากพันธมิตรที่ได้ค่าแนะนำ จึงให้ทีมเจอ.AI ดูแล มอบให้ตัวแทนไม่ได้"
        msg = A.transfer_lead(lead["id"], n, reason or "มอบหมายจากหน้าผู้ใช้ทั้งหมด", by)
        if msg != "โอนลีดแล้ว":
            return False, msg
        c360.assign(lead["id"], None, lead["owner_staff_id"], by)
        db.update_lead(lead["id"], pool_claimed_at=None)
        _tell_agent(n, lead)
        return True, f"{r['name']} ดูแลโดย {label} แล้ว"
    if o["kind"] == "agent":
        msg = A.transfer_lead(lead["id"], None, reason, by)
        if msg != "โอนลีดแล้ว":
            return False, msg
    if not c360.assign(lead["id"], n or None, lead["owner_staff_id"], by):
        return False, "มีคนเปลี่ยนผู้ดูแลไปก่อนแล้ว โหลดหน้าใหม่แล้วลองอีกครั้ง"
    if n and _g(lead, "pool_at"):
        db.update_lead(lead["id"], pool_at=None)       # พนักงานรับแล้ว = ออกจากกองลีดของตัวแทน
    return True, f"{r['name']} ดูแลโดย {label} แล้ว"


def _tell_agent(pid: int, lead) -> None:
    try:
        from . import agent_line as AL, team_line
        if team_line.on():
            return                                              # agents.transfer_lead แจ้งทั้งคนรับและคนเดิมแล้ว
        p = db.get_partner(pid)
        s = f"คุณได้ลีดใหม่จากทีมเจอ.AI: {lead['domain']}"
        AL.deliver(p, s, [AL.simple_card(p, s, "ลีดใหม่", f"lead{lead['id']}")], "ลีดใหม่", s)
    except Exception as e:
        print(f"people · แจ้งตัวแทน {pid} ไม่สำเร็จ: {type(e).__name__}")


# ---------- ส่ง LINE ----------
TEMPLATES = {"note": "ข้อความจากทีมงาน", "report": "ผลตรวจเว็บ", "audit": "ชวนตรวจเว็บฟรี"}


def _uid(r: dict) -> str:
    if r["role"] in ("agent", "lead_agent"):
        return _g(db.get_partner(r["pid"]), "line_uid", "")
    if r["role"] == "friend":
        with db.get_conn() as c:
            return next((x["user_id"] for x in c.execute("SELECT user_id FROM line_friends WHERE is_friend=1").fetchall() if ukey(x["user_id"]) == r["key"]), "")
    if r["lead_id"]:
        got = _g(db.get_lead(r["lead_id"]), "line_user_id", "")
        if got:
            return got
    with db.get_conn() as c:                           # ลูกค้า: LINE ของลีดที่จ่ายเงินบัญชีนี้ · ลีดซ้ำโดเมน: LINE ของลีดโดเมนเดียวกัน
        if r["tenant_id"]:
            x = c.execute(db.q("SELECT l.line_user_id AS u FROM leads l JOIN quotes q ON q.lead_id=l.id WHERE q.tenant_id=? AND l.line_user_id IS NOT NULL AND l.unsub_at IS NULL "
                               "ORDER BY q.id DESC LIMIT 1"), (r["tenant_id"],)).fetchone()
            return x["u"] if x else ""
    lead = db.get_lead(r["lead_id"]) if r["lead_id"] else None
    return next((x["line_user_id"] for x in c360.leads_for(c360.account_key(lead["domain"])) if _g(x, "line_user_id")), "") if lead else ""


def card(r: dict, tpl: str, note: str = "") -> tuple[list[dict], str]:
    """(ข้อความที่จะส่ง, เหตุผลที่ส่งไม่ได้)"""
    from . import line_cards as LC, line_scan
    if tpl == "note":
        note = (note or "").strip()
        if len(note) < 5:
            return [], "พิมพ์ข้อความอย่างน้อย 5 ตัวอักษร"
        if len(note) > NOTE_MAX:
            return [], f"ข้อความยาวเกิน {NOTE_MAX} ตัวอักษร"
        return [LC.event("ข้อความ", "ข้อความจากทีมเจอ.AI", body=note)], ""
    if tpl == "report":
        lead = db.get_lead(r["lead_id"]) if r["lead_id"] else None
        if lead is None or not lead["audit_at"] or not lead["audit_json"]:
            return [], "รายนี้ยังไม่มีผลตรวจเว็บ"
        return line_scan.report_messages(lead), ""
    if tpl == "audit":
        return [line_scan.welcome_card()], ""
    return [], "เลือกการ์ดก่อน"


def send(t, key: str, tpl: str, note: str, by: str) -> tuple[bool, str]:
    """ส่งการ์ด 1 ใบถึงคนเดียว · ไม่ส่งถ้าขอไม่รับ บล็อก หรือไม่มี LINE"""
    from . import line_oa, partners
    r = find(t, key)
    if r is None or not r["can_send"]:
        return False, "ส่ง LINE ถึงรายนี้ไม่ได้: ไม่มี LINE ขอไม่รับข้อความ หรือคุณไม่มีสิทธิ์"
    if r["line"] == "blocked":
        return False, "คนนี้บล็อก LINE OA อยู่ ใช้อีเมลหรือโทรแทน"
    if not line_oa.config():
        return False, "ยังไม่ได้เชื่อม LINE OA (ตั้งค่า → LINE และ SMS)"
    lead = db.get_lead(r["lead_id"]) if r["lead_id"] else None
    if lead is not None and _g(lead, "unsub_at"):
        return False, "คนนี้ขอไม่รับข้อความ"
    msgs, why = card(r, tpl, note)
    if why:
        return False, why
    uid = _uid(r)
    if not uid or not line_oa.push_messages(uid, [line_cards_sandbox(m) for m in msgs]):
        return False, "LINE ไม่รับข้อความ เช็กโควตาข้อความและการเชื่อมต่อ แล้วลองใหม่"
    log = f"ส่งการ์ด \"{TEMPLATES[tpl]}\" ทาง LINE" + (f": {note.strip()[:200]}" if tpl == "note" else "")
    if lead is not None:
        db.add_lead_event(lead["id"], "line", log, by)
    elif r["pid"]:
        partners._record(r["pid"], log)
    return True, f"ส่งการ์ด \"{TEMPLATES[tpl]}\" ถึง {r['name']} แล้ว"


def line_cards_sandbox(m: dict) -> dict:
    from . import line_cards
    return line_cards.line_oa_sandbox(m)


# ---------- ทีมขาย (มุมหัวหน้าทีม) ----------
IDLE_DAYS, BACKLOG = A.TEAM_IDLE_DAYS, A.TEAM_BACKLOG


def teams(rs: list[dict], now: dt.datetime | None = None) -> list[dict]:
    """1 แถว = 1 ทีม (หัวหน้า + ลูกทีม) · ทีมสุดท้าย = ตัวแทนที่ไม่มีหัวหน้า · คำนวณจาก rows()"""
    now = now or dt.datetime.now()
    cut = (now - dt.timedelta(days=IDLE_DAYS)).isoformat()
    ag = [r for r in rs if r["role"] in ("agent", "lead_agent") and r["stage_label"] == "ใช้งานอยู่"]
    mine: dict = {}
    for r in rs:
        if r["role"] in ("lead", "customer") and r["owner"]["kind"] == "agent":
            mine.setdefault(r["owner"]["pid"], []).append(r)
    out: dict = {}
    for a in ag:
        tid = a["owner"]["team_id"]
        g = out.setdefault(tid, {"id": tid, "name": "ไม่มีหัวหน้าทีม", "members": 0, "active": 0, "open": 0, "customers": 0, "mrr": 0, "help": []})
        if a["pid"] == tid:
            g["name"] = a["name"]
        ls = mine.get(a["pid"], [])
        live = str(a.get("active") or "") >= cut
        g["members"] += 1
        g["active"] += live
        g["open"] += sum(1 for x in ls if x["stage"] in OPEN_STAGES)
        g["customers"] += sum(1 for x in ls if x["stage"] in CUSTOMER_STAGES)
        g["mrr"] += sum(x["value"] or 0 for x in ls if x["role"] == "customer")
        late = sum(1 for x in ls if x.get("stale") or x["next"]["late"])
        why = ([f"งานค้าง {late} เรื่อง"] if late >= BACKLOG else []) + ([f"ไม่เคลื่อนไหวเกิน {IDLE_DAYS} วัน"] if not live and str(a["created"]) < cut else [])
        if why:
            g["help"].append({"name": a["name"], "href": a["href"], "why": " · ".join(why)})
    names = {r["pid"]: r["name"] for r in rs if r["pid"]}
    for g in out.values():
        if g["id"] in names:
            g["name"] = names[g["id"]]
    return sorted(out.values(), key=lambda g: (g["id"] is None, -len(g["help"]), -g["mrr"], g["name"]))
