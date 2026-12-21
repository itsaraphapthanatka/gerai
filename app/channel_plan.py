"""แผนช่องทางรายเดือน — จากสัดส่วนแหล่งที่ AI อ้าง (citation_types.summarize) → ทำคอนเทนต์ช่องทางไหน กี่ชิ้น

หลักคิด: ดูเฉพาะคำตอบที่ AI "ไม่ได้อ้างเรา" แล้วนับว่ามันใช้แหล่งประเภทไหนตอบแทน
ประเภทที่ถูกใช้มากในช่องว่างพวกนี้ = ช่องทางที่ถ้าเราไปมีตัวตน จะมีโอกาสถูกหยิบแทนเจ้าอื่นมากที่สุด
  1. น้ำหนักของช่องทาง = จำนวนคำตอบที่ไม่มีเรา ที่มีแหล่งประเภทของช่องทางนั้น
  2. แบ่งงบชิ้นงานของเดือนตามน้ำหนัก (ปัดแบบเศษเหลือมากสุดได้ก่อน ให้รวมได้ตรงงบ)
  3. ช่องทางที่น้ำหนัก ≥ 10% ได้อย่างน้อย 1 ชิ้น · ต่ำกว่านั้นไม่ทำเดือนนี้
  4. ทุกช่องทางผูกคำถามเป้าหมาย (คำถามที่แหล่งประเภทนั้นโผล่ตอนไม่มีเรามากสุดก่อน)
ข้อมูลยังน้อย (citation_types.MIN_ANSWERS) = ไม่วางแผน — สัดส่วนจากไม่กี่สิบคำตอบแกว่งจนพาไปผิดทาง
ทุกฟังก์ชันไม่ยิงเน็ต ไม่แตะ DB — เทสต์ได้ตรง ๆ
"""
from __future__ import annotations

import math

from . import citation_types as ct

AUTO, SOON, MANUAL = "auto", "soon", "manual"
# ลำดับ = ลำดับที่แสดง · who: ใครทำตอนนี้ (soon = ตอนนี้คนทำ ระบบจะทำเองในระยะที่ระบุ)
CHANNELS = {
    "article":    {"label": "บทความบนเว็บ",           "types": (ct.CORPORATE,),                   "who": AUTO,
                   "how": "Autopilot เขียนและเผยแพร่บนเว็บของเรา"},
    "comparison": {"label": "หน้าเปรียบเทียบ",         "types": (ct.COMPETITOR,),                  "who": AUTO,
                   "how": "Autopilot เขียนเป็นหน้าเปรียบเทียบ (ไม่เอ่ยชื่อคู่แข่ง)"},
    "social":     {"label": "โพสต์โซเชียล",            "types": (ct.SOCIAL,),                      "who": SOON,
                   "how": "ระบบเขียนโพสต์ให้ · ตอนนี้คัดลอกไปโพสต์เอง · ระบบจะโพสต์ให้เมื่อได้สิทธิ์จาก Meta"},
    "review":     {"label": "ขอรีวิวจากลูกค้าจริง",     "types": (ct.UGC,),                         "who": AUTO,
                   "how": "ระบบส่งอีเมลชวนลูกค้าตัวจริงที่ยินยอมแล้วไปรีวิว · ห้ามโพสต์รีวิวแทนลูกค้า"},
    "press":      {"label": "ข่าวประชาสัมพันธ์",        "types": (ct.EDITORIAL,),                   "who": MANUAL,
                   "how": "ส่งข่าวให้สื่อที่ AI อ้าง (คนทำ · บางสื่อคิดเงิน)"},
    "directory":  {"label": "ไดเรกทอรี/หน่วยงาน",      "types": (ct.REFERENCE, ct.INSTITUTIONAL),  "who": MANUAL,
                   "how": "ลงข้อมูลแบรนด์ในไดเรกทอรี/สมาคมที่ AI อ้าง (ครั้งเดียวต่อแห่ง)"},
}
ARTICLES = ("article", "comparison")   # ช่องทางที่ Autopilot เขียนเป็นบทความบนเว็บ (นับจำนวนบทความต่อรอบจากตรงนี้)
WEEKS = 4                 # Autopilot รันสัปดาห์ละครั้ง → งานอัตโนมัติต่อรอบ = งานของเดือน ÷ 4
MIN_SHARE = 10            # น้ำหนักต่ำกว่านี้ (%) ไม่ทำเดือนนี้
DEFAULT_BUDGET = 12       # ชิ้นงานต่อเดือนต่อแบรนด์ (ทุกช่องทางรวมกัน) — ไม่เกินโควตาคอนเทนต์ของแพ็กเกจ
MAX_PER_ROUND = 5         # เพดานบทความที่ Autopilot เขียนต่อรอบ ไม่ว่าแผนจะว่าเท่าไหร่
TOP_QUESTIONS = 5


def budget_for(content_month: int | None) -> int:
    """งบชิ้นงานต่อเดือน = ค่าเริ่มต้น แต่ไม่เกินโควตาคอนเทนต์ของแพ็กเกจ (ไม่มีโควตา = ค่าเริ่มต้น)"""
    if not content_month or content_month <= 0:
        return DEFAULT_BUDGET
    return max(1, min(DEFAULT_BUDGET, int(content_month)))


