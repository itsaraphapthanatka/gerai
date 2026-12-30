"""การ์ด LINE ช่วงปิดการขายถึงเริ่มงาน (แผน LINE OA รอบ 5, flag line_deal) — ใบเสนอราคา → ชำระ → ยินดีต้อนรับ → เริ่มงาน

- เรื่องที่ลูกค้าทำเองหรือเรื่องเงิน (ส่งใบ ยืนยัน แนบสลิป สลิปไม่ผ่าน จ่ายแล้ว ใบเสร็จ) ส่งทันที
- ข้อความทวง (ยังไม่เปิดดู ใกล้หมดอายุ หมดอายุ ยังไม่ติดตั้ง ร่างรอตรวจ เชื่อมเพจ) ส่ง 09:00-20:00 ไม่เกินวันละ 1 และสัปดาห์ละ 3 ต่อลูกค้า
  ลูกค้าตอบหรือกดปุ่มในแชตหลังส่งใบแล้ว = หยุดทวงใบนั้น · ไม่ทวงใบ/ลูกค้าที่เกิดก่อนเปิดใช้
- LINE เพิ่มจากอีเมล ไม่ใช่แทนที่ · การ์ดมีเฉพาะภาษาไทย ลูกค้าภาษาอื่นได้อีเมลตามเดิม
- เข้าแดชบอร์ดด้วย LINE: ผูกให้เองเฉพาะบัญชีที่เปิดใหม่จากการจ่ายครั้งนี้ · บัญชีที่มีอยู่ก่อนต้องเข้าด้วยอีเมลแล้วผูกเอง (อีเมลบนลีดใครกรอกก็ได้)
ทุกฟังก์ชันที่ระบบหลักเรียก (quote_sent, accepted, …) ห้ามทำให้งานหลักล้ม: ผิดพลาด = พิมพ์ log แล้วคืน False"""
from __future__ import annotations

import datetime as dt
import functools
import re

from . import db, line_cards as LC

FLAG = "line_deal"
SINCE = "line_deal_since"                                    # เปิดใช้เมื่อไร: ไม่ไล่ทวงของเก่าก่อนหน้านี้
HOURS = range(9, 20)
PER_DAY, PER_WEEK = 1, 3
TICK_MIN = 10
SLIP_SLA = "1 ชั่วโมงทำการ (จ.-ศ. 9:00-18:00)"
REASONS = ("ยังไม่พบยอดนี้ในบัญชี", "ยอดเงินไม่ตรงกับใบเสนอราคา", "ภาพสลิปไม่ชัดหรือไม่ใช่สลิปโอนเงิน", "สลิปนี้เคยใช้แล้ว")
STEPS = ["จ่ายแล้ว", "ติดตั้งตัวเชื่อม", "เชื่อมเพจ", "งานชิ้นแรก"]
SAMPLE_QR = "sample"                                         # /q/sample/qr.png = QR ตัวอย่างที่จ่ายเงินไม่ได้
_DATA = re.compile(r"qt:(ask|new):(\d{1,12})")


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


def switch(to: bool) -> None:
    from . import flags
    if to and not flag_on():
        db.set_setting(SINCE, db.now())
    flags.set_enabled(FLAG, to)


def _since() -> str:
    s = db.get_setting(SINCE) or ""
    if not s:                                                # เปิดด้วยวิธีอื่น (ตัวแปรระบบ) → เริ่มนับจากตอนนี้
        s = db.now()
        db.set_setting(SINCE, s)
    return s


def _safe(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k) if on() else False
        except Exception as e:
            print(f"deal-line · {fn.__name__} ล้ม: {type(e).__name__}: {str(e)[:120]}")
            return False
    return run


# ---------------------------------------------------------------- ส่ง
def uid_of(lead) -> str:
    """LINE ของลูกค้ารายนี้ ('' = ไม่มี บล็อก ขอหยุด หรือใช้ภาษาอื่น)"""
    from . import meet
    return meet.uid_of(lead) if lead and db.row_lang(lead) == "th" else ""


def _claim(key: str, lead_id: int, kind: str, nudge: bool = False, at: dt.datetime | None = None) -> bool:
    """เรื่องนี้ยังไม่เคยส่ง → จองไว้ (หลายโปรเซสแย่งกันได้คนเดียว)"""
    with db.get_conn() as c:
        return (c.execute(db.q("INSERT INTO line_deal_msgs(k, lead_id, kind, nudge, created_at) VALUES(?,?,?,?,?) ON CONFLICT (k) DO NOTHING"),
                          (key[:120], lead_id, kind, 1 if nudge else 0, at.isoformat(timespec="seconds") if at else db.now())).rowcount or 0) == 1


def _done(key: str) -> bool:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT 1 AS x FROM line_deal_msgs WHERE k=?"), (key[:120],)).fetchone() is not None


