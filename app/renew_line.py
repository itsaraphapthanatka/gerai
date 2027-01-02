"""การ์ด LINE ช่วงใช้บริการ ต่ออายุ ค้างชำระ พักบริการ และหมดสัญญา (แผน LINE OA รอบ 6, flag line_renew)

- เรื่องเงินและสถานะบริการ (ใบแจ้งหนี้ ครบกำหนด ตัดบัตรไม่ผ่าน พัก เปิดคืน ยกเลิก หมด) ส่งทันทีที่เกิด · เรื่องตามรอบ (รอบบิลถัดไป สรุปสัปดาห์/ปี) ส่ง 09:00-20:00
- ข้อความทวง (ร่างค้าง ใกล้หมดบริการ ทดลองใช้) ใช้เพดานเดียวกับรอบ 5: วันละ 1 สัปดาห์ละ 3
- อีเมลเดิม (ใบแจ้งหนี้ เตือนชำระ ใบเสร็จ แจ้งต่ออายุรายปี) ส่งเหมือนเดิม · เรื่องที่ไม่เคยมีอีเมล (ตัดบัตรไม่ผ่าน พัก ยกเลิก หมด ทดลองใช้) เพิ่มอีเมลให้ทุกภาษา
- ระบบไม่พักบริการเอง ทีมเป็นคนกด (ยกเว้นบัตรที่ Stripe ลองตัดครบแล้ว ซึ่งเป็นพฤติกรรมเดิม)
วันที่ใช้ได้ถึง = accounting.paid_until · ทุก hook ห้ามทำให้งานหลักล้ม"""
from __future__ import annotations

import datetime as dt
import functools
import json
import re

from . import db, deal_line as D, line_cards as LC

FLAG = "line_renew"
HOURS = D.HOURS
CARD_DAYS = {"month": 3}                                     # แจ้งก่อนตัดบัตร/ครบกำหนด: รายเดือน 3 วัน นอกนั้น 7 วัน
AGENT_DAYS = {"month": 7, "year": 30}
YEAR_DAYS = 30
RECHECK_DAYS = 30
WHY = ("ราคา", "ยังไม่เห็นผล", "ทำเองได้", "อื่น ๆ")
_DATA = re.compile(r"bl:(ask|keep|back|recheck|why[1-4]):(\d{1,12})")
_g, _day = D._g, D._day


def flag_on() -> bool:
    from . import flags
    return flags.enabled(FLAG)


def on() -> bool:
    from . import line_oa
    return flag_on() and line_oa.available()


def switch(to: bool) -> None:
    from . import flags
    flags.set_enabled(FLAG, to)


def _safe(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k) if on() else False
        except Exception as e:
            print(f"renew-line · {fn.__name__} ล้ม: {type(e).__name__}: {str(e)[:120]}")
            return False
    return run


# ---------------------------------------------------------------- ลิงก์และอีเมล
def _base() -> str:
    from . import site_url
    return site_url.base().rstrip("/")


def _enter(q, lead, path: str) -> str:
    """LINE นี้ผูกกับบัญชีแล้ว = เข้าด้วย LINE ไปหน้านั้นเลย · ยังไม่ผูก = หน้าตรง ๆ (ให้เข้าด้วยอีเมล)"""
    uid = D.uid_of(lead)
    return D.enter_url(path) if uid and uid in db.tenant_line_uids(q["tenant_id"] or 0) else LC.open_url(_base() + path)


def _pb(label: str, act: str, qid: int, main: bool = False, tone: str = "orange") -> dict:
    return LC._btn(label, LC._pb(label, f"bl:{act}:{qid}"), main, LC.TONES[tone][0])


def _mail(tenant, lead, subject: str, body: str, path: str, **kw) -> bool:
    """อีเมล + กระดิ่งในแอป ภาษาของบัญชี · subject/body เป็นคีย์ภาษาไทยใน i18n/email.json"""
    import html as H
    from . import mailer, pipeline
    lang = db.customer_lang(lead, tenant)
    t, link = pipeline._tl(lang), _base() + path
    if isinstance(kw.get("date"), dt.date):
        d = kw["date"]
        kw["date"] = f"{d.day}/{d.month}/{d.year + 543}" if lang == "th" else d.isoformat()
    sub, txt = t(subject, **kw), t(body, **kw)
    db.add_notification(tenant["id"], sub, path, "payment")
    if not (mailer.config() and mailer.is_deliverable(tenant["email"])):
        return False
    mailer.send(tenant["email"], sub, mailer.wrap_html(sub, f"<p>{H.escape(txt)}</p><p><a href='{link}'>{H.escape(link)}</a></p>", lang=lang), text=f"{t('สวัสดีครับ')}\n\n{txt}\n\n{link}")
    return True


def _both(q, lead, card, what: str, mail: tuple | None = None, **kw) -> bool:
    """การ์ดก่อน แล้วอีเมลตาม (อีเมลล้มไม่กระทบการ์ด)"""
    sent = D._push(lead, [card], what)
    if mail:
        try:
            sent = _mail(db.get_tenant(q["tenant_id"]), lead, *mail, dom=lead["domain"], **kw) or sent
        except Exception as e:
            print(f"renew-line · อีเมล {what} ล้ม: {type(e).__name__}")
    return sent