def _alloc(weights: dict, budget: int, min_share: int) -> dict:
    """แบ่งงบตามน้ำหนัก: ช่องทางที่ผ่านเกณฑ์ได้ ≥ 1 · รวมเท่างบพอดี · ผ่านเกณฑ์มากกว่างบ = เอาตัวหนักสุดก่อน"""
    total = sum(weights.values())
    if not total or budget <= 0:
        return {}
    ok = sorted((k for k, w in weights.items() if w and 100 * w / total >= min_share), key=lambda k: -weights[k])
    ok = ok[:budget]
    if not ok:
        return {}
    sub = sum(weights[k] for k in ok)
    out = {k: 1 for k in ok}                                    # ขั้นต่ำ 1 ชิ้น
    left = budget - len(ok)
    raw = {k: left * weights[k] / sub for k in ok}
    for k in ok:
        out[k] += int(raw[k])
    rest = budget - sum(out.values())
    for k in sorted(ok, key=lambda k: -(raw[k] - int(raw[k])))[:rest]:
        out[k] += 1
    return out


def make(summary: dict, budget: int = DEFAULT_BUDGET, min_share: int = MIN_SHARE) -> dict:
    """แผนของเดือนจากผลสรุปแหล่งอ้างอิง — ข้อมูลไม่พอ = ready False พร้อมเหตุผล ไม่เดา"""
    if not summary.get("enough"):
        return {"ready": False, "reason": "not_enough", "answers": summary.get("answers", 0),
                "min_answers": summary.get("min_answers", ct.MIN_ANSWERS), "channels": [], "budget": budget}
    types = {t["type"]: t for t in summary.get("types") or []}
    # ถูกอ้างครบทุกคำตอบแล้ว (ไม่มีช่องว่าง) → ใช้การโผล่ทั้งหมดแทน เพื่อรักษาตำแหน่งในแหล่งที่ AI ใช้อยู่
    basis = "gap" if summary.get("gap_answers") else "answers"
    weights = {k: sum((types.get(t) or {}).get(basis, 0) for t in spec["types"]) for k, spec in CHANNELS.items()}
    total = sum(weights.values())
    if not total:
        return {"ready": False, "reason": "no_gap", "answers": summary.get("answers", 0),
                "min_answers": summary.get("min_answers", ct.MIN_ANSWERS), "channels": [], "budget": budget}
    alloc = _alloc(weights, budget, min_share)
    channels = []
    for k, spec in CHANNELS.items():
        qs = []
        for q in summary.get("questions") or []:
            src = q.get("gap_types" if basis == "gap" else "types") or {}
            n = sum(src.get(t, 0) for t in spec["types"])
            if n:
                qs.append({"question": q["question"], "n": n})
        qs.sort(key=lambda x: (-x["n"], x["question"]))
        hosts = sorted((h for t in spec["types"] for h in (types.get(t) or {}).get("hosts") or []), key=lambda h: -h["n"])
        channels.append({
            "key": k, "label": spec["label"], "who": spec["who"], "how": spec["how"], "types": list(spec["types"]),
            "weight": weights[k], "share": round(100 * weights[k] / total), "pieces": alloc.get(k, 0),
            "questions": qs[:TOP_QUESTIONS], "hosts": hosts[:5],
        })
    auto_month = sum(c["pieces"] for c in channels if c["key"] in ARTICLES)
    return {"ready": True, "basis": basis, "budget": budget, "channels": channels,
            "auto_month": auto_month, "auto_round": per_round(auto_month),
            "comparison_questions": [q["question"] for c in channels if c["key"] == "comparison" and c["pieces"]
                                     for q in c["questions"]]}


def per_round(month: int) -> int:
    """งานอัตโนมัติของเดือน → ต่อรอบ Autopilot (สัปดาห์ละครั้ง) · มีงานอย่างน้อย 1 · เพดาน MAX_PER_ROUND"""
    if month <= 0:
        return 0
    return max(1, min(MAX_PER_ROUND, math.ceil(month / WEEKS)))


def content_count(plan: dict, brand_setting) -> int:
    """จำนวนบทความต่อรอบของ Autopilot: ลูกค้าตั้ง 0 (วัดอย่างเดียว) = เคารพเสมอ · มีแผน = ตามแผน · ไม่มี = ค่าที่ตั้งไว้"""
    n = 1 if brand_setting is None else int(brand_setting)
    if n <= 0:
        return 0
    if plan.get("ready"):
        return plan["auto_round"]
    return n


def order_gaps(gaps: list, plan: dict) -> list:
    """เรียงคำถามที่ยังไม่มีคอนเทนต์: คำถามที่ AI ใช้เว็บธุรกิจ/คู่แข่งตอบตอนไม่มีเรามากสุดก่อน (ลำดับเดิมเมื่อเสมอ/ไม่มีแผน)"""
    if not plan.get("ready"):
        return list(gaps)
    score = {}
    for c in plan["channels"]:
        if c["key"] in ARTICLES and c["pieces"]:
            for q in c["questions"]:
                score[q["question"]] = score.get(q["question"], 0) + q["n"]
    return sorted(gaps, key=lambda g: -score.get(g.get("question"), 0))      # sorted คงลำดับเดิมเมื่อคะแนนเท่ากัน


def ctype_for(question: str, plan: dict, default: str) -> str:
    """คำถามที่ AI ใช้เว็บคู่แข่งตอบตอนไม่มีเรา → เขียนเป็นหน้าเปรียบเทียบ · อื่น ๆ ใช้ค่าที่เดาจากคำถาม"""
    if plan.get("ready") and question in (plan.get("comparison_questions") or []):
        return "comparison"
    return default


def summary_text(plan: dict) -> str:
    """ข้อความสั้นสำหรับ log ของ Autopilot — รูปแบบตายตัวให้หน้าภาษาอื่นแปลได้"""
    if not plan.get("ready"):
        return "ยังวางแผนไม่ได้ — ข้อมูลยังน้อย" if plan.get("reason") == "not_enough" else "ยังวางแผนไม่ได้ — ไม่มีช่องว่างให้ปิด"
    return f"เดือนนี้ {plan['budget']} ชิ้น · ระบบทำเอง {plan['auto_month']} ชิ้น"
