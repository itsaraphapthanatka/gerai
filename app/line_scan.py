"""การ์ด LINE OA สำหรับคนที่สแกนเพิ่มเพื่อนเข้ามาตรวจเว็บเอง

1) ต้อนรับ (follow): การ์ด "ช่องกรอกเว็บไซต์" + ปุ่มส่ง
   Flex ของ LINE ใส่ช่องพิมพ์จริงไม่ได้ → ช่องบนการ์ดเป็นปุ่ม postback ที่สั่งเปิดคีย์บอร์ด (inputOption=openKeyboard)
   พร้อมเติม "https://" ไว้ให้ ผู้ใช้พิมพ์ต่อแล้วกดส่งในแชต → ระบบตรวจเดิม (pipeline.line_text → line_site_request)
   LINE รุ่นเก่าที่ไม่รองรับ: กดแล้วไม่มีอะไรเกิด แต่การ์ดบอกไว้ว่าพิมพ์ที่อยู่เว็บส่งในแชตได้เลย
2) รายงาน: ตรวจเสร็จ push การ์ดผลตรวจ + ปุ่ม "ดูรายงานเต็ม" และ "ขอให้ทีมงานช่วยอธิบาย"
3) กดขอให้ทีมงานช่วยอธิบาย → แจ้งผู้ดูแลทุกช่องทาง (pipeline.lead_replied) + ตอบการ์ดรับเรื่อง (reply ไม่นับโควตา)

ความปลอดภัย: ปุ่มขอคำอธิบายใช้ได้เฉพาะ LINE ที่ผูกกับลีดนั้น · การ์ดไม่สัญญาอันดับหรือผลลัพธ์
"""
from __future__ import annotations
import json
import re

from . import agent_line as L, db

HOT = "#FF5A33"                      # ส้มสว่างของแบรนด์ (จุดหน้าโลโก้ / เส้นเน้นบนพื้นเข้ม)
INK2 = "#241C17"                     # พื้นเข้มชั้นรอง (ราง progress / กล่องบนหัวการ์ด)
OPEN = "sc:open"
EXPLAIN = re.compile(r"sc:explain:(\d{1,10})")
EXPLAIN_TEXT = "ขอให้ทีมงานช่วยอธิบายผลตรวจ"


# ---------------------------------------------------------------- ชิ้นส่วน
def _open_keyboard(label: str) -> dict:
    return {"type": "postback", "label": label[:20], "data": OPEN, "inputOption": "openKeyboard", "fillInText": "https://"}


def _bar(width: str, color: str, h: str = "4px") -> dict:
    return L._box("vertical", [{"type": "filler"}], height=h, width=width, cornerRadius="2px", backgroundColor=color)


def _step(n: str, label: str) -> dict:
    return L._box("vertical", [
        L._box("vertical", [L._t(n, "xs", HOT, True, align="center", wrap=False)], width="26px", height="26px", cornerRadius="13px",
               justifyContent="center", backgroundColor="#FFE7DE"),
        L._t(label, "xxs", L.SOFT, align="center", margin="sm")], flex=1, alignItems="center")


def _dots() -> dict:
    return L._box("vertical", [_bar("100%", L.LINE_, "2px")], flex=0, width="18px", justifyContent="center", height="26px")


