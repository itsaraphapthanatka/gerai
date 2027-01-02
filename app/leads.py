"""ลูกค้าเป้าหมาย (leads) — ตรรกะล้วน ไม่แตะ DB/เครือข่าย
ทำ URL ให้สะอาด · ให้คะแนน "โอกาสขาย" จากผลตรวจสุขภาพเว็บ (ยิ่งเว็บล่องหนต่อบอทมาก เรายิ่งช่วยได้มาก)
สรุปผลเป็นภาษาคนให้คนนอกอ่าน · อ่านรายชื่อที่วางมาเป็นข้อความ"""
from __future__ import annotations
import json
import re
import secrets
from urllib.parse import urlparse
from . import netguard

STATUSES = [("new", "ใหม่"), ("contacted", "ทักแล้ว"), ("replied", "ตอบกลับ"), ("call", "อยากคุย"), ("met", "คุยแล้ว"),
            ("quoted", "เสนอราคาแล้ว"), ("won", "ปิดดีล"), ("lost", "ไม่สนใจ"), ("unsubscribed", "ขอไม่รับการติดต่อ")]
STATUS_LABEL = dict(STATUSES)
# ลำดับขั้นดีล (lost / unsubscribed อยู่นอกสาย) · call = ลีดขอนัดคุย รอเจ้าของโทร · met = เจ้าของคุย/ประชุมแล้ว รอตั้งราคาส่งใบเสนอ
PIPELINE = ["new", "contacted", "replied", "call", "met", "quoted", "won"]
NO_CONTACT = {"unsubscribed", "won", "lost"}                      # สถานะที่ห้ามส่งข้อความทักซ้ำ (ไม่ส่งซ้ำถ้าไม่ตอบ · เลิกติดต่อเมื่อขอ)
SOURCES = {"audit": "ตรวจเว็บฟรี", "import": "นำเข้า", "manual": "เพิ่มเอง", "line": "LINE OA", "prospect": "หาเอง", "email": "อีเมลเข้ามาเอง", "agent": "ตัวแทนเพิ่มเอง"}
EVENT_LABEL = {"agent_note": "โน้ตจากตัวแทน", "agent_meet": "📅 นัดคุยของตัวแทน", "agent_call": "ตัวแทนบันทึกหลังคุย", "agent_follow": "ตัวแทนติดตาม",
               "agent_help": "ตัวแทนขอความช่วยเหลือ", "agent_handoff": "📦 ใบส่งต่อจากตัวแทน", "agent_status": "ตัวแทนอัปเดตสถานะ", "agent_quote": "🧾 ตัวแทนขอใบเสนอราคา", "audit": "ตรวจเว็บ", "score": "คะแนนโอกาส", "contacted": "ส่งข้อความทัก", "opened": "เปิดอ่านผลตรวจจากอีเมล",
               "replied": "ตอบกลับ", "wants_call": "🔥 อยากนัดคุย", "quote_sent": "ส่งใบเสนอราคา", "quote_viewed": "ลูกค้าเปิดดูใบเสนอราคา",
               "quote_accepted": "ลูกค้ายืนยันรับข้อเสนอ", "payment_claimed": "ลูกค้าแจ้งชำระเงิน", "paid": "ยืนยันยอดเข้า",
               "provisioned": "เปิดบัญชีและแบรนด์", "won": "ปิดดีล", "lost": "ปิดเป็นไม่สนใจ", "unsubscribed": "ขอไม่รับการติดต่อ",
               "note": "บันทึก", "status": "เปลี่ยนสถานะ", "line": "ข้อความ LINE", "prospect": "พบจากการค้นหา",
               "contact_found": "พบช่องทางติดต่อบนเว็บ", "no_contact": "ไม่พบอีเมลบนเว็บ",
               "deep_audit": "รายงานเต็ม: ไต่เว็บ + อันดับ Google", "agent_audit": "ตัวแทนสั่งตรวจเว็บ", "ai_check": "รายงานเต็ม: 20 คำถาม AI", "followup": "ติดตามผล",
               "cs_kickoff": "ดูแลลูกค้า: เริ่มงาน", "cs_installed": "ดูแลลูกค้า: ติดตั้งแล้ว", "cs_install_reminder": "ดูแลลูกค้า: เตือนติดตั้ง",
               "cs_first_content": "ดูแลลูกค้า: งานชิ้นแรก", "cs_review_nudge": "ดูแลลูกค้า: ชวนตรวจร่าง", "cs_report": "ดูแลลูกค้า: รายงานเดือน", "cs_risk": "ดูแลลูกค้า: เสี่ยงหลุด", "call": "โทรหาลูกค้า",
               "acct_receipt": "บัญชี: ออกใบเสร็จ", "acct_invoice": "บัญชี: ออกใบแจ้งหนี้", "acct_reminder": "บัญชี: เตือนชำระ",
               "acct_overdue": "บัญชี: ค้างชำระ", "bounced": "อีเมลเด้ง", "complained": "ร้องเรียนว่าเป็นสแปม",
               "partner_ref": "มาจากพันธมิตร", "chat": "แชตถามคำถาม", "exp_offer": "ขยายบัญชี: เสนอ", "exp_sent": "ขยายบัญชี: ส่งข้อเสนอ",
               "exp_upgraded": "ขยายบัญชี: อัปเกรดแล้ว", "meeting": "ประชุม", "email_out": "ส่งอีเมล (เจ้าของ)",
               "next_action": "ตั้งงานถัดไป", "contact_request": "คำขอนัดคุยจากหน้าเว็บ", "deal_value": "แก้มูลค่าดีล"}