def _push(lead, cards: list[dict], what: str) -> bool:
    from . import line_oa
    uid = uid_of(lead)
    if not uid or not line_oa.push_messages(uid, cards):
        return False
    db.add_lead_event(lead["id"], "note", f"ส่งการ์ด LINE: {what}", "line")
    return True


def _room(lead_id: int, now: dt.datetime) -> bool:
    """ยังทวงลูกค้ารายนี้ได้อีกไหม (วันละ 1 สัปดาห์ละ 3)"""
    day, week = ((now - dt.timedelta(days=n)).isoformat(timespec="seconds") for n in (1, 7))
    with db.get_conn() as c:
        ts = [r["created_at"] for r in c.execute(db.q("SELECT created_at FROM line_deal_msgs WHERE lead_id=? AND nudge=1 AND created_at>?"), (lead_id, week)).fetchall()]
    return len(ts) < PER_WEEK and sum(1 for t in ts if t > day) < PER_DAY


def _nudge(key: str, lead, card, what: str, now: dt.datetime) -> bool:
    if _done(key) or not uid_of(lead) or not _room(lead["id"], now) or not _claim(key, lead["id"], what, True, now):
        return False
    return _push(lead, [card()], what)


# ---------------------------------------------------------------- ข้อความบนการ์ด
def _day(iso: str) -> str:
    try:
        d = dt.date.fromisoformat((iso or "")[:10])
    except ValueError:
        return ""
    return f"{LC.day(d)} {d.year + 543}"


def owner_name(lead) -> str:
    """ชื่อผู้ดูแลที่ลูกค้าเห็น · ยังไม่มอบหมาย = ทีมเจอ.AI"""
    from . import agents as A
    p = _agent(lead)
    if p is not None:
        return A.name_of(p)
    t = db.get_tenant(_g(lead, "owner_staff_id", 0))
    return (_g(t, "name") or "ทีมเจอ.AI") if t else "ทีมเจอ.AI"                  # ไม่ใช้อีเมลพนักงานแทนชื่อ


def _agent(lead):
    from . import agents as A
    p = db.get_partner(lead["partner_id"]) if lead and _g(lead, "partner_id") else None
    return p if p is not None and A.is_agent(p) and p["status"] == "active" else None


def gets(q) -> list[str]:
    """3 สิ่งที่ได้ จากข้อมูลจริงของใบ"""
    from . import billing, quotes as Q
    if Q.is_catalog(q):
        c = Q.catalog_info(q)
        return [f"ทำให้ AI รู้จักธุรกิจใน {c['n_langs']} ภาษา: {c['lang_names']}", *[str(x) for x in c["scope"]]][:3]
    return (Q.scope_lines(q) or [str(x) for x in billing.PLANS[q["package"]]["perks"]])[:3]


def quote_view(q, lead) -> dict:
    from . import pipeline, quotes as Q
    return {"id": q["id"], "number": q["number"], "domain": lead["domain"], "plan": Q.label_of(q), "month": q["net"], "cycle": Q.cycle_label(q), "first": Q.payable(q),
            "vat": Q.vat_pct(q), "gets": gets(q), "until": _day(q["valid_until"]), "url": LC.open_url(pipeline.quote_url(q))}


def _at(url: str, frag: str) -> str:
    return url.split("#")[0] + "#" + frag


# ---------------------------------------------------------------- การ์ด: ใบเสนอราคาและการชำระ
def quote_card(v: dict, revised: bool = False) -> dict:
    title = f"{'ปรับใบเสนอราคาให้แล้ว' if revised else 'ข้อเสนอสำหรับ'} {v['domain']}"
    return LC.money("ใบเสนอราคา", title, v["first"], label="ยอดงวดแรก" + (" (รวม VAT)" if v["vat"] else ""), due=f"ใช้ได้ถึง {v['until']}" if v["until"] else "",
                    rows=[("แพ็กเกจ", v["plan"]), ("เฉลี่ยต่อเดือน" if v["cycle"] != "รายเดือน" else "ราคาต่อเดือน", LC.baht(v["month"])), ("รอบชำระ", v["cycle"]), ("เลขที่", v["number"])],
                    points=v["gets"], buttons=[LC.btn_url("ดูและยืนยัน", v["url"], True), LC._btn("ถามผู้ดูแล", LC._pb("ถามผู้ดูแล", f"qt:ask:{v['id']}"))],
                    text=LC.alt("ใบเสนอราคา", v["domain"], f"งวดแรก {LC.baht(v['first'])}", f"ใช้ได้ถึง {v['until']}" if v["until"] else ""))


def _short(title: str, body: str, v: dict, button: dict) -> dict:
    return LC.event("ใบเสนอราคา", title, who=v["domain"], body=body, buttons=[button], text=LC.alt("ใบเสนอราคา", title, v["domain"]))


def unopened_card(v: dict) -> dict:
    return _short("ใบเสนอราคายังรออยู่ครับ", "มีคำถามพิมพ์มาในแชตนี้ได้เลย", v, LC.btn_url("ดูใบเสนอราคา", v["url"], True))


