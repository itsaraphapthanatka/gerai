"""การ์ด LINE ของตัวแทนและหัวหน้าทีม (แผน LINE OA รอบ 7, flag line_agent)

ตัวแทน: ลีดใหม่จากลิงก์ · ลีดรับรายงานทาง LINE · ลีดขอให้ช่วย/โทร · ลีดหรือลูกค้าโอนเข้า/ออก · ค่าคอมเกิดขึ้น/ถึงกำหนด/โอนแล้ว · รูปและประวัติ · พักบัญชี · สัญญาฉบับใหม่
        + แถว "ใกล้คืนกอง" และ "ลูกค้าของคุณ" ในการ์ดเช้า (extras) ซึ่งตัวแทนแบบแนะนำลูกค้าได้ด้วย
หัวหน้าทีม: มีคนเข้าทีม · ใบเสนอราคารออนุมัติเกิน 4 ชม. ทำการ (เตือน 1 ครั้ง แล้วส่งต่อแอดมิน) · สรุปทีมทุกวันจันทร์ — ตัวเลขรวมเท่านั้น ไม่มีชื่อเว็บหรือช่องทางติดต่อลูกค้า (PDPA)
ลีดที่ลูกค้าเป็นคนกดเอง (ตรวจเว็บ รับรายงาน ขอให้โทร) อ่านจากไทม์ไลน์ลีดทุกนาที จึงครบทุกทางเข้าโดยไม่ต้องไปผูกทีละหน้า · เรื่องเดียวกันส่งครั้งเดียว
ทุก hook ห้ามทำให้งานหลักล้ม · ปิด flag = เหมือนเดิมทุกอย่าง"""
from __future__ import annotations

import datetime as dt
import functools
import re

from . import db, deal_line as D, line_cards as LC

FLAG, SINCE = "line_agent", "line_agent_since"
TICK = "line_agent_tick"
UNLOCK = "ปลดล็อกรายงานเต็มด้วย LINE"                            # ข้อความเหตุการณ์จาก line_login.unlock_report
OWN = "ส่งผ่านแดชบอร์ด"                                         # ตัวแทนส่งลูกค้าเข้ามาเอง ไม่ต้องแจ้งกลับ
TOLD = ("ลูกค้ากดติดต่อผู้ดูแล", "ลูกค้ามีคำถามเรื่อง", "ลูกค้าขอใบเสนอราคาใหม่", "ลูกค้าขอกลับมาใช้บริการ", "ลูกค้าขอให้โทรหาแทนการนัด (LINE)")   # deal_line / renew_line / meet แจ้งตัวแทนเองแล้ว
TOLD_CLOSING = ("ลูกค้าไม่สะดวกช่วงเวลาที่เปิดไว้ (LINE) ขอให้ทักหาเวลา",)   # meet แจ้งเฉพาะตัวแทนที่มีปฏิทินนัด
WAIT_AUDIT = dt.timedelta(minutes=10)
LOOKBACK = dt.timedelta(days=2)
POOL_WARN = 2
_DATA = re.compile(r"tl:take:(\d{1,12})")
_g = D._g


def flag_on() -> bool:
    from . import flags
    return flags.enabled(FLAG)


def on() -> bool:
    from . import agents as A, line_oa
    return flag_on() and line_oa.available() and A.on()


def switch(to: bool) -> None:
    from . import flags
    if to and not flag_on():
        db.set_setting(SINCE, db.now())
    flags.set_enabled(FLAG, to)


def _since() -> str:
    s = db.get_setting(SINCE) or ""
    if not s:
        s = db.now()
        db.set_setting(SINCE, s)
    return s


def _safe(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k) if on() else False
        except Exception as e:
            print(f"team-line · {fn.__name__} ล้ม: {type(e).__name__}: {str(e)[:120]}")
            return False
    return run


def _tell(p, title: str, text: str, anchor: str, card) -> bool:
    from . import agents as A
    A._notify_agent(p, text, subject=f"เจอ.AI: {title}", anchor=anchor, card=card)
    return True


def _link(p, label: str, path: str, tone: str = "orange", main: bool = True) -> dict:
    from . import agent_line as L
    return L.link(p, label, path, main, tone)


def _live(pid):
    """ตัวแทนที่ใช้งานอยู่ ไม่งั้น None"""
    from . import agents as A
    p = db.get_partner(pid) if pid else None
    return p if p is not None and A.is_agent(p) and p["status"] == "active" else None


