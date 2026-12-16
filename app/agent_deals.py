"""ช่วง B ของตัวแทนปิดการขายเอง (flag agent_closing): ดีลไม่หลุดระหว่างทาง

1. แบบฟอร์มหลังคุย (ขั้น ③) — 5 ช่อง: เป้าหมาย · ภาษา · ผู้ตัดสินใจ · รอบจ่ายที่สะดวก · ข้อกังวล
   → ระบบแนะนำภาษา/รอบจ่าย (กรอกเมนูใบเสนอราคาให้ล่วงหน้า) + ร่างสรุปการคุยจากสิ่งที่กรอก ให้ตัวแทนแก้
   สรุปแสดงบนหน้าข้อเสนอเมื่อตัวแทนเลือกให้แสดง (ผู้ตัดสินใจ/งบ เป็นข้อมูลภายใน ไม่ขึ้นหน้าข้อเสนอ)
   ร่างจากแม่แบบ ไม่เรียก AI ที่เสียเงิน · ผ่านตัวตรวจคำสัญญาผลลัพธ์ก่อนบันทึก
2. ติดตามวันที่ 1 · 3 · 7 · 14 หลังส่งข้อเสนอ (ขั้น ⑤) — แดชบอร์ดขึ้นรายการที่ต้องติดตามวันนี้ + ร่างข้อความให้คัดลอก
   รอบรายวันแจ้งตัวแทน (LINE/อีเมล) ครั้งเดียวต่อรอบ · แจ้งทันทีเมื่อลูกค้าเปิดดูข้อเสนอครั้งแรก
   หยุดเมื่อลูกค้ายืนยัน/ยกเลิก หรือขอไม่รับการติดต่อ · ครบวันที่ 14 = ชวนให้ตัดสิน (รอจังหวะ/ไม่ได้ดีล)
3. ปุ่มขอความช่วยเหลือ — หมวดตามสิทธิ์ของตัวแทน · ทีมตอบภายใน 4 ชม. ทำการ · ดีลยังเป็นของตัวแทน
"""
from __future__ import annotations
import datetime as dt
import json
import re

from . import db

# ---------------------------------------------------------------- แบบฟอร์มหลังคุย
BUDGET = {"year": "จ่ายครั้งเดียวทั้งปีได้", "half": "แบ่งจ่าย 2 งวด", "quarter": "แบ่งจ่าย 4 งวด", "unsure": "ยังไม่แน่ใจ"}
MAX_FIELD = 500
MAX_SUMMARY = 1500


def call_of(lead) -> dict | None:
    raw = lead["agent_call_json"] if "agent_call_json" in lead.keys() else None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def recommend(call: dict) -> dict:
    """ภาษาและรอบจ่ายที่แนะนำจากแบบฟอร์ม — ยังไม่แน่ใจ = รายปี (ต่อเดือนถูกที่สุด) พร้อมบอกเหตุผล"""
    from . import catalog as C
    langs = [x for x in (call.get("langs") or []) if x in C.LANGS] or ["th"]
    b = call.get("budget") or "unsure"
    cyc = b if b in C.CYCLES else "year"
    pr = C.price(cyc, langs)
    why = ("ลูกค้ายังไม่แน่ใจรอบจ่าย — รายปีต่อเดือนถูกที่สุด เสนอเป็นตัวเลือกแรก แล้วให้ลูกค้าเทียบอีก 2 แบบในหน้าข้อเสนอ"
           if b not in C.CYCLES else f"ตามที่ลูกค้าบอกว่า{BUDGET[b]}")
    return {"cycle": cyc, "langs": langs, "lang_names": C.lang_names(langs), "short": C.SHORT[cyc], "net": pr["net"],
            "first": pr["first_total"], "why": why}


