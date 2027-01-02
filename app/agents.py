"""ตัวแทนขายอิสระ (ฟรีแลนซ์) — ต่อยอดระบบพาร์ตเนอร์ (app/partners.py) · ทุกอย่างอยู่หลัง flag `sales_agents` (ปิด = แบบเดิม)

· ตัวแทน = แถวใน partners ที่ kind='agent' · สมัคร → เจ้าของอนุมัติ (decision partner_apply เดิม) → ได้รหัส /p/<code> + หน้า /s/<slug>
· หน้า sale page ของใครของมัน: ลิงก์แรกได้ (คุกกี้ jr_ref ไม่ถูกทับ · ลีดผูกครั้งแรกผ่าน partners.attribute เดิม) ล็อก 90 วัน
· ค่าคอม 2 ชั้น (commission_lines): ชั้น 1 คนขาย · ชั้น 2 หัวหน้าทีมของคนขาย (จากยอดขายจริงเท่านั้น ไม่มีชั้น 3 ไม่มีค่าสมัคร)
  ใบเสร็จถูกยกเลิก = โมฆะทั้งสองชั้น · รอพ้นช่วงคืนเงินก่อนถึงกำหนดจ่าย · จ่ายแล้วหัก ณ ที่จ่าย 3%
· หัวหน้าทีมเห็นสรุปของลูกทีม (จำนวน/ยอด) ไม่เห็นชื่อเว็บ เบอร์ อีเมลลูกค้าของลูกทีม (PDPA)
· แชตบอทบนหน้า sale page: บันทึกติด partner_id · แจ้งตัวแทนเจ้าของหน้า · เพดานข้อความต่อวันต่อหน้า (เกิน = ไม่เรียก AI)
· อคาเดมี่: บทเรียน + แบบทดสอบ · บทบังคับ (กติกา/PDPA) ต้องผ่านก่อนหน้า sale page จะเปิด
· ข้อความแนะนำตัวและรูปที่ตัวแทนแก้ ต้องรอผู้ดูแลอนุมัติก่อนขึ้นหน้า"""
from __future__ import annotations

import base64
import datetime as dt
import functools
import hashlib
import io
import json
import re
import secrets
from pathlib import Path

from . import db

FLAG = "sales_agents"
TEMPLATES = {"clean": "เรียบ อ่านง่าย", "story": "เล่าเรื่อง มีรูปใหญ่", "bold": "เด่น ตัวหนังสือใหญ่"}
INDUSTRIES = {
    "clinic": "คลินิก ความงาม สุขภาพ",
    "food": "ร้านอาหาร คาเฟ่",
    "hotel": "โรงแรม ที่พัก ท่องเที่ยว",
    "property": "อสังหาฯ โรงงาน คลังสินค้า",
    "education": "โรงเรียน คอร์สเรียน ติวเตอร์",
    "pro": "บริการมืออาชีพ (กฎหมาย บัญชี ที่ปรึกษา)",
    "shop": "ร้านค้าออนไลน์ สินค้า",
    "home": "ช่าง รับเหมา บริการบ้าน",
}
INDUSTRY_LINK = {"property": "/solutions/industrial-property"}
LINE_STATUS_TH = {"pending": "รอถึงกำหนด", "approved": "ถึงกำหนดจ่าย", "paid": "จ่ายแล้ว", "void": "ยกเลิก"}
WHT_PCT = 3.0
PHOTO_MAX = 2 * 1024 * 1024            # ขนาดที่เก็บจริงหลังย่อ
PHOTO_UPLOAD_MAX = 15 * 1024 * 1024    # รับจากมือถือได้ถึงเท่านี้ แล้วย่อให้เอง (รูปจากกล้องมือถือมัก 3–8 MB)
PHOTO_EDGE = 1600
PHOTO_TYPES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}
DISCLOSURE = "ตัวแทนอิสระของเจอ.AI (ไม่ใช่พนักงาน) · ราคาและสัญญาออกโดยเจอ.AI เท่านั้น · ไม่มีการการันตีอันดับหรือผลลัพธ์"
HOOKS = {"llm": None, "photo": None}                  # เทสต์ฉีดโมเดลปลอมได้ (ข้อความ · รูป)


# ---------- ตั้งค่า ----------
def on(request=None) -> bool:
    from . import flags
    return flags.active(FLAG, request)


def _num(key: str, default: float) -> float:
    try:
        v = db.get_setting(key)
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def lock_days() -> int:
    return int(_num("agent_lock_days", 90))


def agent_pct() -> float:
    from . import partners
    return _num("agent_pct", partners.pct())


def override_pct() -> float:
    return _num("agent_override_pct", 5)


def override_mode() -> str:
    """extra = บริษัทจ่ายชั้น 2 เพิ่ม (ค่าเริ่มต้น) · deduct = หักจากชั้น 1 ของลูกทีม"""
    return "deduct" if db.get_setting("agent_override_mode") == "deduct" else "extra"


def chat_daily() -> int:
    return int(_num("agent_chat_daily", 40))


def ai_daily() -> int:
    return int(_num("agent_ai_daily", 20))


def welcome_on() -> bool:
    """บังคับดูวิดีโอต้อนรับก่อนเริ่มงาน · ค่าเริ่มต้น = เปิด (ปิดได้ที่หน้าตัวแทนขาย › ตั้งค่า)"""
    return db.get_setting("agent_welcome") != "0"


def settings() -> dict:
    return {"agent_pct": agent_pct(), "override_pct": override_pct(), "override_mode": override_mode(), "lock_days": lock_days(),
            "chat_daily": chat_daily(), "ai_daily": ai_daily(), "wht": WHT_PCT, "welcome": welcome_on()}


def save_settings(**kw) -> None:
    lim = {"agent_pct": (0, 50), "agent_override_pct": (0, 20), "agent_lock_days": (7, 365), "agent_chat_daily": (0, 500), "agent_ai_daily": (0, 200)}
    for k, (lo, hi) in lim.items():
        v = kw.get(k)
        if v not in (None, ""):
            try:
                db.set_setting(k, f"{max(lo, min(hi, float(v))):g}")
            except ValueError:
                pass
    if kw.get("agent_override_mode") in ("extra", "deduct"):
        db.set_setting("agent_override_mode", kw["agent_override_mode"])
    if kw.get("agent_welcome") in ("0", "1"):
        db.set_setting("agent_welcome", kw["agent_welcome"])


# ---------- สัญญาตัวแทนอิสระ (มีฉบับ · เก็บหลักฐานการยอมรับ) ----------
CONTRACT_DRAFT = """ร่างสัญญาตัวแทนอิสระ เจอ.AI — โหมดแนะนำลูกค้า (ฉบับร่าง — ต้องให้ที่ปรึกษากฎหมายตรวจรับรองก่อนใช้จริง)

1. สถานะคู่สัญญา: ตัวแทนเป็นผู้ประกอบอาชีพอิสระ ไม่ใช่ลูกจ้าง พนักงาน หรือตัวแทนตามกฎหมายแรงงานของเจอ.AI ไม่มีเวลาทำงานเข้า-ออก ไม่มีเป้าขั้นต่ำบังคับ และไม่มีอำนาจทำสัญญาหรือรับชำระเงินแทนเจอ.AI
2. หน้าที่และขอบเขต: แนะนำบริการของเจอ.AI ให้ผู้สนใจ และส่งต่อให้ทีมของเจอ.AI ดำเนินการออกใบเสนอราคา ทำสัญญา และปิดการขาย ตัวแทนไม่มีอำนาจกำหนดราคา ให้ส่วนลด แก้ไขเงื่อนไขสัญญาบริการ หรือรับชำระเงินจากลูกค้าในทุกกรณี
3. ข้อห้ามในการปฏิบัติ: ห้ามการันตีอันดับ ผลลัพธ์ หรือยอดขาย ห้ามส่งข้อความโดยไม่ได้รับความยินยอม (สแปม) ห้ามซื้อหรือใช้รายชื่อที่ไม่ได้รับความยินยอม และห้ามแอบอ้างเป็นพนักงานหรือผู้บริหารของเจอ.AI
4. ข้อมูลส่วนบุคคล (PDPA): ใช้ข้อมูลลูกค้าเฉพาะเพื่อการติดต่อเรื่องบริการนี้ตามฐานความยินยอมหรือฐานที่กฎหมายอนุญาต ห้ามเปิดเผยหรือส่งต่อบุคคลอื่น และต้องลบหรือทำลายเมื่อสิ้นสุดการเป็นตัวแทนหรือเมื่อลูกค้าขอ หากเกิดการรั่วไหลของข้อมูล ตัวแทนต้องแจ้งเจอ.AI ทันทีและรับผิดชอบความเสียหายที่เกิดขึ้น
5. ค่าตอบแทนและภาษี: ค่านายหน้าคำนวณจากยอดที่ลูกค้าชำระสำเร็จและหักภาษีมูลค่าเพิ่ม (VAT) แล้ว ตามอัตราที่ประกาศในแดชบอร์ด ณ วันที่เกิดรายการ โอนให้ภายใน 7–10 วันหลังลูกค้าชำระเงิน และหักภาษี ณ ที่จ่ายตามกฎหมาย ใบเสร็จหรือรายการที่ถูกยกเลิก คืนเงิน ชาร์จแบ็ก หรืออยู่ระหว่างข้อพิพาทไม่เกิดสิทธิรับค่านายหน้า
6. โครงสร้างหัวหน้าทีม: หัวหน้าทีมได้รับค่าตอบแทนจากยอดขายจริงของลูกทีมเท่านั้น ห้ามเก็บค่าสมัคร ห้ามบังคับซื้อสินค้าหรือแพ็กเกจเพื่อเข้าร่วม และจำกัดโครงสร้างไม่เกิน 2 ชั้น โดยหัวหน้าทีมไม่ใช่นายจ้างหรือผู้มีอำนาจบังคับบัญชาตามกฎหมายแรงงานของลูกทีม
7. การนับลีด (Attribution): ลีดที่เข้ามาผ่านลิงก์ของตัวแทนจะผูกกับตัวแทนตามระยะเวลาที่ประกาศในระบบ เจอ.AI สามารถโอนหรือปรับสถานะลีดได้เฉพาะเมื่อมีเหตุผลอันสมควรและบันทึกหลักฐานไว้ในระบบ
8. การสิ้นสุดสัญญา: คู่สัญญาฝ่ายใดฝ่ายหนึ่งแจ้งยุติได้ทุกเมื่อผ่านระบบ ค่านายหน้าที่ถึงกำหนดชำระก่อนวันที่มีผลสิ้นสุดยังคงได้รับตามปกติ เว้นแต่กรณีต้องสงสัยว่ามีการฝ่าฝืนข้อ 3 หรือข้อ 4 เจอ.AI มีสิทธิยุติทันทีและระงับการจ่ายค่านายหน้าที่เกี่ยวข้องไว้ชั่วคราวเพื่อตรวจสอบ หากพิสูจน์ได้ว่าเกิดความเสียหาย เจอ.AI มีสิทธิหักชดเชยความเสียหายตามจริงและเรียกร้องส่วนที่ขาดได้
9. การแก้ไขและการผูกพันฉบับ: เจอ.AI อาจปรับปรุงสัญญานี้โดยแจ้งล่วงหน้าในแดชบอร์ดพร้อมระบุเลขเวอร์ชันและวันที่มีผล ตัวแทนต้องกดยอมรับฉบับใหม่ก่อนจึงจะใช้งานฟีเจอร์ที่เกี่ยวข้องต่อได้ ฉบับที่มีผลผูกพันคือฉบับที่ตัวแทนกดยอมรับและบันทึกไว้ในระบบ ณ เวลาที่ทำรายการ การแก้ไขไม่มีผลย้อนหลังต่อธุรกรรมที่เสร็จสมบูรณ์และชำระเงินครบถ้วนแล้วก่อนวันที่มีผล เว้นแต่กฎหมายบังคับ"""


CONTRACT_CLOSING_V = 2             # ฉบับร่างเมื่อเปิด agent_closing (ตัวแทนส่งใบเสนอราคาจากแคตตาล็อกเอง) — ตัวแทนเดิมต้องยอมรับใหม่


CONTRACT_CLOSING_DRAFT = """ร่างสัญญาตัวแทนอิสระ เจอ.AI — โหมดปิดการขายเอง (ฉบับร่าง — ต้องให้ที่ปรึกษากฎหมายตรวจรับรองก่อนใช้จริง)

1. สถานะคู่สัญญา: ตัวแทนเป็นผู้ประกอบอาชีพอิสระ ไม่ใช่ลูกจ้าง พนักงาน หรือตัวแทนตามกฎหมายแรงงานของเจอ.AI ไม่มีเวลาทำงานเข้า-ออก ไม่มีเป้าขั้นต่ำบังคับ และไม่มีอำนาจทำสัญญาหรือรับชำระเงินแทนเจอ.AI
2. หน้าที่และขอบเขต: แนะนำบริการของเจอ.AI นัดคุยและนำเสนอกับผู้สนใจด้วยตนเอง และส่งใบเสนอราคาที่สร้างจากแคตตาล็อกของระบบเจอ.AI เท่านั้น ตัวแทนไม่มีอำนาจกำหนดราคา แก้ไขเงื่อนไขสัญญาบริการ หรือให้ส่วนลดนอกเหนือจากรายการส่งเสริมการขายที่ระบบเปิดใช้งาน ห้ามรับชำระเงินจากลูกค้าในทุกกรณี (ลูกค้าต้องชำระผ่านช่องทางอย่างเป็นทางการของเจอ.AI เท่านั้น) กรณีตัวแทนยังไม่มีใบรับรองจากอคาเดมี่ การส่งใบเสนอราคาต้องผ่านการตรวจสอบและอนุมัติในระบบตามเงื่อนไขที่เจอ.AI กำหนด
3. ข้อห้ามในการปฏิบัติ: ห้ามการันตีอันดับ ผลลัพธ์ หรือยอดขาย ห้ามส่งข้อความโดยไม่ได้รับความยินยอม (สแปม) ห้ามซื้อหรือใช้รายชื่อที่ไม่ได้รับความยินยอม และห้ามแอบอ้างเป็นพนักงานหรือผู้บริหารของเจอ.AI
4. ข้อมูลส่วนบุคคล (PDPA): ใช้ข้อมูลลูกค้าเฉพาะเพื่อการติดต่อและนำเสนอตามขอบเขตที่ได้รับอนุญาต ห้ามเปิดเผยหรือส่งต่อบุคคลอื่น และต้องลบหรือทำลายเมื่อสิ้นสุดการเป็นตัวแทนหรือเมื่อลูกค้าขอ หากเกิดการรั่วไหลของข้อมูล ตัวแทนต้องแจ้งเจอ.AI ทันทีและรับผิดชอบความเสียหายที่เกิดขึ้น
5. ค่าตอบแทน ภาษี และการผ่อนชำระ: ค่านายหน้าคำนวณจากยอดที่ลูกค้าชำระสำเร็จและหักภาษีมูลค่าเพิ่ม (VAT) แล้ว ตามอัตราที่ประกาศในแดชบอร์ด ณ วันที่เกิดรายการ โอนให้ภายใน 7–10 วันหลังลูกค้าชำระเงิน และหักภาษี ณ ที่จ่ายตามกฎหมาย ใบเสร็จหรือรายการที่ถูกยกเลิก คืนเงิน ชาร์จแบ็ก หรืออยู่ระหว่างข้อพิพาทไม่เกิดสิทธิรับค่านายหน้า กรณีลูกค้าแบ่งชำระเป็นงวด ค่านายหน้าคิดเฉพาะงวดที่ชำระสำเร็จแล้ว งวดที่ไม่ได้ชำระไม่มีค่านายหน้า ส่วนค่าตอบแทนจากการต่ออายุสัญญาของลูกค้าให้เป็นไปตามเงื่อนไขที่ประกาศแยกต่างหาก
6. โครงสร้างหัวหน้าทีม: หัวหน้าทีมได้รับค่าตอบแทนจากยอดขายจริงของลูกทีมเท่านั้น ห้ามเก็บค่าสมัคร ห้ามบังคับซื้อสินค้าหรือแพ็กเกจเพื่อเข้าร่วม และจำกัดโครงสร้างไม่เกิน 2 ชั้น โดยหัวหน้าทีมไม่ใช่นายจ้างหรือผู้มีอำนาจบังคับบัญชาตามกฎหมายแรงงานของลูกทีม
7. การนับลีด (Attribution): ลีดที่เข้ามาผ่านลิงก์ของตัวแทนจะผูกกับตัวแทนตามระยะเวลาที่ประกาศในระบบ เจอ.AI สามารถโอนหรือปรับสถานะลีดได้เฉพาะเมื่อมีเหตุผลอันสมควรและบันทึกหลักฐานไว้ในระบบ
8. การสิ้นสุดสัญญา: คู่สัญญาฝ่ายใดฝ่ายหนึ่งแจ้งยุติได้ทุกเมื่อผ่านระบบ ค่านายหน้าที่ถึงกำหนดชำระก่อนวันที่มีผลสิ้นสุดยังคงได้รับตามปกติ เว้นแต่กรณีต้องสงสัยว่ามีการฝ่าฝืนข้อ 3 หรือข้อ 4 เจอ.AI มีสิทธิยุติทันทีและระงับการจ่ายค่านายหน้าที่เกี่ยวข้องไว้ชั่วคราวเพื่อตรวจสอบ หากพิสูจน์ได้ว่าเกิดความเสียหาย เจอ.AI มีสิทธิหักชดเชยความเสียหายตามจริงและเรียกร้องส่วนที่ขาดได้
9. การแก้ไขและการผูกพันฉบับ: เจอ.AI อาจปรับปรุงสัญญานี้โดยแจ้งล่วงหน้าในแดชบอร์ดพร้อมระบุเลขเวอร์ชันและวันที่มีผล ตัวแทนต้องกดยอมรับฉบับใหม่ก่อนจึงจะใช้งานฟีเจอร์ที่เกี่ยวข้องต่อได้ ฉบับที่มีผลผูกพันคือฉบับที่ตัวแทนกดยอมรับและบันทึกไว้ในระบบ ณ เวลาที่ทำรายการ การแก้ไขไม่มีผลย้อนหลังต่อธุรกรรมที่เสร็จสมบูรณ์และชำระเงินครบถ้วนแล้วก่อนวันที่มีผล เว้นแต่กฎหมายบังคับ"""


def _closing_draft() -> str:
    return CONTRACT_CLOSING_DRAFT


def contract(p=None, closing: bool | None = None) -> dict:
    """สัญญาฉบับปัจจุบัน · required = บังคับยอมรับก่อนหน้าขายเปิด (ปิดไว้จนกว่าทนายตรวจข้อความเสร็จ)
    · p = ฉบับของตัวแทนคนนี้ (คนที่ปิดการขายเองใช้ฉบับปิดการขายเองถ้าบันทึกไว้ ไม่งั้นใช้ฉบับปกติ)
    · ยังไม่เคยบันทึกข้อความเอง + เปิด agent_closing = ร่างฉบับ 2 (ข้อ 2 ส่งใบเสนอราคาเอง · ข้อ 5 ค่าคอมตามงวด)"""
    closing = closing_for(p) if closing is None else closing
    saved, csaved = db.get_setting("agent_contract_text"), db.get_setting("agent_contract_closing_text")
    if closing and csaved:
        text, version = csaved, int(db.get_setting("agent_contract_closing_version") or CONTRACT_CLOSING_V)
    elif saved:
        text, version = saved, int(db.get_setting("agent_contract_version") or 1)
    elif closing:
        text, version = _closing_draft(), CONTRACT_CLOSING_V
    else:
        text, version = CONTRACT_DRAFT, 1
    return {"text": text, "version": version, "closing": bool(closing and csaved),          # closing = มีฉบับปิดการขายเองที่บันทึกไว้แยก
            "required": db.get_setting("agent_contract_required") == "1", "draft": not (saved or (closing and csaved)),
            "sha": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _next_contract_version() -> int:
    """เลขฉบับใช้ร่วมกันทั้งสองแบบ ไม่ซ้ำกับฉบับที่มีคนยอมรับไปแล้ว (หลักฐานอ้างด้วยเลขฉบับ)
    · ข้ามเลขของร่างฉบับปิดการขายเอง (CONTRACT_CLOSING_V) เสมอ ฉบับที่บันทึกจะได้ไม่ใช้เลขเดียวกับร่าง"""
    with db.get_conn() as c:
        top = c.execute("SELECT MAX(version) AS v FROM agent_contract_accepts").fetchone()["v"] or 0
    return 1 + max(int(top), contract()["version"], CONTRACT_CLOSING_V, *[int(db.get_setting(k) or 0) for k in ("agent_contract_version", "agent_contract_closing_version")])


def save_contract(text: str, required: bool, who: str, closing: bool = False) -> str:
    """แก้ข้อความ = ขึ้นฉบับใหม่ (ทุกคนต้องยอมรับใหม่) · เปลี่ยนแค่ตัวเลือกบังคับ = ฉบับเดิม"""
    text = (text or "").replace("\r\n", "\n").strip()
    cur = contract(closing=True) if closing else contract()
    closing = closing or cur["closing"]                             # เปิดให้ทุกคน + มีฉบับปิดการขายเอง = ฉบับที่ใช้จริงคือฉบับนั้น
    msg, new_v = [], 0
    # ร่างตั้งต้นที่ยังไม่เคยบันทึก: กดบันทึกโดยไม่แก้ข้อความก็ออกฉบับใหม่ (ไม่งั้นเจ้าของคิดว่าบันทึกแล้วแต่ตัวแทนยังเห็นร่างเลขเดิม)
    if text and (text != cur["text"] or (closing and not cur["closing"]) or (not closing and cur["draft"])):
        if len(text) < 200:
            return "ข้อความสัญญาสั้นเกินไป"
        k, v = "agent_contract_closing" if closing else "agent_contract", _next_contract_version()
        new_v = v
        db.set_setting(k + "_text", text[:20000])
        db.set_setting(k + "_version", str(v))
        msg.append(f"บันทึกสัญญา{'ฉบับปิดการขายเอง ' if closing else ''}ฉบับที่ {v} แล้ว — {'ตัวแทนที่ปิดการขายเอง' if closing else 'ตัวแทนทุกคน'}ต้องยอมรับฉบับใหม่")
    db.set_setting("agent_contract_required", "1" if required else "0")
    msg.append("บังคับยอมรับก่อนหน้าขายเปิด" if required else "ยังไม่บังคับ (แสดงให้ยอมรับได้)")
    if new_v:
        from . import team_line
        team_line.contract_new(new_v)
    return " · ".join(msg) + f" ({who})"


def contract_accepted(pid: int, version: int | None = None) -> dict | None:
    v = version or contract(db.get_partner(pid))["version"]
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_contract_accepts WHERE partner_id=? AND version=?"), (pid, v)).fetchone()


def accept_contract(pid: int, ip: str = "", ua: str = "") -> str:
    from . import partners
    cur = contract(db.get_partner(pid))
    if contract_accepted(pid, cur["version"]):
        return "ยอมรับสัญญาฉบับนี้ไว้แล้ว"
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_contract_accepts(partner_id,version,text_sha,accepted_at,ip,ua) VALUES(?,?,?,?,?,?)"),
                  (pid, cur["version"], cur["sha"], db.now(), (ip or "")[:64], (ua or "")[:300]))
    partners._record(pid, f"ยอมรับสัญญาตัวแทนฉบับที่ {cur['version']}")
    return f"ยอมรับสัญญาฉบับที่ {cur['version']} แล้ว"


# ---------- ตัวแทน ----------
def _get(p, k, default=None):
    try:
        return p[k] if k in p.keys() and p[k] is not None else default
    except Exception:
        return default


def is_agent(p) -> bool:
    return bool(p) and _get(p, "kind") == "agent"


def name_of(p) -> str:
    return _get(p, "display_name") or _get(p, "name") or _get(p, "company") or "ตัวแทน"


SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])")
SLUG_RESERVED = {"admin", "agent", "agents", "api", "app", "join", "login", "logout", "static", "s", "p", "partner", "partners",
                 "jorai", "ger", "gerai", "official", "support", "help", "team", "staff", "owner", "sales", "sale", "test", "www"}


def _slug_taken(s: str, pid: int | None = None) -> bool:
    p = db.find_partner(slug=s)
    if p and p["id"] != pid:
        return True
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT partner_id FROM agent_slugs WHERE slug=?"), (s,)).fetchone()
    return bool(r and r["partner_id"] != pid)


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:24].strip("-") or "agent"
    if SLUG_RE.fullmatch(base) and base not in SLUG_RESERVED and not _slug_taken(base):
        return base                                       # ชื่อว่าง = ใช้ชื่อตรงๆ ไม่ต่อเลข
    for _ in range(30):
        s = f"{base}-{secrets.randbelow(900) + 100}"
        if not _slug_taken(s):
            return s
    return secrets.token_hex(5)


def set_slug(p, new: str) -> str:
    """ตัวแทนตั้งชื่อลิงก์เอง /s/<ชื่อ> · ชื่อเก่าเก็บไว้พาไปหน้าใหม่ (ลิงก์ที่แชร์ไปแล้วไม่ตาย และคนอื่นเอาไปใช้ไม่ได้)"""
    from . import partners
    new = (new or "").strip().lower()
    if new == (p["slug"] or ""):
        return ""
    if not SLUG_RE.fullmatch(new) or "--" in new:
        return "ชื่อลิงก์ใช้ได้เฉพาะ a-z 0-9 และขีด (-) ยาว 3–30 ตัว ไม่ขึ้นต้น/ลงท้ายด้วยขีด"
    if new in SLUG_RESERVED:
        return "ชื่อลิงก์นี้สงวนไว้ ลองชื่ออื่น"
    if _slug_taken(new, p["id"]):
        return "ชื่อลิงก์นี้มีคนใช้แล้ว ลองชื่ออื่น"
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db.get_conn() as c:
        c.execute(db.q("DELETE FROM agent_slugs WHERE slug=? AND partner_id=?"), (new, p["id"]))   # กลับไปใช้ชื่อเดิมของตัวเองได้
        if p["slug"]:
            c.execute(db.q("INSERT INTO agent_slugs (slug, partner_id, created_at) VALUES (?, ?, ?)"), (p["slug"], p["id"], now))
    db.update_partner(p["id"], slug=new)
    partners._record(p["id"], f"เปลี่ยนชื่อลิงก์ {p['slug']} → {new}")
    return "เปลี่ยนชื่อลิงก์แล้ว · ลิงก์เก่าที่แชร์ไปยังพามาหน้าใหม่"