def expiring_card(v: dict) -> dict:
    return LC.event("ใบเสนอราคา", "ใบเสนอราคาใกล้หมดอายุ", who=v["domain"], big=v["until"], big_sub="ราคานี้ยืนได้ถึงวันนั้น", buttons=[LC.btn_url("ดูใบเสนอราคา", v["url"], True)],
                    text=LC.alt("ใบเสนอราคา", f"หมดอายุ {v['until']}", v["domain"]))


def expired_card(v: dict) -> dict:
    return _short("ใบเสนอราคาหมดอายุแล้ว", "ถ้ายังสนใจ กดขอใบใหม่ได้เลย", v, LC._btn("ขอใบใหม่", LC._pb("ขอใบใหม่", f"qt:new:{v['id']}"), True))


def pay_card(v: dict, qr: str, by_card: bool, promptpay: bool = True) -> dict:
    btns = ([LC.btn_url("จ่ายด้วยบัตร", _at(v["url"], "card"), True)] if by_card else []) + [LC.btn_url("แนบสลิป", _at(v["url"], "slip"), not by_card)]
    note = ("สแกน QR ด้วยแอปธนาคาร แล้วกดแนบสลิป" + (" หรือจ่ายด้วยบัตร ไม่ต้องแนบสลิป" if by_card else "")) if promptpay else "โอนแล้วกดแนบสลิป" + (" หรือจ่ายด้วยบัตรได้เลย" if by_card else "")
    return LC.money("ชำระเงิน", "เหลือชำระงวดแรก", v["first"], label="ยอดที่ต้องชำระ" + (" (รวม VAT)" if v["vat"] else ""), due=v["domain"], image=qr if promptpay else "",
                    rows=[("เลขที่", v["number"]), ("แพ็กเกจ", v["plan"])], note=note, buttons=btns, text=LC.alt("ชำระเงิน", f"งวดแรก {LC.baht(v['first'])}", v["domain"]))


def claimed_card(v: dict, slip: bool) -> dict:
    return LC.event("ชำระเงิน", "ได้รับสลิปแล้ว" if slip else "ได้รับแจ้งชำระแล้ว", tone="blue", who=v["domain"], body=f"ทีมตรวจยอดภายใน {SLIP_SLA} เสร็จแล้วแจ้งในแชตนี้ทันที",
                    rows=[("ยอด", LC.baht(v["first"])), ("เลขที่", v["number"])])


def rejected_card(v: dict, reason: str) -> dict:
    return LC.event("ชำระเงิน", "สลิปยังไม่ผ่าน", who=v["domain"], big=reason, body="แนบสลิปใหม่ได้เลย ถ้าโอนแล้วและคิดว่าผิดพลาด พิมพ์บอกในแชตนี้",
                    rows=[("ยอดที่ต้องชำระ", LC.baht(v["first"])), ("เลขที่", v["number"])], buttons=[LC.btn_url("แนบสลิปใหม่", _at(v["url"], "slip"), True),
                                                                                   LC._btn("ถามผู้ดูแล", LC._pb("ถามผู้ดูแล", f"qt:ask:{v['id']}"))], text=LC.alt("ชำระเงิน", "สลิปยังไม่ผ่าน", reason))


# ---------------------------------------------------------------- การ์ด: เริ่มงาน
def onboarding(brand) -> int:
    """ขั้นที่ต้องทำตอนนี้ใน STEPS (1 = ติดตั้ง 2 = เชื่อมเพจ 3 = งานชิ้นแรก 4 = ครบ)"""
    from . import success
    if not success.installed(brand)[0]:
        return 1
    if not _pages(brand["id"]):
        return 2
    return 4 if success.content_counts(brand["id"])["published"] else 3


def _pages(brand_id: int) -> bool:
    return any(r["status"] == "active" for r in db.list_brand_channels(brand_id))


def enter_url(path: str) -> str:
    """ลิงก์จากการ์ด: เข้าระบบด้วย LINE แล้วไปหน้านั้นเลย · LINE Login ปิด = หน้านั้นตรง ๆ (ต้องเข้าด้วยอีเมล)"""
    from urllib.parse import quote
    from . import line_login, site_url
    base = site_url.base().rstrip("/")
    return LC.open_url(f"{base}/auth/line/app?next={quote(path, safe='/')}" if line_login.on() else base + path)


def _task(at: int, domain: str) -> str:
    from . import pipeline
    if at == 1 and pipeline._delivery_on():
        return "กรอกข้อมูลเริ่มงานครั้งเดียว ราว 1 นาที แล้วทีมจะร่างแผนให้คุณอนุมัติ"
    return {1: f"ติดตั้งตัวเชื่อมบน {domain} ส่งชุดติดตั้งให้คนดูแลเว็บได้เลย ใช้เวลาราว 15 นาที", 2: "เชื่อมเพจของธุรกิจ เพื่อให้โพสต์ที่คุณอนุมัติออกอัตโนมัติ",
            3: "ทีมกำลังเตรียมงานชิ้นแรก พร้อมแล้วจะแจ้งในแชตนี้"}.get(at, "")