def draft_summary(call: dict) -> str:
    """สรุปสำหรับลูกค้า (ไม่มีผู้ตัดสินใจ/งบ) จากสิ่งที่ตัวแทนกรอก — ไม่เติมข้อเท็จจริงที่ไม่ได้กรอก"""
    from . import catalog as C
    lines = ["สรุปจากการคุยกัน"]
    if call.get("goal"):
        lines.append(f"• เป้าหมาย: {call['goal']}")
    langs = [x for x in (call.get("langs") or []) if x in C.LANGS]
    if langs:
        lines.append(f"• ภาษาที่ต้องการให้ AI แนะนำธุรกิจ: {C.lang_names(langs)}")
    if call.get("concerns"):
        lines.append(f"• สิ่งที่อยากให้ชัดก่อนตัดสินใจ: {call['concerns']}")
    lines.append("• สิ่งที่เราจะทำ: ส่งงานชิ้นแรกภายในวันที่ 7 และรายงานทุกสัปดาห์ว่า AI แนะนำธุรกิจในคำถามเป้าหมายหรือไม่")
    return "\n".join(lines)


def _clean(t: str, n: int = MAX_FIELD) -> str:
    return re.sub(r"[ \t]+", " ", (t or "").strip())[:n]


def save_call(p, lead_id: int, form: dict, who: str) -> tuple[dict | None, str]:
    """บันทึกแบบฟอร์มหลังคุย · ครั้งแรก = ร่างสรุปให้ · สถานะ → คุยแล้ว (ถ้ายังไม่มีใบเสนอราคาเดินอยู่)"""
    from . import agents as A, catalog as C, sales_assets as SA
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return None, "ไม่พบลีดนี้"
    old = call_of(lead) or {}
    call = {"goal": _clean(form.get("goal")), "decider": _clean(form.get("decider"), 200),
            "budget": form.get("budget") if form.get("budget") in BUDGET else "unsure",
            "concerns": _clean(form.get("concerns")),
            "langs": [x for x in dict.fromkeys(form.get("langs") or []) if x in C.LANGS][:C.MAX_LANGS]}
    if not call["goal"]:
        return None, "ใส่เป้าหมายของลูกค้า (ลูกค้าอยากได้อะไรจากการถูก AI แนะนำ)"
    if not call["langs"]:
        return None, "เลือกภาษาที่ลูกค้าต้องการอย่างน้อย 1 ภาษา"
    for k in ("goal", "concerns"):
        w = SA.bad_words(call[k])
        if w:
            return None, f"มีคำที่สัญญาผลลัพธ์ ({w}) — จดสิ่งที่ลูกค้าพูด ไม่ใช่สิ่งที่เราสัญญา"
    summary = form.get("summary")
    if summary is None or not str(summary).strip():
        summary = draft_summary(call)
    summary = re.sub(r"\r\n?", "\n", str(summary)).strip()[:MAX_SUMMARY]
    w = SA.bad_words(summary)
    if w:
        return None, f"สรุปมีคำที่สัญญาผลลัพธ์ ({w}) — สรุปบอกได้แค่สิ่งที่คุยกันและงานที่เราทำ"
    call.update({"summary": summary, "share": bool(form.get("share")), "at": db.now(), "by": who,
                 "first_at": old.get("first_at") or db.now()})
    db.update_lead(lead_id, agent_call_json=json.dumps(call, ensure_ascii=False))
    first = not old
    if first:
        db.add_lead_event(lead_id, "agent_call", f"ตัวแทน {A.name_of(p)} บันทึกหลังคุย", who)
    if A.deal_stage(lead)[0] in ("new", "contacted", "meeting"):
        db.update_lead(lead_id, agent_status="met")
    from . import agent_meet
    agent_meet.on_call_saved(p, lead_id)               # นัดที่ถึงเวลาแล้ว = คุยจริง (ใช้คิดตัวชี้วัด)
    return call, ("บันทึกหลังคุยแล้ว — ดูภาษาและรอบจ่ายที่แนะนำ แล้วออกใบเสนอราคาจากดีลได้เลย" if first else "บันทึกแล้ว")


