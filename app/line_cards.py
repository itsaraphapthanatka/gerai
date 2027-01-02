"""ชุดการ์ด LINE กลางของทั้งระบบ — ทุกข้อความที่ส่งเข้า LINE OA หยิบแม่แบบจากที่นี่ (แผนข้อความ LINE OA รอบ 1)

T1 event    แจ้งเหตุการณ์      T2 metric   ตัวเลขเด่น         T3 ticket   ตั๋วนัดหมาย      T4 money   เอกสารเงิน
T5 progress ความคืบหน้า       T6 summary  สรุปรายการ        T7 result   ยืนยันผล          T8 invite  ชวนเริ่ม

กติการ่วม: หัวดำ + จุดแบรนด์ + ป้ายประเภท + แถบสีตามโทน · ค่าหลักตัวใหญ่ 1 อย่าง · รายละเอียดไม่เกิน 4 แถว · ปุ่มหลัก 1 ปุ่มรองไม่เกิน 2
โทน: ส้ม = มีสิ่งที่ต้องทำต่อ · เขียว = เงินเข้า/สำเร็จ · น้ำเงิน = นัดหมายและข้อมูล · แดง = ปัญหาต้องรีบแก้ · ม่วง = เรื่องภายในทีมขาย
altText = "[ป้าย] เรื่อง · ค่าที่สำคัญ" ให้อ่านรู้เรื่องจากแถบแจ้งเตือนโดยไม่เปิดการ์ด
"""
from __future__ import annotations
import datetime as dt
import re

from . import appointments as AP

# สีตามแบรนด์ · ตัวหนังสือบนพื้นสีทุกคู่อ่านออก (อย่างน้อย 4.5:1)
INK, ORANGE, CREAM, LINE_ = "#16110E", "#D63C14", "#FBF6F1", "#EDE4DB"
TEXT, SOFT, WHITE, FAINT = "#1F1813", "#75685D", "#FFFFFF", "#B9ABA0"
TONES = {"orange": ("#D63C14", "#FFF0EA"), "green": ("#14734A", "#E8F6EE"), "blue": ("#1F5FBF", "#EAF2FD"), "red": ("#B3261E", "#FDECEA"), "plum": ("#7A3E9D", "#F5ECFA")}
BARS = {"orange": "#FF5A33", "green": "#3CCB87", "blue": "#6AA5FF", "red": "#FF6B61", "plum": "#C58BE8"}      # แถบสีบนหัวดำ
MAX_ROWS, MAX_ITEMS = 4, 5


# ---------------------------------------------------------------- รูปแบบไทย
def baht(n) -> str:
    v = float(n)
    return f"฿{v:,.0f}" if v == int(v) else f"฿{v:,.2f}"


def day(d) -> str:
    return f"{AP.WEEKDAY_TH[d.weekday()]} {d.day} {AP.MONTH_TH[d.month - 1]}"


def when(t: dt.datetime) -> str:
    return f"{day(t)} {t:%H:%M}"


# ---------------------------------------------------------------- ชิ้นส่วน
def _t(text, size="sm", color=TEXT, bold=False, **k) -> dict:
    return {"type": "text", "text": str(text) or " ", "size": size, "color": color, "wrap": True, **({"weight": "bold"} if bold else {}), **k}


def _box(layout: str, contents: list, **k) -> dict:
    return {"type": "box", "layout": layout, "contents": contents, **k}


def _uri(label: str, url: str) -> dict:
    return {"type": "uri", "label": label[:20], "uri": url}


def _pb(label: str, data: str) -> dict:
    return {"type": "postback", "label": label[:20], "data": data, "displayText": label}


def _btn(label: str, action: dict, main: bool = False, color: str = ORANGE) -> dict:
    return _box("vertical", [_t(label, "sm", WHITE if main else TEXT, True, align="center", wrap=False, adjustMode="shrink-to-fit")], action=action,
                cornerRadius="12px", paddingTop="11px", paddingBottom="11px", paddingStart="6px", paddingEnd="6px", flex=1,
                **({"backgroundColor": color} if main else {"backgroundColor": WHITE, "borderWidth": "1px", "borderColor": "#DCCFC3"}))


def _pill(text: str, tone: str) -> dict:
    fg, bg = TONES[tone]
    return _box("vertical", [_t(text, "xs", fg, True, wrap=False)], backgroundColor=bg, cornerRadius="20px", paddingTop="4px", paddingBottom="4px",
                paddingStart="10px", paddingEnd="10px", flex=0)