def welcome_card(domain: str, at: int, owner: str, url: str, task: str, login: str) -> dict:
    """login = บอกวิธีเข้าระบบ"""
    return LC.progress("ยินดีต้อนรับ", "ยินดีต้อนรับสู่เจอ.AI", STEPS, at, who=domain, task=task, rows=[("ผู้ดูแลของคุณ", owner), ("เข้าระบบ", login)], tone="green",
                       buttons=[LC.btn_url("เข้าแดชบอร์ด", url, True, "green")], text=LC.alt("ยินดีต้อนรับ", f"{domain} พร้อมเริ่มงานแล้ว"))


def upgraded_card(domain: str, plan: str, cycle: str, url: str) -> dict:
    return LC.event("แพ็กเกจ", "เปลี่ยนแพ็กเกจเรียบร้อยแล้ว", tone="green", who=domain, body="ใช้งานได้ทันที และหยุดเก็บเงินแผนเดิมให้แล้ว", rows=[("แพ็กเกจ", plan), ("รอบชำระ", cycle)],
                    buttons=[LC.btn_url("เข้าแดชบอร์ด", url, True, "green")])


def receipt_card(number: str, total: float, period: str, url: str) -> dict:
    return LC.money("ใบเสร็จ", "ได้รับเงินแล้ว ขอบคุณครับ", total, label="ยอดที่ได้รับ", rows=[("เลขที่", number), ("รอบบริการ", period)], tone="green",
                    buttons=[LC.btn_url("ดาวน์โหลดใบเสร็จ", url, True, "green")], text=LC.alt("ใบเสร็จ", number, LC.baht(total)))


def install_card(domain: str, url: str) -> dict:
    return LC.progress("เริ่มงาน", "เหลืออีก 1 ขั้น: ติดตั้งตัวเชื่อม", STEPS, 1, who=domain, task="ถ้ายังไม่ติดตั้ง งานที่เราเขียนจะยังไม่ขึ้นบนเว็บของคุณ ทำครั้งเดียว ราว 15 นาที หรือส่งหน้านี้ให้คนดูแลเว็บ",
                       buttons=[LC.btn_url("ดูวิธีติดตั้ง", url, True)], text=LC.alt("เริ่มงาน", "เหลือติดตั้งตัวเชื่อม", domain))


def draft_card(domain: str, title: str, n: int, url: str) -> dict:
    return LC.event("ร่างรอตรวจ", "งานชิ้นแรกรอคุณตรวจ", who=domain, big=title, big_sub=f"มีร่างรอตรวจ {n} ชิ้น" if n > 1 else "", body="อ่านแล้วกดเผยแพร่ หรือแก้ได้ในหน้าเดียวกัน",
                    buttons=[LC.btn_url("ตรวจร่าง", url, True)], text=LC.alt("ร่างรอตรวจ", title, domain))


def published_card(domain: str, title: str, url: str) -> dict:
    return LC.event("ข่าวดี", "งานชิ้นแรกเผยแพร่แล้ว", tone="green", who=domain, big=title, body="จากนี้ระบบจะวัดว่า AI เริ่มพูดถึงคุณหรือยัง แล้วสรุปให้ในรายงานประจำเดือน",
                    buttons=[LC.btn_url("ดูงาน", url, True, "green")], text=LC.alt("ข่าวดี", "งานชิ้นแรกเผยแพร่แล้ว", domain))


# ---------------------------------------------------------------- จุดที่ระบบหลักเรียก
@_safe
def quote_sent(q, lead, revised: bool = False) -> bool:
    return _push(lead, [quote_card(quote_view(q, lead), revised)], f"ใบเสนอราคา {q['number']}")


@_safe
def accepted(qid: int) -> bool:
    """ลูกค้ายืนยันรับข้อเสนอ → การ์ดชำระเงิน + แจ้งตัวแทน"""
    from . import main, pipeline, quotes as Q, stripe_pay
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"])
    _tell_agent(lead, "ลูกค้ายอมรับใบเสนอราคา", f"✅ {lead['domain']} ยอมรับใบเสนอราคา {q['number']} แล้ว รอยืนยันการชำระ", "รอลูกค้าชำระงวดแรก", Q.payable(q), "green")
    pp = bool(main._promptpay_config()[0])
    by_card = stripe_pay.available() and (not Q.is_catalog(q) or stripe_pay.catalog_ready())
    qr = f"{pipeline.quote_url(q)}/qr.png?a={Q.payable(q):.2f}"
    return _push(lead, [pay_card(quote_view(q, lead), qr, by_card, pp)], "ขั้นตอนชำระเงิน")


