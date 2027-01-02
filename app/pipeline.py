"""เส้นทางลูกค้าทั้งสาย (โหมดเอเจนซี): ตรวจเว็บ → ทัก → ลีดสนใจ → แจ้งเจ้าของนัดโทร 30 นาที → เจ้าของตั้งราคา+ส่งใบเสนอราคาเอง → ยืนยัน → ชำระ → เปิดบัญชี+แบรนด์
ไม่มีทางไหนสร้าง/ส่งใบเสนอราคาหรือลิงก์ชำระเงินเองเมื่อลีดสนใจ — เอเจนต์เตรียมข้อมูล/บทโทร เจ้าของเป็นคนกดส่ง
รวมตรรกะที่เคยอยู่ใน main.py ไว้ที่เดียว ให้เส้นทางเว็บ, LINE, หน้าแอดมิน และ cron ใช้ร่วมกัน
ผู้บริหารเอเจนต์ยังเสนอก่อนทำ เว้นเรื่องที่สลับเป็นตัดสินเองแล้ว (execs.auto_enabled) · ทุกจุดสัมผัสลง lead_events"""
from __future__ import annotations
from .redact import redact
import datetime
import html as _html
import time
import json
import re
import os
import secrets
import threading

import bcrypt

from . import db, execs, leads, line_oa, mailer, quotes as Q, site_health
from . import office, staff

RUN_INLINE = False          # True = งานเบื้องหลัง (ตรวจเว็บจาก LINE) รันในเธรดเดียว — ใช้ตอนทดสอบ


def public_base() -> str:
    from . import site_url
    return site_url.base()


def record(lead_id: int, kind: str, note: str = "", actor: str = "system") -> None:
    db.add_lead_event(lead_id, kind, note, actor)


def _hash_pw(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt()).decode("utf-8")


def _ensure_token(lead):
    if not lead["token"]:
        db.update_lead(lead["id"], token=leads.new_token())
        lead = db.get_lead(lead["id"])
    return lead


def result_url(lead, via: str = "") -> str:
    lead = _ensure_token(lead)
    return f"{public_base()}/audit/{lead['token']}" + (f"?via={via}" if via else "")


def unsubscribe_url(lead) -> str:
    lead = _ensure_token(lead)
    return f"{public_base()}/u/{lead['token']}"


def quote_url(q) -> str:
    return f"{public_base()}/q/{q['token']}"


def lead_lang(lead) -> str:
    """ภาษาที่ลีดเลือกบนเว็บ (ลีดที่เราหาเอง/นำเข้า = ไทย)"""
    return db.row_lang(lead)


def _delivery_on() -> bool:
    from . import delivery
    return delivery.on()


def _tl(lang: str):
    from . import i18n
    return lambda s, **kw: i18n.tr(s, lang, **kw)


def outreach_footer(lead, lang: str | None = None) -> str:
    lang = lang or lead_lang(lead)
    return "\n\n" + _tl(lang)("— เจอ.AI (ข้อความนี้ส่งจากระบบอัตโนมัติ) · ไม่อยากรับการติดต่อจากเรา กดที่ {url} เราจะไม่ติดต่ออีก",
                              url=unsubscribe_url(lead))


def alert_admins(message: str, link: str, type_: str = "lead", subject: str | None = None) -> None:
    """แจ้งเจ้าของทุกช่องทางที่มี: กระดิ่งในแอป · LINE (ถ้าผูกแล้ว) · อีเมลแอดมินที่ส่งได้ (เฉพาะเรื่องที่ต้องลงมือ มี subject)"""
    db.notify_admins(message, link, type_)
    url = f"{public_base()}{link}"
    try:
        from . import line_cards
        cards = [line_cards.alert(message, url)]
    except Exception:
        cards = None                                              # สร้างการ์ดไม่ได้ = ส่งข้อความล้วนแบบเดิม
    try:
        line_oa.notify_owner(f"{message}\n{url}", cards)
    except Exception:
        pass
    try:
        line_oa.notify_staff(f"{message}\n{url}", link, cards)          # ทีมงานที่ผูก LINE และมีสิทธิ์เปิดลิงก์นี้
    except Exception:
        pass
    if subject and mailer.config():
        for t in db.list_all_tenants():
            if staff.receives(t, link) and mailer.is_deliverable(t["email"]):
                try:
                    mailer.send(t["email"], subject, mailer.wrap_html(subject, "<p>" + _html.escape(message) + f"</p><p><a href='{url}'>{url}</a></p>"),
                                text=f"{message}\n{url}")
                except Exception:
                    pass


def _cancel_pending(lead_id: int, kinds: set, why: str) -> None:
    """ข้อเสนอที่ค้างแต่หมดความหมายแล้ว (เช่น จะทักทั้งที่ลูกค้าตอบกลับมาเองแล้ว) → ยกเลิก ไม่นับเป็นความเห็นไม่ตรงกัน"""
    for d in db.list_decisions("proposed", 500):
        if d["lead_id"] == lead_id and d["kind"] in kinds:
            db.set_decision(d["id"], "cancelled", "system", why)


# ---------- ตรวจเว็บ ----------
@office.track("cto", lambda lead_id, site, ip="": f"ตรวจเว็บ {leads.domain_of(site)}")
def run_lead_audit(lead_id: int, site: str, ip: str = "") -> str:
    """ดึงเว็บจริงมาตรวจ (ราวครึ่งนาที) เก็บผล + คะแนน + token สำหรับหน้าผล · คืน token"""
    return save_lead_audit(lead_id, site_health.run_checks(site), ip)


def save_lead_audit(lead_id: int, report: dict, ip: str = "") -> str:
    """เก็บผลตรวจ + คะแนน + token ของลีด (ใช้ทั้งตรวจแบบเดิมและ snapshot เบื้องหลัง) · คืน token"""
    lead = db.get_lead(lead_id)
    sc = leads.score_audit(report, leads.lead_ai(lead))          # ตรวจซ้ำ: ผลถาม AI รอบก่อนยังนับ
    token = lead["token"] or leads.new_token()
    db.update_lead(lead_id, audit_json=json.dumps(report, ensure_ascii=False), audit_at=db.now(),
                   score=sc["score"], token=token, **({"ip": ip} if ip else {}))
    record(lead_id, "audit", f"ตก {sc['n_fail']} ข้อ · โอกาส {sc['level']} {sc['score']}/100")
    return token


# ---------- CEO เสนอ (หรือทำเองเมื่อเรื่องนั้นสลับเป็น auto แล้ว) ----------
def _maybe_auto(did: int) -> int:
    d = db.get_decision(did)
    if not d or d["status"] != "proposed":
        return did
    try:
        escalate = bool(json.loads(d["payload_json"] or "{}").get("escalate"))
    except Exception:
        escalate = False
    if escalate:                                     # นอกกรอบ CFO → รอคนเสมอ ไม่ว่าโหมดไหน
        return did
    if d["kind"] == "quote":
        return did                                   # ใบเสนอราคา = เจ้าของตั้งราคาและกดส่งเองเสมอ (โหมดเอเจนซี) แม้ตั้งค่าเก่าเคยเปิดอัตโนมัติไว้
    if d["kind"] == "post" and json.loads(d["payload_json"] or "{}").get("kind") == "case_study":
        return did                                   # เคสศึกษามีชื่อและตัวเลขของลูกค้า → เจ้าของอนุมัติเสมอ แม้เปิดโพสต์อัตโนมัติ
    if d["kind"] in ("outreach", "followup") and d["lead_id"]:
        ld = db.get_lead(d["lead_id"])
        if ld and ld["email_src"] == "search" and send_channel(ld).startswith("อีเมล"):
            return did                               # อีเมลเดาจากผลค้นหา = เสี่ยงเด้ง → ไม่ส่งเอง ให้เจ้าของเลือก
    if execs.auto_enabled(d["kind"]):
        try:
            result = execute_decision(d, "auto")
            db.set_decision(did, "auto", "ceo", result)
        except Exception as e:                       # ทำเองไม่สำเร็จ → ค้างไว้ให้คนดู ไม่เงียบ
            db.set_decision(did, "proposed", None, f"ทำอัตโนมัติไม่สำเร็จ: {type(e).__name__}: {redact(e)[:120]}")
    return did


def run_pending_auto(kind: str | None = None) -> int:
    """ข้อเสนอที่ค้างอยู่ก่อนเปิดโหมดตัดสินเอง → ทำให้เลย (เว้นนอกกรอบ) · เรียกตอนสลับโหมดและตอนสรุปเช้า · คืนจำนวนที่ทำ"""
    n = 0
    for d in db.list_decisions("proposed", 500):
        if kind and d["kind"] != kind:
            continue
        if d["kind"] in execs.AUTO_ELIGIBLE and execs.auto_enabled(d["kind"]):
            _maybe_auto(d["id"])
            if db.get_decision(d["id"])["status"] == "auto":
                n += 1
    return n


