"""นัดชุดเดียวใน LINE (แผน LINE OA รอบ 4, flag line_meet) — ลูกค้ากดนัดคุย → บอกเรื่องที่อยากคุย → เลือกเวลาว่าง → นัดสำเร็จทันที

- ปฏิทินไหน: ลีดมีตัวแทนที่ปิดการขายเองและตั้งปฏิทินแล้ว = ปฏิทินของตัวแทนคนนั้น (agent_meetings) · นอกนั้น = คิวทีม (appointments)
  มีนัดเดินอยู่แล้ว = เลื่อนในปฏิทินเดิม · ลูกค้า 1 รายมีนัดที่เดินอยู่ได้ครั้งละ 1 นัด
- ปุ่มในแชตขึ้นต้น mt: และพกรหัสลีด · ทุกปุ่มตรวจว่า LINE นี้เป็นเจ้าของลีด และเวลายังว่างจริงตอนกด (ไม่เชื่อค่าจากปุ่ม)
- ตอบปุ่มด้วย reply token (ไม่กินโควตา) · ยืนยันจากหน้าเว็บ เตือน ยกเลิก สรุปหลังคุย = push เข้า LINE ก่อน ส่งไม่ได้จึงใช้ช่องทางเดิม (อีเมล)
- flag ปิด = นัดของทีมรอยืนยันแบบเดิม (appointments.py + line_plan.py) และนัดของตัวแทนส่งเป็นข้อความแบบเดิม"""
from __future__ import annotations

import datetime as dt
import re

from . import appointments as AP, db

FLAG = "line_meet"
TOPICS = {"g": "ให้เว็บติด Google", "a": "ให้ AI แนะนำธุรกิจ", "c": "ทำคอนเทนต์", "u": "ยังไม่แน่ใจ"}
PREP = {"g": "ลองนึกคำที่ลูกค้าใช้ค้นหาคุณไว้ 2-3 คำ", "a": "ลองนึกคำถามที่ลูกค้าน่าจะถาม AI ไว้ 1-2 ข้อ", "c": "เตรียมหัวข้อที่ลูกค้าถามบ่อยไว้ 2-3 เรื่อง",
        "u": "ไม่ต้องเตรียมอะไร เราจะเปิดรายงานดูด้วยกัน"}
SHOW = 6                                                    # ช่องเวลาบนการ์ด
CONSENT = "เลือกเวลาในแชต LINE = ยินยอมให้ติดต่อเรื่องนัดนี้ รวมถึงส่งข้อความยืนยันและเตือนนัด"
ASK_WORDS = ("นัด", "นัดคุย", "ขอนัด", "ขอนัดคุย", "นัดเวลา", "เลือกเวลา", "เลือกเวลานัด")
WANT_PHONE = "mphone"                                       # step ของห้องแชต: รอเบอร์โทร (ต่อท้ายด้วยรหัสลีด)
RECAP_MAX = 600
_DATA = re.compile(r"mt:(pick|topic|slot|manage|cancel|come|none|call|ask):(\d{1,12})(?:\.([gacux]))?(?:\.(\d{12}))?")


def _g(r, k, d=None):
    try:
        v = r[k]
    except (KeyError, IndexError, TypeError):
        return d
    return d if v is None else v


def flag_on() -> bool:
    from . import flags
    return flags.enabled(FLAG)


def on() -> bool:
    from . import line_oa
    return flag_on() and line_oa.available()


# ---------------------------------------------------------------- ปฏิทินและนัดปัจจุบัน
def active(lead_id: int) -> tuple[str, object] | None:
    """นัดที่ยืนยันแล้วและยังไม่ปิดผลของลีดนี้: ("a", แถว agent_meetings) หรือ ("t", แถว appointments)"""
    from . import agent_meet as AM
    lead = db.get_lead(lead_id)
    if not lead:
        return None
    m = AM.active(lead_id)
    if m and m["status"] == "confirmed" and m["partner_id"] == lead["partner_id"]:
        return "a", m
    a = AP.active_for_lead(lead_id)
    return ("t", a) if a else None


def upcoming(lead_id: int) -> tuple[str, object] | None:
    cur = active(lead_id)
    return cur if cur and (AP.parse(cur[1]["slot_start"]) or AP.now()) > AP.now() else None


def host_agent(lead):
    """ตัวแทนที่รับนัดของลีดนี้เองได้ · None = คิวทีม"""
    from . import agent_meet as AM, agents as A
    p = db.get_partner(lead["partner_id"]) if lead and lead["partner_id"] else None
    return p if p is not None and A.is_agent(p) and p["status"] == "active" and A.closing_for(p) and AM.ready(p) else None


def calendar(lead) -> tuple[str, object] | None:
    """(ชนิดปฏิทิน, ตัวแทน) ที่ลีดนี้จองได้ตอนนี้ · None = ยังไม่มีใครเปิดเวลา"""
    cur = upcoming(lead["id"])
    if cur and cur[0] == "t":
        return ("t", None) if AP.configured() else None
    p = host_agent(lead)
    if p is not None:
        return "a", p
    if cur:                                                 # มีนัดกับตัวแทนอยู่ แต่ปฏิทินเขาปิด = ไม่จองซ้อนในคิวทีม (ยกเลิกหรือให้โทรหาได้)
        return None
    return ("t", None) if AP.configured() else None


