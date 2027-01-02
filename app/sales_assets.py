"""ของที่ตัวแทนใช้ปิดการขาย (ช่วง B+): แผนงาน 12 เดือน · การ์ดเคสลูกค้าจริง

แผน 12 เดือน (ขั้น ③½)
  ร่างจากแม่แบบที่ล็อกขอบเขตตามแคตตาล็อก + ผลตรวจเว็บ + คำถามที่ถาม AI ของลีด — ไม่เรียก AI ที่เสียเงิน
  ตัวแทนแก้ได้เฉพาะ "งานที่ทำ" รายเดือน กับรายการคำถามเป้าหมาย · "ส่งมอบ/วัดผล" ล็อกตามแคตตาล็อก
  ทุกข้อความผ่านตัวตรวจคำต้องห้าม (สัญญาอันดับ/จำนวนลูกค้า/ยอดขาย) · ลูกค้าเห็นเมื่อตัวแทนกดยืนยันแล้วเท่านั้น

การ์ดเคส (หลักฐานจากลูกค้าจริง เช่น JKP Property)
  สร้างจากผลถาม AI จริงที่ระบบเก็บไว้ (ai_visibility) พร้อมวันที่ตรวจและ AI ตัวไหน · คำถามที่หลุดก็ไม่ซ่อน
  เผยแพร่ (ตัวแทน/หน้าข้อเสนอ/ลิงก์สาธารณะ) ได้เมื่อเจ้าของบันทึกว่าได้หนังสือยินยอมแล้วเท่านั้น
  ข้อความผลลัพธ์ทางธุรกิจ (เช่น "ได้ลูกค้า 2 ราย") แสดงเมื่อเจ้าของยืนยันว่ามีหลักฐานเป็นลายลักษณ์อักษรแยกอีกชั้น
"""
from __future__ import annotations
import json
import re
import secrets

from . import db

# ---------------------------------------------------------------- ตัวตรวจคำสัญญา
# นอกจากคำต้องห้ามกลาง (execs.FORBIDDEN) แผนงานห้ามพูดถึงผลลัพธ์ที่เราคุมไม่ได้เป็นตัวเลข/เป้า
PROMISE = re.compile(r"(?:อันดับ\s*(?:ที่\s*)?\d|อันดับ\s*(?:แรก|หนึ่ง)|หน้าแรก|ติด\s*top|top\s*\d"
                     r"|ลูกค้า\s*(?:ใหม่\s*)?(?:เพิ่ม\s*)?\d+\s*(?:ราย|คน)|ได้ลูกค้า|ยอดขาย\s*(?:เพิ่ม|โต)"
                     r"|เพิ่มยอดขาย|ขายได้มากขึ้น|ขายดีขึ้น|รับรองผล|แน่นอน\s*100|100\s*%)", re.I)


def bad_words(text: str) -> str:
    """คืนคำที่เจอ ("" = ผ่าน)"""
    from . import execs
    t = text or ""
    m = execs.FORBIDDEN.search(t) or PROMISE.search(t)
    return m.group(0).strip() if m else ""


# ---------------------------------------------------------------- แผน 12 เดือน
PLAN_NOTE = "แผนงานเบื้องต้น ผลลัพธ์ขึ้นกับหลายปัจจัย ไม่ใช่การรับประกันอันดับ การถูกแนะนำ หรือจำนวนลูกค้า"
MAX_Q = 10
MAX_DO = 400
QUARTERS = (3, 6, 9, 12)

