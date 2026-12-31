"""แจ้งเตือนตัวแทนขายทาง LINE: สรุปเช้าวันละข้อความ + การ์ดเรื่องด่วน + ปุ่มในแชต

สรุปเช้า (daily): รวมรอบติดตาม · ถึงวันกลับไปคุย · นัดวันนี้ · ใบส่งต่อที่ยังไม่กรอก เป็นการ์ดเดียวต่อคน · ไม่มีเรื่องใหม่ = ไม่ส่ง
ปุ่ม: "ดูข้อความร่าง" และ "ติดตามแล้ว" ทำในแชตได้ (ตอบกลับไม่นับโควตา LINE) · งานที่ต้องกรอกเปิดแดชบอร์ดในเบราว์เซอร์นอก LINE
ความปลอดภัย: ปุ่มใช้ได้เฉพาะ LINE ที่ผูกกับเจ้าของดีลนั้น · ไม่ใส่เบอร์/อีเมลลูกค้าในการ์ด · ส่ง LINE ไม่ได้ = ส่งอีเมลแทน (ไม่ส่งซ้ำสองทาง)
"""
from __future__ import annotations
import datetime as dt
import re

from . import appointments as AP, db
# ชิ้นส่วนและแม่แบบการ์ดอยู่ที่ line_cards (ชุดกลางของทั้งระบบ) · ชื่อเดิมยังใช้ผ่านโมดูลนี้ได้ (L._t, L._btn ...)
from .line_cards import (CREAM, FAINT, INK, LINE_, ORANGE, SOFT, TEXT, TONES, WHITE, _box, _brand, _btn, _flex, _pb, _pill, _steps, _t, _uri,  # noqa: F401
                         base_card as card, result as _note, stat_row)

KINDS = {"follow": ("ติดตาม", "orange"), "meet": ("นัดคุย", "blue"), "handoff": ("ใบส่งต่อ", "green"), "nurture": ("กลับไปคุย", "plum"),
         "pool": ("ใกล้คืนกอง", "red"), "cust": ("ลูกค้าของคุณ", "green")}
MAX_ITEMS = 5


# ---------------------------------------------------------------- การ์ดเรื่องด่วน
def link(p, label: str, path: str = "", main: bool = False, tone: str = "orange") -> dict:
    return _btn(label, _uri(label, page(p, path)), main, TONES[tone][0])


def page(p, path: str = "") -> str:
    """ลิงก์แดชบอร์ดที่เปิดนอก LINE (ตัวแทนล็อกอินไว้ในเบราว์เซอร์ของตัวเอง) · path = "#leads" หรือ "/lead/5/prep" """
    from . import agents as A
    path, _, frag = path.partition("#")
    path = path or A.dash_sub(frag)                       # ส่วนในแดชบอร์ดย้ายไปอยู่หน้าของมันเอง (เมนู CRM ใหม่)
    return f"{A.dash_url(p)}{path}?openExternalBrowser=1" + (f"#{frag}" if frag else "")


ANCHORS = {"chats": "เปิดแชต", "follow": "ดูรอบติดตาม", "help": "ดูคำตอบ", "approvals": "ตรวจและอนุมัติ"}


def simple_card(p, text: str, subject: str, anchor: str) -> dict:
    label = ANCHORS.get(anchor) or ("เปิดดีล" if anchor.startswith("lead") else "เปิดแดชบอร์ด")
    return card(text, title=subject.removeprefix("เจอ.AI: "), tone="plum", body=re.sub(r"^[^\w]+", "", text), buttons=[link(p, label, "#" + anchor, True)])


