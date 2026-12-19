"""ช่วง C ของตัวแทนปิดการขายเอง: ขั้น ⑧ ใบส่งต่อทีมส่งมอบ + ตัวชี้วัดของตัวแทน

ใบส่งต่อ: ยืนยันยอดแล้ว → แจ้งตัวแทนกรอกภายใน 24 ชม. → ทีมได้รับแจ้ง เห็นในหน้าลีด กดรับงาน → แจ้งตัวแทน · ส่งงานชิ้นแรก → แจ้งตัวแทน
  นับวันที่ 7 จากวันที่ยืนยันยอด · ตัวแทนเขียนว่าเคยสัญญาผลลัพธ์ไว้ = ไม่บล็อก แต่ขึ้นป้ายเตือนทีม (ต้องรู้เพื่อคุยกับลูกค้าให้ตรงกัน)
ตัวชี้วัด: คิดจากข้อมูลจริงในระบบ แสดงเป็น x จาก y เสมอ · หัวหน้าทีมเห็นตัวเลขเดียวกันของลูกทีม ไม่มีชื่อเว็บลูกค้า
"""
from __future__ import annotations
import datetime as dt
import json
import re

from . import db

DUE_HOURS = 24
FIRST_WORK_DAYS = 7
CHANNELS = {"line": "LINE", "phone": "โทรศัพท์", "email": "อีเมล"}
FIELDS = {"promises": 1500, "contact_name": 120, "contact_value": 200, "best_time": 200, "web_owner": 300, "notes": 1500}