def all_slots(lead) -> list[str]:
    from . import agent_meet as AM
    c = calendar(lead)
    if not c:
        return []
    if c[0] == "t":
        return AP.slots(limit=500, exclude_lead=lead["id"])
    m = AM.active(lead["id"])
    mine = m if m and m["partner_id"] == c[1]["id"] else None
    return [x for x in AM.slots(c[1], limit=500, exclude=mine["id"] if mine else None) if not mine or x != mine["slot_start"]]


def spread(slots: list[str], n: int = SHOW) -> list[str]:
    """เลือกช่องที่จะแสดง: วันละไม่เกิน 2 ก่อน ให้มีหลายวัน แล้วค่อยเติม"""
    out, per = [], {}
    for s in slots:
        if per.get(s[:10], 0) < 2 and len(out) < n:
            out.append(s)
            per[s[:10]] = per.get(s[:10], 0) + 1
    return sorted(out + [s for s in slots if s not in out][:n - len(out)])


def ready_for(lead) -> bool:
    """ลีดนี้กดนัดคุยได้จริงไหม (ใช้ตัดสินว่าจะโชว์ปุ่ม)"""
    try:
        return bool(on() and lead and not lead["unsub_at"] and lead["status"] != "unsubscribed" and all_slots(lead))
    except Exception:
        return False


def info(kind: str, m) -> dict:
    """ข้อมูลนัดแบบเดียวกันไม่ว่ามาจากปฏิทินไหน"""
    from . import agent_meet as AM, agents as A
    lead = db.get_lead(m["lead_id"])
    if kind == "a":
        p = db.get_partner(m["partner_id"])
        host, photo, url, place = A.name_of(p), _g(p, "photo", ""), AM.meet_url(m, p), AM.cfg(p)["place"]
    else:
        cfg = AP.config()
        s = db.get_tenant(lead["owner_staff_id"]) if lead and lead["owner_staff_id"] else None
        host = f"{s['name']} ทีมเจอ.AI" if s is not None and s["name"] else "ทีมเจอ.AI"
        photo, place = "", cfg["place"]
        url = (_g(m, "url", "") or cfg["url"]) if m["format"] == "video" else ""
    fmt = m["format"]
    where = (("" if url else f"{host} จะส่งลิงก์ประชุมให้ก่อนถึงเวลา") if fmt == "video" else (place or f"{host} จะแจ้งสถานที่ให้ก่อนถึงเวลา") if fmt == "onsite"
             else "โทรหาตามเบอร์ที่ให้ไว้")
    return {"kind": kind, "id": m["id"], "lead_id": m["lead_id"], "domain": lead["domain"] if lead else "", "start": AP.parse(m["slot_start"] or ""), "iso": m["slot_start"],
            "when": AP.label(m["slot_start"]), "minutes": m["duration_min"], "format": fmt, "fmt": AP.FORMAT_LABEL.get(fmt, fmt), "host": host, "photo": photo, "url": url,
            "where": where, "place": place, "token": _g(m, "token", ""), "topic": _g(m, "topic", ""), "attend": bool(_g(m, "attend_at"))}


def page_url(x: dict) -> str:
    from . import partners
    return f"{partners._base()}/meet/{x['token']}"


# ---------------------------------------------------------------- การ์ด
def _with(host: str) -> str:
    return "กับ" + ("" if host.startswith("ทีม") else " ") + host


def _pb(label: str, data: str, main: bool = False, tone: str = "orange") -> dict:
    from . import line_cards as L
    return L._btn(label, L._pb(label, data), main, L.TONES[tone][0])


def _ticket(x: dict, title: str, *, tag: str = "นัดหมาย", note: str = "", buttons: list[dict]) -> dict:
    from . import line_cards as L
    rows = [("คุยกับ", x["host"]), ("รูปแบบ", x["fmt"])] + ([("เรื่อง", TOPICS[x["topic"]])] if x["topic"] in TOPICS else []) + ([("สถานที่", x["place"])] if x["format"] == "onsite" and x["place"] else [])
    return L.ticket(tag, title, x["start"], minutes=x["minutes"], rows=rows, note=note, buttons=buttons)


def topic_message(lead) -> dict:
    return {"type": "text", "text": "อยากให้ช่วยเรื่องไหนมากที่สุด เลือก 1 ข้อ แล้วเลือกเวลาต่อได้เลยครับ",
            "quickReply": {"items": [{"type": "action", "action": {"type": "postback", "label": v[:20], "data": f"mt:topic:{lead['id']}.{k}", "displayText": v}} for k, v in TOPICS.items()]}}


