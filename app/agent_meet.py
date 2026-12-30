"""ช่วง C ของตัวแทนปิดการขายเอง (flag agent_closing): ขั้น ① นัดคุย 30 นาที — ปฏิทินและลิงก์นัดของตัวแทนแต่ละคน

- ตัวแทนตั้งวัน/เวลาที่รับนัดเอง + ลิงก์ประชุมของตัวเอง (Meet/Zoom/LINE) — ระบบไม่มีห้องประชุมเอง
- เสนอ 2 ช่วงเวลา → ได้ลิงก์ /meet/<token> + ข้อความร่าง (ตัวแทนส่งเอง) · ลูกค้าเลือกเวลา + ยินยอมให้ติดต่อ = นัดสำเร็จทันที
  (ต่างจากนัดผ่าน LINE ของทีม ใน appointments.py ที่ต้องรอทีมยืนยัน — ที่นี่ตัวแทนเป็นคนเปิดเวลาไว้เอง)
- ลูกค้าเลื่อน/ยกเลิกเองได้จากลิงก์เดิม · ตกลงเวลากันในแชตแล้ว = ตัวแทนบันทึกนัดเองได้
- เตือนทั้งสองฝ่ายก่อน 24 ชม. และ 1 ชม. ครั้งเดียวต่อนัด · เลยเวลาแล้วเตือนตัวแทนให้บันทึกหลังคุย
- เวลาไทย +07:00 ใช้ตัวช่วยเดียวกับ appointments.py · ตารางแยกกัน (คนละปฏิทิน)
"""
from __future__ import annotations
import datetime as dt
import json
import re
import secrets
from urllib.parse import urlsplit

from . import appointments as AP, db

ACTIVE = ("offered", "confirmed")
STATUS = {"offered": "ส่งลิงก์นัดแล้ว รอลูกค้าเลือกเวลา", "confirmed": "นัดแล้ว", "held": "คุยแล้ว", "no_show": "ลูกค้าไม่มา", "cancelled": "ยกเลิก"}
FORMATS = AP.FORMAT_LABEL
CONSENT = "ยินยอมให้เจอ.AI และตัวแทนคนนี้ใช้ข้อมูลข้างบนติดต่อเรื่องนัดนี้ รวมถึงส่งข้อความยืนยันและเตือนนัด"
DEFAULT = {**AP.DEFAULT_CFG, "lead_hours": 4, "horizon_days": 14, "url": "", "place": ""}
CUST_N = 24                                            # จำนวนช่วงเวลาที่ลูกค้าเห็นในหน้าเลือก


class Taken(Exception):
    pass


# ---------------------------------------------------------------- ปฏิทินของตัวแทน
def cfg(p) -> dict:
    raw = p["meet_json"] if p is not None and "meet_json" in p.keys() else None
    try:
        d = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    return {**DEFAULT, **{k: v for k, v in d.items() if k in DEFAULT}}


def ready(p) -> bool:
    c = cfg(p)
    return bool(c["days"] and c["times"])


def clean_url(u: str) -> tuple[str, str]:
    """ลิงก์ประชุม: https เท่านั้น ไม่มีชื่อผู้ใช้/รหัสในลิงก์ · ("", "") = ไม่ได้ใส่"""
    u = (u or "").strip()[:500]
    if not u:
        return "", ""
    try:
        s = urlsplit(u)
        ok = s.scheme == "https" and s.hostname and "." in s.hostname and not s.username and not re.search(r"[\s<>\"']", u)
    except ValueError:
        ok = False
    return (u, "") if ok else ("", "ลิงก์ประชุมต้องขึ้นต้นด้วย https:// เช่น https://meet.google.com/…")


def save_cfg(p, form: dict) -> str:
    c, err = AP.validate_config({**form, "capacity": 1})
    url, e = clean_url(form.get("url") or "")
    if e:
        err["url"] = e
    if not c["days"]:
        err["days"] = "เลือกวันที่รับนัดอย่างน้อย 1 วัน"
    if not c["times"] and "times" not in err:
        err["times"] = "ใส่เวลาที่รับนัดอย่างน้อย 1 ช่วง เช่น 10:00, 14:00"
    if err:
        return "ยังไม่ได้บันทึกปฏิทิน: " + " · ".join(err.values())
    c.update({"url": url, "place": " ".join((form.get("place") or "").split())[:200]})
    db.update_partner(p["id"], meet_json=json.dumps(c, ensure_ascii=False))
    return "บันทึกปฏิทินนัดคุยแล้ว — ส่งลิงก์นัดจากดีลได้เลย"


def _busy(pid: int, c=None, exclude: int | None = None) -> list[tuple[dt.datetime, dt.datetime]]:
    sql = db.q("SELECT id, slot_start, duration_min FROM agent_meetings WHERE partner_id=? AND status='confirmed' AND slot_start IS NOT NULL")
    if c is None:
        with db.get_conn() as c2:
            rows = c2.execute(sql, (pid,)).fetchall()
    else:
        rows = c.execute(sql, (pid,)).fetchall()
    out = []
    for r in rows:
        t = AP.parse(r["slot_start"])
        if t and r["id"] != exclude:
            out.append((t, t + dt.timedelta(minutes=r["duration_min"] or 30)))
    return out