def quote_summary(q) -> str:
    """สรุปการคุยที่ขึ้นหน้าข้อเสนอ — เฉพาะใบของตัวแทนที่เลือกให้แสดง"""
    if not (q["agent_id"] if "agent_id" in q.keys() else None):
        return ""
    lead = db.get_lead(q["lead_id"])
    c = call_of(lead) if lead else None
    return c["summary"] if (c and c.get("share") and c.get("summary")) else ""


# ---------------------------------------------------------------- ติดตาม 1-3-7-14
STEPS = (1, 3, 7, 14)


def _log(lead) -> dict:
    raw = lead["agent_follow_json"] if "agent_follow_json" in lead.keys() else None
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def _days_since(ts: str, today: dt.date) -> int:
    try:
        return (today - dt.date.fromisoformat((ts or "")[:10])).days
    except ValueError:
        return -1


def message(step: int, p, q, call: dict | None, url: str) -> str:
    """ร่างข้อความติดตาม (ตัวแทนแก้และส่งเอง) — ไม่มีคำสัญญาผลลัพธ์ · ไม่ใส่ราคาใหม่"""
    from . import agents as A
    me = A.name_of(p)
    concern = (call or {}).get("concerns") or ""
    if step == 1:
        return (f"สวัสดี นี่ {me} จากเจอ.AI ขอบคุณที่ให้เวลาคุยกัน ข้อเสนอที่ส่งไปอยู่ที่ลิงก์นี้ {url} "
                "มีส่วนไหนอยากให้อธิบายเพิ่ม บอกได้เลย")
    if step == 3:
        return (f"สวัสดี นี่ {me} จากเจอ.AI ในข้อเสนอมีรอบจ่ายให้เลือก 3 แบบ และแผนงานรายเดือน ถ้าสะดวก "
                f"ขอเวลา 10 นาทีช่วยเทียบให้ว่าแบบไหนเหมาะ {url}")
    if step == 7:
        extra = f" เรื่อง{concern[:120]} ที่คุยกันไว้ อยากให้อธิบายเพิ่มตรงไหนบอกได้" if concern else ""
        return (f"สวัสดี นี่ {me} จากเจอ.AI ตามมาดูว่ามีคำถามเรื่องข้อเสนอไหม{extra} "
                f"ถ้าอยากเห็นผลตรวจล่าสุดของเว็บก่อนตัดสินใจ บอกได้เลย {url}")
    return (f"สวัสดี นี่ {me} จากเจอ.AI ขอถามตรง ๆ ว่าตอนนี้พร้อมเริ่มไหม ถ้ายังไม่ใช่จังหวะก็ไม่เป็นไร "
            "บอกเวลาที่สะดวกให้ติดต่อกลับได้ แล้วจะเว้นไว้ก่อน")


def follow_state(p, lead, q, today: dt.date | None = None) -> dict | None:
    """รอบติดตามที่ถึงแล้วและยังไม่ได้ทำ (เอารอบล่าสุด ข้ามรอบเก่าที่เลยมา) · None = ไม่มีอะไรต้องทำ"""
    from . import partners
    today = today or dt.date.today()
    if q is None or q["status"] not in ("sent", "viewed") or lead["unsub_at"]:
        return None
    if (q["approval"] if "approval" in q.keys() else None) == "pending":
        return None
    days = _days_since(q["sent_at"], today)
    if days < STEPS[0]:
        return None
    log = _log(lead).get(str(q["id"]), {})
    due = [s for s in STEPS if s <= days]
    step = due[-1]
    if str(step) in (log.get("done") or {}):
        if step == STEPS[-1]:
            return {"step": "decide", "days": days, "quote_id": q["id"],
                    "text": "ครบวันที่ 14 แล้ว — ถ้าลูกค้าตกลง ให้กดยืนยันในหน้าใบเสนอราคา ถ้ายังไม่พร้อมหรือไม่เอา เลือกด้านล่าง"}
        return None
    url = f"{partners._base()}/q/{q['token']}"
    return {"step": step, "days": days, "quote_id": q["id"], "viewed": q["status"] == "viewed",
            "text": message(step, p, q, call_of(lead), url)}