# ---------------------------------------------------------------- ส่ง
def deliver(p, text: str, messages: list[dict], subject: str, mail_text: str) -> str:
    """LINE ก่อน · การ์ดไม่ผ่านลองข้อความล้วน · ยังไม่ได้ (บล็อก OA / โควตาหมด / ไม่ได้ผูก) = อีเมล · คืนช่องทางที่ส่งได้"""
    from . import agents as A, line_oa, mailer
    try:
        uid = A._get(p, "line_uid")
        if uid and (line_oa.push_messages(uid, messages) or line_oa.push(uid, [text])):
            return "line"
    except Exception:
        pass
    try:
        if p["email"] and mailer.is_deliverable(p["email"]) and mailer.config():
            mailer.send_plain(p["email"], subject, mail_text)
            return "email"
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------- สรุปเช้า
def items(p, now: dt.datetime) -> list[dict]:
    """งานที่ต้องทำวันนี้ของตัวแทน เรียงตามความเร่ง: นัดวันนี้ → ใบส่งต่อ → ลีดใกล้คืนกอง → ลูกค้าค้างชำระ → ติดตาม → ลูกค้าที่ต้องดูแล → กลับไปคุย
    ลีดใกล้คืนกองและลูกค้า มาจาก team_line.extras (flag line_agent) · ตัวแทนแบบแนะนำลูกค้าได้สองแถวนี้เท่านั้น"""
    from . import agent_deals as AD, agent_handoff as AH, agent_meet as AM, agents as A, team_line
    pool, urgent, care = team_line.extras(p, now)
    if not A.closing_for(p):
        return pool + urgent + care
    out, today = [], now.date()
    at = now.replace(tzinfo=AP.TZ) if now.tzinfo is None else now
    leads = {l["id"]: l for l in AD._leads_of(p["id"])}
    with db.get_conn() as c:
        ms = c.execute(db.q("SELECT * FROM agent_meetings WHERE partner_id=? AND status='confirmed' ORDER BY slot_start"), (p["id"],)).fetchall()
    for m in ms:
        s = AP.parse(m["slot_start"])
        if s and s.date() == today and s > at and m["lead_id"] in leads:
            need = m["format"] == "video" and not AM.meet_url(m, p)
            out.append({"kind": "meet", "lead": m["lead_id"], "name": leads[m["lead_id"]]["domain"], "time": f"{s:%H:%M}",
                        "sub": f"{AM.FORMATS.get(m['format'], '')} {m['duration_min']} นาที" + (" · ยังไม่มีลิงก์ประชุม" if need else ""), "need": need})
    for l in leads.values():
        q = AH.quote_of(l["id"])
        d = AH.data(q) if q else {}
        if d.get("asked_at") and not d.get("at") and now.replace(tzinfo=None) >= dt.datetime.fromisoformat(d["asked_at"][:19]) + dt.timedelta(hours=AH.DUE_HOURS):
            out.append({"kind": "handoff", "lead": l["id"], "name": l["domain"], "sub": "ลูกค้าจ่ายแล้ว ทีมรอข้อมูลก่อนเริ่มงาน"})
    fol = []
    for l in leads.values():
        q = A.open_quote(l["id"])
        st = AD.follow_state(p, l, q, today)
        if st and isinstance(st["step"], int):
            fol.append({"kind": "follow", "lead": l["id"], "name": l["domain"], "step": st["step"], "qid": q["id"], "days": st["days"], "done": _done(AD, l, q["id"]),
                        "sub": "ลูกค้าเปิดดูข้อเสนอแล้ว" if st.get("viewed") else "ลูกค้ายังไม่เปิดดูข้อเสนอ"})
    out += pool + urgent + sorted(fol, key=lambda x: x["days"]) + care
    for l in leads.values():
        fa = A._get(l, "agent_follow_at")
        if A._get(l, "agent_status") == "nurture" and fa and fa <= today.isoformat() and not l["unsub_at"]:
            out.append({"kind": "nurture", "lead": l["id"], "name": l["domain"], "sub": f"ตั้งวันกลับไปคุยไว้ {_day(dt.date.fromisoformat(fa[:10]))}"})
    return out


def _done(AD, lead, qid: int) -> set[int]:
    """ลำดับรอบที่ตัวแทนกดว่าติดตามแล้ว"""
    d = AD._log(lead).get(str(qid), {}).get("done") or {}
    return {i for i, s in enumerate(AD.STEPS) if str(s) in d}


def _day(d: dt.date) -> str:
    return f"{AP.WEEKDAY_TH[d.weekday()]} {d.day} {AP.MONTH_TH[d.month - 1]}"