def slots_card(lead, topic: str = "x", intro: str = "") -> dict:
    """เวลาว่าง 6 ช่องเป็นปุ่ม · ไม่มีเวลาว่าง = ให้โทรหรือให้ทีมทักหาเวลา"""
    from . import line_cards as L, agent_meet as AM, agents as A
    lid, cal, open_ = lead["id"], calendar(lead), all_slots(lead)
    call = _pb("ขอให้โทรหาแทน", f"mt:call:{lid}")
    if not cal or not open_:
        return L.event("นัดหมาย", "ช่วงนี้ยังไม่มีเวลาว่าง", tone="blue", body=(intro + " " if intro else "") + "ฝากเบอร์ให้โทรหา หรือให้เราทักหาเวลาที่สะดวกในแชตนี้ก็ได้ครับ",
                       buttons=[call, _pb("ให้ทักหาเวลา", f"mt:none:{lid}")])
    cfg = AP.config() if cal[0] == "t" else AM.cfg(cal[1])
    who = "ทีมเจอ.AI" if cal[0] == "t" else A.name_of(cal[1])
    pick, fg, bg = spread(open_), *L.TONES["blue"]

    def slot(iso: str) -> dict:
        t = AP.parse(iso)
        return L._box("vertical", [L._t(L.day(t), "xs", L.TEXT, align="center", wrap=False), L._t(f"{t:%H:%M}", "lg", fg, True, align="center", wrap=False)], backgroundColor=bg, cornerRadius="12px",
                      paddingTop="10px", paddingBottom="10px", flex=1,
                      action={"type": "postback", "label": AP.label(iso)[:20], "data": f"mt:slot:{lid}.{topic}.{AP.slot_code(iso)}", "displayText": f"{AP.label(iso)} น."})
    grid = [L._box("horizontal", [slot(x) for x in pick[i:i + 2]] + ([{"type": "filler"}] if len(pick[i:i + 2]) == 1 else []), spacing="sm") for i in range(0, len(pick), 2)]
    moving = upcoming(lid)
    body = ([L._t(intro, "sm", L.TEXT, True)] if intro else []) + [L._t(f"{cfg['duration_min']} นาที · {AP.FORMAT_LABEL.get(cfg['format'], '')} · ไม่มีค่าใช้จ่าย · เวลาไทย", "sm", L.TEXT), *grid,
                                                                  L._t("กดเวลาแล้วจองให้ทันที" + (" นัดเดิมจะถูกย้าย" if moving else "") + " เราจะยืนยันและเตือนนัดในแชตนี้", "xs", L.SOFT)]
    return L._bubble(L.alt("นัดหมาย", "เลือกเวลาคุย" + _with(who)), L.header("นัดหมาย", ("เลือกเวลาใหม่" if moving else "เลือกเวลาคุย") + _with(who), "blue"), body,
                     [call, _pb("ไม่สะดวกช่วงนี้", f"mt:none:{lid}")])


def _ref(x: dict) -> str:
    return f"{x['lead_id']}.{AP.slot_code(x['iso'])}"


def booked_card(x: dict, moved: bool = False, ask_phone: bool = False) -> dict:
    from . import line_cards as L
    note = "พิมพ์เบอร์โทรที่สะดวกในแชตนี้ได้เลย เราจะโทรหาตามเวลานัด" if ask_phone else f"เราจะดูรายงาน {x['domain']} ด้วยกัน" + (f" · {x['where']}" if x["where"] and x["format"] != "onsite" else "")
    return _ticket(x, "เลื่อนนัดแล้ว" if moved else "นัดเรียบร้อยแล้ว", note=note,
                   buttons=([L.btn_url("เพิ่มลงปฏิทิน", L.open_url(page_url(x) + "/invite.ics"), True, "blue")] if x["token"] else []) + [_pb("เลื่อน/ยกเลิก", f"mt:manage:{_ref(x)}")])


def reminder_card(x: dict, hour: bool, today: bool = False) -> dict:
    from . import line_cards as L
    if hour:
        main = [L.btn_url("เข้าห้องประชุม", L.open_url(x["url"]), True, "blue")] if x["url"] else []
        return _ticket(x, "อีก 1 ชั่วโมงเจอกันครับ", tag="เตือนนัด", note=x["where"] if x["format"] != "onsite" else "", buttons=main + [_pb("เลื่อน/ยกเลิก", f"mt:manage:{_ref(x)}")])
    word = "วันนี้" if today else "พรุ่งนี้"
    return _ticket(x, f"{word}คุย" + _with(x["host"]), tag="เตือนนัด", note=PREP.get(x["topic"], PREP["u"]),
                   buttons=([] if x["attend"] else [_pb("ยืนยันว่ามา", f"mt:come:{_ref(x)}", True, "blue")]) + [_pb("เลื่อนนัด", f"mt:manage:{_ref(x)}")])


def cancelled_card(x: dict, reason: str = "") -> dict:
    from . import line_cards as L
    return L.event("นัดหมาย", "ขออภัย นัดนี้ถูกยกเลิก", tone="red", big=f"{x['start']:%H:%M} น.", big_sub=L.day(x["start"]), body=(f"{reason[:200]} " if reason else "") + f"ถ้ายังอยากคุยเรื่อง {x['domain']} เลือกเวลาใหม่ได้เลยครับ",
                   buttons=[_pb("เลือกเวลาใหม่", f"mt:pick:{x['lead_id']}", True, "red")])


def missed_card(x: dict) -> dict:
    from . import line_cards as L
    return L.event("นัดหมาย", "ไม่ได้เจอกันตามนัด", tone="blue", body="ไม่เป็นไรครับ เลือกเวลาใหม่ที่สะดวกได้เลย", buttons=[_pb("เลือกเวลาใหม่", f"mt:pick:{x['lead_id']}", True, "blue")])


def recap_card(x: dict, text: str, quote=None) -> dict:
    from . import line_cards as L, partners
    pts = [p.strip(" -•\t") for p in text.splitlines() if p.strip(" -•\t")][:6]
    rows = [L._box("horizontal", [L._t("•", "sm", L.TONES["green"][0], True, flex=0), L._t(p, "sm", L.TEXT, flex=1)], spacing="sm") for p in pts]
    btns = ([L.btn_url("ดูใบเสนอราคา", L.open_url(f"{partners._base()}/q/{quote['token']}"), True, "green")] if quote is not None else []) + [_pb("ถามเพิ่ม", f"mt:ask:{x['lead_id']}", quote is None, "green")]
    return L._bubble(L.alt("สรุปหลังคุย", x["domain"]), L.header("สรุปหลังคุย", "ขอบคุณที่สละเวลาคุยกัน", "green"), [L._t(x["domain"], "md", L.TEXT, True), *rows], btns)


