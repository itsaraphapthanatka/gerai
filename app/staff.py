"""ทีมงานหลังบ้าน + แยกสิทธิ์: บัญชี is_admin=1 ทุกบัญชีคือทีมงาน · สิทธิ์แยกตามหมวดงาน (ดู/แก้ไข)

- staff_role ว่าง (แอดมินเดิมก่อนมีระบบนี้) = เจ้าของ ทำได้ทุกอย่าง
- ตรวจสิทธิ์ที่จุดเดียว: main._staff_guard (dependency ระดับแอป) จับคู่ URL /admin/... กับหมวดใน RULES
  GET/HEAD = ต้องมีสิทธิ์ "ดู" · เมธอดอื่น = ต้องมีสิทธิ์ "แก้ไข" · URL ที่ไม่เข้าหมวดไหนเลย = เจ้าของเท่านั้น (ปิดไว้ก่อน)
- ไฟล์นี้ไม่แตะ DB — ฟังก์ชันรับแถว tenant (sqlite Row / dict) เข้ามา"""
import json
import re

# หมวดงาน: key → (ชื่อ, คำอธิบาย) — ลำดับนี้ใช้แสดงในหน้า /admin/staff
AREAS = {
    "sales":     ("ขายและดีล", "ดีล ลูกค้าเป้าหมาย ผู้ติดต่อ โทรปิดดีล อีเมลตอบกลับ แชตขาย ส่ง/ยกเลิกใบเสนอราคา"),
    "customers": ("ลูกค้าและผลงาน", "หน้าลูกค้า & MRR ผลลัพธ์ลูกค้า และเข้าแบรนด์ของลูกค้าทุกราย (แก้ไข = สั่งรัน/เขียนคอนเทนต์ให้)"),
    "marketing": ("การตลาด", "การตลาดของเราเอง แคมเปญอีเมล การส่งอีเมล"),
    "finance":   ("บัญชีและการเงิน", "บัญชี ยืนยันการชำระเงิน สลิป ยืนยันใบเสนอราคาที่จ่ายแล้ว"),
    "agents":    ("เอเจนต์ AI", "การตัดสินใจ ออฟฟิศ สั่งงาน CEO งานที่แจก ทักษะเอเจนต์"),
    "partners":  ("พันธมิตร", "โปรแกรมพันธมิตร"),
    "accounts":  ("บัญชีผู้ใช้ลูกค้า", "สร้างบัญชีลูกค้า เปลี่ยนแผน ต่อทดลองใช้ แก้อีเมล"),
    "settings":  ("ตั้งค่าระบบและคีย์", "ตั้งค่า คีย์ API SMTP LINE Stripe โหมดเอเจนซี แผน Free"),
    "staff":     ("ทีมงานและสิทธิ์", "เพิ่ม/ปิดบัญชีทีมงาน กำหนดสิทธิ์ ดูประวัติการทำงาน"),
}
# หมวดย่อย (key "หมวด.ย่อย") — แยกสิทธิ์ละเอียดสำหรับทีมงานที่ทำงานต่างกันในหมวดเดียว (เช่น เซลส์รับลีด vs เซลส์ปิดดีล)
# ไม่กำหนดหมวดย่อย = ใช้ระดับของหมวดหลัก (บทบาทสำเร็จรูปและข้อมูลเดิมทำงานเหมือนเดิมทุกอย่าง)
# ตรวจสิทธิ์หมวดหลัก (เช่น can(t, "sales")) = ระดับสูงสุดในหมวดนั้น — ใช้กับหัวเมนู/ส่วนรวม · การกระทำจริงตรวจที่หมวดย่อย
SUBAREAS = {
    "sales.inbound":      ("sales", "รับลูกค้าใหม่", "ผู้ติดต่อ ลูกค้าเป้าหมาย แชตขาย อีเมลตอบกลับ หาลูกค้าใหม่ มอบหมายลีด"),
    "sales.close":        ("sales", "ปิดการขาย", "ดีล โทรปิดดีล ใบเสนอราคา (ส่ง/ยกเลิก) นัดหมาย"),
    "customers.list":     ("customers", "รายชื่อลูกค้า & MRR", "หน้าลูกค้า ส่งออก CSV"),
    "customers.results":  ("customers", "ผลลัพธ์ลูกค้า", "ผลลัพธ์รายเดือน งานติดตามผล"),
    "customers.delivery": ("customers", "งานส่งมอบ", "พื้นที่งานส่งมอบ (แก้ไข = ร่างแผน เริ่ม/ส่งมอบงาน)"),
    "customers.brands":   ("customers", "แบรนด์ของลูกค้า", "เข้าแบรนด์ลูกค้าทุกราย (แก้ไข = สั่งรัน/เขียนคอนเทนต์ให้)"),
    "partners.program":   ("partners", "รายชื่อและสถานะพันธมิตร", "เพิ่ม เปิด/พัก เชิญพันธมิตร ตั้งค่าโปรแกรม"),
    "partners.payouts":   ("partners", "จ่ายค่าแนะนำ", "แก้ไข = บันทึกว่าจ่ายค่าแนะนำแล้ว"),
}
SUBS_OF = {}
for _k, (_p, _n, _d) in SUBAREAS.items():
    SUBS_OF.setdefault(_p, []).append(_k)