@office.track("ceo", lambda lead: f"คัดและร่างข้อความทัก {lead['domain']}")
def ceo_propose(lead) -> int | None:
    """CEO คัด + ร่างข้อความทัก · CFO ตรวจราคากับกรอบ → แถวใน decisions (รอคน หรือทำเองถ้าเรื่องนั้นเป็น auto)"""
    if lead["status"] in leads.NO_CONTACT:
        return None                                  # ไม่ทักซ้ำคนที่ขอไม่รับ/ปิดไปแล้ว
    from . import agent_pool
    if agent_pool.held(lead):
        return None                                  # อยู่ในกองลีดหรือตัวแทนรับไปแล้ว — ตัวแทนทักเอง (เจ้าของสั่ง 18 ธ.ค. 2026)
    if leads.customer_brand(lead["domain"]):
        return None                                  # เป็นลูกค้าอยู่แล้ว (มาลองตรวจเว็บฟรีเอง) — ไม่คัด ไม่เสนอขายซ้ำ
    report = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {}
    if not report:
        return None
    pl = execs.ceo_review_lead(lead, report, result_url(lead, "mail"))
    if pl["action"] == "decline":
        return _maybe_auto(db.add_decision("ceo", "lead_review", f"ไม่รับ {lead['domain']}", pl["reason"], pl, lead_id=lead["id"]))
    pl["cfo"] = execs.cfo_check(pl)
    pl["escalate"] = not pl["cfo"]["ok"]
    pl["channel"] = send_channel(lead)
    risky = lead["email_src"] == "search" and pl["channel"].startswith("อีเมล")
    if risky:
        pl["risky_email"] = True
    proposal = (("⚠️ อีเมลนี้เดาจากผลค้นหา ไม่ได้อยู่บนเว็บของเขา — เสี่ยงเด้ง (เด้งเยอะ = โดเมนเราเสียชื่อ) ระบบไม่ส่งเอง"
                 + (f" · มีช่องทาง {lead['contact']} ลองทักทางนั้นแทนได้" if lead["contact"] else "") + "\n\n") if risky else "") + (f"รับลูกค้า · แพ็กเกจ {pl['package']} {pl['price']:,} บาท/เดือน · โอกาส {pl['level']} ({pl['score']}/100)\n"
                f"เหตุผล: {'; '.join(pl['reasons'])}\nCFO: {pl['cfo']['note']}\nส่งทาง: {pl['channel'] or 'ไม่มีช่องทางอัตโนมัติ — เติมอีเมลที่หน้าลูกค้าก่อน ไม่งั้นอนุมัติแล้วก็ส่งไม่ได้'}"
                f"\n\nหัวข้อ: {pl['subject']}\n\n{pl['body']}")
    return _maybe_auto(db.add_decision("ceo", "outreach", f"ทัก {lead['domain']} ({pl['package']})", proposal, pl, lead_id=lead["id"]))


def send_channel(lead) -> str:
    """ช่องทางที่ระบบส่งถึงลูกค้ารายนี้ได้เอง ('' = ไม่มี): อีเมลที่ส่งได้ > LINE ที่เขาทักเรามา
    stage 11 (flag sales_v2): ช่องทางเดียวที่มีที่มาของสิทธิ์ (sales.pick_channel) ไม่มี = ''"""
    from . import sales as _sales
    if _sales.enabled():
        ch = _sales.pick_channel(lead)
        if ch == "email":
            return f"อีเมล {lead['email']}"
        if ch == "line":
            return "LINE (แชตที่ลูกค้าทักมา)"
        if ch == "sms":
            from . import sms
            m = sms.lead_mobile(lead)
            return f"SMS {m[:3]}-{m[3:6]}-{m[6:]}" if m and sms.available() else ""
        return ""
    if lead["email"] and mailer.is_deliverable(lead["email"]):
        return f"อีเมล {lead['email']}"
    if lead["line_user_id"]:
        return "LINE (แชตที่ลูกค้าทักมา)"
    from . import sms
    m = sms.lead_mobile(lead)
    if m and sms.available():
        return f"SMS {m[:3]}-{m[3:6]}-{m[6:]}"
    return ""


# ประโยคที่เขียนไว้สำหรับอีเมล → ฉบับที่ใช้ในแชต LINE (ไม่ให้ลูกค้าใน LINE ถูกบอกให้ "ตอบอีเมลนี้")
_EMAIL_TO_CHAT = {"มีคำถามตอบอีเมลนี้ได้เลยครับ": "มีคำถามพิมพ์ถามในแชตนี้ได้เลยครับ"}


def _for_chat(body: str, lang: str) -> str:
    t = _tl(lang)
    for src, chat in _EMAIL_TO_CHAT.items():
        body = body.replace(t(src), t(chat))
    return body


def _send_text(lead, subject: str, body: str, plain: bool = False, line: bool = True) -> str:
    """ส่งถึงลูกค้าทางที่มี: อีเมลที่ส่งได้ก่อน → LINE → ไม่มี (คืน '' ให้คนส่งเอง)
    plain = อีเมลทัก/ติดตามผล: ข้อความธรรมดาแบบคนพิมพ์ + หัวจดหมายเลิกรับคลิกเดียว (ไม่ให้ตกแท็บโปรโมชัน)
    line=False = การ์ดเรื่องนี้ถึง LINE แล้ว ส่งเพิ่มได้แค่อีเมล
    ข้อความมาเป็นภาษาของลีดแล้ว (lead.lang) — กรอบอีเมลแปลตามภาษาเดียวกัน"""
    lang = lead_lang(lead)
    from . import sales as _sales
    only = _sales.pick_channel(lead) if _sales.enabled() else None      # stage 11: ช่องทางเดียว ไม่ไล่ข้ามช่องทางเมื่อส่งไม่ได้
    if only == "":
        return ""
    if only in (None, "email") and lead["email"] and mailer.is_deliverable(lead["email"]) and mailer.config():
        from . import deliverability
        if not deliverability.mx_ok(lead["email"]):          # โดเมนผู้รับไม่มีเซิร์ฟเวอร์รับอีเมล → ส่งไปเด้งแน่ ไม่ส่ง และล้างอีเมลทิ้ง
            record(lead["id"], "note", f"ไม่ส่งถึง {lead['email']} — โดเมนนี้ไม่มีเซิร์ฟเวอร์รับอีเมล (ไม่มี MX) ล้างอีเมลออกแล้ว ใช้ช่องทางอื่นแทน", "deliv")
            db.update_lead(lead["id"], email=None, email_src=None)
            return ""
        if plain:
            from . import deliverability
            fa, fn = deliverability.active_from()
            mailer.send_plain(lead["email"], subject, body, unsubscribe_url(lead), fa, fn, **mailer.lang_kw(lang))
        else:
            mailer.send(lead["email"], subject, mailer.wrap_html(subject, "<p>" + _html.escape(body).replace("\n", "<br>") + "</p>", lang=lang), text=body)
        return f"ส่งอีเมลถึง {lead['email']} แล้ว"
    if only == "email" or not line:
        return ""
    if only in (None, "line") and lead["line_user_id"] and line_oa.push(lead["line_user_id"], [_for_chat(body, lang)[:4900]]):
        return "ส่งทาง LINE แล้ว"
    if only == "line":
        return ""
    from . import sms
    m = sms.lead_mobile(lead)
    if only in (None, "sms") and m and sms.available():
        try:
            return sms.send(m, sms.compact(subject, body, unsubscribe_url(lead)))   # QuietHours โยนต่อ → ข้อเสนอค้างไว้ส่งรอบถัดไป
        except sms.QuietHours:
            raise
        except RuntimeError:
            return ""
    return ""