# ---------------------------------------------------------------- การ์ด: บิลและต่ออายุ
STEP = {"new": ("ใบแจ้งหนี้รอบถัดไป", "orange", "สแกน QR ด้วยแอปธนาคาร แล้วกดแนบสลิป"), "soon": ("อีก 7 วันครบกำหนดชำระ", "orange", "จ่ายล่วงหน้าได้เลย บริการต่อเนื่องไม่สะดุด"),
        "d0": ("ครบกำหนดชำระวันนี้", "orange", "สแกน QR ด้วยแอปธนาคาร แล้วกดแนบสลิป"), "d3": ("เลยกำหนดชำระ {n} วัน", "orange", "งานยังเดินตามปกติ ถ้าโอนแล้วแนบสลิปได้เลย"),
        "d7": ("เลยกำหนดชำระ {n} วัน", "red", "ถ้าเลย 14 วัน ทีมอาจพักงานใหม่ไว้ก่อน ติดขัดเรื่องไหนบอกเราได้")}


def invoice_card(v: dict, step: str) -> dict:
    title, tone, note = STEP[step]
    title = title.format(n=v.get("over", 0))
    return LC.money("ใบแจ้งหนี้", title, v["total"], due=f"ครบกำหนด {v['due']}", image=v.get("qr", ""), rows=[("เว็บไซต์", v["domain"]), ("เลขที่", v["number"])], note=note, tone=tone,
                    buttons=[LC.btn_url("แนบสลิป", D._at(v["url"], "slip"), True, tone), LC.btn_url("ดูใบแจ้งหนี้", v["url"])], text=LC.alt("ใบแจ้งหนี้", title, LC.baht(v["total"]), v["domain"]))


def bill_rejected_card(v: dict, reason: str) -> dict:
    return LC.event("ใบแจ้งหนี้", "สลิปยังไม่ผ่าน", who=v["domain"], big=reason, body="แนบสลิปใหม่ได้เลย ถ้าโอนแล้วและคิดว่าผิดพลาด พิมพ์บอกในแชตนี้", rows=[("ยอดที่ต้องชำระ", LC.baht(v["total"])), ("เลขที่", v["number"])],
                    buttons=[LC.btn_url("แนบสลิปใหม่", D._at(v["url"], "slip"), True)], text=LC.alt("ใบแจ้งหนี้", "สลิปยังไม่ผ่าน", reason))


def upcoming_card(domain: str, amount: float, day: str, last4: str, url: str) -> dict:
    return LC.event("รอบบิลถัดไป", f"ตัดบัตรอัตโนมัติ {day}", tone="blue", who=domain, big=LC.baht(amount), big_sub=f"จากบัตรลงท้าย {last4}" if last4 else "จากบัตรที่ผูกไว้", body="ไม่ต้องทำอะไร ใบเสร็จจะส่งมาในแชตนี้",
                    buttons=[LC.btn_url("ดูบิล", url, True, "blue")], text=LC.alt("รอบบิลถัดไป", day, LC.baht(amount), domain))


def year_card(d: dict) -> dict:
    """สรุปผล 1 ปีก่อนต่ออายุ · ตัวเลขจากผลวัดจริง ไม่มีผลวัด = ใช้จำนวนงานที่เผยแพร่"""
    pts = [f"เผยแพร่งานแล้ว {d['published']} ชิ้น"] if d["last"] and d["published"] else []
    if d["last"] and d["first"] and d["first"]["at"] != d["last"]["at"]:
        pts.append(f"รอบแรก AI พูดถึง {d['first']['hits']} จาก {d['first']['asked']} ครั้ง")
    pts.append(f"รอบใหม่เริ่ม {d['renew']} ยอด {LC.baht(d['amount'])}" + (" ตัดบัตรอัตโนมัติ" if d["auto"] else ""))
    big = {"value": str(d["last"]["hits"]), "of": f"/{d['last']['asked']}", "unit": "ครั้งที่ AI พูดถึงคุณ"} if d["last"] else {"value": str(d["published"]), "unit": "งานที่เผยแพร่แล้ว"}
    main = LC.btn_url("ต่ออายุ", d["pay_url"], True) if d["pay_url"] else LC.btn_url("ดูผลงาน", d["url"], True)
    return LC.metric("สรุปก่อนต่ออายุ", d["domain"], points=pts, buttons=[main, _pb("คุยกับผู้ดูแล", "ask", d["id"])], text=LC.alt("สรุปก่อนต่ออายุ", d["domain"], f"รอบใหม่เริ่ม {d['renew']}"), **big)


def renewed_card(domain: str, amount: float, until: str, number: str, url: str, back: bool) -> dict:
    title = "เปิดบริการแล้ว" if back else "ต่ออายุแล้ว ขอบคุณครับ"
    return LC.money("ต่ออายุ", title, amount, label="ยอดที่ได้รับ", due=f"ใช้ได้ถึง {until}" if until else "", rows=[("เว็บไซต์", domain), ("ใบเสร็จ", number)], tone="green",
                    note="กลับมาทำงานต่อจากเดิมทันที" if back else "", buttons=[LC.btn_url("ดาวน์โหลดใบเสร็จ" if number else "เข้าแดชบอร์ด", url, True, "green")],
                    text=LC.alt("ต่ออายุ", title, domain, f"ใช้ได้ถึง {until}" if until else ""))


def failed_card(domain: str, amount: float, retry: str, url: str) -> dict:
    return LC.event("ชำระเงิน", "ตัดบัตรไม่ผ่าน", tone="red", who=domain, big=LC.baht(amount), body=(f"ระบบจะลองใหม่ {retry} " if retry else "") + "ถ้าบัตรหมดอายุหรือวงเงินไม่พอ เปลี่ยนบัตรได้เลย บริการยังใช้ได้ตามปกติ",
                    buttons=[LC.btn_url("อัปเดตบัตร", url, True, "red")], text=LC.alt("ชำระเงิน", "ตัดบัตรไม่ผ่าน", LC.baht(amount), domain))


