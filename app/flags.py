"""Feature flags กลาง — ทุกการเปลี่ยนที่เสี่ยงต้องอยู่หลัง flag ที่นี่ ค่าเริ่มต้น OFF (OFF = พฤติกรรมเดิม)

ลำดับการอ่าน:
1. env `GEO_FLAG_<NAME>` (เช่น GEO_FLAG_MARKETING_V2=1) — สำหรับ local/test/staging
2. settings ใน DB key `flag_<name>` ("1" = เปิด) — เจ้าของเปิด/ปิดได้โดยไม่ deploy
3. ไม่มีทั้งคู่ = ปิด

ดูตัวอย่างก่อนเปิดจริง (preview): แอดมินที่ล็อกอินอยู่ + คุกกี้ `jr_preview` มีชื่อ flag → เห็นของใหม่คนเดียว
หน้าที่แสดงจาก preview ต้องใส่ noindex (ใช้ `previewing()` ตัดสินใจ) · flag ไม่ใช่การให้สิทธิ์ ต้องตรวจสิทธิ์แยกเสมอ
"""
from __future__ import annotations

import os

FLAGS: dict[str, str] = {
    "marketing_v2": "หน้าเว็บสาธารณะชุดใหม่ (design system, หน้าแรก, หน้าบริการ) — stage 01–03",
    "snapshot_v2": "ตรวจเว็บแบบเร็วจำกัดหน้า + สถานะจริงทีละขั้น — stage 04A",
    "report_v2": "รายงาน 4 ช่องตัวชี้วัดแยกกัน — stage 05",
    "context_v2": "ลูกค้ายืนยัน/แก้ข้อมูลธุรกิจในรายงาน — stage 04B",
    "plan_request_v2": "ฟอร์มขอแผน + ความยินยอม + sales brief — stage 06",
    "line_appointments": "นัดหมายผ่าน LINE — stage 06A",
    "line_meet": "นัดชุดเดียวใน LINE: ลูกค้าเลือกเวลาแล้วนัดสำเร็จทันที เข้าปฏิทินตัวแทนเจ้าของลีดหรือคิวทีม + การ์ดยืนยัน เตือน ยกเลิก สรุปหลังคุย — แผน LINE OA รอบ 4 · เปิดที่หน้านัดคุย · ปิด = รอทีมยืนยันแบบเดิม",
    "line_renew": "การ์ด LINE ใบแจ้งหนี้ ต่ออายุ ค้างชำระ พักบริการ หมดสัญญา + สรุปทุกวันจันทร์ + แจ้งตัวแทน — แผน LINE OA รอบ 6 · เปิดที่หน้าการ์ด LINE · ปิด = มีแค่อีเมลแบบเดิม",
    "line_agent": "แจ้งเตือนตัวแทนและหัวหน้าทีมใน LINE: ลีดใหม่ ขอให้โทร ค่าคอม ลูกค้าต้องตาม คนเข้าทีม ใบรออนุมัติ สรุปทีมวันจันทร์ — แผน LINE OA รอบ 7 · เปิดที่หน้าการ์ด LINE · ปิด = แจ้งเฉพาะเรื่องเดิม",
    "line_menu": "เมนูล่างในแชต LINE เปลี่ยนตามสถานะ: คนทั่วไป ลีด ลูกค้า ตัวแทน หัวหน้าทีม ทีมงาน — แผน LINE OA รอบ 8 · เปิดที่หน้าเมนู LINE · ปิด = เมนูที่ตั้งไว้ใน LINE OA Manager",
    "line_deal": "การ์ด LINE ใบเสนอราคา ชำระเงิน ยินดีต้อนรับ เริ่มงาน + ตัวเตือน + แจ้งตัวแทนและหัวหน้าทีม — แผน LINE OA รอบ 5 · เปิดที่หน้าการ์ด LINE · ปิด = ส่งใบเสนอราคาเป็นข้อความแบบเดิม",
    "durable_jobs": "คิวงานถาวร + งบ + การอนุมัติ — stage 10 · เริ่มจากการทดสอบ AI ของรายงาน · ปิด = thread แบบเดิม",
    "customer360": "หน้า Today + Customer 360 + รายงานทดลองจับคู่ตัวตน ในหลังบ้าน — stage 09 · ปิด = 404 ไม่มีลิงก์",
    "sales_v2": "ขาย/ติดตาม: ส่งเฉพาะช่องทางที่ได้รับอนุญาต (ไม่ไล่ข้ามช่องทาง) · พักติดตามเมื่อไม่อยู่ · ขั้นโอกาสขาย · คะแนนคัดกรอง — stage 11",
    "agent_policy": "เอเจนต์ AI ทำงานใต้นโยบายในโค้ด: ระดับอำนาจ A–D · ติดต่อคนนอก/เผยแพร่ต้องอนุมัติตรงงานหรือกฎประจำที่เจ้าของเปิด · กันวนซ้ำ/ข้ามบัญชี · บันทึกทุกครั้ง — stage 14 · ปิด = แบบเดิม",
    "delivery_v2": "ส่งมอบตามขอบเขต + พื้นที่งานลูกค้า: จ่ายแล้วยังไม่เริ่มงานอัตโนมัติจนมีข้อมูล สิทธิ์ วัดผลตั้งต้น และแผนที่อนุมัติ — stage 15 · ปิด = แบบเดิม · ลูกค้าเดิมไม่กระทบ",
    "publish_v2": "เผยแพร่ผ่านประตูตรวจ + อนุมัติผูกเวอร์ชัน + ยืนยันจากปลายทาง + คืนเวอร์ชัน · ปิด auto-publish · รายงานผลรายเดือนแยกหมวด · ขยายบัญชีต้องมีเหตุผลที่เหมาะ — stage 16 · ปิด = แบบเดิม",
    "revenue_v2": "รายได้จากเอกสารบัญชีจริง (ครั้งเดียว/รายรอบ/MRR/คืนเงิน) · ที่มาหลายมุม · ต้นทุนแยกหาลูกค้า/ส่งมอบ — stage 17 · ปิด = ไม่มีหน้า ไม่บันทึกเพิ่ม",
    "scheduler_lease": "ตัวตั้งเวลาในแอป (GEO_AUTORUN) วิ่งได้ทีละโปรเซสด้วย lease — stage 18 · ปิด = ทุกโปรเซสวิ่งเอง (แบบเดิม)",
    "origin_check": "ปฏิเสธ POST ที่มาจากเว็บอื่น (หัว Origin ไม่ตรง) ยกเว้น webhook/วิดเจ็ต — stage 18 · ปิด = แบบเดิม (พึ่ง SameSite=Lax)",
    "sales_agents": "ตัวแทนขายอิสระ: หน้า sale page /s/<slug> · ลีดของใครของมัน · ค่าคอม 2 ชั้น (หัวหน้าทีม) · แชตบอทแยกต่อหน้า · อคาเดมี่ · เครื่องมือขาย — ปิด = 404 และค่าคอมแบบพาร์ตเนอร์เดิม",
    "agent_closing": "ตัวแทนปิดการขายเอง: เลือกแพ็กเกจตาม Bible (ต่อภาษา · รายปี/2 งวด/4 งวด) ส่งใบเสนอราคาเอง · โปรที่เจ้าของเปิด · ยังไม่ได้ใบรับรอง = หัวหน้าทีมอนุมัติก่อนส่ง · สถานะดีลใหม่ — ต้องเปิด sales_agents ด้วย · ปิด = ตัวแทนขอใบเสนอราคาจากทีม (แบบเดิม)",
    "line_login": "เข้าระบบด้วย LINE (ตัวแทน ทีมงาน) + ผูก LINE แตะเดียว — แผน LINE OA รอบ 2 · เปิดที่ตั้งค่า → LINE Login · ปิด = เข้าด้วยอีเมลแบบเดิม",
    "line_report_gate": "รายงานตรวจเว็บ: เห็นสรุป + เรื่องที่ควรแก้ก่อน ส่วนที่เหลือปลดล็อกด้วย LINE หรืออีเมล — ต้องเปิด line_login ด้วย · ปิด = เปิดดูได้ทั้งหมดแบบเดิม",
    "analytics": "เก็บเหตุการณ์ funnel ภายใน (ไม่มี tracker ภายนอก ไม่มีคุกกี้) — stage 08B · ปิด = ไม่เก็บอะไรเลย",
}
PREVIEW_COOKIE = "jr_preview"
_ON = ("1", "true", "yes", "on")