def execute_decision(d, who: str) -> str:
    """ทำตามข้อเสนอที่อนุมัติ (หรือ auto): ทัก · ปิดลูกค้าที่ไม่รับ · ส่งใบเสนอราคา · ยืนยันยอดเข้าแล้วเปิดบัญชี"""
    pl = json.loads(d["payload_json"] or "{}")
    lead = db.get_lead(d["lead_id"]) if d["lead_id"] else None
    if d["kind"] in ("outreach", "reply", "followup") and lead:      # stage 11: เช็กความยินยอมกลางอีกครั้งตอนจะส่ง (ทุกช่องทาง)
        from . import sales as _sales
        blk = _sales.contact_block(db.get_lead(lead["id"]))
        if blk:
            record(lead["id"], "note", f"ไม่ส่ง{ {'outreach': 'ข้อความทัก', 'reply': 'คำตอบ', 'followup': 'ข้อความติดตาม'}[d['kind']] } — {blk}", who)
            return f"ไม่ส่ง — {blk}"
    if d["kind"] == "outreach" and lead:
        if lead["status"] in leads.NO_CONTACT:
            return f"ไม่ส่ง — ลูกค้าอยู่ในสถานะ {leads.STATUS_LABEL.get(lead['status'], lead['status'])}"
        if not send_channel(lead):
            record(lead["id"], "note", "อนุมัติข้อความทักแล้วแต่ส่งไม่ได้ — ไม่มีอีเมล/LINE ที่ส่งได้ (เติมอีเมลที่หน้าลูกค้าแล้วกดให้ CEO เสนอใหม่)", who)
            return "ส่งไม่ได้ — ไม่มีอีเมล/LINE ที่ส่งได้ สถานะยังเป็นเดิม เติมอีเมลที่หน้าลูกค้าแล้วกดให้ CEO เสนอใหม่"
        body = pl.get("body", "") + outreach_footer(lead)
        sent = _send_text(lead, pl.get("subject") or _tl(lead_lang(lead))("ผลตรวจเว็บ {dom}", dom=lead["domain"]), body, plain=True)
        if not sent:
            record(lead["id"], "note", "ส่งข้อความทักไม่สำเร็จ (ช่องทางไม่ตอบ) — ลองใหม่ได้จากหน้าลูกค้า", who)
            return "ส่งไม่สำเร็จ — ช่องทางไม่ตอบ สถานะยังเป็นเดิม"
        db.update_lead(lead["id"], status="contacted", last_contacted_at=db.now())
        if pl.get("exp") and pl.get("arm") and sent.startswith("ส่งอีเมล"):
            db.update_lead(lead["id"], exp_arm=f"{pl['exp']}:{pl['arm']}")          # นับเข้าการทดลองข้อความเฉพาะที่ส่งอีเมลจริง
        record(lead["id"], "contacted", sent, who)
        return sent
    if d["kind"] == "lead_review" and lead and pl.get("action") == "decline":
        db.update_lead(lead["id"], status="lost")
        record(lead["id"], "lost", pl.get("reason", ""), who)
        return "ปิดลูกค้ารายนี้ตามที่ CEO เสนอ"
    if d["kind"] == "quote" and pl.get("quote_id"):
        q = db.get_quote(pl["quote_id"])
        return send_quote(q, who) if q else "ไม่พบใบเสนอราคา"
    if d["kind"] == "expansion":
        from . import expansion
        return expansion.execute(d, who)
    if d["kind"] in ("partner_outreach", "partner_apply"):
        from . import partners
        return partners.execute(d, who)
    if d["kind"] == "payment" and pl.get("acct_doc_id"):
        from . import accounting
        inv = db.get_acct_doc(pl["acct_doc_id"])
        return accounting.mark_paid(inv, who) if inv else "ไม่พบใบแจ้งหนี้"
    if d["kind"] == "payment" and pl.get("quote_id"):
        q = db.get_quote(pl["quote_id"])
        return confirm_payment(q, who) if q else "ไม่พบใบเสนอราคา"
    if d["kind"] == "reply" and lead:
        if lead["status"] == "unsubscribed":
            return "ไม่ส่ง — ลูกค้าขอไม่รับการติดต่อ"
        to = (pl.get("to") or lead["email"] or "").strip()
        if not (to and mailer.is_deliverable(to) and mailer.config()):
            return "ส่งไม่ได้ — ไม่มีอีเมลที่ส่งได้"
        body = pl.get("body", "") + outreach_footer(lead)
        subj = pl.get("subject") or _tl(lead_lang(lead))("เรื่องเว็บ {dom}", dom=lead["domain"])
        from . import deliverability
        fa, fn = deliverability.active_from()
        mailer.send_plain(to, subj, body, unsubscribe_url(lead), fa, fn, **mailer.lang_kw(lead_lang(lead)))        # ตอบในรูปแบบและจากที่อยู่เดียวกับอีเมลทัก
        record(lead["id"], "note", f"ตอบอีเมลลูกค้าแล้ว: {pl.get('body', '')[:200]}", who)
        return f"ตอบอีเมลถึง {to} แล้ว"
    if d["kind"] == "followup" and lead:
        from . import followup
        why = followup.eligible(lead)
        if why or followup.history(lead["id"])["replied"]:
            return f"ไม่ส่ง — {why or 'ลูกค้าตอบกลับแล้ว'}"
        sent = _send_text(lead, pl.get("subject") or _tl(lead_lang(lead))("ผลตรวจเว็บ {dom}", dom=lead["domain"]), pl.get("body", "") + outreach_footer(lead), plain=True)
        if not sent:
            return "ส่งไม่สำเร็จ — ช่องทางไม่ตอบ"
        db.update_lead(lead["id"], last_contacted_at=db.now())
        record(lead["id"], "followup", f"ครั้งที่ {pl.get('step')}: {sent}", who)
        return f"ติดตามครั้งที่ {pl.get('step')}/3 · {sent}"
    if d["kind"] == "post" and pl.get("post_id"):
        from . import marketing
        post = db.get_post(pl["post_id"])
        return marketing.publish_post(post) if post else "ไม่พบโพสต์"
    return "รับทราบ"


# ---------- จุดสัมผัสจากลูกค้า ----------
def mark_opened(lead) -> None:
    """ลูกค้าเปิดผลตรวจจากลิงก์ในอีเมล (?via=mail) — นับครั้งแรกครั้งเดียว"""
    if lead["status"] in ("contacted", "quoted") and not any(e["kind"] == "opened" for e in db.list_lead_events(lead["id"], 200)):
        record(lead["id"], "opened", "", "customer")


CALL_MINUTES = 30
WANTS_CALL_DEDUP_HOURS = 12          # สนใจซ้ำในช่วงนี้ (เช่น LINE แล้วแชตต่อ) = บันทึกเพิ่ม แต่ไม่แจ้งเจ้าของซ้ำ


def _has_channel(lead) -> bool:
    if lead is None:
        return False
    if lead["email"] or lead["contact"] or lead["line_user_id"]:
        return True
    try:
        return bool(json.loads(lead["call_json"] or "{}").get("phone")) if "call_json" in lead.keys() and lead["call_json"] else False
    except Exception:
        return False


def call_reply(lead=None, lang: str | None = None) -> str:
    """ข้อความตอบลีดที่สนใจ (ภาษาของลีด): ทีมเราจะติดต่อกลับเพื่อนัดคุย 30 นาที · ถามวันเวลาที่สะดวก และช่องทางถ้ายังไม่มี"""
    lang = lang or (lead_lang(lead) if lead is not None else "th")
    t = _tl(lang)
    return (t("ขอบคุณครับ ทีมเจอ.AI จะติดต่อกลับเพื่อนัดคุย 30 นาที พาดูผลตรวจเว็บของคุณและวางแผนที่เหมาะกับธุรกิจ") + " "
            + (t("สะดวกคุยวันไหน ช่วงเวลาไหนครับ") if _has_channel(lead) else t("สะดวกให้ติดต่อทางไหน (โทร · LINE · อีเมล) และวันเวลาไหนครับ")))


def wants_call_pending(lead_id: int) -> dict | None:
    """ลีดขอนัดคุยแล้วยังไม่ได้โทร (ไม่มีบันทึกผลโทรหลังจากนั้น) → event ล่าสุด · None = ไม่มี"""
    evs = db.list_lead_events(lead_id, 300)                      # ใหม่ก่อน
    for e in evs:
        if e["kind"] in ("call", "meeting"):
            return None
        if e["kind"] == "wants_call":
            return e
    return None


def _recent_wants_call(lead_id: int) -> bool:
    since = (datetime.datetime.now() - datetime.timedelta(hours=WANTS_CALL_DEDUP_HOURS)).isoformat(timespec="seconds")
    return any(e["kind"] == "wants_call" and (e["created_at"] or "") >= since for e in db.list_lead_events(lead_id, 100))


def lead_replied(lead, message: str = "", via: str = "เว็บ", actor: str = "customer", wants_call: bool = True) -> None:
    """ลูกค้าตอบกลับ/สนใจ (กดนัดคุยบนหน้าผลตรวจ · พิมพ์สนใจทาง LINE · ตอบอีเมล · ตัวตอบแชตเจอสัญญาณซื้อ) → สถานะตอบกลับ
    · wants_call = สนใจซื้อ/อยากคุย → บันทึก + แจ้งเจ้าของ "นัดโทรภายในวันนี้" + ขึ้นบนสุดของรายการโทร (closer)
    · ไม่สร้าง/ไม่ส่งใบเสนอราคาเอง — เจ้าของคุยแล้วตั้งราคาและส่งเองจากหน้าลูกค้า · คืน None เสมอ (ไม่มีข้อเสนอให้อนุมัติ)"""
    if lead["status"] == "unsubscribed":
        return None
    if wants_call and lead["status"] in ("new", "contacted", "lost", "replied"):
        db.update_lead(lead["id"], status="call")          # ขั้นดีล "อยากคุย" — รอเจ้าของโทรนัด (ขั้นที่ไกลกว่านี้แล้วคงไว้)
    elif lead["status"] in ("new", "contacted", "lost"):
        db.update_lead(lead["id"], status="replied")
    msg = (message or "").strip()
    record(lead["id"], "replied", msg[:500] or f"กดคุยต่อผ่าน{via}", actor)
    _cancel_pending(lead["id"], {"outreach", "lead_review", "followup"}, "ลูกค้าตอบกลับมาเองแล้ว ไม่ต้องทัก")
    link = f"/admin/leads/{lead['id']}"
    if wants_call:
        fresh = not _recent_wants_call(lead["id"])
        record(lead["id"], "wants_call", f"ขอนัดคุยผ่าน{via}" + (f": {msg[:200]}" if msg else ""), actor)
        if fresh:
            alert_admins(f"🔥 {lead['domain']} อยากคุย — นัดโทรภายในวันนี้" + (f" ({via}: {msg[:80]})" if msg else f" ({via})"),
                         link, "lead", subject=f"🔥 {lead['domain']} อยากคุย — นัดโทรภายในวันนี้")
    else:
        alert_admins(f"💬 {lead['domain']} ตอบกลับผ่าน{via}" + (f": {msg[:80]}" if msg else ""), link, "lead",
                     subject=f"💬 {lead['domain']} ตอบกลับ")
    try:
        from . import deep_audit
        deep_audit.start(lead["id"], ai=True, reason="replied")   # สนใจจริง → วัด AI 20 คำถามให้ (ชั้น 2 มีค่าใช้จ่าย จึงรอสัญญาณซื้อ) — ข้อมูลไว้คุยในสาย
    except Exception:
        pass
    return None