# (หัวข้อ, งานที่ทำ, ส่งมอบ) — "งานที่ทำ" ตัวแทนแก้ถ้อยคำได้ · หัวข้อ/ส่งมอบ ล็อก
TEMPLATE = [
    ("ตั้งต้นและงานชิ้นแรก", "ตรวจเว็บเต็มรูปแบบ ยืนยันคำถามเป้าหมายร่วมกับลูกค้า และเริ่มแก้ข้อที่ตกจากผลตรวจ{fails}",
     "งานชิ้นแรกภายในวันที่ 7 · รายงานตั้งต้น (ก่อนเริ่ม)"),
    ("ข้อมูลธุรกิจที่ AI อ่านเข้าใจ", "ปรับข้อมูลธุรกิจ บริการ พื้นที่ให้บริการ และช่องทางติดต่อบนเว็บให้ครบ ตรงกัน และอ่านง่ายสำหรับ AI",
     "รายการหน้าที่ปรับแล้วพร้อมลิงก์"),
    ("คอนเทนต์ตอบคำถามชุดแรก", "สร้างคอนเทนต์ตอบคำถามเป้าหมายชุดแรก โดยเริ่มจากคำถามที่ลูกค้าของธุรกิจถามบ่อยที่สุด",
     "คอนเทนต์ชุดแรกพร้อมลิงก์ · สรุปไตรมาสที่ 1"),
    ("ขยายคำถามที่ยังไม่ถูกแนะนำ", "ทำคอนเทนต์เพิ่มสำหรับคำถามเป้าหมายที่ AI ยังไม่แนะนำธุรกิจ",
     "คอนเทนต์ชุดที่ 2 พร้อมลิงก์"),
    ("ปรับหน้าที่ AI หยิบไปอ้าง", "ดูว่า AI อ้างหน้าแบบไหนในคำตอบ แล้วปรับหน้าของธุรกิจให้ตอบตรงประเด็นและเป็นปัจจุบัน",
     "รายการหน้าที่ปรับพร้อมเหตุผล"),
    ("สรุปครึ่งปีและทบทวนคำถาม", "ทบทวนคำถามเป้าหมายกับลูกค้า เพิ่มคำถามใหม่ที่ตรงกับบริการหลัก และตัดคำถามที่ไม่ใช่กลุ่มลูกค้า",
     "สรุปครึ่งปี · ชุดคำถามเป้าหมายที่ปรับแล้ว"),
    ("คอนเทนต์ตามคำถามชุดใหม่", "สร้างคอนเทนต์ตอบคำถามเป้าหมายชุดที่ปรับใหม่",
     "คอนเทนต์ชุดที่ 3 พร้อมลิงก์"),
    ("ทำข้อมูลเดิมให้เป็นปัจจุบัน", "อัปเดตราคา บริการ ผลงาน และคำถามที่พบบ่อยบนหน้าเดิม ให้ข้อมูลที่ AI อ่านเป็นข้อมูลล่าสุด",
     "รายการหน้าที่อัปเดต"),
    ("สรุปไตรมาสที่ 3", "เทียบผลกับตอนเริ่มต้น และเลือกคำถามที่จะเน้นช่วงท้ายปี",
     "สรุปไตรมาสที่ 3"),
    ("ต่อยอดคำถามที่ได้ผล", "ทำคอนเทนต์ต่อยอดจากคำถามที่ AI เริ่มแนะนำธุรกิจ ให้ครอบคลุมคำถามใกล้เคียง",
     "คอนเทนต์ชุดที่ 4 พร้อมลิงก์"),
    ("ปรับตามผลวัด", "แก้หน้าและคอนเทนต์ที่ผลวัดยังไม่ขยับ ตามข้อมูลจากรายงานรายสัปดาห์",
     "รายการงานที่ปรับพร้อมเหตุผล"),
    ("สรุปทั้งปีและแผนปีถัดไป", "สรุปผลทั้งปีเทียบกับตอนเริ่มต้น และเสนอแผนปีถัดไป",
     "รายงานสรุปทั้งปี · ร่างแผนปีถัดไป"),
]