# ---------------------------------------------------------------- หน้าตาการ์ด
def lead_card(kind: str, domain: str, score, buttons: list[dict]) -> dict:
    title, body = {"new": ("ลีดใหม่จากลิงก์ของคุณ", "ตรวจเว็บผ่านลิงก์ของคุณเมื่อสักครู่ ดูผลตรวจก่อนแล้วค่อยทัก"),
                   "report": ("ลีดรับรายงานทาง LINE แล้ว", "ได้รายงานฉบับเต็มใน LINE แล้ว ทักภายใน 24 ชม. ได้ผลดีที่สุด"),
                   "call": ("ลีดขอให้ติดต่อกลับ", "ลูกค้าอยากคุยเรื่องผลตรวจเว็บ ติดต่อภายใน 1 วันทำการ")}[kind]
    return LC.event("ดีลของคุณ", title, who=domain, body=body, rows=[("โอกาสขาย", f"{score}/100")] if score is not None else [], buttons=buttons, text=LC.alt("ดีลของคุณ", title, domain))


def moved_card(domain: str, into: bool, customer: bool, buttons: list[dict]) -> dict:
    what = "ลูกค้า" if customer else "ลีด"
    title = f"คุณได้ดูแล{what}เพิ่ม" if into else f"{what}ย้ายไปให้คนอื่นดูแล"
    body = ("ทีมเจอ.AI มอบให้คุณดูแลต่อ " + ("ทักไปแนะนำตัวกับลูกค้าได้เลย" if customer else "ทักครั้งแรกภายใน 24 ชม.")) if into else "ทีมเจอ.AI ย้ายผู้ดูแลแล้ว ไม่ต้องติดต่อรายนี้ต่อ"
    return LC.event("ดีลของคุณ", title, tone="orange" if into else "plum", who=domain, body=body, buttons=buttons, text=LC.alt("ดีลของคุณ", title, domain))


def money_card(step: str, amount: float, buttons: list[dict], *, domain: str = "", nth: int = 0, due: str = "", net: float = 0, wht: float = 0, n: int = 0, payout: bool = True) -> dict:
    if step == "new":
        return LC.money("ค่าคอมของคุณ", "ได้ค่าคอมใหม่", amount, label="ค่าคอมก่อนหัก ณ ที่จ่าย", tone="green", rows=[("ลูกค้า", domain), ("งวดที่", str(nth)), ("สถานะ", "รอพ้นช่วงคืนเงิน"), ("ถึงกำหนดจ่าย", due)],
                        buttons=buttons, text=LC.alt("ค่าคอมของคุณ", f"{LC.baht(amount)} จาก {domain}"))
    if step == "due":
        return LC.money("ค่าคอมของคุณ", "ค่าคอมถึงกำหนดจ่ายแล้ว", amount, label="ยอดที่รอโอน", tone="green", rows=[("จำนวน", f"{n} รายการ")],
                        note="" if payout else "ยังไม่มีบัญชีรับเงิน กรอกก่อนเพื่อให้โอนได้", buttons=buttons, text=LC.alt("ค่าคอมของคุณ", f"ถึงกำหนดจ่าย {LC.baht(amount)}"))
    return LC.money("ค่าคอมของคุณ", "โอนค่าคอมแล้ว", net, label="ยอดโอนสุทธิ", tone="green", rows=[("ค่าคอม", LC.baht(amount)), ("หัก ณ ที่จ่าย", LC.baht(wht)), ("จำนวน", f"{n} รายการ")],
                    buttons=buttons, text=LC.alt("ค่าคอมของคุณ", f"โอนแล้ว {LC.baht(net)}"))


