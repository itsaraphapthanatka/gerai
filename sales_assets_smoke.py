"""ทดสอบช่วง B+ (flag agent_closing): แผนงาน 12 เดือน (ขั้น ③½) · การ์ดเคสลูกค้าจริง
· แผนร่างจากแม่แบบ + ผลตรวจเว็บ + คำถามที่ถาม AI ของลีด · แก้ได้เฉพาะงานรายเดือน/คำถาม · คำสัญญาผลลัพธ์ถูกปฏิเสธ
· ลูกค้าเห็นแผนเมื่อยืนยันแล้วเท่านั้น · แก้แล้วกลับเป็นร่าง · ลูกค้ายืนยันใบแล้ว = ล็อก · ตัวแทนคนอื่นเปิดไม่ได้
· การ์ดเคสจากผลถาม AI จริง (ครั้งแรก vs ล่าสุด · คำถามที่หลุดก็แสดง) · เจ้าของเท่านั้น · ไม่มีหนังสือยินยอม = ไม่เผยแพร่
· ข้อความผลลัพธ์แสดงเมื่อยืนยันหลักฐาน · หน้าใบเสนอราคาภาษาไทยเท่านั้น · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-assets-"), "smoke.db")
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
import app.sales_assets as SA
import app.execs as X
from app.main import app
from agent_dash_pages import dash_all

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
P.alert_admins = lambda *a, **kw: None
P._send_text = lambda lead, subject, body, plain=False: "อีเมล"
AG._notify_agent = lambda p, text, **k: None
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
X.set_mandate("refund_days", 0)


def staff(email, role):
    tid = db.create_tenant(email, PW, email.split("@")[0], is_admin=True)
    db.set_staff(tid, role)
    cl = TestClient(app)
    assert cl.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return tid, cl


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login_as(p):
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    return cl


own_id, owner = staff("owner@a.test", "owner")
sa_id, sales = staff("sa@a.test", "sales")
F.set_enabled("sales_agents", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
agents = []
for nm, em in (("Agent Ann", "ann@a.test"), ("Agent Bee", "bee@a.test")):
    AG.apply(nm, em, "0812345678")
    p = db.find_partner(email=em); PT.activate(p, "owner")
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    with db.get_conn() as c:   # ได้ใบรับรอง = ส่งทันที
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"),
                  (p["id"], "condo", "graded", 90, 1, db.now(), db.now()))
    agents.append(db.get_partner(p["id"]))
A1, B1 = agents
la = db.add_lead("https://condo-a.co.th", "condo-a.co.th", source="audit"); PT.attribute(la, A1["code"])
db.update_lead(la, email="buyer@condo-a.test",
               audit_json=json.dumps({"checks": [{"key": "schema", "label": "ไม่มีข้อมูลโครงสร้างธุรกิจ", "status": "fail"},
                                                 {"key": "faq", "label": "ไม่มีหน้าคำถามที่พบบ่อย", "status": "fail"}]}, ensure_ascii=False),
               deep_ai_json=json.dumps({"rows": [{"prompt": "คอนโดใกล้ BTS อ่อนนุช ราคาไม่เกิน 3 ล้าน"},
                                                 {"prompt": "คอนโดสำหรับคนทำงาน สุขุมวิท"}]}, ensure_ascii=False))

# flag ปิด = ไม่มีหน้าแผน/การ์ด
F.set_enabled("agent_closing", True)
q, msg = AG.make_quote(A1, la, "half", ["th", "en"])
assert q and q["status"] == "sent", msg
F.set_enabled("agent_closing", False)
U = login_as(A1)
assert U.get(f"/agent/{A1['token']}/quote/{q['id']}/plan").status_code == 404
F.set_enabled("agent_closing", True)

# ---------- แผน 12 เดือน ----------
dash = dash_all(U, A1['token'])
assert "สร้างแผน 12 เดือน" in dash and f"/quote/{q['id']}/plan" in dash
pg = U.get(f"/agent/{A1['token']}/quote/{q['id']}/plan").text
assert "ยังไม่มีแผน" in pg and "สร้างร่างแผน 12 เดือน" in pg
assert login_as(B1).get(f"/agent/{B1['token']}/quote/{q['id']}/plan").status_code == 404        # ตัวแทนคนอื่น
r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={"act": "create"})
assert r.status_code == 403                                                                       # ต้องมี CSRF
tok = csrf_of(pg)
U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={"csrf_token": tok, "act": "create"})
plan = SA.get_plan(db.get_quote(q["id"]))
assert plan["status"] == "draft" and len(plan["months"]) == 12
assert plan["questions"] == ["คอนโดใกล้ BTS อ่อนนุช ราคาไม่เกิน 3 ล้าน", "คอนโดสำหรับคนทำงาน สุขุมวิท"]
assert "ไม่มีข้อมูลโครงสร้างธุรกิจ" in plan["months"][0]["do"] and "วันที่ 7" in plan["months"][0]["deliver"]
assert "ในทุกภาษาที่เลือก (ไทย, อังกฤษ)" in plan["months"][2]["do"]
assert "เทียบผลกับตอนเริ่มต้น" == plan["months"][2]["measure"] and "คำถามเป้าหมาย 2 ข้อ" in plan["months"][0]["measure"] and plan["months"][1]["measure"] == ""
for m in plan["months"]:
    assert not SA.bad_words(m["title"] + m["do"] + m["deliver"] + m["measure"]), m
cust = TestClient(app)
qp = cust.get(f"/q/{q['token']}").text
assert "แผนงาน 12 เดือน" not in qp                                                                # ร่าง = ลูกค้ายังไม่เห็น

pg = U.get(f"/agent/{A1['token']}/quote/{q['id']}/plan").text
assert "ร่าง — ลูกค้ายังไม่เห็น" in pg and 'name="do_12"' in pg
base = {"csrf_token": csrf_of(pg), "questions": "\n".join(plan["questions"])}
for bad in ("รับรองติดอันดับ 1 ใน ChatGPT", "เพิ่มลูกค้า 5 ราย ภายใน 3 เดือน", "ช่วยให้ยอดขายเพิ่มขึ้น"):
    r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={**base, "act": "save", "do_4": bad})
    assert "เดือนที่ 4" in r.text and SA.get_plan(db.get_quote(q["id"]))["months"][3]["do"] != bad, bad
r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={**base, "act": "confirm"})
assert "อย่างน้อย 3 ข้อ" in r.text and SA.get_plan(db.get_quote(q["id"]))["status"] == "draft"
r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan",
           data={**base, "act": "save", "questions": base["questions"] + "\nคอนโดไหนติด BTS การันตีอันดับ"})
assert "คำถาม" in r.text and len(SA.get_plan(db.get_quote(q["id"]))["questions"]) == 2
qs3 = base["questions"] + "\n- คอนโดเลี้ยงสัตว์ได้ อ่อนนุช"
r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan",
           data={**base, "act": "confirm", "questions": qs3, "do_4": "ทำบทความเปรียบเทียบโครงการใกล้ BTS อ่อนนุช", "title_4": "แอบแก้หัวข้อ"})
assert "ยืนยันแผนแล้ว" in r.text
plan = SA.get_plan(db.get_quote(q["id"]))
assert plan["status"] == "confirmed" and plan["questions"][-1] == "คอนโดเลี้ยงสัตว์ได้ อ่อนนุช"
assert plan["months"][3]["do"] == "ทำบทความเปรียบเทียบโครงการใกล้ BTS อ่อนนุช" and plan["months"][3]["title"] == "ขยายคำถามที่ยังไม่ถูกแนะนำ"
assert "แผน 12 เดือน ✓" in dash_all(U, A1['token'])
qp = cust.get(f"/q/{q['token']}").text
assert "แผนงาน 12 เดือน" in qp and "คอนโดเลี้ยงสัตว์ได้ อ่อนนุช" in qp and "ทำบทความเปรียบเทียบโครงการใกล้ BTS อ่อนนุช" in qp
assert "ไม่ใช่การรับประกันอันดับ การถูกแนะนำ หรือจำนวนลูกค้า" in qp
en = TestClient(app).get(f"/q/{q['token']}?lang=en").text
assert "12-month work plan" in en and "not a guarantee of rankings" in en
# แก้หลังยืนยัน = กลับเป็นร่าง ลูกค้าไม่เห็น
U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={**base, "act": "save", "questions": qs3})
assert SA.get_plan(db.get_quote(q["id"]))["status"] == "draft" and "แผนงาน 12 เดือน" not in cust.get(f"/q/{q['token']}").text
U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={**base, "act": "confirm", "questions": qs3})
# ลูกค้ายืนยันใบ = แผนล็อก
db.update_quote(q["id"], status="accepted")
r = U.post(f"/agent/{A1['token']}/quote/{q['id']}/plan", data={**base, "act": "save", "do_1": "แก้หลังยืนยัน"})
assert "ล็อก" in r.text and SA.get_plan(db.get_quote(q["id"]))["months"][0]["do"] != "แก้หลังยืนยัน"
assert "readonly" in U.get(f"/agent/{A1['token']}/quote/{q['id']}/plan").text
assert "แผนงาน 12 เดือน" in cust.get(f"/q/{q['token']}").text
print("12-month plan: template draft · scope locked · promise words rejected · customer sees confirmed only · locks after accept OK")

# ---------- การ์ดเคส ----------
tid = db.create_tenant("jkp@a.test", PW, "JKP", is_admin=False)
bid = db.create_brand(tid, "JKP Property", "jkp-property.test")


def rep(at, hits):
    rows = []
    for qtext, engines in hits.items():
        for e in ("chatgpt", "gemini"):
            rows.append({"engine": e, "question": qtext, "status": "named" if e in engines else "absent",
                         "named": e in engines, "cited": False})
    return {"checked_at": at, "rows": rows, "asked": len(rows), "cited": 0, "named": sum(r["named"] for r in rows), "rate": 0}


Q1, Q2, Q3 = "บ้านมือสองบางนา ราคาดี", "นายหน้าขายคอนโดที่ไว้ใจได้ กรุงเทพ", "ฝากขายบ้านกับใครดี"
db.add_ai_visibility(bid, rep("2026-09-20T10:00:00", {Q1: [], Q2: [], Q3: []}))
db.add_ai_visibility(bid, rep("2026-12-10T10:00:00", {Q1: ["chatgpt", "gemini"], Q2: ["gemini"], Q3: []}))

html = owner.get("/admin/sales-agents").text
assert "การ์ดเคสลูกค้าจริง" in html and "JKP Property (jkp-property.test)" in html
assert "การ์ดเคสลูกค้าจริง" not in sales.get("/admin/sales-agents").text and "jkp-property.test" not in sales.get("/admin/sales-agents").text
sales.post("/admin/sales-agents/case-add", data={"csrf_token": csrf_of(sales.get("/admin/sales-agents").text), "brand_id": bid, "label": "JKP"})
assert not SA.list_cases()                                                                         # ฝ่ายขายสร้างไม่ได้
owner.post("/admin/sales-agents/case-add", data={"csrf_token": csrf_of(html), "brand_id": bid, "label": "JKP Property"})
c = SA.list_cases()[0]
assert not c["consent"] and not SA.published()
card = SA.build_card(c)
assert (card["first_hit"], card["first_n"], card["last_hit"], card["last_n"]) == (0, 3, 2, 3)
assert [r["question"] for r in card["rows"]] == [Q1, Q2, Q3] and card["rows"][0]["engines"] == ["ChatGPT", "Gemini"]
assert card["rows"][2]["engines"] == [] and card["rows"][0]["before"] is False                    # คำถามที่หลุดก็แสดง
assert TestClient(app).get(f"/case/{c['id']}").status_code == 404                                  # ยังไม่ยินยอม
html = owner.get("/admin/sales-agents").text
assert "AI แนะนำ 0/3 คำถาม" in html and "ยังไม่แนะนำ" in html
tok = csrf_of(html)
r = owner.post("/admin/sales-agents/case-save", data={"csrf_token": tok, "case_id": c["id"], "consent": "1"})
assert "รายละเอียดหนังสือยินยอม" in r.text and not SA.get_case(c["id"])["consent"]
r = owner.post("/admin/sales-agents/case-save", data={"csrf_token": tok, "case_id": c["id"], "claim": "การันตีลูกค้าทุกราย"})
assert "ห้ามมีคำรับประกัน" in r.text
CLAIM = "ภายในไม่ถึง 3 เดือน มีลูกค้า 2 รายที่บอกว่าเจอผ่าน AI"
owner.post("/admin/sales-agents/case-save", data={"csrf_token": tok, "case_id": c["id"], "consent": "1",
                                                  "consent_note": "หนังสือยินยอม 15 ธ.ค. 2569 · เว็บ/ตัวแทน · 1 ปี", "claim": CLAIM})
c = SA.get_case(c["id"])
assert c["consent"] and c["consent_on"] and c["claim"] == CLAIM and not c["claim_ok"] and not c["on_quote"]
pub = TestClient(app).get(f"/case/{c['id']}").text
assert "AI แนะนำ JKP Property ในคำถามไหนบ้าง" in pub and Q3 in pub and "ยังไม่แนะนำ" in pub and "2026-12-10" in pub
assert CLAIM not in pub                                                                            # ยังไม่ยืนยันหลักฐาน
assert "ไม่ใช่การรับประกันผลสำหรับธุรกิจอื่น" in pub
dash = dash_all(U, A1['token'])
assert "หลักฐานจากลูกค้าจริง" in dash and f"/case/{c['id']}" in dash and "ตอนเริ่ม 0/3 → ล่าสุด 2/3" in dash
owner.post("/admin/sales-agents/case-save", data={"csrf_token": tok, "case_id": c["id"], "consent": "1", "consent_note": c["consent_note"],
                                                  "claim": CLAIM, "claim_ok": "1", "on_quote": "1"})
assert CLAIM in TestClient(app).get(f"/case/{c['id']}").text
# หน้าใบเสนอราคาภาษาไทยแสดงการ์ด · ภาษาอื่นไม่แสดง (คำถามเป็นภาษาไทย)
qp = cust.get(f"/q/{q['token']}").text
assert "ตัวอย่างผลจากลูกค้าจริง: JKP Property" in qp and CLAIM in qp and "AI แนะนำใน 2 จาก 3 คำถาม" in qp
assert "JKP Property" not in TestClient(app).get(f"/q/{q['token']}?lang=en").text
# ถอนความยินยอม = หายจากทุกที่ทันที
owner.post("/admin/sales-agents/case-save", data={"csrf_token": tok, "case_id": c["id"], "consent_note": "", "claim": CLAIM, "on_quote": "1"})
assert TestClient(app).get(f"/case/{c['id']}").status_code == 404 and "JKP Property" not in cust.get(f"/q/{q['token']}").text
assert "หลักฐานจากลูกค้าจริง" not in dash_all(U, A1['token'])
owner.post("/admin/sales-agents/case-del", data={"csrf_token": tok, "case_id": c["id"]})
assert not SA.list_cases()
# flag ปิด = ไม่มีหน้าการ์ด
SA._save([{**c, "consent": True}])
F.set_enabled("agent_closing", False)
assert TestClient(app).get(f"/case/{c['id']}").status_code == 404
print("case card: real AI results (first vs latest, misses shown) · owner only · consent gate · claim needs proof · Thai quote page only OK")
print("sales_assets_smoke OK")
