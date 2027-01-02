"""ช่วง C ของตัวแทนปิดการขายเอง: ขั้น ② ใบเตรียมคุย — หน้าเดียวอ่าน 10 นาทีก่อนนัด

รวมจากข้อมูลที่ระบบมีอยู่แล้ว (ผลตรวจเว็บ · ผลถาม AI · บันทึกหลังคุย) ไม่เรียก AI ที่เสียเงิน · ไม่มีข้อมูลส่วนไหน = บอกตรง ๆ ว่ายังไม่มี
ตัวแทนเลือกจุดหลักฐานที่จะโชว์ 2 จุด · ชื่อเว็บอื่นที่ AI แนะนำเป็นข้อมูลภายใน ห้ามเอ่ยชื่อกับลูกค้า
ข้อโต้แย้งมาจากหลักสูตรตอนที่ 12 (ฟัง → ยอมรับ → ถามกลับ → ชี้หลักฐาน) เลือกตามกลุ่มธุรกิจ
"""
from __future__ import annotations
import json
import re

from . import db

MAX_PICK = 2
BEATS = [("ถาม", "ให้ลูกค้าบอกคำถามที่ลูกค้าของเขาน่าจะพิมพ์ถาม AI"),
         ("ดู", "ถามคำถามนั้นกับ AI สดต่อหน้า แล้วให้ลูกค้าอ่านคำตอบเอง"),
         ("เทียบ", "โชว์ 2 จุดที่เลือกไว้ด้านล่าง ว่าอะไรทำให้ AI ยังไม่เข้าใจธุรกิจของเขา"),
         ("ชวน", "ถามเป้าหมาย ภาษา และรอบจ่ายที่สะดวก แล้วนัดวันส่งข้อเสนอ")]