def mark_followed(p, lead_id: int, qid: int, step: int, note: str = "") -> str:
    from . import agents as A
    lead = db.get_lead(lead_id)
    q = db.get_quote(qid)
    if not lead or lead["partner_id"] != p["id"] or not q or q["lead_id"] != lead_id:
        return "ไม่พบดีลนี้"
    if step not in STEPS:
        return "รอบติดตามไม่ถูกต้อง"
    log = _log(lead)
    cur = log.setdefault(str(qid), {})
    done = cur.setdefault("done", {})
    for s in STEPS:                                   # ทำรอบนี้ = รอบก่อนหน้าที่เลยมาถือว่าผ่านไปแล้ว
        if s <= step:
            done.setdefault(str(s), db.now())
    db.update_lead(lead_id, agent_follow_json=json.dumps(log, ensure_ascii=False))
    db.add_lead_event(lead_id, "agent_follow", f"ติดตามวันที่ {step} แล้ว" + (f" — {note[:300]}" if note else ""), f"agent:{A.name_of(p)}")
    return f"บันทึกการติดตามวันที่ {step} แล้ว"


def close_deal(p, lead_id: int, qid: int, status: str, follow_at: str = "", reason: str = "", note: str = "") -> str:
    """ลูกค้ายังไม่พร้อม/ไม่เอา ทั้งที่มีใบเปิดอยู่: ตรวจข้อมูลให้ครบก่อน แล้วยกเลิกใบ + ตั้งสถานะในครั้งเดียว (ข้อมูลไม่ครบ = ใบไม่ถูกยกเลิก)"""
    from . import agents as A
    lead, q = db.get_lead(lead_id), db.get_quote(qid)
    if not lead or lead["partner_id"] != p["id"] or not q or q["lead_id"] != lead_id:
        return "ไม่พบดีลนี้"
    if q["status"] not in ("draft", "sent", "viewed"):
        return "ใบนี้ลูกค้ายืนยันหรือปิดไปแล้ว เปลี่ยนสถานะเองไม่ได้"
    if status == "nurture":
        try:
            d = dt.date.fromisoformat((follow_at or "").strip()[:10])
        except ValueError:
            return "รอจังหวะ: ใส่วันที่จะกลับมาคุย (ใบเสนอราคายังเปิดอยู่)"
        if d <= dt.date.today():
            return "วันกลับมาคุยต้องเป็นวันในอนาคต (ใบเสนอราคายังเปิดอยู่)"
    elif status == "lost":
        if reason not in A.LOST_REASONS:
            return "ไม่ได้ดีล: เลือกเหตุผลก่อน (ใบเสนอราคายังเปิดอยู่)"
    else:
        return "เลือก รอจังหวะ หรือ ไม่ได้ดีล"
    A.cancel_quote(p, qid)
    if db.get_quote(qid)["status"] != "cancelled":
        return "ยกเลิกใบเสนอราคาไม่สำเร็จ ลองใหม่อีกครั้ง"
    return f"ยกเลิกใบ {q['number']} แล้ว · " + A.set_deal(p, lead_id, status, note, follow_at, reason)


