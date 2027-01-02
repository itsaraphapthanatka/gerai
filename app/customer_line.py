"""การ์ดรายงานรายเดือนของลูกค้าทาง LINE — ส่งเพิ่มจากอีเมลและกระดิ่งในแอป (success.py) ให้ลูกค้าที่ผูก LINE ไว้

ทุกตัวเลขมาจากผลวัดจริงในระบบ: ถาม AI กี่ครั้ง ถูกเอ่ยถึงหรืออ้างอิงกี่ครั้ง (รวมครั้งที่เป็นศูนย์) · ไม่มีผลวัด = บอกตรง ๆ ไม่ใส่กราฟ
ไม่มีคำสัญญาผลลัพธ์ · ลูกค้าภาษาอื่นได้อีเมลตามเดิม (การ์ดมีเฉพาะภาษาไทย)
"""
from __future__ import annotations
import datetime as dt

from . import agent_line as L, db

BAR_H = 64                                                           # ความสูงแท่งเต็ม (px)
BARS = 6


def data(c: dict, month: int) -> dict:
    """รวบรวมจากฐานข้อมูล (แยกจากการวาด เทสต์และพรีวิวใช้การ์ดเดียวกับของจริง)"""
    from . import ai_visibility, results, success
    b = c["brand"]
    vis = results.visibility(b["id"])
    row = db.last_ai_visibility(b["id"])
    eng: dict[str, list] = {}
    for r in results.answered(results._rows(row["report"])) if row else []:
        e = eng.setdefault((ai_visibility.ENGINES.get(r.get("engine")) or {}).get("label") or "AI", [0, 0])
        e[0] += results._hits([r])
        e[1] += 1
    cc, hc = success.content_counts(b["id"]), db.last_health_check(b["id"])
    base = success._base()
    return {"domain": c["lead"]["domain"], "month": month, "series": [s for s in vis["series"] if s["asked"]][-BARS:],
            "engines": sorted(((k, h, n) for k, (h, n) in eng.items()), key=lambda x: -x[1])[:4], "published": cc["published"], "draft": cc["draft"],
            "fail": hc["n_fail"] if hc else None, "url": f"{base}/brands/{b['id']}/report", "content_url": f"{base}/brands/{b['id']}/content"}


def _date(s: str) -> str:
    try:
        d = dt.date.fromisoformat(s[:10])
        return f"{d.day} {L.AP.MONTH_TH[d.month - 1]}"
    except ValueError:
        return ""


def _bars(series: list[dict]) -> dict:
    top = max((s["hits"] / s["asked"] for s in series), default=0) or 1
    cols = []
    for i, s in enumerate(series):
        last, h = i == len(series) - 1, max(4, round(BAR_H * s["hits"] / s["asked"] / top))
        cols.append(L._box("vertical", [
            L._box("vertical", [L._t(str(s["hits"]), "xs", L.ORANGE if last else L.SOFT, True, align="center", wrap=False),
                                L._box("vertical", [{"type": "filler"}], height=f"{h}px", cornerRadius="6px", backgroundColor=L.ORANGE if last else "#E3D3C6", margin="xs")],
                   height=f"{BAR_H + 24}px", justifyContent="flex-end"),
            L._t(_date(s["at"]), "xxs", L.TEXT if last else L.SOFT, align="center", wrap=False)], flex=1, spacing="xs"))
    return L._box("horizontal", cols, spacing="md")


def _engine(name: str, hit: int, asked: int) -> dict:
    pct = round(hit * 100 / asked) if asked else 0
    track = L._box("vertical", [L._box("vertical", [{"type": "filler"}], height="8px", width=f"{pct}%", cornerRadius="4px", backgroundColor=L.ORANGE)] if pct else [{"type": "filler"}],
                   height="8px", cornerRadius="4px", backgroundColor=L.LINE_)
    return L._box("vertical", [L._box("horizontal", [L._t(name, "sm", L.TEXT, wrap=False), L._t(f"{hit} จาก {asked}", "sm", L.TEXT, True, align="end", wrap=False)]), track], spacing="xs")


def _tile(big: str, label: str, tone: str) -> dict:
    fg, bg = L.TONES[tone]
    return L._box("vertical", [L._t(big, "xl", fg, True, align="center", wrap=False), L._t(label, "xxs", L.TEXT, align="center")], flex=1, backgroundColor=bg, cornerRadius="14px",
                  paddingTop="12px", paddingBottom="12px", paddingStart="4px", paddingEnd="4px")


def _panel(title: str, inner: list[dict], note: str = "") -> dict:
    return L._box("vertical", [L._t(title, "sm", L.TEXT, True), *inner, *([L._t(note, "xxs", L.SOFT)] if note else [])], backgroundColor=L.WHITE, cornerRadius="16px", paddingAll="16px",
                  spacing="md", borderWidth="1px", borderColor=L.LINE_)