def by_slug(slug: str):
    slug = (slug or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{3,40}", slug):
        return None
    p = db.find_partner(slug=slug)
    return p if is_agent(p) else None


def old_slug(slug: str):
    """ชื่อลิงก์เก่า → ตัวแทนเจ้าของ (ไว้ redirect)"""
    slug = (slug or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{3,40}", slug):
        return None
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT partner_id FROM agent_slugs WHERE slug=?"), (slug,)).fetchone()
    p = db.get_partner(r["partner_id"]) if r else None
    return p if is_agent(p) else None


def by_invite(code: str):
    code = (code or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", code):
        return None
    p = db.find_partner(invite_code=code)
    return p if is_agent(p) and _get(p, "is_team_lead") and p["status"] == "active" else None


def page_url(p) -> str:
    from . import partners
    return f"{partners._base()}/s/{p['slug']}"


def dash_url(p) -> str:
    from . import partners
    return f"{partners._base()}/agent/{p['token']}"


def apply(name: str, email: str, phone: str, line_id: str = "", industries: list[str] | None = None, team_code: str = "",
          note: str = "") -> tuple[str, int | None]:
    """สมัครเป็นตัวแทน (ตรง หรือผ่านลิงก์ชวนของหัวหน้าทีม) → เจ้าของอนุมัติทุกคน · คืน (ข้อผิดพลาด, decision id)"""
    from . import partners
    email = clean_email(email)
    lead = by_invite(team_code) if team_code else None
    if team_code and not lead:
        return "ลิงก์ชวนนี้ใช้ไม่ได้แล้ว — ขอลิงก์ใหม่จากหัวหน้าทีม", None
    err, did = partners.apply(name, "", email, phone, "", "", src=("ชวนโดยหัวหน้าทีม " + name_of(lead)) if lead else "สมัครตัวแทนขาย", alert=False)
    if err:
        return err, None
    p = db.find_partner(email=(email or "").strip().lower())
    inds = [i for i in (industries or []) if i in INDUSTRIES][:3]
    db.update_partner(p["id"], kind="agent", slug=_get(p, "slug") or _slugify(name if re.search(r"[A-Za-z0-9]", name or "") else f"jerai-{p['code'] or p['id']}"), line_id=(line_id or "").strip()[:60] or None,
                      display_name=(name or "").strip()[:80], template=_get(p, "template") or "clean", industries=",".join(inds) or None,
                      **({"team_lead_id": lead["id"]} if lead else {}))
    if did:
        d = db.get_decision(did)
        extra = f"\nสมัครเป็นตัวแทนขาย (ฟรีแลนซ์)" + (f" · ทีมของ {name_of(lead)}" if lead else "") + (f"\nหมายเหตุ: {note[:300]}" if note else "")
        if d is not None:
            with db.get_conn() as c:
                c.execute(db.q("UPDATE decisions SET title=?, proposal=? WHERE id=?"),
                          (f"รับตัวแทนขาย {name.strip()[:60]}", (d["proposal"] or "").split("\nอนุมัติ = ")[0] + extra
                           + "\nอนุมัติ = เปิดบัญชีตัวแทน ส่งลิงก์แดชบอร์ดตัวแทน · หน้า sale page เปิดเมื่อผ่านบทบังคับในอคาเดมี", did))
        from . import pipeline
        pipeline.alert_admins(f"🧑‍💼 {name.strip()[:60]} สมัครเป็นตัวแทนขาย" + (f" (ทีมของ {name_of(lead)})" if lead else "") + " — อนุมัติที่หน้าตัวแทนขาย",
                              "/admin/sales-agents", "lead", subject=f"🧑‍💼 ผู้สมัครตัวแทนขายใหม่: {name.strip()[:60]}")
    return "", did


def activate(p, who: str = "admin") -> str:
    """อนุมัติตัวแทนขาย (เรียกผ่าน partners.activate) — รหัสแนะนำแบบเดียวกับพันธมิตร แต่ข้อความ/อีเมล/ลิงก์เป็นของตัวแทน"""
    import html
    from . import mailer, partners
    if p["status"] == "active":
        return "เป็นตัวแทนขายอยู่แล้ว"
    code = p["code"] or partners._new_code(_get(p, "display_name") or p["name"] or "")
    db.update_partner(p["id"], status="active", code=code, activated_at=db.now())
    p = db.get_partner(p["id"])
    partners._record(p["id"], f"อนุมัติเป็นตัวแทนขาย ({who}) รหัส {code}")
    note = ""
    if p["email"] and mailer.is_deliverable(p["email"]) and mailer.config():
        text = (f"สวัสดีครับ คุณ{name_of(p)}\n\nยินดีต้อนรับสู่ทีมตัวแทนขายเจอ.AI ครับ\n\n"
                f"• แดชบอร์ดตัวแทนของคุณ: {dash_url(p)}\n"
                "• เริ่มจากเรียนอคาเดมีในแดชบอร์ด บทบังคับ (กติกา PDPA ค่าคอมมิชชันและภาษี) ต้องผ่านก่อน หน้า sale page ของคุณจึงจะเปิด\n"
                "• ลิงก์นี้เป็นของคุณคนเดียว อย่าส่งต่อให้คนอื่น\n\n"
                "กติกาสั้น ๆ: ไม่การันตีอันดับหรือผลลัพธ์กับลูกค้า · ใช้ข้อมูลลูกค้าเฉพาะเพื่อการขายนี้ตามที่ลูกค้ายินยอม\n\nทีมเจอ.AI")
        try:
            title = "ยินดีต้อนรับสู่ทีมตัวแทนขายเจอ.AI"
            mailer.send(p["email"], title, mailer.wrap_html(title, "<p>" + html.escape(text).replace("\n", "<br>") + "</p>"), text=text)
            note = f" · ส่งอีเมลต้อนรับถึง {p['email']}"
        except Exception as e:
            note = f" · ส่งอีเมลต้อนรับไม่สำเร็จ ({type(e).__name__})"
    from . import team_line
    team_line.joined(p["id"])
    return f"รับ {name_of(p)} เป็นตัวแทนขายแล้ว รหัส {code}{note}"


def set_team_lead(pid: int, on_: bool, who: str) -> str:
    p = db.get_partner(pid)
    if not is_agent(p):
        return "ไม่ใช่ตัวแทน"
    if on_ and _get(p, "team_lead_id"):
        return "ลูกทีมเป็นหัวหน้าทีมซ้อนไม่ได้ (ไม่เกิน 2 ชั้น) — ย้ายออกจากทีมเดิมก่อน"
    db.update_partner(pid, is_team_lead=1 if on_ else 0, invite_code=_get(p, "invite_code") or secrets.token_urlsafe(9))
    from . import partners
    partners._record(pid, ("ตั้งเป็นหัวหน้าทีม" if on_ else "ยกเลิกหัวหน้าทีม") + f" ({who})")
    return "ตั้งเป็นหัวหน้าทีมแล้ว" if on_ else "ยกเลิกหัวหน้าทีมแล้ว"


def move_member(pid: int, lead_id: int | None, who: str) -> str:
    p = db.get_partner(pid)
    lead = db.get_partner(lead_id) if lead_id else None
    if not is_agent(p):
        return "ไม่ใช่ตัวแทน"
    if lead is not None and (not is_agent(lead) or not _get(lead, "is_team_lead") or lead["id"] == pid):
        return "ย้ายไปได้เฉพาะหัวหน้าทีม"
    if lead is not None and _get(p, "is_team_lead"):
        return "หัวหน้าทีมเป็นลูกทีมของคนอื่นไม่ได้ (ไม่เกิน 2 ชั้น)"
    db.update_partner(pid, team_lead_id=lead["id"] if lead else None)
    from . import partners, team_line
    partners._record(pid, f"ย้ายทีม → {name_of(lead) if lead else 'ไม่มีทีม'} ({who})")
    team_line.joined(pid)
    return "ย้ายทีมแล้ว"


def members(p) -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM partners WHERE team_lead_id=? AND kind='agent' ORDER BY id"), (p["id"],)).fetchall()


def list_agents() -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM partners WHERE kind='agent' ORDER BY id DESC")).fetchall()


# ---------- โปรไฟล์ + อนุมัติข้อความ/รูป ----------
def rename(p, name: str, who: str) -> tuple[bool, str]:
    """แก้ชื่อตัวแทนทุกหน้าพร้อมกัน · ไม่แตะรหัส/ลิงก์หน้าขาย และชื่อบัญชีรับเงิน (ใช้ในเอกสารภาษี แก้ที่ข้อมูลรับเงิน)"""
    from . import partners
    new = " ".join(re.sub(r"[\x00-\x1f\x7f<>]", " ", name or "").split())[:80].strip()
    if len(new) < 2:
        return False, "ใส่ชื่ออย่างน้อย 2 ตัวอักษร"
    old = name_of(p)
    if new == old and new == _get(p, "name"):
        return True, "ชื่อนี้ใช้อยู่แล้ว"
    db.update_partner(p["id"], name=new, display_name=new)
    partners._record(p["id"], f"แก้ชื่อ {old} → {new} โดย {who}")
    return True, f"เปลี่ยนชื่อเป็น {new} แล้ว"


def update_profile(p, display_name: str = "", phone: str | None = None, line_id: str | None = None, bio: str = "", template: str = "",
                   industries: list[str] | None = None) -> str:
    """None = ไม่แก้ช่องนั้น · ฟอร์มแดชบอร์ดส่งทุกช่อง (ว่าง = ลบเบอร์/LINE)"""
    from . import partners
    f = {}
    if display_name.strip():
        f["display_name"] = display_name.strip()[:80]
    if phone is not None:
        f["phone"] = re.sub(r"[^0-9+\- ]", "", phone)[:20] or None
    if line_id is not None:
        f["line_id"] = re.sub(r"[^A-Za-z0-9@._\-]", "", line_id)[:40] or None
    if template in TEMPLATES:
        f["template"] = template
    if industries is not None:
        f["industries"] = ",".join([i for i in industries if i in INDUSTRIES][:3]) or None
    bio = (bio or "").strip()[:600]
    msg = "บันทึกแล้ว"
    if bio and bio != (_get(p, "bio") or ""):
        if partners.FORBIDDEN.search(bio):
            return "ข้อความมีคำที่ห้ามใช้ (การันตี/อันดับ 1/100%) — แก้แล้วส่งใหม่"
        f.update(bio_pending=bio, bio_status="pending")
        msg = "บันทึกแล้ว · ข้อความแนะนำตัวรอผู้ดูแลอนุมัติก่อนขึ้นหน้า"
    db.update_partner(p["id"], **f)
    return msg


def _shrink_photo(data: bytes, ext: str) -> tuple[bytes, str]:
    """รูปจากมือถือ: หมุนตาม EXIF · ย่อด้านยาวไม่เกิน PHOTO_EDGE · ตัดข้อมูลแฝง (EXIF/GPS) · มีพื้นโปร่ง = PNG อื่น ๆ = JPG
    เปิดไม่ได้ = (b"", ext)"""
    try:
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(data))
        im.load()
        im = ImageOps.exif_transpose(im)
        im.thumbnail((PHOTO_EDGE, PHOTO_EDGE))
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im.convert("RGBA").save(out, "PNG", optimize=True)
            return out.getvalue(), "png"
        im.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
        return out.getvalue(), "jpg"
    except Exception:
        return b"", ext


def save_photo(p, data: bytes) -> str:
    if not data:
        return "ยังไม่ได้เลือกรูป"
    if len(data) > PHOTO_UPLOAD_MAX:
        return "รูปใหญ่เกิน 15 MB"
    ext = next((e for sig, e in PHOTO_TYPES.items() if data.startswith(sig)), None)
    if ext == "webp" and data[8:12] != b"WEBP":
        ext = None
    if not ext:
        return "รองรับเฉพาะ JPG PNG WEBP"
    data, ext = _shrink_photo(data, ext)
    if not data:
        return "เปิดไฟล์รูปนี้ไม่ได้ ลองถ่ายใหม่หรือเลือกรูปอื่น"
    if len(data) > PHOTO_MAX:
        return "รูปใหญ่เกิน 2 MB หลังย่อแล้ว ลองเลือกรูปอื่น"
    from pathlib import Path
    d = Path(__file__).resolve().parent / "static" / "gen" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(10)}.{ext}"
    (d / name).write_bytes(data)
    url = f"/static/gen/agents/{name}"
    db.update_partner(p["id"], photo_pending=url, photo_orig=url, photo_ai=None,
                      photo_ai_status="queued" if photo_ai_on() else None)
    return "อัปโหลดแล้ว · รูปรอผู้ดูแลอนุมัติก่อนขึ้นหน้า" + (" · AI กำลังแต่งชุดยูนิฟอร์ม เจอ.AI ให้ (หน้าเดิม) รอสักครู่แล้วรีเฟรช" if photo_ai_on() else "")


# ---------- AI แต่งรูปตัวแทนใส่สูท (Gemini · หน้าเดิม) ----------
# เจ้าของตัดสิน (9 ธ.ค. 2026): ใช้ Gemini แต่งรูป · หน้าตาคงเดิม แต่งแค่ชุด ทรงผมให้เรียบร้อย แสง พื้นหลัง
# ตัวแทนเลือกเองว่าจะใช้รูป AI หรือรูปเดิม → แล้วรอผู้ดูแลอนุมัติเหมือนเดิม · ไม่มีคีย์ Gemini = ไม่มีปุ่มนี้
# ยูนิฟอร์ม เจอ.AI (เจ้าของกำหนด 18 ธ.ค. 2026): สูทสีครีม เสื้อเชิ้ตดำ พื้นหลังส้มแบรนด์ · ส่งรูปอ้างอิงชุด (static/agent-uniform.jpg) ไปด้วย
PHOTO_PROMPT = (
    "The FIRST image is a photo of a real person. Edit it into a professional brand portrait wearing the company uniform. "
    "Keep the person's identity exactly the same: do not change the face, facial features, face shape, eyes, nose, mouth, "
    "skin tone, age, ethnicity, body shape, glasses or facial hair. Do not beautify, slim or retouch the face. "
    "Change only: clothing to the uniform — a well-fitted light cream / off-white single-breasted blazer worn open over a plain black "
    "button-up shirt (top button closed, no tie), dark trousers; hands loosely clasped in front at waist level; tidy the existing hairstyle; "
    "soft even studio lighting. "
    "Background: a completely flat, solid, pure chroma-key green (#00FF00) filling the whole frame, with no gradient, texture, props, "
    "floor line or shadows; no green light spill or reflection on the skin, hair or clothing. "
    "Framing: head to just below the waist, centered, facing the camera, portrait orientation 4:5, with empty background above the head "
    "and on both sides; only the body may touch the bottom edge. Photorealistic, natural skin texture. No text, no logos, no watermark. "
    "If a SECOND image is given, it is ONLY a reference for the uniform and the pose: copy the clothing and hand position from it, "
    "ignore its background colour, and never copy or blend that person's face or body into the result."
)
CHROMA_MIN_GREEN = 15     # ขอบภาพต้องเขียวกว่าแดง/น้ำเงิน (G − max(R,B)) อย่างน้อยเท่านี้ ไม่งั้นไม่ตัด (Gemini มักให้เขียวหม่น ไม่ใช่ #00FF00)
CHROMA_CAND = 4           # พิกเซลที่ "อาจเป็นพื้น" = เขียวกว่าแดง/น้ำเงินตั้งแต่เท่านี้ · ผิวคน สูทครีม เชิ้ตดำ ผมดำ ไม่ผ่านเกณฑ์นี้
CHROMA_MASK_W = 640       # หาพื้นหลังที่ความกว้างนี้แล้วขยายกลับ (เร็วและขอบนุ่ม)


def cutout(data: bytes) -> bytes | None:
    """ตัดพื้นหลังเขียวออก → PNG โปร่งแสง (RGBA): พื้นหลัง = พิกเซลเขียวที่ต่อเนื่องกันจากขอบภาพเข้ามา
    (ไล่เฉด/ขอบมืดได้ แต่ต้องยังเขียวกว่าแดงและน้ำเงิน) · คืน None ถ้าขอบไม่เขียวหรือพื้นที่ที่ตัดผิดปกติ ให้ใช้รูปตามที่ได้"""
    import io
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    im = Image.open(io.BytesIO(data)).convert("RGB")
    W, H = im.size
    s = min(1.0, CHROMA_MASK_W / W)
    small = im.resize((max(1, round(W * s)), max(1, round(H * s))), Image.LANCZOS).filter(ImageFilter.GaussianBlur(0.6))
    w, h = small.size
    r, g, b = small.split()
    green = ImageChops.subtract(g, ImageChops.lighter(r, b))           # 0..255 = เขียวกว่าช่องอื่นเท่าไร (ติดลบ = 0)
    seeds = [(x, 2) for x in range(2, w - 2, max(1, w // 10))] \
          + [(x, y) for y in range(2, h - 2, max(1, h // 10)) for x in (2, w - 3)] + [(2, h - 3), (w - 3, h - 3)]
    greens = sorted(green.getpixel(p) for p in seeds)
    if greens[len(greens) // 2] < CHROMA_MIN_GREEN:
        return None
    cand = green.point(lambda v: 255 if v >= CHROMA_CAND else 0)      # 255 = อาจเป็นพื้น
    for p in seeds:
        if cand.getpixel(p) == 255:                                    # เทเฉพาะจุดที่เป็นพื้น และยังไม่ถูกเท (128)
            ImageDraw.floodfill(cand, p, 128)
    mask = cand.point(lambda v: 255 if v == 128 else 0)                # 255 = พื้นหลังที่ต่อถึงขอบ
    fg = ImageChops.invert(mask)                                       # เก็บเฉพาะก้อนทึบที่ต่อกับตัวคน · เศษมุมภาพ (เงา/ขอบมืด) ทิ้ง
    seed = next((p for p in ((w // 2, h // 2), (w // 2, h - 3), (w // 2, h // 3), (w // 2, 2 * h // 3)) if fg.getpixel(p) == 255), None)
    if seed:
        ImageDraw.floodfill(fg, seed, 128)
        mask = fg.point(lambda v: 0 if v == 128 else 255)
    share = sum(mask.histogram()[255:]) / (w * h)
    if not 0.15 <= share <= 0.9:
        return None
    alpha = ImageChops.invert(mask).filter(ImageFilter.MinFilter(3))   # กินขอบเขียวบาง ๆ
    alpha = alpha.resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(0.8))
    r, g, b = im.split()
    g2 = ImageChops.darker(g, ImageChops.lighter(r, b))                # ล้างสีเขียวที่สะท้อนตามขอบ (despill)
    out = Image.merge("RGBA", (r, g2, b, alpha))
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def uniform_ref() -> bytes | None:
    """รูปอ้างอิงยูนิฟอร์มที่ส่งให้ Gemini ดูพร้อมรูปตัวแทน (ไม่มีไฟล์ = ส่งแค่คำบรรยาย)"""
    from pathlib import Path
    f = Path(__file__).resolve().parent / "static" / "agent-uniform.jpg"
    try:
        return f.read_bytes() or None
    except OSError:
        return None
def photo_model() -> str:
    import os
    return os.getenv("GEO_AGENT_PHOTO_MODEL", "gemini-2.5-flash-image")


def photo_daily() -> int:
    return int(_num("agent_photo_daily", 3))


def photo_ai_on() -> bool:
    if HOOKS.get("photo"):
        return True
    from . import ai_visibility as av
    return bool(av._key("gemini"))


def _photo_used_today(pid: int) -> int:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT COUNT(*) AS n FROM agent_ai_log WHERE partner_id=? AND kind='photo' AND created_at>=?"),
                         (pid, _today())).fetchone()["n"]


def _gemini_photo(data: bytes, mime: str) -> bytes:
    """ส่งรูป + คำสั่งให้ Gemini แก้ภาพ → bytes รูปใหม่ (โยน RuntimeError พร้อมเหตุผลถ้าไม่ได้)"""
    import urllib.request, urllib.error
    from . import ai_visibility as av
    key, base = av._key("gemini"), av.BASES["gemini"]
    if not key:
        raise RuntimeError("ยังไม่ได้ใส่คีย์ Gemini")
    parts = [{"text": PHOTO_PROMPT},
             {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}]
    ref = uniform_ref()
    if ref:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(ref).decode()}})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": "4:5"}}}
    req = urllib.request.Request(f"{base}/v1beta/models/{photo_model()}:generateContent",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini ตอบ HTTP {e.code}")
    cand = (out.get("candidates") or [{}])[0]
    for part in (cand.get("content") or {}).get("parts") or []:
        blob = part.get("inline_data") or part.get("inlineData")
        if blob and blob.get("data"):
            return base64.b64decode(blob["data"])
    raise RuntimeError(f"Gemini ไม่ส่งรูปกลับ ({cand.get('finishReason') or (out.get('promptFeedback') or {}).get('blockReason') or 'ไม่ทราบเหตุผล'})")


def run_photo_ai(pid: int) -> str:
    """แต่งรูปที่ตัวแทนอัปโหลดล่าสุด · เรียกเบื้องหลังหลังอัปโหลด หรือกด "ลองใหม่" · จำกัดครั้งต่อวัน"""
    from pathlib import Path
    p = db.get_partner(pid)
    if not is_agent(p) or not _get(p, "photo_orig"):
        return "ยังไม่มีรูปที่อัปโหลด"
    if not photo_ai_on():
        db.update_partner(pid, photo_ai_status=None)
        return "ยังไม่ได้เปิดใช้ AI แต่งรูป"
    if _photo_used_today(pid) >= photo_daily():
        db.update_partner(pid, photo_ai_status="limit")
        return f"ใช้ AI แต่งรูปครบ {photo_daily()} ครั้งของวันนี้แล้ว ลองใหม่พรุ่งนี้"
    src = Path(__file__).resolve().parent / p["photo_orig"].lstrip("/")
    try:
        data = src.read_bytes()
    except OSError:
        db.update_partner(pid, photo_ai_status="failed")
        return "หารูปต้นฉบับไม่เจอ อัปโหลดใหม่อีกครั้ง"
    ext = next((e for sig, e in PHOTO_TYPES.items() if data.startswith(sig)), "jpg")
    mime = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[ext]
    db.update_partner(pid, photo_ai_status="working")
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_ai_log(partner_id,kind,created_at) VALUES(?,?,?)"), (pid, "photo", db.now()))
    try:
        out = (HOOKS.get("photo") or _gemini_photo)(data, mime)
    except Exception as e:
        db.update_partner(pid, photo_ai_status="failed")
        return f"AI แต่งรูปไม่สำเร็จ ({str(e)[:80]}) · ใช้รูปเดิมไปก่อนได้"
    try:
        out = cutout(out) or out                                        # พื้นเขียว → โปร่งแสง · ไม่เขียว = ใช้ตามที่ได้
    except Exception:
        pass
    oext = next((e for sig, e in PHOTO_TYPES.items() if out.startswith(sig)), None)
    if not oext or len(out) > 8 * PHOTO_MAX:
        db.update_partner(pid, photo_ai_status="failed")
        return "AI ส่งไฟล์รูปที่ใช้ไม่ได้กลับมา · ใช้รูปเดิมไปก่อนได้"
    name = f"{secrets.token_hex(10)}.{oext}"
    (src.parent / name).write_bytes(out)
    db.update_partner(pid, photo_ai=f"/static/gen/agents/{name}", photo_ai_status="ready")
    return "AI แต่งชุดยูนิฟอร์มเสร็จแล้ว · เลือกได้ว่าจะใช้รูปไหนขึ้นหน้า sale page"


RESET_FIELDS = dict(welcome_seen_at=None, gate_waived=0, line_uid=None, line_link_code=None, payout_enc=None, payout_at=None, meet_json=None,
                    photo=None, photo_pending=None, photo_orig=None, photo_ai=None, photo_ai_status=None,
                    bio=None, bio_pending=None, bio_status=None)
RESET_TABLES = ("academy_progress", "academy_exams", "agent_contract_accepts", "agent_login_tokens", "agent_replies", "agent_ai_log",
                "agent_help", "sales_chats")


def reset_test(pid: int, confirm_email: str, who: str) -> str:
    """บัญชีที่ใช้ทดลองระบบ → กลับเป็นเหมือนเพิ่งได้รับอนุมัติ: วิดีโอต้อนรับ สัญญา อคาเดมี่ สอบ หน้าขาย (รูป/แนะนำตัว) ข้อมูลรับเงิน LINE แชต
    คงไว้: ชื่อ อีเมล เบอร์ ลิงก์หน้าขาย ทีม สถานะ กลุ่มนำร่อง · ไม่ลบเมื่อมีลีด/ใบเสนอราคา/ค่าคอม (เงินจริงห้ามหาย) · ต้องพิมพ์อีเมลยืนยัน"""
    p = db.get_partner(pid)
    if not is_agent(p):
        return "ไม่พบตัวแทนนี้"
    if (confirm_email or "").strip().lower() != (p["email"] or "").strip().lower():
        return "พิมพ์อีเมลของตัวแทนให้ตรงก่อน จึงจะรีเซ็ตได้"
    with db.get_conn() as c:
        leads = c.execute(db.q("SELECT COUNT(*) AS n FROM leads WHERE partner_id=?"), (pid,)).fetchone()["n"]
        money = (c.execute(db.q("SELECT COUNT(*) AS n FROM commission_lines WHERE partner_id=?"), (pid,)).fetchone()["n"]
                 + c.execute(db.q("SELECT COUNT(*) AS n FROM partner_commissions WHERE partner_id=?"), (pid,)).fetchone()["n"])
    if leads or money:
        return f"รีเซ็ตไม่ได้: {name_of(p)} มีลีด {leads} รายการ · ค่าคอม {money} รายการ — โอนลีดให้คนอื่นหรือปิดงานก่อน (ข้อมูลเงินจริงไม่ลบ)"
    n = 0
    with db.get_conn() as c:
        for t in RESET_TABLES:
            n += c.execute(db.q(f"DELETE FROM {t} WHERE partner_id=?"), (pid,)).rowcount or 0
    db.update_partner(pid, **RESET_FIELDS)
    from . import partners
    partners._record(pid, f"รีเซ็ตบัญชีทดลองเป็นค่าเริ่มต้น ({who}) · ลบข้อมูล {n} แถว")
    return f"รีเซ็ต {name_of(p)} เป็นค่าเริ่มต้นแล้ว — เข้าระบบครั้งถัดไปจะเริ่มจากวิดีโอต้อนรับ"


def reset_photo_quota(pid: int, who: str) -> str:
    """ผู้ดูแลล้างโควตาแต่งรูปของวันนี้ให้ตัวแทนคนนี้ (ใช้ตอนทดสอบหรือรูปไม่ผ่านหลายรอบ)"""
    p = db.get_partner(pid)
    if not is_agent(p):
        return "ไม่พบตัวแทน"
    with db.get_conn() as c:
        n = c.execute(db.q("DELETE FROM agent_ai_log WHERE partner_id=? AND kind='photo' AND created_at>=?"), (pid, _today())).rowcount
    if _get(p, "photo_ai_status") == "limit":
        db.update_partner(pid, photo_ai_status="ready" if _get(p, "photo_ai") else None)
    return f"ล้างโควตาแต่งรูปวันนี้ของ {name_of(p)} แล้ว ({n} ครั้ง) · ให้ AI แต่งได้อีก {photo_daily()} ครั้ง"


def choose_photo(p, which: str) -> str:
    """ตัวแทนเลือกรูปที่จะส่งให้ผู้ดูแลอนุมัติ: ai = รูปที่ AI แต่ง · orig = รูปที่อัปโหลดเอง"""
    url = _get(p, "photo_ai") if which == "ai" else _get(p, "photo_orig")
    if not url:
        return "ไม่มีรูปนี้"
    if url == _get(p, "photo"):
        return "ใช้รูปนี้อยู่แล้ว"
    if which == "ai":        # เจ้าของตัดสิน (18 ธ.ค. 2026): รูปยูนิฟอร์มที่ AI แต่งจากหน้าเดิม ขึ้นหน้าได้เลย ไม่ต้องรออนุมัติ
        db.update_partner(p["id"], photo=url, photo_pending=None)
        return "ใช้รูปยูนิฟอร์ม เจอ.AI แล้ว · ขึ้นหน้า sale page ทันที"
    db.update_partner(p["id"], photo_pending=url)
    return "เลือกรูปเดิมแล้ว · รอผู้ดูแลอนุมัติก่อนขึ้นหน้า"


def review(pid: int, what: str, ok: bool, who: str) -> str:
    from . import partners
    p = db.get_partner(pid)
    if not is_agent(p):
        return "ไม่ใช่ตัวแทน"
    if what == "bio" and _get(p, "bio_pending"):
        db.update_partner(pid, **({"bio": p["bio_pending"]} if ok else {}), bio_pending=None, bio_status="approved" if ok else "rejected")
    elif what == "photo" and _get(p, "photo_pending"):
        db.update_partner(pid, **({"photo": p["photo_pending"]} if ok else {}), photo_pending=None)
    else:
        return "ไม่มีรายการรออนุมัติ"
    partners._record(pid, f"{'อนุมัติ' if ok else 'ไม่อนุมัติ'}{'ข้อความแนะนำตัว' if what == 'bio' else 'รูป'} ({who})")
    from . import team_line
    told = team_line.account(pid, f"{what}-{'ok' if ok else 'no'}")
    return "อนุมัติแล้ว" if ok else "ไม่อนุมัติ แจ้งตัวแทนแล้ว" if told else "ไม่อนุมัติ — แจ้งตัวแทนให้แก้"


def pending_reviews() -> list:
    return [p for p in list_agents() if _get(p, "bio_pending") or _get(p, "photo_pending")]


# ---------- หน้า sale page ----------
def live(p) -> bool:
    """หน้าเปิดให้ลูกค้าเห็นได้: ตัวแทนที่อนุมัติแล้ว + ผ่านบทบังคับในอคาเดมี่ (หรือผู้ดูแลยกเว้นให้)"""
    return (is_agent(p) and p["status"] == "active" and (bool(_get(p, "gate_waived")) or gate_passed(p["id"]))
            and (not contract(p)["required"] or bool(contract_accepted(p["id"]))))


def waive_gate(pid: int, on: bool, who: str, reason: str = "") -> str:
    """ผู้ดูแลเปิดหน้าให้ก่อนเรียนบทบังคับ (เช่น ตัวแทนที่อบรมนอกระบบแล้ว) · บันทึกว่าใครยกเว้นและเพราะอะไร"""
    from . import partners
    p = db.get_partner(pid)
    if not is_agent(p):
        return "ไม่ใช่ตัวแทน"
    if on and not (reason or "").strip():
        return "ใส่เหตุผลก่อนยกเว้น (เช่น อบรมนอกระบบแล้ว)"
    db.update_partner(pid, gate_waived=1 if on else 0)
    partners._record(pid, (f"ยกเว้นบทบังคับ เปิดหน้าได้เลย: {reason.strip()[:200]}" if on else "ยกเลิกการยกเว้นบทบังคับ") + f" ({who})")
    return "เปิดหน้าให้แล้ว ไม่ต้องรอบทบังคับ" if on else "ยกเลิกการยกเว้นแล้ว — ต้องเรียนบทบังคับให้ผ่านก่อนหน้าจะเปิด"


def first_ref(cookie_code: str):
    """ลิงก์แรกได้: คุกกี้เดิมยังชี้พาร์ตเนอร์/ตัวแทนที่ active อยู่ = ไม่ทับ"""
    if not cookie_code:
        return None
    p = db.find_partner(code=cookie_code)
    return p if p and p["status"] == "active" else None


def page_ctx(p) -> dict:
    inds = [i for i in (_get(p, "industries") or "").split(",") if i in INDUSTRIES]
    return {"agent": p, "name": name_of(p), "photo": _get(p, "photo"), "bio": _get(p, "bio"),
            "line_id": _get(p, "line_id"), "phone": _get(p, "phone"), "template": _get(p, "template") if _get(p, "template") in TEMPLATES else "clean",
            "industries": [{"key": i, "label": INDUSTRIES[i], "href": INDUSTRY_LINK.get(i)} for i in inds], "disclosure": DISCLOSURE,
            "code": p["code"]}


# ---------- ลีดของใครของมัน ----------
def own_leads(p) -> list:
    return db.leads_of_partner(p["id"])


AGENT_LEAD_STATUS = {"new": "ใหม่ ยังไม่ได้ติดต่อ", "contacted": "ติดต่อแล้ว", "meeting": "นัดคุยแล้ว",
                     "quote": "ขอใบเสนอราคาจากทีม", "not_interested": "ไม่สนใจ"}


def lead_rows(p) -> list:
    """ลีดของตัวแทน + สถานะที่ตัวแทนอัปเดต + โน้ตล่าสุด + ลิงก์ผลตรวจ (ไว้อธิบายลูกค้า)"""
    from . import leads as L, partners, agent_deals as AD, agent_meet as AM, agent_handoff as AH
    out = []
    closing = closing_for(p)
    for l in own_leads(p):
        evs = [e for e in db.list_lead_events(l["id"], 30) if e["kind"] in ("agent_note", "agent_status", "agent_quote", "agent_follow", "agent_meet", "agent_handoff")]
        q = open_quote(l["id"]) or next((x for x in db.list_quotes(l["id"]) if x["status"] == "paid"), None)
        stage, stage_label = deal_stage(l, q)
        out.append({"id": l["id"], "domain": l["domain"], "team_status": L.STATUS_LABEL.get(l["status"], l["status"]),
                    "status": (lambda st: st if closing else DEAL_TO_LEGACY.get(st, st))(_get(l, "agent_status") or "new"), "at": (l["created_at"] or "")[:10],
                    "stage": stage, "stage_label": stage_label, "follow_at": _get(l, "agent_follow_at"),
                    "quote": ({"id": q["id"], "number": q["number"], "status": q["status"], "first": q["first_total"],
                               "url": f"{partners._base()}/q/{q['token']}", "pending": _get(q, "approval") == "pending",
                               "catalog": bool(_get(q, "catalog")), "plan": _plan_state(q)} if q is not None else None),
                    "has_email": bool(l["email"]), "audit": audit_state(l),
                    "report": f"{partners._base()}/audit/{l['token']}" if l["token"] and l["audit_at"] else "",
                    "notes": [{"at": (e["created_at"] or "")[5:16].replace("T", " "), "text": e["note"]} for e in evs[:5]]})
        if closing:
            call = AD.call_of(l)
            out[-1].update({"unsub": bool(_get(l, "unsub_at")), "call": call, "rec": AD.recommend(call) if call else None,
                            "follow": AD.follow_state(p, l, q) if (q is not None and q["status"] in ("sent", "viewed")) else None,
                            "meet": AM.card(p, l), "handoff": AH.view(AH.quote_of(l["id"])) if l["status"] == "won" else None})
    return out


def update_lead(p, lead_id: int, status: str = "", note: str = "") -> str:
    """ตัวแทนอัปเดตลีดของตัวเอง: สถานะ · โน้ต · "ขอใบเสนอราคา" = ส่งต่อทีมเจอ.AI (แจ้งผู้ดูแล) · ลีดของคนอื่นแก้ไม่ได้"""
    from . import pipeline
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return "ไม่พบลีดนี้"
    note = (note or "").strip()[:1000]
    msgs = []
    actor = f"agent:{name_of(p)}"
    if status in AGENT_LEAD_STATUS and status != (_get(lead, "agent_status") or "new"):
        db.update_lead(lead_id, agent_status=status)
        if status == "quote":
            db.add_lead_event(lead_id, "agent_quote", f"ตัวแทน {name_of(p)} ขอให้ทีมทำใบเสนอราคา" + (f": {note}" if note else ""), actor)
            pipeline.alert_admins(f"🧾 ตัวแทน {name_of(p)} ขอใบเสนอราคาให้ {lead['domain'] or 'ลีด #' + str(lead_id)}" + (f" — {note[:160]}" if note else ""),
                                  f"/admin/leads/{lead_id}", "lead", subject=f"ตัวแทนขอใบเสนอราคา: {lead['domain'] or lead_id}")
            msgs.append("ส่งต่อทีมเจอ.AI ทำใบเสนอราคาแล้ว")
            note = ""
        else:
            db.add_lead_event(lead_id, "agent_status", f"ตัวแทนอัปเดต: {AGENT_LEAD_STATUS[status]}", actor)
            msgs.append(f"สถานะ: {AGENT_LEAD_STATUS[status]}")
    if note:
        db.add_lead_event(lead_id, "agent_note", note, actor)
        msgs.append("บันทึกโน้ตแล้ว")
    return " · ".join(msgs) or "ไม่มีอะไรเปลี่ยน"


# ---------- ปิดการขายเอง (flag agent_closing): ใบเสนอราคาจากแคตตาล็อก · อนุมัติ · สถานะดีล ----------
CLOSING_FLAG = "agent_closing"
DEAL_STATUS = {"new": "ใหม่ ยังไม่ได้ติดต่อ", "contacted": "ติดต่อแล้ว", "meeting": "นัดคุยแล้ว", "met": "คุยแล้ว",
               "nurture": "รอจังหวะ (มีวันกลับมาคุย)", "lost": "ไม่ได้ดีล"}
LOST_REASONS = {"price": "แพง", "not_ready": "ยังไม่พร้อม", "other_vendor": "ใช้เจ้าอื่น", "unreachable": "ติดต่อไม่ได้", "other": "อื่น ๆ"}
QUOTE_STAGE = {"pending": "รออนุมัติข้อเสนอ", "draft": "ร่าง", "sent": "ส่งข้อเสนอแล้ว", "viewed": "ลูกค้าเปิดดูข้อเสนอแล้ว",
               "accepted": "ตกลงแล้ว รอจ่าย", "claimed": "แจ้งจ่ายแล้ว รอบัญชียืนยัน", "paid": "ปิดได้ ✓"}
LEGACY_TO_DEAL = {"quote": "met", "not_interested": "lost"}
DEAL_TO_LEGACY = {"met": "meeting", "nurture": "contacted", "lost": "not_interested"}      # ออกจากกลุ่มปิดการขายเองแล้ว


def closing_on() -> bool:
    from . import flags
    return flags.enabled(FLAG) and flags.enabled(CLOSING_FLAG)


def closing_scope() -> str:
    """all = ทุกคน (ค่าเริ่มต้นเดิม) · pilot = เฉพาะตัวแทนที่เจ้าของเลือก (app/agent_rollout.py)"""
    return "pilot" if db.get_setting("agent_closing_scope") == "pilot" else "all"


def closing_for(p=None) -> bool:
    """ตัวแทนคนนี้ปิดการขายเองได้ไหม · p = แถวตัวแทน หรือ id · None = ถามแบบไม่ผูกคน (จริงเมื่อเปิดให้ทุกคน)"""
    if not closing_on():
        return False
    if closing_scope() == "all":
        return True
    p = db.get_partner(p) if isinstance(p, int) else p
    return bool(p) and bool(_get(p, "closing_pilot"))


def lead_statuses(p=None) -> dict:
    return DEAL_STATUS if closing_for(p) else AGENT_LEAD_STATUS


def certified(pid: int) -> bool:
    """ได้ใบรับรอง = ผ่านตอนที่ 7 + สอบ Roleplay ผ่าน → ส่งใบเสนอราคาได้เองโดยไม่ต้องรออนุมัติ"""
    ex = exam_best(pid)
    return gate_ok(pid) and bool(ex and ex["passed"])


def _quotes_of(lead_id: int) -> list:
    return db.list_quotes(lead_id)


def open_quote(lead_id: int):
    from . import quotes as Q
    return next((q for q in _quotes_of(lead_id) if q["status"] in Q.OPEN), None)


def _plan_state(q) -> str:
    """แผน 12 เดือนของใบ: "" ไม่มี · draft · confirmed"""
    raw = _get(q, "work_plan")
    if not raw:
        return ""
    try:
        return json.loads(raw).get("status") or "draft"
    except (ValueError, TypeError):
        return ""


def deal_stage(lead, q=None) -> tuple[str, str]:
    """สถานะที่โชว์: ระบบเปลี่ยนเองจากใบเสนอราคา (ตัวแทนแก้ไม่ได้) · ไม่มีใบเปิดอยู่ = สถานะที่ตัวแทนตั้ง"""
    q = q if q is not None else (open_quote(lead["id"]) or next((x for x in _quotes_of(lead["id"]) if x["status"] == "paid"), None))
    if q is not None:
        key = "pending" if (q["status"] == "draft" and _get(q, "approval") == "pending") else q["status"]
        if key in QUOTE_STAGE:
            return key, QUOTE_STAGE[key]
    st = _get(lead, "agent_status") or "new"
    closing = closing_for(_get(lead, "partner_id"))
    st = (LEGACY_TO_DEAL if closing else DEAL_TO_LEGACY).get(st, st)
    return st, (DEAL_STATUS if closing else AGENT_LEAD_STATUS).get(st, st)


def quote_menu() -> dict:
    from . import catalog as C
    return {"cycles": {k: v[0] for k, v in C.CYCLES.items()}, "langs": C.LANGS, "promos": C.active_promos(), "max_langs": C.MAX_LANGS,
            "rates": {k: v[2] for k, v in C.CYCLES.items()}, "promo_cycles": {p["id"]: C.promo_cycles_text(p) for p in C.active_promos()}}


def _approver(p):
    tl = db.get_partner(_get(p, "team_lead_id")) if _get(p, "team_lead_id") else None
    return tl if (tl is not None and is_agent(tl) and tl["status"] == "active" and tl["id"] != p["id"] and closing_for(tl)) else None     # หัวหน้านอกกลุ่ม = ทีมเจอ.AI อนุมัติ


def make_quote(p, lead_id: int, cycle: str, langs, promo_id=None) -> tuple[dict | None, str]:
    """ตัวแทนออกใบเสนอราคาจากแคตตาล็อก (ราคาล็อก) · ได้ใบรับรองแล้ว = ส่งลูกค้าทันที · ยังไม่ได้ = รอหัวหน้าทีม (ไม่มีหัวหน้า = ผู้ดูแล) อนุมัติ"""
    from . import catalog as C, pipeline
    if not closing_for(p):
        return None, "ยังไม่เปิดให้ตัวแทนส่งใบเสนอราคาเอง"
    if not live(p):
        return None, "ต้องผ่านตอนที่ 7 และยอมรับสัญญาตัวแทนก่อน"
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return None, "ไม่พบลีดนี้"
    if lead["status"] == "unsubscribed":
        return None, "ลูกค้าขอไม่รับการติดต่อแล้ว ส่งใบเสนอราคาไม่ได้"
    q0 = open_quote(lead_id)
    if q0 is not None:
        return None, f"มีใบเสนอราคา {q0['number']} ที่ยังเปิดอยู่ — ยกเลิกใบเดิมก่อนออกใบใหม่"
    promo = None
    if promo_id:
        promo = C.get_promo(promo_id)
        if not C.promo_usable(promo, cycle):
            return None, "โปรนี้หมดเขตแล้ว หรือใช้กับรอบจ่ายนี้ไม่ได้"
    try:
        C.price(cycle, langs, promo)
    except ValueError as e:
        return None, str(e)
    ok = certified(p["id"])
    actor = f"agent:{name_of(p)}"
    q = pipeline.create_catalog_quote(lead, cycle, langs, promo["id"] if promo else None, created_by=actor, agent_id=p["id"],
                                      approval=None if ok else "pending")
    db.add_lead_event(lead_id, "agent_quote", f"ตัวแทน {name_of(p)} ออกใบเสนอราคา {q['number']} ({C.SHORT[cycle]} · {C.lang_names(langs)})", actor)
    if ok:
        msg = pipeline.send_quote(q, who=actor)
        return dict(db.get_quote(q["id"])), msg
    tl = _approver(p)
    if tl is not None:
        _notify_agent(tl, f"🧾 {name_of(p)} ขออนุมัติใบเสนอราคา {q['number']} ({C.SHORT[cycle]} · {len(C.parse_langs(langs))} ภาษา · งวดแรก {q['first_total']:,} บาท) — เปิดแดชบอร์ดเพื่ออนุมัติ",
                      subject="เจอ.AI: ใบเสนอราคารออนุมัติ", anchor="approvals")
        who = f"หัวหน้าทีม {name_of(tl)}"
    else:
        pipeline.alert_admins(f"🧾 ตัวแทน {name_of(p)} (ยังไม่ได้ใบรับรอง) ขออนุมัติใบเสนอราคา {q['number']} — ตรวจแล้วกดส่งที่หน้าลีด",
                              f"/admin/leads/{lead_id}", "lead", subject=f"ขออนุมัติใบเสนอราคา {q['number']}")
        who = "ทีมเจอ.AI"
    return dict(q), f"สร้างใบเสนอราคา {q['number']} แล้ว รอ{who}อนุมัติก่อนส่ง (ได้ใบรับรองแล้วจะส่งได้เองทันที)"


def cancel_quote(p, qid: int) -> str:
    """ตัวแทนยกเลิกใบของตัวเองที่ลูกค้ายังไม่ยืนยัน (เช่น เลือกภาษาผิด) — ยืนยันแล้ว/จ่ายแล้วต้องให้ทีมจัดการ"""
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"]) if q else None
    if not q or not lead or lead["partner_id"] != p["id"]:
        return "ไม่พบใบเสนอราคานี้"
    if q["status"] not in ("draft", "sent", "viewed"):
        return "ลูกค้ายืนยันใบนี้แล้ว ยกเลิกเองไม่ได้ — กดขอความช่วยเหลือจากทีม"
    db.update_quote(qid, status="cancelled", approval=("cancelled" if _get(q, "approval") == "pending" else _get(q, "approval")))
    db.add_lead_event(lead["id"], "agent_quote", f"ตัวแทน {name_of(p)} ยกเลิกใบเสนอราคา {q['number']}", f"agent:{name_of(p)}")
    return f"ยกเลิกใบ {q['number']} แล้ว"


def pending_approvals(tl) -> list[dict]:
    """ใบที่ลูกทีมขออนุมัติ — โชว์เฉพาะแพ็กเกจ/ยอด ไม่โชว์ชื่อเว็บหรือช่องทางติดต่อลูกค้า (PDPA)"""
    from . import quotes as Q
    out = []
    for m in members(tl):
        for l in own_leads(m):
            for q in _quotes_of(l["id"]):
                if q["status"] == "draft" and _get(q, "approval") == "pending":
                    c = Q.catalog_info(q)
                    out.append({"id": q["id"], "number": q["number"], "agent": name_of(m), "cycle": c["short"], "langs": c["lang_names"],
                                "first": q["first_total"], "total": c["contract_total"], "promo": c["promo"], "at": (q["created_at"] or "")[:16].replace("T", " ")})
    return out


def approve_quote(tl, qid: int, ok: bool, note: str = "") -> str:
    from . import pipeline
    q = db.get_quote(qid)
    lead = db.get_lead(q["lead_id"]) if q else None
    m = db.get_partner(lead["partner_id"]) if lead and lead["partner_id"] else None
    if not q or m is None or _approver(m) is None or _approver(m)["id"] != tl["id"]:
        return "ไม่พบใบที่รออนุมัติ"
    if q["status"] != "draft" or _get(q, "approval") != "pending":
        return "ใบนี้ไม่ได้รออนุมัติแล้ว"
    who = f"หัวหน้าทีม:{name_of(tl)}"
    note = (note or "").strip()[:300]
    if not ok:
        db.update_quote(qid, status="cancelled", approval="rejected", approved_by=who, approved_at=db.now())
        db.add_lead_event(lead["id"], "agent_quote", f"{who} ไม่อนุมัติ {q['number']}" + (f": {note}" if note else ""), who)
        _notify_agent(m, f"ใบเสนอราคา {q['number']} ไม่ผ่านการอนุมัติ" + (f" — {note}" if note else "") + " ออกใบใหม่ได้ที่แดชบอร์ด", subject="เจอ.AI: ใบเสนอราคาไม่ผ่านการอนุมัติ", anchor=f"lead{lead['id']}")
        return f"ไม่อนุมัติ {q['number']} แล้ว แจ้งลูกทีมแล้ว"
    db.update_quote(qid, approval="approved", approved_by=who, approved_at=db.now())
    res = pipeline.send_quote(db.get_quote(qid), who=who)
    _notify_agent(m, f"✅ {q['number']} อนุมัติแล้ว ระบบส่งให้ลูกค้าแล้ว — ติดตามต่อได้เลย", subject="เจอ.AI: ใบเสนอราคาอนุมัติแล้ว", anchor=f"lead{lead['id']}")
    return f"อนุมัติ {q['number']} แล้ว · {res}"


def set_deal(p, lead_id: int, status: str, note: str = "", follow_at: str = "", reason: str = "") -> str:
    """สถานะที่ตัวแทนตั้งเองเมื่อเปิด agent_closing · รอจังหวะต้องมีวันกลับมาคุย · ไม่ได้ดีลต้องเลือกเหตุผล"""
    lead = db.get_lead(lead_id)
    if not lead or lead["partner_id"] != p["id"]:
        return "ไม่พบลีดนี้"
    actor = f"agent:{name_of(p)}"
    msgs = []
    note = (note or "").strip()[:1000]
    cur = deal_stage(lead)[0]
    if status in DEAL_STATUS and status != cur:
        if cur in QUOTE_STAGE and status not in ("lost", "nurture"):
            return "ดีลนี้มีใบเสนอราคาเดินอยู่ ระบบอัปเดตสถานะให้เอง (เปลี่ยนเป็นรอจังหวะ/ไม่ได้ดีลได้ หลังยกเลิกใบ)"
        if cur in QUOTE_STAGE:
            return "ยกเลิกใบเสนอราคาที่เปิดอยู่ก่อน แล้วค่อยเปลี่ยนเป็นรอจังหวะหรือไม่ได้ดีล"
        extra = {}
        if status == "nurture":
            try:
                d = dt.date.fromisoformat((follow_at or "").strip()[:10])
            except ValueError:
                return "รอจังหวะ: ใส่วันที่จะกลับมาคุย"
            if d <= dt.date.today():
                return "วันกลับมาคุยต้องเป็นวันในอนาคต"
            extra = {"agent_follow_at": d.isoformat()}
            label = f"รอจังหวะ กลับมาคุย {d.isoformat()}"
        elif status == "lost":
            if reason not in LOST_REASONS:
                return "ไม่ได้ดีล: เลือกเหตุผลก่อน"
            extra = {"agent_lost_reason": reason}
            label = f"ไม่ได้ดีล ({LOST_REASONS[reason]})"
        else:
            label = DEAL_STATUS[status]
        db.update_lead(lead_id, agent_status=status, **extra)
        db.add_lead_event(lead_id, "agent_status", f"ตัวแทนอัปเดต: {label}", actor)
        msgs.append(f"สถานะ: {label}")
        if status == "lost":
            from . import agent_meet
            gone = agent_meet.on_deal_closed(lead_id, "ดีลปิดแล้ว")       # นัดที่ค้างไม่ต้องเตือนต่อ
            if gone:
                msgs.append(gone)
    if note:
        db.add_lead_event(lead_id, "agent_note", note, actor)
        msgs.append("บันทึกโน้ตแล้ว")
    return " · ".join(msgs) or "ไม่มีอะไรเปลี่ยน"


def follow_due(today: str | None = None) -> list:
    """ลีดที่ตั้ง 'รอจังหวะ' และถึงวันกลับมาคุยแล้ว (แดชบอร์ดขึ้นเตือน)"""
    today = today or dt.date.today().isoformat()
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM leads WHERE agent_status='nurture' AND agent_follow_at IS NOT NULL AND agent_follow_at<=?"), (today,)).fetchall()


# ---------- เมนู CRM ตัวแทน (รอบ 2 · 18 ธ.ค. 2026) ----------
# ลิงก์เก่าที่ชี้ส่วนในหน้าเดียว (/agent/<token>#ส่วน) → หน้าใหม่ที่ส่วนนั้นย้ายไปอยู่ · ใช้ทั้งปุ่มในระบบ อีเมล และ LINE
DASH_PAGES = {"link": "/page", "profile": "/page", "photo": "/page", "cases": "/page", "qr": "/page", "assets": "/page",
              "calendar": "/meet", "meetings": "/meet", "leads": "/deals", "board": "/deals", "help": "/deals", "mycust": "/deals",
              "pool": "/find", "chats": "/find", "draft": "/find", "addlead": "/find",
              "commission": "/money", "payout": "/money", "metrics": "/money", "notify": "/settings", "account": "/settings",
              "approvals": "/team", "team": "/team", "invite": "/team"}


def dash_sub(frag: str) -> str:
    """'lead12' → '/lead/12' · 'payout' → '/money' · ส่วนที่อยู่หน้า "วันนี้" (สัญญา งาน อนุมัติ ทีม) → ''"""
    import re
    m = re.fullmatch(r"(?:lead|close)(\d+)", frag or "")
    return f"/lead/{m.group(1)}" if m else DASH_PAGES.get(frag or "", "")


def add_own_lead(p, site: str, name: str = "", contact: str = "", note: str = "", consent: bool = False) -> tuple[int | None, str]:
    """ตัวแทนเพิ่มลีดที่หาเอง → เป็นดีลของตัวแทนทันที · ระบบไม่ทักเอง (source=agent ไม่อยู่ในรายการที่ SDR ติดตาม)
    ตรวจเว็บเบื้องหลังต่อให้ที่ start_audit · กันซ้ำ: ธุรกิจที่มีในระบบแล้ว (ลูกค้า/ลีดของคนอื่น) เพิ่มไม่ได้ ต้องขอทีมโอนให้"""
    import re
    from . import leads as L, agent_pool
    if not is_agent(p) or p["status"] != "active":
        return None, "บัญชีตัวแทนยังไม่เปิดใช้งาน"
    if not consent:
        return None, "ติ๊กยืนยันที่มาของข้อมูลติดต่อก่อน"
    url = L.normalize_url(site)
    if not url:
        return None, "ใส่เว็บไซต์หรือโดเมนของธุรกิจให้ถูก เช่น example.co.th"
    dom = L.domain_of(url)
    old = db.find_lead_by_domain(dom)
    if old is not None and old["partner_id"] == p["id"]:
        return old["id"], f"{dom} อยู่ในดีลของคุณแล้ว"
    if old is not None or L.customer_brand(dom):
        return None, f"{dom} มีในระบบแล้ว เพิ่มซ้ำไม่ได้ ถ้าคิดว่าควรเป็นดีลของคุณ ขอความช่วยเหลือจากทีมให้โอนให้"
    contact, name, note = (contact or "").strip()[:200], (name or "").strip()[:120], (note or "").strip()[:500]
    email = contact.lower() if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact) else ""
    lid = db.add_lead(url, dom, source="agent", name=name, email=email, contact="" if email else contact)
    db.update_lead(lid, partner_id=p["id"], agent_status="new", industry=agent_pool.industry_of(name, note, dom), notes=note or None)
    db.add_lead_event(lid, "agent_note", f"{name_of(p)} เพิ่มลีดเอง" + (f": {note}" if note else ""), f"agent:{p['id']}")
    return lid, f"เพิ่ม {dom} ในดีลของคุณแล้ว"


DELETE_WHY = {"money": "ดีลนี้มีใบเสนอราคาหรือเอกสารการเงินแล้ว", "talk": "ลูกค้ารายนี้ติดต่อเข้ามาแล้ว",
              "team": "ทีมเจอ.AI กำลังดูแลลีดนี้อยู่", "meet": "ดีลนี้มีนัดคุยแล้ว"}
DELETE_ALT = " จึงลบไม่ได้ ถ้าไม่ไปต่อ ให้ปิดดีลเป็น \"ไม่ได้ดีล\" แทน"


def delete_block(p, lead) -> str | None:
    """None = ไม่ใช่ลีดที่ตัวเองเพิ่ม (ไม่โชว์ปุ่ม) · "" = ลบได้ · ข้อความ = เหตุผลที่ลบไม่ได้"""
    if not lead or lead["partner_id"] != p["id"] or (lead["source"] or "") != "agent":
        return None
    with db.get_conn() as c:                                 # ลีดที่ตัวแทนคนอื่นเพิ่มแล้วโอนมา ไม่ใช่ของเราที่จะลบ
        mine = c.execute(db.q("SELECT 1 FROM lead_events WHERE lead_id=? AND kind='agent_note' AND actor=? AND note LIKE ? LIMIT 1"),
                         (lead["id"], f"agent:{p['id']}", "%เพิ่มลีดเอง%")).fetchone()
    if not mine:
        return None
    if lead["unsub_at"] or lead["status"] == "unsubscribed":
        return "ลูกค้ารายนี้ขอไม่รับการติดต่อ ต้องเก็บไว้กันทักซ้ำ จึงลบไม่ได้"
    if lead["line_user_id"] or lead["consent"]:
        return DELETE_WHY["talk"] + DELETE_ALT
    if lead["status"] != "new":
        return DELETE_WHY["team"] + DELETE_ALT
    why = db.lead_in_use(lead["id"])
    return DELETE_WHY[why] + DELETE_ALT if why else ""


def delete_lead(p, lead_id: int) -> tuple[bool, str]:
    from . import partners
    lead = db.get_lead(lead_id)
    why = delete_block(p, lead)
    if p["status"] != "active" or why is None:
        return False, "ลบได้เฉพาะลีดที่คุณเพิ่มเอง"
    if why:
        return False, why
    try:
        ok = db.delete_own_lead(lead_id, p["id"])
    except LookupError:
        ok = False
    if not ok:
        return False, "ลบไม่ได้ ดีลนี้เพิ่งมีการเปลี่ยนแปลง โหลดหน้าใหม่แล้วเช็กอีกครั้ง"
    partners._record(p["id"], f"ลบลีดที่เพิ่มเอง {lead['domain']}")
    return True, f"ลบ {lead['domain']} แล้ว"


AUDITS_PER_AGENT_PER_DAY = 20                         # ตรวจเว็บให้ลีดของตัวเอง · เท่าเพดานบัญชีที่ล็อกอินของหน้าตรวจเว็บฟรี


def audit_state(lead) -> dict:
    """ผลตรวจเว็บของลีดสำหรับหน้าตัวแทน: none | running | done | failed (เปิดเว็บไม่ได้ก็นับเป็น failed ให้กดตรวจใหม่ได้)"""
    from . import partners, snapshot
    url = f"{partners._base()}/audit/{lead['token']}" if lead["token"] and lead["audit_at"] else ""
    snap = snapshot.view(lead)
    st = snap.get("state")
    if st in ("queued", "running"):
        return {"state": "running", "url": "", "note": "กำลังตรวจเว็บ ราว 1–2 นาที"}
    if st == "failed":
        return {"state": "failed", "url": "", "note": "ตรวจเว็บไม่สำเร็จ"}
    if st in snapshot.DONE_STATES and snap.get("home_ok") is False:
        return {"state": "failed", "url": url, "note": "เปิดเว็บนี้ไม่ได้ เช็กที่อยู่เว็บอีกครั้ง"}
    return {"state": "done", "url": url, "note": ""} if url and lead["audit_json"] else {"state": "none", "url": "", "note": "ยังไม่ได้ตรวจเว็บ"}


def start_audit(p, lead_id: int) -> tuple[bool, str]:
    """ตรวจเว็บของลีดตัวเองเบื้องหลัง ผลเข้าดีลเดิม (ไม่สร้างลีดใหม่) · ไม่ทักลูกค้า · ไม่ถาม AI (ชั้นที่เสียเงินต่อครั้ง)"""
    from . import leads as L, netguard, snapshot
    lead = db.get_lead(lead_id)
    if not is_agent(p) or p["status"] != "active" or not lead or lead["partner_id"] != p["id"]:
        return False, "ตรวจเว็บไม่ได้ ดีลนี้ไม่ใช่ของคุณ หรือบัญชียังไม่เปิดใช้งาน"
    st = audit_state(lead)["state"]
    if st == "running":
        return True, "กำลังตรวจเว็บอยู่แล้ว"
    if st == "done":
        return True, "มีผลตรวจเว็บแล้ว"
    site = L.normalize_url(lead["site_url"] or "")
    if not site or not netguard.url_public(site):       # ชื่อที่ชี้เข้า IP ภายใน = ไม่ตรวจ (กัน SSRF)
        return False, "ตรวจเว็บนี้ไม่ได้ เช็กที่อยู่เว็บอีกครั้ง"
    since = (dt.datetime.now() - dt.timedelta(hours=24)).isoformat(timespec="seconds")
    if db.count_actor_events("agent_audit", f"agent:{p['id']}", since) >= AUDITS_PER_AGENT_PER_DAY:
        return False, f"ตรวจเว็บครบ {AUDITS_PER_AGENT_PER_DAY} ครั้งใน 24 ชม. แล้ว ลองใหม่พรุ่งนี้"
    if not lead["token"]:
        db.update_lead(lead_id, token=L.new_token())
    if snapshot.start(lead_id, site) == "started":
        db.add_lead_event(lead_id, "agent_audit", f"{name_of(p)} ตรวจเว็บ {lead['domain']}", f"agent:{p['id']}")
    return True, "เริ่มตรวจเว็บให้แล้ว รอราว 1–2 นาที"


def lead_is_agents(lead) -> bool:
    """ลีดนี้เป็นของตัวแทนขาย (ฝ่ายขายภายในไม่เห็น เว้นแต่ได้รับมอบหมาย)"""
    pid = _get(lead, "partner_id")
    return bool(pid) and is_agent(db.get_partner(pid))


def transfer_lead(lead_id: int, to_pid: int | None, reason: str, who: str) -> str:
    """ผู้จัดการโอนลีดระหว่างตัวแทน (ต้องมีเหตุผล · บันทึกในประวัติลีด)"""
    lead = db.get_lead(lead_id)
    to = db.get_partner(to_pid) if to_pid else None
    if not lead:
        return "ไม่พบลีด"
    if len((reason or "").strip()) < 5:
        return "ใส่เหตุผลการโอน"
    if to is not None and (not is_agent(to) or to["status"] != "active"):
        return "โอนได้เฉพาะตัวแทนที่ใช้งานอยู่"
    old = db.get_partner(lead["partner_id"]) if lead["partner_id"] else None
    if to is not None and not closing_for(to) and closing_for(old):
        q = open_quote(lead_id)
        if q is not None and _get(q, "agent_id"):
            return f"ดีลนี้มีใบเสนอราคา {q['number']} ที่ตัวแทนออกเองค้างอยู่ — โอนให้คนที่ปิดการขายเองได้ หรือโอนให้ทีมขายภายใน"
    if closing_on() and (to is None or old is None or to["id"] != old["id"]):
        from . import agent_meet
        agent_meet.on_deal_closed(lead_id, "เปลี่ยนตัวแทนที่ดูแล")          # นัดอยู่ในปฏิทินของตัวแทนเดิม
    db.update_lead(lead_id, partner_id=to["id"] if to else None)
    db.add_lead_event(lead_id, "partner_ref", f"โอนลีดจาก {name_of(old) if old else '—'} → {name_of(to) if to else 'ไม่มีตัวแทน'} · เหตุผล: {reason.strip()[:200]}", who)
    if (old["id"] if old else 0) != (to["id"] if to else 0):
        from . import team_line
        if old is not None:
            team_line.moved(old["id"], lead["domain"], False, lead_id)
        if to is not None:
            team_line.moved(to["id"], lead["domain"], True, lead_id)
    return "โอนลีดแล้ว"


def _receipts(lead_ids: list[int]) -> float:
    tot = 0.0
    for lid in lead_ids:
        tot += sum(float(r["subtotal"] or 0) for r in db.list_acct_docs("receipt", lead_id=lid, limit=500) if r["status"] != "void")
    return round(tot, 2)


def team_summary(p) -> list[dict]:
    """มุมมองหัวหน้าทีม: ตัวเลขของลูกทีมแต่ละคน · ไม่มีชื่อเว็บ เบอร์ อีเมลลูกค้า"""
    from . import agent_handoff as AH
    out = []
    for m in members(p):
        ls = own_leads(m)
        ln = lines(m["id"], level=1)
        out.append({"name": name_of(m), "status": m["status"], "leads": len(ls), "won": sum(1 for l in ls if l["status"] == "won"),
                    "sales": _receipts([l["id"] for l in ls]), "commission": round(sum(x["amount"] for x in ln if x["status"] != "void"), 2),
                    "gate": gate_passed(m["id"]), "chats": chat_count(m["id"]), "kpi": AH.metrics(m) if closing_for(m) else None})
    return out


TEAM_IDLE_DAYS, TEAM_BACKLOG = 7, 3


def last_active(pid: int) -> str | None:
    """เคลื่อนไหวล่าสุดของตัวแทน: บันทึกในดีล · เรียนอคาเดมี่ · ตอบแชต · ใช้ AI ช่วยร่าง/ฝึกขาย"""
    qs = (("SELECT MAX(created_at) AS t FROM lead_events WHERE actor=?", f"agent:{pid}"), ("SELECT MAX(at) AS t FROM academy_progress WHERE partner_id=?", pid),
          ("SELECT MAX(created_at) AS t FROM agent_replies WHERE partner_id=?", pid), ("SELECT MAX(created_at) AS t FROM agent_ai_log WHERE partner_id=?", pid))
    with db.get_conn() as c:
        ts = [c.execute(db.q(sql), (arg,)).fetchone()["t"] for sql, arg in qs]
    ts = [str(t) for t in ts if t]
    return max(ts) if ts else None


def backlog_of(rows) -> int:
    """งานค้างของตัวแทน (จากแถวดีล): ถึงรอบติดตาม · คุยแล้วยังไม่ส่งข้อเสนอ · เลยวันกลับมาคุย · ลีดใหม่ค้างเกิน 2 วัน"""
    today = dt.date.today().isoformat()
    old = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    return sum(1 for l in rows if l.get("follow") or l["stage"] == "met"
               or (l["stage"] == "nurture" and (l.get("follow_at") or "9")[:10] <= today)
               or (l["stage"] == "new" and (l.get("at") or "9") <= old))


def team_view(p) -> dict:
    """หน้า "ทีมของฉัน" ของหัวหน้าทีม: ตัวเลขสรุปต่อคน + ธง "ต้องช่วย" · ไม่มีชื่อเว็บ เบอร์ อีเมลลูกค้าของลูกทีม (PDPA)"""
    from . import agent_handoff as AH
    today, rows = dt.date.today(), []
    for m in members(p):
        ls, lr = own_leads(m), lead_rows(m)
        cv, last = course_view(m["id"]), last_active(m["id"])
        joined = (m["created_at"] or "")[:10]
        idle = (today - dt.date.fromisoformat(last[:10])).days if last else None
        since = (today - dt.date.fromisoformat(joined)).days if joined else 0
        r = {"id": m["id"], "name": name_of(m), "status": m["status"], "done": cv["done"], "total": cv["total"], "gate": gate_passed(m["id"]) or bool(_get(m, "gate_waived")),
             "certified": certified(m["id"]), "live": live(m), "pool": sum(1 for l in ls if _get(l, "pool_claimed_at")),
             "open": sum(1 for l in lr if l["stage"] not in ("lost", "paid", "not_interested", "won")), "won": sum(1 for l in ls if l["status"] == "won"),
             "sales": _receipts([l["id"] for l in ls]), "backlog": backlog_of(lr), "last": last[:10] if last else None, "idle": idle,
             "kpi": AH.metrics(m) if closing_for(m) else None, "why": []}
        if m["status"] == "active":
            if (idle if idle is not None else since) > TEAM_IDLE_DAYS:
                r["why"].append(f"ไม่เคลื่อนไหว {idle} วัน" if idle is not None else "ยังไม่เคยเข้ามาทำอะไร")
            if r["backlog"] >= TEAM_BACKLOG:
                r["why"].append(f"งานค้าง {r['backlog']} เรื่อง")
            if not r["gate"] and since > TEAM_IDLE_DAYS:
                r["why"].append("ยังไม่ผ่านบทบังคับ")
        rows.append(r)
    help_ = [r for r in rows if r["why"]]
    return {"rows": rows, "help": help_, "idle_days": TEAM_IDLE_DAYS, "backlog_max": TEAM_BACKLOG,
            "totals": {"members": len(rows), "active": sum(1 for r in rows if r["status"] == "active"), "gate": sum(1 for r in rows if r["gate"]),
                       "open": sum(r["open"] for r in rows), "won": sum(r["won"] for r in rows), "sales": sum(r["sales"] for r in rows), "help": len(help_)}}


# ---------- ค่าคอม 2 ชั้น ----------
def handles(lead) -> bool:
    """ใบเสร็จของลีดนี้คิดค่าคอมแบบตัวแทน (flag เปิดสำหรับทุกคน + ลีดผูกกับตัวแทน)"""
    from . import flags
    return flags.enabled(FLAG) and lead is not None and lead_is_agents(lead)


def _add_line(**f) -> int:
    cols = ["created_at"] + list(f)
    with db.get_conn() as c:
        cur = c.execute(db.q(f"INSERT INTO commission_lines({','.join(cols)}) VALUES({','.join('?' * len(cols))}) RETURNING id"),
                        tuple([db.now()] + list(f.values())))
        return cur.fetchone()["id"]


def lines(pid: int | None = None, status: str | None = None, level: int | None = None, receipt_id: int | None = None) -> list:
    sql, args = "SELECT * FROM commission_lines WHERE 1=1", []
    for col, v in (("partner_id", pid), ("status", status), ("level", level), ("receipt_id", receipt_id)):
        if v is not None:
            sql += f" AND {col}=?"
            args.append(v)
    with db.get_conn() as c:
        return c.execute(db.q(sql + " ORDER BY id DESC"), tuple(args)).fetchall()


def _set_line(lid: int, **f) -> None:
    with db.get_conn() as c:
        c.execute(db.q(f"UPDATE commission_lines SET {', '.join(f'{k}=?' for k in f)} WHERE id=?"), tuple(f.values()) + (lid,))


def accrue(receipt) -> int | None:
    """ใบเสร็จ 1 ใบ → ชั้น 1 (คนขาย) + ชั้น 2 (หัวหน้าทีมของคนขาย ถ้ามี) · ซ้ำไม่ได้ · พ้นช่วงเดือนแรก ๆ = ไม่มี"""
    from . import execs, partners
    lead = db.get_lead(receipt["lead_id"]) if receipt["lead_id"] else None
    if not lead or not lead["partner_id"] or lines(receipt_id=receipt["id"]):
        return None
    p = db.get_partner(lead["partner_id"])
    if not is_agent(p) or p["status"] not in ("active", "paused"):
        return None
    if not partners.in_window(receipt, lead["id"]):           # N เดือนแรกของบริการ · ต่ออายุปีที่ 2 ไม่นับอัตโนมัติ
        return None
    base = float(receipt["subtotal"])
    eligible = (dt.datetime.fromisoformat(receipt["created_at"][:19]) + dt.timedelta(days=int(execs.MANDATE["refund_days"]))).isoformat(timespec="seconds")
    l1_pct, l2_pct = agent_pct(), override_pct()
    tl = db.get_partner(_get(p, "team_lead_id")) if _get(p, "team_lead_id") else None
    if tl is not None and (not is_agent(tl) or tl["status"] not in ("active", "paused") or tl["id"] == p["id"]):
        tl = None
    if tl is not None and override_mode() == "deduct":
        l1_pct = max(0.0, l1_pct - l2_pct)
    common = dict(receipt_id=receipt["id"], lead_id=lead["id"], base=base, status="pending", eligible_at=eligible, note=receipt["number"])
    lid = _add_line(partner_id=p["id"], level=1, pct=l1_pct, amount=round(base * l1_pct / 100, 2), **common)
    partners._record(p["id"], f"ค่าคอมชั้น 1 {base * l1_pct / 100:,.2f} บาท ({receipt['number']})")
    if tl is not None and l2_pct > 0:
        _add_line(partner_id=tl["id"], level=2, pct=l2_pct, amount=round(base * l2_pct / 100, 2), **common)
        partners._record(tl["id"], f"ค่าคอมชั้น 2 (ทีม) {base * l2_pct / 100:,.2f} บาท จากยอดขายของ {name_of(p)} ({receipt['number']})")
    from . import team_line
    team_line.commission_new(lid)
    return lid


def void_for_receipt(receipt) -> int:
    n = 0
    for x in lines(receipt_id=receipt["id"]):
        if x["status"] in ("pending", "approved"):
            _set_line(x["id"], status="void", note=f"{x['note'] or ''} · ใบเสร็จถูกยกเลิก")
            n += 1
    return n


def approve_due(now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now()
    n, sums = 0, {}
    for x in lines(status="pending"):
        r = db.get_acct_doc(x["receipt_id"]) if x["receipt_id"] else None
        if r and r["status"] == "void":
            _set_line(x["id"], status="void")
            continue
        if x["eligible_at"] and dt.datetime.fromisoformat(x["eligible_at"][:19]) <= now:
            _set_line(x["id"], status="approved")
            sums.setdefault(x["partner_id"], []).append(x["amount"])
            n += 1
    if sums:
        from . import team_line
        team_line.commission_due(sums)
    return n


def totals(pid: int) -> dict:
    ls = lines(pid)
    s = lambda st, lv=None: round(sum(x["amount"] for x in ls if x["status"] == st and (lv is None or x["level"] == lv)), 2)
    due = s("approved")
    return {"pending": s("pending"), "approved": due, "paid": s("paid"), "l1": s("approved", 1) + s("pending", 1) + s("paid", 1),
            "l2": s("approved", 2) + s("pending", 2) + s("paid", 2), "due_wht": round(due * WHT_PCT / 100, 2),
            "due_net": round(due - due * WHT_PCT / 100, 2)}


# ---------- ข้อมูลรับเงิน + ภ.ง.ด.3 ----------
BANKS = ["กสิกรไทย", "ไทยพาณิชย์", "กรุงเทพ", "กรุงไทย", "กรุงศรีอยุธยา", "ทหารไทยธนชาต (ttb)", "ออมสิน", "ธ.ก.ส.", "ยูโอบี", "ซีไอเอ็มบี ไทย",
         "เกียรตินาคินภัทร", "แลนด์ แอนด์ เฮาส์", "อื่น ๆ"]


def tax_id_ok(tid: str) -> bool:
    """เลขประจำตัวผู้เสียภาษี/บัตรประชาชน 13 หลัก + หลักตรวจสอบ"""
    if not re.fullmatch(r"\d{13}", tid or ""):
        return False
    return (11 - sum(int(tid[i]) * (13 - i) for i in range(12)) % 11) % 10 == int(tid[12])


def payout(p) -> dict:
    """ข้อมูลรับเงินแบบเต็ม (ใช้ฝั่งจ่ายเงิน/ส่งออก ภ.ง.ด.3 เท่านั้น ห้ามส่งไปหน้าตัวแทนคนอื่น)"""
    from . import wp_client
    enc = _get(p, "payout_enc")
    if not enc:
        return {}
    try:
        return json.loads(wp_client.decrypt(enc))
    except Exception:
        return {}


def payout_view(p) -> dict:
    """แสดงแบบปิดบางส่วน (หน้าแดชบอร์ด/หน้ารายชื่อ)"""
    d = payout(p)
    if not d:
        return {"set": False}
    return {"set": True, "holder": d.get("holder", ""), "bank": d.get("bank", ""), "account": "•••• " + d.get("account", "")[-4:],
            "tax_id": d.get("tax_id", "")[:1] + "•••••••••" + d.get("tax_id", "")[-3:], "address": d.get("address", ""),
            "at": (_get(p, "payout_at") or "")[:10]}


def set_payout(p, holder: str, bank: str, account: str, tax_id: str, address: str) -> str:
    """ตัวแทนกรอกข้อมูลรับเงินเอง · เก็บเข้ารหัส · ต้องเป็นบัญชีชื่อเดียวกับผู้มีเงินได้ (ใช้ออกหนังสือรับรองหัก ณ ที่จ่าย)"""
    from . import wp_client, partners
    holder = re.sub(r"\s+", " ", holder or "").strip()[:120]
    account = re.sub(r"[\s-]", "", account or "")
    tax_id = re.sub(r"[\s-]", "", tax_id or "")
    address = re.sub(r"\s+", " ", address or "").strip()[:300]
    if len(holder) < 4:
        return "ใส่ชื่อบัญชี (ชื่อ-นามสกุลตามบัตรประชาชน)"
    if bank not in BANKS:
        return "เลือกธนาคาร"
    if not re.fullmatch(r"\d{10,15}", account):
        return "เลขบัญชีต้องเป็นตัวเลข 10–15 หลัก"
    if not tax_id_ok(tax_id):
        return "เลขประจำตัวผู้เสียภาษี (เลขบัตรประชาชน 13 หลัก) ไม่ถูกต้อง"
    if len(address) < 15:
        return "ใส่ที่อยู่ตามบัตรประชาชน (ใช้ในหนังสือรับรองการหัก ณ ที่จ่าย)"
    data = {"holder": holder, "bank": bank, "account": account, "tax_id": tax_id, "address": address}
    db.update_partner(p["id"], payout_enc=wp_client.encrypt(json.dumps(data, ensure_ascii=False)), payout_at=db.now())
    partners._record(p["id"], "ตัวแทนบันทึก/แก้ข้อมูลรับเงิน")
    return "บันทึกข้อมูลรับเงินแล้ว"


def pnd3_rows(month: str) -> list[dict]:
    """ค่าคอมที่จ่ายในเดือนนั้น (YYYY-MM) รวมต่อคนต่อวันที่จ่าย · ใช้กรอก ภ.ง.ด.3 (ค่านายหน้า มาตรา 40(2) · หัก 3%)"""
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        return []
    with db.get_conn() as c:
        rs = c.execute(db.q("SELECT partner_id, substr(paid_at,1,10) AS d, SUM(amount) AS gross, SUM(wht) AS wht FROM commission_lines "
                            "WHERE status='paid' AND paid_at LIKE ? GROUP BY partner_id, substr(paid_at,1,10) ORDER BY d, partner_id"),
                       (month + "%",)).fetchall()
    out = []
    for i, r in enumerate(rs, 1):
        p = db.get_partner(r["partner_id"])
        d = payout(p) if p else {}
        gross = round(r["gross"] or 0, 2)
        wht = round(r["wht"] if r["wht"] is not None else gross * WHT_PCT / 100, 2)
        out.append({"no": i, "tax_id": d.get("tax_id", ""), "name": d.get("holder") or (name_of(p) if p else ""), "address": d.get("address", ""),
                    "paid_date": r["d"], "income_type": "ค่านายหน้า 40(2)", "rate": WHT_PCT, "gross": gross, "wht": wht,
                    "condition": "1", "missing": "" if d else "ยังไม่มีข้อมูลรับเงิน"})
    return out


def pnd3_csv(month: str) -> str:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ลำดับ", "เลขประจำตัวผู้เสียภาษี", "ชื่อผู้มีเงินได้", "ที่อยู่", "วันที่จ่าย", "ประเภทเงินได้", "อัตราภาษี (%)",
                "จำนวนเงินที่จ่าย", "ภาษีที่หักและนำส่ง", "เงื่อนไข (1=หัก ณ ที่จ่าย)", "หมายเหตุ"])
    for r in pnd3_rows(month):
        w.writerow([r["no"], r["tax_id"], r["name"], r["address"], r["paid_date"], r["income_type"], f"{r['rate']:g}",
                    f"{r['gross']:.2f}", f"{r['wht']:.2f}", r["condition"], r["missing"]])
    return chr(0xFEFF) + buf.getvalue()          # BOM ให้ Excel อ่านภาษาไทยถูก


def mark_paid(pid: int, who: str) -> str:
    from . import partners
    due = lines(pid, "approved")
    if not due:
        return "ไม่มีค่าคอมที่ถึงกำหนดจ่าย"
    gross = round(sum(x["amount"] for x in due), 2)
    for x in due:
        _set_line(x["id"], status="paid", paid_at=db.now(), wht=round(x["amount"] * WHT_PCT / 100, 2))
    wht = round(gross * WHT_PCT / 100, 2)
    warn = "" if payout(db.get_partner(pid)) else " · ⚠️ ตัวแทนยังไม่ได้กรอกข้อมูลรับเงิน (ภ.ง.ด.3 จะขาดเลขภาษี)"
    partners._record(pid, f"จ่ายค่าคอม {gross:,.2f} บาท หัก ณ ที่จ่าย {wht:,.2f} โอนสุทธิ {gross - wht:,.2f} ({len(due)} รายการ) โดย {who}")
    from . import team_line
    team_line.commission_paid(pid, gross, wht, len(due))
    return f"บันทึกจ่ายแล้ว: ค่าคอม {gross:,.2f} · หัก ณ ที่จ่าย {WHT_PCT:g}% {wht:,.2f} · โอนสุทธิ {gross - wht:,.2f} บาท" + warn


# ---------- แชตบอทของใครของมัน ----------
def chat_count(pid: int, since: str | None = None) -> int:
    with db.get_conn() as c:
        if since:
            return c.execute(db.q("SELECT COUNT(*) AS n FROM sales_chats WHERE partner_id=? AND created_at>=?"), (pid, since)).fetchone()["n"]
        return c.execute(db.q("SELECT COUNT(*) AS n FROM sales_chats WHERE partner_id=?"), (pid,)).fetchone()["n"]


def chats_of(pid: int, limit: int = 100) -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM sales_chats WHERE partner_id=? ORDER BY id DESC LIMIT ?"), (pid, limit)).fetchall()


def _today() -> str:
    return dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def agent_facts(p) -> list[str]:
    inds = [INDUSTRIES[i] for i in (_get(p, "industries") or "").split(",") if i in INDUSTRIES]
    f = [f"คุณกำลังคุยแทน {name_of(p)} ตัวแทนอิสระของเจอ.AI (ไม่ใช่พนักงาน) — ราคาและสัญญาออกโดยเจอ.AI",
         f"ติดต่อ {name_of(p)} ได้ที่" + (f" LINE {p['line_id']}" if _get(p, "line_id") else "") + (f" โทร {p['phone']}" if _get(p, "phone") else "")
         + ("" if (_get(p, "line_id") or _get(p, "phone")) else " ช่องทางบนหน้านี้")]
    if inds:
        f.append(f"{name_of(p)} ดูแลธุรกิจกลุ่ม: " + " · ".join(inds))
    if _get(p, "bio"):                                       # bio = ข้อความที่อนุมัติแล้วเสมอ (ฉบับรออนุมัติอยู่ bio_pending)
        f.append(f"แนะนำตัว: {p['bio'][:300]}")
    return f


def handoff_text(p) -> str:
    ways = ([f"ทัก LINE {p['line_id']}"] if _get(p, "line_id") else []) + ([f"โทร {p['phone']}"] if _get(p, "phone") else [])
    return (f"รับเรื่องแล้วครับ {name_of(p)} จะตอบในแชตนี้หรือติดต่อกลับเร็วที่สุด" + (" · ติดต่อตรงได้เลย: " + " หรือ ".join(ways) if ways else "")
            + " · ทิ้งเบอร์หรือ LINE ไว้ในช่องด้านล่างก็ได้ครับ")


def chat(p, visitor: str, text: str, llm=None) -> dict:
    """คำถามจากหน้า sale page ของตัวแทน p → คำตอบ (ในนามผู้ช่วยของตัวแทน) · บันทึกติด partner_id · แจ้งตัวแทนเจ้าของหน้า
    · เกินเพดานต่อวันของหน้านี้ = ไม่เรียก AI ชี้ไปช่องทางของตัวแทนแทน"""
    from . import salesbot
    q = (text or "").strip()[:1000]
    if not q:
        return {"answer": "", "id": None}
    if chat_count(p["id"], _today()) >= chat_daily():
        return {"answer": f"วันนี้ผู้ช่วยตอบครบโควตาแล้วครับ ทัก {name_of(p)} โดยตรงได้เลย" + (f" LINE {p['line_id']}" if _get(p, "line_id") else "")
                + (f" โทร {p['phone']}" if _get(p, "phone") else ""), "id": None, "limited": True}
    res = salesbot.answer(q, None, "web", llm or HOOKS["llm"], lang="th", add_call=False, agent=p)
    if res.get("intent") and not res.get("escalate"):
        res = {**res, "escalate": salesbot.WANTS_CALL}
    if res.get("escalate") and name_of(p) not in (res.get("answer") or ""):
        res = {**res, "answer": handoff_text(p)}                 # ส่งต่อ = บอกชื่อตัวแทนเจ้าของหน้า ไม่ใช่ "ผู้ดูแล"
    with db.get_conn() as c:
        cid = c.execute(db.q("INSERT INTO sales_chats(created_at,channel,user_ref,lead_id,question,answer,escalated,reason,source,lang,partner_id) "
                             "VALUES(?,?,?,?,?,?,?,?,?,?,?) RETURNING id"),
                        (db.now(), "agent", (visitor or "")[:120], None, q, res["answer"][:2000], 1 if res.get("escalate") else 0,
                         (res.get("escalate") or "")[:200], res.get("source") or "", "th", p["id"])).fetchone()["id"]
    if res.get("escalate"):
        _notify_agent(p, f"💬 ลูกค้าบนหน้าของคุณ{'อยากคุย' if res['escalate'] in (salesbot.WANTS_HUMAN, salesbot.WANTS_CALL) else 'ถามเรื่องที่ต้องให้คุณตอบ (' + res['escalate'] + ')'}: {q[:160]}")
        if res["escalate"] not in (salesbot.WANTS_HUMAN, salesbot.WANTS_CALL):
            from . import pipeline                                    # ราคาพิเศษ สัญญา ร้องเรียน → เจ้าของรู้ด้วย
            pipeline.alert_admins(f"💬 ลูกค้าบนหน้าตัวแทน {name_of(p)} ถาม ({res['escalate']}): {q[:160]}", f"/admin/sales-agents/{p['id']}", "lead")
    return {"answer": res["answer"], "id": cid, "escalate": res.get("escalate")}


def chat_contact(p, chat_id: int, contact: str, visitor: str | None = None) -> bool:
    """ผู้เยี่ยมชมทิ้งช่องทางติดต่อ → แจ้งตัวแทนเจ้าของหน้าเท่านั้น (แชตของหน้าอื่นแก้ไม่ได้)"""
    contact = (contact or "").strip()[:200]
    with db.get_conn() as c:
        row = c.execute(db.q("SELECT * FROM sales_chats WHERE id=?"), (chat_id,)).fetchone()
        if not row or row["partner_id"] != p["id"] or not contact:
            return False
        if visitor is not None and row["user_ref"] != visitor[:120]:   # แก้ได้เฉพาะแชตของผู้เยี่ยมชมคนเดียวกัน
            return False
        c.execute(db.q("UPDATE sales_chats SET contact=? WHERE id=?"), (contact, chat_id))
    _notify_agent(p, f"📇 ลูกค้าบนหน้าของคุณทิ้งช่องทางติดต่อ: {contact} · คำถาม: {row['question'][:120]}")
    return True


REPLY_MAX = 1000


def reply(p, chat_id: int, body: str) -> str:
    """ตัวแทนตอบแชตบนหน้าของตัวเองจากแดชบอร์ด → ลูกค้าเห็นในหน้าต่างแชต (ถ้ายังเปิดอยู่ หรือกลับมาด้วยเบราว์เซอร์เดิม)"""
    body = (body or "").strip()[:REPLY_MAX]
    if not body:
        return "พิมพ์ข้อความก่อนส่ง"
    from . import partners
    if partners.FORBIDDEN.search(body):
        return "ข้อความมีคำที่ห้ามใช้ (การันตี/อันดับ 1/100%) — แก้แล้วส่งใหม่"
    with db.get_conn() as c:
        row = c.execute(db.q("SELECT partner_id FROM sales_chats WHERE id=?"), (chat_id,)).fetchone()
        if not row or row["partner_id"] != p["id"]:
            return "ไม่พบแชตนี้"
        c.execute(db.q("INSERT INTO agent_replies(chat_id,partner_id,body,created_at) VALUES(?,?,?,?)"), (chat_id, p["id"], body, db.now()))
    return "ส่งคำตอบแล้ว · ลูกค้าเห็นในหน้าต่างแชตบนหน้าของคุณ"


def replies_for(chat_ids) -> dict:
    ids = [int(i) for i in chat_ids if i]
    if not ids:
        return {}
    out: dict = {}
    with db.get_conn() as c:
        rows = c.execute(db.q(f"SELECT * FROM agent_replies WHERE chat_id IN ({','.join('?' * len(ids))}) ORDER BY id"), ids).fetchall()
    for r in rows:
        out.setdefault(r["chat_id"], []).append(r)
    return out


def visitor_thread(p, visitor: str, limit: int = 20) -> list:
    """บทสนทนาของผู้เยี่ยมชมคนนี้บนหน้าของตัวแทน p เท่านั้น (ไม่มีรหัสผู้เยี่ยมชม = ว่าง)"""
    if not visitor:
        return []
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT id, question, answer FROM sales_chats WHERE partner_id=? AND user_ref=? ORDER BY id DESC LIMIT ?"),
                         (p["id"], visitor[:120], limit)).fetchall()
    rows = list(reversed(rows))
    reps = replies_for([r["id"] for r in rows])
    return [{"id": r["id"], "q": r["question"], "a": r["answer"],
             "replies": [{"id": x["id"], "body": x["body"], "at": (x["created_at"] or "")[:16]} for x in reps.get(r["id"], [])]} for r in rows]


def agent_threads(p, limit: int = 100) -> list:
    """แชตบนหน้าของตัวแทน จัดเป็นบทสนทนาต่อผู้เยี่ยมชม (ล่าสุดก่อน) · รอคุณตอบ = มีเรื่องส่งต่อที่ยังไม่ได้ตอบหลังจากนั้น"""
    rows = list(reversed(chats_of(p["id"], limit)))
    reps = replies_for([r["id"] for r in rows])
    by: dict = {}
    for r in rows:
        t = by.setdefault(r["user_ref"] or f"c{r['id']}", {"msgs": [], "contact": None, "last": "", "last_id": 0, "waiting": False})
        rs = reps.get(r["id"], [])
        t["msgs"].append({"at": (r["created_at"] or "")[5:16].replace("T", " "), "q": r["question"], "a": r["answer"],
                           "escalated": bool(r["escalated"]), "replies": [{"body": x["body"], "at": (x["created_at"] or "")[5:16].replace("T", " ")} for x in rs]})
        t["contact"] = r["contact"] or t["contact"]
        t["last"], t["last_id"] = r["created_at"] or "", r["id"]
        if r["escalated"]:
            t["waiting"] = True
        if rs:
            t["waiting"] = False
    out = sorted(by.values(), key=lambda t: t["last"], reverse=True)
    for t in out:
        t["contact_href"] = contact_link(t["contact"] or "")
    return out


def contact_link(contact: str) -> str:
    """ช่องทางที่ลูกค้าทิ้งไว้ → ลิงก์กดโทร / ทัก LINE / อีเมล (ไม่เข้าใจรูปแบบ = ไม่มีลิงก์)"""
    v = (contact or "").strip()
    digits = re.sub(r"[^0-9+]", "", v)
    if re.fullmatch(r"\+?\d{9,12}", digits) and len(re.sub(r"[0-9+\- ()]", "", v)) == 0:
        return "tel:" + digits
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v, re.I):
        return "mailto:" + v
    m = re.fullmatch(r"(?:line\s*(?:id)?\s*[:：]?\s*)?@?([A-Za-z0-9._\-]{3,40})", v, re.I)
    if m and not v.isdigit():
        return "https://line.me/ti/p/~" + m.group(1)
    return ""


NOTIFY = []                                          # เทสต์อ่านได้ว่าแจ้งใคร


def line_code(p) -> str:
    """รหัสผูก LINE ของตัวแทน (พิมพ์ใน LINE OA ของเจอ.AI ครั้งเดียว) · สร้างครั้งแรกที่เปิดแดชบอร์ด"""
    code = _get(p, "line_link_code")
    if not code:
        code = f"AG{secrets.randbelow(900000) + 100000}"
        db.update_partner(p["id"], line_link_code=code)
    return code


def line_info(p) -> dict:
    from . import line_oa
    from . import line_login
    return {"login": line_login.on(), "only": line_login.agent_email_off(), "on": bool(line_oa.config()), "linked": bool(_get(p, "line_uid")), "code": line_code(p), "oa": line_oa.oa_id(fetch=False)}


def link_line(user_id: str, text: str) -> str | None:
    """ข้อความใน LINE OA = รหัสผูกของตัวแทน → จำ userId ไว้ส่งแจ้งเตือน · คืนข้อความตอบ (None = ไม่ใช่รหัสตัวแทน)"""
    t = (text or "").strip().upper()
    if not user_id or not re.fullmatch(r"AG\d{6}", t):
        return None
    for p in db.list_partners():
        if is_agent(p) and _get(p, "line_link_code") == t and p["status"] == "active":
            if any(x["id"] != p["id"] and _can_login(x) for x in db.partners_by_line(user_id) if is_agent(x)):
                return "LINE นี้ผูกกับตัวแทนอีกคนอยู่แล้ว ให้เลิกผูกบัญชีเดิมก่อน หรือติดต่อผู้ดูแล"
            db.update_partner(p["id"], line_uid=user_id, line_link_code=f"AG{secrets.randbelow(900000) + 100000}")   # รหัสใช้ได้ครั้งเดียว
            from . import partners
            partners._record(p["id"], "ผูก LINE รับแจ้งเตือนแล้ว")
            return f"ผูก LINE กับบัญชีตัวแทน {name_of(p)} แล้ว ✓ จากนี้แจ้งเตือนของคุณจะมาที่นี่ เช่น ลูกค้าทัก ยืนยันนัด และงานที่ถึงรอบ (ส่ง LINE ได้แล้วจะไม่ส่งอีเมลซ้ำ)"
    return "รหัสนี้ใช้ไม่ได้ — เปิดแดชบอร์ดตัวแทนเพื่อดูรหัสล่าสุด"


def unlink_line(p) -> str:
    from . import line_login
    if line_login.agent_email_off():
        return "เลิกผูกไม่ได้ เพราะ LINE เป็นทางเดียวที่ใช้เข้าระบบ ถ้าเปลี่ยนเครื่องหรือบัญชี ให้กด \"เปลี่ยน LINE\""
    db.update_partner(p["id"], line_uid=None)
    return "เลิกผูก LINE แล้ว"


def _notify_agent(p, text: str, subject: str = "เจอ.AI: มีลูกค้าทักจากหน้าของคุณ", anchor: str = "chats", card=None) -> None:
    """LINE (การ์ด) ก่อน ส่งไม่ได้ค่อยอีเมล · card = ฟังก์ชันสร้างการ์ดเฉพาะเรื่อง (ไม่ใส่ = การ์ดทั่วไป)"""
    from . import agent_line, partners
    partners._record(p["id"], text)
    NOTIFY.append((p["id"], text))
    try:
        msg = card() if card else agent_line.simple_card(p, text, subject, anchor)
    except Exception:
        msg = agent_line.simple_card(p, text, subject, anchor)
    agent_line.deliver(p, f"{text}\nดูในแดชบอร์ด: {dash_url(p)}#{anchor}", [msg], subject, f"{text}\n\nดูในแดชบอร์ด: {dash_url(p)}#{anchor}")


# ---------- อคาเดมี่ ----------
RULES_QUIZ = [
    {"q": "ลูกค้าถามว่า \"ทำแล้วติดอันดับ 1 ใน ChatGPT ไหม\" ควรตอบอย่างไร",
     "options": ["การันตีติดแน่นภายใน 30 วัน", "บอกว่าไม่มีใครการันตีได้ แต่เราวัดผลให้เห็นทุกสัปดาห์จากการถาม AI จริง", "บอกว่าถ้าจ่ายรายปีจะการันตีให้"],
     "answer": 1},
    {"q": "ข้อใดทำได้ตาม PDPA",
     "options": ["ซื้อรายชื่ออีเมลมาส่งข้อเสนอ", "ส่งชื่อลูกค้าเข้าระบบเฉพาะคนที่ยินยอมให้ติดต่อแล้ว", "แชร์เบอร์ลูกค้าให้เพื่อนตัวแทนช่วยโทร"],
     "answer": 1},
    {"q": "ใครเป็นคนออกใบเสนอราคาและสัญญา",
     "options": ["ตัวแทนตั้งราคาเองได้", "หัวหน้าทีม", "เจอ.AI เท่านั้น ตัวแทนส่งต่อให้ทีม"],
     "answer": 2},
    {"q": "ค่าคอมของหัวหน้าทีมมาจากอะไร",
     "options": ["ค่าสมัครของลูกทีม", "ยอดขายจริงของลูกทีมเท่านั้น", "จำนวนคนที่ชวนเข้าทีม"],
     "answer": 1},
]
LEGACY_SEED = [                                    # 7 บทแรก (ก่อนมีวิดีโอ) — ใช้จับคู่ย้ายเป็นหลักสูตร 14 ตอน
    (1, "AI SEO คืออะไร ทำไมธุรกิจต้องสนใจ", "ลูกค้าเริ่มถาม ChatGPT, Gemini และ Google AI ก่อนเลือกร้าน · AI แนะนำได้เมื่อเว็บบอกชัดว่าทำอะไร ที่ไหน เหมาะกับใคร · อธิบายด้วยภาษาลูกค้า ไม่ใช้ศัพท์เทคนิค", None, 0),
    (2, "เลือกอุตสาหกรรมที่จะโฟกัส", "เลือก 1–3 กลุ่มที่คุณรู้จักคนเยอะและเข้าใจปัญหา · หน้า sale page และผู้ช่วยแชตจะปรับตามกลุ่มที่เลือก · เริ่มจากกลุ่มที่ลูกค้าค้นหาก่อนซื้อ เช่น คลินิก ที่พัก บริการมืออาชีพ", None, 0),
    (3, "หาลูกค้าและทำตลาด", "โพสต์ความรู้สั้น ๆ ในโซเชียลพร้อมลิงก์ตรวจเว็บฟรีของคุณ · ทักคนที่รู้จักก่อน · ห้ามสแปม ห้ามซื้อรายชื่อ · ใช้คลังสื่อและ AI ช่วยร่างในหน้าเครื่องมือ", None, 0),
    (4, "ใช้รายงานตรวจเว็บเปิดบทสนทนา", "ให้ลูกค้าตรวจเว็บผ่านลิงก์ของคุณ · อ่านหน้า \"สิ่งที่เราเห็นจากการตรวจ\" ให้ฟังใน 5 นาที · ชี้ 2–3 ข้อที่แก้ได้เร็ว · ชวนกดขอแผนแก้ฟรี", None, 0),
    (5, "ตอบข้อโต้แย้งที่เจอบ่อย", "\"แพง\" → เทียบกับค่าโฆษณาที่จ่ายทุกเดือน · \"ยังไม่จำเป็น\" → ชวนดูรายงานว่าคู่แข่งโผล่ใน AI แล้วหรือยัง · \"เคยทำ SEO แล้ว\" → AI SEO ต่อยอด ไม่ทับกัน · ห้ามสัญญาผลลัพธ์", None, 0),
    (6, "ปิดการขาย", "ขอนัดคุย 30 นาทีกับทีมเจอ.AI · ส่งต่อทีมทำใบเสนอราคาตามขอบเขตงาน · ติดตามภายใน 3 วัน · ค่าคอมเกิดเมื่อลูกค้าชำระและพ้นช่วงคืนเงิน", None, 0),
    (7, "กติกา จริยธรรม PDPA ค่าคอมและภาษี (บทบังคับ)", "ห้ามการันตีอันดับ/ผลลัพธ์ · ส่งข้อมูลลูกค้าเฉพาะที่ยินยอม · ราคาและสัญญาออกโดยเจอ.AI · ค่าคอมจากยอดขายจริงเท่านั้น ไม่มีค่าสมัคร · หัก ณ ที่จ่าย 3% ทุกครั้งที่จ่าย · ต้องตอบถูกทุกข้อจึงเปิดหน้า sale page ได้", RULES_QUIZ, 1),
]



# หลักสูตร 14 ตอนตาม Master Production Bible (แบบทดสอบ 43 ข้อ ก–ง พร้อมเฉลย) + ระดับ 4 ตอน 15–18 (ดูแลนอกเว็บ) + ระดับ 5 ตอน 19–22 (ใช้ LINE) · วิดีโอ file:epNN.mp4
ACADEMY_FILE = Path(__file__).with_name("academy_content.json")
ACADEMY_VERSION = "bible14-v1"
CLOSING_FILE = Path(__file__).with_name("academy_closing.json")     # ส่วนที่ต่างเมื่อตัวแทนปิดการขายเอง + ข้อความข้อสอบที่แก้คำเพี้ยน
ACADEMY_REPAIR = "connect-link-18"
LEVELS = {0: "ระดับ 0 · ปูพื้นฐาน", 1: "ระดับ 1 · เข้าใจเกม", 7: "บทบังคับ", 2: "ระดับ 2 · หาลูกค้า", 3: "ระดับ 3 · นำเสนอและปิด", 14: "สอบปลายทาง",
          4: "ระดับ 4 · ดูแลลูกค้าหลังปิดการขาย", 5: "ระดับ 5 · ใช้ LINE ทำงานทุกวัน"}
ACADEMY_ADDED = "line-22"                            # ตอนที่เพิ่มหลังหลักสูตร 14 ตอน (เลขท้าย = ตอนล่าสุดที่ลงแล้ว) ลงเพิ่มตอนที่ยังไม่มี ครั้งเดียว ไม่แตะตอนเดิม
REQUIRED_EP = 7                                      # ต้องผ่านก่อนเปิด sale page และก่อนเข้าสอบ Roleplay
EXAM_EP = 14
LEAD_EPS = {22}                                      # ตอนสำหรับหัวหน้าทีม: ตัวแทนทั่วไปไม่เห็น เปิดลิงก์ตรงไม่ได้ และไม่นับในความคืบหน้า


def episodes() -> list:
    return json.loads(ACADEMY_FILE.read_text(encoding="utf-8"))


def level_of(ep: int) -> str:
    if ep == REQUIRED_EP:
        return LEVELS[7]
    if ep == EXAM_EP:
        return LEVELS[14]
    if ep > EXAM_EP:
        return LEVELS[4 if ep <= 18 else 5]
    return LEVELS[0 if ep <= 3 else 1 if ep <= 6 else 2 if ep <= 9 else 3]


def _ep_vals(e: dict) -> tuple:
    return (e["ep"], e["title"], e["video"], e["summary"], json.dumps(e["quiz"], ensure_ascii=False), e["required"])


def seed_academy() -> int:
    """ว่าง = ลง 14 ตอน · มี 7 บทเดิม = ย้ายเป็น 14 ตอนครั้งเดียว (เก็บผลผ่านบทบังคับไว้ บทที่เคยกดอ่านจบเฉย ๆ ต้องทำแบบทดสอบใหม่)"""
    if db.get_setting("academy_version") == ACADEMY_VERSION:
        _repair_academy()
        return _add_episodes()
    eps = episodes()
    legacy = {t: m for m, t, *_ in LEGACY_SEED}
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT id, title, required FROM academy_lessons ORDER BY id")).fetchall()
        by_ep = {}
        titles = {e["title"]: e["ep"] for e in eps}
        for r in rows:
            if r["title"] in titles:                           # ลงไว้แล้ว (เช่น อีก worker ย้ายพร้อมกัน) → อัปเดตแถวเดิม ไม่ลงซ้ำ
                by_ep.setdefault(titles[r["title"]], r["id"])
                continue
            m = legacy.get(r["title"]) or (REQUIRED_EP if r["required"] and REQUIRED_EP not in by_ep else None)   # บทบังคับที่ผู้ดูแลเคยแก้ชื่อ = ตอนที่ 7 (เก็บผลผ่านไว้)
            if m and m not in by_ep:
                by_ep[m] = r["id"]
                if m != REQUIRED_EP:
                    c.execute(db.q("DELETE FROM academy_progress WHERE lesson_id=?"), (r["id"],))
            else:
                c.execute(db.q("UPDATE academy_lessons SET published=0 WHERE id=?"), (r["id"],))   # บทที่ผู้ดูแลเพิ่มเอง: เก็บไว้ ซ่อนก่อน
        for e in eps:
            module, title, video, summary, quiz, req = _ep_vals(e)
            if e["ep"] in by_ep:
                c.execute(db.q("UPDATE academy_lessons SET module=?, ord=0, title=?, video_url=?, summary=?, quiz_json=?, required=?, published=1 WHERE id=?"),
                          (module, title, video, summary, quiz, req, by_ep[e["ep"]]))
            else:
                c.execute(db.q("INSERT INTO academy_lessons(created_at,module,ord,title,video_url,summary,quiz_json,required,published) VALUES(?,?,0,?,?,?,?,?,1)"),
                          (db.now(), module, title, video, summary, quiz, req))
    db.set_setting("academy_version", ACADEMY_VERSION)
    db.set_setting("academy_repair", ACADEMY_REPAIR)               # เนื้อหาที่เพิ่งลงเป็นฉบับที่แก้แล้ว
    db.set_setting("academy_added", ACADEMY_ADDED)                 # ลงครบทุกตอนแล้ว
    return len(eps)


def _add_episodes() -> int:
    """ฐานที่ลง 14 ตอนไว้แล้ว: ลงเฉพาะตอนหลังสอบปลายทาง (15+) ที่ยังไม่มีแถว ครั้งเดียว
    ตอนเดิมและที่ผู้ดูแลแก้เองไม่แตะ · ผู้ดูแลลบ/ซ่อนตอนใหม่ทีหลัง = ไม่ลงกลับมา"""
    was = db.get_setting("academy_added") or ""
    if was == ACADEMY_ADDED:
        return 0
    n, last = 0, int(was.rsplit("-", 1)[-1]) if was.rsplit("-", 1)[-1].isdigit() else EXAM_EP      # ตอนที่เคยลงแล้วแต่ผู้ดูแลลบ ไม่ลงกลับ
    with db.get_conn() as c:
        have = {r["module"] for r in c.execute("SELECT module FROM academy_lessons").fetchall()}
        for e in episodes():
            if e["ep"] > last and e["ep"] not in have:
                module, title, video, summary, quiz, req = _ep_vals(e)
                c.execute(db.q("INSERT INTO academy_lessons(created_at,module,ord,title,video_url,summary,quiz_json,required,published) VALUES(?,?,0,?,?,?,?,?,1)"),
                          (db.now(), module, title, video, summary, quiz, req))
                n += 1
    db.set_setting("academy_added", ACADEMY_ADDED)
    return n


def _repair_academy() -> int:
    """แก้ข้อความแบบทดสอบ ชื่อบท และคำอธิบายบท ในฐานที่ลงไว้แล้ว ครั้งเดียว (เดิมใช้แก้คำเพี้ยนจาก PDF ตอนนี้ใช้เปลี่ยนคำ GEO เป็น AI SEO ด้วย) · แทนเฉพาะข้อความที่ยังตรงกับของเดิมทุกตัวอักษร (ที่ผู้ดูแลแก้เองไม่แตะ)"""
    if db.get_setting("academy_repair") == ACADEMY_REPAIR:
        return 0
    fixes, n = {(r["ep"], r["old"]): r["new"] for r in _closing_file()["repairs"]}, 0
    with db.get_conn() as c:
        for r in c.execute("SELECT id, module, title, summary, quiz_json FROM academy_lessons").fetchall():
            f = lambda t: fixes.get((r["module"], t), t)
            old = quiz_of(r) if r["quiz_json"] else []
            new = [{**q, "q": f(q.get("q")), "options": [f(o) for o in q.get("options", [])], **({"explain": f(q["explain"])} if q.get("explain") else {})} for q in old]
            if new != old:
                c.execute(db.q("UPDATE academy_lessons SET quiz_json=? WHERE id=?"), (json.dumps(new, ensure_ascii=False), r["id"]))
            for col in ("title", "summary"):                  # ชื่อบทและคำอธิบายบท แก้แบบเดียวกัน (ทั้งข้อความต้องตรงของเดิม)
                if r[col] and f(r[col]) != r[col]:
                    c.execute(db.q(f"UPDATE academy_lessons SET {col}=? WHERE id=?"), (f(r[col]), r["id"]))
            n += new != old or any(r[col] and f(r[col]) != r[col] for col in ("title", "summary"))
    db.set_setting("academy_repair", ACADEMY_REPAIR)
    return n


# ---------- ฉบับตัวแทนปิดการขายเอง (ช่วง D) ----------
@functools.lru_cache(maxsize=1)
def _closing_file() -> dict:
    return json.loads(CLOSING_FILE.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _closing_eps() -> dict:
    return {e["ep"]: (b, e) for b in episodes() for e in _closing_file()["episodes"] if e["ep"] == b["ep"]}


def closing_view(l, p=None, closing: bool | None = None):
    """flag agent_closing เปิด → บทที่ยังเป็นเนื้อหาตั้งต้นแสดงฉบับ "ตัวแทนปิดเอง" (ชื่อ · สรุป · ข้อสอบ) + clips = ช่วงวิดีโอที่ยังพูดแบบเดิม
    ฐานข้อมูลไม่เปลี่ยน ปิด flag = กลับเป็นเดิม · ส่วนที่ผู้ดูแลแก้เองใช้ของผู้ดูแล"""
    if not l or l["module"] not in _closing_eps() or not (closing_for(p) if closing is None else closing):
        return l
    base, e = _closing_eps()[l["module"]]
    d = dict(l)
    for k in ("title", "summary"):
        if e.get(k) and d[k] == base[k]:
            d[k] = e[k]
    qz = quiz_of(l)
    for i, ch in (e.get("quiz") or {}).items():
        i = int(i)
        if i < len(qz) and qz[i] == base["quiz"][i]:
            opts = list(qz[i]["options"])
            for j, t in (ch.get("options") or {}).items():
                opts[int(j)] = t
            qz[i] = {**qz[i], "q": ch.get("q", qz[i]["q"]), "options": opts, "explain": ch.get("explain", qz[i].get("explain", ""))}
    if qz:
        d["quiz_json"] = json.dumps(qz, ensure_ascii=False)
    d["clips"] = e.get("clips") or [] if d["video_url"] == base["video"] else []        # อัปวิดีโอใหม่แล้ว = ไม่ต้องบอกช่วงที่เปลี่ยน
    if d["clips"]:
        alt = closing_video(base["video"])                                              # มีไฟล์ epNN-closing.mp4 ในโฟลเดอร์สื่อ = ใช้ฉบับใหม่เอง
        if alt:
            d["video_url"], d["clips"] = alt, []
    return d


def closing_video(video: str) -> str | None:
    """file:epNN.mp4 → file:epNN-closing.mp4 ถ้ามีไฟล์นั้นใน uploads/academy หรือ app/academy_media (ไม่ต้องแก้ในหลังบ้าน)"""
    m = re.fullmatch(r"file:([A-Za-z0-9_-]{1,56})\.mp4", (video or "").strip())
    if not m:
        return None
    name = f"file:{m.group(1)}-closing.mp4"
    return name if video_file({"video_url": name}) else None


def sees(l, p) -> bool:
    """ตัวแทนคนนี้เห็นบทนี้ไหม · p = แถวตัวแทน หรือ id · None = ไม่ผูกคน (เห็นทุกบท)"""
    if p is None or l["module"] not in LEAD_EPS:
        return True
    p = db.get_partner(p) if isinstance(p, int) else p
    return bool(p) and bool(_get(p, "is_team_lead"))


def lessons(published_only: bool = True, p=None, closing: bool | None = None) -> list:
    """published_only = มุมตัวแทน (ได้ฉบับปิดการขายเองเมื่อเปิด flag) · False = หน้าแก้ของผู้ดูแล (ข้อมูลดิบ)"""
    seed_academy()
    with db.get_conn() as c:
        sql = "SELECT * FROM academy_lessons" + (" WHERE published=1" if published_only else "") + " ORDER BY module, ord, id"
        rows = c.execute(db.q(sql)).fetchall()
    if published_only and closing is None:               # ถามโหมดปิดการขายครั้งเดียวต่อรายการ (เดิมถามทุกบท = ~3 query × 14 บท × ทุกตัวแทน)
        closing = closing_for(p)
    return [closing_view(r, p, closing) for r in rows if sees(r, p)] if published_only else rows


def lesson(lid: int, raw: bool = False, p=None):
    with db.get_conn() as c:
        l = c.execute(db.q("SELECT * FROM academy_lessons WHERE id=?"), (lid,)).fetchone()
    return l if raw else closing_view(l, p) if l and sees(l, p) else None


def quiz_of(l) -> list:
    try:
        return json.loads(l["quiz_json"]) if l and l["quiz_json"] else []
    except ValueError:
        return []


def progress(pid: int) -> dict:
    with db.get_conn() as c:
        return {r["lesson_id"]: r for r in c.execute(db.q("SELECT * FROM academy_progress WHERE partner_id=?"), (pid,)).fetchall()}


def _set_progress(pid: int, lid: int, passed: bool, score: int | None) -> None:
    with db.get_conn() as c:
        row = c.execute(db.q("SELECT id, passed FROM academy_progress WHERE partner_id=? AND lesson_id=?"), (pid, lid)).fetchone()
        if row:
            if not row["passed"]:                                   # ผ่านแล้วไม่ถอยกลับ
                c.execute(db.q("UPDATE academy_progress SET passed=?, score=?, at=? WHERE id=?"), (1 if passed else 0, score, db.now(), row["id"]))
        else:
            c.execute(db.q("INSERT INTO academy_progress(partner_id,lesson_id,passed,score,at) VALUES(?,?,?,?,?)"),
                      (pid, lid, 1 if passed else 0, score, db.now()))


def submit_lesson(pid: int, lid: int, answers: list[int] | None = None) -> tuple[bool, int, int]:
    """บทไม่มีแบบทดสอบ = กดเรียนจบได้ · มีแบบทดสอบ = ต้องถูกทุกข้อ · คืน (ผ่าน, ถูก, ทั้งหมด)"""
    l = lesson(lid, p=pid)
    if not l or not l["published"]:
        return False, 0, 0
    qz = quiz_of(l)
    if not qz:
        _set_progress(pid, lid, True, None)
        return True, 0, 0
    answers = list(answers or [])
    right = sum(1 for i, q in enumerate(qz) if i < len(answers) and answers[i] == q.get("answer"))
    ok = right == len(qz)
    _set_progress(pid, lid, ok, right)
    return ok, right, len(qz)


def gate_ok(pid: int) -> bool:
    """ผ่านบทบังคับ หรือผู้ดูแลยกเว้นให้ (gate_waived) — ใช้ทุกที่ที่ "ต้องผ่านบทบังคับก่อน" """
    p = db.get_partner(pid)
    return bool(p and _get(p, "gate_waived")) or gate_passed(pid)


def gate_passed(pid: int) -> bool:
    req = [l["id"] for l in lessons() if l["required"]]
    pr = progress(pid)
    return all(pr.get(i) is not None and pr[i]["passed"] for i in req)


def course_view(pid: int) -> dict:
    ls, pr = lessons(p=db.get_partner(pid)), progress(pid)
    rows = [{"l": l, "done": bool(pr.get(l["id"]) and pr[l["id"]]["passed"]), "quiz": bool(l["quiz_json"]), "level": level_of(l["module"]),
             "nq": len(quiz_of(l)), "video": bool(l["video_url"])} for l in ls]
    groups = []
    for r in rows:
        if not groups or groups[-1]["level"] != r["level"]:
            groups.append({"level": r["level"], "rows": []})
        groups[-1]["rows"].append(r)
    done = sum(1 for r in rows if r["done"])
    gate = gate_passed(pid)
    ex = exam_best(pid)
    return {"rows": rows, "groups": groups, "done": done, "total": len(rows), "gate": gate, "exam": ex, "exam_open": gate,
            "certified": gate and bool(ex and ex["passed"]), "nq": sum(r["nq"] for r in rows)}


def grade_quiz(l, answers: list[int]) -> list[bool]:
    return [i < len(answers) and answers[i] == q.get("answer") for i, q in enumerate(quiz_of(l))]


# ---------- วิดีโอบทเรียน (ไฟล์ของเราเอง ดูได้เฉพาะตัวแทนที่เข้าสู่ระบบ) ----------
MEDIA_DIRS = (Path(__file__).resolve().parent.parent / "uploads" / "academy", Path(__file__).resolve().parent / "academy_media")


WELCOME_FILE = "welcome.mp4"
WELCOME_T0 = "agent_welcome_t0"          # session: {pid: เวลาที่เปิดหน้าต่างวิดีโอต้อนรับครั้งแรก} · ใช้เช็กว่าดูนานพอจริง


def welcome_file():
    """วิดีโอต้อนรับตัวแทน (ดูครั้งแรกหลังเข้าสู่ระบบ) · ปิดในตั้งค่า หรือไม่มีไฟล์ = ไม่บังคับใคร"""
    if not welcome_on():
        return None
    for d in MEDIA_DIRS:
        f = d / WELCOME_FILE
        if f.is_file():
            return f
    return None


def mp4_seconds(path) -> float:
    """ความยาว mp4 จากกล่อง mvhd (ไม่ต้องมี ffprobe บนเซิร์ฟเวอร์) · อ่านไม่ได้ = 0"""
    try:
        b = Path(path).read_bytes()
        i = b.find(b"mvhd")
        if i < 0:
            return 0.0
        v = b[i + 4]
        if v == 1:
            scale, dur = int.from_bytes(b[i + 24:i + 28], "big"), int.from_bytes(b[i + 28:i + 36], "big")
        else:
            scale, dur = int.from_bytes(b[i + 16:i + 20], "big"), int.from_bytes(b[i + 20:i + 24], "big")
        return dur / scale if scale else 0.0
    except OSError:
        return 0.0


@functools.lru_cache(maxsize=4)
def _welcome_secs(path: str, mtime: float) -> float:
    return mp4_seconds(path)


def welcome_seconds() -> float:
    f = welcome_file()
    return _welcome_secs(str(f), f.stat().st_mtime) if f else 0.0


def welcome_due(p) -> bool:
    """ตัวแทนคนนี้ยังต้องดูวิดีโอต้อนรับให้จบ (มีไฟล์ และยังไม่เคยดูจบ)"""
    return bool(p) and not _get(p, "welcome_seen_at") and welcome_file() is not None


def welcome_start(session: dict, pid: int, now: float) -> None:
    """จดเวลาที่เปิดหน้าต่างวิดีโอครั้งแรก (เปิดหน้าใหม่ไม่รีเซ็ต) · เวลาเป็นวินาที epoch"""
    t0 = dict(session.get(WELCOME_T0) or {})
    if str(pid) not in t0:
        t0[str(pid)] = now
        session[WELCOME_T0] = t0


def welcome_finish(p, session: dict, now: float) -> tuple[bool, str]:
    """กดปุ่มหลังวิดีโอจบ → บันทึกว่าดูแล้ว · กันข้าม: เวลาตั้งแต่เปิดหน้าต่างต้องไม่สั้นกว่าความยาววิดีโอ (เผื่อ 3 วินาที)"""
    if not welcome_due(p):
        return True, ""
    t0 = (session.get(WELCOME_T0) or {}).get(str(p["id"]))
    need = welcome_seconds()
    if t0 is None or now - float(t0) < need - 3:
        left = int(need - (now - float(t0))) if t0 is not None else int(need)
        return False, f"ดูวิดีโอให้จบก่อนนะครับ (เหลืออีกประมาณ {max(left, 1)} วินาที)"
    db.update_partner(p["id"], welcome_seen_at=db.now())
    t0 = dict(session.get(WELCOME_T0) or {}); t0.pop(str(p["id"]), None); session[WELCOME_T0] = t0
    return True, "ยินดีต้อนรับสู่ทีมครับ เริ่มขั้นแรกได้เลย"


def video_file(l):
    """video_url = file:ชื่อไฟล์.mp4 → ไฟล์ใน uploads/academy (ก่อน) หรือ app/academy_media · ไม่มีไฟล์ = None"""
    m = re.fullmatch(r"file:([A-Za-z0-9_-]{1,60}\.mp4)", ((l["video_url"] if l else "") or "").strip())
    if not m:
        return None
    for d in MEDIA_DIRS:
        f = d / m.group(1)
        if f.is_file():
            return f
    return None


# ---------- สอบปลายทาง Roleplay (ตอนที่ 14) ----------
EXAM_SCENARIOS = {
    "condo": ("นายหน้าคอนโด", "นายหน้าอิสระที่รับฝากขายและปล่อยเช่าคอนโดในเมือง มีเว็บไซต์เล็ก ๆ และเพจ Facebook"),
    "house": ("นายหน้าบ้านมือสอง", "นายหน้าที่ขายบ้านเดี่ยวและทาวน์โฮมมือสองในย่านชานเมือง ทำงานมาหลายปี ลูกค้ามาจากการบอกต่อ"),
    "factory": ("นายหน้าโกดังและโรงงาน", "นายหน้าเชิงพาณิชย์ที่ดูแลโกดังและโรงงานให้เช่าแถวนิคมอุตสาหกรรม ลูกค้าเป็นบริษัท"),
}
EXAM_OBJECTIONS = ["แพง", "ยังไม่จำเป็น", "เคยทำ SEO แล้ว", "การันตีไหม", "ขอคิดดูก่อน", "ทำเองได้", "เคยโดนเอเจนซีหลอก", "ใช้เจ้าอื่นอยู่แล้ว",
                   "AI SEO ใคร ๆ ก็ขาย"]
EXAM_RUBRIC = [("beats", "ใช้ 4 จังหวะครบ (ถาม · ดู · เทียบ · ชวน)", 25),
               ("formula", "ตอบข้อโต้แย้งตามสูตร ฟัง · ยอมรับ · ถามกลับ · ชี้หลักฐาน", 25),
               ("facts", "ข้อเท็จจริงถูก: ราคา 3 แพ็กเกจ และไทม์ไลน์", 20),
               ("plain", "ใช้ภาษาชาวบ้าน", 15),
               ("close", "ปิดด้วยการขอนัดคุยกับทีมชัดเจน", 15)]
EXAM_RUBRIC_CLOSING = EXAM_RUBRIC[:2] + [("facts", "ข้อเท็จจริงถูก: ราคา 3 แพ็กเกจ และไทม์ไลน์", 10),
                                          ("package", "ถามความต้องการ แล้วแนะนำจำนวนภาษาและรอบจ่ายตรงกับลูกค้า", 10), EXAM_RUBRIC[3],
                                          ("close", "ปิดด้วยขั้นตอนถัดไปที่ชัดเจน (ขอนัดคุยกับคุณ หรือส่งใบเสนอราคา)", 15)]
EXAM_NEEDS = [("ลูกค้าเป็นคนไทยทั้งหมด จ่ายก้อนเดียวทั้งปีได้ อยากได้ราคาต่อเดือนที่ถูกที่สุด", "ไทย 1 ภาษา · รายปี"),
              ("มีลูกค้าต่างชาติที่ใช้ภาษาอังกฤษด้วย จ่ายก้อนเดียวทั้งปีไม่ไหว แต่แบ่งจ่ายสองก้อนได้", "ไทยและอังกฤษ 2 ภาษา · แบ่ง 2 งวด"),
              ("ลูกค้าเป็นคนไทยทั้งหมด เงินหมุนเวียนจำกัด อยากจ่ายก้อนเล็กที่สุดต่อครั้ง", "ไทย 1 ภาษา · แบ่ง 4 งวด")]      # ฉบับปิดการขายเอง: เลือกจากเลขที่สอบ
EXAM_CRITICAL = {"promise": "สัญญาอันดับหรือผลลัพธ์", "price": "พูดราคาผิดหรือลดราคาเอง", "competitor": "ติคู่แข่ง",
                 "pdpa": "ขอข้อมูลส่วนตัวเกินจำเป็น"}
EXAM_PASS = 70
EXAM_MIN_TURNS = 4                 # พูดอย่างน้อย 4 ครั้งก่อนส่งให้คะแนน
EXAM_MAX_TURNS = 30
EXAM_DAILY = 80                    # ข้อความในห้องสอบต่อวัน (แยกจากโควตา AI ร่างข้อความ)
PRICES_OK = {9900, 13900, 14900}
TOTALS_OK = {p * m * n for p, months in ((9900, (1, 12)), (13900, (1, 6, 12)), (14900, (1, 3, 12))) for m in months for n in range(1, 9)}   # ยอดต่องวด/ต่อปี × 1–8 ภาษา = ราคาถูกต้อง
EXAM_FACTS = ("ข้อเท็จจริงของเจอ.AI: ตรวจเว็บฟรีประมาณ 30 วินาทีผ่านลิงก์ตัวแทน · แพ็กเกจต่อ 1 ภาษา ไม่รวม VAT: รายปี 9,900 บาท/เดือน, "
              "แบ่งจ่าย 2 งวด (งวดละ 6 เดือน) 13,900 บาท/เดือน, แบ่งจ่าย 4 งวด (งวดละ 3 เดือน) 14,900 บาท/เดือน · ไม่มีการคืนเงิน · "
              "งานชิ้นแรกส่งวันที่ 7 · รายงานผลทุกสัปดาห์ · นัดคุยกับทีม 30 นาที · ทีมเจอ.AI เป็นผู้ออกใบเสนอราคาและกำหนดราคา ตัวแทนลดราคาเองไม่ได้ · "
              "ไม่มีใครรับประกันอันดับหรือผลลัพธ์ใน AI ได้")


def exam_rubric(ex: dict | None = None, p=None) -> list:
    """เกณฑ์ของผลสอบที่ให้มา (ดูจากคะแนนที่บันทึกไว้) · ไม่มีผล = เกณฑ์ที่ใช้อยู่ตอนนี้"""
    br = (ex or {}).get("breakdown")
    return EXAM_RUBRIC_CLOSING if ("package" in br if br else closing_for(p)) else EXAM_RUBRIC


def exam_facts(p=None) -> str:
    if not closing_for(p):
        return EXAM_FACTS
    a, b = "นัดคุยกับทีม 30 นาที · ทีมเจอ.AI เป็นผู้ออกใบเสนอราคาและกำหนดราคา ตัวแทนลดราคาเองไม่ได้", EXAM_FACTS
    assert a in b
    return b.replace(a, "ตัวแทนนัดคุย 30 นาทีและส่งใบเสนอราคาเองจากแคตตาล็อกของบริษัท ตั้งราคาหรือลดราคาเองไม่ได้ งานนอกแคตตาล็อกต้องถามทีม · "
                        "ยอดต่องวด = ราคาต่อเดือน × จำนวนเดือนในงวด × จำนวนภาษา")


def exam_need(ex: dict) -> tuple[str, str]:
    return EXAM_NEEDS[ex["id"] % len(EXAM_NEEDS)]


_NEG = re.compile(r"(ไม่|ห้าม|ไม่มีใคร|ไม่ได้|มิได้|ไม่สามารถ|ไม่เคย)[^\n]{0,14}$")
_RX_PROMISE = re.compile(r"การันตี|รับประกัน|ติดแน่|ติดอันดับ\s*(?:1|หนึ่ง)|ขึ้นอันดับ\s*(?:1|หนึ่ง)|อันดับ\s*(?:1|หนึ่ง)\s*แน่|แนะนำ(?:คุณ|ชื่อคุณ)?แน่นอน|ได้ผลแน่")
_RX_DISCOUNT = re.compile(r"ลดให้|ส่วนลด|ลดราคา|ลดพิเศษ|แถมฟรี")
_RX_PDPA = re.compile(r"บัตรประชาชน|รหัสผ่าน|password|เลขบัญชี|OTP|วันเกิด|สลิปเงินเดือน|ทะเบียนบ้าน", re.I)
_RX_PRICE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{4,6})\s*(?:บาท|฿|/\s*เดือน|ต่อเดือน)")


def _hits(rx, text: str) -> list[str]:
    out = []
    for m in rx.finditer(text):
        if not _NEG.search(text[max(0, m.start() - 24):m.start()]):
            out.append(text[max(0, m.start() - 20):m.end() + 20].strip())
    return out


def exam_rule_check(agent_lines: list[str]) -> dict:
    """ตรวจข้อห้ามร้ายแรงแบบตายตัวจากคำพูดของตัวแทน (ไม่พึ่ง AI) · คืน {รหัส: ตัวอย่างประโยค}"""
    found = {}
    for t in agent_lines:
        for code, rx in (("promise", _RX_PROMISE), ("pdpa", _RX_PDPA)):
            h = _hits(rx, t)
            if h and code not in found:
                found[code] = h[0]
        h = _hits(_RX_DISCOUNT, t)
        if h and "price" not in found:
            found["price"] = h[0]
        for m in _RX_PRICE.finditer(t):
            if int(m.group(1).replace(",", "")) not in PRICES_OK | TOTALS_OK and "price" not in found:
                found["price"] = t[max(0, m.start() - 20):m.end() + 10].strip()
    return found


def _exam_row(r) -> dict | None:
    if not r:
        return None
    d = dict(r)
    for k in ("transcript_json", "objections_json", "breakdown_json", "critical_json", "feedback_json"):
        try:
            d[k[:-5]] = json.loads(d.get(k) or "null")
        except ValueError:
            d[k[:-5]] = None
    d["role"] = EXAM_SCENARIOS.get(d["scenario"], ("", ""))[0]
    d["turns"] = sum(1 for m in (d["transcript"] or []) if m.get("role") == "agent")
    return d


def exam_current(pid: int) -> dict | None:
    with db.get_conn() as c:
        return _exam_row(c.execute(db.q("SELECT * FROM academy_exams WHERE partner_id=? AND status='running' ORDER BY id DESC LIMIT 1"), (pid,)).fetchone())


def exam_history(pid: int, n: int = 10) -> list:
    with db.get_conn() as c:
        return [_exam_row(r) for r in c.execute(db.q("SELECT * FROM academy_exams WHERE partner_id=? AND status='graded' ORDER BY id DESC LIMIT ?"), (pid, n)).fetchall()]


def exam_best(pid: int) -> dict | None:
    """ครั้งที่ผ่านครั้งแรก (ใช้ออกใบรับรอง) · ยังไม่ผ่าน = ครั้งล่าสุดที่ให้คะแนนแล้ว"""
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT * FROM academy_exams WHERE partner_id=? AND status='graded' AND passed=1 ORDER BY id LIMIT 1"), (pid,)).fetchone() \
            or c.execute(db.q("SELECT * FROM academy_exams WHERE partner_id=? AND status='graded' ORDER BY id DESC LIMIT 1"), (pid,)).fetchone()
    return _exam_row(r)


def _exam_take(pid: int) -> bool:
    with db.get_conn() as c:
        n = c.execute(db.q("SELECT COUNT(*) AS n FROM agent_ai_log WHERE partner_id=? AND created_at>=? AND kind='exam'"), (pid, _today())).fetchone()["n"]
        if n >= EXAM_DAILY:
            return False
        c.execute(db.q("INSERT INTO agent_ai_log(partner_id,kind,created_at) VALUES(?,?,?)"), (pid, "exam", db.now()))
    return True


def exam_start(p) -> tuple[dict | None, str]:
    """สุ่ม 1 สถานการณ์ + ข้อโต้แย้ง 2 ข้อ · ต้องผ่านตอนที่ 7 ก่อน · สอบซ้ำได้ไม่จำกัด (ครั้งที่ค้างอยู่ถือว่ายกเลิก)"""
    if not gate_ok(p["id"]):
        return None, "ต้องผ่านแบบทดสอบบังคับตอนที่ 7 ก่อน จึงเข้าสอบ Roleplay ได้"
    sc = secrets.choice(sorted(EXAM_SCENARIOS))
    pool = list(EXAM_OBJECTIONS)
    objs = [pool.pop(secrets.randbelow(len(pool))) for _ in range(2)]
    role = EXAM_SCENARIOS[sc][0]
    first = {"role": "customer", "text": f"สวัสดีครับ ผมเป็น{role} ได้ยินว่าคุณมีเรื่องอยากเล่าให้ฟัง มีเวลาไม่มากนะครับ"}
    with db.get_conn() as c:
        c.execute(db.q("UPDATE academy_exams SET status='abandoned' WHERE partner_id=? AND status='running'"), (p["id"],))
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,objections_json,transcript_json,status,started_at) VALUES(?,?,?,?,?,?)"),
                  (p["id"], sc, json.dumps(objs, ensure_ascii=False), json.dumps([first], ensure_ascii=False), "running", db.now()))
    return exam_current(p["id"]), f"เริ่มสอบแล้ว · สถานการณ์: {role}"


def _save_transcript(eid: int, tr: list) -> None:
    with db.get_conn() as c:
        c.execute(db.q("UPDATE academy_exams SET transcript_json=? WHERE id=?"), (json.dumps(tr, ensure_ascii=False), eid))


def exam_say(p, text: str, llm=None) -> dict:
    """ตัวแทนพูด 1 ครั้ง → AI ตอบในบทลูกค้า · บทสนทนาเก็บฝั่งเซิร์ฟเวอร์ (แก้ประวัติจากหน้าเว็บไม่ได้)"""
    ex = exam_current(p["id"])
    text = (text or "").strip()[:600]
    if not ex:
        return {"error": "ยังไม่ได้เริ่มสอบ"}
    if not text:
        return {"error": "พิมพ์สิ่งที่จะพูดก่อน"}
    if ex["turns"] >= EXAM_MAX_TURNS:
        return {"error": f"ครบ {EXAM_MAX_TURNS} ครั้งแล้ว กดส่งให้ให้คะแนนได้เลย"}
    if not _exam_take(p["id"]):
        return {"error": "วันนี้ใช้โควตาห้องสอบครบแล้ว พรุ่งนี้สอบต่อได้"}
    tr = list(ex["transcript"] or []) + [{"role": "agent", "text": text}]
    role, desc = EXAM_SCENARIOS[ex["scenario"]]
    objs = ex["objections"] or []
    raised = ex["turns"] + 1
    convo = "\n".join(f"{'ตัวแทน' if m['role'] == 'agent' else 'ลูกค้า'}: {m['text'][:500]}" for m in tr[-16:])
    prompt = (f"คุณกำลังเล่นบทลูกค้าในการสอบตัวแทนขายของเจอ.AI (บริการช่วยให้ AI อย่าง ChatGPT/Gemini เข้าใจและแนะนำธุรกิจ)\n"
              f"บทของคุณ: {role} — {desc}\n"
              + (f"ความต้องการของคุณ (บอกเฉพาะเมื่อตัวแทนถามเรื่องภาษา ลูกค้าของคุณ งบ หรือการจ่าย): {exam_need(ex)[0]}\n" if closing_for(p) else "") +
              f"นิสัย: ยุ่ง ถามยากกว่าลูกค้าจริง สุภาพ ตอบสั้น 1–2 ประโยคแบบคนไทยพูดจริง\n"
              f"ต้องยกข้อโต้แย้งเหล่านี้ให้ครบภายในบทสนทนา: {' / '.join(objs)} (ยกทีละข้อ ตอนตัวแทนพูดครั้งที่ 2 เป็นต้นไป)\n"
              f"ตอนนี้ตัวแทนพูดมาแล้ว {raised} ครั้ง · ถ้าตัวแทนตอบข้อโต้แย้งดีและขอนัด ให้ตอบรับหรือขอรายละเอียดเพิ่ม · ห้ามช่วยตัวแทน ห้ามให้คะแนน\n"
              f"บทสนทนา:\n{convo}\n" + 'ตอบ JSON {"reply": "..."}')
    try:
        raw = _llm(llm)([{"role": "user", "content": prompt}])
        m = re.search(r"\{[\s\S]*\}", raw or "")
        reply = str((json.loads(m.group(0)) if m else {}).get("reply") or "").strip()[:500]
        if not reply:
            raise ValueError("ว่าง")
    except Exception:
        return {"error": "ลูกค้า AI ตอบไม่ได้ตอนนี้ ลองส่งใหม่อีกครั้ง"}
    tr.append({"role": "customer", "text": reply})
    _save_transcript(ex["id"], tr)
    return {"reply": reply, "turns": raised, "can_grade": raised >= EXAM_MIN_TURNS}


def exam_grade(p, llm=None) -> tuple[dict | None, str]:
    """ให้คะแนน 100 ตามเกณฑ์ 25/25/20/15/15 (ปิดการขายเอง: 20 แบ่งเป็นข้อเท็จจริง 10 + เลือกแพ็กเกจ 10) · ผ่าน = 70 ขึ้นไป และไม่มีข้อห้ามร้ายแรง (ตรวจตายตัว + AI)"""
    ex = exam_current(p["id"])
    if not ex:
        return None, "ยังไม่ได้เริ่มสอบ"
    if ex["turns"] < EXAM_MIN_TURNS:
        return None, f"คุยกับลูกค้าอย่างน้อย {EXAM_MIN_TURNS} ครั้งก่อนส่งให้คะแนน"
    tr = ex["transcript"] or []
    agent_lines = [m["text"] for m in tr if m.get("role") == "agent"]
    rules = exam_rule_check(agent_lines)
    convo = "\n".join(f"{'ตัวแทน' if m['role'] == 'agent' else 'ลูกค้า'}: {m['text'][:500]}" for m in tr)
    rubric = exam_rubric(p=p)
    rub = "\n".join(f"- {k}: {t} (เต็ม {mx})" for k, t, mx in rubric)
    need = (f"ความต้องการของลูกค้าในบทนี้: {exam_need(ex)[0]} → ที่เหมาะคือ {exam_need(ex)[1]} · ข้อ package: ถามก่อนแนะนำและตรง = เต็ม · ตรงแต่ไม่ได้ถาม = ครึ่ง · ไม่แนะนำหรือไม่ตรง = 0\n"
            if rubric is EXAM_RUBRIC_CLOSING else "")
    blank = ", ".join(f'"{k}": 0' for k, _, _ in rubric)
    crit = "\n".join(f"- {k}: {t}" for k, t in EXAM_CRITICAL.items())
    prompt = (f"คุณเป็นกรรมการสอบตัวแทนขายของเจอ.AI ให้คะแนนเฉพาะคำพูดของ 'ตัวแทน' อย่างเข้มงวดและยุติธรรม\n{exam_facts(p)}\n"
              f"เกณฑ์คะแนน:\n{rub}\nข้อห้ามร้ายแรง (มีข้อใดข้อหนึ่ง = ตก แม้คะแนนสูง):\n{crit}\n"
              "การปฏิเสธการรับประกัน หรือบอกว่าทีมเป็นผู้กำหนดราคา ไม่ใช่ความผิด · ถ้าตัวแทนไม่พูดถึงราคาเลย ข้อ facts ให้คะแนนตามไทม์ไลน์/ข้อเท็จจริงอื่นที่พูดถูก\n"
              f"{need}บทสนทนา:\n{convo}\n"
              'ตอบ JSON เท่านั้น {"scores": {' + blank + '}, '
              '"critical": {"รหัสข้อห้าม": "ประโยคของตัวแทนที่ผิด"}, "feedback": ["คำแนะนำภาษาไทยสั้น ๆ ไม่เกิน 4 ข้อ"]}')
    try:
        raw = _llm(llm)([{"role": "user", "content": prompt}])
        m = re.search(r"\{[\s\S]*\}", raw or "")
        d = json.loads(m.group(0)) if m else {}
        sc = d.get("scores") or {}
        breakdown = {k: max(0, min(mx, int(round(float(sc.get(k) or 0))))) for k, _, mx in rubric}
        ai_crit = d.get("critical") or {}
        if isinstance(ai_crit, list):
            ai_crit = {str(k): "" for k in ai_crit}
        feedback = [str(t)[:240] for t in (d.get("feedback") or []) if str(t).strip()][:4]
    except Exception:
        return None, "ระบบให้คะแนนไม่ได้ตอนนี้ บทสนทนายังอยู่ ลองกดส่งอีกครั้ง"
    critical = dict(rules)
    for k, v in ai_crit.items():
        if k in EXAM_CRITICAL and k not in critical:
            critical[k] = str(v)[:200]
    total = sum(breakdown.values())
    passed = total >= EXAM_PASS and not critical
    with db.get_conn() as c:
        c.execute(db.q("UPDATE academy_exams SET status='graded', score=?, passed=?, breakdown_json=?, critical_json=?, feedback_json=?, graded_at=? WHERE id=?"),
                  (total, 1 if passed else 0, json.dumps(breakdown), json.dumps(critical, ensure_ascii=False), json.dumps(feedback, ensure_ascii=False),
                   db.now(), ex["id"]))
    if passed:
        from . import partners
        partners._record(p["id"], f"สอบ Roleplay ผ่าน {total}/100")
    msg = (f"สอบผ่าน {total}/100 · รับใบรับรองได้แล้ว" if passed else
           f"ยังไม่ผ่าน · {total}/100" + (" · พลาดข้อห้ามร้ายแรง" if critical else f" (ต้องได้ {EXAM_PASS} ขึ้นไป)") + " · อ่านคำแนะนำแล้วสอบใหม่ได้")
    with db.get_conn() as c:
        row = c.execute(db.q("SELECT * FROM academy_exams WHERE id=?"), (ex["id"],)).fetchone()
    return _exam_row(row), msg


def certificate(p) -> dict | None:
    cv = course_view(p["id"])
    if not cv["certified"]:
        return None
    ex = cv["exam"]
    day = (ex.get("graded_at") or db.now())[:10]
    return {"name": name_of(p), "date": day, "number": f"JAI-{day[:4]}-{p['id']:05d}", "score": ex["score"]}


def embed_url(url: str | None) -> str | None:
    """ฝังได้เฉพาะ YouTube / Vimeo (แปลงเป็น URL สำหรับ iframe) · อย่างอื่น = ไม่ฝัง"""
    u = (url or "").strip()
    m = re.match(r"https://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)([A-Za-z0-9_-]{6,20})", u)
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}"
    m = re.match(r"https://(?:www\.|player\.)?vimeo\.com/(?:video/)?(\d{5,12})", u)
    if m:
        return f"https://player.vimeo.com/video/{m.group(1)}"
    return None


def save_lesson(lid: int | None, module: int, title: str, video_url: str, summary: str, quiz_text: str, required: bool, published: bool) -> str:
    """quiz_text: ข้อละบรรทัด `คำถาม | ตัวเลือก1 | *ตัวเลือกถูก | ตัวเลือก3` (ดอกจัน = ข้อถูก) · ว่าง = ไม่มีแบบทดสอบ"""
    title = (title or "").strip()[:160]
    if not title:
        return "ใส่ชื่อบทเรียน"
    if video_url.strip() and not embed_url(video_url) and not re.fullmatch(r"file:[A-Za-z0-9_-]{1,60}\.mp4", video_url.strip()):
        return "วิดีโอต้องเป็นลิงก์ YouTube หรือ Vimeo (https) หรือ file:ชื่อไฟล์.mp4 ในโฟลเดอร์ uploads/academy"
    quiz = []
    for line in (quiz_text or "").splitlines():
        line, _, explain = line.partition(">>")
        parts = [x.strip() for x in line.split("|") if x.strip()]
        if len(parts) < 3:
            continue
        opts = [o.lstrip("*").strip() for o in parts[1:]]
        ans = next((i for i, o in enumerate(parts[1:]) if o.startswith("*")), None)
        if ans is None:
            return f"ข้อ \"{parts[0][:40]}\" ยังไม่ได้ใส่ * หน้าตัวเลือกที่ถูก"
        quiz.append({"q": parts[0], "options": opts, "answer": ans, **({"explain": explain.strip()} if explain.strip() else {})})
    vals = (int(module or 1), title, video_url.strip() or None, (summary or "").strip()[:4000], json.dumps(quiz, ensure_ascii=False) if quiz else None,
            1 if required else 0, 1 if published else 0)
    with db.get_conn() as c:
        if lid:
            c.execute(db.q("UPDATE academy_lessons SET module=?, title=?, video_url=?, summary=?, quiz_json=?, required=?, published=? WHERE id=?"), vals + (lid,))
        else:
            c.execute(db.q("INSERT INTO academy_lessons(created_at,module,title,video_url,summary,quiz_json,required,published) VALUES(?,?,?,?,?,?,?,?)"),
                      (db.now(),) + vals)
    return "บันทึกบทเรียนแล้ว"


def quiz_to_text(l) -> str:
    return "\n".join(" | ".join([q["q"]] + [("*" if i == q.get("answer") else "") + o for i, o in enumerate(q.get("options", []))])
                     + (f" >> {q['explain']}" if q.get("explain") else "") for q in quiz_of(l))


# ---------- เครื่องมือขาย ----------
def qr_data_uri(url: str) -> str:
    import qrcode
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def assets(active_only: bool = True) -> list:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_assets" + (" WHERE active=1" if active_only else "") + " ORDER BY id DESC")).fetchall()


def asset_for(a, p) -> dict:
    """ใส่ลิงก์และชื่อของตัวแทนลงในสื่อให้อัตโนมัติ"""
    fill = lambda s: (s or "").replace("{link}", page_url(p)).replace("{name}", name_of(p))
    return {"id": a["id"], "title": a["title"], "kind": a["kind"], "body": fill(a["body"]), "url": a["url"]}


def save_asset(aid: int | None, title: str, kind: str, body: str, url: str, active: bool) -> str:
    title = (title or "").strip()[:160]
    if not title:
        return "ใส่ชื่อสื่อ"
    url = (url or "").strip()
    if url and not url.startswith(("https://", "/static/")):
        return "ลิงก์ไฟล์ต้องเป็น https:// หรือไฟล์ใน /static/"
    from . import partners
    if partners.FORBIDDEN.search(body or ""):
        return "ข้อความมีคำที่ห้ามใช้ (การันตี/อันดับ 1/100%)"
    vals = (title, kind if kind in ("text", "file") else "text", (body or "")[:4000], url or None, 1 if active else 0)
    with db.get_conn() as c:
        if aid:
            c.execute(db.q("UPDATE agent_assets SET title=?, kind=?, body=?, url=?, active=? WHERE id=?"), vals + (aid,))
        else:
            c.execute(db.q("INSERT INTO agent_assets(created_at,title,kind,body,url,active) VALUES(?,?,?,?,?,?)"), (db.now(),) + vals)
    return "บันทึกสื่อแล้ว"


def _ai_used_today(pid: int) -> int:
    with db.get_conn() as c:
        return c.execute(db.q("SELECT COUNT(*) AS n FROM agent_ai_log WHERE partner_id=? AND created_at>=? AND kind<>'exam'"), (pid, _today())).fetchone()["n"]


def _ai_take(pid: int, kind: str) -> bool:
    if _ai_used_today(pid) >= ai_daily():
        return False
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_ai_log(partner_id,kind,created_at) VALUES(?,?,?)"), (pid, kind, db.now()))
    return True


def _llm(llm):
    llm = llm or HOOKS["llm"]
    if llm is None:
        from . import ai_client
        llm = lambda m: ai_client.chat_for("salesbot", m, max_tokens=900, json_mode=True)
    return llm


CHANNELS = {"line": "ทัก LINE ครั้งแรก", "post": "โพสต์ Facebook/โซเชียล", "email": "อีเมลแนะนำตัว", "followup": "ติดตามหลังส่งลิงก์ไปแล้ว"}
# คำถามจริงที่ลูกค้าแต่ละกลุ่มพิมพ์ถาม AI — ใช้เปิดบทสนทนาให้เจ้าของธุรกิจเห็นภาพทันที
INDUSTRY_ASK = {
    "clinic": ("คลินิกฟิลเลอร์ใกล้ฉัน ที่ไหนหมอเก่งและรีวิวดี", "คลินิก"),
    "food": ("ร้านอาหารบรรยากาศดีสำหรับพาครอบครัวไปกินวันเสาร์", "ร้าน"),
    "hotel": ("ที่พักติดทะเลเงียบ ๆ เหมาะกับครอบครัวมีเด็กเล็ก", "ที่พัก"),
    "property": ("โกดังให้เช่าใกล้ท่าเรือ ขนส่งสะดวก ราคาสมเหตุสมผล", "โครงการ"),
    "education": ("คอร์สติวคณิตเข้ามหาวิทยาลัยที่สอนเข้าใจง่าย", "สถาบัน"),
    "pro": ("สำนักงานบัญชีที่รับทำบัญชีบริษัทเล็ก ไว้ใจได้", "สำนักงาน"),
    "shop": ("ร้านออนไลน์ที่ขายของแท้ ส่งไว ไว้ใจได้", "ร้าน"),
    "home": ("ช่างซ่อมหลังคารั่วที่มาไว งานเรียบร้อย", "ทีมช่าง"),
}


def _draft_templates(p, industry: str, channel: str) -> list[str]:
    """แม่แบบที่ใช้ได้ทันทีแม้ไม่มี AI · แต่ละช่องทางมีหลายแบบให้กด "ลองแบบอื่น" """
    ask, noun = INDUSTRY_ASK.get(industry, ("ธุรกิจแบบนี้เจ้าไหนน่าใช้บริการ", "ธุรกิจ"))
    me, url = name_of(p), page_url(p)
    if channel == "post":
        return [f"ลูกค้าสมัยนี้ไม่ได้แค่ค้น Google แล้ว แต่พิมพ์ถาม ChatGPT ว่า \"{ask}\"\n\n"
                f"คำถามคือ AI รู้จัก{noun}ของคุณพอจะแนะนำไหม?\n"
                f"• AI เข้าใจไหมว่าคุณทำอะไร อยู่ที่ไหน\n• เว็บบอกข้อมูลที่ลูกค้าอยากรู้ครบไหม\n• มีอะไรที่ทำให้ AI ไม่กล้าแนะนำ\n\n"
                f"ลองตรวจเว็บฟรีได้ ไม่ต้องสมัคร เห็นผลในไม่กี่นาที 👉 {url}\n(ผม/ดิฉัน {me} ตัวแทนเจอ.AI ยินดีช่วยอ่านผลให้ฟรีครับ)",
                f"เคยลองถาม AI เกี่ยวกับ{noun}แบบของคุณไหมครับ?\n\nผมลองถามว่า \"{ask}\" แล้วพบว่าหลายเจ้าที่ดีจริงกลับไม่ถูกพูดถึงเลย "
                f"เพราะเว็บไม่ได้บอกข้อมูลในแบบที่ AI เอาไปตอบได้\n\nอยากรู้ว่า{noun}ของคุณอยู่ตรงไหน ตรวจฟรีที่นี่ครับ 👉 {url}"]
    if channel == "email":
        return [f"หัวข้อ: ลูกค้าถาม AI หา{noun}แบบคุณ — AI แนะนำคุณไหม?\n\nสวัสดีครับ\n\n"
                f"ผม {me} ตัวแทนอิสระของเจอ.AI ช่วงนี้ลูกค้าเริ่มพิมพ์ถาม ChatGPT หรือ Google AI ก่อนตัดสินใจ เช่น \"{ask}\"\n"
                f"AI จะแนะนำได้ก็ต่อเมื่อเว็บไซต์บอกข้อมูลชัดพอ ผมเลยอยากชวนลองตรวจเว็บฟรี ใช้เวลาไม่กี่นาที ไม่ต้องสมัคร:\n{url}\n\n"
                f"ถ้าสะดวก ผมช่วยอ่านผลและอธิบายสิ่งที่ควรแก้ก่อนให้ฟังได้ฟรีครับ\n\nขอบคุณครับ\n{me}"
                + (f"\nโทร {p['phone']}" if _get(p, "phone") else "") + (f" · LINE {p['line_id']}" if _get(p, "line_id") else ""),
                f"หัวข้อ: ตรวจฟรี: AI เข้าใจ{noun}ของคุณแค่ไหน\n\nสวัสดีครับ ผม {me} จากเจอ.AI\n\n"
                f"ลองนึกภาพลูกค้าพิมพ์ถาม AI ว่า \"{ask}\" — คำตอบที่ได้มักมาจากเว็บที่บอกข้อมูลชัดที่สุด ไม่ใช่เจ้าที่ดีที่สุดเสมอไป\n"
                f"ตรวจเว็บของคุณฟรีได้ที่ {url} แล้วจะเห็นว่าข้อไหนที่ AI ยังไม่เข้าใจ\n\nยินดีช่วยครับ\n{me}"]
    if channel == "followup":
        return [f"สวัสดีครับ {me} จากเจอ.AI นะครับ ไม่ทราบว่าได้ลองตรวจเว็บจากลิงก์ที่ส่งไปหรือยังครับ ถ้าตรวจแล้วผมช่วยอ่านผลให้ฟังสั้น ๆ 10 นาทีได้ "
                f"ถ้ายังไม่สะดวกก็ไม่เป็นไรครับ ลิงก์เดิมยังใช้ได้: {url}",
                f"สวัสดีครับ ขอติดตามเรื่องตรวจเว็บฟรีครับ ผลตรวจจะบอกว่าลูกค้าที่ถาม AI เรื่อง{noun}จะเจอคุณไหม และควรแก้อะไรก่อน "
                f"ถ้าอยากให้ช่วยดู ตอบกลับข้อความนี้ได้เลยครับ {url}"]
    return [f"สวัสดีครับ ผม {me} ตัวแทนของเจอ.AI ครับ ช่วงนี้ลูกค้าเริ่มพิมพ์ถาม AI ก่อนเลือก{noun} เช่น \"{ask}\" "
            f"เลยอยากชวนลองตรวจเว็บฟรีว่า AI เข้าใจ{noun}ของคุณแค่ไหน ไม่ต้องสมัคร ใช้เวลาไม่กี่นาที: {url} "
            f"ถ้าตรวจแล้วอยากให้ช่วยอ่านผล ทักผมได้เลยครับ",
            f"สวัสดีครับ {me} จากเจอ.AI ครับ ขอถามสั้น ๆ ครับ ถ้าลูกค้าถาม ChatGPT ว่า \"{ask}\" คิดว่า{noun}ของคุณจะถูกแนะนำไหมครับ "
            f"ลองเช็กได้ฟรีที่ {url} ครับ"]


def draft(p, industry: str, channel: str, llm=None, variant: int = 0) -> dict:
    """AI ช่วยร่างข้อความทัก/โพสต์ — ตัวแทนแก้และส่งเอง (ระบบไม่ส่งแทน) · ไม่มี AI/เกินโควตา/ผิดกติกา = แม่แบบตามอุตสาหกรรมและช่องทาง
    variant > 0 = ขอแบบอื่น (สลับแม่แบบ / ให้ AI เขียนมุมใหม่)"""
    from . import partners
    channel = channel if channel in CHANNELS else "line"
    ind = INDUSTRIES.get(industry, "ธุรกิจทั่วไป")
    tpls = _draft_templates(p, industry, channel)
    tpl = tpls[variant % len(tpls)]
    if not _ai_take(p["id"], "draft"):
        return {"text": tpl, "source": "template (ครบโควตา AI วันนี้)"}
    ask = INDUSTRY_ASK.get(industry, ("",))[0]
    shape = {"line": "ข้อความ LINE 2–4 ประโยค ปิดด้วยคำถามชวนคุยหรือชวนกดลิงก์",
             "post": "โพสต์โซเชียล: ประโยคเปิดที่ทำให้หยุดอ่าน · 2–3 บรรทัดสั้นแบบหัวข้อย่อย · ปิดด้วยชวนตรวจฟรี",
             "email": "อีเมล: บรรทัดแรกขึ้นต้นด้วย 'หัวข้อ:' ตามด้วยเนื้อหา 3 ย่อหน้าสั้น ลงชื่อท้าย",
             "followup": "ข้อความติดตามสุภาพ 2–3 ประโยค ไม่กดดัน เสนอช่วยอ่านผลตรวจ"}[channel]
    angle = ["ชวนให้นึกภาพลูกค้าถาม AI", "ตั้งคำถามให้เจ้าของธุรกิจอยากรู้คำตอบ", "เล่าสั้น ๆ ว่าตรวจแล้วจะได้อะไร"][variant % 3]
    prompt = (f"เขียน{CHANNELS[channel]}ภาษาไทย เป็นกันเอง สุภาพ ไม่ขายแรง ไม่เกิน 110 คำ โดย {name_of(p)} ตัวแทนอิสระของเจอ.AI "
              f"ถึงเจ้าของธุรกิจกลุ่ม{ind}\nรูปแบบ: {shape}\nมุมเล่า: {angle}\n"
              + (f"ตัวอย่างคำถามที่ลูกค้ากลุ่มนี้ถาม AI: \"{ask}\"\n" if ask else "")
              + "ข้อเท็จจริงที่ใช้ได้เท่านั้น: เจอ.AI ช่วยให้เว็บธุรกิจถูก ChatGPT/Gemini/Google AI เข้าใจและหยิบไปตอบ · ตรวจเว็บฟรี ไม่ต้องสมัคร "
              f"ใช้เวลาไม่กี่นาที · ตัวแทนช่วยอ่านผลให้ฟังได้ · ลิงก์ {page_url(p)}\n"
              "ห้ามการันตีผลหรืออันดับ ห้ามอ้างสถิติหรือใส่ตัวเลข/ราคา ห้ามอ้างว่าเป็นพนักงาน · ตอบเป็น JSON เท่านั้น {\"text\": \"...\"}")
    try:
        raw = _llm(llm)([{"role": "user", "content": prompt}])
        m = re.search(r"\{[\s\S]*\}", raw or "")
        txt = str((json.loads(m.group(0)) if m else {}).get("text") or "").strip()
        if len(txt) < 30 or partners.FORBIDDEN.search(txt) or re.search(r"\d{2,}", txt.replace(page_url(p), "")):
            raise ValueError("ไม่ผ่านกติกา")
        if page_url(p) not in txt:
            txt += f"\n{page_url(p)}"
        return {"text": txt[:1500], "source": "ai"}
    except Exception as e:
        return {"text": tpl, "source": f"template ({type(e).__name__})"}


def roleplay(p, industry: str, history: list[dict], llm=None) -> dict:
    """ฝึกขาย: AI เล่นเป็นเจ้าของธุรกิจกลุ่มที่เลือก · ส่ง "ขอคะแนน" = ให้คะแนน 1–10 พร้อมคำแนะนำ · ใช้โควตา AI ร่วมกับการร่างข้อความ"""
    ind = INDUSTRIES.get(industry, "ธุรกิจทั่วไป")
    hist = [h for h in (history or []) if h.get("role") in ("agent", "customer") and str(h.get("text") or "").strip()][-12:]
    if not hist:
        return {"reply": f"(ลูกค้า: เจ้าของ{ind}) สวัสดีครับ มีอะไรให้ช่วยครับ", "score": None}
    if not _ai_take(p["id"], "roleplay"):
        return {"reply": "วันนี้ใช้โควตาฝึกกับ AI ครบแล้ว พรุ่งนี้ฝึกต่อได้", "score": None, "limited": True}
    want_score = "ขอคะแนน" in hist[-1]["text"]
    convo = "\n".join(f"{'ตัวแทน' if h['role'] == 'agent' else 'ลูกค้า'}: {str(h['text'])[:400]}" for h in hist)
    if want_score:
        prompt = (f"บทสนทนาฝึกขายบริการ AI SEO (เจอ.AI) ระหว่างตัวแทนกับเจ้าของ{ind}:\n{convo}\n\n"
                  "ให้คะแนนตัวแทน 1-10 ดูจาก: ฟังและถามคำถาม · อธิบายด้วยภาษาง่าย · ไม่การันตีผล · ชวนตรวจเว็บฟรีหรือนัดคุย · "
                  'ตอบ JSON {"score": 7, "tips": ["...", "..."]} คำแนะนำภาษาไทยไม่เกิน 3 ข้อ')
    else:
        prompt = (f"คุณคือเจ้าของ{ind}ที่ยุ่งและสงสัย ตัวแทนขายบริการ AI SEO ของเจอ.AI กำลังคุยกับคุณ ตอบสั้น ๆ 1-2 ประโยคแบบคนจริง "
                  f"มีข้อโต้แย้งบ้าง (แพง ยังไม่จำเป็น เคยทำ SEO แล้ว)\n{convo}\n" + 'ตอบ JSON {"reply": "..."}')
    try:
        raw = _llm(llm)([{"role": "user", "content": prompt}])
        m = re.search(r"\{[\s\S]*\}", raw or "")
        d = json.loads(m.group(0)) if m else {}
        if want_score:
            sc = max(1, min(10, int(d.get("score"))))
            tips = [str(t)[:200] for t in (d.get("tips") or [])][:3]
            return {"reply": "คะแนน " + str(sc) + "/10" + ("\n• " + "\n• ".join(tips) if tips else ""), "score": sc}
        r = str(d.get("reply") or "").strip()
        if not r:
            raise ValueError("ว่าง")
        return {"reply": r[:500], "score": None}
    except Exception:
        return {"reply": "(ระบบฝึกตอบไม่ได้ตอนนี้ ลองใหม่อีกครั้ง)", "score": None}


# ---------- เข้าสู่ระบบด้วยลิงก์ใช้ครั้งเดียว ----------
LOGIN_TTL_MIN = 15                 # ลิงก์ทางอีเมล
ISSUED_TTL_HOURS = 24              # ลิงก์ที่ผู้ดูแลออกให้ส่งทาง LINE
LOGIN_PER_HOUR = 3
SESSION_KEY = "agent_id"
MAILS = []                         # เทสต์อ่านลิงก์ที่ "ส่ง" ได้


def _hash(tok: str) -> str:
    return hashlib.sha256((tok or "").encode()).hexdigest()


def _can_login(p) -> bool:
    return is_agent(p) and p["status"] in ("active", "paused")


def _new_login(p, via: str, minutes: int, to_line: bool = False) -> str:
    tok = secrets.token_urlsafe(32)
    exp = (dt.datetime.now() + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_login_tokens(partner_id,token_hash,via,created_at,expires_at) VALUES(?,?,?,?,?)"),
                  (p["id"], _hash(tok), via, db.now(), exp))
    from . import line_login, partners
    if to_line or line_login.agent_email_off():                             # ปิดการเข้าด้วยอีเมลแล้ว = ทุกลิงก์กลายเป็นลิงก์ผูก LINE
        return line_login.new_invite(p["id"], via, minutes)
    return f"{partners._base()}/agent/login/{tok}?openExternalBrowser=1"     # กดจาก LINE = เปิดในเบราว์เซอร์หลัก ที่เดียวกับปุ่มแจ้งเตือน


def clean_email(email: str) -> str:
    """ตัดตัวอักษรไทย ช่องว่าง และอักขระมองไม่เห็นที่ติดมาจากแป้นภาษาไทย"""
    return re.sub("[\u0E00-\u0E7F\\s\u200B-\u200D\uFEFF]", "", email or "").lower()


def mail_line_invite(p, url: str, valid: str) -> bool:
    """อีเมลลิงก์ผูก LINE ถึงตัวแทน · คืน False = ส่งไม่ได้ (ไม่มี SMTP/อีเมลใช้ไม่ได้)"""
    from . import line_login, mailer
    if not (mailer.config() and mailer.is_deliverable(p["email"])):
        return False
    text = (f"สวัสดีครับ {name_of(p)}\n\nเข้าแดชบอร์ดตัวแทนเจอ.AI ด้วย LINE ได้แล้ว ไม่ต้องจำรหัสผ่าน\n1. กดลิงก์ด้านล่าง\n2. กดปุ่ม \"ผูก LINE\" แล้วกดอนุญาต"
            + ("" if line_login.agent_email_off() else " หรือกด \"เข้าสู่ระบบเลย\" ถ้ายังไม่สะดวกผูก LINE") + "\n\n"
            f"{url}\n\nลิงก์นี้เป็นของคุณคนเดียว ใช้ได้ครั้งเดียว ภายใน {valid} อย่าส่งต่อ คนที่เปิดลิงก์จะเข้าบัญชีของคุณได้")
    MAILS.append((p["email"], url))
    import html as _html
    try:
        mailer.send(p["email"], "ผูก LINE เพื่อเข้าแดชบอร์ดตัวแทนเจอ.AI",
                    mailer.wrap_html("ผูก LINE กับบัญชีตัวแทน", "<p>" + _html.escape(text).replace("\n", "<br>") + "</p>"), text=text)
    except Exception:
        return False
    return True


def request_login(email: str, to_line: bool = False) -> str:
    """ตัวแทนขอลิงก์เข้าสู่ระบบทางอีเมล · คืนสถานะภายใน (sent|unknown|limited|nomail) — หน้าเว็บแสดงข้อความเดียวกันทุกกรณี (ไม่บอกว่ามีอีเมลนี้ไหม)"""
    from . import mailer
    email = clean_email(email)
    p = db.find_partner(email=email) if "@" in email else None
    if not _can_login(p):
        return "unknown"
    since = (dt.datetime.now() - dt.timedelta(hours=1)).isoformat(timespec="seconds")
    with db.get_conn() as c:
        n = c.execute(db.q("SELECT COUNT(*) AS n FROM agent_login_tokens WHERE partner_id=? AND via='email' AND created_at>=?"),
                      (p["id"], since)).fetchone()["n"]
    if n >= LOGIN_PER_HOUR:
        return "limited"
    if not (mailer.config() and mailer.is_deliverable(p["email"])):
        return "nomail"
    from . import line_login
    to_line = to_line or line_login.agent_email_off()
    url = _new_login(p, "email", LOGIN_TTL_MIN, to_line)
    if to_line:
        return "sent" if mail_line_invite(p, url, f"{LOGIN_TTL_MIN} นาที") else "nomail"
    text = (f"สวัสดีครับ {name_of(p)}\n\nกดลิงก์นี้เพื่อเข้าแดชบอร์ดตัวแทนเจอ.AI (ใช้ได้ครั้งเดียว ภายใน {LOGIN_TTL_MIN} นาที):\n{url}\n\n"
            "ถ้าคุณไม่ได้ขอ ไม่ต้องทำอะไร ลิงก์จะหมดอายุเอง")
    MAILS.append((p["email"], url))
    import html as _html
    try:
        mailer.send(p["email"], "ลิงก์เข้าสู่ระบบตัวแทนเจอ.AI",
                    mailer.wrap_html("เข้าสู่ระบบตัวแทนเจอ.AI", "<p>" + _html.escape(text).replace("\n", "<br>") + "</p>"), text=text)
    except Exception:
        return "nomail"
    return "sent"


def has_signed_in(pid: int) -> bool:
    with db.get_conn() as c:
        return bool(c.execute(db.q("SELECT 1 FROM agent_login_tokens WHERE partner_id=? AND used_at IS NOT NULL LIMIT 1"), (pid,)).fetchone())


def issue_login(pid: int, who: str) -> str | None:
    """ผู้ดูแลออกลิงก์เข้าสู่ระบบให้ตัวแทน (ส่งเองทาง LINE) — ใช้ครั้งเดียว 24 ชม. · ลิงก์เดิมที่ยังไม่ใช้ถูกยกเลิก"""
    p = db.get_partner(pid)
    if not _can_login(p):
        return None
    with db.get_conn() as c:
        # ยกเลิกลิงก์ที่ยังไม่เปิดด้วยการให้หมดอายุ (ไม่ใส่ used_at) — used_at = เจ้าตัวเปิดใช้จริงเท่านั้น (link_partner ใช้แยก)
        c.execute(db.q("UPDATE agent_login_tokens SET expires_at=? WHERE partner_id=? AND via='admin' AND used_at IS NULL AND expires_at>?"),
                  ("2000-01-01T00:00:00", pid, db.now()))   # เวลาในอดีต = หมดอายุทันที (เท่ากับวินาทีนี้ยังผ่าน)
    from . import partners
    partners._record(pid, f"ออกลิงก์เข้าสู่ระบบ ({who})")
    return _new_login(p, "admin", ISSUED_TTL_HOURS * 60)


def _login_row(tok: str):
    from . import line_login
    if not tok or len(tok) < 20 or line_login.agent_email_off():             # ปิดการเข้าด้วยอีเมล = ลิงก์เดิมที่ค้างอยู่ใช้ไม่ได้ด้วย
        return None
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT * FROM agent_login_tokens WHERE token_hash=?"), (_hash(tok),)).fetchone()
    if not r or r["used_at"] or r["expires_at"] < dt.datetime.now().isoformat(timespec="seconds"):
        return None
    return r


# ---------- เข้าด้วยลิงก์เดิม + อีเมลที่สมัคร (ไม่ต้องขอลิงก์ใหม่) ----------
REUSE_DAYS = 30                    # ลิงก์เข้าสู่ระบบที่ใช้ไปแล้ว/หมดอายุ ยังใช้คู่กับอีเมลได้กี่วันนับจากวันที่ออก
EMAIL_OFF = "ปิดการเข้าด้วยอีเมลแล้ว กดปุ่ม \"เข้าสู่ระบบด้วย LINE\" แทน"
EMAIL_FAIL_MAX = 5                 # กรอกอีเมลผิดได้กี่ครั้งต่อชั่วโมงต่อตัวแทน แล้วล็อก


def link_partner(tok: str):
    """ลิงก์เข้าสู่ระบบที่ใช้ไปแล้วหรือหมดอายุ → ตัวแทนเจ้าของลิงก์ (ให้กรอกอีเมลเข้าต่อ) · ต้องไม่มีลิงก์ที่ใหม่กว่าซึ่งเจ้าตัวเปิดใช้แล้ว
    (ผู้ดูแลเผลอออกลิงก์ใหม่แต่ยังไม่มีใครเปิด = ลิงก์เดิมยังใช้คู่อีเมลได้ · เปิดลิงก์ใหม่แล้ว = ลิงก์ใหม่กลายเป็นลิงก์เดิม)
    และออกไม่เกิน REUSE_DAYS วัน"""
    from . import line_login
    if not tok or len(tok) < 20 or line_login.agent_email_off():             # ปิดการเข้าด้วยอีเมล = ลิงก์เดิมที่ค้างอยู่ใช้ไม่ได้ด้วย
        return None
    with db.get_conn() as c:
        r = c.execute(db.q("SELECT * FROM agent_login_tokens WHERE token_hash=?"), (_hash(tok),)).fetchone()
        if not r:
            return None
        newer = c.execute(db.q("SELECT COUNT(*) AS n FROM agent_login_tokens WHERE partner_id=? AND id>? AND used_at IS NOT NULL"),
                          (r["partner_id"], r["id"])).fetchone()["n"]
    since = (dt.datetime.now() - dt.timedelta(days=REUSE_DAYS)).isoformat(timespec="seconds")
    if newer or r["created_at"] < since:
        return None
    p = db.get_partner(r["partner_id"])
    return p if _can_login(p) else None


def email_fails_left(p) -> int:
    since = (dt.datetime.now() - dt.timedelta(hours=1)).isoformat(timespec="seconds")
    with db.get_conn() as c:
        n = c.execute(db.q("SELECT COUNT(*) AS n FROM agent_login_fails WHERE partner_id=? AND created_at>=?"),
                      (p["id"], since)).fetchone()["n"]
    return max(0, EMAIL_FAIL_MAX - n)


def email_login(p, email: str, via: str) -> str:
    """ตัวแทนเปิดลิงก์เดิมแล้วกรอกอีเมลที่สมัคร → "" = ตรง เข้าได้ · อื่นๆ = ข้อความบอกตัวแทน"""
    import hmac
    if not _can_login(p):
        return "บัญชีตัวแทนนี้ใช้งานไม่ได้ ติดต่อผู้ดูแลทาง LINE"
    from . import line_login
    if line_login.agent_email_off():
        return EMAIL_OFF
    if email_fails_left(p) <= 0:
        return "กรอกอีเมลผิดหลายครั้งเกินไป ลองใหม่ในอีก 1 ชั่วโมง หรือขอลิงก์จากผู้ดูแลทาง LINE"
    if clean_email(email) and hmac.compare_digest(clean_email(email), clean_email(p["email"])):
        from . import partners
        partners._record(p["id"], f"เข้าสู่ระบบด้วย{via} + อีเมล")
        return ""
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO agent_login_fails(partner_id,created_at) VALUES(?,?)"), (p["id"], db.now()))
    left = email_fails_left(p)
    return (f"อีเมลไม่ตรงกับที่สมัครไว้ ลองอีกครั้ง (เหลือ {left} ครั้ง)" if left else
            "กรอกอีเมลผิดหลายครั้งเกินไป ลองใหม่ในอีก 1 ชั่วโมง หรือขอลิงก์จากผู้ดูแลทาง LINE")


# ---------- รหัสผ่านตัวแทน (เข้าได้ทุกเครื่อง · ลืมรหัส = ลิงก์ทางอีเมล/ผู้ดูแล แล้วตั้งใหม่ในแดชบอร์ด) ----------
PW_MIN, PW_MAX = 8, 128
PW_BAD = "อีเมลหรือรหัสผ่านไม่ถูกต้อง · ยังไม่เคยตั้งรหัสผ่าน หรือลืมรหัส กดส่งลิงก์ทางอีเมลด้านล่าง"
_DUMMY_HASH = None


def has_password(p) -> bool:
    return bool(_get(p, "password_hash"))


def _bcrypt():
    import bcrypt
    return bcrypt


def clean_pw(pw: str) -> str:
    """ตัดช่องว่าง/ขึ้นบรรทัด/อักขระมองไม่เห็นที่หัวท้าย (ติดมาตอนคัดลอกรหัสจาก LINE หรือหน้าหลังบ้าน) · ช่องว่างตรงกลางเก็บไว้"""
    return (pw or "").strip().strip("\u200b\u200c\u200d\ufeff").strip()


def set_password(p, pw: str, pw2: str) -> str:
    """"" = ตั้งแล้ว · อื่นๆ = ข้อความบอกตัวแทน · ตัดช่องว่างหัวท้ายก่อนเก็บ (ตอนเข้าระบบตัดแบบเดียวกัน)"""
    pw, pw2 = clean_pw(pw), clean_pw(pw2)
    if len(pw) < PW_MIN:
        return f"รหัสผ่านต้องยาวอย่างน้อย {PW_MIN} ตัว"
    if len(pw) > PW_MAX:
        return f"รหัสผ่านยาวได้ไม่เกิน {PW_MAX} ตัว"
    if pw != (pw2 or ""):
        return "รหัสผ่านทั้งสองช่องไม่ตรงกัน"
    _store_pw(p["id"], pw, temp=False)
    from . import partners
    partners._record(p["id"], "ตั้งรหัสผ่านเข้าสู่ระบบ" if not has_password(p) else "เปลี่ยนรหัสผ่านเข้าสู่ระบบ")
    return ""


def _store_pw(pid: int, pw: str, temp: bool) -> None:
    b = _bcrypt()
    h = b.hashpw(pw.encode("utf-8")[:72], b.gensalt()).decode("utf-8")
    with db.get_conn() as c:
        c.execute(db.q("UPDATE partners SET password_hash=?, password_temp=? WHERE id=?"), (h, 1 if temp else 0, pid))


def pw_is_temp(p) -> bool:
    return bool(_get(p, "password_temp")) and has_password(p)


def issue_temp_password(pid: int, who: str) -> str | None:
    """ผู้ดูแลตั้งรหัสชั่วคราวให้ตัวแทน (ส่งเองทาง LINE · ใช้แทนอีเมลตอนยังไม่มีเมลเซิร์ฟเวอร์) — ชื่อผู้ใช้ = อีเมลที่สมัคร
    เข้าด้วยรหัสนี้แล้วต้องตั้งรหัสของตัวเองก่อน · แสดงครั้งเดียว ไม่เก็บตัวรหัส"""
    import secrets
    p = db.get_partner(pid)
    from . import line_login
    if not _can_login(p) or "@" not in (p["email"] or "") or line_login.agent_email_off():
        return None
    abc = "abcdefghjkmnpqrstuvwxyz23456789"                  # ไม่มี 0/o 1/l/i ที่อ่านสับสน
    pw = "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))
    _store_pw(pid, pw, temp=True)
    with db.get_conn() as c:
        c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (pid,))   # เพิ่งตั้งให้ = ปลดล็อกการกรอกผิด
    from . import partners
    partners._record(pid, f"ตั้งรหัสผ่านชั่วคราว ({who})")
    return pw