def slots(p, at: dt.datetime | None = None, limit: int = 60, exclude: int | None = None) -> list[str]:
    """เวลาว่างถัดไปของตัวแทน (ISO +07:00) · ไม่เสนอช่วงที่ทับนัดที่ยืนยันแล้ว แม้ทับบางส่วน"""
    g = cfg(p)
    if not (g["days"] and g["times"]):
        return []
    at = at or AP.now()
    first, dur, busy = at + dt.timedelta(hours=g["lead_hours"]), dt.timedelta(minutes=g["duration_min"]), _busy(p["id"], exclude=exclude)
    out = []
    for d in range(g["horizon_days"] + 1):
        day = (at + dt.timedelta(days=d)).date()
        if day.weekday() not in g["days"] or day.isoformat() in g["blackout"]:
            continue
        for t in g["times"]:
            hh, mm = map(int, t.split(":"))
            s = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=AP.TZ)
            if s < first or any(s < b and a < s + dur for a, b in busy):
                continue
            out.append(AP._iso(s))
            if len(out) >= limit:
                return out
    return out


def suggest(p) -> list[str]:
    """2 ช่วงที่ควรเสนอ: คนละวันถ้ามี"""
    s = slots(p)
    if len(s) < 2:
        return s
    return [s[0], next((x for x in s if x[:10] != s[0][:10]), s[1])]


# ---------------------------------------------------------------- นัด
def get(mid: int):
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_meetings WHERE id=?"), (mid,)).fetchone()


def by_token(tok: str):
    if not tok or len(tok) < 16:
        return None
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_meetings WHERE token=?"), (tok,)).fetchone()


def latest(lead_id: int, pid: int | None = None):
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_meetings WHERE lead_id=?" + (" AND partner_id=?" if pid else "") + " ORDER BY id DESC LIMIT 1"),
                         (lead_id, pid) if pid else (lead_id,)).fetchone()


def active(lead_id: int):
    with db.get_conn() as c:
        return c.execute(db.q("SELECT * FROM agent_meetings WHERE lead_id=? AND status IN ('offered','confirmed') ORDER BY id DESC LIMIT 1"),
                         (lead_id,)).fetchone()


def url_of(m) -> str:
    from . import partners
    return f"{partners._base()}/meet/{m['token']}"


def meet_url(m, p) -> str:
    """ลิงก์ประชุมของนัดนี้ · ไม่ได้ใส่เฉพาะนัด = ใช้ลิงก์ประจำของตัวแทน"""
    return (m["url"] or cfg(p)["url"]) if m["format"] == "video" else ""


def offered(m) -> list[str]:
    try:
        return json.loads(m["offered_json"] or "[]")
    except (ValueError, TypeError):
        return []


def _upd(mid: int, **f) -> None:
    f["updated_at"] = db.now()
    with db.get_conn() as c:
        c.execute(db.q(f"UPDATE agent_meetings SET {', '.join(k + '=?' for k in f)} WHERE id=?"), (*f.values(), mid))


def _new(lead_id: int, p, **f) -> int:
    g = cfg(p)
    f = {"created_at": db.now(), "updated_at": db.now(), "token": secrets.token_urlsafe(16), "lead_id": lead_id, "partner_id": p["id"],
         "duration_min": g["duration_min"], "format": g["format"], "status": "offered", **f}
    with db.get_conn() as c:
        return c.execute(db.q(f"INSERT INTO agent_meetings({', '.join(f)}) VALUES({','.join('?' * len(f))}) RETURNING id"), tuple(f.values())).fetchone()["id"]


def _mine(p, lead_id: int):
    from . import agents as A
    lead = db.get_lead(lead_id)
    if not A.closing_for(p) or not lead or lead["partner_id"] != p["id"]:
        return None, "ไม่พบดีลนี้"
    if lead["unsub_at"] or lead["status"] == "unsubscribed":
        return None, "ลูกค้าขอไม่รับการติดต่อแล้ว นัดไม่ได้"
    return lead, ""


def invite_text(p, m) -> str:
    """ข้อความขอนัดให้คัดลอก — เสนอ 2 ทางเลือกตามหลักสูตรตอนที่ 13"""
    from . import agents as A
    o = [AP.label(x) for x in offered(m)]
    when = " หรือ ".join(o)
    ask = f"สะดวก {when} ไหม" if len(o) == 1 else f"{when} ช่วงไหนสะดวกกว่ากัน"
    return (f"สวัสดี นี่ {A.name_of(p)} จากเจอ.AI ขอเวลาคุย {m['duration_min']} นาที ดูด้วยกันว่าตอนนี้ AI ตอบเรื่องธุรกิจของคุณว่าอย่างไร "
            f"{ask} กดยืนยันเวลาที่นี่ {url_of(m)} ถ้าไม่ตรงทั้งคู่ ในลิงก์มีเวลาอื่นให้เลือก")