def report_card(d: dict, sample: bool = False) -> dict:
    s = d["series"]
    last, prev = (s[-1] if s else None), (s[-2] if len(s) > 1 else None)
    head = [L._brand(f"รายงานเดือนที่ {d['month']}"), L._t(d["domain"], "md", L.FAINT, margin="xl", wrap=False, adjustMode="shrink-to-fit")]
    if last:
        head += [L._box("baseline", [L._t(str(last["hits"]), "5xl", L.WHITE, True, flex=0, wrap=False), L._t(f"จาก {last['asked']} ครั้งที่ถาม AI", "sm", L.FAINT, margin="md", wrap=False)]),
                 L._t("AI เอ่ยถึงหรืออ้างอิงเว็บของคุณ" if last["hits"] else "AI ยังไม่เอ่ยถึงคุณในรอบนี้", "lg", L.WHITE, True)]
        if prev:
            head.append(L._box("vertical", [L._t(f"รอบก่อน {prev['hits']} จาก {prev['asked']} ครั้ง ({_date(prev['at'])})", "xs", L.FAINT)], margin="md"))
    else:
        head.append(L._t("ยังไม่มีผลวัดจาก AI ในเดือนนี้", "lg", L.WHITE, True))
    body = [L._t("ข้อความทดสอบ · ชื่อและตัวเลขเป็นตัวอย่างสมมติ", "xs", L.SOFT, align="center")] if sample else []
    if len(s) > 1 and any(x["hits"] for x in s):                    # ศูนย์ทุกรอบ = ตัวเลขหัวการ์ดบอกครบแล้ว
        body.append(_panel("จำนวนครั้งที่ AI พูดถึงคุณ", [_bars(s)], "แท่งสูงตามสัดส่วนต่อจำนวนครั้งที่ถามในรอบนั้น"))
    if d["engines"]:
        body.append(_panel("แยกตาม AI รอบล่าสุด", [_engine(*e) for e in d["engines"]]))
    tiles = [_tile(str(d["published"]), "บทความที่เผยแพร่", "green"), _tile(str(d["draft"]), "ร่างรอคุณตรวจ", "orange" if d["draft"] else "green")]
    if d["fail"] is not None:
        tiles.append(_tile(str(d["fail"]) if d["fail"] else "ผ่าน", "จุดที่เว็บต้องแก้" if d["fail"] else "สุขภาพเว็บ", "red" if d["fail"] else "green"))
    body.append(L._box("horizontal", tiles, spacing="sm"))
    btns = [L._btn("ดูรายงานเต็ม", L._uri("ดูรายงานเต็ม", d["url"] + "?openExternalBrowser=1"), True)]
    if d["draft"]:
        btns.append(L._btn("ตรวจร่าง", L._uri("ตรวจร่าง", d["content_url"] + "?openExternalBrowser=1")))
    alt = f"รายงานเดือนที่ {d['month']} ของ {d['domain']}" + (f": AI พูดถึงคุณ {last['hits']} จาก {last['asked']} ครั้ง" if last else "")
    return L._flex(("[ทดสอบ] " if sample else "") + alt, {"type": "bubble", "size": "giga", "header": L._box("vertical", head, backgroundColor=L.INK, paddingAll="22px", spacing="xs"),
                   "body": L._box("vertical", body, spacing="md", paddingAll="14px", backgroundColor=L.CREAM),
                   "footer": L._box("horizontal", btns, spacing="sm", paddingAll="14px", paddingTop="4px", backgroundColor=L.CREAM)})


def send_report(c: dict, month: int) -> bool:
    """คืน True เมื่อ LINE รับแล้ว · ไม่มี LINE / ขอไม่รับ / ไม่ใช่ภาษาไทย / LINE ล่ม = False (อีเมลและแจ้งในแอปส่งไปแล้ว)"""
    from . import line_oa, success
    try:
        uids = list(dict.fromkeys(u for u in (c["lead"]["line_user_id"], *(r["line_user_id"] for r in db.brand_lines(c["brand"]["id"]))) if u))
        if not uids or c["lead"]["unsub_at"] or not line_oa.config() or success.lang_of(c) != "th":
            return False
        card = report_card(data(c, month))
        return any([line_oa.push_messages(u, [card]) for u in uids])
    except Exception as e:
        print(f"customer-line · รายงาน {c['lead']['id']} ล้ม: {type(e).__name__}")
        return False


def sample() -> dict:
    from . import success
    today = dt.date.today()
    s = [{"at": (today - dt.timedelta(days=7 * (5 - i))).isoformat(), "asked": 20, "hits": h} for i, h in enumerate((0, 1, 1, 3, 2, 5))]
    u = f"{success._base()}/admin/sales-agents"
    return report_card({"domain": "clinic-example.com", "month": 2, "series": s, "engines": [("ChatGPT", 3, 7), ("Gemini", 2, 7), ("Perplexity", 0, 6)], "published": 8, "draft": 2, "fail": 1,
                        "url": u, "content_url": u}, sample=True)