def _steps(labels: list[str], at: int, color: str, done: set[int] | None = None) -> dict:
    """แถบขั้น: ทำแล้ว = ✓ · ขั้นนี้ = วงใหญ่ · ที่เหลือ = จาง · done = ลำดับที่ทำจริง (ไม่ใส่ = ทุกขั้นก่อนหน้า)"""
    ticked = set(range(at)) if done is None else done
    cells = []
    for i, lb in enumerate(labels):
        on, ok = i == at, i in ticked and i != at
        size = "26px" if on else "20px"
        dot = _box("vertical", [_t("✓" if ok else lb, "xxs", WHITE if on or ok else SOFT, True, align="center", wrap=False)], width=size, height=size, cornerRadius="13px",
                   justifyContent="center", backgroundColor=color if on else "#8C7B6E" if ok else LINE_)
        cells.append(dot)
        if i < len(labels) - 1:
            cells.append(_box("vertical", [_box("vertical", [{"type": "filler"}], height="3px", cornerRadius="2px", backgroundColor=FAINT if i < at else LINE_)], flex=1, justifyContent="center"))
    return _box("horizontal", cells, alignItems="center", spacing="xs")


def _brand(right: str, on_color: bool = False) -> dict:
    return _box("horizontal", [_box("vertical", [{"type": "filler"}], width="8px", height="8px", cornerRadius="4px", backgroundColor=WHITE if on_color else "#FF5A33", flex=0),
                               _t("เจอ.AI", "sm", WHITE, True, flex=0, wrap=False), _t(right, "xs", WHITE if on_color else FAINT, align="end", wrap=False)], alignItems="center", spacing="sm")


def _flex(alt: str, bubble: dict) -> dict:
    return {"type": "flex", "altText": alt[:390], "contents": bubble}


def header(tag: str, title: str, tone: str = "orange", above: str = "", extra: list[dict] | None = None) -> dict:
    """หัวดำมาตรฐาน · above = บรรทัดเล็กเหนือหัวข้อ · extra = ของที่วางใต้แถบสี"""
    rows = [_brand(tag)]
    if above:
        rows.append(_t(above, "sm", FAINT, margin="lg", maxLines=2))
    rows += [_t(title, "xl" if len(title) <= 60 else "lg", WHITE, True, margin="sm" if above else "lg"),
             _box("vertical", [{"type": "filler"}], height="4px", width="44px", cornerRadius="2px", backgroundColor=BARS[tone], margin="md")]
    return _box("vertical", rows + (extra or []), backgroundColor=INK, paddingAll="20px")


def footer(buttons: list[dict] | None, bg: str = WHITE) -> dict | None:
    if not buttons:
        return None
    return _box("horizontal" if len(buttons) < 3 else "vertical", buttons[:3], spacing="sm", paddingStart="20px", paddingEnd="20px", paddingBottom="20px", paddingTop="0px", backgroundColor=bg)


def row(label: str, value: str, color: str = TEXT) -> dict:
    """แถว "ป้าย : ค่า" """
    return _box("horizontal", [_t(label, "sm", SOFT, flex=4), _t(value, "sm", color, True, flex=7, align="end")], spacing="md")


def rows_box(rows: list[tuple[str, str]]) -> list[dict]:
    return [row(k, v) for k, v in rows[:MAX_ROWS] if v]


def rule() -> dict:
    return {"type": "separator", "color": LINE_, "margin": "lg"}


def hero(tone: str, big: str, sub: str = "", size: str = "xxl", above: str = "") -> dict:
    """กล่องค่าหลัก 1 อย่างตัวใหญ่ พื้นสีอ่อนตามโทน"""
    fg, bg = TONES[tone]
    return _box("vertical", ([_t(above, "xs", fg, True)] if above else []) + [_t(big, size, fg, True, adjustMode="shrink-to-fit", wrap=False) if len(big) <= 18 else _t(big, "xl", fg, True)]
                + ([_t(sub, "sm", TEXT)] if sub else []), backgroundColor=bg, cornerRadius="14px", paddingAll="16px", spacing="xs")


def stat_row(stats: list[tuple[str, object]]) -> dict:
    """กล่องสถิติบนหัวการ์ด (ไม่เกิน 4 ช่อง)"""
    return _box("horizontal", [_box("vertical", [_t(v, "xxl", WHITE, True, align="center", wrap=False, adjustMode="shrink-to-fit"), _t(k, "xs", FAINT, align="center", wrap=False, adjustMode="shrink-to-fit")],
                                    flex=1, backgroundColor="#2A211B", cornerRadius="12px", paddingTop="8px", paddingBottom="10px", paddingStart="4px", paddingEnd="4px") for k, v in stats[:4]], spacing="sm", margin="lg")


def open_url(url: str) -> str:
    """เปิดเว็บนอก LINE (เบราว์เซอร์ที่ล็อกอินไว้) · ใส่ก่อน # เสมอ"""
    base, _, frag = url.partition("#")
    return base + ("&" if "?" in base else "?") + "openExternalBrowser=1" + (f"#{frag}" if frag else "")


def btn_url(label: str, url: str, main: bool = False, tone: str = "orange") -> dict:
    return _btn(label, _uri(label, url), main, TONES[tone][0])


def alt(tag: str, *parts: str) -> str:
    return f"[{tag}] " + " · ".join(x for x in parts if x)


