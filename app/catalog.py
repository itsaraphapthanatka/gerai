"""แคตตาล็อกราคาตาม Bible (ตัวแทนปิดการขายเอง — flag agent_closing)
ราคาต่อ 1 ภาษา ยังไม่รวม VAT · สัญญา 12 เดือน · ไม่มีนโยบายคืนเงิน
  รายปี   (จ่ายครั้งเดียว 12 เดือน)   เดือนละ 9,900
  2 งวด   (จ่ายทีละ 6 เดือน)          เดือนละ 13,900
  4 งวด   (จ่ายทีละ 3 เดือน)          เดือนละ 14,900
ตัวแทนเลือกได้แค่ รอบจ่าย · ภาษา · โปรที่เจ้าของเปิดไว้ (มีวันหมดเขตเสมอ) — ตั้งราคา/ให้ส่วนลดเองไม่ได้
ยอดแต่ละงวด = ราคาต่อเดือน × จำนวนภาษา × จำนวนเดือนต่องวด (ลดตามโปรถ้ามี) · งวดถัดไปออกใบแจ้งหนี้อัตโนมัติ (accounting)"""
from __future__ import annotations

import datetime as dt

from . import db

KEY = "bible"                       # ค่าในคอลัมน์ quotes.catalog
PACKAGE = "agency"                  # สิทธิ์ใช้งานในแอปเท่า Agency · ทีมเราดูแลให้ (ไม่ใช่ self-serve) เหมือนใบราคาตั้งเอง
TERM_MONTHS = 12
# cycle → (ชื่อ, เดือนต่องวด, ราคาต่อเดือนต่อภาษา)
CYCLES = {
    "year": ("รายปี (จ่ายครั้งเดียว 12 เดือน)", 12, 9900),
    "half": ("แบ่ง 2 งวด (ทีละ 6 เดือน)", 6, 13900),
    "quarter": ("แบ่ง 4 งวด (ทีละ 3 เดือน)", 3, 14900),
}
SHORT = {"year": "รายปี", "half": "2 งวด", "quarter": "4 งวด"}
LANGS = {"th": "ไทย", "en": "อังกฤษ", "zh": "จีน", "ja": "ญี่ปุ่น", "ko": "เกาหลี", "ru": "รัสเซีย", "de": "เยอรมัน", "fr": "ฝรั่งเศส",
         "ar": "อาหรับ", "vi": "เวียดนาม", "id": "อินโดนีเซีย", "ms": "มลายู", "hi": "ฮินดี", "my": "เมียนมา", "lo": "ลาว", "km": "เขมร"}
MAX_LANGS = 6
MAX_PROMO_PCT = 30.0                # กันพิมพ์ผิด (เช่น 90%) — เกินนี้ต้องแก้โค้ด
SCOPE_DEFAULT = [
    "ทีมเจอ.AI ทำงาน AI SEO ให้ทั้งหมดในภาษาที่เลือก — ปรับข้อมูลบนเว็บให้ AI อ่านเข้าใจ และสร้างคอนเทนต์ตอบคำถามที่ลูกค้าของคุณถาม",
    "ผลงานชิ้นแรกส่งภายในวันที่ 7 นับจากวันที่ยืนยันยอดชำระ",
    "รายงานวัดผลทุกสัปดาห์: คำถามเป้าหมายที่ติดตาม และ AI แนะนำธุรกิจของคุณหรือไม่",
    "ราคาคิดต่อภาษา — แต่ละภาษาที่เลือกมีงานและการวัดผลแยกกัน",
]


def instalments(cycle: str) -> int:
    return TERM_MONTHS // CYCLES[cycle][1]


def months(cycle: str) -> int:
    return CYCLES[cycle][1]


def label(cycle: str) -> str:
    return CYCLES.get(cycle, (cycle,))[0]


def scope() -> list[str]:
    raw = (db.get_setting("catalog_scope") or "").strip()
    return [x.strip() for x in raw.splitlines() if x.strip()] if raw else list(SCOPE_DEFAULT)


def parse_langs(codes) -> list[str]:
    """รับ list หรือ 'th,en' → รายการรหัสที่รู้จัก ไม่ซ้ำ ตามลำดับที่เลือก"""
    if isinstance(codes, str):
        codes = codes.split(",")
    out = []
    for c in codes or []:
        c = (c or "").strip().lower()
        if c in LANGS and c not in out:
            out.append(c)
    return out[:MAX_LANGS]


def lang_names(codes) -> str:
    return ", ".join(LANGS[c] for c in parse_langs(codes))


