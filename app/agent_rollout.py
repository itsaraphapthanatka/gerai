"""ช่วง E: เปิด "ตัวแทนปิดการขายเอง" ทีละกลุ่ม + เช็กความพร้อมก่อนเปิดจริง (เจ้าของเท่านั้น · หน้า /admin/sales-agents#rollout)

โหมด: off = ปิดทั้งหมด · pilot = เฉพาะคนที่เจ้าของเลือก (partners.closing_pilot=1) · all = ทุกคน
  ยังไม่เคยเลือกขอบเขต + flag เปิดอยู่ = ทุกคน (พฤติกรรมเดิม)
  ใครได้ใช้ ถามที่เดียว: agents.closing_for(p) · agents.closing_on() = ระบบเปิดอยู่ (ใช้กับหน้าของลูกค้าและงานเบื้องหลัง)
ถอดคนออกไม่ได้ขณะมีดีลค้าง เพราะเครื่องมือดูแลดีลจะหายไปพร้อมกัน · เปลี่ยน all → pilot จึงเก็บคนที่มีดีลค้างไว้ในกลุ่มให้เอง
"""
from __future__ import annotations
import datetime as dt
import json
import os

from . import db

MODES = {"off": "ปิด", "pilot": "เฉพาะกลุ่มนำร่อง", "all": "ตัวแทนทุกคน"}
TICKS = {"agent_jobs_last": 10, "agent_meet_last": 45, "agent_daily_last": 26 * 60}        # งานเบื้องหลังที่ต้องวิ่ง: นาทีที่ยังถือว่าปกติ


def mode() -> str:
    from . import agents as A
    return "off" if not A.closing_on() else A.closing_scope()


def env_locked() -> bool:
    return os.getenv("GEO_FLAG_AGENT_CLOSING") is not None


def in_flight(p) -> list[str]:
    """งานค้างที่ต้องใช้เครื่องมือปิดการขายเอง — ว่าง = ถอดออกจากกลุ่มได้"""
    from . import agents as A, agent_meet as AM, agent_handoff as AH, quotes as Q
    quotes = meets = hand = 0
    for lead in A.own_leads(p):
        qs = db.list_quotes(lead["id"])
        quotes += sum(1 for q in qs if q["status"] in Q.OPEN and A._get(q, "agent_id"))
        hand += sum(1 for q in qs if q["status"] == "paid" and AH.data(q) and not AH.data(q).get("at"))
        m = AM.active(lead["id"])
        meets += bool(m and m["status"] == "confirmed" and m["partner_id"] == p["id"] and (AM.AP.parse(m["slot_start"]) or AM.AP.now()) > AM.AP.now())
    appr = len(A.pending_approvals(p)) if A._get(p, "is_team_lead") else 0
    return [f"{t} {n}" for t, n in (("ใบเสนอราคาที่เปิดอยู่", quotes), ("นัดที่ยืนยันแล้ว", meets), ("ใบส่งต่อที่ยังไม่กรอก", hand), ("ใบของลูกทีมที่รออนุมัติ", appr)) if n]


def _pilots() -> list:
    from . import agents as A
    return [a for a in A.list_agents() if A._get(a, "closing_pilot")]