def offer(p, lead_id: int, picks: list[str]) -> str:
    """ตัวแทนเสนอเวลา → ได้ลิงก์นัด (ยังไม่ใช่นัด) · มีลิงก์ที่รออยู่ = ใช้ลิงก์เดิม เปลี่ยนเวลาที่เสนอ"""
    lead, err = _mine(p, lead_id)
    if err:
        return err
    if not ready(p):
        return "ตั้งปฏิทินนัดคุยก่อน แล้วค่อยส่งลิงก์นัด"
    cur = active(lead_id)
    if cur and cur["status"] == "confirmed":
        return f"นัดไว้แล้ว {AP.label(cur['slot_start'])} — ถ้าจะเปลี่ยน ให้ลูกค้าเลื่อนในลิงก์เดิม หรือยกเลิกนัดก่อน"
    open_ = slots(p)
    chosen = list(dict.fromkeys(x for x in picks if x in open_))[:2] or suggest(p)
    if not chosen:
        return "ไม่มีเวลาว่างในปฏิทิน เพิ่มวันหรือเวลาก่อน"
    g = cfg(p)
    js = json.dumps(sorted(chosen))
    if cur and cur["partner_id"] == p["id"]:
        _upd(cur["id"], offered_json=js, duration_min=g["duration_min"], format=g["format"])
    else:
        _new(lead_id, p, offered_json=js)
        from . import agents as A
        db.add_lead_event(lead_id, "agent_meet", "สร้างลิงก์นัดคุย เสนอ " + " / ".join(AP.label(x) for x in sorted(chosen)), f"agent:{A.name_of(p)}")
    return "สร้างลิงก์นัดแล้ว — คัดลอกข้อความด้านล่างส่งให้ลูกค้า"


def _confirm(m_id: int, p, slot_iso: str, f: dict) -> None:
    """ตั้งเวลานัดแบบ atomic: เขียนก่อนแล้วตรวจว่าทับนัดอื่นไหม · ทับ = ยกเลิกทั้งธุรกรรม"""
    with db.get_conn() as c:
        if db.IS_PG:
            c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"agmeet:{p['id']}",))
        f = {"status": "confirmed", "slot_start": slot_iso, "confirmed_at": AP._iso(AP.now()), "reminded_24h": None, "reminded_1h": None, "nudged_at": None, "attend_at": None,
             "updated_at": db.now(), **f}
        cur = c.execute(db.q(f"UPDATE agent_meetings SET {', '.join(k + '=?' for k in f)} WHERE id=? AND status IN ('offered','confirmed')"), (*f.values(), m_id))
        if (cur.rowcount or 0) != 1:
            raise Taken()
        s = AP.parse(slot_iso)
        e = s + dt.timedelta(minutes=c.execute(db.q("SELECT duration_min FROM agent_meetings WHERE id=?"), (m_id,)).fetchone()["duration_min"])
        if any(s < b and a < e for a, b in _busy(p["id"], c, exclude=m_id)):
            raise Taken()


def _set_stage(lead, to: str) -> None:
    """สถานะดีลตามนัด · คุยแล้ว/มีใบเสนอราคาเดินอยู่ = ไม่ย้อนสถานะ"""
    st = lead["agent_status"] or "new"
    if to == "meeting" and st != "met":
        db.update_lead(lead["id"], agent_status="meeting")
    elif to == "contacted" and st == "meeting":
        db.update_lead(lead["id"], agent_status="contacted")


def _to_customer(lead, subject: str, body: str, m=None, card=None) -> str:
    """card = การ์ด LINE ของนัด (เปิด flag line_meet) ส่งก่อน · ส่งไม่ได้ = ข้อความแบบเดิม"""
    from . import meet, pipeline
    if not lead or lead["unsub_at"] or lead["status"] == "unsubscribed":
        return ""
    if card and meet.tell(lead, m, card):
        return "ส่งทาง LINE แล้ว"
    try:
        return pipeline._send_text(lead, subject, body) or ""
    except Exception:
        return ""


def _where(m, p) -> str:
    if m["format"] == "video":
        u = meet_url(m, p)
        return f"ลิงก์ประชุม: {u}" if u else "ตัวแทนจะส่งลิงก์ประชุมให้ก่อนถึงเวลา"
    if m["format"] == "onsite":
        pl = cfg(p)["place"]
        return f"สถานที่: {pl}" if pl else "ตัวแทนจะแจ้งสถานที่ให้ก่อนถึงเวลา"
    return "ตัวแทนจะโทรหาตามเบอร์ที่ให้ไว้"