# ---------------------------------------------------------------- ส่งถึงลูกค้า
def uid_of(lead, m=None) -> str:
    """LINE ที่ใช้คุยเรื่องนัดนี้ ('' = ไม่มี ขอหยุด หรือบล็อกแล้ว)"""
    if not lead or lead["unsub_at"] or lead["status"] == "unsubscribed":
        return ""
    uid = _g(m, "line_user_id", "") or _g(lead, "line_user_id", "")
    s = db.get_line_session(uid) if uid else None
    return "" if not uid or (s and s["step"] == "stopped") or db.line_blocked(uid) else uid


def tell(lead, m, card) -> bool:
    """push การ์ดถึงลูกค้า · card = ฟังก์ชันสร้างการ์ด · ส่งไม่ได้ = False ให้ผู้เรียกใช้ช่องทางอื่น"""
    from . import line_oa
    if not on():
        return False
    uid = uid_of(lead, m)
    try:
        return bool(uid and line_oa.push_messages(uid, [card()]))
    except Exception as e:
        print(f"meet · ส่งการ์ดนัดไม่สำเร็จ: {type(e).__name__}")
        return False


def _tell_or_mail(lead, m, card, subject: str, body: str) -> str:
    if tell(lead, m, card):
        return "ส่งทาง LINE แล้ว"
    if not lead or lead["unsub_at"] or lead["status"] == "unsubscribed":
        return ""
    from . import pipeline
    try:
        return pipeline._send_text(lead, subject, body) or ""
    except Exception:
        return ""


# ---------------------------------------------------------------- จอง
def _tell_owner_agent(lead, x: dict, title: str) -> None:
    """นัดเข้าคิวทีม แต่ลีดเป็นของตัวแทน (แบบแนะนำ หรือยังไม่ตั้งปฏิทิน) → บอกเจ้าของลีดด้วย"""
    from . import agents as A
    p = db.get_partner(lead["partner_id"]) if lead["partner_id"] else None
    if p is None or not A.is_agent(p) or p["status"] != "active":
        return
    try:
        A._notify_agent(p, f"📅 {lead['domain']} {title} {x['when']} น. กับทีมเจอ.AI", subject=f"เจอ.AI: ลูกค้าของคุณ{title}", anchor=f"lead{lead['id']}")
    except Exception as e:
        print(f"meet · แจ้งตัวแทนไม่สำเร็จ: {type(e).__name__}")


def book(lead, slot_iso: str, topic: str = "", uid: str = "") -> tuple[dict, bool]:
    """จองทันที → (ข้อมูลนัด, เป็นการเลื่อนไหม) · เวลาไม่ว่างแล้ว = AP.SlotTaken / AP.NotOffered"""
    from . import agent_meet as AM, pipeline
    lead = db.get_lead(lead["id"])
    cal = calendar(lead)
    if not cal or slot_iso not in all_slots(lead):
        raise AP.NotOffered(slot_iso)
    topic = topic if topic in TOPICS else ""
    if cal[0] == "a":
        m, moved = AM.book_line(cal[1], lead, slot_iso, topic, uid)
        x = info("a", m)
    else:
        res = AP.request(lead["id"], slot_iso, line_user_id=uid or None, instant=True, topic=topic)
        x, moved = info("t", AP.get(res["id"])), res["kind"] == "rescheduled"
        need = " · ยังไม่มีลิงก์ประชุม" if x["format"] == "video" and not x["url"] else ""
        pipeline.alert_admins(f"📅 {lead['domain']} {'เลื่อนนัดเป็น' if moved else 'นัดคุย'} {x['when']}" + (f" เรื่อง{TOPICS[x['topic']]}" if x["topic"] in TOPICS else "") + need, f"/admin/leads/{lead['id']}#appointment", "lead")
        _tell_owner_agent(lead, x, "เลื่อนนัดเป็น" if moved else "นัดคุย")
    if not moved:
        upd = {} if lead["consent"] else {"consent": 1}
        if lead["status"] in ("new", "contacted", "lost", "replied"):
            upd["status"] = "call"
        if upd:
            db.update_lead(lead["id"], **upd)
        pipeline._cancel_pending(lead["id"], {"outreach", "lead_review", "followup"}, "ลูกค้านัดคุยแล้ว ไม่ต้องทัก")
        try:
            from . import deep_audit
            deep_audit.start(lead["id"], ai=True, reason="replied")      # วัด AI ไว้ใช้คุยในนัด (แบบเดียวกับตอนลูกค้ากดสนใจ)
        except Exception:
            pass
    return x, moved


def cancel_by_customer(kind: str, m) -> bool:
    from . import agent_meet as AM, pipeline
    if kind == "a":
        return AM.cancel(m, "customer")
    if not AP.cancel(m["id"], "customer"):
        return False
    lead = db.get_lead(m["lead_id"])
    if lead:
        pipeline.alert_admins(f"📅 ลูกค้ายกเลิกนัด {AP.label(m['slot_start'])}: {lead['domain']}", f"/admin/leads/{lead['id']}#appointment", "lead")
        _tell_owner_agent(lead, info("t", m), "ยกเลิกนัด")
    return True