def set_mode(new: str, who: str, force: bool = False) -> str:
    from . import agents as A, flags
    if new not in MODES:
        return "ไม่รู้จักโหมดนี้"
    if env_locked():
        return "สวิตช์นี้ถูกตั้งจากเซิร์ฟเวอร์ (GEO_FLAG_AGENT_CLOSING) เปลี่ยนจากหน้านี้ไม่ได้"
    cur = mode()
    if new == cur:
        return f"ใช้โหมด \"{MODES[new]}\" อยู่แล้ว"
    if new != "off" and not flags.enabled(A.FLAG):
        return "ต้องเปิดระบบตัวแทนขาย (sales_agents) ก่อน"
    if new == "all" and not force:
        bad = [c["label"] for c in readiness() if c["state"] == "bad"]
        if bad:
            return "ยังเปิดให้ทุกคนไม่ได้ ต้องแก้ก่อน: " + " · ".join(bad) + " (หรือติ๊กยืนยันถ้าเป็นระบบทดสอบ)"
    busy = [a for a in A.list_agents() if in_flight(a)] if cur != "off" and new != "all" else []
    if new == "off" and busy and not force:
        return f"ตัวแทน {len(busy)} คนมีดีลค้าง ปิดตอนนี้ลิงก์นัดของลูกค้าจะใช้ไม่ได้และตัวแทนดูแลดีลต่อไม่ได้ — ติ๊กยืนยันถ้าต้องการปิดจริง"
    kept = []
    if new == "pilot" and cur == "all":
        for a in busy:
            if not A._get(a, "closing_pilot"):
                _put(a, True, who, "มีดีลค้างตอนเปลี่ยนเป็นกลุ่มนำร่อง")
                kept.append(A.name_of(a))
    if new != "off":
        db.set_setting("agent_closing_scope", new)                  # ตั้งขอบเขตก่อนเปิดสวิตช์ ไม่ให้มีช่วงที่เปิดให้ทุกคน
    flags.set_enabled(A.CLOSING_FLAG, new != "off")
    db.set_setting("agent_closing_mode_by", f"{who} · {db.now()[:16].replace('T', ' ')}")
    note = f"เปลี่ยนเป็น \"{MODES[new]}\" แล้ว"
    if kept:
        note += f" · ใส่ {', '.join(kept)} ไว้ในกลุ่มให้ เพราะมีดีลค้าง"
    if new == "pilot" and not _pilots():
        note += " · ยังไม่มีใครในกลุ่ม เลือกตัวแทนด้านล่าง"
    return note


def _put(p, on: bool, who: str, why: str = "") -> None:
    from . import partners
    db.update_partner(p["id"], closing_pilot=1 if on else 0)
    partners._record(p["id"], ("เข้ากลุ่มปิดการขายเอง" if on else "ออกจากกลุ่มปิดการขายเอง") + f" ({who})" + (f" · {why}" if why else ""))


def add(p, who: str, team: bool = False) -> str:
    """เพิ่มคนเดียว หรือหัวหน้าทีมพร้อมลูกทีม (ไม่รวมคนที่ยังไม่อนุมัติหรือพักไว้)"""
    from . import agents as A
    if not A.is_agent(p):
        return "ไม่พบตัวแทนนี้"
    todo = [a for a in [p, *(A.members(p) if team else [])] if a["status"] == "active" and not A._get(a, "closing_pilot")]
    if not todo:
        return "อยู่ในกลุ่มแล้ว หรือยังไม่ได้เปิดใช้งาน"
    for a in todo:
        _put(a, True, who)
        if mode() == "pilot":
            A._notify_agent(a, "คุณได้สิทธิ์ปิดการขายเองแล้ว — นัดลูกค้า ส่งใบเสนอราคา และติดตามได้จากแดชบอร์ด อ่านสัญญาฉบับใหม่และบทเรียนตอนที่ 7, 13 ก่อนเริ่ม",
                            subject="เจอ.AI: เปิดสิทธิ์ปิดการขายเอง", anchor="leads")
    return f"เพิ่ม {', '.join(A.name_of(a) for a in todo)} เข้ากลุ่มแล้ว" + ("" if mode() == "pilot" else " (มีผลเมื่อใช้โหมดกลุ่มนำร่อง)")


def remove(p, who: str) -> str:
    from . import agents as A
    if not A.is_agent(p) or not A._get(p, "closing_pilot"):
        return "ตัวแทนนี้ไม่ได้อยู่ในกลุ่ม"
    busy = in_flight(p) if mode() == "pilot" else []
    if busy:
        return f"ยังถอด {A.name_of(p)} ไม่ได้ — มี{' · '.join(busy)} · ปิดงานหรือโอนลีดให้คนอื่นก่อน"
    _put(p, False, who)
    return f"ถอด {A.name_of(p)} ออกจากกลุ่มแล้ว กลับไปใช้แบบขอใบเสนอราคาจากทีม"