def _row(p, x: dict) -> dict:
    from . import agent_deals as AD
    name, tone = KINDS[x["kind"]]
    if x.get("issue") == "overdue":
        tone = "red"
    fg, bg = TONES[tone]
    lead = f"/lead/{x['lead']}"
    top = [_pill(f"{name} วันที่ {x['step']}" if x["kind"] == "follow" else name, tone)]
    if x.get("time"):
        top.append(_t(x["time"], "xl", fg, True, align="end", wrap=False))
    body = [_box("horizontal", top, alignItems="center"), _t(x["name"], "lg", TEXT, True, wrap=False, adjustMode="shrink-to-fit"), _t(x["sub"], "xs", SOFT)]
    if x["kind"] == "follow":
        body.append(_box("vertical", [_steps([str(s) for s in AD.STEPS], AD.STEPS.index(x["step"]), fg, x["done"])], margin="md"))
        ref = f"{x['lead']}:{x['qid']}:{x['step']}"
        btns = [_btn("ดูข้อความร่าง", _pb("ดูข้อความร่าง", f"ag:draft:{ref}"), True), _btn("ติดตามแล้ว", _pb("ติดตามแล้ว", f"ag:done:{ref}"))]
    elif x["kind"] == "meet":
        btns = ([link(p, "ใส่ลิงก์ประชุม", f"#lead{x['lead']}", True, tone)] if x.get("need") else []) + [link(p, "ใบเตรียมคุย", lead + "/prep", not x.get("need"), tone)]
    elif x["kind"] == "handoff":
        btns = [link(p, "กรอกใบส่งต่อ", lead + "/handoff", True, tone)]
    elif x["kind"] == "pool":
        btns = [link(p, "บันทึกการติดต่อ", f"#lead{x['lead']}", True, tone)]
    elif x["kind"] == "cust":
        btns = [link(p, "ดูแลลูกค้า", x["path"], True, tone)]
    else:
        btns = [link(p, "เปิดดีล", f"#lead{x['lead']}", True, tone)]
    body.append(_box("horizontal", btns, spacing="sm", margin="lg"))
    return _box("vertical", body, backgroundColor=WHITE, cornerRadius="16px", paddingAll="16px", spacing="xs", borderWidth="1px", borderColor=LINE_)


def digest(p, xs: list[dict], today: dt.date, sample: bool = False) -> dict:
    from . import agents as A
    n = len(xs)
    stats = [(KINDS[k][0], sum(x["kind"] == k for x in xs)) for k in ("meet", "follow", "pool", "cust", "handoff", "nurture")]
    head = _box("vertical", [_brand(_day(today)), _t(f"สวัสดี {A.name_of(p)}", "sm", FAINT, margin="xl", wrap=False), _t(f"วันนี้มี {n} เรื่องรอคุณ", "xxl", WHITE, True),
                             stat_row([(nm, c) for nm, c in stats if c])], backgroundColor=INK, paddingAll="20px", paddingTop="18px")
    body = [_row(p, x) for x in xs[:MAX_ITEMS]]
    if sample:
        body.insert(0, _t("ข้อความทดสอบ · ชื่อและเวลาเป็นตัวอย่างสมมติ", "xs", SOFT, align="center"))
    more = f"ดูอีก {n - MAX_ITEMS} เรื่องในแดชบอร์ด" if n > MAX_ITEMS else "เปิดแดชบอร์ด"
    foot = _box("vertical", [_t(more + "  ›", "sm", ORANGE, True, align="center")], action=_uri("เปิดแดชบอร์ด", page(p, "#leads")), paddingAll="16px", backgroundColor=CREAM)
    return _flex(("[ทดสอบ] " if sample else "") + f"วันนี้มี {n} เรื่อง: " + " · ".join(f"{nm} {c}" for nm, c in stats if c),
                 {"type": "bubble", "size": "giga", "header": head, "body": _box("vertical", body, spacing="md", paddingAll="14px", backgroundColor=CREAM), "footer": foot})


def digest_text(p, xs: list[dict]) -> str:
    from . import agents as A
    rows = [f"- {KINDS[x['kind']][0]}{' วันที่ ' + str(x['step']) if x['kind'] == 'follow' else ''}{' ' + x['time'] if x.get('time') else ''}: {x['name']} ({x['sub']})" for x in xs]
    return f"วันนี้มี {len(xs)} เรื่อง\n\n" + "\n".join(rows) + f"\n\nเปิดแดชบอร์ด: {A.dash_url(p)}#leads"