# ไอคอนในไทม์ไลน์หน้าลูกค้า (ไม่มี = จุด)
EVENT_ICON = {"call": "📞", "meeting": "🤝", "line": "💬", "email_out": "✉️", "note": "📝", "wants_call": "🔥", "replied": "↩️",
              "contacted": "📤", "followup": "📤", "audit": "🔎", "deep_audit": "🔎", "ai_check": "🤖", "quote_sent": "📄", "quote_viewed": "👀",
              "quote_accepted": "✅", "payment_claimed": "💸", "paid": "💰", "won": "🎉", "lost": "✖️", "unsubscribed": "⛔", "status": "↔️",
              "next_action": "⏰", "contact_request": "📩", "opened": "👀", "bounced": "⚠️", "deal_value": "฿"}
LINE_AUDITS_PER_USER_PER_DAY = 5
AUDITS_PER_IP_PER_DAY = 5     # กันบอทยิงตรวจเว็บฟรีไม่หยุด (ทุกครั้งเราดึงเว็บจริง ~30 วิ)
AUDITS_PER_ACCOUNT_PER_DAY = 20  # ล็อกอินแล้ว (ลูกค้า/พันธมิตร) นับต่อบัญชีแทนต่อ IP — ไม่แย่งโควตากับคนใช้เน็ตมือถือ IP เดียวกัน · ทีมงานไม่จำกัด
REUSE_AUDIT_HOURS = 24        # โดเมนเดิมภายในเวลานี้ใช้ผลเดิม ไม่ตรวจซ้ำ
# ข้อที่วัดจากข้อมูลในแพลตฟอร์มของเรา (คอนเทนต์ที่เราเผยแพร่ให้ / ปลั๊กอิน WordPress) — เว็บคนนอกยังไม่มี จึงไม่นับและไม่โชว์
PUBLIC_IGNORE = {"freshness", "wp", "sitemap", "connector"}
# sitemap = geo-sitemap.xml และ connector = /geo · llms.txt rewrite คือตัวเชื่อมที่เจอ.AI ติดตั้งให้ลูกค้า — เว็บที่ยังไม่ใช้บริการไม่มีอยู่แล้ว
# จึงไม่ใช่ "ปัญหาของเว็บ" (เคยขึ้นเป็นข้อที่ขวางอันดับแรกในหน้าผลตรวจ/อีเมลทัก ทำให้ลีดเข้าใจผิด) · หน้าลูกค้า/สุขภาพเว็บยังตรวจข้อนี้ตามปกติ
OURS = {"sitemap", "connector"}

