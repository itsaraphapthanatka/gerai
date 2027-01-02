"""กองลีดให้ตัวแทน (เจ้าของสั่ง 18 ธ.ค. 2026)

ลีดที่ "หาลูกค้าอัตโนมัติ (Prospecting)" หาได้ → เข้ากองกลาง แยกตามกลุ่มธุรกิจ (INDUSTRIES ของตัวแทน)
· ตัวแทนที่ผ่านบทบังคับแล้วกด "รับ" ได้วันละไม่เกิน daily_cap() ราย · ใครรับก่อนได้ไป (ลีดผูก partner_id = ตัวแทน)
· รับแล้วไม่บันทึกว่าติดต่อภายใน POOL_DAYS วัน → คืนกองให้คนอื่น
· เปิดกองอยู่ = ระบบไม่ส่งอีเมล/SMS ทักลีดเหล่านี้เอง (ตัวแทนทักเอง · AI ช่วยร่างข้อความ)
· ก่อนรับ ตัวแทนเห็นแค่ข้อมูลธุรกิจที่เปิดเผย (ชื่อ เว็บ จังหวัด คะแนนเว็บ) ว่ามีช่องทางติดต่ออะไร แต่ไม่เห็นอีเมล/เบอร์จนกว่าจะรับ
"""
from __future__ import annotations

import datetime as dt

from . import db

POOL_DAYS = 7
DAILY_DEFAULT = 5
DAILY_MAX = 30
SHOW_MAX = 60
# คำในคำค้น/ชื่อธุรกิจ → กลุ่มธุรกิจของตัวแทน (agents.INDUSTRIES) · ตรงคำแรกที่เจอ
KEYWORDS = {
    "clinic": ("คลินิก", "ทันตกรรม", "จัดฟัน", "ความงาม", "สปา", "โรงพยาบาล", "สุขภาพ", "แพทย์", "ผิวหนัง", "เสริมสวย", "นวด", "clinic", "dental"),
    "food": ("ร้านอาหาร", "คาเฟ่", "กาแฟ", "เบเกอรี่", "อาหาร", "ภัตตาคาร", "restaurant", "cafe"),
    "hotel": ("โรงแรม", "รีสอร์ท", "ที่พัก", "โฮสเทล", "ท่องเที่ยว", "ทัวร์", "hotel", "resort"),
    "property": ("อสังหา", "ให้เช่าสำนักงาน", "โกดัง", "คลังสินค้า", "โรงงาน", "คอนโด", "บ้านจัดสรร", "ที่ดิน", "property", "warehouse"),
    "education": ("โรงเรียนสอน", "สถาบันติว", "ติวเตอร์", "คอร์ส", "สอนภาษา", "กวดวิชา", "academy"),
    "pro": ("กฎหมาย", "ทนาย", "บัญชี", "ตรวจสอบบัญชี", "ที่ปรึกษา", "ซอฟต์แวร์", "พัฒนาระบบ", "แอป", "การตลาด", "law", "accounting"),
    "home": ("รับเหมา", "ก่อสร้าง", "ตกแต่งภายใน", "ช่าง", "ซ่อม", "ติดตั้ง", "ทำความสะอาด", "สัตวแพทย์", "สัตว์เลี้ยง"),
    "shop": ("ร้านค้า", "ขายส่ง", "จำหน่าย", "สินค้า", "ร้านขาย", "shop", "store"),
}


def _A():
    from . import agents
    return agents


def on() -> bool:
    """เปิดกองลีดอยู่ (เจ้าของเปิดในตั้งค่า → หาลูกค้า) และระบบตัวแทนขายเปิดอยู่"""
    from . import flags
    return (db.get_setting("agent_pool_on") or "0") == "1" and flags.enabled(_A().FLAG)


def daily_cap() -> int:
    try:
        return max(1, min(DAILY_MAX, int(db.get_setting("agent_pool_daily") or DAILY_DEFAULT)))
    except ValueError:
        return DAILY_DEFAULT