NOTES = {  # เรื่องบัญชีของตัวแทน: (หัวข้อ, เนื้อความ, สี, ปุ่ม, หน้า)
    "bio-ok": ("ข้อความแนะนำตัวผ่านแล้ว", "ข้อความใหม่ขึ้นบนหน้าขายของคุณแล้ว", "green", "ดูหน้าขาย", "#profile"),
    "bio-no": ("ข้อความแนะนำตัวยังไม่ผ่าน", "แก้แล้วส่งใหม่ได้เลย เลี่ยงคำรับประกันผลหรืออันดับ", "red", "แก้ข้อความ", "#profile"),
    "photo-ok": ("รูปของคุณผ่านแล้ว", "รูปใหม่ขึ้นบนหน้าขายของคุณแล้ว", "green", "ดูหน้าขาย", "#photo"),
    "photo-no": ("รูปยังไม่ผ่าน", "ส่งรูปใหม่ที่เห็นหน้าชัดและพื้นหลังเรียบ", "red", "ส่งรูปใหม่", "#photo"),
    "paused": ("บัญชีตัวแทนถูกพักไว้", "หน้าขายปิดชั่วคราวและไม่รับลีดใหม่ ค่าคอมเดิมยังอยู่ครบ สอบถามทีมเจอ.AI ได้ในแชตนี้", "red", "", ""),
    "resumed": ("บัญชีกลับมาใช้งานได้แล้ว", "เปิดแดชบอร์ดแล้วทำงานต่อได้เลย", "green", "เปิดแดชบอร์ด", ""),
    "contract": ("มีสัญญาตัวแทนฉบับใหม่", "อ่านแล้วกดยอมรับในแดชบอร์ด", "orange", "อ่านและยอมรับ", "")}


def note_card(key: str, buttons: list[dict]) -> dict:
    title, body, tone = NOTES[key][:3]
    return LC.event("บัญชีของคุณ", title, tone=tone, body=body, buttons=buttons, text=LC.alt("บัญชีของคุณ", title))


def joined_card(name: str, buttons: list[dict]) -> dict:
    return LC.event("ทีมของคุณ", f"{name} เข้าทีมคุณแล้ว", tone="plum", body="ช่วยพาเรียน 7 ตอนแรกให้ผ่าน หน้าขายจะเปิดหลังผ่านบทบังคับ", buttons=buttons, text=LC.alt("ทีมของคุณ", f"{name} เข้าทีมแล้ว"))


def wait_card(name: str, number: str, total, buttons: list[dict]) -> dict:
    return LC.event("ทีมของคุณ", "มีใบเสนอราคารอคุณอนุมัติ", tone="plum", who=f"ของ {name}", body="รอเกิน 4 ชม. ทำการแล้ว ถ้ายังไม่ได้ตรวจ ระบบจะส่งต่อให้ทีมเจอ.AI",
                    rows=[("เลขที่", number), ("งวดแรก", LC.baht(total))], buttons=buttons, text=LC.alt("ทีมของคุณ", f"ใบเสนอราคาของ {name} รอคุณอนุมัติ"))


def week_card(act: dict, help_: list[dict], url: str) -> dict:
    """act = agent_home.activity ของสัปดาห์ก่อน · help_ = [{name, why}]"""
    items = [{"title": m["name"], "sub": " · ".join(m["why"]), "pill": "ควรช่วยก่อน", "tone": "plum"} for m in help_]
    if act["l2"]:
        items.insert(0, {"title": f"ค่าคอมขั้นที่ 2 {LC.baht(act['l2'])}", "sub": "จากยอดขายของลูกทีมสัปดาห์ก่อน", "pill": "รายได้ทีม", "tone": "green"})
    return LC.summary("ทีมของคุณ", "สรุปทีมสัปดาห์ก่อน", stats=[("ลีดใหม่", act["new"]), ("นัดคุย", act["meet"]), ("ใบเสนอราคา", act["quote"]), ("ปิดได้", act["won"])], items=items,
                      more={"label": "ดูทีม", "url": url}, tone="plum", empty="ลูกทีมทุกคนเดินงานได้ดี ไม่มีใครต้องช่วยเป็นพิเศษ")


# ---------------------------------------------------------------- ลีดที่ลูกค้ากดเอง (อ่านจากไทม์ไลน์)
def _events(now: dt.datetime) -> list:
    since = max(_since(), (now - LOOKBACK).isoformat(timespec="seconds"))
    with db.get_conn() as c:
        return c.execute(db.q("SELECT e.id, e.lead_id, e.kind, e.note, e.created_at FROM lead_events e JOIN leads l ON l.id=e.lead_id JOIN partners p ON p.id=l.partner_id "
                              "WHERE e.created_at>=? AND p.kind='agent' AND p.status='active' AND ((e.kind='partner_ref' AND e.actor='partner') OR e.kind='wants_call' OR (e.kind='line' AND e.note=?)) "
                              "AND NOT EXISTS (SELECT 1 FROM line_deal_msgs m WHERE m.k='tl:ev:' || CAST(e.id AS TEXT)) ORDER BY e.id"), (since, UNLOCK)).fetchall()