# น้ำหนักต่อข้อที่ตก — ข้อที่ทำให้เว็บล่องหนต่อบอทหนักสุด เพราะคือสิ่งที่บริการเราแก้ให้ได้จริง
WEIGHTS = {"csr": 30, "noindex": 30, "indexed": 20, "robots": 15, "ai_bots": 15, "sitemap": 10, "canonical": 10,
           "page_identity": 10, "connector": 8, "orphan": 8, "freshness": 8, "robots_sitemap": 6, "www": 6, "sitemap_domain": 6}
# คำอธิบายให้คนนอกอ่าน — สั้น ไม่มีศัพท์เกินจำเป็น
EXPLAIN = {
    "home": "เข้าหน้าแรกไม่ได้ ตรวจข้ออื่นต่อไม่ได้",
    "csr": "หน้าเว็บสร้างด้วย JavaScript ล้วน บอท AI และ Google ที่ไม่รัน JavaScript จึงไม่เห็นเนื้อหา",
    "noindex": "เว็บสั่งไม่ให้ Google เก็บเข้า index ทั้งที่อยากให้คนหาเจอ",
    "indexed": "หน้าส่วนใหญ่ยังไม่อยู่ใน Google ค้นชื่อเรื่องแล้วไม่เจอ",
    "robots": "ไฟล์ robots.txt กันบอทไว้ Google และ AI เข้าอ่านไม่ได้",
    "ai_bots": "บอทของ ChatGPT Claude และ Perplexity ถูกกันไว้ AI จึงไม่รู้จักเว็บนี้",
    "llms": "ไม่มีไฟล์ llms.txt ที่ช่วยให้ ChatGPT และ AI อื่นอ่านสรุปธุรกิจจากเว็บได้ง่าย",
    "sitemap": "ไม่มี sitemap หรือ sitemap เสีย Google ไม่รู้ว่ามีหน้าไหนบ้าง",
    "robots_sitemap": "robots.txt ไม่ได้บอกที่อยู่ sitemap",
    "canonical": "canonical ชี้ผิด ทุกหน้าบอก Google ว่าเป็นหน้าซ้ำ",
    "page_identity": "ทุก URL ส่งเนื้อหาหน้าแรกออกมาเหมือนกันหมด",
    "connector": "ยังไม่มีหน้า /geo llms.txt และ sitemap สำหรับ AI",
    "orphan": "คอนเทนต์ไม่มีลิงก์จากหน้าอื่นในเว็บ Google ให้น้ำหนักน้อย",
    "freshness": "ไม่มีเนื้อหาใหม่มานาน AI และ Google มองว่าเว็บไม่เคลื่อนไหว",
    "www": "แบบมี www กับไม่มี www ไม่ชี้ที่เดียวกัน คะแนนกระจาย",
    "sitemap_domain": "sitemap อ้าง URL โดเมนอื่น Google ตีตกทั้งไฟล์",
    "wp": "ตัวเชื่อม WordPress ไม่ตอบ",
}


def reusable_for(lead, *, ip: str | None = None, line_user_id: str | None = None) -> bool:
    """ใช้ลีด/ผลตรวจเดิมของโดเมนนี้ให้ผู้ขอคนนี้ได้ไหม — ได้เฉพาะเมื่อเป็นคนเดียวกันแน่ ๆ
    เดิมระบบใช้ลีดล่าสุดของโดเมนให้ใครก็ได้ที่พิมพ์โดเมนเดียวกัน → คนนอกได้ลิงก์รายงาน (และข้อมูลติดต่อ/ผล AI) ของลีดคนอื่น
    · LINE: ต้องเป็น LINE user เดิม
    · เว็บ: IP เดิม + ลีดยังเป็นผู้มาตรวจนิรนาม (ยังไม่ให้ช่องทางติดต่อ ไม่ได้ผูก LINE ไม่ได้ยินยอม)"""
    if not lead:
        return False
    if line_user_id is not None:
        return bool(line_user_id) and (lead["line_user_id"] or "") == line_user_id
    if ip is not None:
        anonymous = not (lead["name"] or lead["email"] or lead["contact"] or lead["line_user_id"] or lead["consent"])
        return bool(ip) and (lead["ip"] or "") == ip and (lead["source"] or "") == "audit" and anonymous
    return False