def unsubscribe(lead, actor: str = "customer") -> None:
    """ขอไม่รับการติดต่อ: ปิดทุกช่องทาง ยกเลิกข้อเสนอที่ค้าง (ไม่นับเป็นไม่ตรงกัน) เก็บเวลาไว้เป็นหลักฐาน"""
    db.update_lead(lead["id"], status="unsubscribed", consent=0, unsub_at=db.now())
    record(lead["id"], "unsubscribed", "", actor)
    for d in db.list_decisions("proposed", 500):
        if d["lead_id"] == lead["id"]:
            db.set_decision(d["id"], "cancelled", "system", "ลูกค้าขอไม่รับการติดต่อ")


# ---------- ใบเสนอราคา ----------
def create_quote(lead, package: str = "pro", discount_pct: float = 0, setup: bool | None = None,
                 created_by: str = "ceo", notes: str = "", cycle: str = "month", custom: float | None = None,
                 custom_setup: float = 0, custom_year: float | None = None, custom_label: str | None = None, scope: list | None = None):
    """custom = ราคา/เดือนที่เจ้าของตั้งเอง (≥ 0 ไม่ผูกตาราง) · custom_setup = ค่า AI SEO Setup ที่ใส่เอง · custom_year = ยอดทั้งปีที่ใส่เอง (รายปี)
    · custom_label = ชื่อบริการ (แบบกำหนดเอง) · scope = ขอบเขตงานทีละบรรทัด · ไม่ใส่ custom = ใบแบบตารางเหมือนเดิม"""
    if custom is not None:
        pr = Q.custom_price_for(package, custom, cycle, custom_setup, custom_year if cycle == "year" else None)
    else:
        report = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {}
        if setup is None:
            setup = Q.needs_setup(report)
        pr = Q.price_for(package, discount_pct, setup, cycle)
    ym = db.now()[:7]
    qid = db.add_quote(lead["id"], Q.number(ym, db.count_quotes_month(ym) + 1), leads.new_token(), pr["package"], pr["price"],
                       pr["discount_pct"], pr["net"], pr["setup"], pr["setup_price"], pr["first_total"], Q.valid_until(), created_by, notes,
                       cycle=pr["cycle"], period_total=pr["period_total"], vat_pct=Q.vat_rate_now())
    if custom is not None:
        db.update_quote(qid, custom_price=pr["price"], custom_setup=pr["setup_price"],
                        custom_year=pr["period_total"] if pr.get("year_override") else None,
                        custom_label=(custom_label or "").strip()[:80] or None,
                        scope_json=json.dumps([str(x).strip()[:300] for x in (scope or []) if str(x).strip()][:Q.MAX_SCOPE_LINES], ensure_ascii=False) if scope else None)
    db.update_lead(lead["id"], package=package, monthly_thb=pr["net"])
    return db.get_quote(qid)


def create_catalog_quote(lead, cycle: str, langs, promo_id=None, created_by: str = "agent", agent_id: int | None = None,
                         approval: str | None = None, notes: str = ""):
    """ใบเสนอราคาจากแคตตาล็อกตาม Bible — ราคาคำนวณจากตารางเท่านั้น (ไม่มีช่องใส่ราคา) · ใช้ระบบใบเสนอราคา/สัญญา/จ่ายเงิน/บัญชีเดิมทั้งหมด
    approval = 'pending' (รอหัวหน้าทีม/ผู้ดูแลอนุมัติก่อนส่ง) · None = ส่งได้เลย"""
    from . import catalog as C
    promo = C.get_promo(promo_id) if promo_id else None
    pr = C.price(cycle, langs, promo)
    ym = db.now()[:7]
    qid = db.add_quote(lead["id"], Q.number(ym, db.count_quotes_month(ym) + 1), leads.new_token(), pr["package"], pr["price"],
                       pr["discount_pct"], pr["net"], False, 0, pr["first_total"], Q.valid_until(), created_by, notes,
                       cycle=pr["cycle"], period_total=pr["period_total"], vat_pct=Q.vat_rate_now())
    db.update_quote(qid, catalog=C.KEY, languages=pr["languages"], promo_id=pr["promo_id"], promo_label=pr["promo_label"],
                    agent_id=agent_id, approval=approval)
    db.update_lead(lead["id"], package=pr["package"], monthly_thb=pr["net"])
    return db.get_quote(qid)


YEARLY_RE = re.compile(r"(รายปี|ทั้งปี|จ่ายปี|12\s*เดือน|annual|yearly|per year)", re.I)
MONTHLY_RE = re.compile(r"(รายเดือน|จ่ายเดือน|เดือนต่อเดือน|ทีละเดือน|monthly|per month)", re.I)


def propose_quote(lead, package: str = "pro", discount_pct: float = 0, setup: bool | None = None, cycle: str | None = None) -> int:
    """ร่างใบเสนอราคาราคาตาราง + ข้อเสนอให้เจ้าของกดส่ง (ไม่ส่งเองไม่ว่าโหมดไหน — โหมดเอเจนซี) · ไม่ถูกเรียกเองเมื่อลีดสนใจแล้ว
    · CFO ตรวจส่วนลด/วงเงิน · เสนอรายปีก่อน (ค่าเริ่มต้น) ยกเว้นลูกค้าขอรายเดือนเอง"""
    if cycle is None:
        last = next((e["note"] or "" for e in db.list_lead_events(lead["id"], 20) if e["kind"] == "replied"), "")
        cycle = "year" if YEARLY_RE.search(last) else ("month" if MONTHLY_RE.search(last) else Q.default_cycle())
    q = create_quote(lead, package, discount_pct, setup, created_by="ceo", cycle=cycle)
    cfo = execs.cfo_check({"price": q["price"], "discount_pct": q["discount_pct"], "cycle": cycle})
    pl = {"quote_id": q["id"], "number": q["number"], "package": q["package"], "price": q["price"], "discount_pct": q["discount_pct"],
          "net": q["net"], "setup": bool(q["setup"]), "first_total": q["first_total"], "cfo": cfo, "escalate": not cfo["ok"]}
    did = db.add_decision("ceo", "quote", f"เสนอราคา {lead['domain']} ({q['number']})",
                          execs.quote_proposal_text(lead, q, cfo, quote_url(q)), pl, lead_id=lead["id"])
    db.update_quote(q["id"], decision_id=did)
    return _maybe_auto(did)


def change_cycle(q, cycle: str, who: str = "customer") -> str:
    """ลูกค้าสลับรายปี/รายเดือนก่อนยืนยัน (แพ็กเกจ ส่วนลด Setup เดิม) · คืนข้อความผิดพลาด ('' = สำเร็จ)
    · ใบแคตตาล็อก: สลับได้ระหว่าง รายปี / 2 งวด / 4 งวด (ภาษาเดิม · โปรเดิมถ้ายังใช้กับรอบนั้นได้)"""
    if Q.is_catalog(q):
        return _catalog_cycle(q, cycle, who)
    if cycle not in Q.CYCLES:
        return "รอบบิลไม่ถูกต้อง"
    if q["status"] not in ("draft", "sent", "viewed"):
        return "ยืนยันข้อเสนอแล้ว เปลี่ยนรอบบิลไม่ได้ — ติดต่อเราเพื่อขอใบใหม่"
    if Q.cycle_of(q) == cycle:
        return ""
    if Q.is_custom(q):
        return "ใบนี้ทีมงานตั้งราคาตามที่ตกลงกันไว้ เปลี่ยนรอบบิลเองไม่ได้ — ติดต่อเราเพื่อขอใบใหม่"
    pr = Q.price_for(q["package"], q["discount_pct"], bool(q["setup"]), cycle)
    db.update_quote(q["id"], cycle=cycle, period_total=pr["period_total"], net=pr["net"], setup_price=pr["setup_price"], first_total=pr["first_total"])
    db.update_lead(q["lead_id"], monthly_thb=pr["net"])
    record(q["lead_id"], "note", f"{q['number']} เปลี่ยนเป็น{Q.CYCLES[cycle]} (ยอดแรก {pr['first_total']:,} บาท)", who)
    return ""


def _catalog_cycle(q, cycle: str, who: str) -> str:
    from . import catalog as C
    if cycle not in C.CYCLES:
        return "รอบจ่ายไม่ถูกต้อง"
    if q["status"] not in ("draft", "sent", "viewed"):
        return "ยืนยันข้อเสนอแล้ว เปลี่ยนรอบจ่ายไม่ได้ — ติดต่อตัวแทนหรือทีมเจอ.AI เพื่อขอใบใหม่"
    if Q.cycle_of(q) == cycle:
        return ""
    promo = C.get_promo(q["promo_id"]) if q["promo_id"] else None
    if promo is not None and not C.promo_usable(promo, cycle):
        promo = None
    pr = C.price(cycle, q["languages"], promo)
    db.update_quote(q["id"], cycle=cycle, period_total=pr["period_total"], net=pr["net"], price=pr["price"], first_total=pr["first_total"],
                    discount_pct=pr["discount_pct"], promo_id=pr["promo_id"], promo_label=pr["promo_label"])
    db.update_lead(q["lead_id"], monthly_thb=pr["net"])
    record(q["lead_id"], "note", f"{q['number']} เปลี่ยนเป็น{C.SHORT[cycle]} (งวดแรก {pr['first_total']:,} บาท)", who)
    return ""


REVISABLE = ("draft", "sent", "viewed", "accepted")