def suspended_card(domain: str, amount, url: str, label: str, qid: int) -> dict:
    return LC.event("บริการ", "พักบริการไว้ก่อน", tone="red", who=domain, big=LC.baht(amount) if amount else "", big_sub="ยอดค้างชำระ" if amount else "", body="ยังไม่ได้รับค่าบริการรอบนี้ งานใหม่จึงหยุดไว้ก่อน ชำระแล้วเปิดให้ต่อทันที ข้อมูลเดิมอยู่ครบ",
                    buttons=[LC.btn_url(label, url, True, "red"), _pb("ถามผู้ดูแล", "ask", qid)], text=LC.alt("บริการ", "พักบริการไว้ก่อน", domain))


def cancelled_card(domain: str, until: str, keep: dict) -> dict:
    return LC.event("บริการ", "ยกเลิกการต่ออายุแล้ว", tone="blue", who=domain, big=until, big_sub="วันสุดท้ายที่ใช้ได้", body="ผลงานที่ทำไว้ยังอยู่บนเว็บของคุณ", buttons=[keep], text=LC.alt("บริการ", f"ใช้ได้ถึง {until}", domain))


def kept_card(domain: str, until: str) -> dict:
    return LC.event("บริการ", "ต่อบริการตามเดิมแล้ว", tone="green", who=domain, body="ขอบคุณที่อยู่ด้วยกันต่อ ไม่ต้องทำอะไรเพิ่ม", rows=[("รอบนี้ถึง", until)])


def ending_card(domain: str, until: str, left: int, keep: dict) -> dict:
    title = f"อีก {left} วันหมดบริการ" if left else "วันนี้ใช้บริการได้เป็นวันสุดท้าย"
    return LC.event("บริการ", title, who=domain, big=until, big_sub="วันสุดท้ายที่ใช้ได้", buttons=[keep], text=LC.alt("บริการ", title, domain))


def ended_card(domain: str, qid: int) -> dict:
    m = LC.event("บริการ", "หมดบริการแล้ว", tone="blue", who=domain, body="ผลงานที่ทำไว้ยังอยู่บนเว็บของคุณ กดตรวจซ้ำฟรี แล้วอีก 30 วันเราจะส่งผลเทียบให้\nช่วยบอกเหตุผลที่เลิกใช้จากปุ่มด้านล่างแชตได้ไหม",
                 buttons=[_pb("ต่อบริการ", "back", qid, True, "blue"), _pb("ตรวจซ้ำฟรี", "recheck", qid)], text=LC.alt("บริการ", "หมดบริการแล้ว", domain))
    m["quickReply"] = {"items": [{"type": "action", "action": {"type": "postback", "label": w, "data": f"bl:why{i + 1}:{qid}", "displayText": w}} for i, w in enumerate(WHY)]}
    return m


def recheck_card(domain: str, ok: int, n: int, before: int | None, url: str, qid: int) -> dict:
    pts = [f"ครั้งก่อนผ่าน {before} ข้อ" + (" เท่าเดิม" if before == ok else f" ตอนนี้{'ดีขึ้น' if ok > before else 'ลดลง'} {abs(ok - before)} ข้อ")] if before is not None else []
    return LC.metric("ผลตรวจซ้ำ", f"{domain} หลังหมดบริการ 30 วัน", str(ok), of=f"/{n}", unit="ข้อผ่าน", pct=round(ok * 100 / n) if n else None, points=pts,
                     buttons=[LC.btn_url("ดูผลตรวจ", url, True), _pb("ต่อบริการ", "back", qid)], text=LC.alt("ผลตรวจซ้ำ", domain, f"ผ่าน {ok} จาก {n}"))


# ---------------------------------------------------------------- การ์ด: ระหว่างใช้บริการและทดลองใช้
def week_card(d: dict) -> dict:
    pts = ([f"เผยแพร่ {d['new']} ชิ้นในสัปดาห์นี้"] if d["new"] and d["last"] else []) + ([f"ร่างรอคุณตรวจ {d['drafts']} ชิ้น"] if d["drafts"] else [])
    if d["last"] and d["prev"]:
        pts.insert(0, f"รอบก่อน {d['prev']['hits']} จาก {d['prev']['asked']} ครั้ง")
    big = {"value": str(d["last"]["hits"]), "of": f"/{d['last']['asked']}", "unit": "ครั้งที่ AI พูดถึงคุณ"} if d["last"] else {"value": str(d["new"]), "unit": "งานเผยแพร่สัปดาห์นี้"}
    return LC.metric("สรุปสัปดาห์นี้", d["domain"], points=pts, buttons=[LC.btn_url("ดูรายงาน", d["url"], True)] + ([LC.btn_url("ตรวจร่าง", d["drafts_url"])] if d["drafts"] else []), **big)


def drafts_card(domain: str, title: str, n: int, days: int, url: str) -> dict:
    return LC.event("ร่างรอตรวจ", f"มีร่างรอคุณตรวจ {n} ชิ้น", who=domain, big=title, big_sub=f"รอมา {days} วัน", body="ตรวจแล้วกดเผยแพร่ได้เลย", buttons=[LC.btn_url("ตรวจร่าง", url, True)],
                    text=LC.alt("ร่างรอตรวจ", f"{n} ชิ้น", domain))


def trial_card(left: int, end: str, url: str) -> dict:
    title = f"ทดลองใช้เหลือ {left} วัน" if left else "หมดช่วงทดลองใช้แล้ว"
    return LC.event("ทดลองใช้", title, big=end, big_sub="วันสุดท้ายที่ใช้ฟรี", body="เลือกแพ็กเกจเพื่อใช้ต่อ ข้อมูลและงานเดิมอยู่ครบ", buttons=[LC.btn_url("เลือกแพ็กเกจ", url, True)])