@_safe
def claimed(qid: int) -> bool:
    from . import quotes as Q
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"])
    slip = bool(q["slip_path"])
    _tell_agent(lead, "ลูกค้าแนบสลิปแล้ว" if slip else "ลูกค้าแจ้งชำระแล้ว", f"💳 {lead['domain']} {'แนบสลิป' if slip else 'แจ้งชำระ'}แล้ว ({q['number']}) ทีมกำลังตรวจยอด", "ทีมกำลังตรวจยอด", Q.payable(q), "blue")
    return _push(lead, [claimed_card(quote_view(q, lead), slip)], "ได้รับสลิป")


@_safe
def rejected(q, reason: str) -> bool:
    lead = db.get_lead(q["lead_id"])
    _tell_agent(lead, "สลิปของลูกค้ายังไม่ผ่าน", f"⚠️ สลิปของ {lead['domain']} ยังไม่ผ่าน ({q['number']}): {reason}", reason, None, "orange")
    return _push(lead, [rejected_card(quote_view(q, lead), reason)], "สลิปไม่ผ่าน")


@_safe
def paid(qid: int, created: bool, upgrade: bool) -> bool:
    """ยืนยันยอดแล้ว: ผูก LINE กับบัญชีใหม่ → ยินดีต้อนรับ + ใบเสร็จ (ส่งครั้งเดียว นับ 1 ข้อความ) · แจ้งตัวแทนและหัวหน้าทีม"""
    from . import line_login, mailer, pipeline, quotes as Q, site_url
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"])
    if not _claim(f"paid:{qid}", lead["id"], "paid"):
        return False
    uid = uid_of(lead)
    if uid and created and line_login.UID.fullmatch(uid):
        db.link_tenant_line(q["tenant_id"], uid, "paid")
    try:
        _tell_sellers(q, lead, upgrade)
    except Exception as e:
        print(f"deal-line · แจ้งทีมขายไม่สำเร็จ: {type(e).__name__}")
    brand, linked = db.get_brand(q["brand_id"]), uid in db.tenant_line_uids(q["tenant_id"])
    path = "/app/delivery" if pipeline._delivery_on() and not upgrade else f"/brands/{q['brand_id']}"
    url = enter_url(path) if linked else LC.open_url(site_url.base().rstrip("/") + "/login")
    if upgrade:
        cards = [upgraded_card(lead["domain"], Q.label_of(q), Q.cycle_label(q), url)]
    else:
        at = onboarding(brand)
        t = db.get_tenant(q["tenant_id"])
        how = "กดปุ่มแล้วเข้าด้วย LINE" if linked and line_login.on() else "รหัสอยู่ในอีเมล" if created and mailer.is_deliverable(t["email"]) else "ใช้บัญชีเดิม" if not created else "ทีมจะส่งรหัสให้"
        cards = [welcome_card(lead["domain"], at, owner_name(lead), url, _task(at, lead["domain"]), how)]
    with db.get_conn() as c:
        doc = c.execute(db.q("SELECT * FROM acct_docs WHERE kind='receipt' AND quote_id=? AND status<>'void' ORDER BY id DESC LIMIT 1"), (qid,)).fetchone()
    if doc and _claim(f"receipt:{doc['id']}", lead["id"], "receipt"):
        cards.append(_receipt(doc))
    return _push(lead, cards, "อัปเกรดแล้ว" if upgrade else "ยินดีต้อนรับ")


def _receipt(doc) -> dict:
    from . import accounting
    a, b = _day(doc["period_start"]), _day(doc["period_end"])
    return receipt_card(doc["number"], doc["total"], f"{a} - {b}" if a and b else "", LC.open_url(accounting.doc_url(doc)))


@_safe
def receipt(doc) -> bool:
    """ใบเสร็จงวดถัดไป (งวดแรกไปพร้อมการ์ดยินดีต้อนรับ)"""
    lead = db.get_lead(doc["lead_id"]) if doc["lead_id"] else None
    return bool(lead and _claim(f"receipt:{doc['id']}", lead["id"], "receipt") and _push(lead, [_receipt(doc)], f"ใบเสร็จ {doc['number']}"))


# ---------------------------------------------------------------- ฝั่งทีมขาย
def _tell_agent(lead, title: str, text: str, body: str, amount, tone: str) -> bool:
    from . import agents as A, agent_line as L
    p = _agent(lead)
    if p is None or not A.on():
        return False
    A._notify_agent(p, text, subject=f"เจอ.AI: {title}", anchor=f"lead{lead['id']}",
                    card=lambda: LC.event("ดีลของคุณ", title, tone=tone, who=lead["domain"], big=LC.baht(amount) if amount else "", body=body, text=LC.alt("ดีลของคุณ", title, lead["domain"]),
                                          buttons=[L.link(p, "เปิดดีล", f"#lead{lead['id']}", True, tone)]))
    return True