def _touch(kind: str, mid: int, **f) -> None:
    tb = "agent_meetings" if kind == "a" else "appointments"
    with db.get_conn() as c:
        c.execute(db.q(f"UPDATE {tb} SET {', '.join(k + '=?' for k in f)} WHERE id=?"), (*f.values(), mid))


# ---------------------------------------------------------------- แชต
def _own(uid: str, lead_id: int):
    """ลีดที่ LINE นี้เป็นเจ้าของจริง"""
    return db.get_lead(lead_id) if uid and lead_id in db.leads_of_line_user(uid) else None


def lead_of(uid: str):
    """ลีดที่จะคุยเรื่องนัด: ที่มีนัดอยู่ก่อน · ไม่มี = ลีดล่าสุดของ LINE นี้"""
    ids = db.leads_of_line_user(uid) if uid else []
    for i in reversed(ids):
        if upcoming(i):
            return db.get_lead(i)
    return db.get_lead_by_line_user(uid) or (db.get_lead(ids[-1]) if ids else None) if ids else None


def has_phone(lead) -> bool:
    return len(re.sub(r"\D", "", _g(lead, "contact", ""))) >= 9


def _reply(token, *msgs) -> None:
    from . import line_oa
    line_oa.reply_messages(token, list(msgs))


def _result(token, title: str, text: str = "", tone: str = "green") -> None:
    from . import line_oa
    line_oa.reply_result(token, title, text, tone)


def offer(lead, token, intro: str = "") -> str:
    """เริ่มนัด: ยังไม่เคยบอกเรื่อง = ถามก่อน 1 ข้อ · เลื่อนนัด = ไปเลือกเวลาเลย"""
    if lead["unsub_at"] or lead["status"] == "unsubscribed":
        _result(token, "ยังจองนัดไม่ได้", "คุณเคยขอให้เราหยุดติดต่อ ถ้าเปลี่ยนใจ พิมพ์บอกทีมในแชตนี้ได้เลย", "blue")
        return "meet_unsub"
    cur = upcoming(lead["id"])
    if cur or not all_slots(lead):
        _reply(token, slots_card(lead, _g(cur[1], "topic", "") or "x" if cur else "x", intro))
        return "meet_slots"
    _reply(token, topic_message(lead))
    return "meet_topic"


def ask_phone(lead, uid: str, token) -> str:
    if has_phone(lead):
        return _wants_call(lead, token)
    db.save_line_session(uid, step=f"{WANT_PHONE}{lead['id']}")
    _reply(token, {"type": "text", "text": "พิมพ์เบอร์โทรที่สะดวกได้เลยครับ เช่น 081 234 5678 เราจะโทรหาภายใน 1 วันทำการ"})
    return "meet_ask_phone"


def _wants_call(lead, token) -> str:
    from . import agents as A, pipeline
    db.add_lead_event(lead["id"], "wants_call", "ลูกค้าขอให้โทรหาแทนการนัด (LINE)", "customer")
    pipeline.alert_admins(f"📞 ลูกค้าขอให้โทรหา: {lead['domain']} (ขอผ่าน LINE)", f"/admin/leads/{lead['id']}", "lead")
    p = db.get_partner(lead["partner_id"]) if lead["partner_id"] else None
    if p is not None and A.is_agent(p) and p["status"] == "active":
        A._notify_agent(p, f"📞 {lead['domain']} ขอให้โทรหา โทรภายใน 1 วันทำการ", subject="เจอ.AI: ลูกค้าขอให้โทรหา", anchor=f"lead{lead['id']}")
    _result(token, "รับเรื่องแล้วครับ", "เราจะโทรหาภายใน 1 วันทำการ")
    return "meet_call"