def tick(key: str) -> None:
    """งานเบื้องหลังบันทึกว่าวิ่งแล้ว (เขียนไม่ถี่กว่า 5 นาที)"""
    now = dt.datetime.now()
    try:
        last = dt.datetime.fromisoformat(db.get_setting(key) or "")
        if now - last < dt.timedelta(minutes=5):
            return
    except ValueError:
        pass
    db.set_setting(key, now.isoformat(timespec="seconds"))


def _tick_age(key: str) -> tuple[bool, str]:
    try:
        last = dt.datetime.fromisoformat(db.get_setting(key) or "")
    except ValueError:
        return False, "ยังไม่เคยวิ่งในระบบนี้"
    return dt.datetime.now() - last <= dt.timedelta(minutes=TICKS[key]), f"วิ่งล่าสุด {last.strftime('%Y-%m-%d %H:%M')}"


DAILY_HOURS = range(9, 20)                                           # เตือนรายวันเฉพาะกลางวัน ไม่ปลุกตัวแทนกลางคืน
_STARTED = False


def _claim_day(day: str) -> bool:
    """หลายโปรเซสแย่งกันได้ มีตัวเดียวที่ได้รอบของวันนี้"""
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO settings(key,val) VALUES(?,?) ON CONFLICT DO NOTHING"), ("agent_daily_claim", ""))
        return (c.execute(db.q("UPDATE settings SET val=? WHERE key=? AND val<>?"), (day, "agent_daily_claim", day)).rowcount or 0) == 1


def _acct_once(now: dt.datetime):
    """ใบแจ้งหนี้งวดถัดไปของลูกค้าแบ่ง 2/4 งวด (PromptPay) — เครื่องที่ไม่มี cron --acct ก็ยังออกให้ · cron วิ่งไปแล้ววันนี้ = ข้าม
    ออกซ้ำไม่ได้อยู่แล้ว (due_invoices เช็กใบที่มี)"""
    from . import accounting
    try:
        last = json.loads(db.get_setting("acct_last") or "{}").get("at", "")
    except ValueError:
        last = ""
    if last[:10] == now.date().isoformat():
        return "วันนี้วิ่งแล้ว"
    return accounting.run(now)