def revise_quote(q, package: str | None = None, discount_pct: float | None = None, setup: bool | None = None,
                 cycle: str | None = None, who: str = "owner") -> str:
    """ปรับใบเสนอราคาเดิม (ลิงก์เดิม เลขเดิม) — ใช้เมื่อเจ้าของสั่งเปลี่ยนเงื่อนไขของใบที่ยังไม่ได้จ่าย
    ใบที่ลูกค้ายืนยันแล้วต้องยืนยันใหม่ (เงื่อนไขเปลี่ยน) · ใบที่แจ้งชำระ/จ่ายแล้วแก้ไม่ได้ · คืนข้อความผิดพลาด ('' = สำเร็จ)"""
    if Q.is_catalog(q):
        return "ใบนี้ออกจากแคตตาล็อก แก้ราคาไม่ได้ — เปลี่ยนรอบจ่ายได้ในหน้าใบเสนอราคา หรือยกเลิกแล้วออกใบใหม่"
    if q["status"] not in REVISABLE:
        return {"claimed": "ลูกค้าแจ้งชำระใบนี้แล้ว — ตรวจยอดก่อน ไม่ควรเปลี่ยนเงื่อนไข", "paid": "ใบนี้ชำระแล้ว"}.get(q["status"], f"ใบนี้อยู่ในสถานะ {q['status']} แก้ไม่ได้")
    package = package if package in Q.PACKAGES else q["package"]
    disc = float(q["discount_pct"] if discount_pct is None else discount_pct)
    setup = bool(q["setup"]) if setup is None else bool(setup)
    cycle = cycle if cycle in Q.CYCLES else Q.cycle_of(q)
    if Q.is_custom(q):                               # ราคาที่เจ้าของตั้งเอง: คงราคา/Setup เดิม (ส่วนลดตารางไม่ใช้) · เปลี่ยนได้แค่แพ็กเกจฐาน/รอบบิล
        pr = Q.requote(q, cycle, package)
        disc, setup = 0.0, pr["setup"]
    else:
        pr = Q.price_for(package, disc, setup, cycle)
    was = f"{q['package']} {Q.CYCLES[Q.cycle_of(q)]} {q['first_total']:,}"
    db.update_quote(q["id"], package=package, price=pr["price"], discount_pct=pr["discount_pct"], setup=1 if setup else 0, cycle=cycle,
                    period_total=pr["period_total"], net=pr["net"], setup_price=pr["setup_price"], first_total=pr["first_total"],
                    status="sent" if q["status"] in ("accepted", "viewed") else q["status"], accepted_at=None, accepted_name=None,
                    stripe_session_id=None, valid_until=Q.valid_until(), vat_pct=Q.vat_rate_now())
    db.update_lead(q["lead_id"], package=package, monthly_thb=pr["net"])
    record(q["lead_id"], "note", f"ปรับ {q['number']}: {was} → {package} {Q.CYCLES[cycle]} {pr['first_total']:,} บาท"
           + (" (ลูกค้าต้องยืนยันใหม่)" if q["status"] == "accepted" else ""), who)
    return ""


def send_quote(q, who: str = "admin", revised: bool = False) -> str:
    lead = db.get_lead(q["lead_id"])
    if lead["status"] == "unsubscribed":
        return "ไม่ส่ง — ลูกค้าขอไม่รับการติดต่อ"
    url = quote_url(q)
    lang = lead_lang(lead)
    t = _tl(lang)
    dom, num = lead["domain"], q["number"]
    greet = lead["name"] or t("ทีม {dom}", dom=dom)
    intro = (t("ผมปรับใบเสนอราคา {number} สำหรับเว็บ {dom} ให้ใหม่ครับ (ลิงก์เดิม) ช่วยเปิดดูและยืนยันอีกครั้ง", number=num, dom=dom) if revised
             else t("ตามที่สนใจ ผมส่งใบเสนอราคาสำหรับเว็บ {dom} มาให้ครับ", dom=dom))
    body = (t("สวัสดีครับ คุณ{greet}", greet=greet) + f"\n\n{intro}\n\n{Q.summary_text(q, dom, lang)}\n\n"
            + t("เปิดดูรายละเอียด เงื่อนไข และยืนยันรับข้อเสนอได้ที่ {url}", url=url) + "\n" + t("มีคำถามตอบอีเมลนี้ได้เลยครับ") + outreach_footer(lead, lang))
    from . import deal_line
    carded = deal_line.quote_sent(q, lead, revised)                  # การ์ดใบเสนอราคาใน LINE (flag line_deal) · อีเมลยังส่งตามเดิม
    sent = _send_text(lead, (t("ปรับใบเสนอราคา {number} สำหรับ {dom}", number=num, dom=dom) if revised
                             else t("ใบเสนอราคา {number} สำหรับ {dom}", number=num, dom=dom)), body, **({"line": False} if carded else {}))
    if carded:
        sent = " และ".join(x for x in (sent, "ส่งการ์ดใน LINE แล้ว") if x)
    db.update_quote(q["id"], status="sent", sent_at=db.now())
    db.update_lead(lead["id"], status="quoted", last_contacted_at=db.now())
    _cancel_pending(lead["id"], {"outreach", "lead_review"}, f"ส่งใบเสนอราคา {q['number']} แล้ว")
    record(lead["id"], "quote_sent", f"{q['number']} · " + (sent or "ไม่มีช่องทางส่งอัตโนมัติ"), who)
    if sent:
        return f"ส่งใบเสนอราคา {q['number']} แล้ว ({sent})"
    return f"สร้างใบเสนอราคา {q['number']} แล้ว แต่ไม่มีอีเมล/LINE ที่ส่งได้ — ส่งลิงก์ {url} ให้ลูกค้าเอง"


def view_quote(q) -> None:
    if q["status"] == "sent":
        db.update_quote(q["id"], status="viewed", viewed_at=db.now())
        record(q["lead_id"], "quote_viewed", q["number"], "customer")
        try:
            from . import agent_deals
            agent_deals.on_viewed(q)                    # ใบของตัวแทน → แจ้งตัวแทนว่าลูกค้าเปิดดูแล้ว
        except Exception:
            pass


def accept_quote(q, name: str, ip: str = "") -> str:
    """ลูกค้ายืนยันรับข้อเสนอ (ชื่อ + ติ๊กยอมรับเงื่อนไข) → รอชำระ · คืนข้อความผิดพลาด ('' = สำเร็จ)"""
    if Q.is_expired(q):
        return "ใบเสนอราคานี้หมดอายุแล้ว ติดต่อเราเพื่อขอใบใหม่"
    if q["status"] not in ("sent", "viewed"):
        return "" if q["status"] in ("accepted", "claimed", "paid") else "ใบเสนอราคานี้ใช้ไม่ได้แล้ว"
    if len((name or "").strip()) < 2:
        return "กรอกชื่อผู้ยืนยัน"
    db.update_quote(q["id"], status="accepted", accepted_at=db.now(), accepted_name=name.strip()[:120], accepted_ip=ip[:64])
    record(q["lead_id"], "quote_accepted", f"{q['number']} โดย {name.strip()[:120]}", "customer")
    dom = db.get_lead(q["lead_id"])["domain"]
    alert_admins(f"✅ {dom} ยืนยันรับข้อเสนอ {q['number']} แล้ว (โดย {name.strip()[:60]}) รอชำระ {Q.baht(Q.payable(q))} บาท — เมื่อเงินเข้าแล้วกด \"ยืนยันยอดเข้า\" ระบบจะเปิดบัญชีให้",
                 f"/admin/leads/{q['lead_id']}", "lead", subject=f"✅ {dom} ยืนยันรับข้อเสนอ {q['number']} รอชำระ {Q.baht(Q.payable(q))} บาท")
    from . import deal_line
    deal_line.accepted(q["id"])
    return ""


def claim_payment(q, slip_path: str | None) -> int:
    """ลูกค้าแจ้งชำระ (แนบสลิป) → CFO เสนอ 'ยืนยันยอดเข้า' ให้เจ้าของเช็กบัญชีแล้วกดอนุมัติ → เปิดบัญชี"""
    db.update_quote(q["id"], status="claimed", claimed_at=db.now(), slip_path=slip_path, slip_note=None)
    lead = db.get_lead(q["lead_id"])
    record(lead["id"], "payment_claimed", f"{q['number']} ยอด {Q.baht(Q.payable(q))} บาท" + (" · แนบสลิป" if slip_path else ""), "customer")
    pl = {"quote_id": q["id"], "number": q["number"], "amount": Q.payable(q), "package": q["package"], "slip": bool(slip_path)}
    proposal = (f"ยืนยันยอดเข้า {Q.baht(Q.payable(q))} บาท จาก {lead['domain']} ({q['number']} · แพ็กเกจ {q['package']})\n"
                f"เช็กบัญชีรับเงินแล้วกดอนุมัติ → ระบบเปิดบัญชี+แบรนด์ และส่งอีเมลต้อนรับให้ลูกค้าเอง" + ("" if slip_path else "\nลูกค้าไม่ได้แนบสลิป"))
    did = db.add_decision("cfo", "payment", f"ยอดเข้า {Q.baht(Q.payable(q))} บาท — {lead['domain']}", proposal, pl, lead_id=lead["id"])
    alert_admins(f"💳 {lead['domain']} แจ้งชำระ {Q.baht(Q.payable(q))} บาท ({q['number']}) — เช็กบัญชีแล้วอนุมัติข้อเสนอของ CFO",
                 "/admin/decisions", "payment", subject=f"💳 {lead['domain']} แจ้งชำระ {Q.baht(Q.payable(q))} บาท รอยืนยันยอด")
    from . import deal_line
    deal_line.claimed(q["id"])
    return did