def _rank(e, lead, p, now: dt.datetime) -> str:
    """'' = ไม่ต้องแจ้ง · 'wait' = รอผลตรวจก่อน"""
    from . import agents as A
    note = e["note"] or ""
    if e["kind"] == "wants_call":
        return "" if note.startswith(TOLD) or (note.startswith(TOLD_CLOSING) and A.closing_for(p)) else "call"
    if e["kind"] == "line":
        return "report"
    if OWN in note:
        return ""
    return "new" if lead["audit_json"] or now - dt.datetime.fromisoformat(e["created_at"][:19]) >= WAIT_AUDIT else "wait"


def scan_leads(now: dt.datetime) -> int:
    """รวมเหตุการณ์ของลีดเดียวกันเป็นการ์ดเดียว (ขอให้โทร > รับรายงาน > ลีดใหม่)"""
    by: dict[int, list] = {}
    for e in _events(now):
        by.setdefault(e["lead_id"], []).append(e)
    n = 0
    for lid, es in by.items():
        lead = db.get_lead(lid)
        p = _live(lead["partner_id"])
        if p is None:
            continue
        ks = {e["id"]: _rank(e, lead, p, now) for e in es}
        if set(ks.values()) == {"wait"}:
            continue
        mine = [e for e in es if D._claim(f"tl:ev:{e['id']}", lid, "agent_lead")]      # รวมลีดใหม่ที่ยังรอผลตรวจ: การ์ดที่ใหม่กว่าบอกแทนแล้ว
        kind = next((k for k in ("call", "report", "new") if any(ks[e["id"]] == k for e in mine)), "")
        if not kind or lead["status"] == "unsubscribed":
            continue
        try:
            n += _lead(p, lead, kind)
        except Exception as e:                                              # ลีดหนึ่งพลาดไม่ทำให้รายอื่นไม่ได้แจ้ง
            print(f"team-line · ลีด {lid} ล้ม: {type(e).__name__}")
    return n


def _lead(p, lead, kind: str) -> int:
    dom, frag = lead["domain"], f"#lead{lead['id']}"
    score = lead["score"] if lead["audit_json"] else None
    title, text = {"new": ("ลีดใหม่จากลิงก์ของคุณ", f"ลีดใหม่ {dom} ตรวจเว็บผ่านลิงก์ของคุณ" + (f" โอกาสขาย {score}/100" if score is not None else "")),
                   "report": ("ลีดรับรายงานทาง LINE แล้ว", f"{dom} รับรายงานฉบับเต็มทาง LINE แล้ว ทักภายใน 24 ชม. ได้ผลดีที่สุด"),
                   "call": ("ลีดขอให้ติดต่อกลับ", f"📞 {dom} ขอให้ติดต่อกลับ ภายใน 1 วันทำการ")}[kind]
    btns = lambda: ([LC._btn("รับเรื่องนี้", LC._pb("รับเรื่องนี้", f"tl:take:{lead['id']}"), True), _link(p, "เปิดดีล", frag, main=False)] if kind == "call" else [_link(p, "เปิดดีล", frag)])
    return int(_tell(p, title, text, frag[1:], lambda: lead_card(kind, dom, score, btns())))


def postback(uid: str, data: str, token: str | None) -> str:
    """ปุ่ม "รับเรื่องนี้": บันทึกในไทม์ไลน์ + บอกทีมว่ามีคนรับแล้ว (กันโทรซ้ำ)"""
    from . import agents as A, line_oa
    m = _DATA.fullmatch(data or "")
    if not m or not uid or not on():
        return "postback_ignored"
    lead = db.get_lead(int(m.group(1)))
    p = _live(lead["partner_id"]) if lead else None
    if p is None or _g(p, "line_uid") != uid:
        line_oa.reply_result(token, "เปิดรายการนี้ไม่ได้", "ดีลนี้ไม่ได้อยู่กับคุณแล้ว", "red")
        return "agent_denied"
    if D._claim(f"tl:take:{lead['id']}:{db.now()[:10]}", lead["id"], "agent_take"):
        db.add_lead_event(lead["id"], "agent_note", "รับเรื่องที่ลูกค้าขอให้ติดต่อกลับ (LINE)", f"agent:{p['id']}")
        db.notify_admins(f"✅ {A.name_of(p)} รับเรื่อง {lead['domain']} แล้ว", f"/admin/leads/{lead['id']}", "lead")
    line_oa.reply_result(token, "รับเรื่องแล้ว", f"{lead['domain']} อยู่กับคุณ ติดต่อเสร็จแล้วบันทึกผลในดีลด้วย")
    return "agent_take"