# ---------------------------------------------------------------- 1) ต้อนรับ
def welcome_card(bot: str = "") -> dict:
    head = L._box("vertical", [
        L._brand("ตรวจเว็บฟรี"),
        L._t("AI แนะนำ", "3xl", L.WHITE, True, margin="xxl", wrap=False, adjustMode="shrink-to-fit"),
        L._box("baseline", [L._t("ธุรกิจคุณ", "3xl", L.WHITE, True, flex=0, wrap=False), L._t("ไหม?", "3xl", HOT, True, flex=0, wrap=False, margin="sm")]),
        _bar("44px", HOT),
        L._t("ใส่เว็บไซต์ของคุณ เราตรวจ 16 จุดที่ทำให้ AI และ Google อ่านเว็บคุณออก แล้วส่งรายงานกลับมาในแชตนี้", "sm", L.FAINT, margin="lg"),
    ], backgroundColor=L.INK, paddingAll="24px", paddingBottom="26px", spacing="sm")
    field = L._box("vertical", [
        L._t("เว็บไซต์ของคุณ", "xs", L.SOFT, True),
        L._box("horizontal", [
            L._t("https://", "md", L.TEXT, True, flex=0, wrap=False),
            L._t("ร้านของคุณ.com", "md", "#B5A79B", flex=1, wrap=False, margin="xs"),
            L._box("vertical", [{"type": "filler"}], width="2px", height="20px", backgroundColor=HOT, flex=0),
        ], alignItems="center", backgroundColor=L.WHITE, cornerRadius="14px", borderWidth="2px", borderColor="#E9DCD0",
            paddingStart="14px", paddingEnd="14px", height="52px", margin="sm", action=_open_keyboard("กรอกเว็บไซต์")),
    ])
    send = L._box("horizontal", [L._t("ส่งตรวจฟรี", "md", L.WHITE, True, flex=0, wrap=False), L._t("→", "md", L.WHITE, True, flex=0, margin="md")],
                  justifyContent="center", alignItems="center", backgroundColor=L.ORANGE, cornerRadius="14px", height="52px", action=_open_keyboard("ส่งตรวจฟรี"))
    steps = L._box("horizontal", [_step("1", "ใส่เว็บไซต์"), _dots(), _step("2", "ตรวจราว 30 วิ"), _dots(), _step("3", "รับรายงานในแชต")],
                   margin="xl", alignItems="flex-start")
    body = L._box("vertical", [field, send, steps,
                               L._t("หรือพิมพ์ที่อยู่เว็บส่งมาในแชตนี้ได้เลย · ไม่มีค่าใช้จ่าย ไม่ต้องสมัคร", "xxs", L.SOFT, align="center", margin="xl")],
                  backgroundColor=L.CREAM, paddingAll="20px", spacing="md")
    return L._flex(f"{bot or 'เจอ.AI'}: AI แนะนำธุรกิจคุณไหม? ใส่เว็บไซต์ของคุณเพื่อตรวจฟรี",
                   {"type": "bubble", "size": "mega", "header": head, "body": body})


def welcome_messages() -> list[dict]:
    from . import line_oa
    bot = line_oa.bot_name()
    return [{"type": "text", "text": f"สวัสดีครับ นี่คือ {bot} 👋 ยินดีที่ได้รู้จักครับ"}, welcome_card(bot)]


# ---------------------------------------------------------------- 2) รายงาน
def _issue(i: int, label: str, why: str) -> dict:
    return L._box("horizontal", [
        L._box("vertical", [L._t(str(i), "xs", L.WHITE, True, align="center", wrap=False)], width="24px", height="24px", cornerRadius="12px",
               justifyContent="center", backgroundColor=L.ORANGE if i == 1 else "#8C7B6E", flex=0),
        # ชื่อข้อตรวจเขียนเป็นสถานะที่ "ผ่าน" (เช่น "เปิดทางบอท AI") → ตัวหนาใช้คำอธิบายปัญหา ชื่อข้อเป็นป้ายเล็กใต้
        L._box("vertical", [L._t(why or label, "sm", L.TEXT, True), *([L._t(f"ข้อตรวจ: {label}", "xxs", L.SOFT)] if why and label else [])], flex=1, spacing="xs"),
    ], spacing="md")


def report_data(lead) -> dict:
    from . import leads, pipeline
    rep = json.loads(lead["audit_json"] or "{}") if lead["audit_json"] else {}
    sc = leads.score_audit(rep)
    down = bool(sc.get("level") == "เข้าเว็บไม่ได้")
    return {"lead_id": lead["id"], "domain": lead["domain"], "ok": sc["n_ok"], "fail": sc["n_fail"], "down": down,
            "issues": [(s["label"], s["why"]) for s in leads.public_summary(rep, 3)], "url": pipeline.result_url(lead, "line"), "meet": __import__("app.meet", fromlist=["ready_for"]).ready_for(lead)}