def reject_payment(q, reason: str, who: str = "admin") -> str:
    """สลิป/ยอดไม่ผ่าน → กลับไปรอชำระพร้อมเหตุผล · แจ้งลูกค้า (การ์ด LINE + อีเมล) · ปิดข้อเสนอ 'ยืนยันยอดเข้า' ของรอบนี้"""
    reason = " ".join((reason or "").split())[:200]
    if not reason:
        return "ใส่เหตุผลที่สลิปไม่ผ่านก่อน ลูกค้าจะเห็นข้อความนี้"
    with db.get_conn() as c:                             # กันชนกับคนที่กดยืนยันยอดพร้อมกัน
        n = c.execute(db.q("UPDATE quotes SET status='accepted', slip_note=? WHERE id=? AND status='claimed'"), (reason, q["id"])).rowcount
    if not n:
        return "ใบนี้ไม่ได้รอตรวจสลิปแล้ว"
    for d in db.list_decisions("proposed", 300):
        if d["kind"] == "payment" and json.loads(d["payload_json"] or "{}").get("quote_id") == q["id"]:
            db.set_decision(d["id"], "rejected", who, f"สลิปไม่ผ่าน: {reason}")
    q, lead = db.get_quote(q["id"]), db.get_lead(q["lead_id"])
    record(lead["id"], "note", f"สลิป {q['number']} ไม่ผ่าน: {reason}", who)
    from . import deal_line
    carded = deal_line.rejected(q, reason)
    t = _tl(lead_lang(lead))
    try:
        sent = _send_text(lead, t("สลิปของใบเสนอราคา {number} ยังไม่ผ่าน", number=q["number"]),
                          t("สวัสดีครับ") + "\n\n" + t("เราตรวจการชำระเงินของใบเสนอราคา {number} แล้ว ยังไม่ผ่าน: {reason}", number=q["number"], reason=t(reason)) + "\n\n"
                          + t("แนบสลิปใหม่ได้ที่ {url}", url=quote_url(q)), **({"line": False} if carded else {}))
    except Exception as e:
        sent = ""
        print(f"pipeline · แจ้งสลิปไม่ผ่านไม่สำเร็จ: {type(e).__name__}")
    told = " และ".join(x for x in (sent, "ส่งการ์ดใน LINE แล้ว" if carded else "") if x)
    return f"บันทึกว่าสลิป {q['number']} ไม่ผ่านแล้ว · " + (told or "ยังแจ้งลูกค้าไม่ได้ ไม่มีอีเมลหรือ LINE ที่ส่งถึง แจ้งลูกค้าเองด้วย")


def provision_customer(q) -> dict:
    """เปิดบัญชี (ถ้ายังไม่มี) + ตั้งแผน + สร้างแบรนด์จากโดเมนลูกค้า + เปิดคอนเทนต์อัตโนมัติแบบร่างเหมือนลูกค้ารายอื่น"""
    lead = db.get_lead(q["lead_id"])
    email = (lead["email"] or "").lower().strip() or f"{lead['domain']}@geo.local"     # ไม่มีอีเมล = ที่อยู่สมมติ ให้แอดมินแก้ทีหลัง
    tenant = db.get_tenant_by_email(email)
    temp_pw, created = None, False
    if tenant:
        tid = tenant["id"]
    else:
        temp_pw = secrets.token_urlsafe(9)
        tid = db.create_tenant(email, _hash_pw(temp_pw), lead["name"] or lead["domain"], is_admin=False)
        db.set_tenant_lang(tid, lead_lang(lead))          # อีเมลถึงลูกค้าหลังเปิดบัญชีใช้ภาษาที่เขาเลือกบนเว็บ
        created = True
    db.set_plan(tid, q["package"])
    if Q.is_custom(q) or Q.is_catalog(q):           # ราคาตั้งเอง/แคตตาล็อก Bible = บริการที่ทีมเราดูแลให้ (สิทธิ์เท่า Agency แต่ลูกค้าไม่ต้องทำเอง)
        db.set_tenant_self_serve(tid, False)
    elif q["package"] in db.SELF_SERVE_PLANS:        # ซื้อแพ็กเกจ Agency ตามตาราง = เอเจนซี/พันธมิตรที่ใช้แอปดูแลเว็บลูกค้าเอง
        db.set_tenant_self_serve(tid, True)
    existing = [b for b in db.list_all_brands() if leads.domain_of(b["domain"]) == lead["domain"]]
    if existing:
        bid = existing[0]["id"]
        b = db.get_brand(bid)
        if not b["autopilot"]:                       # แบรนด์เดิมที่ถูกพักไว้ (เช่น เคยย้อนสถานะเพราะยังไม่จ่าย) → จ่ายจริงแล้วเปิดงานกลับ
            db.set_auto_content(bid, 3)
            db.set_autopilot(bid, True, "draft", 1)
    else:
        bid = db.create_brand(tid, lead["name"] or lead["domain"], lead["site_url"], "")
        db.set_auto_content(bid, 3)
        db.set_autopilot(bid, True, "draft", 1)
    return {"tenant_id": tid, "brand_id": bid, "email": email, "temp_password": temp_pw, "created": created, "brand_new": not existing}