def normalize_url(raw: str | None) -> str | None:
    """'example.co.th' / 'https://www.example.co.th/path' → 'https://www.example.co.th' (ใช้แค่รากเว็บ) · ไม่ใช่โดเมน → None"""
    s = (raw or "").strip()
    if not s:
        return None
    if not re.match(r"^https?://", s, re.I):
        s = "https://" + s
    try:
        p = urlparse(s)
    except Exception:
        return None
    host = (p.hostname or "").strip().lower()
    if not host or "." not in host or any(ch.isspace() for ch in host) or host.endswith("."):
        return None
    if re.search(r"[^a-z0-9.\-฀-๿]", host):   # ยอมโดเมนไทย (ตัวอักษร ก-๛) และ a-z 0-9 . -
        return None
    if netguard.literal_blocked(host):        # IP ภายใน / localhost / ชื่อในเครือข่ายภายใน — ไม่ใช่เว็บลูกค้า (กัน SSRF)
        return None
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return f"{p.scheme.lower()}://{host}{port}"


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or url).lower()
    return host[4:] if host.startswith("www.") else host


def customer_map() -> dict:
    """โดเมน → แบรนด์ ของลูกค้าที่จ่ายเงินแล้ว: บัญชีไม่ใช่แอดมิน (แบรนด์ของเจอ.AI เอง) และอยู่แผนเสียเงิน
    บัญชีแผนฟรีไม่นับ — มีลีดที่เปิดบัญชีให้ก่อนจ่าย (ยังอยู่ในสายขาย ต้องตามปิดต่อ)"""
    from . import db, billing
    paid = {k for k, p in billing.PLANS.items() if k != "free"}
    tenants, out = {}, {}
    for b in db.list_all_brands():
        tid = b["tenant_id"]
        if tid not in tenants:
            tenants[tid] = db.get_tenant(tid)
        t = tenants[tid]
        if not t or t["is_admin"] or (t["plan"] or "free") not in paid:
            continue
        d = domain_of(b["domain"] or "")
        if d:
            out.setdefault(d, b)
    return out


def customer_brand(domain: str, cmap: dict | None = None):
    """แบรนด์ของลูกค้าที่จ่ายเงินแล้วที่ใช้โดเมนนี้ · ไม่ใช่ลูกค้า = None
    ลูกค้าเดิมที่มาลองตรวจเว็บฟรีกลายเป็นลีดได้ — ห้ามคัด/เสนอขายซ้ำ และหน้าลีดต้องบอกว่าเป็นลูกค้าแล้ว
    cmap = ผลของ customer_map() ที่ดึงไว้แล้ว (หน้าลีดเรียกทีละหลายร้อยแถว)"""
    d = domain_of(domain or "")
    if not d:
        return None
    return (cmap if cmap is not None else customer_map()).get(d)


# ผลถาม AI จริงของลีด (รายงานเต็มชั้น 2 · deep_ai_json) บวกเพิ่มได้สูงสุด 40 คะแนน — เว็บผ่านหมดแต่ AI ไม่แนะนำ = ยังมีงานให้ขาย
AI_POINTS = {"gap": 20, "rival": 12, "uncited": 8}
AI_MIN_ASKED = 5                       # ถามน้อยกว่านี้ยังไม่นับ (สุ่มเกินไป)