def _tell_sellers(q, lead, upgrade: bool) -> None:
    from . import agents as A, agent_line as L, quotes as Q
    p = _agent(lead)
    if p is None or not A.on():
        return
    if not A.closing_for(p):                                 # แบบปิดการขายเองได้การ์ดใบส่งต่ออยู่แล้ว (agent_handoff)
        _tell_agent(lead, "ลูกค้าจ่ายแล้ว", f"🎉 {lead['domain']} จ่ายแล้ว (ใบ {q['number']}) ทีมกำลังเริ่มงานให้ลูกค้า", "ทีมเริ่มงานให้ลูกค้าแล้ว ค่าคอมขึ้นในหน้ารายได้", Q.payable(q), "green")
    tl = db.get_partner(_g(p, "team_lead_id")) if _g(p, "team_lead_id") else None
    if upgrade or tl is None or not A.is_agent(tl) or tl["status"] != "active" or tl["id"] == p["id"]:
        return
    amt = next((x["amount"] for x in A.lines(tl["id"], level=2) if x["lead_id"] == lead["id"] and x["status"] != "void"), 0)
    text = f"🎉 {A.name_of(p)} ปิดการขายได้ 1 ราย" + (f" · ค่าคอมขั้นที่ 2 ของคุณ {LC.baht(amt)}" if amt else "")          # ไม่บอกชื่อลูกค้า (PDPA)
    A._notify_agent(tl, text, subject="เจอ.AI: ลูกทีมปิดการขายได้", anchor="team",
                    card=lambda: LC.event("ทีมของคุณ", f"{A.name_of(p)} ปิดการขายได้ 1 ราย", tone="green", big=LC.baht(amt) if amt else "", big_sub="ค่าคอมขั้นที่ 2 ของคุณ รอพ้นช่วงคืนเงิน" if amt else "",
                                          body="ทักไปยินดีกับลูกทีมได้เลย", buttons=[L.link(tl, "ดูทีม", "#team", True, "green")]))


# ---------------------------------------------------------------- ปุ่มในแชต
def postback(uid: str, data: str, token: str | None) -> str:
    from . import line_oa, pipeline
    m = _DATA.fullmatch(data or "")
    q = db.get_quote(int(m.group(2))) if m and on() else None
    lead = db.get_lead(q["lead_id"]) if q else None
    if not lead or not uid or lead["line_user_id"] != uid:
        return "postback_ignored"
    ask, who = m.group(1) == "ask", owner_name(lead)
    if not ask and q["status"] in ("accepted", "claimed", "paid"):
        line_oa.reply_result(token, "ใบนี้ยืนยันไปแล้วครับ", "มีคำถามพิมพ์มาในแชตนี้ได้เลย", "blue")
        return "quote_active"
    if _claim(f"{m.group(1)}:{q['id']}" + (f":{db.now()[:10]}" if ask else ""), lead["id"], m.group(1)):          # กดซ้ำไม่แจ้งซ้ำ
        what = "มีคำถามเรื่องใบเสนอราคา" if ask else "ขอใบเสนอราคาใหม่"
        db.add_lead_event(lead["id"], "wants_call", f"ลูกค้า{what} {q['number']} (LINE)", "customer")
        if not _tell_agent(lead, f"ลูกค้า{what}", f"💬 {lead['domain']} {what} {q['number']}", "ติดต่อกลับภายใน 1 วันทำการ", None, "orange"):
            pipeline.alert_admins(f"💬 {lead['domain']} {what} {q['number']}", f"/admin/leads/{lead['id']}", "lead", subject=f"{lead['domain']} {what}")
        elif not ask:
            db.notify_admins(f"💬 {lead['domain']} {what} {q['number']} (แจ้งตัวแทนแล้ว)", f"/admin/leads/{lead['id']}", "lead")
    line_oa.reply_result(token, f"แจ้ง{who}แล้วครับ", ("พิมพ์คำถามไว้ในแชตนี้ได้เลย " if ask else "") + "จะติดต่อกลับภายใน 1 วันทำการ")
    return "quote_ask" if ask else "quote_new"


# ---------------------------------------------------------------- ตัวเตือน (เรียกได้ทุกนาที)
def _tick(now: dt.datetime, key: str = "line_deal_tick") -> bool:
    slot = f"{now:%Y-%m-%dT%H}:{now.minute // TICK_MIN}"
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO settings(key,val) VALUES(?,?) ON CONFLICT DO NOTHING"), (key, ""))
        return (c.execute(db.q("UPDATE settings SET val=? WHERE key=? AND val<>?"), (slot, key, slot)).rowcount or 0) == 1