def save_config(enabled: bool, daily: str) -> None:
    db.set_setting("agent_pool_on", "1" if enabled else "0")
    try:
        db.set_setting("agent_pool_daily", str(max(1, min(DAILY_MAX, int(daily or DAILY_DEFAULT)))))
    except ValueError:
        pass


def public_config() -> dict:
    return {"on": on(), "saved_on": (db.get_setting("agent_pool_on") or "0") == "1", "daily": daily_cap(), "days": POOL_DAYS,
            "waiting": len(pool_leads()), "agents_on": _agents_flag()}


def _agents_flag() -> bool:
    from . import flags
    return flags.enabled(_A().FLAG)


def industry_of(*texts: str) -> str | None:
    t = " ".join(x for x in texts if x).lower()
    for key, words in KEYWORDS.items():
        if any(w.lower() in t for w in words):
            return key
    return None


def area_of(lead) -> str:
    from . import prospecting
    t = (_A()._get(lead, "notes") or "")
    return next((a for a in prospecting.AREAS if a in t), "")


def mark(lead_id: int, query: str = "", title: str = "") -> None:
    """Prospecting เรียกตอนเพิ่มลีด: ติดกลุ่มธุรกิจ และถ้าเปิดกองอยู่ → เข้ากอง"""
    f = {"industry": industry_of(query, title)}
    if on():
        f["pool_at"] = db.now()
    db.update_lead(lead_id, **f)


def held(lead) -> bool:
    """ลีดนี้อยู่ในกองหรือมีตัวแทนรับไปแล้ว → ระบบห้ามทักเอง"""
    A = _A()
    if (lead["source"] or "") == "agent" and lead["partner_id"]:
        return True                                  # ตัวแทนเพิ่มเอง: สัญญาไว้ว่าระบบไม่ทักแทน (มีผลตรวจเว็บแล้วก็ไม่ทัก)
    if not A._get(lead, "pool_at"):
        return False
    return on() or bool(A._get(lead, "partner_id"))


def _open(lead) -> bool:
    from . import leads
    return lead["status"] not in leads.NO_CONTACT and not leads.customer_brand(lead["domain"])


def pool_leads() -> list:
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM leads WHERE pool_at IS NOT NULL AND partner_id IS NULL ORDER BY score DESC, id DESC LIMIT 500")).fetchall()
    return [r for r in rows if _open(r)]


def _inds(p) -> set[str]:
    return {i for i in (_A()._get(p, "industries") or "").split(",") if i}


def used_today(p) -> int:
    day = dt.date.today().isoformat()
    with db.get_conn() as c:
        return c.execute(db.q("SELECT COUNT(*) AS n FROM lead_events WHERE kind='pool_claim' AND actor=? AND created_at >= ?"),
                         (f"agent:{p['id']}", day)).fetchone()["n"]


def can_claim(p) -> str:
    """ว่าง = รับได้ · ไม่ว่าง = เหตุผลที่ยังรับไม่ได้"""
    A = _A()
    if not on():
        return "กองลีดยังไม่เปิด"
    if not A.is_agent(p) or p["status"] != "active":
        return "บัญชีตัวแทนยังไม่เปิดใช้งาน"
    if not A.gate_ok(p["id"]):
        return "ผ่านบทบังคับในอคาเดมี่ก่อน แล้วจึงรับลีดได้"
    if used_today(p) >= daily_cap():
        return f"วันนี้รับครบ {daily_cap()} รายแล้ว พรุ่งนี้รับต่อได้"
    return ""