# ---------------------------------------------------------------- เรื่องที่ทีมหรือระบบทำ
@_safe
def moved(pid: int, domain: str, into: bool, lead_id: int = 0, customer: bool = False) -> bool:
    p = _live(pid)
    if p is None:
        return False
    what = "ลูกค้า" if customer else "ลีด"
    frag = "#mycust" if customer or not lead_id else f"#lead{lead_id}"
    text = f"คุณได้ดูแล{what}เพิ่ม: {domain}" if into else f"{domain} ย้ายไปให้คนอื่นดูแลแล้ว"
    return _tell(p, f"ได้{what}เพิ่ม" if into else f"{what}ถูกย้าย", text, frag[1:] if into else "board",
                 lambda: moved_card(domain, into, customer, [_link(p, "เปิดดีล" if frag != "#mycust" else "ดูลูกค้าของฉัน", frag)] if into else [_link(p, "ดูลูกค้าของฉัน", "#board", "plum")]))


@_safe
def commission_new(line_id: int) -> bool:
    from . import agents as A
    with db.get_conn() as c:
        x = c.execute(db.q("SELECT * FROM commission_lines WHERE id=?"), (line_id,)).fetchone()
        nth = c.execute(db.q("SELECT COUNT(*) AS n FROM commission_lines WHERE partner_id=? AND lead_id=? AND level=1 AND status<>'void' AND id<=?"), (x["partner_id"], x["lead_id"], line_id)).fetchone()["n"]
    p, lead = db.get_partner(x["partner_id"]), db.get_lead(x["lead_id"])
    if not x["amount"] or not A.is_agent(p):
        return False
    due = D._day(x["eligible_at"][:10])
    return _tell(p, "ได้ค่าคอมใหม่", f"ได้ค่าคอม {LC.baht(x['amount'])} จาก {lead['domain']} งวดที่ {nth} ถึงกำหนดจ่าย {due}", "commission",
                 lambda: money_card("new", x["amount"], [_link(p, "ดูรายได้", "#commission", "green")], domain=lead["domain"], nth=nth, due=due))


@_safe
def commission_due(sums: dict[int, list[float]]) -> bool:
    """sums = {partner_id: [ยอดแต่ละรายการที่เพิ่งถึงกำหนด]} → คนละการ์ดเดียว"""
    from . import agents as A
    for pid, xs in sums.items():
        p = db.get_partner(pid)
        if not A.is_agent(p):
            continue
        tot, has = round(sum(xs), 2), bool(A.payout(p))
        _tell(p, "ค่าคอมถึงกำหนดจ่าย", f"ค่าคอม {LC.baht(tot)} ถึงกำหนดจ่ายแล้ว" + ("" if has else " กรอกบัญชีรับเงินก่อนเพื่อให้โอนได้"), "commission" if has else "payout",
              lambda: money_card("due", tot, [_link(p, "ดูรายได้", "#commission", "green") if has else _link(p, "กรอกบัญชีรับเงิน", "#payout", "green")], n=len(xs), payout=has))
    return bool(sums)


@_safe
def commission_paid(pid: int, gross: float, wht: float, n: int) -> bool:
    p = db.get_partner(pid)
    net = round(gross - wht, 2)
    return _tell(p, "โอนค่าคอมแล้ว", f"โอนค่าคอมสุทธิ {LC.baht(net)} แล้ว (หัก ณ ที่จ่าย {LC.baht(wht)})", "commission",
                 lambda: money_card("paid", gross, [_link(p, "ดูรายได้", "#commission", "green")], net=net, wht=wht, n=n))


@_safe
def account(pid: int, key: str) -> bool:
    from . import agents as A
    p = db.get_partner(pid)
    if not A.is_agent(p):
        return False
    title, body, tone, label, path = NOTES[key]
    return _tell(p, title, f"{title}: {body}", path.lstrip("#") or "today", lambda: note_card(key, [_link(p, label, path, tone)] if label else []))