def run(now: dt.datetime | None = None, force: bool = False) -> dict:
    now, res = now or dt.datetime.now(), {}
    if not on() or now.hour not in HOURS or not (force or _tick(now)):
        return res
    since = _since()
    with db.get_conn() as c:
        qs = c.execute(db.q("SELECT * FROM quotes WHERE status IN ('sent','viewed') AND sent_at>=? ORDER BY id"), (since,)).fetchall()
        ps = c.execute(db.q("SELECT * FROM quotes WHERE status='paid' AND paid_at>=? AND brand_id IS NOT NULL ORDER BY id DESC"), (since,)).fetchall()
    seen: set[int] = set()
    for q in qs:
        _step(res, _quote_step, q, now)
    for q in ps:
        if q["brand_id"] not in seen:
            seen.add(q["brand_id"])
            _step(res, _customer_step, q, now)
    return res


def _step(res: dict, fn, q, now: dt.datetime) -> None:
    try:                                                     # รายหนึ่งล้มไม่ทำให้รายอื่นหยุด
        k = fn(q, now)
    except Exception as e:
        print(f"deal-line · {fn.__name__} ใบ {q['id']} ล้ม: {type(e).__name__}: {str(e)[:120]}")
        k = "error"
    if k:
        res[k] = res.get(k, 0) + 1


def _quote_step(q, now: dt.datetime) -> str:
    lead = db.get_lead(q["lead_id"])
    uid = uid_of(lead)
    if not uid or lead["status"] in ("lost", "won") or db.line_last_in(uid) >= q["sent_at"]:          # คุยกันอยู่แล้ว = คนดูแลต่อเอง
        return ""
    v = lambda: quote_view(q, lead)
    try:
        left = (dt.date.fromisoformat(q["valid_until"][:10]) - now.date()).days
    except (TypeError, ValueError):
        left = 99
    if left < 0:
        return "expired" if left >= -3 and _nudge(f"q{q['id']}:expired:{q['valid_until']}", lead, lambda: expired_card(v()), "ใบเสนอราคาหมดอายุ", now) else ""
    if left <= 3:
        return "expiring" if _nudge(f"q{q['id']}:expiring:{q['valid_until']}", lead, lambda: expiring_card(v()), "ใบเสนอราคาใกล้หมดอายุ", now) else ""
    if q["status"] == "sent" and now - dt.datetime.fromisoformat(q["sent_at"][:19]) >= dt.timedelta(days=2):
        return "unopened" if _nudge(f"q{q['id']}:unopened:{q['sent_at']}", lead, lambda: unopened_card(v()), "ยังไม่เปิดใบเสนอราคา", now) else ""
    return ""


def _customer_step(q, now: dt.datetime) -> str:
    from . import connect_link, geo_content, social_connect, success
    lead, brand, tenant = db.get_lead(q["lead_id"]), db.get_brand(q["brand_id"]), db.get_tenant(q["tenant_id"] or 0)
    if not (lead and brand and tenant) or tenant["disabled"] or tenant["plan"] == "free":
        return ""
    bid, dom, days = brand["id"], lead["domain"], (now - dt.datetime.fromisoformat(q["paid_at"][:19])).days
    items = db.list_content(bid)
    pub = [x for x in items if x["status"] == "published"]
    fresh = lambda x: (_g(x, "published_at") or x["created_at"] or "") >= q["paid_at"]
    if pub and all(fresh(x) for x in pub):                   # ลูกค้าเดิมที่มีงานเผยแพร่ก่อนจ่ายใบนี้ = ไม่ใช่ชิ้นแรก
        x = min(pub, key=lambda x: x["id"])
        url = x["wp_link"] or f"{geo_content._site_url(brand)}/geo/{x['id']}"
        if uid_of(lead) and _claim(f"b{bid}:published", lead["id"], "published"):
            return "published" if _push(lead, [published_card(dom, x["title"] or "งานชิ้นแรก", LC.open_url(url))], "งานชิ้นแรกเผยแพร่") else ""
    drafts = [x for x in items if x["status"] == "draft"]
    if drafts and not pub and _nudge(f"b{bid}:draft", lead, lambda: draft_card(dom, drafts[-1]["title"] or "ร่างแรก", len(drafts), enter_url(f"/brands/{bid}/content")), "ร่างรอตรวจ", now):
        return "draft"
    ok = success.installed(brand)[0]
    if not ok and 3 <= days <= 30 and not (_done(f"b{bid}:install") and _done(f"b{bid}:install7")):
        hc = db.last_health_check(bid)
        if not hc or (hc["checked_at"] or "") < (now - dt.timedelta(hours=20)).isoformat(timespec="seconds"):
            success._health(bid)                             # ตรวจล่าสุดก่อนทวง ไม่ทวงคนที่ติดตั้งแล้ว
            ok = success.installed(brand)[0]
    if not ok:
        if days >= 7 and days <= 30 and _agent(lead) is not None and _claim(f"b{bid}:install7", lead["id"], "install7"):
            _tell_agent(lead, "ลูกค้ายังไม่ติดตั้งตัวเชื่อม", f"⏳ {dom} ยังไม่ติดตั้งตัวเชื่อม {days} วันแล้ว ช่วยโทรถามได้ไหม", f"ครบ {days} วันแล้ว ช่วยโทรถามว่าติดตรงไหน", None, "orange")
        if 3 <= days <= 14 and _nudge(f"b{bid}:install", lead, lambda: install_card(dom, enter_url(f"/brands/{bid}/assets")), "ยังไม่ติดตั้ง", now):
            return "install"
        return ""
    if days <= 30 and not _pages(bid) and any(social_connect.available().values()) and not _done(f"b{bid}:connect") and uid_of(lead) and _room(lead["id"], now) \
            and not db.connect_links_of_brand(bid, 1) and _claim(f"b{bid}:connect", lead["id"], "เชื่อมเพจ", True, now):          # เคยมีคนส่งลิงก์แล้ว = ไม่ส่งทับ
        return "connect" if connect_link.send(bid, "ระบบ").get("sent") else ""
    return ""