def _lead_questions(lead) -> list[str]:
    """คำถามที่เคยถาม AI ให้ลีดนี้ (รายงานเต็มชั้น 2) — ไม่มี = ว่าง ให้ตัวแทนใส่เอง"""
    try:
        raw = lead["deep_ai_json"] if "deep_ai_json" in lead.keys() else None
        rows = (json.loads(raw) if raw else {}).get("rows") or []
    except (ValueError, TypeError, AttributeError):
        rows = []
    out = []
    for r in rows:
        t = (r.get("prompt") or "").strip()
        if t and t not in out:
            out.append(t[:200])
    return out[:MAX_Q]


def _lead_fails(lead, n: int = 3) -> list[str]:
    from . import leads
    try:
        rep = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {}
    except (ValueError, TypeError):
        rep = {}
    return [x["label"] for x in leads.public_summary(rep, limit=n) if x.get("label")]


def _measure(m: int, k: int) -> str:
    """รายงานทุกสัปดาห์บอกครั้งเดียวที่หัวตาราง · ในตารางบอกเฉพาะเดือนที่วัดต่างจากปกติ"""
    if m == 1:
        return f"วัดครั้งแรก (ก่อนเริ่ม) คำถามเป้าหมาย {k} ข้อ" if k else "วัดครั้งแรก (ก่อนเริ่ม)"
    if m in QUARTERS:
        return "เทียบผลกับตอนเริ่มต้น"
    return ""


def draft_plan(q, lead) -> dict:
    from . import quotes as Q
    c = Q.catalog_info(q)
    fails = _lead_fails(lead)
    qs = _lead_questions(lead)
    langs = c["lang_names"]
    months = []
    for i, (title, do, deliver) in enumerate(TEMPLATE, 1):
        d = do.format(fails=(": " + " · ".join(fails)) if fails else "")
        if c["n_langs"] > 1 and i in (2, 3, 4, 7, 10):
            d += f" ในทุกภาษาที่เลือก ({langs})"
        months.append({"m": i, "title": title, "do": d, "deliver": deliver})
    return {"v": 1, "status": "draft", "questions": qs, "months": months, "langs": langs,
            "created_at": db.now(), "confirmed_at": "", "by": ""}


def get_plan(q) -> dict | None:
    raw = q["work_plan"] if "work_plan" in q.keys() else None
    if not raw:
        return None
    try:
        p = json.loads(raw)
    except (ValueError, TypeError):
        return None
    k = len(p.get("questions") or [])
    for x in p.get("months") or []:
        x["measure"] = _measure(x["m"], k)
    return p


def public_plan(q) -> dict | None:
    """ที่ลูกค้าเห็นบนหน้าใบเสนอราคา — เฉพาะแผนที่ตัวแทนยืนยันแล้ว"""
    p = get_plan(q)
    return p if p and p.get("status") == "confirmed" else None


def _editable(q) -> str:
    from . import quotes as Q
    if not Q.is_catalog(q):
        return "แผน 12 เดือนใช้กับใบเสนอราคาจากแคตตาล็อกเท่านั้น"
    if q["status"] not in ("draft", "sent", "viewed"):
        return "ลูกค้ายืนยันใบนี้แล้ว แผนถูกล็อกตามที่ส่งไป"
    return ""


def make_plan(q, lead, who: str) -> tuple[dict | None, str]:
    err = _editable(q)
    if err:
        return None, err
    if get_plan(q):
        return get_plan(q), "มีแผนอยู่แล้ว"
    p = draft_plan(q, lead)
    p["by"] = who
    db.update_quote(q["id"], work_plan=json.dumps(p, ensure_ascii=False))
    return p, "สร้างร่างแผน 12 เดือนแล้ว — อ่าน แก้ถ้อยคำ แล้วกดยืนยันก่อนส่งให้ลูกค้า"