def run_jobs(now: dt.datetime | None = None) -> dict:
    """ตัวเตือนของตัวแทนขาย เรียกได้ทุกนาที: เตือนนัดทุกรอบ · สรุปเช้า (ติดตาม ใบส่งต่อ นัดวันนี้) วันละครั้ง"""
    from . import agent_line, agent_meet, agents as A
    from . import meet
    try:
        meet.run_reminders()                                         # นัดของทีม (flag line_meet) ไม่ขึ้นกับว่าเปิดระบบตัวแทนไหม
    except Exception as e:
        print(f"meet · เตือนนัดของทีมล้ม: {type(e).__name__}")
    try:
        from . import deal_line
        deal_line.run(now)                                           # ทวงใบเสนอราคาและขั้นเริ่มงาน (flag line_deal)
    except Exception as e:
        print(f"deal-line · ตัวเตือนล้ม: {type(e).__name__}")
    try:
        from . import renew_line
        renew_line.run(now)                                          # รอบบิล ต่ออายุ สรุปสัปดาห์ หมดสัญญา (flag line_renew)
    except Exception as e:
        print(f"renew-line · ตัวเตือนล้ม: {type(e).__name__}")
    try:
        from . import team_line
        team_line.run(now)                                           # ลีดใหม่ ใบรออนุมัติ สรุปทีม (flag line_agent)
    except Exception as e:
        print(f"team-line · ตัวเตือนล้ม: {type(e).__name__}")
    try:
        from . import line_menu
        line_menu.run(now)                                           # เมนูล่างในแชตตามสถานะ (flag line_menu)
    except Exception as e:
        print(f"line-menu · ตั้งเมนูล้ม: {type(e).__name__}")
    if not A.on():
        return {}
    tick("agent_jobs_last")
    now, res = now or dt.datetime.now(), {}
    jobs = [("meet", agent_meet.run_reminders)]
    day = now.date().isoformat()
    if now.hour in DAILY_HOURS and _claim_day(day):
        from . import agent_pool
        jobs.append(("pool_release", lambda: agent_pool.release_due(now)))     # รับลีดจากกองไปเกิน 7 วันยังไม่ติดต่อ → คืนกอง
        jobs.append(("daily", lambda: agent_line.daily(now)))
        from . import partners
        jobs.append(("commission_approve", lambda: partners.approve_due(now)))   # ค่าคอมพ้นช่วงรอ → ถึงกำหนดจ่าย (ไม่ต้องพึ่ง cron)
        jobs.append(("acct", lambda: _acct_once(now)))
    for k, fn in jobs:                                               # ตัวหนึ่งล้มไม่ทำให้อีกตัวหยุด
        try:
            res[k] = fn()
        except Exception as e:
            res[k] = None
            print(f"agent-reminders · {k} ล้ม: {type(e).__name__}")
    return res


