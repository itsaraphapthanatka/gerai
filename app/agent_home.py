"""ลูกค้าของตัวแทน และภาพรวมทีม (แผน LINE OA รอบ 7) — ใช้ขั้นเส้นทางชุดเดียวกับหน้าแอดมิน (app/people.py)

- people(p) = ลีดและลูกค้าที่ตัวแทนคนนี้ดูแล 1 แถวต่อ 1 ธุรกิจ พร้อมขั้น ขั้นถัดไป และเรื่องที่ต้องตาม (ต่ออายุ ค้างชำระ เสี่ยงหลุด)
  ลูกค้าหลังขาย = บัญชีที่ tenants.owner_partner_id เป็นตัวแทนคนนี้ หรือยังไม่ได้ตั้งผู้ดูแลและลีดเป็นของตัวแทน
- team(p) = ตัวเลขรวมของลูกทีมต่อขั้น · ไม่มีชื่อเว็บ ชื่อลูกค้า หรือช่องทางติดต่อ (PDPA)"""
from __future__ import annotations

import datetime as dt

from . import accounting as AC, agents as A, c360, db, people as P

FUNNEL = [("new", "ลีดใหม่"), ("talk", "กำลังคุย"), ("meet", "นัดแล้ว"), ("quote", "เสนอราคา"), ("customer", "ลูกค้า")]
TABS = [("", "ทั้งหมด"), *FUNNEL, ("renew", "ใกล้ต่ออายุ"), ("overdue", "ค้างชำระ"), ("gone", "ออกไปแล้ว")]
SOON = {"month": 7}                                   # ใกล้ต่ออายุที่ควรทัก: รายเดือน 7 วัน นอกนั้น 30 วัน (ตรงกับการ์ดรอบ 6)
DRAFT_DAYS = 7
_g = P._g


def in_tab(stage: str, tab: str) -> bool:
    return not tab or (stage in P.CUSTOMER_STAGES if tab == "customer" else stage in ("overdue", "paused") if tab == "overdue" else stage == tab)


def _day(d) -> str:
    from . import line_cards as LC
    return LC.day(d) if d else ""


def tenant_ids(pid: int) -> set[int]:
    """บัญชีลูกค้าที่ตัวแทนคนนี้ดูแลอยู่"""
    with db.get_conn() as c:
        own = {r["id"] for r in c.execute(db.q("SELECT id FROM tenants WHERE owner_partner_id=? AND is_admin=0"), (pid,)).fetchall()}
        free = {r["id"] for r in c.execute(db.q("SELECT DISTINCT t.id AS id FROM quotes q JOIN leads l ON l.id=q.lead_id JOIN tenants t ON t.id=q.tenant_id "
                                                "WHERE q.status='paid' AND l.partner_id=? AND t.is_admin=0 AND t.owner_partner_id IS NULL AND t.owner_staff_id IS NULL"), (pid,)).fetchall()}
    return own | free


def issue(r: dict, today: dt.date) -> dict | None:
    """เรื่องที่ตัวแทนควรตามของลูกค้ารายนี้ (เรื่องเดียวที่เร่งที่สุด) · r = แถวจาก crm_customers.rows"""
    pay, flags = r["pay"], {f["key"]: f for f in r["flags"]}
    if pay["key"] == "overdue":
        amt = f" ฿{pay['amount']:,.0f}" if pay["amount"] else ""
        return {"kind": "overdue", "text": f"{'พักบริการ · ' if not r['active'] else ''}{pay['label']}{amt}", "do": "ทักเตือนอย่างสุภาพ", "days": pay["overdue_days"]}
    if not r["active"]:
        return None
    if r["cancel_at"]:
        return {"kind": "overdue", "text": f"ไม่ต่ออายุ ใช้ได้ถึง {_day(r['cancel_at'])}", "do": "ทักถามเหตุผล", "days": (r["cancel_at"] - today).days}
    if r["next_in"] is not None and r["days"] > 0 and r["next_in"] <= SOON.get(r["cycle"], P.RENEW_DAYS):
        return {"kind": "renew", "text": f"ต่ออายุ {_day(r['next_date'])}", "do": "ทักไปเล่าผลงานที่ผ่านมา", "days": r["next_in"]}
    if "install" in flags:
        return {"kind": "risk", "text": f"ยังไม่ติดตั้งตัวเชื่อม {r['days']} วันแล้ว", "do": "ช่วยโทรถามว่าติดตรงไหน", "days": r["days"]}
    if r["brand"]:
        cut = (dt.datetime.combine(today, dt.time()) - dt.timedelta(days=DRAFT_DAYS)).isoformat()
        n = sum(1 for x in db.list_content(r["brand"]["id"]) if x["status"] == "draft" and (x["created_at"] or "9") <= cut)
        if n:
            return {"kind": "risk", "text": f"ร่างรอตรวจเกิน {DRAFT_DAYS} วัน {n} ชิ้น", "do": "ชวนลูกค้าเข้าไปตรวจร่าง", "days": DRAFT_DAYS}
    if "content" in flags:
        return {"kind": "risk", "text": flags["content"]["detail"], "do": "ถามทีมว่าติดอะไร", "days": r["days"]}
    return None