def ai_part(ai: dict | None) -> dict | None:
    """คะแนนจากผลถาม AI: ไม่ถูกเอ่ยถึง (gap) · AI แนะนำคู่แข่งแทน (rival) · ถูกเอ่ยชื่อแต่ไม่อ้างลิงก์เว็บ (uncited)
    ไม่มีผล / ยังไม่เสร็จ / ถามน้อยไป = None (คะแนนเหลือแค่ส่วนเว็บเหมือนเดิม)"""
    if not ai or ai.get("state", "done") != "done":
        return None
    asked = int(ai.get("asked") or 0)
    if asked < AI_MIN_ASKED:
        return None
    named = min(asked, int(ai.get("mentioned") or 0))
    cited = min(named, int(ai.get("cited") or 0))
    comp = ai.get("comp_mentions") or {}
    rival, rival_n = max(comp.items(), key=lambda kv: kv[1]) if comp else ("", 0)
    rival_n = min(asked, int(rival_n or 0))
    pts = {"gap": round(AI_POINTS["gap"] * (asked - named) / asked),
           "rival": round(AI_POINTS["rival"] * rival_n / asked),
           "uncited": round(AI_POINTS["uncited"] * (named - cited) / asked)}
    eng = {"chatgpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini", "claude": "Claude"}.get(ai.get("engine"), "AI")   # = deep_audit.ENGINE_LABEL
    why = f"{eng} เอ่ยถึงแบรนด์ {named} จาก {asked} คำถาม" if named else f"{eng} ไม่เอ่ยถึงแบรนด์เลยใน {asked} คำถาม"
    if rival_n > named:
        why += f" แต่แนะนำ {rival} {rival_n} ครั้ง"
    elif named and not cited:
        why += " แต่ไม่ลิงก์ไปที่เว็บ"
    return {"points": sum(pts.values()), "parts": pts, "asked": asked, "named": named, "cited": cited,
            "rival": rival if rival_n else "", "rival_n": rival_n, "why": why}


def score_audit(report: dict, ai: dict | None = None) -> dict:
    """คะแนนโอกาสขาย 0–100 = ส่วนเว็บ (ข้อที่ตกตามน้ำหนัก) + ส่วนผลถาม AI (ถ้ามี · สูงสุด 40) + เหตุผล 3 ข้อแรก
    เข้าเว็บไม่ได้ = 0 (ขายไม่ได้จนกว่าเว็บจะกลับมา) · ai = deep_ai_json ของลีด"""
    checks = [c for c in (report.get("checks") or []) if c.get("key") not in PUBLIC_IGNORE]
    by_key = {c.get("key"): c for c in checks}
    home = by_key.get("home")
    if home and home.get("status") == "fail":
        return {"score": 0, "level": "เข้าเว็บไม่ได้", "reasons": [EXPLAIN["home"]], "n_fail": 1, "n_ok": 0,
                "site": 0, "ai": None}
    fails = sorted([c for c in checks if c.get("status") == "fail"], key=lambda c: -WEIGHTS.get(c.get("key"), 5))
    site = min(100, sum(WEIGHTS.get(c.get("key"), 5) for c in fails))
    a = ai_part(ai)
    score = min(100, site + (a["points"] if a else 0))
    level = "สูง" if score >= 50 else ("กลาง" if score >= 25 else "ต่ำ")
    reasons = [EXPLAIN.get(c.get("key"), c.get("label") or "") for c in fails][:3]
    if a and a["points"] >= 10:                       # ผลถาม AI เป็นเหตุผลที่ขายได้ชัดที่สุด → ขึ้นก่อน
        reasons = [a["why"]] + reasons[:2]
    return {"score": score, "level": level, "reasons": reasons, "n_fail": len(fails),
            "n_ok": sum(1 for c in checks if c.get("status") == "ok"), "n_checked": len(checks), "site": site, "ai": a}


def lead_ai(lead) -> dict | None:
    """ผลถาม AI ของลีด (deep_ai_json) · ไม่มี/อ่านไม่ได้ = None"""
    try:
        raw = lead["deep_ai_json"] if "deep_ai_json" in lead.keys() else None
    except Exception:
        raw = None
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def score_lead(lead) -> dict | None:
    """คะแนนโอกาสของลีดจากผลตรวจเว็บ + ผลถาม AI ที่เก็บไว้ · ยังไม่เคยตรวจ = None"""
    try:
        rep = json.loads(lead["audit_json"]) if lead["audit_json"] else None
    except ValueError:
        rep = None
    return score_audit(rep, lead_ai(lead)) if rep else None