def save_plan(q, questions_text: str, dos: dict, who: str, confirm: bool = False) -> str:
    """แก้คำถาม/งานรายเดือน · แก้แล้วกลับเป็นร่าง (ลูกค้าไม่เห็นจนกว่าจะยืนยันอีกครั้ง)"""
    err = _editable(q)
    if err:
        return err
    p = get_plan(q)
    if not p:
        return "ยังไม่มีแผน — กดสร้างแผนก่อน"
    qs = []
    for line in (questions_text or "").splitlines():
        t = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", line).strip()
        if t and t not in qs:
            if len(t) > 200:
                return "คำถามแต่ละข้อยาวไม่เกิน 200 ตัวอักษร"
            qs.append(t)
    if len(qs) > MAX_Q:
        return f"คำถามเป้าหมายไม่เกิน {MAX_Q} ข้อ"
    if confirm and len(qs) < 3:
        return "ใส่คำถามเป้าหมายอย่างน้อย 3 ข้อก่อนยืนยัน (คำถามที่ลูกค้าของธุรกิจพิมพ์ถาม AI จริง)"
    for t in qs:
        w = bad_words(t)
        if w:
            return f"คำถาม \"{t[:40]}\" มีคำที่ใช้ไม่ได้ ({w})"
    for x in p["months"]:
        if str(x["m"]) in dos:
            t = re.sub(r"\s+", " ", dos[str(x["m"])] or "").strip()
            if not t:
                return f"เดือนที่ {x['m']}: งานที่ทำต้องไม่ว่าง"
            if len(t) > MAX_DO:
                return f"เดือนที่ {x['m']}: ยาวเกิน {MAX_DO} ตัวอักษร"
            w = bad_words(t)
            if w:
                return f"เดือนที่ {x['m']}: มีคำที่สัญญาผลลัพธ์ ({w}) — แผนบอกได้แค่งานที่ทำและสิ่งที่วัด"
            x["do"] = t
        x.pop("measure", None)
    p["questions"] = qs
    p["status"] = "confirmed" if confirm else "draft"
    p["confirmed_at"] = db.now() if confirm else ""
    p["by"] = who
    db.update_quote(q["id"], work_plan=json.dumps(p, ensure_ascii=False))
    return "ยืนยันแผนแล้ว — ลูกค้าเห็นแผนในหน้าใบเสนอราคาและ PDF" if confirm else "บันทึกร่างแล้ว (ลูกค้ายังไม่เห็นจนกว่าจะกดยืนยัน)"


# ---------------------------------------------------------------- การ์ดเคส
KEY = "case_cards"
CASE_NOTE = "ผลของลูกค้ารายหนึ่ง ณ วันที่ตรวจ ไม่ใช่การรับประกันผลสำหรับธุรกิจอื่น"


def list_cases() -> list[dict]:
    try:
        return json.loads(db.get_setting(KEY) or "[]")
    except (ValueError, TypeError):
        return []


def _save(cases: list) -> None:
    db.set_setting(KEY, json.dumps(cases, ensure_ascii=False))


def get_case(cid: str) -> dict | None:
    return next((c for c in list_cases() if c.get("id") == cid), None)


def brand_options() -> list[dict]:
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT b.id, b.name, b.domain, (SELECT COUNT(*) FROM ai_visibility v WHERE v.brand_id=b.id) AS n "
                              "FROM brands b ORDER BY b.name")).fetchall()
    return [dict(r) for r in rows]


def add_case(brand_id: int, title: str, who: str) -> tuple[dict | None, str]:
    title = re.sub(r"\s+", " ", title or "").strip()[:80]
    b = next((x for x in brand_options() if x["id"] == brand_id), None)
    if not b:
        return None, "ไม่พบแบรนด์นี้"
    if not title:
        title = b["name"]
    c = {"id": secrets.token_urlsafe(8), "brand_id": brand_id, "title": title, "consent": False, "consent_note": "",
         "consent_on": "", "claim": "", "claim_ok": False, "on_quote": False, "created_at": db.now(), "by": who}
    _save(list_cases() + [c])
    return c, "สร้างการ์ดเคสแล้ว — ยังไม่เผยแพร่จนกว่าจะบันทึกว่าได้หนังสือยินยอม"