def people(p, now: dt.datetime | None = None) -> list[dict]:
    """[{id, domain, name, stage, label, tone, next, issue, mrr, tenant_id, brand_id, care, lead_ids}] เรื่องด่วนมาก่อน แล้วล่าสุดก่อน"""
    from . import crm_customers as CC
    now = now or dt.datetime.now()
    today = now.date()
    leads, mine = A.own_leads(p), tenant_ids(p["id"])
    with db.get_conn() as c:
        qs: dict = {}
        for q in c.execute(db.q("SELECT q.* FROM quotes q JOIN leads l ON l.id=q.lead_id WHERE l.partner_id=? ORDER BY q.id DESC"), (p["id"],)).fetchall():
            qs.setdefault(q["lead_id"], []).append(q)
        met = {r["lead_id"] for r in c.execute(db.q("SELECT a.lead_id AS lead_id FROM appointments a JOIN leads l ON l.id=a.lead_id WHERE l.partner_id=? AND a.status='confirmed' AND a.slot_start>=? "
                                                    "UNION SELECT lead_id FROM agent_meetings WHERE partner_id=? AND status='confirmed' AND slot_start>=?"),
                                               (p["id"], today.isoformat(), p["id"], today.isoformat())).fetchall()}
    crm = {r["tenant_id"]: r for r in CC.rows(today, now, only=mine)} if mine else {}
    care = {b["id"] for b in db.brands_of_partner(p["id"])}
    by_dom = {c360.account_key(r["domain"]): t for t, r in crm.items() if r["domain"]}
    out, ids, groups = [], {}, {}
    for l in leads:
        tid = next((q["tenant_id"] for q in qs.get(l["id"], ()) if q["status"] == "paid" and q["tenant_id"] in crm), None) or by_dom.get(c360.account_key(l["domain"]))
        if tid:
            ids.setdefault(tid, []).append(l["id"])
        else:
            groups.setdefault(c360.account_key(l["domain"]) or l["id"], []).append(l)
    for tid, r in crm.items():
        t = db.get_tenant(tid)
        bid = r["brand"]["id"] if r["brand"] else None
        lid = next(iter(ids.get(tid, [])), None)
        out.append({"id": lid, "domain": r["domain"] or r["name"], "name": r["name"], "stage": P.stage_of_customer(r, bool(t["disabled"])), "issue": issue(r, today), "mrr": round(r["mrr"]), "tenant_id": tid,
                    "brand_id": bid, "care": bid in care, "lead_ids": ids.get(tid, []), "next": "ดูแลตามรอบ", "at": r["since"].isoformat() if r["since"] else ""})
    for ls in groups.values():
        l = next((x for x in ls if x["status"] not in ("lost", "unsubscribed") and _g(x, "agent_status") not in ("lost", "not_interested")), ls[0])
        q = [x for y in ls for x in qs.get(y["id"], ())]
        st = P.stage_of_lead(l, q, any(x["id"] in met for x in ls), today=today.isoformat())
        fa = AC._date(_g(l, "agent_follow_at", ""))
        out.append({"id": l["id"], "domain": l["domain"] or f"ลีด #{l['id']}", "name": _g(l, "name", ""), "stage": st, "issue": None, "mrr": 0, "tenant_id": None, "brand_id": None, "care": False,
                    "lead_ids": [x["id"] for x in ls], "at": str(l["created_at"])[:10],
                    "next": f"กลับมาคุย {_day(fa)}" if fa and st == "talk" else "ส่งข้อเสนอภายใน 24 ชม." if st == "talk" and _g(l, "agent_status") == "met" else {"new": "ทักครั้งแรก", "talk": "ชวนนัดคุย", "meet": "เตรียมคุยตามนัด", "quote": "ตามใบเสนอราคา", "customer": "ทีมเจอ.AI ดูแลต่อ"}.get(st, "")})
    for r in out:
        r["label"], r["tone"] = P.STAGES[r["stage"]]
    rank = {"overdue": 0, "risk": 1, "renew": 2}
    out.sort(key=lambda r: r["at"], reverse=True)
    out.sort(key=lambda r: rank.get((r["issue"] or {}).get("kind"), 3))
    return out