def _bubble(text: str, head: dict | None, body: list[dict], buttons: list[dict] | None, size: str = "mega", bg: str = WHITE, image: dict | None = None) -> dict:
    b = {"type": "bubble", "size": size}
    if head:
        b["header"] = head
    if image:
        b["hero"] = image
    b["body"] = _box("vertical", body or [_t(text)], spacing="md", paddingAll="20px", backgroundColor=bg)
    f = footer(buttons, bg)
    if f:
        b["footer"] = f
    return _flex(text, b)


def base_card(text: str, *, title: str, tag: str = "แจ้งเตือน", tone: str = "orange", who: str = "", big: str = "", sub: str = "", body: str = "", buttons: list[dict] | None = None,
              steps: tuple[list[str], int, str] | None = None) -> dict:
    """การ์ดเรื่องด่วนของตัวแทน: หัวดำ → ชื่อดีล/เวลาตัวใหญ่ → รายละเอียด → ปุ่ม · text = ข้อความบนแถบแจ้งเตือนของมือถือ"""
    rows = []
    if who:
        rows.append(_t(who, "lg", TEXT, True))
    if big:
        rows.append(hero(tone, big, sub))
    elif sub:
        rows.append(_t(sub, "sm", SOFT))
    if steps:
        labels, at, cap = steps
        rows.append(_box("vertical", [_steps([str(i + 1) for i in range(len(labels))], at, TONES[tone][0]), _t(cap, "xs", SOFT)], spacing="sm", margin="lg"))
    if body:
        rows.append(_t(body, "sm", TEXT))
    return _bubble(text, header(tag, title, tone), rows, buttons)


# ---------------------------------------------------------------- T1 แจ้งเหตุการณ์
def event(tag: str, title: str, *, tone: str = "orange", who: str = "", big: str = "", big_sub: str = "", rows: list[tuple[str, str]] | None = None, body: str = "",
          buttons: list[dict] | None = None, text: str = "") -> dict:
    out = ([_t(who, "lg", TEXT, True)] if who else []) + ([hero(tone, big, big_sub)] if big else []) + ([_t(body, "sm", TEXT)] if body else [])
    kv = rows_box(rows or [])
    if kv and out:
        out.append(rule())
    return _bubble(text or alt(tag, title, who or big), header(tag, title, tone), out + kv or [_t(title)], buttons)


# ---------------------------------------------------------------- T2 ตัวเลขเด่น
def metric(tag: str, title: str, value: str, *, of: str = "", unit: str = "", pct: int | None = None, tone: str = "orange", points: list[str] | None = None, note: str = "",
           buttons: list[dict] | None = None, text: str = "") -> dict:
    extra = [_box("baseline", [_t(value, "5xl", WHITE, True, flex=0, wrap=False)] + ([_t(of, "xl", FAINT, True, flex=0, wrap=False)] if of else [])
                  + ([_t(unit, "sm", FAINT, flex=0, margin="md", wrap=False)] if unit else []), margin="md")]
    if pct is not None:
        w = max(2, min(100, int(pct)))
        extra.append(_box("vertical", [_box("vertical", [{"type": "filler"}], height="8px", width=f"{w}%", cornerRadius="4px", backgroundColor=BARS[tone])], height="8px", cornerRadius="4px",
                          backgroundColor="#2A211B", margin="md"))
    fg = TONES[tone][0]
    pts = [_box("horizontal", [_box("vertical", [_t(str(i + 1), "xs", WHITE, True, align="center", wrap=False)], width="24px", height="24px", cornerRadius="12px", justifyContent="center",
                                    backgroundColor=fg if i == 0 else "#8C7B6E", flex=0), _t(x, "sm", TEXT, flex=1)], spacing="md") for i, x in enumerate((points or [])[:MAX_ROWS])]
    body = ([_box("vertical", pts, spacing="lg", backgroundColor=WHITE, cornerRadius="16px", paddingAll="16px", borderWidth="1px", borderColor=LINE_)] if pts else []) + ([_t(note, "xs", SOFT)] if note else [])
    return _bubble(text or alt(tag, title, f"{value}{of} {unit}".strip()), header(tag, title, tone, extra=extra), body or [_t(title)], buttons, bg=CREAM)


# ---------------------------------------------------------------- T3 ตั๋วนัดหมาย
def ticket(tag: str, title: str, start: dt.datetime, *, minutes: int = 30, rows: list[tuple[str, str]] | None = None, note: str = "", tone: str = "blue", buttons: list[dict] | None = None,
           text: str = "") -> dict:
    fg, bg = TONES[tone]
    box = _box("vertical", [_t(day(start), "md", fg, True), _t(f"{start:%H:%M} น.", "3xl", fg, True, wrap=False), _t(f"{minutes} นาที · เวลาไทย", "xs", TEXT)], backgroundColor=bg, cornerRadius="14px",
               paddingAll="16px", spacing="xs")
    return _bubble(text or alt(tag, title, when(start)), header(tag, title, tone), [box, *rows_box(rows or []), *([_t(note, "xs", SOFT)] if note else [])], buttons)