def run_reminders(today: dt.date | None = None, sink: list | None = None) -> dict:
    """รอบรายวัน: แจ้งตัวแทนเมื่อถึงรอบติดตาม (ครั้งเดียวต่อรอบ) · ลีดรอจังหวะที่ถึงวันกลับมาคุย
    sink = ไม่แจ้งทีละดีล แค่จดรหัสตัวแทนที่มีเรื่องใหม่ (agent_line.daily รวมเป็นสรุปเช้าข้อความเดียว)"""
    from . import agents as A
    res = {"follow": 0, "nurture": 0}
    from . import agent_rollout
    agent_rollout.tick("agent_daily_last")
    if not A.closing_on():
        return res
    today = today or dt.date.today()
    for p in A.list_agents():
        if p["status"] != "active" or not A.closing_for(p):
            continue
        for lead in _leads_of(p["id"]):
            q = A.open_quote(lead["id"])
            st = follow_state(p, lead, q, today)
            if st and isinstance(st["step"], int):
                log = _log(lead)
                cur = log.setdefault(str(q["id"]), {})
                sent = cur.setdefault("notified", {})
                if str(st["step"]) not in sent:
                    sent[str(st["step"])] = db.now()
                    db.update_lead(lead["id"], agent_follow_json=json.dumps(log, ensure_ascii=False))
                    sink.append(p["id"]) if sink is not None else A._notify_agent(p, f"ถึงรอบติดตามวันที่ {st['step']} ของ {lead['domain']} (ใบ {q['number']}) — มีข้อความร่างให้คัดลอกในแดชบอร์ด",
                                    subject="เจอ.AI: ถึงรอบติดตามลูกค้า", anchor="follow")
                    res["follow"] += 1
            fa = lead["agent_follow_at"] if "agent_follow_at" in lead.keys() else None
            if (lead["agent_status"] if "agent_status" in lead.keys() else None) == "nurture" and fa and fa <= today.isoformat():
                key = f"nurture-{fa}"
                log = _log(lead)
                if key not in log:
                    log[key] = db.now()
                    db.update_lead(lead["id"], agent_follow_json=json.dumps(log, ensure_ascii=False))
                    sink.append(p["id"]) if sink is not None else A._notify_agent(p, f"ถึงวันกลับมาคุยกับ {lead['domain']} ที่ตั้งไว้ ({fa})", subject="เจอ.AI: ถึงวันกลับมาคุยกับลูกค้า",
                                    anchor="leads")
                    res["nurture"] += 1
    return res


def _leads_of(pid: int) -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM leads WHERE partner_id=? ORDER BY id DESC LIMIT 500"), (pid,)).fetchall()


def on_viewed(q) -> None:
    """ลูกค้าเปิดดูข้อเสนอครั้งแรก → แจ้งตัวแทนเจ้าของดีล (จังหวะดีที่จะทักไป)"""
    from . import agents as A
    aid = q["agent_id"] if "agent_id" in q.keys() else None
    if not aid or not A.closing_for(aid):
        return
    p = db.get_partner(aid)
    lead = db.get_lead(q["lead_id"])
    if p and lead and lead["partner_id"] == p["id"]:
        A._notify_agent(p, f"ลูกค้า {lead['domain']} เปิดดูข้อเสนอ {q['number']} แล้ว — จังหวะดีที่จะทักไปถามว่ามีคำถามไหม",
                        subject="เจอ.AI: ลูกค้าเปิดดูข้อเสนอแล้ว", anchor="leads")


# ---------------------------------------------------------------- ขอความช่วยเหลือ
HELP_KINDS = {"scope": "ขอบเขตงานนอกแคตตาล็อก (หลายสาขา/งานพิเศษ)", "tech": "คำถามเทคนิคที่ตอบไม่ได้",
              "terms": "ลูกค้าขอเงื่อนไขสัญญาพิเศษ", "corporate": "ลูกค้าองค์กรต้องการใบเสนอราคาแบบบริษัท",
              "complaint": "ข้อร้องเรียน", "other": "อื่น ๆ"}
SLA_HOURS = 4
WORK = (9, 18)          # เวลาทำการ จ.–ศ.


def sla_due(created: dt.datetime) -> dt.datetime:
    """ครบ 4 ชม. ทำการ (จ.–ศ. 09:00–18:00) นับจากเวลาส่งคำขอ"""
    t, left = created, dt.timedelta(hours=SLA_HOURS)
    for _ in range(400):
        if t.weekday() >= 5 or t.hour >= WORK[1]:
            t = (t + dt.timedelta(days=1)).replace(hour=WORK[0], minute=0, second=0, microsecond=0)
            continue
        if t.hour < WORK[0]:
            t = t.replace(hour=WORK[0], minute=0, second=0, microsecond=0)
        end = t.replace(hour=WORK[1], minute=0, second=0, microsecond=0)
        if t + left <= end:
            return t + left
        left -= end - t
        t = end
    return t