def _detail(m, p) -> str:
    from . import agents as A
    return (f"{AP.label(m['slot_start'])} น. คุยกับ {A.name_of(p)} ({m['duration_min']} นาที · {FORMATS.get(m['format'], '')})\n{_where(m, p)}\n"
            f"เลื่อนหรือยกเลิกได้ที่ {url_of(m)}")


def page_state(m) -> tuple[object, object, str]:
    """(ลีด, ตัวแทน, เหตุผลที่ลิงก์ใช้ไม่ได้)"""
    from . import agents as A
    lead, p = db.get_lead(m["lead_id"]), db.get_partner(m["partner_id"])
    if (not lead or not p or not A.closing_for(p) or p["status"] != "active" or lead["partner_id"] != p["id"] or lead["unsub_at"]
            or lead["status"] == "unsubscribed" or m["status"] not in ACTIVE):
        return lead, p, "closed"
    if m["status"] == "confirmed" and (AP.parse(m["slot_start"]) or AP.now()) <= AP.now():
        return lead, p, "past"
    return lead, p, ""


def choices(m, p) -> dict:
    """เวลาที่ลูกค้าเลือกได้: ที่ตัวแทนเสนอขึ้นก่อน แล้วตามด้วยเวลาอื่น"""
    s = slots(p, limit=200, exclude=m["id"])
    first = [x for x in offered(m) if x in s and x != m["slot_start"]]
    return {"offered": first, "other": [x for x in s if x not in first and x != m["slot_start"]][:CUST_N]}


EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")


def book(m, form: dict) -> tuple[str, dict]:
    """ลูกค้ากดยืนยันเวลา → (ผล "ok"/"", errors) · เลือกได้เฉพาะเวลาที่ว่างจริงตอนกด"""
    from . import agents as A, analytics, meet
    lead, p, why = page_state(m)
    if why:
        return "", {"_": "ลิงก์นัดนี้ปิดแล้ว ติดต่อตัวแทนเพื่อขอลิงก์ใหม่"}
    slot = form.get("slot") or ""
    if m["status"] == "confirmed" and slot == m["slot_start"]:
        return "ok", {}                                # กดซ้ำ
    err = {}
    ch = choices(m, p)
    if slot not in ch["offered"] + ch["other"]:
        err["slot"] = "เวลานี้ไม่ว่างแล้ว เลือกเวลาอื่น" if slot else "เลือกเวลาก่อน"
    moved = m["status"] == "confirmed"
    name = " ".join((form.get("name") or "").split())[:120]
    email = (form.get("email") or "").strip().lower()[:200]
    phone = " ".join((form.get("phone") or "").split())[:60]
    if not moved:
        if len(name) < 2:
            err["name"] = "ใส่ชื่อที่ให้เรียก"
        if email and not EMAIL_RE.fullmatch(email):
            err["email"] = "อีเมลไม่ถูกต้อง"
        if m["format"] == "phone" and not (phone or lead["contact"]):
            err["phone"] = "ใส่เบอร์ที่ให้โทรหา"
        if not form.get("consent"):
            err["consent"] = "ต้องยินยอมให้ติดต่อเรื่องนัดก่อน"
    if err:
        return "", err
    old = m["slot_start"] if moved else None
    try:
        _confirm(m["id"], p, slot, {} if moved else {"contact_name": name, "consent_at": db.now(), "consent_text": CONSENT, "booked_by": "customer"})
    except Taken:
        return "", {"slot": "มีคนจองเวลานี้ไปก่อนพอดี เลือกเวลาอื่น"}
    if not moved:
        upd = {}
        if not lead["name"]:
            upd["name"] = name
        if email and not lead["email"]:
            upd["email"] = email
        if phone and not lead["contact"]:
            upd["contact"] = phone
        if upd:
            db.update_lead(lead["id"], **upd)
    lead, m = db.get_lead(lead["id"]), get(m["id"])
    _set_stage(lead, "meeting")
    db.add_lead_event(lead["id"], "agent_meet", (f"ลูกค้าเลื่อนนัด {AP.label(old)} → {AP.label(slot)}" if moved else f"ลูกค้ายืนยันนัด {AP.label(slot)}" + (f" · ให้โทรที่ {phone}" if phone else "")), "customer")
    if not moved:
        analytics.emit("meeting_booked", lead["id"], {})
    need = " · ยังไม่มีลิงก์ประชุม ใส่ในดีลก่อนถึงเวลา" if (m["format"] == "video" and not meet_url(m, p)) else ""
    A._notify_agent(p, f"📅 {lead['domain']} {'เลื่อนนัดเป็น' if moved else 'ยืนยันนัดคุย'} {AP.label(slot)} น. — เปิดใบเตรียมคุยได้ในดีล{need}",
                    subject="เจอ.AI: ลูกค้ายืนยันเวลานัดคุย", anchor=f"lead{lead['id']}",
                    card=lambda: _meet_card(p, lead, m, "ลูกค้าเลื่อนนัด" if moved else "ลูกค้ายืนยันนัดแล้ว", "นัดคุย"))
    _to_customer(lead, "ยืนยันนัดคุยกับเจอ.AI", ("เลื่อนนัดแล้ว " if moved else "ยืนยันนัดแล้ว ") + _detail(m, p), m, lambda: meet.booked_card(meet.info("a", m), moved))
    return "ok", {}