def update_case(cid: str, who: str, **f) -> str:
    cases = list_cases()
    c = next((x for x in cases if x.get("id") == cid), None)
    if not c:
        return "ไม่พบการ์ดเคสนี้"
    if "claim" in f:
        t = re.sub(r"\s+", " ", f["claim"] or "").strip()[:200]
        if t and (re.search(r"การันตี|รับประกัน|ทุกราย|แน่นอน", t)):
            return "ข้อความผลลัพธ์ต้องเล่าผลของลูกค้ารายนี้ ห้ามมีคำรับประกัน"
        c["claim"] = t
    if "consent" in f:
        on = bool(f["consent"])
        note = re.sub(r"\s+", " ", f.get("consent_note") or "").strip()[:200]
        if on and not note:
            return "ใส่รายละเอียดหนังสือยินยอม (เลขที่/วันที่ลงนาม ขอบเขตที่อนุญาต) ก่อนเปิดเผยแพร่"
        c["consent"], c["consent_note"] = on, note if on else c.get("consent_note", "")
        c["consent_on"] = db.now()[:10] if on else ""
    for k in ("claim_ok", "on_quote"):
        if k in f:
            c[k] = bool(f[k])
    if c["claim_ok"] and not c["claim"]:
        c["claim_ok"] = False
    c["updated_by"], c["updated_at"] = who, db.now()
    _save(cases)
    return "บันทึกการ์ดเคสแล้ว"


def delete_case(cid: str) -> str:
    _save([c for c in list_cases() if c.get("id") != cid])
    return "ลบการ์ดเคสแล้ว"


def _reports(brand_id: int) -> list[dict]:
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT checked_at, report FROM ai_visibility WHERE brand_id=? ORDER BY checked_at"), (brand_id,)).fetchall()
    out = []
    for r in rows:
        try:
            rep = json.loads(r["report"] or "{}")
        except (ValueError, TypeError):
            continue
        if rep.get("asked"):
            out.append(rep)
    return out


def _by_question(rep: dict) -> dict:
    from . import ai_visibility as V
    qs = {}
    for r in rep.get("rows") or []:
        if r.get("status") not in (V.CITED, V.NAMED, V.ABSENT):
            continue
        d = qs.setdefault(r["question"], {"question": r["question"], "engines": [], "asked": []})
        lab = V.ENGINES.get(r["engine"], {}).get("label", r["engine"])
        d["asked"].append(lab)
        if r.get("named") or r.get("cited"):
            d["engines"].append(lab)
    return qs


def build_card(c: dict) -> dict | None:
    """ข้อมูลการ์ดจากผลถาม AI จริง: ครั้งแรก vs ล่าสุด · ทุกคำถามที่ถามในครั้งล่าสุด (หลุดก็แสดง)"""
    reps = _reports(c["brand_id"])
    if not reps:
        return None
    first, last = reps[0], reps[-1]
    fq, lq = _by_question(first), _by_question(last)
    rows = sorted(lq.values(), key=lambda d: (-len(d["engines"]), d["question"]))
    for d in rows:
        d["before"] = bool(fq.get(d["question"], {}).get("engines")) if d["question"] in fq else None
    hit = lambda qs: sum(1 for d in qs.values() if d["engines"])
    return {"title": c["title"], "first_at": first["checked_at"][:10], "last_at": last["checked_at"][:10],
            "first_hit": hit(fq), "first_n": len(fq), "last_hit": hit(lq), "last_n": len(lq), "rows": rows,
            "same": first is last, "claim": c["claim"] if c.get("claim_ok") else "", "note": CASE_NOTE}


def published() -> list[dict]:
    """การ์ดที่เผยแพร่ได้ (มีหนังสือยินยอม + มีผลตรวจจริง)"""
    out = []
    for c in list_cases():
        if c.get("consent"):
            card = build_card(c)
            if card:
                out.append({**card, "id": c["id"], "on_quote": c.get("on_quote")})
    return out


def quote_card() -> dict | None:
    return next((x for x in published() if x.get("on_quote")), None)