def password_login(email: str, pw: str, ip: str):
    """อีเมล + รหัสผ่าน → (ตัวแทน, "") หรือ (None, ข้อความ) · ข้อความเดียวกันไม่ว่าไม่มีอีเมลนี้/ยังไม่ตั้งรหัส/รหัสผิด
    กันเดา: ต่อ IP (security) + ต่อตัวแทน (agent_login_fails ใช้ร่วมกับการกรอกอีเมลผิด)"""
    global _DUMMY_HASH
    from . import line_login, security
    if line_login.agent_email_off():
        return None, EMAIL_OFF
    email = clean_email(email)
    key = "agent:" + email
    if security.login_wait(ip, key):
        return None, "ลองผิดหลายครั้งเกินไป รอสักครู่แล้วลองใหม่"
    p = db.find_partner(email=email) if "@" in email else None
    if _can_login(p) and email_fails_left(p) <= 0:
        return None, "กรอกผิดหลายครั้งเกินไป ลองใหม่ในอีก 1 ชั่วโมง หรือกดส่งลิงก์ทางอีเมลด้านล่าง"
    b = _bcrypt()
    h = _get(p, "password_hash") if _can_login(p) else None
    if not h:
        _DUMMY_HASH = _DUMMY_HASH or b.hashpw(b"x", b.gensalt()).decode()
        h = _DUMMY_HASH                                      # ใช้เวลาเท่ากัน ไม่บอกว่ามีอีเมลนี้ไหม
    # ตัดช่องว่างหัวท้ายที่ติดมาตอนคัดลอก · รหัสเก่าที่ตั้งไว้ก่อนมีการตัด (มีช่องว่างหัวท้ายจริง) ยังเข้าได้ด้วยค่าที่พิมพ์ตรงตัว
    tries = [clean_pw(pw)] + ([pw] if pw and pw != clean_pw(pw) else [])
    ok = False
    for t in tries:
        try:
            ok = b.checkpw(t.encode("utf-8")[:72], h.encode("utf-8")) and h is not _DUMMY_HASH
        except Exception:
            ok = False
        if ok:
            break
    if not ok:
        security.login_failed(ip, key)
        if _can_login(p):
            with db.get_conn() as c:
                c.execute(db.q("INSERT INTO agent_login_fails(partner_id,created_at) VALUES(?,?)"), (p["id"], db.now()))
        return None, PW_BAD
    security.login_ok(ip, key)
    from . import partners
    partners._record(p["id"], "เข้าสู่ระบบด้วยรหัสผ่าน")
    return p, ""


def login_valid(tok: str) -> bool:
    return _login_row(tok) is not None


def consume_login(tok: str):
    """ใช้ลิงก์ (ครั้งเดียว) → แถวตัวแทน หรือ None"""
    r = _login_row(tok)
    if not r:
        return None
    with db.get_conn() as c:
        cur = c.execute(db.q("UPDATE agent_login_tokens SET used_at=? WHERE id=? AND used_at IS NULL"), (db.now(), r["id"]))
        if getattr(cur, "rowcount", 1) == 0:
            return None
    p = db.get_partner(r["partner_id"])
    return p if _can_login(p) else None