def book_line(p, lead, slot: str, topic: str = "", uid: str = "") -> tuple[object, bool]:
    """ลูกค้าจองจากปุ่มในแชต LINE (app/meet.py ตรวจเจ้าของลีดและเวลาว่างแล้ว) → (แถวนัด, เลื่อนไหม) · ชนกัน = AP.SlotTaken · ผู้เรียกตอบการ์ดยืนยันเอง"""
    from . import agents as A, analytics, meet
    cur = active(lead["id"])
    mine = cur if cur and cur["partner_id"] == p["id"] else None
    if mine and mine["status"] == "confirmed" and AP.parse(mine["slot_start"]) <= AP.now():        # เลยเวลาแล้วไม่ได้บันทึกผล = เก็บไว้ แล้วเปิดนัดใหม่
        _upd(mine["id"], status="cancelled", reason="เลยเวลานัดแล้วไม่ได้บันทึกผล ลูกค้าเลือกเวลาใหม่")
        mine = None
    moved = bool(mine and mine["status"] == "confirmed")
    old = mine["slot_start"] if moved else None
    g = cfg(p)
    mid = mine["id"] if mine else _new(lead["id"], p)
    f = {"topic": topic or (mine["topic"] if mine else None), "line_user_id": uid or None, "attend_at": None}
    if not moved:
        f.update({"consent_at": db.now(), "consent_text": meet.CONSENT, "booked_by": "customer", "duration_min": g["duration_min"], "format": g["format"]})
    try:
        _confirm(mid, p, slot, f)
    except Taken:
        if not mine:
            _upd(mid, status="cancelled", reason="เวลาถูกจองไปก่อน")
        raise AP.SlotTaken(slot)
    m = get(mid)
    _set_stage(db.get_lead(lead["id"]), "meeting")
    about = f" เรื่อง{meet.TOPICS[m['topic']]}" if m["topic"] in meet.TOPICS else ""
    db.add_lead_event(lead["id"], "agent_meet", f"ลูกค้าเลื่อนนัดใน LINE {AP.label(old)} → {AP.label(slot)}" if moved else f"ลูกค้านัดคุยใน LINE {AP.label(slot)}{about}", "customer")
    if not moved:
        analytics.emit("meeting_booked", lead["id"], {})
    need = " · ยังไม่มีลิงก์ประชุม ใส่ในดีลก่อนถึงเวลา" if (m["format"] == "video" and not meet_url(m, p)) else ""
    A._notify_agent(p, f"📅 {lead['domain']} {'เลื่อนนัดเป็น' if moved else 'นัดคุย'} {AP.label(slot)} น.{about} — เปิดใบเตรียมคุยได้ในดีล{need}", subject="เจอ.AI: ลูกค้านัดคุย", anchor=f"lead{lead['id']}",
                    card=lambda: _meet_card(p, lead, m, "ลูกค้าเลื่อนนัด" if moved else "ลูกค้านัดคุยแล้ว", "นัดคุย"))
    return m, moved


def book_by_agent(p, lead_id: int, when: str) -> str:
    """ตกลงเวลากันในแชต/โทรศัพท์แล้ว → ตัวแทนบันทึกนัดเอง (เวลาใดก็ได้ในอนาคตที่ไม่ทับนัดอื่น) · ลูกค้าได้ข้อความยืนยันพร้อมลิงก์เลื่อน/ยกเลิก"""
    from . import agents as A
    lead, err = _mine(p, lead_id)
    if err:
        return err
    t = AP.parse((when or "").strip())
    if not t:
        return "ใส่วันและเวลานัด"
    t = t.replace(second=0, microsecond=0)
    if t <= AP.now():
        return "เวลานัดต้องเป็นเวลาในอนาคต"
    if t > AP.now() + dt.timedelta(days=90):
        return "นัดล่วงหน้าได้ไม่เกิน 90 วัน"
    cur = active(lead_id)
    mine = cur if cur and cur["partner_id"] == p["id"] else None
    if mine and mine["status"] == "confirmed" and mine["slot_start"] == AP._iso(t):
        return f"นัดนี้บันทึกไว้แล้ว {AP.label(mine['slot_start'])}"
    moved = bool(mine and mine["status"] == "confirmed")
    mid = mine["id"] if mine else _new(lead_id, p)
    try:
        _confirm(mid, p, AP._iso(t), {} if moved else {"booked_by": "agent"})
    except Taken:
        if not mine:
            _upd(mid, status="cancelled", reason="เวลาทับนัดอื่น")
        return f"เวลานี้ทับกับนัดอื่นของคุณ ({AP.label(AP._iso(t))}) เลือกเวลาอื่น"
    m = get(mid)
    _set_stage(lead, "meeting")
    db.add_lead_event(lead_id, "agent_meet", f"ตัวแทน{'เลื่อน' if moved else 'บันทึก'}นัด {AP.label(m['slot_start'])}", f"agent:{A.name_of(p)}")
    if not moved:
        from . import analytics
        analytics.emit("meeting_booked", lead_id, {})
    from . import meet
    sent = _to_customer(lead, "ยืนยันนัดคุยกับเจอ.AI", ("เลื่อนนัดแล้ว " if moved else "ยืนยันนัดแล้ว ") + _detail(m, p), m, lambda: meet.booked_card(meet.info("a", m), moved))
    return f"{'เลื่อน' if moved else 'บันทึก'}นัด {AP.label(m['slot_start'])} แล้ว" + (f" · {sent}" if sent else " · ระบบส่งข้อความยืนยันให้ลูกค้าไม่ได้ คัดลอกลิงก์นัดส่งเอง")