def postback(uid: str, data: str, token: str | None) -> str:
    m = _DATA.fullmatch(data or "")
    lead = _own(uid, int(m.group(2))) if m and on() else None
    if not lead:
        return "postback_ignored"
    act, _, topic, code = m.groups()
    if act == "pick":
        return offer(lead, token)
    if act == "topic" and topic in TOPICS:
        if lead["unsub_at"] or lead["status"] == "unsubscribed":
            return offer(lead, token)
        _reply(token, slots_card(lead, topic))
        return "meet_slots"
    if act == "slot" and code:
        if lead["unsub_at"] or lead["status"] == "unsubscribed":
            return offer(lead, token)
        iso, cur = AP.from_code(code), upcoming(lead["id"])
        if cur and cur[1]["slot_start"] == iso and cur[1]["status"] == "confirmed":       # กดซ้ำ
            _reply(token, booked_card(info(*cur)))
            return "meet_same"
        try:
            x, moved = book(lead, iso or "", topic or "", uid)
        except AP.SlotTaken:
            _reply(token, slots_card(lead, topic or "x", "เวลานี้เพิ่งมีคนจองไป เลือกเวลาอื่นได้เลยครับ"))
            return "meet_taken"
        except AP.NotOffered:
            _reply(token, slots_card(lead, topic or "x", "เวลานี้ไม่ว่างแล้ว เลือกเวลาอื่นได้เลยครับ"))
            return "meet_not_offered"
        need = x["format"] == "phone" and not has_phone(lead)
        if need:
            db.save_line_session(uid, step=f"{WANT_PHONE}{lead['id']}")
        _reply(token, booked_card(x, moved, need))
        return "meet_moved" if moved else "meet_booked"
    if act in ("manage", "come", "cancel"):
        cur = upcoming(lead["id"])
        if not cur:
            _reply(token, _again(lead, "ตอนนี้ไม่มีนัดที่รออยู่ครับ"))
            return "meet_nothing"
        x = info(*cur)
        if code != AP.slot_code(x["iso"]):                                                # การ์ดใบเก่า: นัดถูกเลื่อนไปแล้ว
            _reply(token, booked_card(x))
            return "meet_stale"
        if act == "come":
            if not x["attend"]:
                _touch(x["kind"], x["id"], attend_at=db.now())
                db.add_lead_event(lead["id"], "meeting", f"ลูกค้ายืนยันว่าจะมาตามนัด {x['when']}", "customer")
            _result(token, "ขอบคุณครับ เจอกันตามนัด", f"{x['when']} น. กับ {x['host']}")
            return "meet_come"
        if act == "cancel":
            if not cancel_by_customer(*cur):
                _reply(token, _again(lead, "ตอนนี้ไม่มีนัดที่รออยู่ครับ"))
                return "meet_nothing"
            _reply(token, _again(lead, f"ยกเลิกนัด {x['when']} น. แล้วครับ ถ้าอยากนัดใหม่ กดด้านล่างได้เลย"))
            return "meet_cancelled"
        _reply(token, {"type": "text", "text": f"นัด {x['when']} น. กับ {x['host']} อยากเลื่อนหรือยกเลิกครับ", "quickReply": {"items": [
            {"type": "action", "action": {"type": "postback", "label": lb, "data": d, "displayText": lb}} for lb, d in (("เลือกเวลาใหม่", f"mt:pick:{lead['id']}"), ("ยกเลิกนัด", f"mt:cancel:{_ref(x)}"))]}})
        return "meet_manage"
    if act == "none":
        from . import agents as A, pipeline
        db.add_lead_event(lead["id"], "wants_call", "ลูกค้าไม่สะดวกช่วงเวลาที่เปิดไว้ (LINE) ขอให้ทักหาเวลา", "customer")
        p = host_agent(lead)
        if p is not None:
            A._notify_agent(p, f"📅 {lead['domain']} ไม่สะดวกช่วงเวลาที่เปิดไว้ ทักหาเวลาที่สะดวกด้วย", subject="เจอ.AI: ลูกค้าขอเวลาอื่น", anchor=f"lead{lead['id']}")
        else:
            pipeline.alert_admins(f"📅 ลูกค้าไม่สะดวกเวลาที่เปิดไว้ ขอให้ทักหาเวลา: {lead['domain']}", f"/admin/leads/{lead['id']}", "lead")
        _result(token, "รับเรื่องแล้วครับ", "เราจะทักกลับเพื่อหาเวลาที่สะดวก พิมพ์วันและเวลาที่ว่างทิ้งไว้ได้เลย")
        return "meet_none"
    if act == "call":
        return offer(lead, token) if lead["unsub_at"] or lead["status"] == "unsubscribed" else ask_phone(lead, uid, token)
    if act == "ask":
        _result(token, "ถามได้เลยครับ", "พิมพ์คำถามในแชตนี้ ทีมจะตอบกลับโดยเร็ว", "blue")
        return "meet_ask"
    return "postback_ignored"


def _again(lead, text: str) -> dict:
    return {"type": "text", "text": text, "quickReply": {"items": [{"type": "action", "action": {"type": "postback", "label": "เลือกเวลานัด", "data": f"mt:pick:{lead['id']}", "displayText": "เลือกเวลานัด"}}]}}


def text(uid: str, t: str, token: str | None) -> str | None:
    """ข้อความเรื่องนัด: นัด / เลื่อนนัด / ยกเลิกนัด / เบอร์ที่ขอไว้ · None = ไม่เกี่ยว"""
    if not uid or not on():
        return None
    t, s = (t or "").strip(), db.get_line_session(uid)
    step = (s["step"] or "") if s else ""
    if step == "stopped":
        return None
    if step.startswith(WANT_PHONE):
        got = _phone(uid, t, step[len(WANT_PHONE):], token)
        if got:
            return got
    move, stop = "เลื่อนนัด" in t, "ยกเลิกนัด" in t
    if len(t) > 80 or not (move or stop or t in ASK_WORDS):
        return None
    lead = lead_of(uid)
    if not lead:
        _result(token, "ส่งที่อยู่เว็บมาก่อนนะครับ", "พิมพ์ที่อยู่เว็บ เช่น example.co.th เราจะตรวจให้ฟรี แล้วนัดคุยผลตรวจกันได้เลย", "blue")
        return "meet_no_lead"
    if stop:
        cur = upcoming(lead["id"])
        if not cur:
            _reply(token, _again(lead, "ตอนนี้ไม่มีนัดที่รออยู่ครับ"))
            return "meet_nothing"
        return postback(uid, f"mt:manage:{_ref(info(*cur))}", token)                       # พิมพ์มา = ถามยืนยันอีกครั้งด้วยปุ่ม
    return offer(lead, token)