@_safe
def contract_new(version: int) -> bool:
    """ตัวแทนที่ใช้สัญญาฉบับนี้และยังไม่ได้ยอมรับ (ส่งเบื้องหลัง คนละ 1 ครั้งต่อฉบับ)"""
    from . import agents as A, pipeline

    def work():
        for p in A.list_agents():
            if p["status"] == "active" and A.contract(p)["version"] == version and not A.contract_accepted(p["id"], version) and D._claim(f"tl:ct:{p['id']}:{version}", 0, "agent_contract"):
                account(p["id"], "contract")
    pipeline._spawn(work)
    return True


@_safe
def joined(pid: int) -> bool:
    """ลูกทีมที่อนุมัติแล้วเข้าทีม → บอกหัวหน้าทีม (ย้ายกลับมาทีมเดิม = ไม่แจ้งซ้ำ)"""
    from . import agents as A
    p = _live(pid)
    tl = _live(_g(p, "team_lead_id")) if p is not None else None
    if tl is None or tl["id"] == pid or not D._claim(f"tl:join:{tl['id']}:{pid}", 0, "team_join"):
        return False
    name = A.name_of(p)
    return _tell(tl, "มีคนเข้าทีม", f"{name} เข้าทีมคุณแล้ว ช่วยพาเรียน 7 ตอนแรก", "team", lambda: joined_card(name, [_link(tl, "ดูทีม", "#team", "plum")]))


# ---------------------------------------------------------------- การ์ดเช้า
def extras(p, now: dt.datetime) -> tuple[list[dict], list[dict], list[dict]]:
    """แถวเพิ่มในการ์ดเช้า: (ใกล้คืนกอง, ลูกค้าด่วน, ลูกค้าอื่น) · ปิด flag = ว่าง"""
    from . import agent_home as H, agent_pool, agents as A
    if not on():
        return [], [], []
    pool = [{"kind": "pool", "lead": x["id"], "name": x["domain"], "sub": f"{'วันนี้' if x['days_left'] <= 0 else 'อีก ' + str(x['days_left']) + ' วัน'}จะกลับเข้ากองกลาง ถ้ายังไม่บันทึกการติดต่อ", "key": f"tl:pool:{x['id']}:{x['due']}"}
            for x in agent_pool.mine(p) if x["days_left"] <= POOL_WARN]
    if not H.tenant_ids(p["id"]):
        return pool, [], []
    week, cut = "%d-%02d" % now.isocalendar()[:2], len(f"/agent/{p['token']}")
    cust = [{"kind": "cust", "lead": r["id"] or 0, "name": r["domain"], "sub": f"{r['issue']['text']} · {r['issue']['do']}", "issue": r["issue"]["kind"], "path": H.href(p, r, A.closing_for(p))[cut:],
             "key": f"tl:cust:{r['tenant_id']}:{r['issue']['kind']}:{week}"} for r in H.people(p, now) if r["tenant_id"] and r["issue"]]
    return pool, [x for x in cust if x["issue"] == "overdue"], [x for x in cust if x["issue"] != "overdue"]


def fresh(xs: list[dict]) -> bool:
    """มีแถวเพิ่มที่ยังไม่เคยบอก (ลูกค้า: บอกซ้ำได้สัปดาห์ละครั้ง)"""
    return any([D._claim(x["key"], x["lead"], "agent_morning") for x in xs if x.get("key")])


# ---------------------------------------------------------------- รอบเบื้องหลัง
def _work_hours(now: dt.datetime) -> bool:
    from . import agent_deals as AD
    return now.weekday() < 5 and AD.WORK[0] <= now.hour < AD.WORK[1]