def set_url(p, lead_id: int, url: str) -> str:
    lead, err = _mine(p, lead_id)
    m = active(lead_id)
    if err or not m or m["partner_id"] != p["id"]:
        return err or "ไม่มีนัดที่เปิดอยู่"
    u, e = clean_url(url)
    if e:
        return e
    _upd(m["id"], url=u or None)
    return "บันทึกลิงก์ประชุมแล้ว — ลูกค้าเห็นในหน้านัด และจะอยู่ในข้อความเตือน" if u else "ลบลิงก์เฉพาะนัดนี้แล้ว (ใช้ลิงก์ประจำในปฏิทิน)"


def cancel(m, by: str, reason: str = "", tell_customer: bool = True) -> bool:
    """by = customer | agent | system"""
    from . import agents as A
    with db.get_conn() as c:
        cur = c.execute(db.q("UPDATE agent_meetings SET status='cancelled', cancelled_by=?, reason=?, updated_at=? WHERE id=? AND status IN ('offered','confirmed')"),
                        (by, (reason or "")[:300] or None, db.now(), m["id"]))
        if (cur.rowcount or 0) != 1:
            return False
    lead, p = db.get_lead(m["lead_id"]), db.get_partner(m["partner_id"])
    if m["status"] == "confirmed" and lead:
        _set_stage(lead, "contacted")
        w = AP.label(m["slot_start"])
        db.add_lead_event(lead["id"], "agent_meet", f"{ {'customer': 'ลูกค้า', 'agent': 'ตัวแทน'}.get(by, 'ระบบ') }ยกเลิกนัด {w}" + (f" — {reason[:200]}" if reason else ""), by)
        if by == "customer" and p:
            A._notify_agent(p, f"{lead['domain']} ยกเลิกนัด {w} น." + (f" — {reason[:200]}" if reason else "") + " ส่งลิงก์นัดใหม่ได้จากดีล",
                            subject="เจอ.AI: ลูกค้ายกเลิกนัด", anchor=f"lead{lead['id']}",
                            card=lambda: _meet_card(p, lead, m, "ลูกค้ายกเลิกนัด", "นัดคุย", gone=reason or "ลูกค้าไม่ได้บอกเหตุผล"))
        elif tell_customer:
            from . import meet
            _to_customer(lead, "ยกเลิกนัดคุยกับเจอ.AI", f"นัดคุย {w} น. ยกเลิกแล้ว ถ้ายังอยากคุย ตอบกลับข้อความนี้หรือทักตัวแทนได้เลย",
                         m, lambda: meet.cancelled_card(meet.info("a", m), reason if by == "agent" else ""))      # เหตุผลของระบบเป็นเรื่องภายใน ไม่บอกลูกค้า
    return True


def agent_cancel(p, lead_id: int, reason: str = "") -> str:
    m = active(lead_id)
    if not m or m["partner_id"] != p["id"]:
        return "ไม่มีนัดที่เปิดอยู่"
    was = m["status"]
    if not cancel(m, "agent", " ".join((reason or "").split())):
        return "นัดนี้เปลี่ยนสถานะไปแล้ว โหลดหน้าใหม่"
    return f"ยกเลิกนัด {AP.label(m['slot_start'])} แล้ว" if was == "confirmed" else "ปิดลิงก์นัดแล้ว"