# ---------------------------------------------------------------- ข้อมูลประกอบ
def _inv(inv, lead, today: dt.date | None = None) -> dict:
    from . import accounting as A, main
    url, due = A.doc_url(inv), A._date(inv["due_date"])
    return {"domain": lead["domain"], "number": inv["number"], "total": inv["total"], "due": _day(inv["due_date"]), "url": LC.open_url(url), "over": max(0, ((today or dt.date.today()) - due).days) if due else 0,
            "qr": f"{url}/qr.png?a={inv['total']:.2f}" if main._promptpay_config()[0] else ""}


def _open_invoice(q):
    rows = [i for i in db.list_acct_docs("invoice", lead_id=q["lead_id"], limit=100) if i["quote_id"] == q["id"] and i["status"] in ("open", "claimed")]
    return min(rows, key=lambda i: i["due_date"] or "", default=None)


def _keep(q, lead) -> dict:
    """ปุ่มเปลี่ยนใจ: บัตร = หน้าจัดการของ Stripe · PromptPay = กดแล้วต่อให้เลย"""
    return LC.btn_url("เปลี่ยนใจ ต่อบริการ", _enter(q, lead, "/account/billing"), True) if q["paid_via"] == "stripe" else _pb("เปลี่ยนใจ ต่อบริการ", "keep", q["id"], True)


def _series(brand_id: int) -> list[dict]:
    from . import results
    return [s for s in results.visibility(brand_id)["series"] if s["asked"]]


# ---------------------------------------------------------------- จุดที่ระบบหลักเรียก
@_safe
def invoice_sent(inv, step: str = "new", today: dt.date | None = None) -> bool:
    """ออกใบแจ้งหนี้ (new) · เตือนวันครบกำหนด/เลย 3/เลย 7 วัน (d0 d3 d7) ต่อจากอีเมลเดิม"""
    lead = db.get_lead(inv["lead_id"])
    if not D._claim(f"inv:{inv['id']}:{step}", lead["id"], "invoice"):
        return False
    v = _inv(inv, lead, today)
    if step in ("d3", "d7"):
        D._tell_agent(lead, f"ลูกค้าค้างชำระ {v['over']} วัน", f"⏳ {lead['domain']} ค้างชำระ {v['over']} วัน ({inv['number']}) ช่วยทักเตือนอย่างสุภาพ", "ช่วยทักเตือนอย่างสุภาพ ถ้าลูกค้าติดขัดให้แจ้งทีม", inv["total"], "orange")
    return D._push(lead, [invoice_card(v, step)], f"ใบแจ้งหนี้ {inv['number']}")


@_safe
def bill_claimed(inv) -> bool:
    lead = db.get_lead(inv["lead_id"])
    return D._push(lead, [D.claimed_card({"domain": lead["domain"], "first": inv["total"], "number": inv["number"]}, bool(inv["slip_path"]))], "ได้รับสลิป")


@_safe
def bill_rejected(inv, reason: str) -> bool:
    lead = db.get_lead(inv["lead_id"])
    return D._push(lead, [bill_rejected_card(_inv(inv, lead), reason)], "สลิปไม่ผ่าน")


@_safe
def renewed(q, amount: float, doc=None, back: bool = False, ref: str = "") -> bool:
    """จ่ายรอบถัดไปแล้ว · back = เคยพักบริการ จ่ายแล้วเปิดคืน"""
    from . import accounting as A
    lead = db.get_lead(q["lead_id"])
    if not D._claim(f"receipt:{doc['id']}" if doc else f"renewed:{q['id']}:{ref}", lead["id"], "renewed"):
        return False
    if back:
        D._tell_agent(lead, "ลูกค้าจ่ายแล้ว เปิดบริการคืน", f"✅ {lead['domain']} จ่ายค่าบริการแล้ว เปิดบริการคืนให้แล้ว", "บริการกลับมาเดินตามปกติ", amount, "green")
    until = A.paid_until(q)
    return D._push(lead, [renewed_card(lead["domain"], amount, _day(until.isoformat()) if until else "", doc["number"] if doc else "",
                                       LC.open_url(A.doc_url(doc)) if doc else _enter(q, lead, f"/brands/{q['brand_id']}"), back)], "เปิดบริการแล้ว" if back else "ต่ออายุแล้ว")


@_safe
def card_failed(q, obj: dict) -> bool:
    """Stripe ตัดบัตรไม่ผ่านและจะลองใหม่ (ลองครบแล้ว = suspended)"""
    lead, nxt = db.get_lead(q["lead_id"]), obj.get("next_payment_attempt")
    if not D._claim(f"fail:{obj.get('id')}:{obj.get('attempt_count') or nxt or 1}", lead["id"], "card_failed"):
        return False
    amt, day = round(int(obj.get("amount_due") or 0) / 100, 2), dt.date.fromtimestamp(int(nxt)) if nxt else None
    D._tell_agent(lead, "ลูกค้าตัดบัตรไม่ผ่าน", f"⚠️ {lead['domain']} ตัดบัตรไม่ผ่าน ช่วยทักให้อัปเดตบัตร", "ช่วยทักให้อัปเดตบัตร ลูกค้าได้ลิงก์ในแชตแล้ว", amt or None, "orange")
    from . import quotes as Q
    card = failed_card(lead["domain"], amt or Q.payable_period(q), _day(day.isoformat()) if day else "", _enter(q, lead, "/account/billing"))
    body = "เราตัดบัตรค่าบริการของ {dom} ไม่ผ่าน ระบบจะลองใหม่วันที่ {date} ถ้าบัตรหมดอายุหรือวงเงินไม่พอ เปลี่ยนบัตรได้ที่ลิงก์นี้" if day else "เราตัดบัตรค่าบริการของ {dom} ไม่ผ่าน ถ้าบัตรหมดอายุหรือวงเงินไม่พอ เปลี่ยนบัตรได้ที่ลิงก์นี้"
    return _both(q, lead, card, "ตัดบัตรไม่ผ่าน", ("ตัดบัตรไม่ผ่าน: {dom}", body, "/account/billing"), **({"date": day} if day else {}))