# ---------------------------------------------------------------- ตัวอย่างในแกลเลอรี (สมมติทั้งหมด)
def samples() -> list[tuple]:
    from . import site_url
    base = site_url.base().rstrip("/")
    u = LC.open_url(base + "/admin/line/cards")
    d, dom = dt.date.today() + dt.timedelta(days=14), "clinic-example.com"
    v = {"id": 0, "number": "Q0001", "domain": dom, "plan": "Pro", "month": 12900, "cycle": "รายเดือน", "first": 12900, "vat": 0, "until": _day(d.isoformat()), "url": u,
         "gets": ["บทความตอบคำถามลูกค้า 30 ชิ้นต่อเดือน", "วัดว่า AI พูดถึงคุณทุกสัปดาห์", "ข้อมูลร้านที่ Google และ AI อ่านเข้าใจ"]}
    t5 = {"task": _task(2, dom)}
    return [("deal_quote", "T4", "ใบเสนอราคา", "ส่งใบเสนอราคาถึงลูกค้า", quote_card(v)),
            ("deal_unopened", "T1", "ยังไม่เปิดใบเสนอราคา", "ส่งใบไปแล้ว 2 วันยังไม่เปิดดู", unopened_card(v)),
            ("deal_expiring", "T1", "ใบเสนอราคาใกล้หมดอายุ", "เหลือ 3 วันก่อนหมดอายุ", expiring_card(v)),
            ("deal_expired", "T1", "ใบเสนอราคาหมดอายุ", "หมดอายุแล้ว ให้กดขอใบใหม่", expired_card(v)),
            ("deal_pay", "T4", "ชำระงวดแรก", "ลูกค้ายืนยันแล้ว ยังไม่จ่าย (QR ตัวอย่าง จ่ายไม่ได้)", pay_card(v, f"{base}/q/{SAMPLE_QR}/qr.png", True)),
            ("deal_slip", "T1", "ได้รับสลิป", "ลูกค้าแนบสลิปแล้ว", claimed_card(v, True)),
            ("deal_slip_bad", "T1", "สลิปไม่ผ่าน", "ทีมกดสลิปไม่ผ่านพร้อมเหตุผล", rejected_card(v, REASONS[1])),
            ("deal_welcome", "T5", "ยินดีต้อนรับ", "ยืนยันยอดและเปิดบัญชีแล้ว", welcome_card(dom, 1, "คุณแอน ตัวอย่าง", u, "ติดตั้งตัวเชื่อมบนเว็บ ส่งชุดติดตั้งให้คนดูแลเว็บได้เลย ใช้เวลาราว 15 นาที", "กดปุ่มแล้วเข้าด้วย LINE")),
            ("deal_receipt", "T4", "ใบเสร็จพร้อมดาวน์โหลด", "ออกใบเสร็จแล้ว", receipt_card("RC0001", 12900, "", u)),
            ("deal_install", "T5", "ยังไม่ติดตั้งตัวเชื่อม", "วันที่ 3 หลังจ่าย", install_card(dom, u)),
            ("deal_draft", "T1", "ร่างแรกรอตรวจ", "งานชิ้นแรกร่างเสร็จ", draft_card(dom, "ฟอกสีฟันอยู่ได้นานแค่ไหน", 3, u)),
            ("deal_published", "T1", "งานชิ้นแรกเผยแพร่", "งานชิ้นแรกขึ้นเว็บแล้ว", published_card(dom, "ฟอกสีฟันอยู่ได้นานแค่ไหน", u)),
            ("deal_team", "T1", "ลูกทีมปิดการขายได้", "ส่งถึงหัวหน้าทีม ไม่บอกชื่อลูกค้า", LC.event("ทีมของคุณ", "คุณแอน ปิดการขายได้ 1 ราย", tone="green", big="฿645", big_sub="ค่าคอมขั้นที่ 2 ของคุณ รอพ้นช่วงคืนเงิน",
                                                                                                    body="ทักไปยินดีกับลูกทีมได้เลย", buttons=[LC.btn_url("ดูทีม", u, True, "green")]))]