def approvals(now: dt.datetime) -> int:
    """รออนุมัติเกิน 4 ชม. ทำการ → เตือนหัวหน้าทีม 1 ครั้ง · อีก 4 ชม. ทำการยังเงียบ (หรือไม่มีหัวหน้า) → ส่งต่อแอดมิน 1 ครั้ง"""
    from . import agent_deals as AD, agents as A, pipeline
    with db.get_conn() as c:
        qs = c.execute(db.q("SELECT q.*, l.partner_id AS pid FROM quotes q JOIN leads l ON l.id=q.lead_id WHERE q.status='draft' AND q.approval='pending' ORDER BY q.id")).fetchall()
    n = 0
    for q in qs:
        p = db.get_partner(q["pid"]) if q["pid"] else None
        if not A.is_agent(p) or AD.sla_due(dt.datetime.fromisoformat(q["created_at"][:19])) > now:
            continue
        tl, k1, k2 = A._approver(p), f"tl:ap1:{q['id']}", f"tl:ap2:{q['id']}"
        name = A.name_of(p)
        if tl is not None:
            if D._claim(k1, q["lead_id"], "team_wait", at=now):
                n += _tell(tl, "ใบเสนอราคารออนุมัติ", f"ใบเสนอราคาของ {name} ({q['number']}) รอคุณอนุมัติเกิน 4 ชม. ทำการแล้ว", "approvals",
                           lambda: wait_card(name, q["number"], q["first_total"], [_link(tl, "ตรวจและอนุมัติ", "#approvals", "plum")]))
                continue
            with db.get_conn() as c:
                at = c.execute(db.q("SELECT created_at FROM line_deal_msgs WHERE k=?"), (k1,)).fetchone()["created_at"]
            if AD.sla_due(dt.datetime.fromisoformat(at[:19])) > now:
                continue
        if D._claim(k2, q["lead_id"], "team_wait", at=now):
            who = f"หัวหน้าทีม {A.name_of(tl)} ยังไม่ได้ตรวจ" if tl is not None else "ไม่มีหัวหน้าทีม"
            pipeline.alert_admins(f"⏰ ใบเสนอราคา {q['number']} ของ {name} รออนุมัตินานแล้ว ({who}) ตรวจแล้วกดส่งที่หน้าลีด", f"/admin/leads/{q['lead_id']}", "lead", subject=f"ใบเสนอราคา {q['number']} รออนุมัติ")
            n += 1
    return n


def weekly(now: dt.datetime) -> int:
    """จันทร์ 09:00: สรุปทีมสัปดาห์ก่อน (จันทร์ถึงอาทิตย์) ให้หัวหน้าที่มีลูกทีมใช้งานอยู่"""
    from . import agent_home as H, agent_line as L, agents as A
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    a, b = (end - dt.timedelta(days=7)).isoformat(timespec="seconds"), end.isoformat(timespec="seconds")
    n = 0
    for tl in A.list_agents():
        if tl["status"] != "active" or not _g(tl, "is_team_lead"):
            continue
        ids = [m["id"] for m in A.members(tl)]
        if not any(m["status"] == "active" for m in A.members(tl)) or not D._claim(f"tl:wk:{tl['id']}:{b[:10]}", 0, "team_week", at=now):
            continue
        try:
            act, help_ = H.activity(ids, tl["id"], a, b), H.team(tl, now)["help"]
            text = (f"ทีมของคุณสัปดาห์ก่อน: ลีดใหม่ {act['new']} · นัดคุย {act['meet']} · ใบเสนอราคา {act['quote']} · ปิดได้ {act['won']}" + (f" · ค่าคอมขั้นที่ 2 {LC.baht(act['l2'])}" if act["l2"] else "")
                    + (f" · ควรช่วยก่อน {len(help_)} คน" if help_ else ""))
            n += _tell(tl, "สรุปทีมสัปดาห์ก่อน", text, "team", lambda: week_card(act, help_, L.page(tl, "#team")))
        except Exception as e:
            print(f"team-line · สรุปทีม {tl['id']} ล้ม: {type(e).__name__}")
    return n


def run(now: dt.datetime | None = None, force: bool = False) -> dict:
    """เรียกทุกนาที: ลีดใหม่ส่งทันที · อนุมัติในเวลาทำการ · สรุปทีมวันจันทร์ 9:00-20:00"""
    now, res = now or dt.datetime.now(), {}
    if not on():
        return res
    jobs = [("leads", scan_leads)]
    if force or (now.hour in D.HOURS and D._tick(now, TICK)):
        jobs += [("approvals", approvals)] if _work_hours(now) else []
        jobs += [("weekly", weekly)] if now.weekday() == 0 and now.hour in D.HOURS else []
    for k, fn in jobs:
        try:
            res[k] = fn(now)
        except Exception as e:
            print(f"team-line · {k} ล้ม: {type(e).__name__}: {str(e)[:120]}")
    return res