@_safe
def suspended(q) -> bool:
    """เรียกเฉพาะตอนแผนเปลี่ยนจากใช้งานเป็นพัก"""
    from . import accounting as A
    lead, inv, card = db.get_lead(q["lead_id"]), _open_invoice(q), q["paid_via"] == "stripe"
    D._tell_agent(lead, "ลูกค้าถูกพักบริการ", f"⛔ {lead['domain']} ถูกพักบริการเพราะค้างชำระ ค่าคอมงวดถัดไปจะหยุดจนกว่าลูกค้าจะชำระ", "ค่าคอมงวดถัดไปจะหยุดจนกว่าลูกค้าจะชำระ", inv["total"] if inv else None, "red")
    path = "/account/billing" if card or not inv else f"/bill/{inv['token']}"
    url = LC.open_url(A.doc_url(inv)) if inv and not card else _enter(q, lead, path)
    return _both(q, lead, suspended_card(lead["domain"], inv["total"] if inv else None, url, "อัปเดตบัตร" if card else "ชำระเงิน", q["id"]), "พักบริการ",
                 ("พักบริการของ {dom} ไว้ก่อน", "เรายังไม่ได้รับค่าบริการรอบนี้ของ {dom} งานใหม่จึงหยุดไว้ก่อน ข้อมูลเดิมอยู่ครบ ชำระที่ลิงก์นี้แล้วเปิดบริการให้ต่อทันที", path))


@_safe
def cancelled(q, until: dt.date) -> bool:
    lead = db.get_lead(q["lead_id"])
    if not D._claim(f"cancel:{q['id']}:{until}:{db.now()[:10]}", lead["id"], "cancelled"):
        return False
    D._tell_agent(lead, "ลูกค้ายกเลิกการต่ออายุ", f"⚠️ {lead['domain']} ยกเลิกการต่ออายุ ใช้ได้ถึง {_day(until.isoformat())} ค่าคอมงวดถัดไปจะหยุด", f"ใช้ได้ถึง {_day(until.isoformat())} หลังจากนั้นค่าคอมจะหยุด ลองทักถามเหตุผล", None, "red")
    return _both(q, lead, cancelled_card(lead["domain"], _day(until.isoformat()), _keep(q, lead)), "ยกเลิกการต่ออายุ",
                 ("ยกเลิกการต่ออายุของ {dom} แล้ว", "บริการของ {dom} จะไม่ต่ออายุ ใช้งานได้ถึงวันที่ {date} ผลงานที่ทำไว้ยังอยู่บนเว็บของคุณ ถ้าเปลี่ยนใจ ต่อบริการได้ที่ลิงก์นี้", "/upgrade"), date=until)


@_safe
def kept(q) -> bool:
    from . import accounting as A
    lead, until = db.get_lead(q["lead_id"]), A.paid_until(q)
    D._tell_agent(lead, "ลูกค้ากลับมาต่ออายุ", f"✅ {lead['domain']} เปลี่ยนใจต่อบริการตามเดิม", "ค่าคอมเดินต่อตามปกติ", None, "green")
    return D._push(lead, [kept_card(lead["domain"], _day(until.isoformat()) if until else "")], "ต่อบริการตามเดิม")


@_safe
def ended(q) -> bool:
    lead = db.get_lead(q["lead_id"])
    if not D._claim(f"ended:{q['id']}:{q['cancel_at'] or db.now()[:10]}", lead["id"], "ended"):
        return False
    D._tell_agent(lead, "ลูกค้าหมดบริการแล้ว", f"⛔ {lead['domain']} หมดบริการแล้ว ค่าคอมหยุดตั้งแต่รอบถัดไป", "ค่าคอมหยุดตั้งแต่รอบถัดไป", None, "red")
    return _both(q, lead, ended_card(lead["domain"], q["id"]), "หมดบริการ",
                 ("บริการของ {dom} หมดแล้ว", "ขอบคุณที่ใช้บริการ ผลงานที่ทำไว้ของ {dom} ยังอยู่บนเว็บของคุณ กลับมาใช้ต่อได้ที่ลิงก์นี้", "/upgrade"))


