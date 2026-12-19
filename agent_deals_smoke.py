"""ทดสอบช่วง B ของตัวแทนปิดการขายเอง (flag agent_closing)
· แบบฟอร์มหลังคุย 5 ช่อง → สถานะคุยแล้ว · แนะนำภาษา/รอบจ่าย (กรอกเมนูใบเสนอราคาให้) · ร่างสรุป (ไม่มีผู้ตัดสินใจ) · คำสัญญาถูกปฏิเสธ
· สรุปขึ้นหน้าข้อเสนอเมื่อเลือกให้แสดง (ภาษาไทย) · ลีดคนอื่นเปิดไม่ได้ · ต้องมี CSRF
· ติดตามวันที่ 1-3-7-14: ขึ้นตามวัน · ร่างข้อความ · กดติดตามแล้วหาย · รอบรายวันแจ้งครั้งเดียว · ลูกค้าเปิดดู = แจ้งตัวแทน
  · ขอไม่รับ/ยืนยันใบแล้ว = หยุด · ครบ 14 วันแล้ว = ชวนตัดสิน · รอจังหวะถึงวัน = แจ้ง
· ขอความช่วยเหลือ: หมวด · SLA 4 ชม. ทำการ · ทีมตอบ → แจ้งตัวแทน · ฝ่ายขายไม่เห็นชื่อเว็บลูกค้า · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-deals-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.partners as PT
import app.pipeline as P
import app.agent_deals as AD
import app.execs as X
from app.main import app
from agent_dash_pages import dash_all

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
ALERTS, NOTES = [], []
P.alert_admins = lambda *a, **kw: ALERTS.append(a[0] if a else "")
P._send_text = lambda lead, subject, body, plain=False: "อีเมล"
AG._notify_agent = lambda p, text, **k: NOTES.append((p["id"], text, k.get("anchor")))
X.set_mandate("refund_days", 0)
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()


def staff(email, role):
    tid = db.create_tenant(email, PW, email.split("@")[0], is_admin=True)
    db.set_staff(tid, role)
    cl = TestClient(app)
    assert cl.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return cl


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login_as(p):
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    return cl


owner = staff("owner@d.test", "owner")
sales = staff("sa@d.test", "sales")
F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
ag = []
for nm, em in (("Agent Ann", "ann@d.test"), ("Agent Bee", "bee@d.test")):
    AG.apply(nm, em, "0812345678")
    p = db.find_partner(email=em); PT.activate(p, "owner")
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"),
                  (p["id"], "condo", "graded", 90, 1, db.now(), db.now()))
    ag.append(db.get_partner(p["id"]))
A1, B1 = ag
la = db.add_lead("https://clinic-a.co.th", "clinic-a.co.th", source="audit"); PT.attribute(la, A1["code"]); db.update_lead(la, email="k@clinic-a.co.th")
lb = db.add_lead("https://hotel-b.co.th", "hotel-b.co.th", source="audit"); PT.attribute(lb, A1["code"]); db.update_lead(lb, email="k@hotel-b.co.th")
U = login_as(A1)

# ---------- แบบฟอร์มหลังคุย ----------
dash = dash_all(U, A1['token'])
assert f"/lead/{la}/call" in dash and "บันทึกหลังคุย" in dash and 'id="help"' in dash
assert login_as(B1).get(f"/agent/{B1['token']}/lead/{la}/call").status_code == 404
pg = U.get(f"/agent/{A1['token']}/lead/{la}/call").text
assert "เป้าหมายของลูกค้า" in pg and "ผู้ตัดสินใจ" in pg and 'name="summary"' not in pg
url = f"/agent/{A1['token']}/lead/{la}/call"
assert U.post(url, data={"goal": "อยากให้คนไข้ต่างชาติเจอคลินิก"}).status_code == 403
tok = csrf_of(pg)
r = U.post(url, data={"csrf_token": tok, "goal": "", "langs": ["th"]})
assert "ใส่เป้าหมาย" in r.text and not AD.call_of(db.get_lead(la))
r = U.post(url, data={"csrf_token": tok, "goal": "รับประกันติดอันดับ 1", "langs": ["th"]})
assert "สัญญาผลลัพธ์" in r.text
# ไม่ผ่านการตรวจ = สิ่งที่กรอกยังอยู่ครบ ไม่ต้องพิมพ์ใหม่
r = U.post(url, data={"csrf_token": tok, "goal": "รับประกันติดอันดับ 1", "langs": ["en", "ja"], "decider": "คุณบี", "budget": "quarter", "concerns": "กลัวเสียเวลา"})
assert r.status_code == 422 and "ยังไม่ได้บันทึก" in r.text and not AD.call_of(db.get_lead(la))
assert "รับประกันติดอันดับ 1</textarea>" in r.text and 'value="คุณบี"' in r.text and "กลัวเสียเวลา</textarea>" in r.text
assert re.search(r'name="langs" value="ja"\s+checked', r.text) and not re.search(r'name="langs" value="th"\s+checked', r.text)
assert re.search(r'name="budget" value="quarter"\s+checked', r.text)
r = U.post(url, data={"csrf_token": tok, "goal": "อยากให้คนไข้ต่างชาติหาเจอผ่าน AI", "langs": ["th", "en", "zh"], "decider": "คุณหมอเอ (เจ้าของ)",
                      "budget": "half", "concerns": "กลัวว่าลงทุนแล้ววัดผลไม่ได้"})
assert "บันทึกหลังคุยแล้ว" in r.text
call = AD.call_of(db.get_lead(la))
assert call["langs"] == ["th", "en", "zh"] and call["budget"] == "half" and not call["share"]
assert "อยากให้คนไข้ต่างชาติหาเจอผ่าน AI" in call["summary"] and "ไทย, อังกฤษ, จีน" in call["summary"] and "คุณหมอเอ" not in call["summary"]
assert "กลัวว่าลงทุนแล้ววัดผลไม่ได้" in call["summary"] and "วันที่ 7" in call["summary"]
assert AG.deal_stage(db.get_lead(la))[0] == "met"
rec = AD.recommend(call)
assert rec["cycle"] == "half" and rec["net"] == 13900 * 3 and "ตามที่ลูกค้าบอก" in rec["why"]
assert AD.recommend({**call, "budget": "unsure"})["cycle"] == "year"
assert "ที่ระบบแนะนำ" in r.text and "ไทย, อังกฤษ, จีน" in r.text and 'name="summary"' in r.text
dash = dash_all(U, A1['token'])
blk = dash[dash.index(f'id="lead{la}"'):dash.index(f'id="lead{lb}"')] if dash.index(f'id="lead{la}"') < dash.index(f'id="lead{lb}"') else dash[dash.index(f'id="lead{la}"'):]
assert "บันทึกหลังคุย ✓" in blk and "เลือกตามที่ระบบแนะนำไว้ให้แล้ว" in blk
assert re.search(r'name="cycle" value="half"\s+checked', blk) and re.search(r'name="langs" value="zh"\s+checked', blk)
assert not re.search(r'name="cycle" value="year"\s+checked', blk)
# แก้สรุป + เลือกให้แสดง
r = U.post(url, data={"csrf_token": tok, "goal": call["goal"], "langs": call["langs"], "decider": call["decider"], "budget": "half",
                      "concerns": call["concerns"], "summary": "ขอบคุณที่คุยกัน ลูกค้าจะได้ยอดขายเพิ่มขึ้นแน่นอน", "share": "1"})
assert "ลูกค้าจะได้ยอดขายเพิ่มขึ้นแน่นอน</textarea>" in r.text
assert "สรุปมีคำที่สัญญาผลลัพธ์" in r.text and not AD.call_of(db.get_lead(la))["share"]
SUM = "สรุปจากการคุยกัน\n• เป้าหมาย: คนไข้ต่างชาติหาคลินิกเจอผ่าน AI\n• เราจะส่งงานชิ้นแรกในวันที่ 7"
U.post(url, data={"csrf_token": tok, "goal": call["goal"], "langs": call["langs"], "decider": call["decider"], "budget": "half",
                  "concerns": call["concerns"], "summary": SUM, "share": "1"})
assert AD.call_of(db.get_lead(la))["summary"] == SUM and AD.call_of(db.get_lead(la))["share"]
print("post-call form: 5 fields · met · recommendation prefills quote menu · summary draft (no decider) · promise words rejected OK")

# ---------- ออกใบ → สรุปขึ้นหน้าข้อเสนอ ----------
q, msg = AG.make_quote(A1, la, "half", ["th", "en", "zh"])
assert q and q["status"] == "sent", msg
NOTES.clear()
cust = TestClient(app)
assert "สรุปจากการคุยกับตัวแทน" in cust.get(f"/q/{q['token']}").text and "คนไข้ต่างชาติหาคลินิกเจอผ่าน AI" in cust.get(f"/q/{q['token']}").text
assert "คนไข้ต่างชาติ" not in TestClient(app).get(f"/q/{q['token']}?lang=en").text
assert "คุณหมอเอ" not in cust.get(f"/q/{q['token']}").text
# ลูกค้าเปิดดูครั้งแรก → แจ้งตัวแทน (ครั้งเดียว แม้เปิดหลายครั้ง)
q = db.get_quote(q["id"])
assert db.get_quote(q["id"])["status"] == "viewed"
assert any("เปิดดูข้อเสนอ" in t for _, t, _a in NOTES) and len([1 for _, t, _a in NOTES if "เปิดดูข้อเสนอ" in t]) == 1
cust.get(f"/q/{q['token']}")
assert len([1 for _, t, _a in NOTES if "เปิดดูข้อเสนอ" in t]) == 1
print("quote page shows shared call summary (Thai only, no decider) · first view notifies agent once OK")

# ---------- ติดตาม 1-3-7-14 ----------
sent = dt.date.fromisoformat(q["sent_at"][:10])
lead = db.get_lead(la)
assert AD.follow_state(A1, lead, q, sent) is None
s1 = AD.follow_state(A1, lead, q, sent + dt.timedelta(days=1))
assert s1["step"] == 1 and s1["viewed"] and f"/q/{q['token']}" in s1["text"] and "Agent Ann" in s1["text"]
assert AD.follow_state(A1, lead, q, sent + dt.timedelta(days=2))["step"] == 1
assert AD.follow_state(A1, lead, q, sent + dt.timedelta(days=5))["step"] == 3
s7 = AD.follow_state(A1, lead, q, sent + dt.timedelta(days=8))
assert s7["step"] == 7 and "กลัวว่าลงทุนแล้ววัดผลไม่ได้" in s7["text"]
for st in (1, 3, 7, 14):
    t = AD.message(st, A1, q, AD.call_of(lead), "https://x/q/t")
    assert t and not __import__("app.sales_assets", fromlist=["x"]).bad_words(t), (st, t)
# รอบรายวันแจ้งครั้งเดียวต่อรอบ
NOTES.clear()
assert AD.run_reminders(sent + dt.timedelta(days=3))["follow"] == 1
assert AD.run_reminders(sent + dt.timedelta(days=4))["follow"] == 0
assert NOTES and NOTES[-1][2] == "follow" and "วันที่ 3" in NOTES[-1][1]
# แดชบอร์ดวันนี้ (ส่งเมื่อ 3 วันก่อน)
db.update_quote(q["id"], sent_at=(dt.datetime.now() - dt.timedelta(days=3)).isoformat(timespec="seconds"))
dash = dash_all(U, A1['token'])
assert "ถึงรอบติดตามวันที่ 3" in dash and "ลูกค้าเปิดดูข้อเสนอแล้ว" in dash and "คัดลอกข้อความ" in dash
r = U.post(f"/agent/{A1['token']}/lead/{la}/followed", data={"csrf_token": csrf_of(dash), "qid": q["id"], "step": 3, "note": "ลูกค้าขอคุยกับหุ้นส่วนก่อน"})
assert 'id="notice"' in r.text and "getElementById('notice')" in r.text                                 # ข้อความแจ้งผลย้ายมาตรงดีล (หน้าแรก)
assert "ลูกค้าขอคุยกับหุ้นส่วนก่อน" in r.text                                                          # โน้ตติดตามขึ้นในดีล
assert "ติดตามวันที่ 3 แล้ว" in r.text and "ถึงรอบติดตามวันที่ 3" not in r.text
UB = login_as(B1)
assert "ไม่พบดีลนี้" in UB.post(f"/agent/{B1['token']}/lead/{la}/followed", data={"csrf_token": csrf_of(dash_all(UB, B1['token'])), "qid": q["id"], "step": 7}).text
assert "7" not in (AD._log(db.get_lead(la)).get(str(q["id"]), {}).get("done") or {})                 # ตัวแทนคนอื่นทำแทนไม่ได้
q = db.get_quote(q["id"])
lead = db.get_lead(la)
assert AD.follow_state(A1, lead, q, dt.date.today()) is None
assert AD.follow_state(A1, lead, q, dt.date.today() + dt.timedelta(days=4))["step"] == 7
AD.mark_followed(A1, la, q["id"], 14)
assert AD.follow_state(A1, db.get_lead(la), q, dt.date.today() + dt.timedelta(days=20))["step"] == "decide"
# ขอไม่รับ / ยืนยันแล้ว = หยุด
db.update_lead(la, unsub_at=db.now())
assert AD.follow_state(A1, db.get_lead(la), q, dt.date.today() + dt.timedelta(days=4)) is None
assert "ลูกค้าขอไม่รับการติดต่อ" in dash_all(U, A1['token'])
db.update_lead(la, unsub_at=None)
db.update_quote(q["id"], status="accepted")
assert AD.follow_state(A1, db.get_lead(la), db.get_quote(q["id"]), dt.date.today() + dt.timedelta(days=4)) is None
# ยังไม่พร้อม/ไม่เอา ทั้งที่มีใบเปิดอยู่: ยกเลิกใบ + ตั้งสถานะในครั้งเดียว · ข้อมูลไม่ครบ = ใบไม่ถูกยกเลิก
assert "ยืนยันหรือปิดไปแล้ว" in AD.close_deal(A1, la, q["id"], "lost", reason="price") and db.get_quote(q["id"])["status"] == "accepted"
db.update_quote(q["id"], status="viewed", sent_at=(dt.datetime.now() - dt.timedelta(days=15)).isoformat(timespec="seconds"))
dash = dash_all(U, A1['token'])
assert re.search(rf'id="close{la}" open', dash) and f"/lead/{la}/close" in dash
curl = f"/agent/{A1['token']}/lead/{la}/close"
assert U.post(curl, data={"qid": q["id"], "status": "lost", "reason": "price"}).status_code == 403
ctok = csrf_of(dash)
for bad in ({"status": "nurture"}, {"status": "nurture", "follow_at": dt.date.today().isoformat()}, {"status": "lost"}, {"status": "lost", "reason": "x"}, {"status": "met"}):
    U.post(curl, data={"csrf_token": ctok, "qid": q["id"], **bad})
    assert db.get_quote(q["id"])["status"] == "viewed", bad
assert "ไม่พบดีลนี้" in AD.close_deal(B1, la, q["id"], "lost", reason="price") and db.get_quote(q["id"])["status"] == "viewed"
later = (dt.date.today() + dt.timedelta(days=30)).isoformat()
r = U.post(curl, data={"csrf_token": ctok, "qid": q["id"], "status": "nurture", "follow_at": later})
assert "รอจังหวะ" in r.text and db.get_quote(q["id"])["status"] == "cancelled"
assert AG.deal_stage(db.get_lead(la))[0] == "nurture" and db.get_lead(la)["agent_follow_at"] == later
q2, _ = AG.make_quote(A1, la, "year", ["th"])
assert q2 and "ไม่ได้ดีล" in AD.close_deal(A1, la, q2["id"], "lost", reason="price") and AG.deal_stage(db.get_lead(la))[0] == "lost"
# รอจังหวะถึงวัน
d = (dt.date.today() + dt.timedelta(days=5)).isoformat()
assert "รอจังหวะ" in AG.set_deal(A1, lb, "nurture", follow_at=d)
NOTES.clear()
assert AD.run_reminders(dt.date.fromisoformat(d))["nurture"] == 1 and AD.run_reminders(dt.date.fromisoformat(d))["nurture"] == 0
assert "ถึงวันกลับมาคุย" in NOTES[-1][1]
F.set_enabled("agent_closing", False)
assert AD.run_reminders(dt.date.fromisoformat(d)) == {"follow": 0, "nurture": 0}
F.set_enabled("agent_closing", True)
print("follow-up 1-3-7-14: by day · drafts · mark done · daily reminder once · stops on opt-out/accept · day 14 → decide · nurture date OK")

# ---------- ขอความช่วยเหลือ ----------
mon = dt.datetime(2026, 12, 14, 16, 0)            # จันทร์ 16:00 → อังคาร 11:00
assert AD.sla_due(mon) == dt.datetime(2026, 12, 15, 11, 0)
assert AD.sla_due(dt.datetime(2026, 12, 18, 17, 0)) == dt.datetime(2026, 12, 21, 12, 0)                # ศุกร์ 17:00 → จันทร์ 12:00
assert AD.sla_due(dt.datetime(2026, 12, 19, 10, 0)) == dt.datetime(2026, 12, 21, 13, 0)                # เสาร์ → จันทร์ 13:00
dash = dash_all(U, A1['token'])
tok = csrf_of(dash)
r = U.post(f"/agent/{A1['token']}/help", data={"csrf_token": tok, "kind": "", "body": "ลูกค้ามี 3 สาขา อยากได้ราคารวม"})
assert "เลือกหมวด" in r.text
r = U.post(f"/agent/{A1['token']}/help", data={"csrf_token": tok, "kind": "scope", "body": "ลูกค้ามี 3 สาขา อยากได้ราคารวม", "lead_id": la})
assert "ส่งคำขอแล้ว" in r.text and "ค่าคอมไม่ลด" in r.text and "รอทีมตอบ" in r.text
assert any("ขอความช่วยเหลือ" in a for a in ALERTS)
assert "ไม่พบลีดนี้" in AD.ask_help(B1, "tech", "ถามเรื่องเทคนิคของลีดคนอื่น", la)
html = owner.get("/admin/sales-agents").text
assert "คำขอความช่วยเหลือจากตัวแทน" in html and "ลูกค้ามี 3 สาขา" in html and "clinic-a.co.th" in html
sh = sales.get("/admin/sales-agents").text
assert "ลูกค้ามี 3 สาขา" in sh and "clinic-a.co.th" not in sh                                          # ฝ่ายขายไม่เห็นชื่อเว็บลูกค้าของตัวแทน
hid = AD.my_help(A1["id"])[0]["id"]
NOTES.clear()
r = owner.post("/admin/sales-agents/help-answer", data={"csrf_token": csrf_of(html), "help_id": hid, "answer": "ทีมตั้งราคา 3 สาขาให้แล้ว รอเจ้าของอนุมัติ"})
assert "ตอบแล้ว" in r.text and NOTES and NOTES[-1][2] == "help"
h = AD.my_help(A1["id"])[0]
assert h["status"] == "answered" and h["answer"].startswith("ทีมตั้งราคา")
assert "ทีมตั้งราคา 3 สาขาให้แล้ว" in dash_all(U, A1['token'])
# เกินเวลา
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO agent_help(created_at, partner_id, kind, body, status) VALUES(?,?,?,?,?)"),
              ("2026-01-05T09:00:00", A1["id"], "tech", "คำถามเก่าที่ยังไม่มีคนตอบ", "open"))
assert "เกินเวลา 1" in owner.get("/admin/sales-agents").text
print("help: categories · 4 business-hour SLA · team answers → agent notified · sales staff don't see customer site · overdue flagged OK")
print("agent_deals_smoke OK")