def ask_help(p, kind: str, body: str, lead_id: int = 0) -> str:
    from . import agents as A, pipeline
    if kind not in HELP_KINDS:
        return "เลือกหมวดคำขอ"
    body = re.sub(r"\r\n?", "\n", (body or "").strip())[:2000]
    if len(body) < 10:
        return "เล่ารายละเอียดสั้น ๆ ว่าต้องการให้ทีมช่วยอะไร"
    lead = db.get_lead(lead_id) if lead_id else None
    if lead_id and (not lead or lead["partner_id"] != p["id"]):
        return "ไม่พบลีดนี้"
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_help(created_at, partner_id, lead_id, kind, body, status) VALUES(?,?,?,?,?,?)"),
                  (db.now(), p["id"], lead_id or None, kind, body, "open"))
    if lead:
        db.add_lead_event(lead["id"], "agent_help", f"ตัวแทน {A.name_of(p)} ขอความช่วยเหลือ: {HELP_KINDS[kind]}", f"agent:{A.name_of(p)}")
    due = sla_due(dt.datetime.now())
    pipeline.alert_admins(f"🙋 ตัวแทน {A.name_of(p)} ขอความช่วยเหลือ ({HELP_KINDS[kind]}) — ตอบภายใน {due:%d/%m %H:%M}",
                          "/admin/sales-agents#help", "agent_help", subject=f"ตัวแทนขอความช่วยเหลือ: {HELP_KINDS[kind]}")
    return f"ส่งคำขอแล้ว — ทีมจะตอบภายใน {SLA_HOURS} ชม. ทำการ (ภายใน {due:%d/%m %H:%M}) · ดีลยังเป็นของคุณ ค่าคอมไม่ลด"


def _row(r, now: dt.datetime) -> dict:
    d = dict(r)
    try:
        due = sla_due(dt.datetime.fromisoformat(d["created_at"][:19]))
    except ValueError:
        due = now
    d["kind_label"] = HELP_KINDS.get(d["kind"], d["kind"])
    d["due"] = due.strftime("%Y-%m-%d %H:%M")
    d["late"] = d["status"] == "open" and now > due
    return d


def my_help(pid: int, limit: int = 20) -> list[dict]:
    now = dt.datetime.now()
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM agent_help WHERE partner_id=? ORDER BY id DESC LIMIT ?"), (pid, limit)).fetchall()
    return [_row(r, now) for r in rows]


def open_help(limit: int = 100) -> list[dict]:
    now = dt.datetime.now()
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT h.*, p.name AS agent_name, l.domain AS domain FROM agent_help h "
                              "LEFT JOIN partners p ON p.id=h.partner_id LEFT JOIN leads l ON l.id=h.lead_id "
                              "ORDER BY CASE WHEN h.status='open' THEN 0 ELSE 1 END, h.id DESC LIMIT ?"), (limit,)).fetchall()
    return [_row(r, now) for r in rows]


def answer_help(hid: int, answer: str, who: str) -> str:
    from . import agents as A
    answer = re.sub(r"\r\n?", "\n", (answer or "").strip())[:2000]
    if len(answer) < 2:
        return "ใส่คำตอบก่อน"
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT * FROM agent_help WHERE id=?"), (hid,)).fetchone()
        if not r:
            return "ไม่พบคำขอนี้"
        c.execute(db.q("UPDATE agent_help SET status='answered', answer=?, answered_by=?, answered_at=? WHERE id=?"),
                  (answer, who, db.now(), hid))
    p = db.get_partner(r["partner_id"])
    if p:
        A._notify_agent(p, f"ทีมตอบคำขอของคุณแล้ว ({HELP_KINDS.get(r['kind'], r['kind'])}): {answer[:300]}",
                        subject="เจอ.AI: ทีมตอบคำขอของคุณแล้ว", anchor="help")
    return "ตอบแล้ว — แจ้งตัวแทนแล้ว"