def _check(name: str) -> None:
    if name not in FLAGS:
        raise KeyError(f"ไม่รู้จัก flag: {name} (เพิ่มใน app/flags.py FLAGS ก่อน)")


def enabled(name: str) -> bool:
    """เปิดให้ทุกคนหรือยัง"""
    _check(name)
    env = os.getenv(f"GEO_FLAG_{name.upper()}")
    if env is not None:
        return env.strip().lower() in _ON
    try:
        from . import db
        return (db.get_setting(f"flag_{name}") or "").strip().lower() in _ON
    except Exception:
        return False                                   # อ่าน DB ไม่ได้ = ปิด (ปลอดภัยกว่า)


def previewing(name: str, request) -> bool:
    """แอดมินกำลังดูตัวอย่าง flag นี้ (flag ยังปิดสำหรับคนอื่น)"""
    _check(name)
    if request is None:
        return False
    try:
        if not request.session.get("is_admin"):
            return False
    except (AssertionError, AttributeError):
        return False
    wanted = (request.cookies.get(PREVIEW_COOKIE) or "").split(",")
    return name in [w.strip() for w in wanted]


def active(name: str, request=None) -> bool:
    """ใช้ของใหม่กับ request นี้ไหม = เปิดจริง หรือแอดมินกำลัง preview"""
    return enabled(name) or previewing(name, request)


def set_enabled(name: str, on: bool) -> None:
    _check(name)
    from . import db
    db.set_setting(f"flag_{name}", "1" if on else "0")


def snapshot() -> dict[str, bool]:
    return {n: enabled(n) for n in FLAGS}