@office.track("cfo", lambda q, who="admin": f"ยืนยันยอด {q['number']} และเปิดบัญชี")
def confirm_payment(q, who: str = "admin") -> str:
    """เจ้าของ/CFO ยืนยันยอดเข้า → เปิดบัญชีและแบรนด์ → ลูกค้าเป้าหมายปิดดีล → อีเมลต้อนรับ"""
    if q["status"] == "paid":
        return "ใบนี้ยืนยันไปแล้ว"
    prev = [x for x in db.list_quotes(q["lead_id"]) if x["status"] == "paid" and x["id"] != q["id"]]   # ลูกค้าเดิมจ่ายใบใหม่ = อัปเกรด/เปลี่ยนรอบบิล
    prov = provision_customer(q)
    db.update_quote(q["id"], status="paid", paid_at=db.now(), tenant_id=prov["tenant_id"], brand_id=prov["brand_id"])
    lead = db.get_lead(q["lead_id"])
    db.update_lead(lead["id"], status="won", package=q["package"], monthly_thb=q["net"])
    record(lead["id"], "paid", f"{q['number']} ยอด {Q.baht(Q.payable(q))} บาท", who)
    record(lead["id"], "provisioned", f"บัญชี #{prov['tenant_id']} ({'ใหม่' if prov['created'] else 'เดิม'}) · แบรนด์ #{prov['brand_id']}", who)
    record(lead["id"], "won", (f"แคตตาล็อก {Q.cycle_label(q)} · งวดละ {Q.period_total(q):,} บาท (เทียบ {q['net']:,}/เดือน)" if Q.is_catalog(q) else
                               f"แพ็กเกจ {q['package']} " + (f"รายปี {Q.period_total(q):,} บาท/ปี (เทียบ {q['net']:,}/เดือน)" if Q.cycle_of(q) == "year" else f"{q['net']:,} บาท/เดือน")), who)
    base = public_base()
    lang = db.customer_lang(lead, db.get_tenant(prov["tenant_id"]))
    t = _tl(lang)
    dom, num = lead["domain"], q["number"]
    cyc = t("รายปี") if Q.cycle_of(q) == "year" else t("รายเดือน")
    note = ""
    if prev:
        from . import expansion
        stop = expansion.on_upgrade(db.get_quote(q["id"]), prev)
        note = f" · อัปเกรดจาก {prev[0]['number']}" + (f" · {stop}" if stop else "")
        if mailer.is_deliverable(prov["email"]) and mailer.config():
            try:
                mailer.send(prov["email"], t("อัปเกรด {dom} เรียบร้อยแล้ว", dom=dom),
                            mailer.wrap_html(t("อัปเกรดเรียบร้อยแล้ว"), "<p>" + t("เรายืนยันยอดชำระตามใบเสนอราคา {number} แล้ว บัญชีของ {dom} เปลี่ยนเป็นแพ็กเกจ {package} {cycle} ทันที และเราหยุดเก็บเงินแผนเดิมให้แล้ว",
                                                                                   number=num, dom=_html.escape(dom), package=_html.escape(q["package"]), cycle=cyc) + "</p>"
                                             + "<p>" + t("เข้าใช้งาน:") + f" <a href='{base}/login'>{base}/login</a></p>", "ข้อความนี้ส่งจากระบบของเจอ.AI", lang=lang),
                            text=t("ยืนยันยอด {number} แล้ว {dom} เปลี่ยนเป็น {package} ทันที และหยุดเก็บเงินแผนเดิมแล้ว", number=num, dom=dom, package=q["package"]))
            except Exception:
                pass
    elif mailer.is_deliverable(prov["email"]) and mailer.config():
        pw_line = ("<p>" + t("รหัสผ่านชั่วคราว: <code>{pw}</code> — เข้าแล้วเปลี่ยนได้ที่เมนู <b>บัญชี → เปลี่ยนรหัสผ่าน</b>", pw=_html.escape(prov["temp_password"])) + "</p>"
                   if prov["temp_password"] else "<p>" + t("ใช้บัญชีเดิมที่มีอยู่เข้าสู่ระบบได้เลย") + "</p>")
        html = mailer.wrap_html(t("บัญชีของ {dom} พร้อมแล้ว", dom=dom),
                                "<p>" + t("ขอบคุณที่ใช้บริการเจอ.AI ครับ เรายืนยันยอดชำระตามใบเสนอราคา {number} แล้ว", number=num) + "</p>"
                                + "<p>" + t("เข้าสู่ระบบ:") + f" <a href='{base}/login'>{base}/login</a><br>" + t("อีเมล:") + f" {_html.escape(prov['email'])}</p>{pw_line}"
                                + "<p>" + (t("ขั้นต่อไป: กรอกข้อมูลเริ่มงานครั้งเดียวที่ {url} (ราว 1 นาที) — เราจะยังไม่แตะเว็บของคุณจนกว่าคุณบอกว่าใครเป็นคนแก้เว็บและอนุมัติแผน", url=f"<a href='{base}/app/delivery'>{base}/app/delivery</a>")
                                           if _delivery_on() else
                                           t("ขั้นต่อไป: เปิดแบรนด์ของคุณในระบบ → หน้า \"ติดตั้ง\" เพื่อเชื่อม /geo, llms.txt และ sitemap เข้ากับเว็บ จากนั้นระบบจะคิดคำถาม วัดผล และร่างคอนเทนต์ให้ทุกสัปดาห์ (เริ่มเป็นโหมดร่าง คุณตรวจก่อนเผยแพร่ได้)")) + "</p>"
                                + "<p>" + t("สัญญาบริการ:") + f" <a href='{base}/q/{q['token']}/contract'>{base}/q/{q['token']}/contract</a></p>",
                                "ข้อความนี้ส่งจากระบบของเจอ.AI", lang=lang)
        try:
            mailer.send(prov["email"], t("บัญชีเจอ.AI ของ {dom} พร้อมแล้ว", dom=dom), html,
                        text=t("ยืนยันยอดชำระ {number} แล้ว เข้าสู่ระบบที่ {url} ด้วยอีเมล {email}", number=num, url=f"{base}/login", email=prov["email"]))
            note = f" · ส่งอีเมลต้อนรับถึง {prov['email']}"
        except Exception as e:
            note = f" · ส่งอีเมลต้อนรับไม่สำเร็จ ({type(e).__name__})"
    else:
        note = " · ไม่มีอีเมลจริงของลูกค้า — แจ้งรหัสเข้าใช้เอง (แก้อีเมลบัญชีที่หน้าผู้ดูแล)"
    try:
        from . import accounting
        accounting.first_receipt(db.get_quote(q["id"]))   # ฝ่ายบัญชี: ใบเสร็จ (หรือใบกำกับภาษีเมื่อเปิด VAT) ส่งให้ลูกค้าทันที
    except Exception as e:
        db.notify_admins(f"⚠️ ออกใบเสร็จ {q['number']} ไม่สำเร็จ ({type(e).__name__}) — ออกเองได้ที่หน้าบัญชี", "/admin/accounting", "payment")
    try:
        from . import success
        success.kickoff_quote(q)                       # ดูแลหลังการขายเริ่มทันที: แผน 30 วัน + Autopilot รอบแรก
    except Exception:
        pass
    try:
        from . import people
        people.save_owner(prov["tenant_id"], lead)       # จำผู้ดูแลของลูกค้ารายนี้ (ตัวแทนหรือพนักงานที่ปิดการขาย)
    except Exception as e:
        print(f"people · บันทึกผู้ดูแล {q['number']} ไม่สำเร็จ: {type(e).__name__}")
    try:
        from . import agent_handoff
        agent_handoff.on_paid(q["id"])                 # ลีดของตัวแทนขาย: เปิดใบส่งต่อ + แจ้งตัวแทน (flag agent_closing)
    except Exception:
        pass
    from . import accounting
    accounting.refresh_dates(q["tenant_id"])
    from . import deal_line
    deal_line.paid(q["id"], prov["created"], bool(prev))        # ยินดีต้อนรับ + ใบเสร็จใน LINE · แจ้งตัวแทนและหัวหน้าทีม (flag line_deal)
    if prev:
        return f"ยืนยันยอด {Q.baht(Q.payable(q))} บาทแล้ว · {lead['domain']} เป็น {q['package']} {Q.cycle_label(q)}" + note
    return (f"ยืนยันยอด {Q.baht(Q.payable(q))} บาทแล้ว · เปิดบัญชี{'ใหม่' if prov['created'] else 'เดิม'} + แบรนด์{'ใหม่' if prov['brand_new'] else 'เดิม'} "
            f"แพ็กเกจ {q['package']} · ลูกค้า {lead['domain']} ปิดดีล" + note)


# ---------- LINE: ลูกค้าทักเข้ามาเอง ----------
def _spawn(fn) -> None:
    if RUN_INLINE:
        fn()
    else:
        threading.Thread(target=fn, daemon=True).start()


def line_result_message(lead) -> str:
    rep = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {}
    sc = leads.score_audit(rep)
    top = leads.public_summary(rep, 3)
    lines = [f"ผลตรวจ {lead['domain']}: ผ่าน {sc['n_ok']} ข้อ ต้องแก้ {sc['n_fail']} ข้อ"]
    lines += [f"• {s['label']} — {s['why']}" for s in top]
    lines.append(f"ดูผลเต็ม: {result_url(lead, 'line')}")
    lines.append("อยากนัดคุย 30 นาทีให้ทีมเราพาดูผลนี้และวางแผนแก้ พิมพ์ \"สนใจ\" ได้เลยครับ")
    return "\n".join(lines)


def line_text(user_id: str, text: str, reply_token: str | None = None) -> str:
    """ข้อความจากผู้ใช้ LINE: รหัสผูกเจ้าของ · ที่อยู่เว็บ → ตรวจฟรี · 'สนใจ' → แจ้งเจ้าของนัดโทร 30 นาที (ไม่ส่งใบเสนอราคาเอง) · อื่น ๆ → วิธีใช้ · คืนชื่อกิ่งที่เดิน"""
    t = (text or "").strip()
    if t and t == line_oa.link_code():
        line_oa.set_owner(user_id)
        line_oa.reply_result(reply_token, "ผูกบัญชีเจ้าของแล้ว", "จากนี้สรุปเช้า ลีดใหม่ และข้อเสนอที่รออนุมัติจะส่งมาที่นี่")
        return "owner_linked"
    if t[:2].upper() == "ST" and t[2:].isdigit():             # รหัสทีมงาน STxxxxxxxx = ผูก LINE รับแจ้งเตือน
        msg = line_oa.link_staff_code(user_id, t)
        if msg:
            _link_reply(reply_token, msg)
            return "staff_linked"
    from . import flags
    if flags.enabled("sales_agents"):                          # ตัวแทนขายพิมพ์รหัส AGxxxxxx = ผูก LINE รับแจ้งเตือน
        from . import agents
        msg = agents.link_line(user_id, t)
        if msg:
            _link_reply(reply_token, msg)
            return "agent_linked"
    if user_id and user_id == line_oa.owner_id():          # เจ้าของพิมพ์ = สั่งงาน CEO
        return owner_command(user_id, t, reply_token)
    from . import line_plan
    if line_plan.paused(user_id):                           # คนในทีมกำลังตอบห้องนี้เอง → บอทเงียบ (บันทึกไว้ในไทม์ไลน์)
        lead = db.get_lead_by_line_user(user_id)
        if lead:
            record(lead["id"], "line", "ข้อความลูกค้าใน LINE (บอทพัก ทีมตอบเอง)", "customer")
        return "paused"
    from . import meet
    branch = meet.text(user_id, t, reply_token)              # นัด / เลื่อนนัด / ยกเลิกนัด (flag line_meet)
    if branch:
        return branch
    branch = line_plan.text(user_id, t, reply_token)        # stage 06A-1: รหัสจากรายงาน · เบอร์โทรที่ขอไว้ · ขอหยุดติดต่อ
    if branch:
        return branch
    url = leads.first_url(t)
    if url:
        return line_site_request(user_id, url, reply_token)
    lead = db.get_lead_by_line_user(user_id)
    if lead and any(k in t for k in ("สนใจ", "ราคา", "ใบเสนอ", "แพ็กเกจ", "คุยต่อ", "นัด", "อยากคุย", "โทรกลับ")) and not re.search(r"ไม่\s*สนใจ", t):
        if not lead["consent"]:
            db.update_lead(lead["id"], consent=1, contact=lead["contact"] or "LINE")
        lead_replied(lead, t, via="LINE")                                 # แจ้งเจ้าของนัดโทร · ไม่สร้างใบเสนอราคาเอง
        promise = call_reply(db.get_lead(lead["id"]))
        from . import salesbot
        if salesbot.enabled("line") and re.search(r"\?|ไหม|มั้ย|เท่าไ|อะไร|ยังไง|อย่างไร|กี่|ได้บ้าง|ต่างจาก|how|what", t, re.I):
            res = salesbot.handle("line", user_id, t, lead, noted=True)  # ถามจริง → ตอบก่อน แล้วบอกว่าเราจะติดต่อไปนัดคุย
            line_oa.reply(reply_token, [(res["answer"] + "\n\n" + promise)[:4900]])
            return "replied_answered"
        if meet.ready_for(db.get_lead(lead["id"])):                        # เลือกเวลาเองได้เลย ไม่ต้องรอทีมโทรนัด
            meet.offer(db.get_lead(lead["id"]), reply_token)
            return "replied_meet"
        line_oa.reply(reply_token, [promise])
        return "replied"
    from . import salesbot
    if salesbot.enabled("line") and len(t) >= 3 and not re.fullmatch(r"(สวัสดี\S*|hi|hello|ดีครับ|ดีค่ะ|👋|ok|โอเค)", t, re.I):
        res = salesbot.handle("line", user_id, t, lead)                    # คำถามทั่วไป → ตอบทันทีจากข้อเท็จจริงในระบบ · นอกกรอบส่งต่อเจ้าของ
        tail = "" if lead else f"\n\nอยากรู้ว่าเว็บคุณโผล่ใน AI ไหม พิมพ์ที่อยู่เว็บมาได้เลย {line_oa.bot_name()} ตรวจให้ฟรี"
        line_oa.reply(reply_token, [(res["answer"] + tail)[:4900]])
        return "salesbot_escalated" if res.get("escalate") else "salesbot"
    line_oa.reply(reply_token, [f"พิมพ์ที่อยู่เว็บของคุณมาได้เลย (เช่น example.co.th) {line_oa.bot_name()} จะตรวจ 16 ข้อที่ทำให้เว็บไม่โผล่ใน Google และคำตอบของ AI ให้ฟรี ใช้เวลาราวครึ่งนาที"])
    return "help"