def _phone(uid: str, t: str, lid: str, token) -> str | None:
    lead = _own(uid, int(lid)) if lid.isdigit() else None
    digits = re.sub(r"\D", "", t)
    if lead and re.fullmatch(r"[\d\s()+.\-]{9,24}", t) and 9 <= len(digits) <= 12:
        old = _g(lead, "contact", "")
        if not old or old == "LINE" or old.startswith("LINE:"):
            db.update_lead(lead["id"], contact=f"โทรศัพท์: {t[:40]}")
        db.add_lead_event(lead["id"], "note", f"ลูกค้าให้เบอร์โทรใน LINE: {t[:40]}", "customer")
        db.save_line_session(uid, step="done")
        cur = upcoming(lead["id"])
        if cur and cur[1]["format"] == "phone":
            _result(token, "รับเบอร์แล้วครับ", f"เราจะโทรหาตามเวลานัด {AP.label(cur[1]['slot_start'])} น.")
            return "meet_phone_saved"
        return _wants_call(db.get_lead(lead["id"]), token)
    if lead and len(digits) >= 3 and re.fullmatch(r"[\d\s()+.\-]+", t):
        _reply(token, {"type": "text", "text": "เบอร์ดูไม่ครบ ลองพิมพ์ใหม่แบบ 081 234 5678 ครับ"})
        return "meet_phone_invalid"
    db.save_line_session(uid, step="done")                                                  # พิมพ์เรื่องอื่น = เลิกรอเบอร์
    return None


# ---------------------------------------------------------------- หลังคุย
def no_show(kind: str, m) -> bool:
    if upcoming(m["lead_id"]):                              # นัดใหม่ไปแล้ว ไม่ต้องชวนเลือกเวลาอีก
        return False
    return tell(db.get_lead(m["lead_id"]), m, lambda: missed_card(info(kind, m)))


def recap_state(kind: str, m) -> str:
    """ส่งสรุปหลังคุยของนัดนี้ได้ไหม: ready | sent | no_line | '' (ยังไม่ถึงเวลาหรือปิดระบบ)"""
    if not m or not on() or m["status"] not in ("confirmed", "held", "completed", "needs_review") or (AP.parse(m["slot_start"] or "") or AP.now()) > AP.now():
        return ""
    return "sent" if _g(m, "recap_at") else "ready" if uid_of(db.get_lead(m["lead_id"]), m) else "no_line"


def _shown_quote(lead_id: int):
    from . import report_view
    try:
        return report_view.shown_quote(lead_id)
    except Exception:
        return None


def send_recap(kind: str, m, text_: str, by: str) -> str:
    """สรุปหลังคุยถึงลูกค้า ส่งครั้งเดียวต่อนัด · คืนข้อความบอกผู้ส่ง ('' = ไม่ได้ขอส่ง)"""
    from . import sales_assets as SA
    text_ = re.sub(r"\r\n?", "\n", text_ or "").strip()[:RECAP_MAX]
    if not text_:
        return ""
    if not on():
        return "ยังไม่ได้ส่งสรุป: ระบบนัดผ่าน LINE ปิดอยู่"
    w = SA.bad_words(text_)
    if w:
        return f"ยังไม่ได้ส่งสรุป: มีคำที่สัญญาผลลัพธ์ ({w})"
    lead = db.get_lead(m["lead_id"]) if m else None
    if not m or m["status"] not in ("held", "completed"):
        return "ยังไม่ได้ส่งสรุป: ไม่มีนัดที่คุยแล้ว"
    if not uid_of(lead, m):
        return "ยังไม่ได้ส่งสรุป: ลูกค้ารายนี้ไม่ได้เป็นเพื่อนใน LINE"
    tb = "agent_meetings" if kind == "a" else "appointments"
    with db.get_conn() as c:
        if (c.execute(db.q(f"UPDATE {tb} SET recap=?, recap_at=? WHERE id=? AND recap_at IS NULL"), (text_, db.now(), m["id"])).rowcount or 0) != 1:
            return "ส่งสรุปของนัดนี้ไปแล้ว จึงไม่ส่งซ้ำ"
    if not tell(lead, m, lambda: recap_card(info(kind, m), text_, _shown_quote(lead["id"]))):
        _touch(kind, m["id"], recap_at=None)
        return "ส่งสรุปทาง LINE ไม่สำเร็จ ลองใหม่อีกครั้ง"
    db.add_lead_event(lead["id"], "line", "ส่งสรุปหลังคุยถึงลูกค้าทาง LINE", by)
    return "ส่งสรุปให้ลูกค้าทาง LINE แล้ว"


# ---------------------------------------------------------------- เตือนนัดของทีม (นัดของตัวแทนอยู่ใน agent_meet.run_reminders)
def _claim(a, col: str) -> bool:
    with db.get_conn() as c:
        return (c.execute(db.q(f"UPDATE appointments SET {col}=? WHERE id=? AND {col} IS NULL AND status='confirmed' AND slot_start=?"), (db.now(), a["id"], a["slot_start"])).rowcount or 0) == 1