def report_card(d: dict, sample: bool = False) -> dict:
    total = d["ok"] + d["fail"]
    head = [L._brand("ผลตรวจเว็บ"), L._t(d["domain"], "md", L.FAINT, margin="xl", maxLines=2)]
    if d["down"]:
        head += [L._t("เปิดเว็บไม่ได้", "3xl", L.WHITE, True, margin="sm"), _bar("44px", HOT),
                 L._t("ตอนตรวจ เราเข้าหน้าแรกของเว็บนี้ไม่ได้ AI และ Google ก็จะอ่านไม่ได้เช่นกัน", "sm", L.FAINT, margin="lg")]
    else:
        pct = round(d["ok"] * 100 / total) if total else 0
        head += [L._box("baseline", [L._t(str(d["ok"]), "5xl", L.WHITE, True, flex=0, wrap=False), L._t(f"/{total}", "xl", L.FAINT, True, flex=0, wrap=False),
                                     L._t("ข้อผ่าน", "sm", L.FAINT, flex=0, margin="md", wrap=False)], margin="sm"),
                 L._box("vertical", [_bar(f"{max(pct, 2)}%", HOT, "8px")], height="8px", cornerRadius="4px", backgroundColor=INK2, margin="md"),
                 L._box("horizontal", [L._box("vertical", [L._t(f"ต้องแก้ {d['fail']} ข้อ" if d["fail"] else "ผ่านครบทุกข้อ", "xs", L.WHITE, True, wrap=False)],
                                              backgroundColor=L.ORANGE if d["fail"] else "#14734A", cornerRadius="20px", paddingTop="4px", paddingBottom="4px",
                                              paddingStart="12px", paddingEnd="12px", flex=0)], margin="lg")]
    body = [L._t("ข้อความทดสอบ · ชื่อและผลตรวจเป็นตัวอย่างสมมติ", "xs", L.SOFT, align="center")] if sample else []
    if d["issues"] and not d["down"]:
        body.append(L._box("vertical", [L._t("เรื่องที่ควรแก้ก่อน", "sm", L.TEXT, True),
                                        *[_issue(i + 1, lb, why) for i, (lb, why) in enumerate(d["issues"])]],
                           backgroundColor=L.WHITE, cornerRadius="16px", paddingAll="16px", spacing="lg", borderWidth="1px", borderColor=L.LINE_))
    elif not d["down"]:
        body.append(L._box("vertical", [L._t("พื้นฐานเว็บผ่านครบ", "sm", "#14734A", True),
                                        L._t("ขั้นต่อไปคือดูว่า AI เอ่ยถึงธุรกิจคุณจริงไหม ทีมงานช่วยอธิบายได้", "xs", L.TEXT)],
                           backgroundColor="#E8F6EE", cornerRadius="16px", paddingAll="16px", spacing="sm"))
    body.append(L._t("ตรวจจากหน้าเว็บสาธารณะ ณ เวลาที่ตรวจ ไม่ใช่การรับประกันอันดับหรือผลลัพธ์", "xxs", L.SOFT, align="center"))
    foot = L._box("vertical", [
        L._btn("ดูรายงานเต็ม", L._uri("ดูรายงานเต็ม", d["url"]), True),
        L._box("horizontal", [L._t("นัดทีมช่วยอ่านรายงาน", "sm", L.ORANGE, True, flex=0, wrap=False)], justifyContent="center", alignItems="center",
               backgroundColor="#FFF0EA", cornerRadius="12px", paddingTop="11px", paddingBottom="11px",
               action={"type": "postback", "label": "นัดคุย 30 นาที", "data": f"mt:pick:{d['lead_id']}", "displayText": "นัดทีมช่วยอ่านรายงาน"}) if d.get("meet") else
        L._box("horizontal", [L._t("ขอให้ทีมงานช่วยอธิบาย", "sm", L.ORANGE, True, flex=0, wrap=False)], justifyContent="center", alignItems="center",
               backgroundColor="#FFF0EA", cornerRadius="12px", paddingTop="11px", paddingBottom="11px",
               action={"type": "postback", "label": "ขอทีมงานช่วยอธิบาย", "data": f"sc:explain:{d['lead_id']}", "displayText": EXPLAIN_TEXT}),
    ], spacing="sm", paddingAll="16px", paddingTop="4px", backgroundColor=L.CREAM)
    alt = (f"ผลตรวจ {d['domain']}: " + ("เปิดเว็บไม่ได้" if d["down"] else f"ผ่าน {d['ok']} จาก {total} ข้อ ต้องแก้ {d['fail']} ข้อ"))
    return L._flex(("[ทดสอบ] " if sample else "") + alt, {
        "type": "bubble", "size": "mega",
        "header": L._box("vertical", head, backgroundColor=L.INK, paddingAll="24px", spacing="xs"),
        "body": L._box("vertical", body, spacing="md", paddingAll="16px", backgroundColor=L.CREAM),
        "footer": foot})