# ---------------------------------------------------------------- แกลเลอรี
def samples() -> list[tuple]:
    from . import site_url
    u, dom = LC.open_url(site_url.base().rstrip("/") + "/admin/line/cards"), "clinic-example.com"
    b = lambda label, tone="orange", main=True: LC.btn_url(label, u, main, tone)
    due = D._day((dt.date.today() + dt.timedelta(days=7)).isoformat())
    note = lambda k: note_card(k, [b(NOTES[k][3], NOTES[k][2])] if NOTES[k][3] else [])
    return [("agent_new", "T1", "ตัวแทน: ลีดใหม่", "มีคนตรวจเว็บผ่านลิงก์ของตัวแทน", lead_card("new", dom, 72, [b("เปิดดีล")])),
            ("agent_report", "T1", "ตัวแทน: ลีดรับรายงานแล้ว", "ลีดปลดล็อกรายงานด้วย LINE", lead_card("report", dom, 72, [b("เปิดดีล")])),
            ("agent_call", "T1", "ตัวแทน: ลีดขอให้ติดต่อ", "ลีดขอให้โทรหรือช่วยอ่านรายงาน", lead_card("call", dom, 72, [b("รับเรื่องนี้"), b("เปิดดีล", main=False)])),
            ("agent_moved", "T1", "ตัวแทน: ได้ลีดเพิ่ม", "ทีมมอบลีดหรือลูกค้าให้", moved_card(dom, True, False, [b("เปิดดีล")])),
            ("agent_out", "T1", "ตัวแทน: ลีดย้ายออก", "ทีมย้ายผู้ดูแล", moved_card(dom, False, False, [b("ดูลูกค้าของฉัน", "plum")])),
            ("agent_com", "T4", "ตัวแทน: ได้ค่าคอม", "ลูกค้าจ่ายเงินแต่ละงวด", money_card("new", 1290, [b("ดูรายได้", "green")], domain=dom, nth=1, due=due)),
            ("agent_due", "T4", "ตัวแทน: ค่าคอมถึงกำหนด", "พ้นช่วงคืนเงินแล้ว", money_card("due", 3870, [b("กรอกบัญชีรับเงิน", "green")], n=3, payout=False)),
            ("agent_paid", "T4", "ตัวแทน: โอนค่าคอมแล้ว", "ทีมบันทึกว่าจ่ายแล้ว", money_card("paid", 3870, [b("ดูรายได้", "green")], net=3753.9, wht=116.1, n=3)),
            ("agent_photo", "T1", "ตัวแทน: รูปยังไม่ผ่าน", "ทีมตรวจรูปหรือข้อความแนะนำตัว", note("photo-no")),
            ("agent_paused", "T1", "ตัวแทน: พักบัญชี", "ทีมพักบัญชีตัวแทน", note("paused")),
            ("agent_contract", "T1", "ตัวแทน: สัญญาฉบับใหม่", "ทีมบันทึกสัญญาฉบับใหม่", note("contract")),
            ("team_join", "T1", "หัวหน้าทีม: มีคนเข้าทีม", "ลูกทีมได้รับอนุมัติหรือย้ายเข้าทีม", joined_card("คุณบี ตัวอย่าง", [b("ดูทีม", "plum")])),
            ("team_wait", "T1", "หัวหน้าทีม: ใบรออนุมัติ", "รอเกิน 4 ชม. ทำการ เตือน 1 ครั้งแล้วส่งต่อแอดมิน", wait_card("คุณบี ตัวอย่าง", "Q0001", 12900, [b("ตรวจและอนุมัติ", "plum")])),
            ("team_week", "T6", "หัวหน้าทีม: สรุปทีม", "ทุกวันจันทร์ 9:00", week_card({"new": 14, "meet": 5, "quote": 3, "won": 1, "l2": 645}, [{"name": "คุณบี ตัวอย่าง", "why": ["ไม่เคลื่อนไหว 9 วัน"]}], u)),
            ("team_cheer", "T1", "ลูกทีม: การ์ดจากหัวหน้า", "หัวหน้าทีมกดส่งจากหน้าทีม", LC.event("หัวหน้าทีม", "คุณแอน ส่งกำลังใจให้คุณ", tone="plum", body="สัปดาห์นี้นัดได้ 3 รายแล้ว เก่งมาก ไปต่อกันเลย", buttons=[b("เปิดแดชบอร์ด", "plum")]))]