# ---------------------------------------------------------------- T4 เอกสารเงิน
def money(tag: str, title: str, amount, *, label: str = "ยอดที่ต้องชำระ", due: str = "", rows: list[tuple[str, str]] | None = None, note: str = "", tone: str = "orange",
          buttons: list[dict] | None = None, text: str = "", points: list[str] | None = None, image: str = "") -> dict:
    """points = รายการที่ได้ (ไม่เกิน 3) · image = ภาพ QR วางใต้ยอด"""
    kv = rows_box(rows or [])
    if points:
        kv += [rule(), _box("vertical", [_t("สิ่งที่ได้", "xs", SOFT, True), *[_box("horizontal", [_t("✓", "sm", TONES["green"][0], True, flex=0), _t(x, "sm", TEXT, flex=1, maxLines=2)], spacing="md") for x in points[:3]]],
                            spacing="sm", margin="lg")]
    return _bubble(text or alt(tag, title, baht(amount), due), header(tag, title, tone), [hero(tone, baht(amount), due, "3xl", label), *([{"type": "image", "url": image, "size": "full", "aspectRatio": "1:1", "aspectMode": "fit"}] if image else []), *([rule()] if kv else []), *kv, *([_t(note, "xs", SOFT)] if note else [])], buttons)


# ---------------------------------------------------------------- T5 ความคืบหน้า
def progress(tag: str, title: str, steps: list[str], at: int, *, who: str = "", task: str = "", rows: list[tuple[str, str]] | None = None, tone: str = "orange", buttons: list[dict] | None = None,
             text: str = "") -> dict:
    """steps 4–5 ขั้น · at = ลำดับขั้นปัจจุบัน (0 = ขั้นแรก · len = เสร็จครบ)"""
    steps, fg = steps[:5], TONES[tone][0]
    at = max(0, min(at, len(steps)))
    now = "ครบทุกขั้นแล้ว" if at == len(steps) else f"ขั้นที่ {at + 1} จาก {len(steps)}: {steps[at]}"
    body = ([_t(who, "lg", TEXT, True)] if who else []) + [_steps([str(i + 1) for i in range(len(steps))], at, fg), _t(now, "sm", fg, True)]
    if task:
        body.append(_box("vertical", [_t("สิ่งที่ต้องทำตอนนี้", "xs", SOFT, True), _t(task, "sm", TEXT)], backgroundColor=TONES[tone][1], cornerRadius="14px", paddingAll="14px", spacing="xs"))
    return _bubble(text or alt(tag, title, now), header(tag, title, tone), body + rows_box(rows or []), buttons)


# ---------------------------------------------------------------- T6 สรุปรายการ
def summary(tag: str, title: str, *, stats: list[tuple[str, object]] | None = None, items: list[dict] | None = None, more: dict | None = None, tone: str = "orange", empty: str = "",
            text: str = "") -> dict:
    """items = [{"title", "sub", "pill", "tone", "buttons"}] แสดงไม่เกิน 5 · more = {"label", "url"} ปุ่มดูทั้งหมด"""
    items = items or []
    body = []
    for x in items[:MAX_ITEMS]:
        inner = ([_box("horizontal", [_pill(x["pill"], x.get("tone", tone))])] if x.get("pill") else []) + [_t(x["title"], "md", TEXT, True, maxLines=2)] + ([_t(x["sub"], "xs", SOFT, maxLines=3)] if x.get("sub") else [])
        if x.get("buttons"):
            inner.append(_box("horizontal", x["buttons"][:2], spacing="sm", margin="lg"))
        body.append(_box("vertical", inner, backgroundColor=WHITE, cornerRadius="16px", paddingAll="16px", spacing="xs", borderWidth="1px", borderColor=LINE_))
    if not body:
        body.append(_t(empty or "ไม่มีเรื่องค้าง", "sm", TEXT, align="center"))
    b = {"type": "bubble", "size": "giga", "header": header(tag, title, tone, extra=[stat_row(stats)] if stats else None),
         "body": _box("vertical", body, spacing="md", paddingAll="14px", backgroundColor=CREAM)}
    if more:
        left = len(items) - MAX_ITEMS
        b["footer"] = _box("vertical", [_t((f"ดูอีก {left} เรื่อง" if left > 0 else more["label"]) + "  ›", "sm", ORANGE, True, align="center")], action=_uri(more["label"], more["url"]), paddingAll="16px",
                           backgroundColor=CREAM)
    return _flex(text or alt(tag, title, " · ".join(f"{k} {v}" for k, v in (stats or []))), b)