def result(p, lead_id: int, no_show: bool) -> str:
    """หลังเวลานัด: ลูกค้าไม่มา (คุยแล้ว = บันทึกผ่านแบบฟอร์มหลังคุย)"""
    from . import agents as A
    m = active(lead_id)
    if not m or m["partner_id"] != p["id"] or m["status"] != "confirmed":
        return "ไม่มีนัดที่รอบันทึกผล"
    if AP.parse(m["slot_start"]) > AP.now():
        return "ยังไม่ถึงเวลานัด"
    _upd(m["id"], status="no_show" if no_show else "held")
    if no_show:
        _set_stage(db.get_lead(lead_id), "contacted")
        db.add_lead_event(lead_id, "agent_meet", f"ลูกค้าไม่มาตามนัด {AP.label(m['slot_start'])}", f"agent:{A.name_of(p)}")
        from . import meet
        if meet.no_show("a", m):
            return "บันทึกว่าลูกค้าไม่มาแล้ว — ระบบส่งการ์ดให้ลูกค้าเลือกเวลาใหม่ทาง LINE แล้ว"
        return "บันทึกว่าลูกค้าไม่มาแล้ว — ส่งลิงก์นัดใหม่ได้เลย"
    return "บันทึกว่าคุยแล้ว"


def on_call_saved(p, lead_id: int) -> None:
    """บันทึกหลังคุยแล้ว = นัดที่ถึงเวลาแล้วถือว่าคุยจริง (ยังไม่ถึงเวลา = ไม่แตะ)"""
    m = active(lead_id)
    if m and m["partner_id"] == p["id"] and m["status"] == "confirmed" and AP.parse(m["slot_start"]) <= AP.now():
        _upd(m["id"], status="held")


def on_deal_closed(lead_id: int, why: str) -> str:
    """ดีลปิดเป็นไม่ได้ดีล / โอนให้ตัวแทนอื่น → ยกเลิกนัดที่ค้าง (แจ้งลูกค้า) ไม่ให้เตือนนัดที่ไม่มีใครไป"""
    m = active(lead_id)
    if not m or not cancel(m, "system", why):
        return ""
    return f"ยกเลิกนัด {AP.label(m['slot_start'])} แล้ว" if m["status"] == "confirmed" else ""


def ics(m, p) -> str:
    from . import agents as A
    place = meet_url(m, p) or (cfg(p)["place"] if m["format"] == "onsite" else "")
    return ics_text(f"agmeet-{m['id']}", AP.parse(m["slot_start"]), m["duration_min"], f"นัดคุยกับเจอ.AI ({A.name_of(p)})", _where(m, p) + "\nเลื่อนหรือยกเลิก: " + url_of(m), place)


def ics_text(uid: str, s: dt.datetime, minutes: int, title: str, desc: str, place: str) -> str:
    f = lambda t: t.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    esc = lambda s: re.sub(r"([\;,])", r"\\\1", s).replace("\r", "").replace("\n", "\\n")
    raw = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JorAI//Meet//TH", "BEGIN:VEVENT", f"UID:{uid}@jor.ai", f"DTSTAMP:{f(AP.now())}",
           f"DTSTART:{f(s)}", f"DTEND:{f(s + dt.timedelta(minutes=minutes))}", "SUMMARY:" + esc(title),
           "DESCRIPTION:" + esc(desc), "LOCATION:" + esc(place), "END:VEVENT", "END:VCALENDAR"]
    out = []
    for ln in raw:                                     # RFC 5545: บรรทัดละไม่เกิน 75 ไบต์ (ไม่ตัดกลางอักษรไทย)
        cur, n = "", 0
        for ch in ln:
            b = len(ch.encode())
            if n + b > 73:
                out.append(cur)
                cur, n = " ", 1
            cur, n = cur + ch, n + b
        out.append(cur)
    return "\r\n".join(out) + "\r\n"


# ---------------------------------------------------------------- เตือน
def _claim(m, col: str) -> bool:
    """จองสิทธิ์ส่งเตือน: cron กับ scheduler ในแอปรันพร้อมกันได้ ส่งครั้งเดียว · เลื่อนนัดระหว่างนั้น = ไม่ส่งของเวลาเก่า"""
    with db.get_conn() as c:
        cur = c.execute(db.q(f"UPDATE agent_meetings SET {col}=? WHERE id=? AND {col} IS NULL AND status='confirmed' AND slot_start=?"),
                        (db.now(), m["id"], m["slot_start"]))
        return (cur.rowcount or 0) == 1


def _meet_card(p, lead, m, title: str, tag: str, gone: str = "") -> dict:
    """การ์ด LINE ของนัด: เวลาตัวใหญ่ · ยังไม่มีลิงก์ประชุม = ปุ่มใส่ลิงก์มาก่อน"""
    from . import agent_line as L, meet
    s = AP.parse(m["slot_start"])
    need = m["format"] == "video" and not meet_url(m, p)
    tone = "red" if gone else "blue"
    prep = L.link(p, "ใบเตรียมคุย", f"/lead/{lead['id']}/prep", not need, tone)
    btns = [L.link(p, "เปิดดีล ส่งนัดใหม่", f"#lead{lead['id']}", True, tone)] if gone else ([L.link(p, "ใส่ลิงก์ประชุม", f"#lead{lead['id']}", True, tone)] if need else []) + [prep]
    return L.card(f"{title}: {lead['domain']} {AP.label(m['slot_start'])} น.", title=title, tag=tag, tone=tone, who=lead["domain"], big=f"{s:%H:%M} น.",
                  sub=f"{L._day(s.date())} · {FORMATS.get(m['format'], '')} {m['duration_min']} นาที", body=gone[:200] if gone else " · ".join(x for x in (f"อยากคุยเรื่อง{meet.TOPICS[m['topic']]}" if m["topic"] in meet.TOPICS else "", "ลูกค้ายืนยันว่ามา" if m["attend_at"] else "", "ยังไม่มีลิงก์ประชุม" if need else "") if x), buttons=btns)