LEVELS = {"none": 0, "view": 1, "edit": 2}
LEVEL_LABEL = {"none": "ไม่เห็น", "view": "ดูได้", "edit": "แก้ไขได้"}

# บทบาทสำเร็จรูป — เลือกแล้วค่อยปรับรายหมวดได้ (บันทึกเป็น custom ถ้าไม่ตรงชุด)
_ALL_EDIT = {a: "edit" for a in AREAS}
ROLES = {
    "owner":     ("เจ้าของ", _ALL_EDIT),
    "manager":   ("ผู้จัดการ", {**_ALL_EDIT, "settings": "view", "staff": "none"}),
    "sales":     ("ฝ่ายขาย", {"sales": "edit", "customers": "view", "partners": "view"}),
    "marketing": ("ฝ่ายการตลาด/คอนเทนต์", {"marketing": "edit", "customers": "edit", "agents": "view"}),
    "finance":   ("ฝ่ายบัญชี", {"finance": "edit", "customers": "view", "accounts": "view"}),
    "viewer":    ("ดูอย่างเดียว", {**{a: "view" for a in AREAS}, "settings": "none", "staff": "none"}),
}
CUSTOM = "custom"

# URL → หมวด (ตัวแรกที่ตรงชนะ — ตัวเจาะจงอยู่บน) · None = หน้าแรก /admin ที่ทีมงานทุกคนเข้าได้ (ส่วนย่อยซ่อนตามสิทธิ์)
RULES = [
    (r"/admin/?", None),
    (r"/admin/(people|people\.csv|people/(assign|send)|accounts)", None),   # ผู้ใช้ทั้งหมด/บัญชีและแพ็กเกจ: ทุกคนเปิดได้ แต่ละแถว ปุ่ม และส่วนกรองตามสิทธิ์ (people.py, admin_accounts.html)
    (r"/admin/teams", "partners.program"),
    (r"/admin/dashboard/target", "finance"),
    (r"/admin/staff(/.*)?", "staff"),
    (r"/admin/c360/[^/]+/assign", "sales.inbound"),                    # มอบหมายลีด = ต้องแก้ไขหมวดรับลูกค้าใหม่ได้
    (r"/admin/guide", None),                                           # คู่มือการใช้งาน (app/guide.py) — ทีมงานทุกคน
    (r"/admin/(today|c360)(/.*)?", None),                            # ทีมงานทุกคน — ส่วนย่อยกรองตามสิทธิ์รายหมวดใน app/c360.py
    (r"/admin/(my-line|confirm-password)", None),                     # เข้าด้วย LINE ของตัวเอง / ยืนยันรหัสผ่าน — บัญชีของคนที่กดเท่านั้น
    (r"/admin/line/menu/(switch|resync)", "settings"),                # เปิด/ปิดเมนูล่างใน LINE ของทุกคน
    (r"/admin/line/menu(/.*)?", None),                                # ดูเมนูทุกแบบ · ลองได้เฉพาะใน LINE ของคนที่กด
    (r"/admin/line/cards/switch", "settings"),                       # เปิด/ปิดการ์ดใบเสนอราคาและการเริ่มงาน
    (r"/admin/line/cards(/.*)?", None),                               # แกลเลอรีการ์ด LINE: ข้อมูลสมมติ · ส่งได้เฉพาะเข้า LINE ของคนที่กด
    (r"/admin/(settings|free-plan|agency-mode)(/.*)?", "settings"),
    (r"/admin/(email/smtp|inbox/settings|salesbot/settings|marketing/settings|marketing/fb-test|results/settings)", "settings"),
    (r"/admin/deliverability/.+", "settings"),                      # เพิ่มกล่องส่ง/รหัส SMTP/DKIM — หน้าดูอยู่หมวดการตลาด
    (r"/admin/appointments/(settings|switch)", "settings"),
    (r"/admin/sales/policy", "settings"),
    (r"/admin/jobs/ai-live", "settings"),                              # stage 04C: สวิตช์ใช้จ่าย AI = หมวดตั้งค่า                             # stage 11: นโยบายช่องทาง + น้ำหนักคะแนนคัดกรอง                    # ช่องเวลานัด (stage 06A-2)
    (r"/admin/(payments|slip|accounting|acct)(/.*|\.csv)?", "finance"),
    (r"/admin/quotes/[^/]+/(confirm|slip|reject|renewal)", "finance"),
    (r"/admin/(contacts|leads|inbox|salesbot|prospect)(/.*)?", "sales.inbound"),
    (r"/admin/(deals|calls|quotes|appointments)(/.*)?", "sales.close"),
    (r"/admin/customers(/.*|\.csv)?", "customers.list"),
    (r"/admin/results(/.*|\.csv)?", "customers.results"),
    (r"/admin/delivery(/.*)?", "customers.delivery"),           # stage 15: พื้นที่งานส่งมอบ
    (r"/admin/revenue(/.*)?", "finance"),                       # stage 17: เงิน/ต้นทุน = ฝ่ายบัญชีเท่านั้น
    (r"/admin/(marketing|email|deliverability|analytics)(/.*)?", "marketing"),   # analytics = funnel เว็บ (stage 08B)
    (r"/admin/(decisions|office|ceo|tasks|skills|agents|digest|jobs)(/.*)?", "agents"),   # jobs = คิวงานถาวร (stage 10)
    (r"/admin/sales-agents/(paid|pnd3\.csv|payout/.*)", "partners.payouts"),   # ตัวแทนขาย: จ่ายค่าคอม/บัญชีรับเงิน/ภ.ง.ด.3 = สิทธิ์จ่ายเงินพาร์ตเนอร์
    (r"/admin/sales-agents(/.*)?", "partners.program"),
    (r"/admin/academy(/.*)?", "marketing"),                       # เนื้อหาอคาเดมี่ = ฝ่ายการตลาด
    (r"/admin/partners/paid", "partners.payouts"),
    (r"/admin/partners(/.*)?", "partners.program"),
    (r"/admin/tenants(/.*)?", "accounts"),
]
_RULES = [(re.compile(p + r"\Z"), a) for p, a in RULES]
OWNER_ONLY = "staff"           # URL ที่ไม่เข้ากฎข้อไหน = ต้องมีสิทธิ์หมวดนี้ (เจ้าของ)