def report_messages(lead) -> list[dict]:
    return [report_card(report_data(lead))]


# ---------------------------------------------------------------- 3) ขอให้ทีมงานช่วยอธิบาย
def got_it_card(domain: str) -> dict:
    return L._flex(f"รับเรื่องแล้ว ทีมงานจะทักกลับเพื่ออธิบายผลตรวจ {domain}", {"type": "bubble", "size": "kilo", "body": L._box("vertical", [
        L._box("horizontal", [L._box("vertical", [L._t("✓", "md", L.WHITE, True, align="center", wrap=False)], width="32px", height="32px", cornerRadius="16px",
                                     justifyContent="center", backgroundColor="#14734A", flex=0),
                              L._t("รับเรื่องแล้วครับ", "lg", L.TEXT, True, flex=1)], alignItems="center", spacing="md"),
        L._t(f"ทีมงานจะทักกลับในแชตนี้ เพื่ออธิบายผลตรวจ {domain} ให้ฟังทีละข้อ", "sm", L.TEXT, margin="lg"),
        L._t("สะดวกคุยช่วงไหน พิมพ์บอกไว้ได้เลย", "xs", L.SOFT, margin="md"),
    ], paddingAll="20px", backgroundColor=L.WHITE)})


def postback(user_id: str, data: str, reply_token: str | None) -> str:
    from . import line_oa, pipeline
    if data == OPEN:
        return "scan_open"                                   # LINE เปิดคีย์บอร์ดให้เองแล้ว ไม่ต้องตอบ
    m = EXPLAIN.fullmatch(data or "")
    lead = db.get_lead(int(m.group(1))) if m else None
    if not lead or not user_id or lead["line_user_id"] != user_id:
        return "postback_ignored"
    if not lead["consent"]:
        db.update_lead(lead["id"], consent=1, contact=lead["contact"] or "LINE")
    pipeline.lead_replied(db.get_lead(lead["id"]), EXPLAIN_TEXT, via="LINE")   # แจ้งผู้ดูแล: กระดิ่ง · LINE เจ้าของ/ทีม · อีเมล (กดซ้ำไม่แจ้งซ้ำ)
    line_oa.reply_messages(reply_token, [got_it_card(lead["domain"])])
    return "scan_explain"


# ---------------------------------------------------------------- ตัวอย่างให้เจ้าของ
def samples() -> list[dict]:
    """3 การ์ดหน้าตาเหมือนจริง · ปุ่มไม่แตะลีดจริง"""
    from . import leads, success
    u = f"{success._base()}/admin/settings"
    rep = report_card({"lead_id": 0, "domain": "clinic-example.com", "ok": 11, "fail": 5, "down": False, "url": u,
                       "issues": [(lb, leads.EXPLAIN[k]) for k, lb in (("ai_bots", "เปิดทางบอท AI"), ("canonical", "canonical ชี้ที่ตัวเอง"),
                                                                       ("robots_sitemap", "robots.txt ชี้ sitemap"))]}, sample=True)
    return [welcome_card(), rep, got_it_card("clinic-example.com")]


def send_samples() -> str:
    from . import line_oa
    if not line_oa.config():
        return "ยังไม่ได้เชื่อม LINE OA (ใส่ Channel access token ก่อน)"
    if not line_oa.owner_id():
        return "ยังไม่ได้ผูก LINE ของเจ้าของ"
    ok = line_oa.push_messages(line_oa.owner_id(), samples())
    return ("ส่งการ์ดตัวอย่าง 3 ใบเข้า LINE เจ้าของแล้ว (ต้อนรับ · รายงาน · รับเรื่อง)" + (" · ปุ่มในแชตไม่ทำงานบน sandbox" if line_oa.send_only() else "")) if ok \
        else "ส่ง LINE ไม่ได้ เช็ก Channel access token และโควตาข้อความ แล้วลองใหม่"