# ---------------------------------------------------------------- T7 ยืนยันผล
def result(title: str, text: str, tone: str = "green", extra: list[dict] | None = None, mark: str = "") -> dict:
    """การ์ดเล็ก: วงกลม ✓ หรือ ! + ประโยคเดียว"""
    fg, bg = TONES[tone]
    dot = _box("vertical", [_t(mark or ("✓" if tone == "green" else "!"), "lg", WHITE, True, align="center", wrap=False)], width="36px", height="36px", cornerRadius="18px", backgroundColor=fg,
               justifyContent="center", flex=0)
    return _flex(f"{title} {text}".strip(), {"type": "bubble", "size": "mega", "body": _box("vertical", [
        _box("horizontal", [dot, _box("vertical", [_t(title, "md", TEXT, True)] + ([_t(text, "sm", "#5E5249")] if text else []), spacing="xs")], spacing="md", alignItems="center"), *(extra or [])],
        paddingAll="18px", backgroundColor=bg)})


# ---------------------------------------------------------------- T8 ชวนเริ่ม
def static_image(name: str) -> str:
    """ภาพใน /static/line · LINE รับเฉพาะ https → เครื่องพัฒนาที่เป็น http ไม่ใส่ภาพ"""
    from . import site_url
    base = site_url.base().rstrip("/")
    return f"{base}/static/line/{name}" if base.startswith("https://") else ""


def invite(tag: str, title: str, steps: list[str], *, lead: str = "", image: str = "", note: str = "", tone: str = "orange", buttons: list[dict] | None = None, text: str = "") -> dict:
    """image = ชื่อไฟล์ใน static/line (20:11) · ไม่มีภาพก็ใช้ได้"""
    url = static_image(image) if image else ""
    img = {"type": "image", "url": url, "size": "full", "aspectRatio": "20:11", "aspectMode": "cover"} if url else None
    rows = [_box("horizontal", [_box("vertical", [_t(str(i + 1), "xs", WHITE, True, align="center", wrap=False)], width="24px", height="24px", cornerRadius="12px", justifyContent="center",
                                     backgroundColor=TONES[tone][0], flex=0), _t(x, "sm", TEXT, flex=1)], spacing="md", alignItems="center") for i, x in enumerate(steps[:3])]
    head = header(tag, title, tone, extra=[_t(lead, "sm", FAINT, margin="md")] if lead else None)
    return _bubble(text or alt(tag, title), head, rows + ([_t(note, "xs", SOFT, margin="lg")] if note else []), buttons, bg=CREAM, image=img)


# ---------------------------------------------------------------- แจ้งเตือนแอดมิน/ทีม: ข้อความเดิม → การ์ด T1
# อีโมจินำหน้าของข้อความเดิม = ประเภทเรื่อง (ผู้เรียกทุกจุดไม่ต้องแก้) · คำในข้อความชนะอีโมจิ
_WORDS = [(re.compile(r"ต่ออายุ"), "ต่ออายุ", "blue"), (re.compile(r"ค้างชำระ|เก็บเงิน.{0,12}ไม่สำเร็จ|ระงับบริการ"), "ค้างชำระ", "red"), (re.compile(r"หยุดติดต่อ|ยกเลิกการสมัคร"), "ลูกค้าหยุด", "red")]
_EMOJI = {"💳": ("การเงิน", "green"), "✅": ("ตกลงแล้ว", "green"), "↩": ("คืนเงิน", "red"), "⛔": ("ด่วน", "red"), "⚠": ("ต้องดู", "red"), "🔥": ("ลูกค้าอยากคุย", "orange"),
          "💬": ("ข้อความลูกค้า", "orange"), "📥": ("อีเมลตอบกลับ", "orange"), "📩": ("ขอนัดคุย", "orange"), "🎯": ("ลีดใหม่", "orange"), "👤": ("ลูกค้าเดิม", "orange"), "📋": ("ขอแผน", "orange"),
          "📞": ("ขอให้โทร", "orange"), "📅": ("นัดหมาย", "blue"), "⏰": ("ถึงกำหนด", "orange"), "⏳": ("งานค้าง", "orange"), "📈": ("ข้อมูล", "blue"), "🧪": ("ผลทดลอง", "blue"),
          "🙋": ("ตัวแทน", "plum"), "🧑": ("ตัวแทน", "plum"), "🧾": ("ใบเสนอราคา", "plum"), "📦": ("ส่งต่องาน", "plum"), "🤝": ("พันธมิตร", "plum")}
_LINKS = [("/admin/leads/", "เปิดลีด"), ("/admin/accounting", "เปิดบัญชี"), ("/admin/payments", "เปิดการชำระเงิน"), ("/admin/decisions", "เปิดการตัดสินใจ"), ("/admin/sales-agents", "เปิดหน้าตัวแทน"),
          ("/admin/partners", "เปิดหน้าพันธมิตร"), ("/admin/delivery", "เปิดงานส่งมอบ"), ("/admin/tasks", "ดูงานทั้งหมด"), ("/admin/deals", "เปิดหน้าดีล"), ("/brands/", "เปิดแบรนด์")]