def run_reminders(at: dt.datetime | None = None) -> dict:
    """เรียกถี่ได้ (ทุก 1–15 นาที): เตือนก่อน 24 ชม./1 ชม. ทั้งสองฝ่าย · เลยเวลาแล้วเตือนตัวแทนบันทึกผล · จองใกล้กว่าช่วงเตือน = ข้ามช่วงนั้น"""
    from . import agents as A, meet
    res = {"h24": 0, "h1": 0, "after": 0}
    from . import agent_rollout
    agent_rollout.tick("agent_meet_last")
    if not A.closing_on():
        return res
    at = at or AP.now()
    with db.get_conn() as c:
        rows = c.execute(db.q("SELECT * FROM agent_meetings WHERE status='confirmed' AND (reminded_24h IS NULL OR reminded_1h IS NULL OR nudged_at IS NULL)")).fetchall()
    for m in rows:
        s, made = AP.parse(m["slot_start"]), AP.parse(m["confirmed_at"])
        lead, p = db.get_lead(m["lead_id"]), db.get_partner(m["partner_id"])
        if not s or not lead or not p or p["status"] != "active" or lead["partner_id"] != p["id"] or lead["unsub_at"]:
            continue
        H = dt.timedelta(hours=1)
        if at >= s + dt.timedelta(minutes=m["duration_min"]):
            if not m["nudged_at"] and at < s + 72 * H and _claim(m, "nudged_at"):
                A._notify_agent(p, f"คุยกับ {lead['domain']} เสร็จแล้วใช่ไหม — บันทึกหลังคุยภายใน 2 ชม. หรือกด \"ลูกค้าไม่มา\" ในดีล",
                                subject="เจอ.AI: บันทึกหลังคุย", anchor=f"lead{lead['id']}")
                res["after"] += 1
            continue
        for col, key, ahead, stop, word in (("reminded_24h", "h24", 24 * H, H, "พรุ่งนี้" if s.date() != at.date() else "วันนี้"), ("reminded_1h", "h1", H, 0 * H, "อีก 1 ชั่วโมง")):
            if m[col] or not (s - ahead <= at < s - stop) or (made and made > s - ahead):
                continue
            if not _claim(m, col):
                continue
            need = " · ยังไม่มีลิงก์ประชุม ใส่ในดีลด้วย" if (m["format"] == "video" and not meet_url(m, p)) else ""
            A._notify_agent(p, f"เตือนนัด{word}: {lead['domain']} {AP.label(m['slot_start'])} น. — อ่านใบเตรียมคุยก่อนเริ่ม 10 นาที{need}",
                            subject="เจอ.AI: เตือนนัดคุยลูกค้า", anchor=f"lead{lead['id']}",
                            card=lambda: _meet_card(p, lead, m, f"นัดคุย{word}", "เตือนนัด"))
            _to_customer(lead, "เตือนนัดคุยกับเจอ.AI", f"เตือนนัด{word} " + _detail(m, p), m, lambda: meet.reminder_card(meet.info("a", m), key == "h1", s.date() == at.date()))
            res[key] += 1
    return res


def card(p, lead) -> dict | None:
    """ข้อมูลนัดล่าสุดสำหรับการ์ดดีลในแดชบอร์ด"""
    m = latest(lead["id"], p["id"])
    if not m:
        return None
    s = AP.parse(m["slot_start"] or "")
    d = {"id": m["id"], "status": m["status"], "label": STATUS[m["status"]], "when": AP.label(m["slot_start"]) if s else "", "url": url_of(m),
         "format": FORMATS.get(m["format"], ""), "video": m["format"] == "video", "meet_url": meet_url(m, p), "own_url": m["url"] or "",
         "name": m["contact_name"] or "", "topic": __import__("app.meet", fromlist=["TOPICS"]).TOPICS.get(m["topic"] or "", ""), "attend": bool(m["attend_at"]), "cards": __import__("app.meet", fromlist=["on"]).on(), "start": m["slot_start"] or "", "past": bool(s and s <= AP.now()), "reason": m["reason"] or "", "by": m["cancelled_by"] or ""}
    if m["status"] == "offered":
        d["offered"] = [AP.label(x) for x in offered(m)]
        d["stale"] = not any((AP.parse(x) or AP.now()) > AP.now() for x in offered(m))
        d["text"] = invite_text(p, m)
    return d