def counts(rs: list[dict]) -> dict:
    return {k: sum(in_tab(r["stage"], k) for r in rs) for k, _ in TABS}


def href(p, r: dict, closing: bool) -> str:
    """หน้าที่ตัวแทนทำต่อได้จริง: แบรนด์ที่ได้สิทธิ์ → หน้าดูแล · ลีดของตัวเอง → หน้าดีล · นอกนั้น → รายชื่อ"""
    base = f"/agent/{p['token']}"
    if r["care"]:
        return f"{base}/care/{r['brand_id']}"
    return f"{base}/lead/{r['id']}" if closing and r["id"] else f"{base}/deals" + (f"#lead{r['id']}" if r["id"] and not r["tenant_id"] else "#mycust")


# ---------------------------------------------------------------- ทีม
def month_window(now: dt.datetime) -> tuple[tuple[str, str], tuple[str, str]]:
    """เดือนนี้ถึงตอนนี้ กับเดือนก่อนถึงวันและเวลาเดียวกัน (เทียบกันได้จริง)"""
    a = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    b = (a - dt.timedelta(days=1)).replace(day=1)
    iso = lambda t: t.isoformat(timespec="seconds")
    return (iso(a), iso(now + dt.timedelta(seconds=1))), (iso(b), iso(min(a, b + (now - a) + dt.timedelta(seconds=1))))


def activity(pids: list[int], lead_pid: int, a: str, b: str) -> dict:
    """จำนวนเหตุการณ์ของลูกทีมในช่วง [a, b): ลีดใหม่ นัดคุย ใบเสนอราคาที่ส่ง ปิดได้ + ค่าคอมขั้นที่ 2 ของหัวหน้า"""
    out = {"new": 0, "meet": 0, "quote": 0, "won": 0, "l2": 0.0}
    with db.get_conn() as c:
        one = lambda sql, args: c.execute(db.q(sql), args).fetchone()["n"]
        if pids:
            ph, ps = ",".join("?" * len(pids)), tuple(pids)
            out["new"] = one(f"SELECT COUNT(*) AS n FROM leads WHERE partner_id IN ({ph}) AND COALESCE(pool_claimed_at,created_at)>=? AND COALESCE(pool_claimed_at,created_at)<?", ps + (a, b))
            out["meet"] = one(f"SELECT COUNT(*) AS n FROM agent_meetings WHERE partner_id IN ({ph}) AND status IN ('confirmed','held','no_show') AND slot_start>=? AND slot_start<?", ps + (a, b))
            out["quote"] = one(f"SELECT COUNT(DISTINCT q.lead_id) AS n FROM quotes q JOIN leads l ON l.id=q.lead_id WHERE l.partner_id IN ({ph}) AND q.sent_at>=? AND q.sent_at<?", ps + (a, b))
            out["won"] = one(f"SELECT COUNT(*) AS n FROM (SELECT q.lead_id, MIN(q.paid_at) AS t FROM quotes q JOIN leads l ON l.id=q.lead_id WHERE l.partner_id IN ({ph}) AND q.status='paid' "
                             "GROUP BY q.lead_id) x WHERE x.t>=? AND x.t<?", ps + (a, b))
        out["l2"] = round(float(c.execute(db.q("SELECT COALESCE(SUM(amount),0) AS n FROM commission_lines WHERE partner_id=? AND level=2 AND status<>'void' AND created_at>=? AND created_at<?"),
                                          (lead_pid, a, b)).fetchone()["n"] or 0), 2)
    return out


def _met(pid: int) -> int:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT COUNT(DISTINCT m.lead_id) AS n FROM agent_meetings m JOIN leads l ON l.id=m.lead_id WHERE m.partner_id=? AND l.partner_id=? AND m.status IN ('confirmed','held','no_show')"),
                         (pid, pid)).fetchone()["n"]