def _link_reply(reply_token: str | None, msg: str) -> None:
    """ผลการผูก LINE: "หัวข้อ ✓ รายละเอียด" = สำเร็จ · ไม่มี ✓ = ผูกไม่ได้"""
    head, ok, rest = msg.partition(" ✓ ")
    if ok:
        line_oa.reply_result(reply_token, head, rest)
    else:
        line_oa.reply_result(reply_token, "ผูก LINE ไม่ได้", msg, "red")


OWNER_REPLY_WAIT = 8          # วินาที — งานเสร็จทันใช้ reply (ฟรี) ไม่ทันส่ง "กำลังทำ" แล้ว push ผลตามไป


def owner_command(user_id: str, text: str, reply_token: str | None = None) -> str:
    from . import ceo_chat
    import threading as _th
    box, done = {}, _th.Event()

    def work():
        try:
            box["r"] = ceo_chat.handle(text, "owner (LINE)")
        except Exception as e:
            box["r"] = f"CEO ทำไม่สำเร็จ: {type(e).__name__}"
        done.set()
        if box.get("late"):
            line_oa.push(user_id, [box["r"][:4900]])
    if RUN_INLINE:
        work()
    else:
        _th.Thread(target=work, daemon=False).start()
        done.wait(OWNER_REPLY_WAIT)
    if done.is_set():
        line_oa.reply(reply_token, [box["r"][:4900]])
    else:
        box["late"] = True
        line_oa.reply(reply_token, ["รับคำสั่งแล้ว กำลังทำ… เสร็จแล้วจะส่งผลตามมา"])
        if done.is_set() and not box.get("pushed"):        # เสร็จพอดีระหว่างตอบ
            line_oa.push(user_id, [box["r"][:4900]])
    return "owner_command"


def line_site_request(user_id: str, url: str, reply_token: str | None = None) -> str:
    site = leads.normalize_url(url)
    if not site:
        line_oa.reply_result(reply_token, "อ่านที่อยู่เว็บไม่ออก", "ลองพิมพ์แบบ example.co.th", "red")
        return "bad_url"
    since = (datetime.datetime.now() - datetime.timedelta(hours=leads.REUSE_AUDIT_HOURS)).isoformat(timespec="seconds")
    if db.count_line_audits_since(user_id, since) >= leads.LINE_AUDITS_PER_USER_PER_DAY:
        line_oa.reply_result(reply_token, f"วันนี้ตรวจครบ {leads.LINE_AUDITS_PER_USER_PER_DAY} เว็บแล้ว", "พรุ่งนี้ตรวจต่อได้ครับ", "blue")
        return "limit"
    dom = leads.domain_of(site)
    recent = db.find_lead_by_domain(dom)
    if recent and not leads.reusable_for(recent, line_user_id=user_id):
        mine = db.get_lead_by_line_user(user_id)        # ลีดล่าสุดของโดเมนเป็นของคนอื่น — ลองลีดล่าสุดของ LINE นี้เอง
        recent = mine if (mine and mine["domain"] == dom) else None
        # ไม่มีของตัวเอง → ห้ามผูก LINE นี้เข้าลีดคนอื่นและห้ามส่งลิงก์รายงานของเขา · ตรวจใหม่ในลีดของคนนี้เอง
    if recent and recent["audit_json"] and recent["token"] and (recent["audit_at"] or "") >= since:
        record(recent["id"], "line", f"ขอผลตรวจซ้ำ (ใช้ผลเดิมใน {leads.REUSE_AUDIT_HOURS} ชม.)", "customer")
        from . import line_scan
        line_oa.reply_messages(reply_token, line_scan.report_messages(db.get_lead(recent["id"])))
        return "cached"
    if recent:
        lid = recent["id"]
    else:
        lid = db.add_lead(site, dom, source="line")
        db.update_lead(lid, line_user_id=user_id, contact="LINE", src="line_chat")
    record(lid, "line", f"ขอตรวจ {dom}", "customer")
    line_oa.reply_result(reply_token, f"กำลังตรวจ {dom}", "รับเรื่องแล้วครับ ใช้เวลาราวครึ่งนาที เดี๋ยวส่งผลมาที่แชตนี้", "blue", "…")

    def work():
        try:
            run_lead_audit(lid, site)
            from . import line_scan
            line_oa.push_messages(user_id, line_scan.report_messages(db.get_lead(lid)))   # การ์ดรายงาน + ปุ่มขอให้ทีมงานช่วยอธิบาย
        except Exception as e:
            print(f"line-scan · ตรวจ {dom} ล้ม: {type(e).__name__}")
            from . import line_cards
            line_oa.push_messages(user_id, [line_cards.result(f"ตรวจ {dom} ไม่สำเร็จ", "ลองส่งที่อยู่เว็บมาใหม่อีกครั้ง หรือเช็กว่าเว็บเปิดได้", "red")])
    _spawn(work)
    return "started"


FOLLOW_WAIT = 4      # วินาที · เพิ่มเพื่อนจากหน้า LINE Login: follow มาถึงก่อนเบราว์เซอร์กลับมาผูกลีด จึงรอสั้นๆ แล้วส่งรายงานแทนการ์ดต้อนรับ


def _welcome(user_id: str, reply_token: str | None) -> None:
    """เพิ่มเพื่อนแล้ว: มีรายงานที่เพิ่งขอไว้ = ส่งรายงาน · ไม่มี = ข้อความทักทาย + การ์ดช่องกรอกเว็บไซต์"""
    from . import line_login, line_scan
    hello = lambda: line_oa.reply_messages(reply_token, line_scan.welcome_messages())
    from . import brand_line
    if brand_line.on_follow(user_id, reply_token):              # ผูก LINE กับแบรนด์ไว้แล้ว เพิ่งเพิ่มเพื่อน = ส่งการ์ดของแบรนด์แทน
        return
    if not line_login.gate_on():
        hello()
        return

    def work():
        if not RUN_INLINE:
            time.sleep(FOLLOW_WAIT)
        if not line_login.on_follow(user_id, reply_token):
            hello()
    _spawn(work)


def handle_line_webhook(body: dict) -> list[str]:
    """รับ event ที่ตรวจลายเซ็นแล้ว · คืนรายการกิ่งที่เดิน (ไว้ log/ทดสอบ)"""
    from . import line_menu
    out = []
    for ev in line_oa.parse_events(body):
        if not db.claim_line_event(ev.get("event_id") or ""):
            out.append("duplicate")                       # LINE ส่งซ้ำ (redelivery/retry) → ทำไปแล้ว ไม่ตอบ/ไม่ตรวจซ้ำ
            continue
        if ev["type"] == "postback" or (ev["type"] == "message" and ev["text"]):
            db.note_line_in(ev["user_id"])
        if ev["type"] == "unfollow":
            db.set_line_friend(ev["user_id"], False)
            line_menu.forget(ev["user_id"])
            for lid in db.leads_of_line_user(ev["user_id"]):
                db.add_lead_event(lid, "note", "บล็อก LINE OA แล้ว — ระบบหยุดส่งข้อความทาง LINE", "line")
            out.append("unfollow")
            continue
        if ev["type"] == "follow":
            db.set_line_friend(ev["user_id"], True)
            line_menu.forget(ev["user_id"])                        # เพิ่มเพื่อน (หรือเลิกบล็อก) = ตั้งเมนูให้ใหม่ในรอบถัดไป
            _welcome(ev["user_id"], ev["reply_token"])
            out.append("follow")
        elif ev["type"] == "message" and ev["text"]:
            out.append(line_text(ev["user_id"], ev["text"], ev["reply_token"]))
        elif ev["type"] == "postback":
            from . import agent_line, line_plan
            from . import deal_line, line_scan, meet, renew_line, team_line
            d = ev.get("data") or ""
            mod = agent_line if d.startswith("ag:") else line_scan if d.startswith("sc:") else meet if d.startswith("mt:") else deal_line if d.startswith("qt:") else renew_line if d.startswith("bl:") else team_line if d.startswith("tl:") else line_menu if d.startswith("mn:") else line_plan   # ag: = การ์ดตัวแทน · sc: = การ์ดตรวจเว็บ
            out.append(mod.postback(ev["user_id"], ev.get("data") or "", ev["reply_token"]))
        else:
            out.append(ev["type"] or "ignored")
    return out
