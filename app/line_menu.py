"""เมนูล่างในแชต LINE (rich menu) ตามสถานะผู้ใช้ (แผน LINE OA รอบ 8, flag line_menu)

6 แบบ: คนทั่วไป (เมนูเริ่มต้นของ OA) · ลีด · ลูกค้า · ตัวแทน · หัวหน้าทีม · ทีมงาน — คนหนึ่งมีหลายบทบาท = ใช้บทบาทสูงสุด
คนที่เป็นทั้งตัวแทนและทีมงานได้เมนูแบบมีแท็บสลับด้านบน (TABS) ด้านที่เลือกจำไว้ในตาราง line_menu_picks
ไม่ผูกกับจุดที่สถานะเปลี่ยน: ทุกนาทีเทียบว่าใครควรเห็นเมนูไหนกับที่ตั้งไว้ล่าสุด (ตาราง line_menus) แล้วตั้งเฉพาะคนที่เปลี่ยน · ไม่กินโควตาข้อความ
เมนูใช้ร่วมกันทุกคนในสถานะเดียวกัน จึงไม่มีลิงก์ส่วนตัวในปุ่ม: ปุ่มเปิดหน้าไปที่ /auth/line/menu/... (เข้าระบบด้วย LINE แล้วค่อยหาหน้าของคนนั้น) ปุ่มถามตอบเป็น postback "mn:"
sandbox ใช้ OA ตัวเดียวกับเว็บจริง → ไม่แตะเมนูเลย · ปิด flag = เอาเมนูของเราออก เมนูที่ตั้งใน LINE OA Manager กลับมาแสดงเอง
รูปเมนูสร้างด้วย scripts/build_line_menus.py (แก้ข้อความปุ่มใน MENUS แล้วต้องสร้างรูปใหม่)"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import pathlib
import re
import threading
from collections import Counter, defaultdict

import httpx

from . import db

FLAG = "line_menu"
STORE = "line_menu_ids"                                # {"menus": {key: {id, hash}}, "default": id, "old": [id], "err": "", "tried": iso}
API, DATA_API = "https://api.line.me/v2/bot", "https://api-data.line.me/v2/bot"
W, H = 2500, 1686                                      # ขนาดเต็มที่ LINE แนะนำ · 6 ช่อง (3×2)
IMG = pathlib.Path(__file__).parent / "static" / "line"
CHUNK = 500                                            # LINE รับครั้งละไม่เกิน 500 คน
RETRY_MIN = 30                                         # สร้างเมนูไม่สำเร็จ → เว้นก่อนลองใหม่ (LINE จำกัดสร้าง 100 ครั้ง/ชม.)
PREVIEW_MIN = 30
ROLES = ("guest", "lead", "customer", "agent", "team", "staff")      # น้อยไปมาก
_DATA = re.compile(r"mn:(report|meet|talk|stop|stopyes|bill|care|as-agent|as-staff)")
_LOCK = threading.Lock()

# ปุ่ม: (ชื่อ, คำอธิบายสั้น, ไอคอน, ชนิด, ค่า) · go = เข้าระบบแล้วไปหน้านั้น · web = หน้าเว็บสาธารณะ · pb = ตอบในแชต · scan = เปิดคีย์บอร์ดให้พิมพ์ที่อยู่เว็บ
_SCAN = lambda label, sub: (label, sub, "search", "scan", "")
_AGENT = [("งานวันนี้", "เรื่องที่ต้องทำก่อน", "sun", "go", "a-today"), ("ลูกค้าของฉัน", "ทุกรายแยกตามขั้น", "people", "go", "a-deals"), ("นัดคุย", "นัดที่กำลังจะถึง", "calendar", "go", "a-meet"),
          ("รายได้", "ค่าคอมและวันโอน", "coin", "go", "a-money"), ("หาลูกค้า", "รับลีดและส่งลิงก์", "search", "go", "a-find"), ("อคาเดมี่", "บทเรียนและใบรับรอง", "book", "go", "a-academy")]
MENUS = {
    "guest": {"name": "คนทั่วไป", "who": "เพิ่มเพื่อนแล้ว แต่ระบบยังไม่รู้จัก", "bar": "เมนูเจอ.AI", "items": [
        _SCAN("ตรวจเว็บฟรี", "รู้ผลใน 1 นาที"), ("ตัวอย่างรายงาน", "ดูก่อนว่าได้อะไร", "report", "web", "/?lang=th#h-sample"), ("ราคา", "แพ็กเกจและขอบเขตงาน", "tag", "web", "/services"),
        ("คุยกับทีม", "ถามได้ทุกเรื่อง", "chat", "pb", "mn:talk"), ("เข้าสู่ระบบ", "ด้วยบัญชี LINE นี้", "door", "go", "login"), ("ทำงานยังไง", "ขั้นตอนตั้งแต่ต้นจนจบ", "steps", "web", "/how-it-works")]},
    "lead": {"name": "ลีด", "who": "ตรวจเว็บแล้ว ยังไม่ได้เป็นลูกค้า รวมถึงลูกค้าที่หมดบริการ", "bar": "เมนูของคุณ", "items": [
        ("รายงานของฉัน", "ผลตรวจเว็บล่าสุด", "report", "pb", "mn:report"), ("นัดคุยกับทีม", "เลือกเวลาได้เลย", "calendar", "pb", "mn:meet"), _SCAN("ตรวจเว็บอื่น", "พิมพ์ที่อยู่เว็บ"),
        ("ราคา", "แพ็กเกจและขอบเขตงาน", "tag", "web", "/services"), ("คุยกับทีม", "ถามได้ทุกเรื่อง", "chat", "pb", "mn:talk"), ("หยุดรับข้อความ", "ถามยืนยันก่อนเสมอ", "mute", "pb", "mn:stop")]},
    "customer": {"name": "ลูกค้า", "who": "มีแพ็กเกจ ทดลองใช้ หรือยังมีบิลค้าง", "bar": "เมนูลูกค้า", "items": [
        ("รายงานเดือนนี้", "ผลที่ AI พูดถึงคุณ", "report", "go", "c-report"), ("ร่างรอตรวจ", "อ่านแล้วกดอนุมัติ", "pen", "go", "c-content"), ("บิลและใบเสร็จ", "ยอดค้างและเอกสาร", "bill", "pb", "mn:bill"),
        ("เชื่อมเพจ", "ให้โพสต์ออกเอง", "link", "go", "c-channels"), ("ติดต่อผู้ดูแล", "ตอบใน 1 วันทำการ", "chat", "pb", "mn:care"), ("แดชบอร์ด", "ภาพรวมทั้งหมด", "grid", "go", "c-home")]},
    "agent": {"name": "ตัวแทน", "who": "ตัวแทนที่เปิดใช้งานและผูก LINE แล้ว", "bar": "เมนูตัวแทน", "items": _AGENT},
    "team": {"name": "หัวหน้าทีม", "who": "ตัวแทนที่เป็นหัวหน้าทีม", "bar": "เมนูหัวหน้าทีม", "items": [
        ("ทีมของฉัน", "ใครควรช่วยก่อน", "team", "go", "a-team") if i[4] == "a-find" else i for i in _AGENT]},
    "staff": {"name": "ทีมงาน", "who": "เจ้าของระบบและทีมงานที่ผูก LINE", "bar": "เมนูทีมงาน", "items": [
        ("แดชบอร์ด", "ภาพรวมวันนี้", "grid", "go", "s-dash"), ("งานวันนี้", "เรื่องที่รอทีม", "sun", "go", "s-today"), ("ผู้ใช้ทั้งหมด", "ค้นหาและดูสถานะ", "people", "go", "s-people"),
        ("นัดคุย", "คิวนัดของทีม", "calendar", "go", "s-meet"), ("สลิปรอตรวจ", "ยืนยันยอดเงิน", "bill", "go", "s-slips"), ("ตัวแทนขาย", "ทีมและค่าคอม", "team", "go", "s-agents")]},
}
TABS = {"agent_tab": "agent", "team_tab": "team", "staff_tab": "staff"}      # เมนูแบบมีแท็บ "ตัวแทน | ทีมงาน" ด้านบน → ปุ่มข้างล่างชุดเดียวกับเมนูปกติ
TAB_H = 290                                              # สูงพอให้นิ้วกดบนมือถือ (~45pt)
SIDES = (("agent", "ตัวแทน"), ("staff", "ทีมงาน"))
BROWSER = {"c-channels"}                                  # ต้องเข้า Facebook/Google ต่อ ซึ่งไม่ให้เข้าจากหน้าต่างในแอป → เปิดเบราว์เซอร์เสมอ
AGENT_PAGES = {"today": "", "deals": "/deals", "meet": "/meet", "money": "/money", "find": "/find", "academy": "/academy", "team": "/team"}
CUSTOMER_PAGES = {"home": "", "report": "/report", "content": "/content", "channels": "/channels"}
STAFF_PAGES = {"dash": "/admin", "today": "/admin/today", "people": "/admin/people", "meet": "/admin/appointments", "slips": "/admin/payments", "agents": "/admin/sales-agents"}


# ---------------------------------------------------------------- เปิด/ปิด
def flag_on() -> bool:
    from . import flags
    return flags.enabled(FLAG)


def ready() -> bool:
    from . import line_oa
    return line_oa.available() and not line_oa.send_only()


def _store() -> dict:
    try:
        v = json.loads(db.get_setting(STORE) or "{}")
    except ValueError:
        v = {}
    return {"menus": {}, "default": "", "old": [], "err": "", "tried": "", **(v if isinstance(v, dict) else {})}


def _save(v: dict) -> None:
    db.set_setting(STORE, json.dumps(v, ensure_ascii=False))


# ---------------------------------------------------------------- เมนูแต่ละแบบ
def _base() -> str:
    from . import site_url
    return site_url.base().rstrip("/")


def _action(item: tuple) -> dict:
    from . import line_cards as LC, line_login, line_scan
    label, _, _, kind, val = item
    if kind == "scan":
        return line_scan._open_keyboard(label)
    if kind == "pb":
        return {"type": "postback", "label": label, "data": val, "displayText": label}
    if kind == "go" and val not in BROWSER and line_login.on() and line_login.liff_id():
        return {"type": "uri", "label": label, "uri": f"https://liff.line.me/{line_login.liff_id()}?to={val}"}
    return {"type": "uri", "label": label, "uri": LC.open_url(_base() + (f"/auth/line/menu/{val}" if kind == "go" else val))}


def spec(key: str) -> dict:
    return MENUS[TABS.get(key, key)]


def side(key: str) -> str:
    return "staff" if TABS.get(key, key) == "staff" else "agent"


def _tab(key: str) -> list[dict]:
    """แท็บของอีกด้าน (ด้านที่เปิดอยู่กดแล้วไม่ต้องทำอะไร) · ไม่ใส่ displayText = สลับแล้วแชตไม่รก"""
    if key not in TABS:
        return []
    i, (to, name) = next((i, s) for i, s in enumerate(SIDES) if s[0] != side(key))
    return [{"bounds": {"x": i * W // 2, "y": 0, "width": W // 2, "height": TAB_H}, "action": {"type": "postback", "label": f"สลับเป็น{name}", "data": f"mn:as-{to}"}}]


def menu_object(key: str) -> dict:
    top = TAB_H if key in TABS else 0
    m, xs, ys = spec(key), (0, 833, 1667, W), (top, top + (H - top) // 2, H)
    return {"size": {"width": W, "height": H}, "selected": True, "name": f"jerai {key}", "chatBarText": m["bar"],
            "areas": _tab(key) + [{"bounds": {"x": xs[i % 3], "y": ys[i // 3], "width": xs[i % 3 + 1] - xs[i % 3], "height": ys[i // 3 + 1] - ys[i // 3]}, "action": _action(it)}
                      for i, it in enumerate(m["items"])]}


@functools.lru_cache(maxsize=None)
def image(key: str) -> bytes:
    return (IMG / f"menu_{key}.png").read_bytes()


def art_sign(key: str) -> str:
    """ลายเซ็นของสิ่งที่อยู่ในรูป (สคริปต์สร้างรูปบันทึกไว้ เทสต์เทียบว่ารูปไม่เก่ากว่าข้อความปุ่ม)"""
    return hashlib.sha256(json.dumps([i[:3] for i in spec(key)["items"]] + ([SIDES, side(key), TAB_H] if key in TABS else []), ensure_ascii=False).encode()).hexdigest()[:16]


def _hash(key: str) -> str:
    from . import line_oa
    tok = (line_oa.config() or {}).get("token", "")                      # เปลี่ยน OA = เมนูเดิมใช้ไม่ได้ ต้องสร้างใหม่
    return hashlib.sha256(json.dumps(menu_object(key), ensure_ascii=False, sort_keys=True).encode() + image(key) + hashlib.sha256(tok.encode()).digest()).hexdigest()[:24]


# ---------------------------------------------------------------- คุยกับ LINE
def _http(method: str, url: str, **kw) -> tuple[int, dict]:
    """(สถานะ, คำตอบ) · ติดต่อไม่ได้ = 0"""
    from . import line_oa
    c = line_oa.config()
    if not c:
        return 0, {}
    head = {"Authorization": f"Bearer {c['token']}", **kw.pop("headers", {})}
    try:
        r = httpx.request(method, url, timeout=20, headers=head, **kw)
    except httpx.HTTPError as e:
        return 0, {"message": type(e).__name__}
    try:
        b = r.json()
    except ValueError:
        b = {}
    return r.status_code, b if isinstance(b, dict) else {}


def _ok(st: int) -> bool:
    return 200 <= st < 300


def _create(key: str) -> tuple[str, str]:
    """สร้างเมนู + อัปโหลดรูป · คืน (id, ข้อผิดพลาด)"""
    st, b = _http("POST", f"{API}/richmenu", json=menu_object(key))
    mid = str(b.get("richMenuId") or "")
    if not _ok(st) or not mid:
        return "", f"LINE ไม่รับเมนู{spec(key)['name']} (HTTP {st} {str(b.get('message') or '')[:80]})"
    st, b = _http("POST", f"{DATA_API}/richmenu/{mid}/content", content=image(key), headers={"Content-Type": "image/png"})
    if not _ok(st):
        _http("DELETE", f"{API}/richmenu/{mid}")
        return "", f"LINE ไม่รับรูปเมนู{spec(key)['name']} (HTTP {st} {str(b.get('message') or '')[:80]})"
    return mid, ""


def publish(keys=None, now: dt.datetime | None = None) -> str:
    """สร้างเมนูที่ยังไม่มีหรือเปลี่ยนไปบน LINE · "" = ครบ · เมนูเก่าลบทีหลังเมื่อไม่มีใครใช้แล้ว"""
    with _LOCK:
        s = _store()
        s["tried"], err = (now or dt.datetime.now()).isoformat(timespec="seconds"), ""
        for k in keys or _keys(now):
            h, cur = _hash(k), s["menus"].get(k) or {}
            if cur.get("hash") == h:
                continue
            mid, err = _create(k)
            if err:
                break
            if cur.get("id"):
                s["old"].append(cur["id"])
            s["menus"][k] = {"id": mid, "hash": h}
            _save(s)                                                     # จำทันที ล้มกลางทางก็ไม่สร้างซ้ำ
        s["err"] = err
        _save(s)
        return err


def _keys(now: dt.datetime | None = None) -> list[str]:
    """เมนูที่ต้องมีบน LINE: 6 แบบเสมอ · แบบมีแท็บสร้างเมื่อมีคนใช้ (ครบทั้งสองด้าน กดสลับแล้วเปลี่ยนทันที)"""
    both = set(_who(now)[1].values())
    return [*ROLES, *(k for k, v in TABS.items() if v in both or (v == "staff" and both))]


def _stale(s: dict, now: dt.datetime | None = None) -> bool:
    return any((s["menus"].get(k) or {}).get("hash") != _hash(k) for k in _keys(now))


def _set_default() -> str:
    s = _store()
    mid = s["menus"]["guest"]["id"]
    if s["default"] == mid:
        return ""
    st, _ = _http("POST", f"{API}/user/all/richmenu/{mid}")
    s["default"], s["err"] = (mid, "") if _ok(st) else (s["default"], f"ตั้งเมนูเริ่มต้นไม่สำเร็จ (HTTP {st})")
    _save(s)
    return s["err"]


# ---------------------------------------------------------------- ใครควรเห็นเมนูไหน
def roles(now: dt.datetime | None = None) -> dict[str, str]:
    """{LINE userId: เมนูที่ควรเห็น} ของทุกคนที่ระบบรู้จัก · เป็นทั้งตัวแทนและทีมงาน = แบบมีแท็บ ตามด้านที่เลือกล่าสุด (ยังไม่เคยเลือก = ทีมงาน)"""
    out, both = _who(now)
    if both:
        with db.get_conn() as c:
            pick = {r["user_id"]: r["side"] for r in c.execute("SELECT user_id, side FROM line_menu_picks").fetchall()}
        out.update({u: f"{a if pick.get(u) == 'agent' else 'staff'}_tab" for u, a in both.items()})
    return out


def _who(now: dt.datetime | None = None) -> tuple[dict[str, str], dict[str, str]]:
    """({LINE userId: บทบาทสูงสุด}, {คนที่เป็นทั้งตัวแทนและทีมงาน: "agent"/"team"})"""
    from . import agents as A, billing, line_oa, staff
    now, out = now or dt.datetime.now(), {}
    with db.get_conn() as c:
        rows = lambda sql: c.execute(sql).fetchall()
        friends = [r["user_id"] for r in rows("SELECT user_id FROM line_friends")]
        leads = [r["u"] for r in rows("SELECT line_user_id AS u FROM leads WHERE line_user_id IS NOT NULL UNION SELECT user_id AS u FROM line_plan_sessions WHERE lead_id IS NOT NULL")]
        owes = {r["tenant_id"] for r in rows("SELECT DISTINCT tenant_id FROM acct_docs WHERE kind='invoice' AND status IN ('open','claimed') AND tenant_id IS NOT NULL")}
        tenants = rows("SELECT x.line_user_id AS u, t.* FROM tenant_lines x JOIN tenants t ON t.id=x.tenant_id")
        agents = rows("SELECT * FROM partners WHERE line_uid IS NOT NULL AND status='active'") if A.on() else []
        idents = rows("SELECT line_user_id AS u, staff_tenant_id AS t FROM line_identities WHERE staff_tenant_id IS NOT NULL")
    out.update({u: "guest" for u in friends})
    out.update({u: "lead" for u in leads})
    for t in tenants:                                                    # หมดบริการและไม่มีบิลค้าง = กลับเป็นเมนูลีด
        if t["is_admin"] or t["disabled"]:
            continue
        tr = billing.trial(t, now)
        if billing.plan_key(t) != "free" or t["id"] in owes or (tr["on"] and not tr["expired"]):
            out[t["u"]] = "customer"
        else:
            if out.get(t["u"]) != "customer":                                # มีอีกบัญชีที่ยังใช้งานอยู่ = คงเมนูลูกค้า
                out[t["u"]] = "lead"
    for p in sorted((p for p in agents if A.is_agent(p)), key=lambda p: bool(p["is_team_lead"])):
        out[p["line_uid"]] = "team" if p["is_team_lead"] else "agent"
    sells = {p["line_uid"]: out[p["line_uid"]] for p in agents if A.is_agent(p)}
    for tid, u in [*((i["t"], i["u"]) for i in idents), *line_oa.staff_links().items()]:
        if staff.is_staff(db.get_tenant(tid)):
            out[u] = "staff"
    if line_oa.owner_id():
        out[line_oa.owner_id()] = "staff"
    return {u: r for u, r in out.items() if u}, {u: k for u, k in sells.items() if u and out[u] == "staff"}


def _rows() -> dict:
    with db.get_conn() as c:
        return {r["user_id"]: r for r in c.execute("SELECT * FROM line_menus").fetchall()}


def _blocked() -> set:
    with db.get_conn() as c:
        return {r["user_id"] for r in c.execute("SELECT user_id FROM line_friends WHERE is_friend=0").fetchall()}


def _put(uids, key: str, mid: str, until: str | None = None) -> None:
    with db.get_conn() as c:
        for u in uids:
            c.execute(db.q("INSERT INTO line_menus(user_id, menu_key, menu_id, preview_until, updated_at) VALUES(?,?,?,?,?) ON CONFLICT (user_id) DO UPDATE SET "
                           "menu_key=excluded.menu_key, menu_id=excluded.menu_id, preview_until=excluded.preview_until, updated_at=excluded.updated_at"), (u, key, mid, until, db.now()))


def forget(uid: str) -> None:
    """เพิ่มเพื่อนใหม่หรือบล็อก: LINE ไม่รับประกันว่าเมนูเดิมยังอยู่ → ลืม แล้วรอบถัดไปตั้งใหม่"""
    if uid:
        with db.get_conn() as c:
            c.execute(db.q("DELETE FROM line_menus WHERE user_id=?"), (uid,))


def _bulk(mid: str, uids: list[str]) -> bool:
    """mid ว่าง = ถอดเมนูเฉพาะคน (เห็นเมนูเริ่มต้น)"""
    st, _ = _http("POST", f"{API}/richmenu/bulk/{'link' if mid else 'unlink'}", json={**({"richMenuId": mid} if mid else {}), "userIds": uids})
    return _ok(st)


def sync(now: dt.datetime | None = None) -> dict:
    """ตั้งเมนูเฉพาะคนที่สถานะเปลี่ยน · คืน {บทบาท: จำนวนที่ตั้ง, "fail": จำนวนที่ไม่สำเร็จ}"""
    now = now or dt.datetime.now()
    s, have, off, want = _store(), _rows(), _blocked(), roles(now)
    iso, groups, res = now.isoformat(timespec="seconds"), defaultdict(list), Counter()
    for u in {*want, *have}:
        r, key = have.get(u), want.get(u, "guest")
        if u in off or (r and r["preview_until"] and r["preview_until"] > iso):
            continue
        if key in TABS and key not in s["menus"]:                       # เพิ่งมีสองบทบาทระหว่างรอบนี้ → รอบหน้าสร้างเมนูแล้วค่อยตั้ง
            continue
        mid = "" if key == "guest" else s["menus"][key]["id"]
        if (r["menu_id"] if r else "") != mid:
            groups[(key, mid)].append(u)
    for (key, mid), us in groups.items():
        for i in range(0, len(us), CHUNK):
            part = us[i:i + CHUNK]
            if _bulk(mid, part):
                _put(part, key, mid)
                res[key] += len(part)
            else:
                res["fail"] += len(part)
    return dict(res)


def _expire_previews(now: dt.datetime) -> None:
    """หมดเวลาลอง → ถอดเมนูที่ลองไว้ (เปิดใช้อยู่ รอบ sync ถัดไปตั้งเมนูจริงให้)"""
    iso = now.isoformat(timespec="seconds")
    us = [u for u, r in _rows().items() if r["preview_until"] and r["preview_until"] <= iso]
    if us and _bulk("", us):
        for u in us:
            forget(u)


def _clean_old() -> None:
    s = _store()
    if not s["old"]:
        return
    used = {r["menu_id"] for r in _rows().values()} | {s["default"]}
    keep = [m for m in s["old"] if m in used]
    for m in s["old"]:
        if m not in used:
            _http("DELETE", f"{API}/richmenu/{m}")                       # ลบไม่ได้ (เปลี่ยน OA แล้ว) ก็ไม่ต้องตามต่อ
    s["old"] = keep
    _save(s)


def run(now: dt.datetime | None = None) -> dict:
    """เรียกทุกนาทีจาก agent_rollout.run_jobs"""
    now = now or dt.datetime.now()
    if not ready():
        return {}
    _expire_previews(now)
    if not flag_on():
        return {}
    s = _store()
    if _stale(s, now):                                                        # ออกรุ่นใหม่ที่เปลี่ยนปุ่มหรือรูป → อัปเดตเอง
        if s["err"] and s["tried"] > (now - dt.timedelta(minutes=RETRY_MIN)).isoformat(timespec="seconds"):
            return {}
        if publish(now=now):
            return {"err": 1}
    if _set_default():
        return {"err": 1}
    res = sync(now)
    if not res.get("fail"):
        _clean_old()
    return res


def switch(to: bool) -> str:
    """"" = สำเร็จ"""
    from . import flags, line_oa
    if to:
        if line_oa.send_only():
            return "เครื่องทดสอบใช้ OA เดียวกับเว็บจริง จึงเปลี่ยนเมนูไม่ได้"
        if not line_oa.available():
            return "ยังเปิดไม่ได้: ตั้งค่า LINE OA ก่อน"
        err = publish() or _set_default()
        if err:
            return err
        flags.set_enabled(FLAG, True)
        n = sync().get("fail")
        return f"เปิดแล้ว แต่ LINE ยังไม่รับเมนูของ {n} คน ระบบจะลองใหม่ทุกนาที" if n else ""
    flags.set_enabled(FLAG, False)
    if not ready():
        return ""
    fail, us = False, [u for u, r in _rows().items() if r["menu_id"]]
    for i in range(0, len(us), CHUNK):
        if _bulk("", us[i:i + CHUNK]):
            for u in us[i:i + CHUNK]:
                forget(u)
        else:
            fail = True
    st, _ = _http("DELETE", f"{API}/user/all/richmenu")
    if _ok(st):
        s = _store()
        s["default"] = ""
        _save(s)
    return "ปิดแล้ว แต่ LINE ยังถอดเมนูออกไม่ครบ กดปิดอีกครั้งในอีกสักครู่" if fail or not _ok(st) else ""


def resync() -> str:
    """ตั้งเมนูให้ทุกคนใหม่ (ใช้เมื่อมีคนลบเมนูใน LINE หรือเมนูไม่ขึ้น)"""
    if not (ready() and flag_on()):
        return "เปิดใช้เมนูก่อน"
    s = _store()
    s["old"], s["menus"], s["default"] = [*s["old"], *(m["id"] for m in s["menus"].values())], {}, ""
    _save(s)
    err = publish() or _set_default()
    if err:
        return err
    with db.get_conn() as c:
        c.execute("DELETE FROM line_menus WHERE preview_until IS NULL")
    n = sync().get("fail")
    if not n:
        _clean_old()
    return f"LINE ยังไม่รับเมนูของ {n} คน ระบบจะลองใหม่ทุกนาที" if n else ""


def try_mine(uid: str, key: str, now: dt.datetime | None = None) -> tuple[bool, str]:
    """ลองเมนูใน LINE ของคนที่กดคนเดียว · ครบ 30 นาทีกลับเป็นของเดิมเอง"""
    from . import line_oa
    if line_oa.send_only():
        return False, "เครื่องทดสอบใช้ OA เดียวกับเว็บจริง จึงเปลี่ยนเมนูไม่ได้"
    if not line_oa.available():
        return False, "ยังไม่ได้เชื่อม LINE OA (ใส่ Channel access token ในหน้าตั้งค่าก่อน)"
    if not uid:
        return False, "ยังไม่ได้ผูก LINE ของคุณ ให้เจ้าของเพิ่มคุณเป็นผู้รับแจ้งเตือนในหน้าตั้งค่า"
    if key not in MENUS:
        return False, "ไม่พบเมนูนี้"
    err = publish((key,), now)
    if err:
        return False, err
    mid = _store()["menus"][key]["id"]
    st, _ = _http("POST", f"{API}/user/{uid}/richmenu/{mid}")
    if not _ok(st):
        return False, f"LINE ไม่ตั้งเมนูให้ (HTTP {st}) เช็กว่าคุณเพิ่ม OA เป็นเพื่อนอยู่"
    _put([uid], key, mid, ((now or dt.datetime.now()) + dt.timedelta(minutes=PREVIEW_MIN)).isoformat(timespec="seconds"))
    return True, f"ตั้งเมนู{MENUS[key]['name']}ใน LINE ของคุณแล้ว เปิดแชตเจอ.AI บนมือถือได้เลย ครบ {PREVIEW_MIN} นาทีจะกลับเป็นเมนูเดิมเอง"


def try_end(uid: str) -> tuple[bool, str]:
    r = _rows().get(uid)
    if not r or not r["preview_until"]:
        return True, "ไม่มีเมนูที่ลองอยู่"
    if not _bulk("", [uid]):
        return False, "LINE ยังไม่ถอดเมนู ลองกดอีกครั้ง"
    forget(uid)
    if flag_on() and ready():
        sync()
    return True, "เลิกลองแล้ว เมนูใน LINE ของคุณกลับเป็นของเดิม"


def view(uid: str) -> dict:
    """ข้อมูลหน้าแอดมิน"""
    from . import line_oa
    off, r, s = _blocked(), _rows().get(uid) if uid else None, _store()
    n = Counter(k for u, k in roles().items() if u not in off)
    tabs = sum(n[k] for k in TABS)
    n.update({v: n[k] for k, v in TABS.items()})
    kinds = {"go": "เปิดหน้าเว็บ", "web": "เปิดหน้าเว็บ", "pb": "ตอบในแชต", "scan": "เปิดช่องพิมพ์"}
    return {"on": flag_on(), "sandbox": line_oa.send_only(), "ready": line_oa.available(), "err": s["err"], "mine": bool(uid), "tabs": tabs, "trying": r["menu_key"] if r and r["preview_until"] and r["preview_until"] > db.now() else "",
            "menus": [{"key": k, "name": m["name"], "who": m["who"], "bar": m["bar"], "n": n[k], "items": [{"label": i[0], "how": kinds[i[3]]} for i in m["items"]]} for k, m in MENUS.items()]}


# ---------------------------------------------------------------- ปุ่มที่เปิดหน้าเว็บ (เส้นทางอยู่ใน line_login_web.line_menu_go)
def agent_path(p, page: str) -> str:
    """หน้าของตัวแทนคนนี้ · ตัวแทนแบบแนะนำลูกค้าไม่มีปฏิทินนัด = ไปหน้าลูกค้าของฉัน · เมนูค้างหลังพ้นหัวหน้าทีม = หน้าแรก"""
    from . import agents as A
    if page == "meet" and not A.closing_for(p):
        page = "deals"
    if page == "team" and not p["is_team_lead"]:
        page = "today"
    return f"/agent/{p['token']}{AGENT_PAGES.get(page, '')}"


def customer_path(t, page: str) -> str:
    bs = db.list_brands(t["id"]) if t and not t["is_admin"] else []
    return f"/brands/{bs[0]['id']}{CUSTOMER_PAGES.get(page, '')}" if bs else "/app"


# ---------------------------------------------------------------- ปุ่มที่ตอบในแชต
def postback(uid: str, data: str, token: str | None) -> str:
    """ใช้ reply token ทุกครั้ง (ไม่กินโควตา) · ตอบแม้ปิด flag แล้ว เพราะเมนูเก่าอาจค้างในเครื่องลูกค้า"""
    m = _DATA.fullmatch(data or "")
    if not m or not uid:
        return "postback_ignored"
    return {"report": _report, "meet": _meet, "talk": _talk, "stop": _stop, "stopyes": _stop_yes, "bill": _bill, "care": _care, "as-agent": _as_agent, "as-staff": _as_staff}[m.group(1)](uid, token)


def _say(token, title: str, text: str = "", tone: str = "blue", extra: list[dict] | None = None) -> None:
    from . import line_cards as LC, line_oa
    line_oa.reply_messages(token, [LC.result(title, text, tone, extra=extra)])


def _name(uid: str) -> str:
    i = db.get_line_identity(uid)
    return f"คุณ{i['display_name']}" if i and i["display_name"] else "เพื่อนใน LINE"


def _as(uid: str, token, to: str) -> str:
    """แท็บสลับตัวแทน/ทีมงาน · สำเร็จ = เมนูเปลี่ยนเอง ไม่ตอบในแชต · สิทธิ์เช็กใหม่ทุกครั้ง เพราะเมนูเก่าอาจค้างในเครื่อง"""
    if roles().get(uid) not in TABS:
        _say(token, "LINE นี้มีเมนูเดียวครับ", "แท็บสลับใช้ได้เฉพาะคนที่เป็นทั้งตัวแทนและทีมงาน")
        return "menu_switch_none"
    if not (flag_on() and ready()):
        _say(token, "ตอนนี้ปิดใช้เมนูอยู่ครับ", "เปิดได้ที่หน้าเมนู LINE ในหลังบ้าน")
        return "menu_switch_off"
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO line_menu_picks(user_id, side, updated_at) VALUES(?,?,?) ON CONFLICT (user_id) DO UPDATE SET side=excluded.side, updated_at=excluded.updated_at"), (uid, to, db.now()))
    key = roles()[uid]
    if not publish((key,)):
        mid = _store()["menus"][key]["id"]
        if _ok(_http("POST", f"{API}/user/{uid}/richmenu/{mid}")[0]):
            _put([uid], key, mid)
            return "menu_switched"
    _say(token, "ยังสลับเมนูไม่ได้ครับ", "LINE ไม่ตอบ ระบบจะลองให้อีกครั้งใน 1 นาที")
    return "menu_switch_wait"


def _as_agent(uid: str, token) -> str:
    return _as(uid, token, "agent")


def _as_staff(uid: str, token) -> str:
    return _as(uid, token, "staff")


def _once(what: str, uid: str) -> bool:
    """กดซ้ำในชั่วโมงเดียวกันไม่แจ้งทีมซ้ำ"""
    from . import deal_line
    return deal_line._claim(f"mn:{what}:{uid}:{db.now()[:13]}", 0, "menu")


def _report(uid: str, token) -> str:
    from . import line_oa, line_scan, meet
    lead = db.get_lead_by_line_user(uid) or meet.lead_of(uid)
    if not lead:
        _say(token, "ยังไม่มีรายงานของคุณ", "พิมพ์ที่อยู่เว็บ เช่น example.co.th ในแชตนี้ เราตรวจให้ฟรี")
        return "menu_report_none"
    if not lead["audit_json"]:
        _say(token, "กำลังตรวจเว็บอยู่ครับ", f"{lead['domain']} ใช้เวลาราว 1 นาที แล้วกดเมนูนี้อีกครั้ง")
        return "menu_report_wait"
    line_oa.reply_messages(token, line_scan.report_messages(lead))
    return "menu_report"


def _meet(uid: str, token) -> str:
    from . import line_plan, meet
    return meet.text(uid, "นัดคุย", token) or line_plan.text(uid, "นัดคุย", token) or _talk(uid, token, "อยากนัดคุย")


def _talk(uid: str, token, what: str = "อยากคุยกับทีม") -> str:
    from . import meet, pipeline
    if _once("talk", uid):
        lead = db.get_lead_by_line_user(uid) or meet.lead_of(uid)
        if not lead:
            pipeline.alert_admins(f"💬 {_name(uid)} กดเมนู LINE: {what} (ยังไม่เคยตรวจเว็บ) ตอบใน LINE OA ได้เลย", "/admin/people", "lead")
        elif lead["unsub_at"] or lead["status"] in ("unsubscribed", "won"):
            db.add_lead_event(lead["id"], "wants_call", f"ลูกค้ากดเมนู LINE: {what}", "customer")
            pipeline.alert_admins(f"💬 {lead['domain']} กดเมนู LINE: {what}" + (" (เคยขอหยุดรับข้อความ)" if lead["unsub_at"] else ""), f"/admin/leads/{lead['id']}", "lead")
        else:
            pipeline.lead_replied(lead, what, via="LINE")
    _say(token, "แจ้งทีมแล้วครับ", "พิมพ์เรื่องที่อยากถามทิ้งไว้ในแชตนี้ได้เลย ทีมจะตอบภายใน 1 วันทำการ", "green")
    return "menu_talk"


def _my_leads(uid: str) -> list:
    return [l for l in (db.get_lead(i) for i in db.leads_of_line_user(uid)) if l]


def _stop(uid: str, token) -> str:
    from . import line_cards as LC
    ls = _my_leads(uid)
    if not ls or all(l["unsub_at"] for l in ls):
        _say(token, "หยุดส่งข้อความให้อยู่แล้วครับ" if ls else "เราไม่ได้ส่งข้อความติดตามถึงคุณอยู่ครับ", "ถ้าอยากคุยเมื่อไร กด \"คุยกับทีม\" ได้เลย")
        return "menu_stop_already"
    _say(token, "หยุดรับข้อความติดตามไหมครับ", "ยังพิมพ์คุยและตรวจเว็บได้เหมือนเดิม นัดที่จองไว้ไม่ถูกยกเลิก",
         extra=[LC._box("vertical", [LC._btn("หยุดรับข้อความ", {"type": "postback", "label": "หยุดรับข้อความ", "data": "mn:stopyes", "displayText": "ยืนยันหยุดรับข้อความ"}, True, LC.TONES["blue"][0])], margin="lg")])
    return "menu_stop_ask"


def _stop_yes(uid: str, token) -> str:
    from . import line_plan, pipeline
    ls = [l for l in _my_leads(uid) if not l["unsub_at"]]
    s = db.get_line_session(uid)
    if s and s["plan_id"] and s["step"] != "stopped":
        line_plan.stop(uid, s, None)                                     # คำขอแผน: ปิดคำขอและถอนการรับข่าวสารด้วย
    for l in ls:
        if l["status"] == "won":                                         # เคยเป็นลูกค้า: ไม่เปลี่ยนผลการขาย แค่หยุดติดต่อ
            db.update_lead(l["id"], consent=0, unsub_at=db.now())
            db.add_lead_event(l["id"], "unsubscribed", "", "customer")
        else:
            pipeline.unsubscribe(l, "customer")
    if ls:
        db.notify_admins("⛔ " + " · ".join(l["domain"] for l in ls[:3]) + " ขอหยุดรับข้อความจากเมนู LINE", f"/admin/leads/{ls[-1]['id']}", "lead")
    _say(token, "หยุดส่งข้อความติดตามแล้วครับ", "ถ้าเปลี่ยนใจ กด \"คุยกับทีม\" ในเมนูได้ทุกเมื่อ", "green")
    return "menu_stopped"


def _bill(uid: str, token) -> str:
    from . import line_cards as LC, line_oa
    ts = db.tenants_of_line(uid)
    docs = [d for t in ts for d in db.list_acct_docs(tenant_id=t["id"], limit=50)]
    owe = [d for d in docs if d["kind"] == "invoice" and d["status"] in ("open", "claimed")]
    paid = next((d for d in docs if d["kind"] == "receipt" and d["status"] != "void"), None)
    if not owe and not paid:
        _say(token, "ยังไม่มีบิลหรือใบเสร็จครับ", "มีเอกสารใหม่เมื่อไร กดเมนูนี้ดูได้เลย" if ts else "บัญชี LINE นี้ยังไม่ได้ผูกกับบัญชีลูกค้า")
        return "menu_bill_none"
    day = lambda s: LC.day(dt.date.fromisoformat(str(s)[:10])) if s else "-"
    base, cards = _base(), []
    for d in sorted(owe, key=lambda x: str(x["due_date"] or ""))[:3]:
        wait = d["status"] == "claimed"
        cards.append(LC.money("บิล", "ได้รับสลิปแล้ว รอตรวจยอด" if wait else "บิลที่รอชำระ", d["total"], label="ยอดตามบิล" if wait else "ยอดที่ต้องชำระ", due="" if wait else f"ครบกำหนด {day(d['due_date'])}",
                              rows=[("เลขที่", d["number"])], tone="blue" if wait else "orange", buttons=[LC.btn_url("ดูบิล" if wait else "ดูบิลและชำระ", LC.open_url(f"{base}/bill/{d['token']}"), True, "blue" if wait else "orange")]))
    if paid:
        t = db.get_tenant(paid["tenant_id"])
        until = [("ใช้ได้ถึง", day(t["paid_until"]))] if t and t["paid_until"] else []
        cards.append(LC.money("ใบเสร็จ", "ใบเสร็จล่าสุด", paid["total"], label="ยอดที่ได้รับ", rows=[("เลขที่", paid["number"]), ("วันที่", day(paid["paid_at"] or paid["created_at"])), *until], tone="green",
                              buttons=[LC.btn_url("เปิดใบเสร็จ", LC.open_url(f"{base}/doc/{paid['token']}"), True, "green")]))
    line_oa.reply_messages(token, cards)
    return "menu_bill"


def _care(uid: str, token) -> str:
    from . import agents as A, deal_line as D, line_cards as LC, pipeline
    t = next(iter(db.tenants_of_line(uid)), None)
    if not t:
        return _talk(uid, token)
    with db.get_conn() as c:
        q = c.execute(db.q("SELECT lead_id FROM quotes WHERE tenant_id=? AND status='paid' ORDER BY id DESC LIMIT 1"), (t["id"],)).fetchone()
    lead = db.get_lead(q["lead_id"]) if q and q["lead_id"] else None
    p = db.get_partner(t["owner_partner_id"]) if t["owner_partner_id"] else None if t["owner_staff_id"] else D._agent(lead) if lead else None
    p = p if p is not None and A.on() and A.is_agent(p) and p["status"] == "active" else None
    boss = db.get_tenant(t["owner_staff_id"]) if t["owner_staff_id"] and p is None else None
    who, dom = A.name_of(p) if p is not None else (boss["name"] if boss and boss["name"] else "ทีมเจอ.AI"), (lead["domain"] if lead else t["name"] or t["email"])
    if _once("care", uid):
        link, text = f"/admin/leads/{lead['id']}" if lead else "/admin/people?tab=customer", f"💬 {dom} กดติดต่อผู้ดูแลจากเมนู LINE"
        if lead:
            db.add_lead_event(lead["id"], "wants_call", "ลูกค้ากดติดต่อผู้ดูแล (เมนู LINE)", "customer")
        if p is not None:
            from . import agent_line as L
            A._notify_agent(p, text, subject="เจอ.AI: ลูกค้าอยากคุย", anchor="mycust",
                            card=lambda: LC.event("ลูกค้าของคุณ", "ลูกค้าอยากคุยกับคุณ", who=dom, body="กดติดต่อผู้ดูแลจากเมนู LINE ติดต่อกลับภายใน 1 วันทำการ", text=LC.alt("ลูกค้าของคุณ", f"{dom} อยากคุยกับคุณ"),
                                                  buttons=[L.link(p, "เปิดลูกค้า", "/deals", True, "orange")]))
        (db.notify_admins if p is not None else pipeline.alert_admins)(text, link, "lead")
    _say(token, f"แจ้ง{'คุณ' + who if p is not None and not who.startswith('คุณ') else who} แล้วครับ", "จะติดต่อกลับภายใน 1 วันทำการ พิมพ์เรื่องที่อยากคุยทิ้งไว้ในแชตนี้ได้เลย", "green")
    return "menu_care"