def classify(message: str) -> tuple[str, str, str]:
    """(ป้าย, โทน, ข้อความที่ตัดอีโมจินำหน้าออก)"""
    m = re.match(r"[^\w\s\"'(\[]+\s*", message or "")
    rest = (message[m.end():] if m else message or "").strip()
    tag, tone = next((v for k, v in _EMOJI.items() if m and k in m[0]), ("แจ้งเตือน", "orange"))
    for rx, t, c in _WORDS:
        if rx.search(rest):
            return t, c, rest
    return tag, tone, rest


def alert(message: str, url: str = "") -> dict:
    """ข้อความแจ้งเตือนเดิม "หัวข้อ — รายละเอียด · รายละเอียด" → การ์ด T1 · ไม่ตัดเนื้อหาทิ้ง"""
    tag, tone, rest = classify(message)
    cut = re.search(r"\s—\s|:\s|\n|\s·\s", rest)
    title, body = (rest[:cut.start()].strip(), rest[cut.end():].strip()) if cut and cut.start() >= 4 else (rest, "")
    if len(title) > 120:
        k = title.rfind(" ", 0, 110)
        k = k if k > 40 else 110
        title, body = title[:k] + "…", "…" + title[k:].strip() + (("\n" + body) if body else "")
    parts = [x.strip() for x in re.split(r"\s·\s|\n+", body) if x.strip()]
    if len(parts) > MAX_ROWS + 1:
        parts = parts[:MAX_ROWS] + [" · ".join(parts[MAX_ROWS:])]
    sums = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*บาท", rest)
    out = [hero(tone, baht(sums[0].replace(",", "")))] if len(sums) == 1 else []
    out += [_t(x, "md" if i == 0 and len(x) <= 60 else "sm", TEXT if i == 0 else SOFT, i == 0 and len(x) <= 60) for i, x in enumerate(parts)]
    if out and len(sums) == 1:                                                # ยอดอยู่ในกล่องใหญ่แล้ว ไม่พูดซ้ำในหัวข้อ
        title = re.sub(r"\s*" + re.escape(sums[0]) + r"\s*บาท", "", title).strip() or title
    dom = re.match(r"([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+)\s+(?=\S)", title)        # ขึ้นต้นด้วยชื่อเว็บ → บรรทัดเล็กเหนือหัวข้อ หัวข้อเหลือเรื่องที่เกิด
    above, title = (dom[1], title[dom.end():]) if dom else ("", title)
    label = next((v for k, v in _LINKS if k in url), "เปิดดู")
    return _bubble(alt(tag, rest), header(tag, title or tag, tone, above), out or [_t("แตะปุ่มด้านล่างเพื่อดูรายละเอียด" if url else rest, "sm", SOFT)],
                   [btn_url(label, open_url(url), True, tone if tone in ("red", "blue") else "orange")] if url else None)


def sandboxed(m: dict) -> dict:
    """เครื่องทดสอบ: ติดป้ายไว้ที่แถบแจ้งเตือน ไม่ให้สับสนกับของจริง"""
    return {**m, "altText": ("[sandbox] " + m["altText"])[:390]} if m.get("type") == "flex" else {**m, "text": "[sandbox] " + m["text"]} if m.get("type") == "text" else m