# คำพูดลูกค้า · ยอมรับ · ถามกลับ · ชี้หลักฐาน (ไม่สัญญาผล · ไม่ลดราคา · ไม่ติเจ้าอื่น)
OBJ = {
    "price": ("แพง", "เข้าใจ เป็นค่าใช้จ่ายประจำ ต้องคิดให้คุ้ม", "ตอนนี้ใช้งบกับช่องทางไหนอยู่ แล้ววัดผลอย่างไร",
              "เปิดรอบจ่าย 3 แบบในข้อเสนอ และรายงานทุกสัปดาห์ที่บอกว่าจ่ายแล้วได้งานอะไร"),
    "guarantee": ("การันตีไหม", "ถามถูกแล้ว ควรถามทุกเจ้า", "ถ้าวัดผลให้ดูทุกสัปดาห์ อยากเห็นตัวเลขไหนเป็นพิเศษ",
                  "ไม่มีใครคุมคำตอบของ AI ได้ เราจึงไม่การันตี สิ่งที่ให้ได้คืองานตามแผน งานชิ้นแรกวันที่ 7 และรายงานผลจริง"),
    "later": ("ยังไม่จำเป็น", "เป็นไปได้ ถ้าลูกค้ายังมาจากช่องทางเดิมพอ", "ลูกค้าใหม่ช่วงนี้บอกไหมว่ารู้จักจากไหน",
              "ให้ดูคำถามจริงที่ AI ตอบโดยยังไม่เอ่ยถึงธุรกิจนี้"),
    "seo": ("เคยทำ SEO แล้ว", "ดีเลย งานนั้นยังมีประโยชน์", "ตอนนั้นวัดเรื่อง AI ด้วยไหม หรือวัดเฉพาะ Google",
            "ให้ดูผลตรวจเว็บข้อที่ AI ยังอ่านไม่ออก ซึ่งต่อยอดจากของเดิมได้"),
    "agency": ("เคยจ้างแล้วไม่ได้ผล", "เจอแบบนั้นมาก็ต้องระวังเป็นธรรมดา", "ครั้งก่อนติดตรงไหน ไม่เห็นงาน หรือไม่เห็นผลวัด",
               "ให้ดูแผนรายเดือนที่เขียนว่าส่งอะไรเดือนไหน และรายงานที่ลูกค้าเปิดดูเองได้"),
    "other": ("ใช้เจ้าอื่นอยู่แล้ว", "ดีแล้วที่มีคนดูแล ไม่ต้องรีบเปลี่ยน", "พอใจตรงไหน และอยากได้อะไรเพิ่ม",
              "ฝากผลตรวจฟรีไว้เทียบ ไม่ติเจ้าเดิม"),
    "diy": ("ทำเองได้", "หลายอย่างทำเองได้จริง", "มีคนในทีมที่ทำต่อเนื่องทุกสัปดาห์ไหม",
            "เปิดแผน 12 เดือนให้ดูว่างานต่อเดือนมีอะไรบ้าง"),
    "think": ("ขอคิดดูก่อน", "ได้เลย ควรคิดให้รอบคอบ", "มีเรื่องไหนที่ยังไม่ชัด หรือต้องคุยกับใครก่อน",
              "ส่งสรุปการคุยกับข้อเสนอให้ แล้วนัดวันคุยรอบต่อไปเลย"),
    "medical": ("ธุรกิจเรามีข้อกำหนดเรื่องโฆษณา", "ใช่ ต้องระวังทุกข้อความ", "ตอนนี้ใครเป็นคนตรวจข้อความก่อนเผยแพร่",
                "ทุกชิ้นให้ลูกค้าตรวจก่อนเผยแพร่ได้ และใช้เฉพาะข้อมูลที่ลูกค้ายืนยัน · คำถามข้อกฎหมายให้ขอความช่วยเหลือจากทีม"),
    "platform": ("ลูกค้ามาจากแพลตฟอร์มจองอยู่แล้ว", "แพลตฟอร์มยังสำคัญ ไม่ต้องเลิก", "สัดส่วนลูกค้าที่ติดต่อตรงตอนนี้ประมาณเท่าไร",
                 "ให้ดูว่าเวลาถาม AI คำตอบอ้างเว็บไหน และมีเว็บของธุรกิจเองหรือไม่"),
    "referral": ("ลูกค้ามาจากการบอกต่อ", "บอกต่อคือช่องทางที่ดีที่สุด", "คนที่ได้รับการแนะนำมา เขาค้นหาข้อมูลก่อนโทรไหม",
                 "ลองถาม AI ด้วยชื่อธุรกิจตรง ๆ แล้วดูว่าข้อมูลที่ตอบถูกไหม"),
}
IND_OBJ = {"clinic": ["medical", "agency", "guarantee", "price"], "food": ["later", "price", "diy", "platform"], "hotel": ["platform", "price", "seo", "guarantee"],
           "property": ["referral", "price", "seo", "guarantee"], "education": ["referral", "diy", "price", "guarantee"],
           "pro": ["referral", "later", "guarantee", "think"], "shop": ["platform", "price", "diy", "seo"], "home": ["referral", "later", "price", "guarantee"]}
DEFAULT_OBJ = ["price", "guarantee", "later", "think"]

_GUESS = (("clinic", r"clinic|dental|dent\b|medical|hospital|beauty|skin|คลินิก|ทันต|โรงพยาบาล|ความงาม"), ("hotel", r"hotel|resort|hostel|villa|โรงแรม|รีสอร์ต|ที่พัก"),
          ("food", r"restaurant|cafe|coffee|food|bistro|ร้านอาหาร|คาเฟ่"), ("property", r"property|estate|condo|realty|warehouse|อสังหา|คอนโด|โกดัง|บ้านมือสอง"),
          ("education", r"school|academy|tutor|course|โรงเรียน|สถาบัน|ติว"), ("pro", r"law|account|audit|legal|บัญชี|ทนาย|กฎหมาย"),
          ("home", r"roof|clean|repair|garden|build|ช่าง|รับเหมา|ซ่อม|ทำความสะอาด"), ("shop", r"shop|store|mall|ร้านค้า|ร้านออนไลน์"))


def _j(raw) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def saved(lead) -> dict:
    return _j(lead["agent_prep_json"] if "agent_prep_json" in lead.keys() else None)