def data(q) -> dict:
    try:
        d = json.loads(q["handoff_json"]) if q is not None and "handoff_json" in q.keys() and q["handoff_json"] else {}
    except (ValueError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def _put(q, d: dict) -> None:
    db.update_quote(q["id"], handoff_json=json.dumps(d, ensure_ascii=False))


def quote_of(lead_id: int):
    """ใบล่าสุดที่จ่ายแล้วและอยู่ในระบบใบส่งต่อ"""
    return next((q for q in db.list_quotes(lead_id) if q["status"] == "paid" and data(q)), None)


def _agent_of(lead):
    from . import agents as A
    p = db.get_partner(lead["partner_id"]) if lead is not None and lead["partner_id"] else None
    return p if A.is_agent(p) else None


def day7(q) -> str:
    try:
        return (dt.date.fromisoformat((q["paid_at"] or "")[:10]) + dt.timedelta(days=FIRST_WORK_DAYS)).isoformat()
    except ValueError:
        return ""


def on_paid(qid: int) -> None:
    """ยืนยันยอดแล้ว → เปิดใบส่งต่อ + แจ้งตัวแทน (ครั้งเดียวต่อใบ)"""
    from . import agents as A
    q = db.get_quote(qid)
    if not A.closing_on() or not q or q["status"] != "paid" or data(q):
        return
    lead = db.get_lead(q["lead_id"])
    p = _agent_of(lead)
    if not p or not A.closing_for(p):
        return
    _put(q, {"asked_at": db.now()})
    from . import agent_line as L
    A._notify_agent(p, f"🎉 {lead['domain']} จ่ายแล้ว (ใบ {q['number']}) — กรอกใบส่งต่อให้ทีมส่งมอบภายใน {DUE_HOURS} ชม. งานชิ้นแรกถึงลูกค้าภายใน {day7(q)}",
                    subject="เจอ.AI: ลูกค้าจ่ายแล้ว กรอกใบส่งต่อ", anchor=f"lead{lead['id']}",
                    card=lambda: L.card(f"{lead['domain']} จ่ายแล้ว กรอกใบส่งต่อภายใน {DUE_HOURS} ชม.", title="ลูกค้าจ่ายแล้ว", tag="ข่าวดี", tone="green", who=lead["domain"],
                                        steps=(["จ่ายแล้ว", "ใบส่งต่อ", "ทีมรับงาน", "งานชิ้นแรก"], 1, f"ขั้นที่ 2 จาก 4: กรอกใบส่งต่อภายใน {DUE_HOURS} ชม."), body=f"งานชิ้นแรกถึงลูกค้าภายใน {L._day(dt.date.fromisoformat(day7(q)))}" if day7(q) else "",
                                        buttons=[L.link(p, "กรอกใบส่งต่อ", f"/lead/{lead['id']}/handoff", True, "green")]))


def prefill(lead) -> dict:
    """เติมจากที่รู้แล้ว ตัวแทนตรวจก่อนส่ง"""
    from . import agent_deals as AD, agent_meet as AM
    call, m = AD.call_of(lead) or {}, AM.latest(lead["id"])
    notes = "ข้อกังวลของลูกค้า: " + call["concerns"] if call.get("concerns") else ""
    return {"contact_name": (m["contact_name"] if m else "") or lead["name"] or "", "contact_value": lead["contact"] or lead["email"] or "",
            "channel": "email" if (lead["email"] and not lead["contact"]) else "line", "notes": notes, "promises": "", "best_time": "", "web_owner": "", "kickoff": False}


def save(p, lead_id: int, form: dict) -> tuple[bool, str]:
    from . import agents as A, pipeline, sales_assets as SA
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return False, "ไม่พบดีลนี้"
    q = quote_of(lead_id)
    if q is None:
        return False, "กรอกใบส่งต่อได้หลังยืนยันยอดชำระแล้ว"
    old = data(q)
    if old.get("received_at"):
        return False, "ทีมรับงานแล้ว — มีข้อมูลเพิ่ม ใช้ปุ่มขอความช่วยเหลือในแดชบอร์ด"
    f = {k: re.sub(r"\r\n?", "\n", (form.get(k) or "").strip())[:n] for k, n in FIELDS.items()}
    if not f["promises"]:
        return False, "ใส่สิ่งที่ตกลงกับลูกค้าในการคุย (ไม่มีอะไรนอกจากในใบเสนอราคา ให้เขียนว่า \"ตามใบเสนอราคา\")"
    if not f["contact_name"] or not f["contact_value"]:
        return False, "ใส่ชื่อผู้ติดต่อและช่องทางติดต่อ"
    f["channel"] = form.get("channel") if form.get("channel") in CHANNELS else "line"
    f["kickoff"] = bool(form.get("kickoff"))
    f["flag"] = SA.bad_words(f["promises"])
    first = not old.get("at")
    _put(q, {**old, **f, "at": db.now(), "first_at": old.get("first_at") or db.now(), "by": A.name_of(p)})
    if first:
        db.add_lead_event(lead_id, "agent_handoff", f"ตัวแทน {A.name_of(p)} ส่งใบส่งต่อ ({q['number']})", f"agent:{A.name_of(p)}")
    if first or (f["flag"] and not old.get("flag")):
        warn = f" · ⚠️ มีคำที่อาจเป็นการสัญญาผลลัพธ์ ({f['flag']}) คุยกับลูกค้าก่อนเริ่มงาน" if f["flag"] else ""
        pipeline.alert_admins(f"📦 ใบส่งต่อจากตัวแทน {A.name_of(p)}: {lead['domain']} — งานชิ้นแรกภายใน {day7(q)}{warn}",
                              f"/admin/leads/{lead_id}#handoff", "agent_handoff", subject=f"ใบส่งต่อลูกค้าใหม่: {lead['domain']}")
    return True, "ส่งใบส่งต่อให้ทีมแล้ว — ระบบจะแจ้งเมื่อทีมรับงานและเมื่อส่งงานชิ้นแรก" if first else "บันทึกแล้ว ทีมเห็นข้อมูลล่าสุด"


def receive(lead_id: int, who: str) -> str:
    from . import agents as A
    q = quote_of(lead_id)
    d = data(q)
    if not d.get("at"):
        return "ตัวแทนยังไม่ได้กรอกใบส่งต่อ"
    if d.get("received_at"):
        return "รับงานไปแล้ว"
    _put(q, {**d, "received_at": db.now(), "received_by": who})
    lead = db.get_lead(lead_id)
    db.add_lead_event(lead_id, "agent_handoff", f"ทีมส่งมอบรับงาน {q['number']}", who)
    p = _agent_of(lead)
    if p:
        join = " ทีมจะชวนคุณเข้าคอลเริ่มงาน" if d.get("kickoff") else ""
        A._notify_agent(p, f"ทีมส่งมอบรับงาน {lead['domain']} แล้ว งานชิ้นแรกภายใน {day7(q)}{join}", subject="เจอ.AI: ทีมรับงานลูกค้าของคุณแล้ว", anchor=f"lead{lead_id}")
    return "รับงานแล้ว — แจ้งตัวแทนแล้ว"


def first_work(lead_id: int, who: str, note: str = "") -> str:
    """ส่งงานชิ้นแรกแล้ว (กดเองที่หน้าลีด หรือระบบเรียกเมื่อส่งมอบงานในพื้นที่งาน) → แจ้งตัวแทนครั้งเดียว"""
    from . import agents as A
    q = quote_of(lead_id)
    d = data(q)
    if not d:
        return "ดีลนี้ไม่มีใบส่งต่อ"
    if d.get("first_work_at"):
        return "บันทึกไปแล้ว"
    _put(q, {**d, "first_work_at": db.now()})
    lead = db.get_lead(lead_id)
    db.add_lead_event(lead_id, "agent_handoff", "ส่งงานชิ้นแรกให้ลูกค้าแล้ว" + (f": {note[:200]}" if note else ""), who)
    p = _agent_of(lead)
    if p:
        A._notify_agent(p, f"ส่งงานชิ้นแรกให้ {lead['domain']} แล้ว — จังหวะดีที่จะทักไปถามว่าลูกค้าเห็นงานหรือยัง", subject="เจอ.AI: ส่งงานชิ้นแรกให้ลูกค้าของคุณแล้ว",
                        anchor=f"lead{lead_id}")
    return "บันทึกแล้ว — แจ้งตัวแทนแล้ว"


def run_reminders(now: dt.datetime | None = None, sink: list | None = None) -> int:
    """รอบรายวัน: ครบ 24 ชม. แล้วยังไม่กรอก → เตือนตัวแทนครั้งเดียว + แจ้งทีม"""
    from . import agents as A, pipeline
    if not A.closing_on():
        return 0
    now, n = now or dt.datetime.now(), 0
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM quotes WHERE status='paid' AND handoff_json IS NOT NULL ORDER BY id DESC LIMIT 1000")).fetchall()
    for q in rows:
        d = data(q)
        if d.get("at") or d.get("reminded_at") or not d.get("asked_at"):
            continue
        if now < dt.datetime.fromisoformat(d["asked_at"][:19]) + dt.timedelta(hours=DUE_HOURS):
            continue
        lead = db.get_lead(q["lead_id"])
        p = _agent_of(lead)
        if not p:
            continue
        _put(q, {**d, "reminded_at": db.now()})
        sink.append(p["id"]) if sink is not None else A._notify_agent(p, f"ยังไม่ได้กรอกใบส่งต่อของ {lead['domain']} (ครบ {DUE_HOURS} ชม. แล้ว) ทีมรอข้อมูลนี้ก่อนเริ่มงาน", subject="เจอ.AI: ยังไม่ได้กรอกใบส่งต่อ",
                        anchor=f"lead{lead['id']}")
        pipeline.alert_admins(f"ตัวแทน {A.name_of(p)} ยังไม่กรอกใบส่งต่อ {lead['domain']} เกิน {DUE_HOURS} ชม.", f"/admin/leads/{lead['id']}#handoff", "agent_handoff",
                              subject=f"ใบส่งต่อยังไม่มา: {lead['domain']}")
        n += 1
    return n


def view(q) -> dict | None:
    """สำหรับการ์ดในแดชบอร์ดตัวแทนและหน้าลีดของทีม"""
    d = data(q)
    if not d:
        return None
    step = "done" if d.get("first_work_at") else "received" if d.get("received_at") else "sent" if d.get("at") else "todo"
    return {**d, "step": step, "day7": day7(q), "number": q["number"], "quote_id": q["id"], "channel_label": CHANNELS.get(d.get("channel"), ""),
            "label": {"todo": f"รอกรอกใบส่งต่อ (ภายใน {DUE_HOURS} ชม. หลังจ่าย)", "sent": "ส่งใบส่งต่อแล้ว รอทีมรับงาน", "received": "ทีมรับงานแล้ว",
                      "done": "ส่งงานชิ้นแรกให้ลูกค้าแล้ว"}[step]}


# ---------------------------------------------------------------- ตัวชี้วัด
def _t(s) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat((s or "")[:19])
    except ValueError:
        return None


def _rate(n: int, of: int) -> dict:
    return {"n": n, "of": of, "pct": round(100 * n / of) if of else None}


def metrics(p, now: dt.datetime | None = None) -> dict:
    """ทุกตัวนับตั้งแต่เริ่มใช้ระบบ · ยังไม่มีข้อมูล = pct None (หน้าเว็บขึ้น —)"""
    from . import agent_deals as AD, agent_meet as AM, agents as A
    now = now or dt.datetime.now()
    leads = {l["id"]: l for l in AD._leads_of(p["id"])}
    with db.get_conn() as c:
        meets = c.execute(db.q("SELECT status, slot_start, duration_min FROM agent_meetings WHERE partner_id=?"), (p["id"],)).fetchall()
        qs = c.execute(db.q("SELECT q.lead_id, q.status, q.sent_at, q.paid_at FROM quotes q JOIN leads l ON l.id=q.lead_id WHERE l.partner_id=?"), (p["id"],)).fetchall()
    held, gone = sum(1 for m in meets if m["status"] == "held"), sum(1 for m in meets if m["status"] == "no_show")
    waiting = sum(1 for m in meets if m["status"] == "confirmed" and (AM.AP.parse(m["slot_start"]) or AM.AP.now()) <= AM.AP.now())
    by = {}
    for q in qs:
        by.setdefault(q["lead_id"], []).append(q)
    fast = of_fast = 0
    days = []
    for lid, l in leads.items():
        t0 = _t((AD.call_of(l) or {}).get("first_at"))
        if not t0:
            continue
        sent = [t for t in (_t(q["sent_at"]) for q in by.get(lid, [])) if t]
        quick = any(t <= t0 + dt.timedelta(hours=24) for t in sent)
        if quick or now >= t0 + dt.timedelta(hours=24):                  # ยังไม่ครบ 24 ชม. และยังไม่ส่ง = ยังไม่ตัดสิน
            of_fast += 1
            fast += quick
        paid = [t for t in (_t(q["paid_at"]) for q in by.get(lid, []) if q["status"] == "paid") if t]
        if paid:
            days.append(max(0.0, (min(paid) - t0).total_seconds() / 86400))
    offered = [lid for lid, v in by.items() if any(q["sent_at"] for q in v)]
    won = [lid for lid in offered if any(q["status"] == "paid" for q in by[lid])]
    lost = {}
    for l in leads.values():
        if l["agent_status"] == "lost" and l["agent_lost_reason"]:
            lost[l["agent_lost_reason"]] = lost.get(l["agent_lost_reason"], 0) + 1
    top = sorted(lost.items(), key=lambda x: -x[1])[:3]
    return {"meet": _rate(held, held + gone), "waiting": waiting, "quote24": _rate(fast, of_fast), "won": _rate(len(won), len(offered)),
            "days": round(sum(days) / len(days), 1) if days else None, "n_days": len(days),
            "lost": [{"label": A.LOST_REASONS.get(k, k), "n": n} for k, n in top]}