def run_reminders(at: dt.datetime | None = None) -> dict:
    """เรียกได้ทุกนาที: เตือนลูกค้าและทีมก่อน 24 ชม./1 ชม. · คุยเสร็จแล้วเตือนทีมบันทึกผล · จองใกล้กว่าช่วงเตือน = ข้ามช่วงนั้น"""
    from . import pipeline
    res = {"h24": 0, "h1": 0, "after": 0}
    if not on():
        return res
    at, H = at or AP.now(), dt.timedelta(hours=1)
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM appointments WHERE status='confirmed' AND token IS NOT NULL AND (reminded_24h IS NULL OR reminded_1h IS NULL OR nudged_at IS NULL)")).fetchall()
    for a in rows:
        s, made, lead = AP.parse(a["slot_start"]), AP.parse(a["confirmed_at"]), db.get_lead(a["lead_id"])
        if not s or not lead:
            continue
        link = f"/admin/leads/{lead['id']}#appointment"
        if at >= s + dt.timedelta(minutes=a["duration_min"]):
            if not a["nudged_at"] and at < s + 72 * H and _claim(a, "nudged_at"):
                pipeline.alert_admins(f"⏰ คุยกับ {lead['domain']} เสร็จแล้วใช่ไหม บันทึกผลและส่งสรุปให้ลูกค้าภายใน 2 ชม.", link, "lead")
                res["after"] += 1
            continue
        for col, key, ahead, stop in (("reminded_24h", "h24", 24 * H, H), ("reminded_1h", "h1", H, 0 * H)):
            if a[col] or not (s - ahead <= at < s - stop) or (made and made > s - ahead) or not _claim(a, col):
                continue
            x, today = info("t", a), s.date() == at.date()
            word = "อีก 1 ชั่วโมง" if key == "h1" else "วันนี้" if today else "พรุ่งนี้"
            need = " · ยังไม่มีลิงก์ประชุม ใส่ก่อนถึงเวลา" if x["format"] == "video" and not x["url"] else ""
            pipeline.alert_admins(f"📅 เตือนนัด{word}: {lead['domain']} {x['when']}" + (" · ลูกค้ายืนยันว่ามา" if x["attend"] else "") + need, link, "lead")
            _tell_or_mail(lead, a, lambda: reminder_card(x, key == "h1", today), "เตือนนัดคุยกับเจอ.AI", f"เตือนนัด{word} {x['when']} น. กับ {x['host']} เลื่อนหรือยกเลิกได้ที่ {page_url(x)}")
            res[key] += 1
    return res


# ---------------------------------------------------------------- หน้าเว็บของนัดทีม (/meet/<token>) ใช้หน้าเดียวกับนัดของตัวแทน
def team_state(a) -> str:
    lead = db.get_lead(a["lead_id"])
    if not lead or lead["unsub_at"] or a["status"] != "confirmed":
        return "closed"
    return "past" if (AP.parse(a["slot_start"]) or AP.now()) <= AP.now() else ""


def team_move(a, slot: str) -> str:
    """ลูกค้าเลื่อนจากหน้าเว็บ · คืนข้อความผิดพลาด ('' = สำเร็จ)"""
    lead = db.get_lead(a["lead_id"])
    if slot == a["slot_start"]:
        return ""
    try:
        x, _ = book(lead, slot, _g(a, "topic", ""), _g(a, "line_user_id", ""))
    except AP.SlotTaken:
        return "มีคนจองเวลานี้ไปก่อนพอดี เลือกเวลาอื่น"
    except AP.NotOffered:
        return "เวลานี้ไม่ว่างแล้ว เลือกเวลาอื่น" if slot else "เลือกเวลาก่อน"
    tell(lead, a, lambda: booked_card(x, True))
    return ""


def set_team_url(appt_id: int, url: str) -> str:
    from . import agent_meet as AM
    u, err = AM.clean_url(url)
    if err:
        return err
    _touch("t", appt_id, url=u or None)
    return "บันทึกลิงก์ประชุมของนัดนี้แล้ว" if u else "ลบลิงก์เฉพาะนัดนี้แล้ว ใช้ลิงก์ประจำของทีม"


def agent_list(limit: int = 100) -> list[dict]:
    """นัดของตัวแทนที่ยังเดินอยู่ ให้หลังบ้านเห็นรวมกับนัดของทีม (ดูอย่างเดียว)"""
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT m.* FROM agent_meetings m JOIN leads l ON l.id=m.lead_id AND l.partner_id=m.partner_id WHERE m.status='confirmed' ORDER BY m.slot_start LIMIT ?"), (limit,)).fetchall()
    return [info("a", m) for m in rows]


def samples() -> list[tuple]:
    """การ์ดนัดสำหรับหน้าแกลเลอรี (ข้อมูลสมมติ ปุ่มใช้รหัสลีด 0 จึงไม่แตะข้อมูลจริง)"""
    t = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(14, 0), tzinfo=AP.TZ)
    x = {"kind": "t", "id": 0, "lead_id": 0, "domain": "clinic-example.com", "start": t, "iso": AP._iso(t), "when": AP.label(AP._iso(t)), "minutes": 30, "format": "video", "fmt": "วิดีโอคอล",
         "host": "ทีมเจอ.AI", "photo": "", "url": "https://meet.example.com/demo", "where": "", "place": "", "token": "ตัวอย่าง", "topic": "a", "attend": False}
    x["token"] = "sample"
    return [("meet_booked", "T3", "ยืนยันนัด", "ลูกค้าเลือกเวลาแล้ว", booked_card(x)), ("meet_24h", "T3", "เตือนนัด 24 ชม.", "ก่อนถึงนัด 1 วัน", reminder_card(x, False)),
            ("meet_1h", "T3", "เตือนนัด 1 ชม.", "ก่อนถึงนัด 1 ชั่วโมง", reminder_card(x, True)), ("meet_cancel", "T1", "ทีมยกเลิกนัด", "ผู้คุยยกเลิก", cancelled_card(x, "ทีมติดงานด่วน")),
            ("meet_missed", "T1", "ลูกค้าไม่มาตามนัด", "ผู้คุยกดลูกค้าไม่มา", missed_card(x)),
            ("meet_recap", "T6", "สรุปหลังคุย", "ผู้คุยบันทึกหลังคุย", recap_card(x, "เว็บเปิดให้บอท AI อ่านได้แล้ว\nควรเพิ่มหน้าคำถามที่พบบ่อย\nทีมส่งแผนให้ภายในวันศุกร์"))]