def area_for(path: str):
    """หมวดของ URL หลังบ้าน · "" = ไม่ใช่ URL หลังบ้าน · None = หน้าแรก /admin"""
    if not path.startswith("/admin"):
        return ""
    for rx, area in _RULES:
        if rx.match(path):
            return area
    return OWNER_ONLY


def _get(t, k):
    try:
        return t[k] if k in t.keys() else None
    except Exception:
        return None


def is_staff(t) -> bool:
    return bool(t and _get(t, "is_admin") and not _get(t, "disabled"))


def role_key(t) -> str:
    r = _get(t, "staff_role")
    return r if r in ROLES or r == CUSTOM else "owner"


def role_label(t) -> str:
    r = role_key(t)
    return "กำหนดเอง" if r == CUSTOM else ROLES[r][0]


def _raw(t) -> dict:
    r = role_key(t)
    if r == CUSTOM:
        try:
            raw = json.loads(_get(t, "staff_perms") or "{}")
        except ValueError:
            raw = {}
        return raw if isinstance(raw, dict) else {}
    return ROLES[r][1]


def _resolve(raw: dict) -> dict:
    """ระดับจริงของทุกหมวด+หมวดย่อย · ย่อยไม่กำหนด = ตามหมวดหลัก · หมวดหลักที่มีย่อย = สูงสุดในหมวด"""
    lv = lambda v: v if v in LEVELS else "none"
    out = {a: lv(raw.get(a)) for a in AREAS}
    for k, (p, _, _) in SUBAREAS.items():
        out[k] = lv(raw.get(k)) if k in raw else out[p]
    for p, ks in SUBS_OF.items():
        out[p] = max([out[p]] + [out[k] for k in ks], key=LEVELS.get)
    return out