def team(p, now: dt.datetime | None = None) -> dict:
    """A.team_view + จำนวนต่อขั้นของแต่ละคน ค้างชำระ อัตราได้นัด/ปิดได้ และเดือนนี้เทียบเดือนก่อน"""
    now = now or dt.datetime.now()
    tv = A.team_view(p)
    for r in tv["rows"]:
        m = db.get_partner(r["id"])
        rs = people(m, now)
        n = r["stages"] = counts(rs)
        r["overdue"], total = n["overdue"], len(A.own_leads(m))
        r["met"] = {"n": _met(m["id"]), "of": total} if A.closing_for(m) else None
        if r["overdue"] and m["status"] == "active":
            r["why"].append(f"ลูกค้าค้างชำระ {r['overdue']} ราย")
        r["sent_today"] = nudged(p["id"], m["id"], now)
    tv["help"] = [r for r in tv["rows"] if r["why"]]
    tv["totals"]["help"] = len(tv["help"])
    tv["funnel"] = [{"key": k, "label": lb, "tone": P.STAGES[k][1], "n": sum(r["stages"][k] for r in tv["rows"])} for k, lb in FUNNEL]
    tv["overdue"] = sum(r["overdue"] for r in tv["rows"])
    (a, b), (c, d) = month_window(now)
    ids = [r["id"] for r in tv["rows"]]
    cur, prev = activity(ids, p["id"], a, b), activity(ids, p["id"], c, d)
    tv["month"] = [{"label": lb, "now": cur[k], "prev": prev[k], "money": k == "l2"} for k, lb in
                   (("new", "ลีดใหม่"), ("meet", "นัดคุย"), ("quote", "ส่งใบเสนอราคา"), ("won", "ปิดได้"), ("l2", "ค่าคอมขั้นที่ 2"))]
    return tv


# ---------------------------------------------------------------- หัวหน้าทีมส่งการ์ดหาลูกทีม
CARDS = {"cheer": "ให้กำลังใจ", "talk": "ชวนคุย"}
NOTE_MAX = 200


def _nkey(tl: int, m: int, kind: str, now: dt.datetime) -> str:
    return f"tl:{tl}:{m}:{kind}:{now.date().isoformat()}"


def nudged(tl: int, m: int, now: dt.datetime | None = None) -> set[str]:
    from . import deal_line as D
    return {k for k in CARDS if D._done(_nkey(tl, m, k, now or dt.datetime.now()))}


def member_card(m, tl, kind: str, note: str = "") -> dict:
    from . import agent_line as L, line_cards as LC
    who = A.name_of(tl)
    title = f"{who} ส่งกำลังใจให้คุณ" if kind == "cheer" else f"{who} ชวนคุยกัน"
    body = note or ("ทำต่อไปได้เลย ติดตรงไหนทักหัวหน้าทีมได้ทุกเมื่อ" if kind == "cheer" else "บอกเวลาที่สะดวกให้หัวหน้าทีมได้เลย คุยกันสัก 15 นาที")
    rows = [("โทร", _g(tl, "phone", "")), ("LINE ID", _g(tl, "line_id", ""))] if kind == "talk" else []
    return LC.event("หัวหน้าทีม", title, tone="plum", body=body, rows=[(k, str(v)) for k, v in rows if v], buttons=[L.link(m, "เปิดแดชบอร์ด", "", True, "plum")], text=LC.alt("หัวหน้าทีม", title, note))


def send_member(tl, pid: int, kind: str, note: str = "", now: dt.datetime | None = None) -> str:
    """ส่งได้เฉพาะลูกทีมที่ใช้งานอยู่ แบบละ 1 ครั้งต่อวัน"""
    from . import agent_line as L, deal_line as D, partners
    now, note = now or dt.datetime.now(), " ".join((note or "").split())
    m = next((x for x in A.members(tl) if x["id"] == pid), None)
    if tl["status"] != "active" or not _g(tl, "is_team_lead") or m is None or m["status"] != "active" or kind not in CARDS:
        return "ส่งไม่ได้: ไม่ใช่ลูกทีมที่ใช้งานอยู่"
    if len(note) > NOTE_MAX:
        return f"ข้อความยาวเกิน {NOTE_MAX} ตัวอักษร"
    key, name = _nkey(tl["id"], pid, kind, now), A.name_of(m)
    if not D._claim(key, 0, "team_card"):
        return f"วันนี้ส่งการ์ด{CARDS[kind]}ให้ {name} แล้ว พรุ่งนี้ส่งใหม่ได้"
    text = f"{A.name_of(tl)} (หัวหน้าทีม) {'ส่งกำลังใจให้คุณ' if kind == 'cheer' else 'ชวนคุยกัน'}" + (f": {note}" if note else "")
    how = L.deliver(m, text, [member_card(m, tl, kind, note)], "เจอ.AI: ข้อความจากหัวหน้าทีม", f"{text}\n\nเปิดแดชบอร์ด: {A.dash_url(m)}")
    if not how:
        with db.get_conn() as c:
            c.execute(db.q("DELETE FROM line_deal_msgs WHERE k=?"), (key,))
        return f"ส่งถึง {name} ไม่ได้ ลูกทีมยังไม่ผูก LINE หรือไม่มีอีเมล"
    partners._record(pid, f"หัวหน้าทีม {A.name_of(tl)} ส่งการ์ด{CARDS[kind]}" + (f": {note}" if note else ""))
    return f"ส่งการ์ด{CARDS[kind]}ถึง {name} ทาง{'LINE' if how == 'line' else 'อีเมล'}แล้ว"