def guess_industry(lead, prompts: list[str]) -> str:
    """เดาจากชื่อเว็บและคำถามที่เคยถาม AI — ตัวแทนเปลี่ยนเองได้ · เดาไม่ออก = ว่าง"""
    t = " ".join([lead["domain"] or "", *prompts]).lower()
    return next((k for k, rx in _GUESS if re.search(rx, t)), "")


def evidence(lead) -> dict:
    """หลักฐานจากระบบ: ข้อที่ตกของเว็บ + คำถามที่ AI ตอบแล้วไม่เจอธุรกิจนี้"""
    from . import deep_audit, leads
    rep = _j(lead["audit_json"])
    ai = deep_audit.tier2(lead) or {}
    rows = [r for r in (ai.get("rows") or []) if isinstance(r, dict) and "status" in r and r.get("prompt")]
    miss = [r["prompt"][:200] for r in rows if not (r.get("cited") or r.get("named"))]
    hit = [r["prompt"][:200] for r in rows if r.get("cited") or r.get("named")]
    checks = rep.get("checks") or []
    fails = leads.public_summary(rep, limit=6)
    rivals = sorted(((d, n) for d, n in (ai.get("comp_mentions") or {}).items() if n), key=lambda x: -x[1])[:5]
    pts = [{"key": f"web:{f['key']}", "kind": "ผลตรวจเว็บ", "label": f["label"], "why": f["why"]} for f in fails if f.get("label")]
    pts += [{"key": f"ai:{i}", "kind": "ถาม AI แล้วไม่เจอ", "label": q, "why": ""} for i, q in enumerate(miss[:6])]
    return {"checked": bool(checks), "n_checks": len(checks), "n_fail": sum(1 for c in checks if c.get("status") == "fail"), "fails": fails,
            "asked": len(rows), "engine": deep_audit.ENGINE_LABEL.get(ai.get("engine"), "AI"), "ai_at": (ai.get("finished_at") or ai.get("at") or "")[:10],
            "miss": miss, "hit": hit, "rivals": rivals, "points": pts}


def build(p, lead, ind: str | None = None) -> dict:
    from . import agents as A, agent_deals as AD
    s, ev = saved(lead), evidence(lead)
    ind = ind if ind in A.INDUSTRIES else (s.get("ind") if s.get("ind") in A.INDUSTRIES else guess_industry(lead, ev["miss"] + ev["hit"]))
    keys = {x["key"] for x in ev["points"]}
    picks = [k for k in (s.get("picks") or []) if k in keys]
    ask = ev["miss"][0] if ev["miss"] else (A.INDUSTRY_ASK[ind][0] if ind in A.INDUSTRY_ASK else "")
    evs = [e for e in db.list_lead_events(lead["id"], 30) if e["kind"] == "agent_note"]
    return {**ev, "ind": ind, "ind_guessed": bool(ind) and not s.get("ind"), "picks": picks, "picked": [x for x in ev["points"] if x["key"] in picks],
            "ask": ask, "ask_from": "คำถามที่ AI ยังไม่เอ่ยถึงธุรกิจนี้" if ev["miss"] else "คำถามตัวอย่างของกลุ่มธุรกิจนี้",
            "objections": [dict(zip(("say", "accept", "ask", "proof"), OBJ[k])) for k in IND_OBJ.get(ind, DEFAULT_OBJ)],
            "beats": BEATS, "call": AD.call_of(lead), "notes": [e["note"] for e in evs[:3]]}


def save(p, lead_id: int, ind: str, picks: list[str]) -> str:
    from . import agents as A
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return "ไม่พบดีลนี้"
    keys = {x["key"] for x in evidence(lead)["points"]}
    picks = list(dict.fromkeys(k for k in picks if k in keys))
    if len(picks) > MAX_PICK:
        return f"เลือกได้ไม่เกิน {MAX_PICK} จุด — โชว์น้อยแต่ชัด ลูกค้าจำได้มากกว่า"
    d = {"ind": ind if ind in A.INDUSTRIES else "", "picks": picks, "at": db.now()}
    db.update_lead(lead_id, agent_prep_json=json.dumps(d, ensure_ascii=False))
    return "บันทึกใบเตรียมคุยแล้ว"
