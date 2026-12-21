"""ขอรีวิวจากลูกค้าตัวจริงของแบรนด์ (ระยะ 5) — ส่งอีเมลชวนรีวิว พร้อมลิงก์หน้ารีวิวของแบรนด์

กติกาที่ห้ามเปลี่ยน:
  · ส่งเฉพาะรายชื่อที่เจ้าของแบรนด์ยืนยันว่ายินยอมรับข้อความแล้ว (PDPA) — เก็บแหล่งที่มาของความยินยอม + เวลา
  · ทุกฉบับมีลิงก์เลิกรับ (คลิกเดียว) · เลิกรับแล้วไม่ส่งอีก · เจ้าของลบรายชื่อได้ทันที
  · ขอแต่ละคนครั้งเดียว · มีเพดานต่อรอบ/ต่อวัน
  · ขอทุกคนเหมือนกัน ไม่คัดเฉพาะคนที่น่าจะชม (review gating ผิดกติกา Google) · ไม่เสนอของแลกรีวิว
  · ไม่เขียน/โพสต์รีวิวแทนใครเด็ดขาด — ระบบส่งแค่คำเชิญ ลูกค้าตัวจริงเป็นคนเขียน
ข้อความเป็นแม่แบบตายตัว (ไม่ใช้ AI) — ไม่มีอะไรให้แต่งเพี้ยน
ฟังก์ชันไม่ยิงเน็ต ไม่แตะ DB — เทสต์ได้ตรง ๆ
"""
from __future__ import annotations

import re

PER_RUN = 20                 # ต่อรอบ Autopilot / ต่อการกดส่ง
DAILY = 50                   # ต่อแบรนด์ต่อวัน
MAX_IMPORT = 2000            # ต่อครั้ง
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def valid_review_url(url: str) -> bool:
    """ลิงก์หน้ารีวิว: Google (ลิงก์ขอรีวิวจาก Business Profile) หรือหน้ารีวิว Facebook ของเพจ"""
    from .citation_types import host_of
    u = (url or "").strip()
    if not re.match(r"https://", u) or len(u) > 500:
        return False
    h = host_of(u) or ""
    ok = lambda *ds: any(h == d or h.endswith("." + d) for d in ds)
    if ok("g.page", "maps.app.goo.gl", "g.co"):
        return True
    if ok("google.com", "google.co.th"):
        return bool(re.search(r"writereview|/maps/|/review", u))
    if ok("facebook.com"):
        return "review" in u.lower()
    return False


def parse_contacts(text: str) -> tuple[list[dict], int]:
    """ข้อความหลายบรรทัด/CSV "ชื่อ, อีเมล" (ลำดับไหนก็ได้ ชื่อไม่ใส่ก็ได้) → ([{name, email}], บรรทัดที่อ่านไม่ได้)"""
    out, seen, bad = [], set(), 0
    for line in (text or "").splitlines()[:MAX_IMPORT + 1]:
        line = line.strip().lstrip("\ufeff")
        if not line:
            continue
        m = _EMAIL.search(line)
        if not m:
            if not re.search(r"(?i)^(name|ชื่อ|email|อีเมล)\b", line):      # หัวตาราง CSV ไม่นับว่าผิด
                bad += 1
            continue
        email = m.group(0).lower().strip(".")
        name = re.sub(r"[,;\t\"']+", " ", line.replace(m.group(0), "")).strip()[:80]
        if email in seen:
            continue
        seen.add(email)
        out.append({"name": name, "email": email})
    return out[:MAX_IMPORT], bad


def mask(email: str) -> str:
    """แสดงอีเมลแบบปิดบางส่วน (หน้าจอไม่ต้องเห็นเต็ม)"""
    user, _, dom = (email or "").partition("@")
    return (user[:2] + "•" * max(1, len(user) - 2) + "@" + dom) if dom else email


def message(brand_name: str, contact_name: str, review_url: str, unsub_url: str) -> tuple[str, str]:
    """(หัวเรื่อง, เนื้อความ) — แม่แบบตายตัว ขอความเห็นตามจริง ไม่มีของแลก ไม่ชี้นำให้ชม"""
    hi = f"สวัสดีค่ะ คุณ{contact_name}" if contact_name else "สวัสดีค่ะ"
    subject = f"{brand_name} ขอฟังความเห็นของคุณ"
    body = (f"{hi}\n\n"
            f"ขอบคุณที่ใช้บริการ {brand_name} ค่ะ\n"
            f"ถ้าสะดวก ช่วยเล่าประสบการณ์ของคุณตามจริงสักนิดได้ไหมคะ ไม่ว่าจะชอบหรือมีจุดที่อยากให้ปรับ "
            f"ความเห็นของคุณช่วยให้เราปรับปรุง และช่วยให้คนอื่นตัดสินใจได้ง่ายขึ้น\n\n"
            f"เขียนรีวิวได้ที่: {review_url}\n\n"
            f"ขอบคุณค่ะ\n{brand_name}\n\n"
            f"—\nคุณได้รับอีเมลนี้เพราะเคยใช้บริการและยินยอมรับข่าวสารจาก {brand_name} "
            f"ไม่ต้องการรับอีกกดที่นี่: {unsub_url}")
    return subject, body


def batch_size(sent_today: int, pending: int, per_run: int = PER_RUN, daily: int = DAILY) -> int:
    """ส่งได้กี่ฉบับรอบนี้: ไม่เกินต่อรอบ · ไม่เกินที่เหลือของวัน · ไม่เกินรายชื่อที่ยังไม่ได้ขอ"""
    return max(0, min(per_run, daily - sent_today, pending))