# ---------------------------------------------------------------- แกลเลอรี (ข้อมูลสมมติทั้งหมด)
def gallery() -> list[dict]:
    """[{key, code, name, use, message}] แม่แบบทุกใบ + การ์ดจริงที่ใช้อยู่ · ปุ่มไม่แตะข้อมูลจริง"""
    from . import customer_line, line_scan, site_url
    u = site_url.base().rstrip("/") + "/admin/line/cards"
    t = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(14, 0))
    due = t.date() + dt.timedelta(days=7)
    b = lambda label, main=False, tone="orange": btn_url(label, open_url(u), main, tone)
    scan = line_scan.samples()
    g = [
        ("event", "T1", "แจ้งเหตุการณ์", "ลีดใหม่ ตัวแทนได้ลีด แจ้งแอดมินทุกเรื่อง", event("ลีดใหม่", "มีลูกค้าใหม่จากตรวจเว็บฟรี", who="clinic-example.com",
            rows=[("ติดต่อ", "คุณตัวอย่าง"), ("ช่องทาง", "LINE"), ("ผลตรวจ", "ผ่าน 11 จาก 16")], buttons=[b("เปิดลีด", True), b("มอบให้ตัวแทน")])),
        ("alert_money", "T1", "แจ้งแอดมิน: เงินเข้า", "ลูกค้าแจ้งชำระ ชำระผ่านบัตร", alert("💳 clinic-example.com แจ้งชำระ 12,900 บาท (Q0001) — เช็กบัญชีแล้วยืนยันยอด", u)),
        ("alert_red", "T1", "แจ้งแอดมิน: ปัญหาด่วน", "ค้างชำระ เสี่ยงหลุด ระงับบริการ", alert("⚠️ clinic-example.com ค้างชำระ INV0001 4,900 บาท มา 7 วัน — ควรโทรตาม", u)),
        ("metric", "T2", "ตัวเลขเด่น", "คะแนน AI ผลตรวจ ผลวัด", metric("ผลตรวจเว็บ", "clinic-example.com", "11", of="/16", unit="ข้อผ่าน", pct=69,
            points=["AI ยังเข้าอ่านเว็บไม่ได้", "หน้าแรกไม่บอกว่าธุรกิจทำอะไร", "ยังไม่มีข้อมูลร้านให้ Google"], buttons=[b("ดูรายงานเต็ม", True)])),
        ("scan", "T2", "ผลตรวจเว็บ (ใช้อยู่)", "ส่งหลังตรวจเว็บในแชต", scan[1]),
        ("monthly", "T2", "รายงานประจำเดือน (ใช้อยู่)", "ลูกค้าที่จ่ายแล้ว เดือนละครั้ง", customer_line.sample()),
        ("ticket", "T3", "ตั๋วนัดหมาย", "ยืนยันนัด เตือน 24 ชม. เตือน 1 ชม.", ticket("นัดหมาย", "ยืนยันนัดคุยแล้ว", t, rows=[("ผู้ดูแล", "ทีมเจอ.AI"), ("รูปแบบ", "วิดีโอคอล")],
            note="ถ้าไม่สะดวก กดเลื่อนนัดได้จนถึงก่อนเวลานัด", buttons=[b("เพิ่มลงปฏิทิน", True, "blue"), b("เลื่อนนัด")])),
        *__import__("app.meet", fromlist=["samples"]).samples(),
        *__import__("app.deal_line", fromlist=["samples"]).samples(),
        *__import__("app.renew_line", fromlist=["samples"]).samples(),
        *__import__("app.team_line", fromlist=["samples"]).samples(),
        ("money", "T4", "เอกสารเงิน", "ใบเสนอราคา ใบแจ้งหนี้ ต่ออายุ", money("ใบเสนอราคา", "แพ็กเกจ Pro สำหรับ clinic-example.com", 12900, label="ยอดชำระครั้งแรก", due=f"ใช้ได้ถึง {day(due)}",
            rows=[("เลขที่", "Q0001"), ("รอบบิล", "รายเดือน"), ("ค่าติดตั้ง", "ไม่มี")], buttons=[b("ดูใบเสนอราคา", True), b("ถามทีมงาน")])),
        ("receipt", "T4", "ใบเสร็จ", "หลังยืนยันยอดเงิน", money("ใบเสร็จ", "ได้รับเงินแล้ว ขอบคุณครับ", 12900, label="ยอดที่ได้รับ", tone="green", rows=[("เลขที่", "R0001"), ("ชำระเมื่อ", day(t))],
            buttons=[b("ดูใบเสร็จ", True, "green")])),
        ("progress", "T5", "ความคืบหน้า", "เริ่มงานหลังจ่าย ติดตั้ง เชื่อมเพจ", progress("เริ่มงาน", "เริ่มทำเว็บให้คุณแล้ว", ["ข้อมูลธุรกิจ", "ติดตั้งบนเว็บ", "เชื่อมเพจ", "ร่างแรก"], 1, who="clinic-example.com",
            task="ส่งชุดติดตั้งให้คนดูแลเว็บ ใช้เวลาราว 10 นาที", buttons=[b("เปิดชุดติดตั้ง", True), b("ให้ทีมช่วยติดตั้ง")])),
        ("summary", "T6", "สรุปรายการ", "สรุปเช้าของเจ้าของ หัวหน้าทีม และตัวแทน", summary("สรุปเช้า", "วันนี้มี 3 เรื่องรอคุณ", stats=[("ลีดใหม่", 4), ("รออนุมัติ", 2), ("รอยืนยันยอด", 1)], items=[
            {"pill": "ใบเสนอราคา", "title": "clinic-example.com", "sub": "Pro รายเดือน ฿12,900 รออนุมัติ", "buttons": [b("ตรวจและอนุมัติ", True)]},
            {"pill": "นัดคุย", "tone": "blue", "title": "hotel-example.com", "sub": "วันนี้ 14:00 วิดีโอคอล"},
            {"pill": "ค้างชำระ", "tone": "red", "title": "shop-example.com", "sub": "฿4,900 เกินกำหนด 7 วัน"}], more={"label": "ดูทั้งหมด", "url": open_url(u)})),
        ("result", "T7", "ยืนยันผล: สำเร็จ", "ผูก LINE สำเร็จ รับคำขอแล้ว", result("ผูก LINE แล้ว", "จากนี้แจ้งเตือนจะส่งมาที่แชตนี้")),
        ("result_error", "T7", "ยืนยันผล: ไม่สำเร็จ", "รหัสหมดอายุ อ่านเว็บไม่ออก", result("รหัสนี้ใช้ไม่ได้แล้ว", "กลับไปที่หน้ารายงาน แล้วกดปุ่มคุยต่อใน LINE อีกครั้ง", "red")),
        ("welcome", "T8", "ต้อนรับเพื่อนใหม่ (ใช้อยู่)", "ส่งทันทีที่เพิ่มเพื่อน", scan[0]),
        ("connect", "T8", "เชิญเชื่อมเพจ (ใช้อยู่)", "ส่งลิงก์เชื่อมเพจให้ลูกค้า", connect_invite("คลินิกตัวอย่าง", u, "", 7)),
        ("connect_again", "T8", "ชวนเชื่อมเพจใหม่ (ใช้อยู่)", "การเชื่อมเพจหมดอายุ ระบบโพสต์ให้ไม่ได้", connect_invite("คลินิกตัวอย่าง", u, "", 7, "Facebook")),
        ("brand_line", "T7", "ผูก LINE กับแบรนด์แล้ว (ใช้อยู่)", "ลูกค้ากดลิงก์ผูก LINE สำเร็จ", result("ผูก LINE แล้ว", "จากนี้ลิงก์และแจ้งเตือนของ คลินิกตัวอย่าง จะส่งมาที่แชตนี้")),
        ("agent_login", "T8", "ชวนตัวแทนใช้ LINE Login", "ปุ่มชวนตัวแทนทุกคนในหน้าตัวแทนขาย", agent_login_invite(u)),
    ]
    return [{"key": k, "code": c, "name": n, "use": use, "message": m} for k, c, n, use, m in g]