# ---------------------------------------------------------------- ปุ่มในแชต
def postback(uid: str, data: str, token: str | None) -> str:
    from . import accounting as A, line_oa, pipeline
    m = _DATA.fullmatch(data or "")
    q = db.get_quote(int(m.group(2))) if m and on() else None
    lead = db.get_lead(q["lead_id"]) if q else None
    if not lead or not uid or lead["line_user_id"] != uid or q["status"] != "paid":
        return "postback_ignored"
    act, dom, link, who = m.group(1), lead["domain"], f"/admin/leads/{lead['id']}", D.owner_name(lead)
    if act.startswith("why"):
        why = WHY[int(act[3]) - 1]
        if D._claim(f"why:{q['id']}", lead["id"], "why"):
            db.add_lead_event(lead["id"], "note", f"เหตุผลที่เลิกใช้: {why}", "customer")
            db.notify_admins(f"📝 {dom} เลิกใช้เพราะ: {why}", link, "lead")
        line_oa.reply_result(token, "ขอบคุณครับ", "เราจะเอาไปปรับปรุง" + (" พิมพ์เล่าเพิ่มในแชตนี้ได้เลย" if act == "why4" else ""))
        return "renew_why"
    if act == "recheck":
        t = db.get_tenant(q["tenant_id"] or 0)
        if t and t["plan"] != "free":
            line_oa.reply_result(token, "บริการยังใช้ได้อยู่ครับ", "ดูผลล่าสุดในแดชบอร์ดได้เลย", "blue")
            return "renew_active"
        D._claim(f"recheck:{q['id']}", lead["id"], "recheck")
        line_oa.reply_result(token, "รับทราบครับ", "อีก 30 วันเราจะตรวจเว็บให้ฟรี แล้วส่งผลเทียบในแชตนี้")
        return "renew_recheck"
    if act == "keep" and q["cancel_at"] and q["paid_via"] != "stripe" and q["cancel_at"] >= dt.date.today().isoformat():
        A.set_renewal(q, True, "ลูกค้า (LINE)", tell=False)
        line_oa.reply_result(token, "ต่อบริการตามเดิมแล้วครับ", "ใบแจ้งหนี้รอบถัดไปจะส่งมาในแชตนี้")
        D._tell_agent(lead, "ลูกค้ากลับมาต่ออายุ", f"✅ {dom} เปลี่ยนใจต่อบริการตามเดิม", "ค่าคอมเดินต่อตามปกติ", None, "green")
        return "renew_keep"
    if act == "keep" and not q["cancel_at"]:
        line_oa.reply_result(token, "บริการต่อตามเดิมอยู่แล้วครับ", "", "blue")
        return "renew_active"
    what = "มีคำถามเรื่องต่ออายุ" if act == "ask" else "ขอกลับมาใช้บริการ"
    if D._claim(f"bl{act}:{q['id']}:{db.now()[:10]}", lead["id"], act):                  # กดซ้ำวันเดียวกันไม่แจ้งซ้ำ
        db.add_lead_event(lead["id"], "wants_call", f"ลูกค้า{what} (LINE)", "customer")
        told = D._tell_agent(lead, f"ลูกค้า{what}", f"💬 {dom} {what}", "ติดต่อกลับภายใน 1 วันทำการ", None, "orange")
        (db.notify_admins if told else pipeline.alert_admins)(f"💬 {dom} {what}", link, "lead")
    line_oa.reply_result(token, f"แจ้ง{who}แล้วครับ", "จะติดต่อกลับภายใน 1 วันทำการ")
    return "renew_ask"


# ---------------------------------------------------------------- ตัวเตือน (เรียกได้ทุกนาที)
def run(now: dt.datetime | None = None, force: bool = False) -> dict:
    from . import crm_customers
    now, res = now or dt.datetime.now(), {}
    if not on() or now.hour not in HOURS or not (force or D._tick(now, "line_renew_tick")):
        return res
    active, _ = crm_customers._active_quotes()
    for qs in active.values():
        for q in qs:
            D._step(res, _step, q, now)
    for t in db.list_all_tenants():
        if not t["is_admin"] and not t["disabled"] and t["id"] not in active and (t["plan"] or "free") == "free":
            D._step(res, _trial, t, now)
    return res


def _step(q, now: dt.datetime) -> str:
    """เรื่องที่ถึงเวลาของลูกค้ารายนี้ (ทีละเรื่องต่อรอบ เรื่องเงินมาก่อน)"""
    from . import accounting as A, quotes as Q, stripe_pay
    lead, tenant, today = db.get_lead(q["lead_id"]), db.get_tenant(q["tenant_id"] or 0), now.date()
    if not lead or not tenant or tenant["disabled"]:
        return ""
    if tenant["plan"] == "free":
        return _recheck(q, lead, now)
    cycle, card = Q.cycle_of(q), q["paid_via"] == "stripe"
    until = A.paid_until(q)
    if q["cancel_at"]:
        end = dt.date.fromisoformat(q["cancel_at"][:10])
        left = (end - today).days
        if 0 <= left <= 3 and not D._done(f"ending:{q['id']}:{end}"):
            sent = D._nudge(f"ending:{q['id']}:{end}", lead, lambda: ending_card(lead["domain"], _day(end.isoformat()), left, _keep(q, lead)), "ใกล้หมดบริการ", now)
            if sent or (not D.uid_of(lead) and D._claim(f"ending:{q['id']}:{end}", lead["id"], "ending", False, now)):
                _mail(tenant, lead, "บริการของ {dom} จะหมดวันที่ {date}", "บริการของ {dom} ใช้งานได้ถึงวันที่ {date} ถ้าต้องการใช้ต่อ กดที่ลิงก์นี้ได้เลย", "/upgrade", dom=lead["domain"], date=end)
                return "ending"
        if left < 0 or end <= (until or end):                 # ไม่มีรอบถัดไปแล้ว = ไม่พูดเรื่องต่ออายุ
            return _work(q, lead, now)
    if until:
        start = until + dt.timedelta(days=1)
        left = (start - today).days
        if 0 < left <= AGENT_DAYS.get(cycle, 7) and D._agent(lead) is not None and D._claim(f"agent_renew:{q['id']}:{start}", lead["id"], "agent_renew"):
            D._tell_agent(lead, "ลูกค้าใกล้ต่ออายุ", f"📅 {lead['domain']} จะต่ออายุ {_day(start.isoformat())} ลองทักไปเล่าผลงานเดือนที่ผ่านมา", f"ต่ออายุ {_day(start.isoformat())} ลองทักไปเล่าผลงานที่ผ่านมา", Q.payable_period(q), "blue")
        key = f"bill:{q['id']}:{start}"
        if 0 < left <= CARD_DAYS.get(cycle, 7) and D.uid_of(lead) and not D._done(key):
            if card:
                sub = stripe_pay.subscription_info(q)         # ถามไม่ได้ = ยังไม่ส่ง รอบหน้าลองใหม่ (ไม่บอกวันตัดเงินที่ไม่แน่ใจ)
                if sub and sub["status"] == "active" and not sub["cancel"] and D._claim(key, lead["id"], "upcoming"):
                    return "upcoming" if D._push(lead, [upcoming_card(lead["domain"], Q.payable_period(q), _day(start.isoformat()), sub["last4"], _enter(q, lead, "/upgrade"))], "รอบบิลถัดไป") else ""
            elif cycle != "month":
                inv = _open_invoice(q)
                if inv and inv["status"] == "open" and D._claim(key, lead["id"], "upcoming"):
                    return "upcoming" if D._push(lead, [invoice_card(_inv(inv, lead, today), "soon")], f"ใบแจ้งหนี้ {inv['number']}") else ""
    end = A.contract_end(q)
    if end and not q["cancel_at"] and 0 <= (end - today).days < YEAR_DAYS and D.uid_of(lead) and D._claim(f"year:{q['id']}:{end}", lead["id"], "year"):
        return "year" if D._push(lead, [year_card(_year(q, lead, end, card))], "สรุปก่อนต่ออายุ") else ""
    return _work(q, lead, now)