def perms(t) -> dict:
    """{หมวด/หมวดย่อย: none|view|edit} ครบทุกหมวด"""
    if not is_staff(t):
        return {a: "none" for a in list(AREAS) + list(SUBAREAS)}
    return _resolve(_raw(t))


def area_label(key) -> str:
    """ชื่อหมวดสำหรับหน้าแจ้งไม่มีสิทธิ์ · หมวดย่อย = หมวดหลัก › ย่อย"""
    if key in SUBAREAS:
        p, n, _ = SUBAREAS[key]
        return f"{AREAS[p][0]} › {n}"
    return AREAS.get(key, ("",))[0]


def can(t, area, level: str = "view") -> bool:
    if not is_staff(t):
        return False
    if not area:                   # None = หน้าแรก /admin · "" = ไม่ใช่หน้าหลังบ้าน
        return True
    return LEVELS[perms(t).get(area, "none")] >= LEVELS[level]


def allowed(t, path: str, method: str) -> bool:
    return can(t, area_for(path), "view" if method in ("GET", "HEAD") else "edit")


def is_owner(t) -> bool:
    return can(t, "staff", "edit")


def receives(t, link) -> bool:
    """แจ้งเตือน/อีเมลถึงทีมงาน: ส่งเฉพาะคนที่เปิดลิงก์นั้นได้ (ไม่มีลิงก์หลังบ้าน = ทุกคน)"""
    if not is_staff(t):
        return False
    path = (link or "").split("?")[0].split("#")[0]
    if "://" in path:
        path = "/" + path.split("://", 1)[1].partition("/")[2]
    return can(t, area_for(path), "view")


def normalize(role: str, levels: dict) -> tuple[str, str | None]:
    """จากฟอร์ม → (staff_role, staff_perms) · ตรงกับบทบาทสำเร็จรูป = เก็บชื่อบทบาทอย่างเดียว"""
    if not levels and role in ROLES:
        return role, None
    lv = lambda v: v if v in LEVELS else "none"
    clean = {a: lv(levels.get(a)) for a in AREAS}
    for p, ks in SUBS_OF.items():            # ฟอร์มส่งหมวดย่อยมา → เก็บย่อยที่ต่างจากหมวดหลัก · หมวดหลัก = ระดับที่ย่อยส่วนใหญ่ใช้ (ต่ำสุดถ้าเสมอ)
        sub = {k: lv(levels.get(k, clean[p])) for k in ks}
        if any(k in levels for k in ks):
            vals = list(sub.values())
            clean[p] = max(sorted(set(vals), key=LEVELS.get), key=vals.count)
        for k, v in sub.items():
            if v != clean[p]:
                clean[k] = v
    eff = _resolve(clean)
    for k, (_, preset) in ROLES.items():
        if eff == _resolve(preset):
            return k, None
    return CUSTOM, json.dumps({a: v for a, v in clean.items() if v != "none" or a in SUBAREAS})


def role_presets() -> dict:
    """สำหรับ JS ในหน้า /admin/staff: เลือกบทบาท → เติมระดับรายหมวดและหมวดย่อย"""
    return {k: _resolve(p) for k, (_, p) in ROLES.items()}