def view(p) -> dict:
    """กองของตัวแทนคนนี้: เฉพาะกลุ่มธุรกิจที่ถนัด (ไม่ได้เลือกกลุ่ม = เห็นทุกกลุ่ม) + ลีดที่ยังจัดกลุ่มไม่ได้"""
    from . import closer
    A = _A()
    inds = _inds(p)
    rows = []
    for l in pool_leads():
        ind = A._get(l, "industry")
        if inds and ind and ind not in inds:
            continue
        rows.append({"id": l["id"], "domain": l["domain"], "name": (A._get(l, "name") or "").strip() or l["domain"],
                     "industry": A.INDUSTRIES.get(ind or "", "ยังไม่จัดกลุ่ม"), "area": area_of(l), "score": A._get(l, "score"),
                     "email": bool(A._get(l, "email")), "phone": bool(closer._data(l).get("phone")), "line": bool(A._get(l, "contact")),
                     "at": (A._get(l, "pool_at") or "")[:10]})
        if len(rows) >= SHOW_MAX:
            break
    return {"on": on(), "rows": rows, "cap": daily_cap(), "used": used_today(p), "why": can_claim(p), "days": POOL_DAYS,
            "my_inds": [A.INDUSTRIES[i] for i in inds if i in A.INDUSTRIES], "mine": mine(p)}


def mine(p) -> list[dict]:
    """ลีดจากกองที่ตัวแทนรับไว้แต่ยังไม่บันทึกว่าติดต่อ + วันที่จะคืนกอง (ไว้เตือนในหน้า "วันนี้")"""
    A = _A()
    out = []
    for l in db.leads_of_partner(p["id"]):
        at = A._get(l, "pool_claimed_at")
        if at and (A._get(l, "agent_status") or "new") == "new":
            due = (dt.datetime.fromisoformat(at[:19]) + dt.timedelta(days=POOL_DAYS)).date()
            out.append({"id": l["id"], "domain": l["domain"], "due": due.isoformat(), "days_left": (due - dt.date.today()).days})
    return out


def claim(p, lead_id: int) -> str:
    A = _A()
    why = can_claim(p)
    if why:
        return why
    lead = db.get_lead(lead_id)
    if not lead or not A._get(lead, "pool_at") or not _open(lead):
        return "ลีดนี้ไม่อยู่ในกองแล้ว"
    ind, inds = A._get(lead, "industry"), _inds(p)
    if inds and ind and ind not in inds:
        return "ลีดนี้อยู่นอกกลุ่มธุรกิจที่คุณเลือก"
    with db.get_conn() as c:                           # ใครรับก่อนได้ไป (กันกดพร้อมกันสองคน)
        n = c.execute(db.q("UPDATE leads SET partner_id=?, pool_claimed_at=?, agent_status='new', updated_at=? WHERE id=? AND partner_id IS NULL"),
                      (p["id"], db.now(), db.now(), lead_id)).rowcount
    if not n:
        return "มีตัวแทนคนอื่นรับลีดนี้ไปแล้ว"
    db.add_lead_event(lead_id, "pool_claim", f"{A.name_of(p)} รับลีดจากกอง · ต้องบันทึกว่าติดต่อภายใน {POOL_DAYS} วัน", f"agent:{p['id']}")
    return f"รับ {lead['domain']} แล้ว · บันทึกว่าติดต่อภายใน {POOL_DAYS} วัน ไม่งั้นลีดจะคืนกอง"


def release_due(now: dt.datetime | None = None) -> int:
    """รับไปเกิน POOL_DAYS วันแล้วยังไม่บันทึกว่าติดต่อ → คืนกอง (เรียกจากงานประจำวันของตัวแทน)"""
    A = _A()
    cut = ((now or dt.datetime.now()) - dt.timedelta(days=POOL_DAYS)).isoformat(timespec="seconds")
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM leads WHERE pool_claimed_at IS NOT NULL AND pool_claimed_at < ? AND partner_id IS NOT NULL"), (cut,)).fetchall()
    n = 0
    for l in rows:
        if (A._get(l, "agent_status") or "new") != "new":
            continue
        who = db.get_partner(l["partner_id"])
        db.update_lead(l["id"], partner_id=None, pool_claimed_at=None, agent_status=None, pool_at=db.now())
        db.add_lead_event(l["id"], "pool_release", f"คืนกอง: {A.name_of(who) if who else 'ตัวแทน'} ไม่ได้บันทึกว่าติดต่อภายใน {POOL_DAYS} วัน", "system")
        n += 1
    return n