def start_jobs() -> bool:
    """เธรดตัวเตือนในแอป — แยกจาก GEO_AUTORUN เพราะไม่เรียก AI และไม่มีค่าใช้จ่าย · ปิดได้ด้วย GEO_AGENT_REMINDERS=0"""
    global _STARTED
    if _STARTED or os.getenv("GEO_AGENT_REMINDERS", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    import threading
    import time

    def loop():
        while True:
            try:
                run_jobs()
            except Exception as e:
                print(f"agent-reminders · ล้ม: {type(e).__name__}")
            time.sleep(60)

    _STARTED = True
    threading.Thread(target=loop, daemon=True, name="agent-reminders").start()
    return True


CONTRACT_MARK = "ฉบับร่าง"


def require_contract() -> str:
    """เปิดบังคับยอมรับสัญญาโดยไม่แตะข้อความและเลขฉบับ"""
    from . import agents as A, line_oa
    if CONTRACT_MARK in A.contract(closing=True)["text"] and not line_oa.send_only():
        return "ยังบังคับไม่ได้ สัญญายังเป็นฉบับร่าง"
    db.set_setting("agent_contract_required", "1")
    return "บังคับยอมรับสัญญาแล้ว ตัวแทนที่ยังไม่ยอมรับต้องกดยอมรับในแดชบอร์ดก่อนขาย"


def readiness() -> list[dict]:
    """ตรวจจากค่าจริงในระบบ · ok พร้อม · skip ไม่ต้องทำบน sandbox · warn ใช้ได้แต่ควรแก้ · bad ต้องแก้ก่อนใช้กับลูกค้าจริง"""
    from . import accounting, agents as A, line_oa, mailer, stripe_pay
    sandbox = line_oa.send_only()
    out = []

    def add_(state: str, label: str, detail: str, href: str = "", act: str = "") -> None:
        out.append({"state": state, "label": label, "detail": detail, "href": href, "act": act})

    pp = (db.get_setting("promptpay_id") or os.getenv("PROMPTPAY_ID", "")).strip()
    card, sm = stripe_pay.catalog_ready(), stripe_pay.mode()
    if sm == "test":
        add_("bad", "บัตรเครดิตเป็นโหมดทดสอบ", "ลูกค้าจ่ายด้วยบัตรทดสอบได้โดยไม่มีเงินเข้าจริง และระบบจะนับว่าจ่ายแล้ว", "/admin/settings")
    elif not pp and not card:
        add_("bad", "ยังไม่มีช่องทางรับเงิน", "ตั้งพร้อมเพย์หรือ Stripe ก่อน ไม่งั้นลูกค้ากดยืนยันแล้วจ่ายไม่ได้", "/admin/settings")
    else:
        add_("ok", "ช่องทางรับเงิน", " · ".join(x for x in ("พร้อมเพย์" if pp else "", "บัตรผ่าน Stripe" if card else "") if x))
    cc = A.contract(closing=True)
    draft = cc["draft"] or CONTRACT_MARK in cc["text"]                  # กดบันทึกร่างเดิมเฉย ๆ ยังไม่นับว่าทนายตรวจแล้ว
    if draft:
        add_("warn", "สัญญาตัวแทนฉบับปิดการขายเองยังเป็นร่าง", "ให้ที่ปรึกษากฎหมายตรวจ แล้วลบคำว่า \"ฉบับร่าง\" ที่หัวสัญญาก่อนบันทึก", "#contract-closing")
    elif not cc["closing"]:
        add_("bad", "สัญญาตัวแทนยังไม่มีฉบับปิดการขายเอง", "ฉบับที่บันทึกไว้เป็นฉบับปกติ ตรวจข้อ 2 (ใบเสนอราคา) และข้อ 5 (ค่าคอมตามงวด) แล้วบันทึกฉบับปิดการขายเอง", "#contract-closing")
    else:
        add_("ok", "สัญญาตัวแทนฉบับปิดการขายเอง", f"ฉบับที่ {cc['version']}")
    if not cc["required"]:
        if draft and not sandbox:
            add_("warn", "ยังไม่บังคับยอมรับสัญญา", "เปิดได้หลังสัญญาเป็นฉบับจริง ไม่งั้นตัวแทนจะต้องยอมรับร่าง")
        else:
            n = sum(1 for a in A.list_agents() if A.live(a) and not A.contract_accepted(a["id"]))
            add_("warn", "ยังไม่บังคับยอมรับสัญญา", "ตัวแทนส่งใบเสนอราคาได้แม้ยังไม่กดยอมรับ"
                 + (f" · เปิดแล้วหน้าขายของ {n} คนที่ยังไม่ยอมรับจะปิดจนกว่าจะกดยอมรับ" if n else ""), act="require")
    else:
        add_("ok", "บังคับยอมรับสัญญา", "ตัวแทนต้องกดยอมรับก่อนขาย")
    s = accounting.seller()
    miss = [t for t, v in (("ชื่อบริษัท", db.get_setting("company_name")), ("ที่อยู่", s["address"]), ("เลขผู้เสียภาษี", accounting.valid_tax_id(s["tax_id"])), ("ผู้ลงนาม", s["signer"])) if not v]
    add_("warn" if miss else "ok", "ข้อมูลบริษัทบนใบเสนอราคา", ("ยังขาด " + " · ".join(miss)) if miss else s["name"], "/admin/settings#company" if miss else "")
    mail, line = bool(mailer.config()), bool(line_oa.config())
    if not mail and not line:
        add_("bad", "ระบบส่งข้อความไม่ได้", "ยังไม่ได้ตั้งอีเมลหรือ LINE OA ใบเสนอราคาและการเตือนนัดจะไม่ถึงใคร", "/admin/email")
    elif not mail and sandbox:
        add_("skip", "อีเมล", "sandbox ไม่ส่งอีเมลออกโดยตั้งใจ · LINE OA พร้อม · เว็บจริงต้องตั้งอีเมลก่อนเปิดใช้")
    else:
        add_("ok" if mail else "warn", "ส่งข้อความ", ("อีเมล" if mail else "ยังไม่ได้ตั้งอีเมล ลูกค้าที่ไม่มี LINE จะไม่ได้ใบเสนอราคา") + (" · LINE OA พร้อม" if line else ""), "" if mail else "/admin/email")
    if dt.datetime.now().astimezone().utcoffset() != dt.timedelta(hours=7):
        add_("warn", "นาฬิกาเซิร์ฟเวอร์ไม่ใช่เวลาไทย", f"ตอนนี้เซิร์ฟเวอร์บอก {dt.datetime.now():%H:%M} น. สรุปเช้าจะส่งผิดเวลา ให้ผู้ดูแลตั้ง TZ=Asia/Bangkok")
    for key, label, why in (("agent_meet_last", "ตัวเตือนนัด 24 ชม. / 1 ชม.", "แอปเรียกเองทุกนาที ถ้ายังไม่วิ่งให้เช็กว่าไม่ได้ตั้ง GEO_AGENT_REMINDERS=0"),
                            ("agent_daily_last", "สรุปเช้า: ติดตาม 1-3-7-14 และใบส่งต่อ", "แอปเรียกเองวันละครั้งระหว่าง 9:00–20:00 น.")):
        good, when = _tick_age(key)
        if key == "agent_daily_last" and not good and _tick_age("agent_jobs_last")[0] and db.get_setting("agent_daily_claim") != dt.date.today().isoformat():
            good, when = True, "ตัวตั้งเวลาทำงานแล้ว รอบแรกจะวิ่งช่วง 9:00–20:00 น."
        add_("ok" if good else "bad", label, when if good else f"{when} — {why}")
    left = [l for l in A.lessons(p=None, closing=True) if "clips" in l.keys() and l["clips"]]
    if left:
        add_("warn", "วิดีโอบทเรียนยังพูดแบบเดิม", f"{len(left)} ตอน มีกล่องบอกนาทีที่เปลี่ยนใต้วิดีโอแล้ว")
    return out


def agent_checks(p) -> list[dict]:
    """ความพร้อมรายคน: ok=False = ยังขาด"""
    from . import agents as A, agent_meet as AM, line_oa, mailer
    ex = A.exam_best(p["id"])
    cert = A.certified(p["id"])
    old = cert and "package" not in (ex.get("breakdown") or {})
    reach = (bool(A._get(p, "line_uid")) and bool(line_oa.config())) or (bool(p["email"]) and mailer.is_deliverable(p["email"]) and bool(mailer.config()))
    return [{"ok": bool(A.contract_accepted(p["id"], A.contract(closing=True)["version"])), "label": "สัญญา"},
            {"ok": A.gate_passed(p["id"]) or bool(A._get(p, "gate_waived")), "label": "ตอนที่ 7"},
            {"ok": cert and not old, "label": "ใบรับรอง" if not old else "ใบรับรอง (เกณฑ์เดิม)"},
            {"ok": AM.ready(p), "label": "ปฏิทินนัด"}, {"ok": reach, "label": "รับแจ้งเตือน"}]


def view() -> dict:
    from . import agents as A
    rows, m = [], mode()
    for a in A.list_agents():
        if a["status"] != "active" and not A._get(a, "closing_pilot"):
            continue
        on = bool(A._get(a, "closing_pilot"))
        rows.append({"id": a["id"], "name": A.name_of(a), "on": on, "paused": a["status"] != "active", "lead": bool(A._get(a, "is_team_lead")),
                     "team_n": sum(1 for x in A.members(a) if x["status"] == "active" and not A._get(x, "closing_pilot")) if A._get(a, "is_team_lead") else 0,
                     "checks": agent_checks(a), "busy": in_flight(a) if m != "off" else []})
    rows.sort(key=lambda r: (not r["on"], r["name"]))
    checks = readiness()
    return {"mode": m, "modes": MODES, "env": env_locked(), "by": db.get_setting("agent_closing_mode_by") or "", "rows": rows, "n_on": sum(r["on"] for r in rows),
            "checks": checks, "n_bad": sum(c["state"] == "bad" for c in checks), "n_warn": sum(c["state"] == "warn" for c in checks), "n_ok": sum(c["state"] == "ok" for c in checks)}