def daily(now: dt.datetime | None = None) -> dict:
    """รอบรายวัน (ตัวแทนแบบแนะนำลูกค้าได้ด้วยเมื่อเปิด line_agent): ทำเครื่องหมายเรื่องใหม่ (ครั้งเดียวต่อเรื่อง) แล้วส่งการ์ดเดียวต่อคน · คนที่ไม่มีเรื่องใหม่และไม่มีนัดวันนี้ไม่ได้รับ"""
    from . import agent_deals, agent_handoff, agents as A, partners, team_line
    now = now or dt.datetime.now()
    new: list[int] = []
    res = {"agents": 0, "line": 0, "email": 0, **agent_deals.run_reminders(now.date(), sink=new), "handoff": agent_handoff.run_reminders(now, sink=new)}
    for p in A.list_agents():
        if p["status"] != "active" or not (A.closing_for(p) or team_line.on()):
            continue
        try:
            xs = items(p, now)
            more = team_line.fresh(xs)
            if not xs or not (more or p["id"] in new or any(x["kind"] == "meet" for x in xs)):
                continue
            text = digest_text(p, xs)
            partners._record(p["id"], f"สรุปเช้า {len(xs)} เรื่อง")
            how = deliver(p, text, [digest(p, xs, now.date())], f"เจอ.AI: วันนี้มี {len(xs)} เรื่อง", text)
        except Exception as e:                                       # คนหนึ่งพลาดไม่ทำให้คนอื่นไม่ได้รับ
            print(f"agent-line · สรุปเช้าตัวแทน {p['id']} ล้ม: {type(e).__name__}")
            continue
        res["agents"] += 1
        if how:
            res[how] += 1
    return res


# ---------------------------------------------------------------- ปุ่มในแชต
def draft_messages(name: str, step: int, text: str, ref: str) -> list[dict]:
    """ข้อความล้วนก่อน (แตะค้างคัดลอกได้ทุกรุ่น) ตามด้วยการ์ดปุ่ม"""
    copy = {"type": "clipboard", "label": "คัดลอกข้อความ", "clipboardText": text[:1000]}
    return [{"type": "text", "text": text[:5000]},
            _flex("ข้อความร่าง คัดลอกแล้วส่งให้ลูกค้าเอง", {"type": "bubble", "size": "mega", "body": _box("vertical", [
                _box("horizontal", [_pill(f"ร่างวันที่ {step}", "orange")]), _t(name, "lg", TEXT, True), _t("แก้ให้เป็นคำพูดของคุณ แล้วส่งให้ลูกค้าเอง เสร็จแล้วกดติดตามแล้ว", "xs", SOFT),
                _box("horizontal", [_btn("คัดลอก", copy, True), _btn("ติดตามแล้ว", _pb("ติดตามแล้ว", f"ag:done:{ref}"))], spacing="sm", margin="lg")], spacing="sm", paddingAll="18px")})]


def postback(uid: str, data: str, token: str | None) -> str:
    from . import agent_deals as AD, agents as A, line_oa
    if data == "ag:demo":
        line_oa.reply_messages(token, [_note("ปุ่มใช้งานได้", "ข้อความจริงจะแสดงร่าง หรือบันทึกการติดตามให้ทันที")])
        return "agent_demo"
    m = re.fullmatch(r"ag:(draft|done):(\d{1,9}):(\d{1,9}):(1|3|7|14)", data or "")
    if not m or not uid:
        return "postback_ignored"
    act, lead_id, qid, step = m[1], int(m[2]), int(m[3]), int(m[4])
    lead = db.get_lead(lead_id)
    p = db.get_partner(lead["partner_id"]) if lead and lead["partner_id"] else None
    if not A.is_agent(p) or A._get(p, "line_uid") != uid or p["status"] != "active" or not A.closing_for(p):
        line_oa.reply_messages(token, [_note("เปิดรายการนี้ไม่ได้", "ดีลนี้ไม่ได้อยู่กับคุณแล้ว", "red")])
        return "agent_denied"
    q, ref = A.open_quote(lead_id), f"{lead_id}:{qid}:{step}"
    if not q or q["id"] != qid or lead["unsub_at"]:
        line_oa.reply_messages(token, [_note("ไม่ต้องติดตามแล้ว", f"ข้อเสนอของ {lead['domain']} ปิดหรือเปลี่ยนไปแล้ว")])
        return "agent_closed"
    done = str(step) in (AD._log(lead).get(str(qid), {}).get("done") or {})
    if act == "draft" and not done:
        from . import partners
        text = AD.message(step, p, q, AD.call_of(lead), f"{partners._base()}/q/{q['token']}")
        line_oa.reply_messages(token, draft_messages(lead["domain"], step, text, ref))
        return "agent_draft"
    if not done:
        AD.mark_followed(p, lead_id, qid, step, "กดจาก LINE")
    nxt = next((s for s in AD.STEPS if s > step), None)
    try:
        when = _day(dt.date.fromisoformat(q["sent_at"][:10]) + dt.timedelta(days=nxt)) if nxt else ""
    except (TypeError, ValueError):
        when = ""
    tail = f"รอบถัดไปวันที่ {nxt}" + (f" ({when})" if when else "") if nxt else "ครบทุกรอบแล้ว เปิดดีลเพื่อเลือกผล"
    line_oa.reply_messages(token, [_note("บันทึกไว้แล้ว" if done else "บันทึกการติดตามแล้ว", f"{lead['domain']} · {tail}", "green",
                                         [_box("vertical", [_steps([str(s) for s in AD.STEPS], AD.STEPS.index(nxt) if nxt else len(AD.STEPS), ORANGE, _done(AD, db.get_lead(lead_id), qid))], margin="lg")])])
    return "agent_done"