def price(cycle: str, langs, promo=None) -> dict:
    """ราคาจากแคตตาล็อก (ล็อก — ไม่มีช่องให้ใส่ราคาเอง) · คืนรูปแบบเดียวกับ quotes.price_for เพื่อใช้ร่วมกับระบบใบเสนอราคาเดิม
    price = ราคาต่อเดือนต่อภาษา (ตามตาราง) · net = ต่อเดือนรวมทุกภาษาหลังโปร · period_total = ยอดต่องวด · first_total = งวดแรก"""
    if cycle not in CYCLES:
        raise ValueError("รอบจ่ายไม่ถูกต้อง")
    codes = parse_langs(langs)
    if not codes:
        raise ValueError("เลือกอย่างน้อย 1 ภาษา")
    _, m, rate = CYCLES[cycle]
    pct = 0.0
    if promo is not None:
        if not promo_usable(promo, cycle):
            raise ValueError("โปรนี้ใช้ไม่ได้แล้ว หรือใช้กับรอบจ่ายนี้ไม่ได้")
        pct = float(promo["pct"])
    n = len(codes)
    list_month = rate * n
    net = round(list_month * (1 - pct / 100))
    per = net * m
    return {"package": PACKAGE, "label": "AI SEO ต่อภาษา", "price": rate, "discount_pct": pct, "net": net, "setup": False, "setup_price": 0,
            "setup_list": 0, "first_total": per, "perks": [], "cycle": cycle, "period_total": per, "list_period": list_month * m,
            "yearly_discount": 0, "languages": ",".join(codes), "n_langs": n, "instalments": instalments(cycle),
            "contract_total": per * instalments(cycle), "promo_id": promo["id"] if promo is not None else None,
            "promo_label": promo["label"] if promo is not None else None}


def options(langs, promo=None) -> list[dict]:
    """ราคาทั้ง 3 รอบจ่ายของจำนวนภาษาเดียวกัน (ไว้โชว์เทียบ) · โปรที่ใช้กับรอบไหนไม่ได้ = ราคาปกติของรอบนั้น"""
    out = []
    for c in CYCLES:
        pr = price(c, langs, promo if (promo is not None and promo_usable(promo, c)) else None)
        out.append({**pr, "cycle_label": label(c), "short": SHORT[c]})
    return out


# ---------- โปรที่เจ้าของเปิด ----------
def _today() -> str:
    return dt.date.today().isoformat()


def add_promo(label_: str, pct, ends_on: str, cycles: list[str] | None = None, starts_on: str = "", who: str = "") -> tuple[int | None, str]:
    label_ = (label_ or "").strip()[:80]
    try:
        pct = round(float(pct), 2)
    except (TypeError, ValueError):
        return None, "ส่วนลดต้องเป็นตัวเลข"
    if len(label_) < 3:
        return None, "ตั้งชื่อโปร (เช่น โปรเปิดตัวมกราคม)"
    if not 0 < pct <= MAX_PROMO_PCT:
        return None, f"ส่วนลดต้องมากกว่า 0 และไม่เกิน {MAX_PROMO_PCT:g}%"
    try:
        end = dt.date.fromisoformat((ends_on or "").strip()[:10])
        start = dt.date.fromisoformat(starts_on.strip()[:10]) if (starts_on or "").strip() else None
    except ValueError:
        return None, "วันที่ไม่ถูกต้อง"
    if end.isoformat() < _today():
        return None, "วันหมดเขตต้องไม่ใช่วันที่ผ่านมาแล้ว"
    if start and start > end:
        return None, "วันเริ่มต้องไม่หลังวันหมดเขต"
    cyc = [c for c in (cycles or []) if c in CYCLES]
    with db.get_conn() as c:
        cur = c.execute(db.q("INSERT INTO promos(created_at,label,pct,cycles,starts_on,ends_on,active,created_by) VALUES(?,?,?,?,?,?,1,?) RETURNING id"),
                        (db.now(), label_, pct, ",".join(cyc) or None, start.isoformat() if start else None, end.isoformat(), (who or "")[:120]))
        return cur.fetchone()["id"], ""


def set_promo_active(pid: int, on: bool) -> None:
    with db.get_conn() as c:
        c.execute(db.q("UPDATE promos SET active=? WHERE id=?"), (1 if on else 0, pid))


def get_promo(pid):
    if not pid:
        return None
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM promos WHERE id=?"), (int(pid),)).fetchone()


def list_promos() -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM promos ORDER BY id DESC")).fetchall()


def promo_usable(p, cycle: str | None = None, today: str | None = None) -> bool:
    if p is None or not p["active"]:
        return False
    today = today or _today()
    if p["ends_on"] < today or (p["starts_on"] and p["starts_on"] > today):
        return False
    return cycle is None or not p["cycles"] or cycle in p["cycles"].split(",")


def active_promos(cycle: str | None = None) -> list:
    return [p for p in list_promos() if promo_usable(p, cycle)]


def promo_cycles_text(p) -> str:
    return "ทุกรอบจ่าย" if not p["cycles"] else ", ".join(SHORT[c] for c in p["cycles"].split(",") if c in SHORT)