ROBOTS_MISSING = "ไม่มีไฟล์ robots.txt (เปิดแล้วไม่พบ) บอทยังเข้าเว็บได้ แต่ไม่มีป้ายบอกทางไปยังหน้าสำคัญและ sitemap"


def _explain(c: dict) -> str:
    """คำอธิบายข้อที่ตก · robots.txt ที่ไม่มีอยู่ (404/คืน HTML) ไม่ได้กันบอท — ใช้คำอธิบายที่ตรงกับข้อเท็จจริง"""
    d = c.get("detail") or ""
    if c.get("key") == "robots" and ("404" in d or "ไม่มีไฟล์จริง" in d):
        return ROBOTS_MISSING
    return EXPLAIN.get(c.get("key"), "")


def public_summary(report: dict, limit: int = 3) -> list[dict]:
    """ข้อที่ตกเรียงจากหนักไปเบา สำหรับหน้าผลตรวจที่คนนอกอ่าน"""
    fails = sorted([c for c in (report.get("checks") or []) if c.get("status") == "fail" and c.get("key") not in PUBLIC_IGNORE],
                   key=lambda c: -WEIGHTS.get(c.get("key"), 5))
    return [{"key": c.get("key"), "label": c.get("label") or "", "why": _explain(c),
             "detail": c.get("detail") or ""} for c in fails[:limit]]


def parse_import(text: str) -> list[dict]:
    """วางรายชื่อมาเป็นบรรทัด: 'โดเมน, อีเมล, ชื่อ' (คั่นด้วย , ; หรือ tab) — คืนเฉพาะโดเมนที่ใช้ได้ ไม่ซ้ำกัน"""
    out, seen = [], set()
    for line in (text or "").splitlines():
        parts = [p.strip() for p in re.split(r"[,\t;]", line) if p.strip()]
        if not parts:
            continue
        if parts[0].lower() in ("domain", "url", "website", "เว็บ", "โดเมน"):
            continue   # บรรทัดหัวตาราง
        url = normalize_url(parts[0])
        if not url:
            continue
        dom = domain_of(url)
        if dom in seen:
            continue
        seen.add(dom)
        email = next((p for p in parts[1:] if "@" in p), "")
        name = next((p for p in parts[1:] if "@" not in p), "")
        out.append({"url": url, "domain": dom, "email": email.lower(), "name": name[:120]})
    return out


def new_token() -> str:
    return secrets.token_urlsafe(9)


def funnel(rows) -> dict:
    """นับลูกค้าต่อขั้น + อัตราแปลงสะสม (ทักแล้ว → ตอบกลับ → ปิดดีล) จากแถว leads · ขั้นถัดไปนับรวมเป็น 'ถึงขั้นก่อนหน้าแล้ว' ด้วย"""
    n = {k: 0 for k, _ in STATUSES}
    for r in rows:
        n[r["status"]] = n.get(r["status"], 0) + 1
    reached = lambda stage: sum(n.get(k, 0) for k in PIPELINE[PIPELINE.index(stage):])
    contacted, replied, won = reached("contacted"), reached("replied"), n.get("won", 0)
    return {"n": n, "contacted": contacted, "replied": replied, "call": reached("call"), "met": reached("met"), "quoted": reached("quoted"), "won": won,
            "reply_rate": round(replied / contacted * 100) if contacted else None,
            "close_rate": round(won / replied * 100) if replied else None}


def first_url(text: str) -> str | None:
    """ดึงที่อยู่เว็บตัวแรกจากข้อความแชต ('ช่วยตรวจ shop.co.th หน่อย' → 'shop.co.th')"""
    for tok in re.split(r"\s+", text or ""):
        t = tok.strip("()[]<>\"'“”‘’,;!?")
        if not t or "@" in t:
            continue
        if re.match(r"^(https?://)?[\w.\-฀-๿]+\.[a-z฀-๿]{2,}(:\d+)?(/\S*)?$", t, re.I) and normalize_url(t):
            return t
    return None