# ---------------------------------------------------------------- ทดสอบโดยเจ้าของ
def sample(p) -> dict:
    """การ์ดตัวอย่าง: หน้าตาเหมือนของจริง ปุ่มไม่แตะข้อมูลจริง"""
    from . import partners
    xs = [{"kind": "meet", "lead": 0, "name": "โรงแรมตัวอย่าง", "time": "14:00", "sub": "วิดีโอคอล 30 นาที"},
          {"kind": "follow", "lead": 0, "name": "คลินิกตัวอย่าง", "step": 3, "qid": 0, "days": 3, "done": {0}, "sub": "ลูกค้าเปิดดูข้อเสนอแล้ว"},
          {"kind": "handoff", "lead": 0, "name": "ร้านตัวอย่าง", "sub": "ลูกค้าจ่ายแล้ว ทีมรอข้อมูลก่อนเริ่มงาน"}]
    m = digest(p, xs, dt.date.today(), sample=True)

    def walk(x):
        if isinstance(x, dict):
            a = x.get("action")
            if a and a["type"] == "postback":
                a["data"] = "ag:demo"
            elif a and a["type"] == "uri":
                a["uri"] = f"{partners._base()}/admin/sales-agents?openExternalBrowser=1#rollout"
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(m)
    return m


def send_test(email: str) -> str:
    from . import customer_line, line_oa, mailer
    me = {"id": 0, "company": "", "name": "เจ้าของ", "domain": "", "email": email, "token": "test"}
    if line_oa.config() and line_oa.owner_id():
        ok, bad = line_oa.push_many([(line_oa.owner_id(), "เจ้าของ")] + line_oa.staff_targets(), [sample(me), customer_line.sample()])
        if ok:
            return (f"ส่งการ์ดทดสอบ 2 ใบเข้า LINE แล้ว: {', '.join(ok)}" + (f" · ส่งไม่ถึง: {', '.join(bad)} (เช็ก User ID หรือให้ผูกใหม่)" if bad else "")
                    + (" · ปุ่มในแชตไม่ทำงานบน sandbox" if line_oa.send_only() else " · ลองกดปุ่มในแชตดูด้วย"))
        return "ส่ง LINE ไม่ได้ เช็ก Channel access token และโควตาข้อความ แล้วลองใหม่"
    why = "ยังไม่ได้ผูก LINE ของเจ้าของ (พิมพ์รหัสจากหน้าตั้งค่าในแชต OA)" if line_oa.config() and not line_oa.send_only() else "ยังไม่ได้ใส่ User ID ของเจ้าของ" if line_oa.config() else "ยังไม่ได้ใส่คีย์ LINE OA"
    if mailer.config() and mailer.is_deliverable(email):
        try:
            mailer.send_plain(email, "เจอ.AI: ทดสอบแจ้งเตือนตัวแทน", "ข้อความทดสอบจากหน้าตัวแทนขาย อีเมลส่งได้ปกติ")
            return f"{why} จึงส่งทดสอบทางอีเมลแทนแล้ว"
        except Exception as e:
            return f"{why} และส่งอีเมลไม่ได้ ({type(e).__name__})"
    return f"ส่งทดสอบไม่ได้: {why} และยังไม่ได้ตั้งอีเมล"