def _year(q, lead, end: dt.date, card: bool) -> dict:
    from . import accounting as A, quotes as Q, success
    s, inv = _series(q["brand_id"]), None if card else _open_invoice(q)
    return {"id": q["id"], "domain": lead["domain"], "first": s[0] if s else None, "last": s[-1] if s else None, "published": success.content_counts(q["brand_id"])["published"], "auto": card,
            "renew": _day((end + dt.timedelta(days=1)).isoformat()), "amount": Q.payable_period(q), "url": _enter(q, lead, f"/brands/{q['brand_id']}/report"),
            "pay_url": LC.open_url(A.doc_url(inv)) if inv and inv["status"] == "open" else ""}


def _work(q, lead, now: dt.datetime) -> str:
    """สรุปทุกวันจันทร์ · ร่างรอตรวจเกิน 3 วัน (สัปดาห์ละครั้ง ไม่ซ้ำวันจันทร์)"""
    bid = q["brand_id"]
    if not bid or not D.uid_of(lead) or not db.get_brand(bid):
        return ""
    y, w, wd = now.isocalendar()
    items = db.list_content(bid)
    drafts = [x for x in items if x["status"] == "draft"]
    if wd == 1:
        key = f"week:{bid}:{y}-{w:02d}"
        if D._done(key) or (now - dt.datetime.fromisoformat(q["paid_at"][:19])).days < 7:
            return ""
        ago = (now - dt.timedelta(days=7)).isoformat(timespec="seconds")
        new = sum(1 for x in items if x["status"] == "published" and (_g(x, "published_at") or x["created_at"] or "") >= ago)
        s = _series(bid)
        last = s[-1] if s and s[-1]["at"] >= ago[:10] else None        # ผลวัดเก่ากว่าสัปดาห์ = ไม่เอามาเล่าเป็นของสัปดาห์นี้
        if not (new or last) or not D._claim(key, lead["id"], "week"):
            return ""
        return "week" if D._push(lead, [week_card({"domain": lead["domain"], "last": last, "prev": s[-2] if last and len(s) > 1 else None, "new": new, "drafts": len(drafts),
                                                   "url": _enter(q, lead, f"/brands/{bid}/report"), "drafts_url": _enter(q, lead, f"/brands/{bid}/content")})], "สรุปประจำสัปดาห์") else ""
    old = [x for x in drafts if (x["created_at"] or "9") <= (now - dt.timedelta(days=3)).isoformat(timespec="seconds")]
    if old and (D._done(f"b{bid}:draft") or any(x["status"] == "published" for x in items) or not D.flag_on()):       # ชิ้นแรกเป็นของการ์ดรอบ 5
        x = min(old, key=lambda x: x["created_at"])
        days = (now - dt.datetime.fromisoformat(x["created_at"][:19])).days
        return "drafts" if D._nudge(f"drafts:{bid}:{y}-{w:02d}", lead, lambda: drafts_card(lead["domain"], x["title"] or "ร่างบทความ", len(drafts), days, _enter(q, lead, f"/brands/{bid}/content")), "ร่างรอตรวจ", now) else ""
    return ""


def _recheck(q, lead, now: dt.datetime) -> str:
    """ครบ 30 วันหลังลูกค้ากดขอ → ตรวจเว็บซ้ำแล้วส่งผลเทียบ"""
    if not D.uid_of(lead):
        return ""
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT created_at FROM line_deal_msgs WHERE k=?"), (f"recheck:{q['id']}",)).fetchone()
    if not r or now - dt.datetime.fromisoformat(r["created_at"][:19]) < dt.timedelta(days=RECHECK_DAYS) or not D._claim(f"rechecked:{q['id']}", lead["id"], "rechecked"):
        return ""
    from . import pipeline
    pipeline._spawn(lambda: _send_recheck(q, lead))
    return "recheck"


def _send_recheck(q, lead) -> None:
    from . import leads, pipeline
    score = lambda l: leads.score_audit(json.loads(l["audit_json"])) if l["audit_json"] else None
    try:
        old = score(lead)
        pipeline.run_lead_audit(lead["id"], lead["site_url"])
        lead = db.get_lead(lead["id"])
        new = score(lead)
        if new.get("n_checked"):
            D._push(lead, [recheck_card(lead["domain"], new["n_ok"], new["n_checked"], old["n_ok"] if old and old.get("n_checked") else None, LC.open_url(pipeline.result_url(lead)), q["id"])], "ผลตรวจซ้ำ")
    except Exception as e:
        print(f"renew-line · ตรวจซ้ำ {lead['id']} ล้ม: {type(e).__name__}")


