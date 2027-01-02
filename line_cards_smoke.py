"""ทดสอบชุดการ์ด LINE กลาง: แม่แบบ T1–T8 ถูกข้อกำหนด Flex · แจ้งแอดมิน/ทีมเป็นการ์ด ไม่ตัดเนื้อหา · การ์ดไม่ผ่าน = ข้อความล้วน
· แกลเลอรีส่งได้เฉพาะเข้า LINE ของคนที่กด · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-cards-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""; os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"; os.environ["PUBLIC_BASE_URL"] = "https://jor.test"
for k in list(os.environ):
    if k.startswith(("GEO_FLAG_", "SMTP", "STRIPE")):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.pipeline as P, app.line_oa as LO, app.line_cards as LC, app.line_preview as LV, app.mailer as M, app.execs as E
from app.main import app
db.init_db(); M.config = lambda: None
POSTS, OK = [], [lambda payload: True]
LO._post = lambda path, payload: POSTS.append((path, payload)) or OK[0](payload)
LO.save_config("tok", "sec")
PROPS = {"text": {"type", "text", "size", "color", "wrap", "weight", "align", "margin", "flex", "maxLines", "adjustMode", "gravity"},
         "box": {"type", "layout", "contents", "spacing", "margin", "flex", "width", "height", "cornerRadius", "backgroundColor", "borderWidth", "borderColor", "paddingAll", "paddingTop", "paddingBottom",
                 "paddingStart", "paddingEnd", "action", "justifyContent", "alignItems"},
         "filler": {"type"}, "separator": {"type", "color", "margin"}, "image": {"type", "url", "size", "aspectRatio", "aspectMode"}}


def check(m, limit=20):
    """ข้อกำหนดที่ทำให้ LINE ปฏิเสธทั้งข้อความ (developers.line.biz · Flex Message)"""
    raw = json.dumps(m, ensure_ascii=False)
    assert len(raw.encode()) < 30000 and 0 < len(m["altText"]) <= 400 and m["contents"]["type"] == "bubble"
    def walk(x, parent=None):
        t = x["type"]; assert t in PROPS and set(x) <= PROPS[t], (t, set(x) - PROPS[t])
        if t == "text":
            assert x["text"] and x.get("size", "md") in LV.SIZES, x
        if t == "box":
            assert x["layout"] in ("vertical", "horizontal", "baseline") and x["contents"], x
            assert parent != "baseline" and (x["layout"] != "baseline" or all(c["type"] == "text" for c in x["contents"])), "baseline ใส่ box ไม่ได้"
        if t == "image":
            assert x["url"].startswith("https://") and (x["url"].endswith("/q/sample/qr.png") or os.path.exists("app" + x["url"].split("jor.test")[1])), x
        a = x.get("action")
        if a:
            assert 0 < len(a["label"]) <= limit and (a["type"] != "uri" or a["uri"].startswith("https://") and len(a["uri"]) < 1000), a
        for k, v in x.items():
            assert "olor" not in k or re.fullmatch(r"#[0-9A-Fa-f]{6}", v), (k, v)
        for c in x.get("contents", []):
            walk(c, x.get("layout"))
    for part in ("header", "hero", "body", "footer"):
        if part in m["contents"]:
            walk(m["contents"][part])
    return raw


def words(m):
    out = []
    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "text": out.append(x["text"])
            [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
    walk(m["contents"]); return " ".join(out)


# ---------- แม่แบบทุกใบ ----------
g = LC.gallery()
assert {x["code"] for x in g} == {f"T{i}" for i in range(1, 9)} and len({x["key"] for x in g}) == len(g)
for x in g:
    check(x["message"]); h = LV.render(x["message"]); assert "flex-card" in h and "None" not in h, x["key"]
# ค่าว่าง/ค่ายาว/จำนวนเกิน ไม่ทำให้การ์ดผิดรูปแบบ
long = "ร้านตัวอย่างชื่อยาวมาก " * 12
for m in (LC.event("ป้าย", long, who=long, rows=[(long, long)] * 9, body=long), LC.event("ป้าย", "หัวข้อ"), LC.metric("ป้าย", "หัวข้อ", "0", pct=0, points=[long] * 9), LC.metric("ป้าย", "หัวข้อ", "9", pct=300),
          LC.ticket("นัด", "หัวข้อ", dt.datetime(2027, 1, 7, 14, 0)), LC.money("บิล", "หัวข้อ", 1234.5), LC.progress("งาน", "หัวข้อ", ["ก", "ข", "ค", "ง"], 4), LC.progress("งาน", "หัวข้อ", ["ก"] * 9, 99),
          LC.summary("สรุป", "หัวข้อ"), LC.summary("สรุป", "หัวข้อ", stats=[("ก", 1)] * 9, items=[{"title": long, "sub": long}] * 9, more={"label": "ดูทั้งหมด", "url": "https://jor.test/a"}),
          LC.result("หัวข้อ", ""), LC.invite("ชวน", "หัวข้อ", ["1"] * 9)):
    check(m)
assert LC.baht(12900) == "฿12,900" and LC.baht("1234.5") == "฿1,234.50" and LC.when(dt.datetime(2027, 1, 7, 14, 0)) == "พฤ. 7 ม.ค. 14:00"
assert LC.open_url("https://a.b/x?y=1#z") == "https://a.b/x?y=1&openExternalBrowser=1#z"
# ข้อความจากลูกค้าอยู่ในหน้าพรีวิวแบบหนี HTML แล้ว
assert "<script>" not in LV.render(LC.event("x", "<script>alert(1)</script>", who='"><img src=x>')) and "<img" not in LV.render(LC.event("x", "y", who='"><img src=x>'))
print("templates: T1–T8 ถูกข้อกำหนด · ค่าว่าง/ยาว/เกินจำนวน · หนี HTML OK")

# ---------- แจ้งแอดมิน: ข้อความเดิม → การ์ด ----------
CASES = [("💳 a.co.th แจ้งชำระ 5,000 บาท (Q1) — เช็กบัญชีแล้วอนุมัติ", "การเงิน", "green"), ("⚠️ a.co.th ค้างชำระ INV1 4,900 บาท มา 7 วัน — ควรโทรตาม", "ค้างชำระ", "red"),
         ("📅 a.co.th รายปีจะต่ออายุ 2027-01-30 — ส่งอีเมลแจ้งลูกค้าแล้ว", "ต่ออายุ", "blue"), ("📅 ลูกค้ายกเลิกนัด พฤ. 7 ม.ค. 14:00: a.co.th", "นัดหมาย", "blue"),
         ("🎯 ลูกค้าเป้าหมายใหม่จากตรวจเว็บฟรี: a.co.th · คุณเอ", "ลีดใหม่", "orange"), ("🧑‍💼 คุณบี สมัครเป็นตัวแทนขาย — อนุมัติที่หน้าตัวแทน", "ตัวแทน", "plum"),
         ("⛔ a.co.th ยกเลิกการสมัครรายเดือน (Stripe) — ลดแผนแล้ว", "ลูกค้าหยุด", "red"), ("ตัวแทน บี ยังไม่กรอกใบส่งต่อ a.co.th เกิน 24 ชม.", "แจ้งเตือน", "orange"),
         ("⏰ เลยกำหนด (วันนี้ 10:00): โทรคุยแผน — a.co.th · คุณเอ · 0800000000 [โทร · อยากคุย]", "ถึงกำหนด", "orange"),
         ("💬 a.co.th ตอบกลับผ่าน LINE: " + "ขอถามหน่อย\nมี 2 เรื่อง · ราคา · เวลา · เงื่อนไข · สัญญา · อื่น ๆ", "ข้อความลูกค้า", "orange"), ("🔥 " + "ก" * 300, "ลูกค้าอยากคุย", "orange")]
for msg, tag, tone in CASES:
    assert LC.classify(msg)[:2] == (tag, tone), (msg, LC.classify(msg)); m = LC.alert(msg, "https://jor.test/admin/leads/5#brief"); check(m)
    assert m["altText"].startswith(f"[{tag}] ") and "openExternalBrowser=1#brief" in json.dumps(m) and "เปิดลีด" in words(m)
    got = re.sub(r"[\s…]", "", words(m)); lost = [w for w in re.split(r"\s+", LC.classify(msg)[2]) if len(w) < 200 and w != "บาท" and w.strip("·—:") and w.rstrip(":") not in got]
    assert not lost and got.count("ก") >= min(msg.count("ก"), 300), (msg, lost)                       # ไม่มีคำไหนหายจากการ์ด
t = words(LC.alert(CASES[0][0])); assert t.count("5,000") == 1 and " a.co.th แจ้งชำระ (Q1)" in t, t                  # ยอดเงินบอกครั้งเดียว · ชื่อเว็บแยกบรรทัด
assert "฿5,000" in words(LC.alert(CASES[0][0])) and "เช็กบัญชีแล้วอนุมัติ" in words(LC.alert(CASES[0][0])) and all(w in words(LC.alert(CASES[9][0])) for w in ("ขอถามหน่อย", "สัญญา", "อื่น ๆ"))
check(LC.alert("", "")); check(LC.alert("🔥", ""))

LO.set_owner("UOWNER"); POSTS.clear()
P.alert_admins(CASES[0][0], "/admin/leads/5"); assert len(POSTS) == 1 and POSTS[0][1]["to"] == "UOWNER" and POSTS[0][1]["messages"][0]["type"] == "flex"
OK[0] = lambda payload: payload["messages"][0]["type"] == "text"; POSTS.clear()                 # LINE ปฏิเสธการ์ด → ข้อความล้วนยังถึง
P.alert_admins(CASES[0][0], "/admin/leads/5"); assert [p[1]["messages"][0]["type"] for p in POSTS] == ["flex", "text"] and "/admin/leads/5" in POSTS[1][1]["messages"][0]["text"]
OK[0] = lambda payload: True; keep = LC.alert; LC.alert = lambda *a: 1 / 0; POSTS.clear()             # สร้างการ์ดพัง → ข้อความล้วน
P.alert_admins("ทดสอบ", "/admin/leads/5"); assert POSTS[0][1]["messages"][0]["type"] == "text"; LC.alert = keep
print("alerts: อีโมจิ/คำ → ป้ายและสี · เนื้อหาครบ · การ์ดไม่ผ่าน = ข้อความล้วน OK")

# ---------- สรุปเช้า + ตอบในแชต ----------
db.add_decision("ceo", "quote", "ส่งใบเสนอราคา a.co.th", "x", {}); POSTS.clear(); r = E.morning_digest("https://jor.test")
ms = POSTS[-1][1]["messages"]; check(ms[0]); assert "LINE" in r["sent_to"] and [m["type"] for m in ms] == ["flex", "text"] and "ส่งใบเสนอราคา a.co.th" in words(ms[0]) and ms[1]["text"].startswith(r["text"][:200])
def say(uid, t):
    POSTS.clear(); P.handle_line_webhook({"events": [{"type": "message", "source": {"userId": uid}, "replyToken": "rt", "message": {"type": "text", "text": t}}]}); return POSTS[0][1]["messages"][0]
P._spawn = lambda f: None
assert "ผูกบัญชีเจ้าของแล้ว" in words(say("UOWNER", LO.link_code())) and "กำลังตรวจ new.co.th" in words(say("Ucust", "new.co.th"))
print("digest + chat replies: การ์ดสรุปเช้าพร้อมข้อความเต็ม · ตอบผูก LINE และรับตรวจเป็นการ์ด OK")

# ---------- แกลเลอรี ----------
def user(mail, **k):
    tid = db.create_tenant(mail, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), mail.split("@")[0], **k); c = TestClient(app); c.post("/login", data={"email": mail, "password": "pw123456"}); return tid, c
_, own = user("own@t.local", is_admin=True); page = own.get("/admin/line/cards"); assert page.status_code == 200
assert page.text.count('class="lc"') == len(g) and 'href="/admin/line/cards"' in page.text and "ส่งเข้า LINE ของฉัน" in page.text
if os.environ.get("CARDS_HTML"):
    open(os.environ["CARDS_HTML"], "w", encoding="utf-8").write(page.text)
tok = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
send = lambda c, key, t=tok: c.post(f"/admin/line/cards/{key}/send", data={"csrf_token": t}, follow_redirects=False)
POSTS.clear(); assert "notice=" in send(own, "ticket").headers["location"] and len(POSTS) == 1 and POSTS[0][1]["to"] == "UOWNER" and POSTS[0][1]["messages"][0]["altText"].startswith("[ทดสอบ] ")
POSTS.clear(); assert "err=" in send(own, "nope").headers["location"] and send(own, "ticket", "bad").status_code == 403 and not POSTS
sid, st = user("sell@t.local", is_admin=True); db.set_staff(sid, "sales"); sp = st.get("/admin/line/cards")               # ฝ่ายขายดูได้ แต่ยังไม่ผูก LINE = ส่งไม่ได้
stok = re.search(r'name="csrf_token" value="([^"]+)"', sp.text)[1]; assert sp.status_code == 200 and "ยังไม่ได้ผูก LINE ของคุณ" in sp.text and "err=" in send(st, "ticket", stok).headers["location"] and not POSTS
LO.link_staff(sid, "USELL"); assert "notice=" in send(st, "ticket", stok).headers["location"] and [p[1]["to"] for p in POSTS] == ["USELL"]; POSTS.clear()
_, cust = user("cust@t.local"); assert cust.get("/admin/line/cards", follow_redirects=False).status_code in (302, 303)
assert TestClient(app).post("/admin/line/cards/ticket/send", follow_redirects=False).status_code in (302, 303, 403) and not POSTS
print("gallery: ครบทุกแม่แบบ · ส่งเข้า LINE ของคนที่กดเท่านั้น · CSRF · ลูกค้าเปิดไม่ได้ OK")
print("line_cards_smoke OK")