def my_line(t) -> str:
    """LINE ของทีมงานคนที่เปิดหน้านี้ ('' = ยังไม่ได้ผูก)"""
    from . import line_oa, staff
    if not t:
        return ""
    return line_oa.staff_links().get(t["id"]) or (line_oa.owner_id() or "" if staff.is_owner(t) else "")


def send_sample(key: str, t) -> tuple[bool, str]:
    """ส่งการ์ดตัวอย่าง 1 ใบเข้า LINE ของคนที่กดเท่านั้น"""
    from . import line_oa
    g = next((x for x in gallery() if x["key"] == key), None)
    if not g:
        return False, "ไม่พบการ์ดนี้"
    if not line_oa.config():
        return False, "ยังไม่ได้เชื่อม LINE OA (ใส่ Channel access token ในหน้าตั้งค่าก่อน)"
    uid = my_line(t)
    if not uid:
        return False, "ยังไม่ได้ผูก LINE ของคุณ ให้เจ้าของเพิ่มคุณเป็นผู้รับแจ้งเตือนในหน้าตั้งค่า"
    m = {**g["message"], "altText": ("[ทดสอบ] " + g["message"]["altText"].removeprefix("[ทดสอบ] "))[:390]}
    if line_oa.push_messages(uid, [line_oa_sandbox(m)]):
        return True, f"ส่งการ์ด \"{g['name']}\" เข้า LINE ของคุณแล้ว"
    return False, "LINE ไม่รับการ์ดนี้ เช็กโควตาข้อความและ Channel access token แล้วลองใหม่"


def line_oa_sandbox(m: dict) -> dict:
    from . import line_oa
    return sandboxed(m) if line_oa.send_only() else m


def connect_invite(brand: str, link: str, video: str, days: int, expired: str = "") -> dict:
    btns = [btn_url("เชื่อมเพจ", link, True)] + ([btn_url("ดูวิดีโอสอน", video)] if video else [])
    return invite("เชื่อมเพจ", brand, ["กดปุ่ม \"เชื่อมเพจ\" ด้านล่าง", "ล็อกอิน Facebook ของคุณ แล้วกดอนุญาต", "เลือกเพจของแบรนด์ เสร็จแล้ว"], lead=f"การเชื่อม {expired} หมดอายุ ระบบจึงยังโพสต์ให้ไม่ได้ เชื่อมใหม่ตามนี้ได้เลย" if expired else "ให้เจอ.AI โพสต์ Facebook / Instagram ให้อัตโนมัติ",
                  image="hero-connect.png", note=f"ใช้เวลาประมาณ 1 นาที · ลิงก์ใช้ได้ {days} วัน · ระบบโพสต์เฉพาะโพสต์ที่อนุมัติแล้ว และยกเลิกได้ทุกเมื่อ", buttons=btns,
                  text=f"[เชื่อมเพจ] {brand} · " + (f"การเชื่อม {expired} หมดอายุ กดเชื่อมใหม่" if expired else "ให้เจอ.AI โพสต์อัตโนมัติ"))


def agent_login_invite(url: str) -> dict:
    return invite("สำหรับตัวแทน", "เข้าแดชบอร์ดด้วย LINE แตะเดียว", ["แตะปุ่มด้านล่าง", "กดปุ่มเขียว \"เข้าสู่ระบบด้วย LINE\"", "เข้าแดชบอร์ดได้เลย ไม่ต้องจำรหัสผ่าน"],
                  image="hero-agent.png", tone="plum", buttons=[btn_url("เปิดแดชบอร์ด", url, True)])