def _trial(t, now: dt.datetime) -> str:
    from . import billing, line_oa
    tr = billing.trial(t, now)
    if not tr["on"]:
        return ""
    end = dt.date.fromisoformat(tr["ends"])
    left = (end - now.date()).days
    if not (0 < left <= 3 or -3 <= left < 0):
        return ""
    left = max(0, left)
    if not D._claim(f"trial{'3' if left else '0'}:{t['id']}:{end}", 0, "trial"):
        return ""
    sent = False
    if db.row_lang(t) == "th":
        for uid in db.tenant_line_uids(t["id"]):
            sent = (not db.line_blocked(uid) and line_oa.push_messages(uid, [trial_card(left, _day(end.isoformat()), D.enter_url("/upgrade"))])) or sent
    if left:
        sent = _mail(t, None, "ช่วงทดลองใช้เหลือ {n} วัน", "คุณใช้เจอ.AI ฟรีได้ถึงวันที่ {date} เลือกแพ็กเกจที่ลิงก์นี้เพื่อใช้ต่อ ข้อมูลและงานเดิมอยู่ครบ", "/upgrade", n=left, date=end) or sent
    else:
        sent = _mail(t, None, "หมดช่วงทดลองใช้แล้ว", "ช่วงทดลองใช้เจอ.AI หมดเมื่อวันที่ {date} เลือกแพ็กเกจที่ลิงก์นี้เพื่อใช้ต่อ ข้อมูลและงานเดิมอยู่ครบ", "/upgrade", date=end) or sent
    return "trial" if sent else ""


# ---------------------------------------------------------------- ตัวอย่างในแกลเลอรี (สมมติทั้งหมด)
def samples() -> list[tuple]:
    base, dom, today = _base(), "clinic-example.com", dt.date.today()
    u, day = LC.open_url(base + "/admin/line/cards"), lambda n: _day((today + dt.timedelta(days=n)).isoformat())
    v = {"domain": dom, "number": "INV0001", "total": 12900, "due": day(7), "url": u, "over": 3, "qr": f"{base}/q/{D.SAMPLE_QR}/qr.png"}
    m = lambda h, n: {"at": (today - dt.timedelta(days=n)).isoformat(), "asked": 20, "hits": h}
    keep = _pb("เปลี่ยนใจ ต่อบริการ", "keep", 0, True)
    return [("renew_week", "T2", "สรุปทุกวันจันทร์", "มีผลวัดหรืองานใหม่ในสัปดาห์นั้น", week_card({"domain": dom, "last": m(6, 1), "prev": m(4, 8), "new": 2, "drafts": 1, "url": u, "drafts_url": u})),
            ("renew_drafts", "T1", "ร่างค้างเกิน 3 วัน", "สัปดาห์ละไม่เกิน 1 ครั้ง", drafts_card(dom, "ฟอกสีฟันอยู่ได้นานแค่ไหน", 3, 4, u)),
            ("renew_card", "T1", "แจ้งก่อนตัดบัตร", "รายเดือน 3 วัน รายปี 7 วันก่อนตัด", upcoming_card(dom, 12900, day(3), "4242", u)),
            ("renew_invoice", "T4", "ใบแจ้งหนี้ PromptPay", "ออกใบแจ้งหนี้รอบถัดไป (QR ตัวอย่าง จ่ายไม่ได้)", invoice_card(v, "new")),
            ("renew_year", "T2", "สรุปก่อนต่ออายุรายปี", "30 วันก่อนครบสัญญา", year_card({"id": 0, "domain": dom, "first": m(0, 330), "last": m(9, 1), "published": 48, "auto": False, "renew": day(30), "amount": 98604, "url": u, "pay_url": u})),
            ("renew_done", "T4", "ต่ออายุสำเร็จ", "ได้รับเงินรอบถัดไปแล้ว", renewed_card(dom, 12900, day(30), "RC0002", u, False)),
            ("renew_due", "T4", "ครบกำหนดวันนี้", "วันครบกำหนดชำระ", invoice_card({**v, "due": day(0)}, "d0")),
            ("renew_over", "T4", "เลยกำหนด 7 วัน", "เลย 3 วันเป็นสีส้ม เลย 7 วันเป็นสีแดง", invoice_card({**v, "due": day(-7), "over": 7}, "d7")),
            ("renew_failed", "T1", "ตัดบัตรไม่ผ่าน", "Stripe ตัดไม่ผ่านและจะลองใหม่", failed_card(dom, 12900, day(3), u)),
            ("renew_paused", "T1", "พักบริการ", "ทีมกดระงับ หรือบัตรตัดไม่ผ่านครบทุกครั้ง", suspended_card(dom, 12900, u, "ชำระเงิน", 0)),
            ("renew_back", "T4", "เปิดบริการคืน", "จ่ายแล้วหลังถูกพัก", renewed_card(dom, 12900, day(30), "RC0003", u, True)),
            ("renew_cancel", "T1", "ยกเลิกการต่ออายุ", "ลูกค้ากดยกเลิก หรือทีมกดให้", cancelled_card(dom, day(12), keep)),
            ("renew_ending", "T1", "ใกล้หมดบริการ", "3 วันก่อนวันสุดท้าย", ending_card(dom, day(3), 3, keep)),
            ("renew_ended", "T1", "หมดบริการ", "วันถัดจากวันสุดท้าย พร้อมปุ่มบอกเหตุผล", ended_card(dom, 0)),
            ("renew_recheck", "T2", "ผลตรวจซ้ำ 30 วัน", "เฉพาะลูกค้าที่กดขอผลตรวจ", recheck_card(dom, 11, 16, 13, u, 0)),
            ("renew_trial", "T1", "ทดลองใช้เหลือ 3 วัน", "บัญชีทดลองใช้ที่ผูก LINE", trial_card(3, day(3), u))]
