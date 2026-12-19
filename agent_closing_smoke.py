"""ทดสอบตัวแทนปิดการขายเอง (flag agent_closing · ช่วง A): แคตตาล็อกราคาตาม Bible (ต่อภาษา · รายปี/2 งวด/4 งวด) · ราคาล็อก
· โปรเฉพาะที่เจ้าของเปิด + มีวันหมดเขต · ยังไม่ได้ใบรับรอง = หัวหน้าทีมอนุมัติก่อนส่ง (ไม่เห็นชื่อเว็บลูกค้า) · ได้ใบรับรอง = ส่งทันที
· ลูกค้าสลับรอบจ่ายเองได้ · สัญญา/เงื่อนไขตามงวด ไม่คืนเงิน · ไม่มี Stripe · งวดถัดไปออกใบแจ้งหนี้ · ค่าคอมเฉพาะงวดที่จ่ายจริง
· สถานะดีลใหม่ (รอจังหวะต้องมีวัน · ไม่ได้ดีลต้องมีเหตุผล) · สัญญาตัวแทนฉบับ 2 · ใบเสนอราคา PDF แบบบริษัท (ลายเซ็นรอข้อมูลบริษัท)
· flag ปิด = แบบเดิม · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-closing-"), "smoke.db")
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
import app.accounting as ACC
import app.catalog as C
import app.quotes as Q
import app.execs as X
from app.main import app
from agent_dash_pages import dash_all

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
ALERTS, SENT = [], []
P.alert_admins = lambda *a, **kw: ALERTS.append(a[0] if a else "")
P._send_text = lambda lead, subject, body, plain=False: (SENT.append((lead["id"], subject, body)), "อีเมล")[1]
AG._notify_agent = lambda p, text, **k: AG.NOTIFY.append((p["id"], text))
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


def certify(pid):
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"),
                  (pid, "condo", "graded", 90, 1, db.now(), db.now()))


own_id, owner = staff("owner@c.test", "owner")
sa_id, sales = staff("sa@c.test", "sales")
F.set_enabled("sales_agents", True)
AG.seed_academy()

# ---------- ราคาแคตตาล็อกตาม Bible ----------
assert C.price("year", ["th"])["period_total"] == 9900 * 12 and C.price("year", ["th"])["instalments"] == 1
h = C.price("half", "th,en")
assert h["net"] == 13900 * 2 and h["period_total"] == 13900 * 2 * 6 and h["instalments"] == 2 and h["contract_total"] == 13900 * 2 * 12
qq = C.price("quarter", ["th", "zh", "th", "xx"])
assert qq["languages"] == "th,zh" and qq["period_total"] == 14900 * 2 * 3 and qq["instalments"] == 4
for bad in (("month", ["th"]), ("year", []), ("year", ["xx"])):
    try:
        C.price(*bad); raise AssertionError(bad)
    except ValueError:
        pass
print("Bible catalog prices (per language · 1/2/4 instalments) OK")

# ---------- โปร: เจ้าของเท่านั้น · มีวันหมดเขต · เพดาน ----------
tomorrow = (dt.date.today() + dt.timedelta(days=30)).isoformat()
yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
assert C.add_promo("โปรเกิน", 50, tomorrow)[1] and C.add_promo("โปรย้อน", 10, yesterday)[1] and C.add_promo("x", 10, tomorrow)[1]
html = owner.get("/admin/sales-agents").text
assert "แคตตาล็อกราคาและโปร" in html and "ยังไม่ได้เปิดใช้" in html
r = sales.post("/admin/sales-agents/promo-add", data={"csrf_token": csrf_of(sales.get("/admin/sales-agents").text), "label": "โปรแอบ", "pct": "10", "ends_on": tomorrow})
assert not C.list_promos()                                                   # ฝ่ายขายเปิดโปรไม่ได้
owner.post("/admin/sales-agents/promo-add", data={"csrf_token": csrf_of(html), "label": "โปรเปิดตัว", "pct": "10", "ends_on": tomorrow, "cycles": ["year"]})
promo = C.list_promos()[0]
assert promo["label"] == "โปรเปิดตัว" and C.promo_usable(promo, "year") and not C.promo_usable(promo, "half")
assert C.price("year", ["th"], promo)["net"] == 8910
try:
    C.price("half", ["th"], promo); raise AssertionError("promo on wrong cycle")
except ValueError:
    pass
print("promos: owner only · expiry · cycle-limited · capped OK")

# ---------- ตัวแทน + หัวหน้าทีม ----------
err, _ = AG.apply("Lead Lek", "lead@c.test", "0811111111"); TL = db.find_partner(email="lead@c.test"); PT.activate(TL, "owner")
AG.set_team_lead(TL["id"], True, "owner")
err, _ = AG.apply("Agent Ann", "ann@c.test", "0822222222"); A1 = db.find_partner(email="ann@c.test"); PT.activate(A1, "owner")
AG.move_member(A1["id"], TL["id"], "owner")
err, _ = AG.apply("Agent Solo", "solo@c.test", "0833333333"); S1 = db.find_partner(email="solo@c.test"); PT.activate(S1, "owner")
req = next(l for l in AG.lessons() if l["required"])
for p in (TL, A1, S1):
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
TL, A1, S1 = (db.get_partner(x["id"]) for x in (TL, A1, S1))
la = db.add_lead("https://condo-a.co.th", "condo-a.co.th", source="audit"); PT.attribute(la, A1["code"]); db.update_lead(la, email="buyer@condo-a.test")
ls = db.add_lead("https://solo-b.co.th", "solo-b.co.th", source="audit"); PT.attribute(ls, S1["code"]); db.update_lead(ls, email="b@solo-b.test")
lt = db.add_lead("https://lek-c.co.th", "lek-c.co.th", source="audit"); PT.attribute(lt, TL["code"])

# flag ปิด = แบบเดิม (ขอใบเสนอราคาจากทีม) · ออกใบเองไม่ได้
assert not AG.closing_on() and "quote" in AG.lead_statuses() and AG.contract()["version"] == 1
assert AG.make_quote(A1, la, "year", ["th"])[0] is None
U = login_as(A1)
assert "ขอใบเสนอราคาจากทีม" in dash_all(U, A1['token'])
F.set_enabled("agent_closing", True)
assert AG.closing_on() and "quote" not in AG.lead_statuses()
ct = AG.contract()
assert ct["version"] == 2 and "ส่งใบเสนอราคาที่สร้างจากแคตตาล็อกของระบบเจอ.AI เท่านั้น" in ct["text"] and "งวดที่ไม่ได้ชำระไม่มีค่านายหน้า" in ct["text"] \
    and "ค่าตอบแทนจากการต่ออายุสัญญาของลูกค้าให้เป็นไปตามเงื่อนไขที่ประกาศแยกต่างหาก" in ct["text"] and "ส่งต่อให้ทีมของเจอ.AI ดำเนินการออกใบเสนอราคา" not in ct["text"]
print("flag off = legacy · on = new statuses + agent contract v2 OK")

# ---------- ยังไม่ได้ใบรับรอง → หัวหน้าทีมอนุมัติ ----------
dash = dash_all(U, A1['token'])
assert 'id="board"' in dash and "ยังไม่ได้ใบรับรอง" in dash and "สร้างแล้วส่งขออนุมัติ" in dash and "ออกใบเสนอราคา" in dash and 'name="price"' not in dash
tok = csrf_of(dash)
assert AG.make_quote(A1, ls, "year", ["th"])[1] == "ไม่พบลีดนี้"                    # ลีดของคนอื่น
assert "โปรนี้" in AG.make_quote(A1, la, "half", ["th"], promo["id"])[1]
r = U.post(f"/agent/{A1['token']}/lead/{la}/quote", data={"csrf_token": tok, "cycle": "half", "langs": ["th", "en"]}, follow_redirects=False)
assert r.status_code == 303 and "รอหัวหน้าทีม" in __import__("urllib.parse").parse.unquote(r.headers["location"])
q1 = AG.open_quote(la)
assert Q.is_catalog(q1) and q1["status"] == "draft" and q1["approval"] == "pending" and q1["agent_id"] == A1["id"]
assert q1["first_total"] == 13900 * 2 * 6 and q1["package"] == "agency" and not SENT
assert any(pid == TL["id"] and q1["number"] in t for pid, t in AG.NOTIFY)
assert "มีใบเสนอราคา" in AG.make_quote(A1, la, "year", ["th"])[1]                 # ใบเปิดอยู่แล้ว
assert AG.deal_stage(db.get_lead(la))[0] == "pending"
assert TestClient(app).get(f"/q/{q1['token']}", follow_redirects=False).status_code == 303   # ร่างรออนุมัติ ลูกค้ายังเปิดไม่ได้
# หัวหน้าทีมเห็นยอด/แพ็กเกจ แต่ไม่เห็นชื่อเว็บลูกค้า
T = login_as(TL)
th = dash_all(T, TL['token'])
assert "รออนุมัติใบเสนอราคาของลูกทีม" in th and q1["number"] in th and "condo-a.co.th" not in th and "อังกฤษ" in th
assert AG.approve_quote(S1, q1["id"], True) == "ไม่พบใบที่รออนุมัติ"                # ไม่ใช่หัวหน้าทีมของคนนี้
r = T.post(f"/agent/{TL['token']}/quote/{q1['id']}/approve", data={"csrf_token": csrf_of(th), "ok": "1"}, follow_redirects=False)
q1 = db.get_quote(q1["id"])
assert q1["status"] == "sent" and q1["approval"] == "approved" and "Lead Lek" in q1["approved_by"]
assert SENT and SENT[-1][0] == la and "2 ภาษา" in SENT[-1][2] and "แบ่ง 2 งวด" in SENT[-1][2] and "ชำระ 2 งวด งวดละ 166,800" in SENT[-1][2]
assert "ไม่มีนโยบายคืนเงิน" in SENT[-1][2] and "การันตี" not in SENT[-1][2]
assert AG.deal_stage(db.get_lead(la))[0] == "sent"
print("uncertified agent → team lead approves (no customer site shown) → system sends OK")

# ---------- หน้าใบเสนอราคาของลูกค้า: ต่อภาษา · 3 รอบจ่าย · ไม่มี Stripe · สัญญาตามงวด ----------
cust = TestClient(app)
pg = cust.get(f"/q/{q1['token']}").text
assert "บริการ AI SEO ต่อภาษา" in pg and "ไทย, อังกฤษ" in pg and "เลือกรอบจ่าย" in pg and "ชำระ 2 งวด งวดละ 6 เดือน" in pg
assert "{:,}".format(13900 * 2 * 6) in pg and "ไม่คืนเงิน" in pg and "ชำระผ่าน Stripe" not in pg and "ยังไม่มีลายเซ็นบริษัท" in pg
assert "สิ่งที่รวมอยู่ในแพ็กเกจ" not in pg and "ผลงานชิ้นแรกส่งภายในวันที่ 7" in pg
cust.post(f"/q/{q1['token']}/cycle", data={"cycle": "quarter"})
q1 = db.get_quote(q1["id"])
assert q1["cycle"] == "quarter" and q1["first_total"] == 14900 * 2 * 3 and Q.catalog_info(q1)["instalments"] == 4
cust.post(f"/q/{q1['token']}/cycle", data={"cycle": "month"})
assert db.get_quote(q1["id"])["cycle"] == "quarter"                            # รอบที่ไม่มีในแคตตาล็อก
cust.post(f"/q/{q1['token']}/cycle", data={"cycle": "half"})
q1 = db.get_quote(q1["id"])
assert P.revise_quote(q1, discount_pct=50).startswith("ใบนี้ออกจากแคตตาล็อก")    # แก้ราคาไม่ได้
ctr = cust.get(f"/q/{q1['token']}/contract").text
assert "แบ่งชำระ 2 งวด งวดละ" in ctr and "ไม่ทำให้พ้นภาระชำระงวดที่เหลือ" in ctr and "สำหรับ 2 ภาษา" in ctr
assert cust.post(f"/q/{q1['token']}/stripe", follow_redirects=False).status_code == 303
pg = cust.get(f"/q/{q1['token']}").text
cust.post(f"/q/{q1['token']}/accept", data={"name": "คุณบี", "agree": "1"})
q1 = db.get_quote(q1["id"])
assert q1["status"] == "accepted" and AG.deal_stage(db.get_lead(la))[0] == "accepted"
assert "ยกเลิกเองไม่ได้" in AG.cancel_quote(A1, q1["id"])
en = TestClient(app).get(f"/q/{q1['token']}?lang=en").text
assert "AI SEO service per language" in en and "Thai, English" in en and "2 instalments of 6 months each" in en
print("customer quote page: per-language lines · switch among 3 cycles · locked price · contract per instalment · no Stripe OK")

# ---------- จ่ายงวดแรก → ใบเสร็จ → ค่าคอม · งวดถัดไป = ใบแจ้งหนี้ · ไม่จ่าย = ไม่มีค่าคอม ----------
db.update_quote(q1["id"], status="claimed")
P.confirm_payment(db.get_quote(q1["id"]), "owner")
q1 = db.get_quote(q1["id"])
assert q1["status"] == "paid" and AG.deal_stage(db.get_lead(la))[0] == "paid"
rc = db.list_acct_docs("receipt", lead_id=la)
assert len(rc) == 1 and float(rc[0]["subtotal"]) == 13900 * 2 * 6 and "AI SEO 2 ภาษา (ไทย, อังกฤษ) 2 งวด งวดละ 6 เดือน" in json.dumps(dict(rc[0]), ensure_ascii=False, default=str)
lns = AG.lines(receipt_id=rc[0]["id"])
assert sorted(x["level"] for x in lns) == [1, 2]
l1 = next(x for x in lns if x["level"] == 1)
assert l1["partner_id"] == A1["id"] and l1["amount"] == round(13900 * 2 * 6 * 0.20, 2)
assert next(x for x in lns if x["level"] == 2)["amount"] == round(13900 * 2 * 6 * 0.05, 2)
paid_at = ACC._date(q1["paid_at"])
assert ACC._months(q1) == 6 and ACC.period_of(q1, paid_at)[1] == (ACC.add_months(paid_at, 6) - dt.timedelta(days=1)).isoformat()
due = ACC.due_invoices(q1, ACC.add_months(paid_at, 6) - dt.timedelta(days=13))
assert due == [ACC.add_months(paid_at, 6)]
assert ACC.due_invoices(q1, ACC.add_months(paid_at, 6) - dt.timedelta(days=20)) == []
inv = ACC.issue_invoice(q1, due[0], send_mail=False)
assert float(inv["total"]) == 13900 * 2 * 6 and inv["status"] == "open"
assert len(db.list_acct_docs("receipt", lead_id=la)) == 1 and len(AG.lines(pid=A1["id"])) == 1   # ยังไม่จ่ายงวด 2 = ยังไม่มีค่าคอมงวด 2
ACC.mark_paid(db.get_acct_doc(inv["id"]), "owner")
assert len(db.list_acct_docs("receipt", lead_id=la)) == 2 and len(AG.lines(pid=A1["id"])) == 2
print("instalment 1 paid → commission · instalment 2 invoiced → commission only after paid OK")

# ---------- ได้ใบรับรอง → ส่งทันที · ไม่มีหัวหน้าทีม + ไม่มีใบรับรอง → ผู้ดูแลอนุมัติ ----------
certify(S1["id"])
assert AG.certified(S1["id"])
n = len(SENT)
q2, msg = AG.make_quote(S1, ls, "year", ["th"], promo["id"])
assert q2["status"] == "sent" and q2["approval"] is None and len(SENT) == n + 1 and q2["net"] == 8910 and q2["first_total"] == 8910 * 12
assert "โปรเปิดตัว" in SENT[-1][2]
assert AG.cancel_quote(S1, q2["id"]).startswith("ยกเลิกใบ") and db.get_quote(q2["id"])["status"] == "cancelled"
C.set_promo_active(promo["id"], False)
assert "โปรนี้" in AG.make_quote(S1, ls, "year", ["th"], promo["id"])[1]          # เจ้าของปิดโปร = ใช้ไม่ได้
err, _ = AG.apply("Agent New", "new@c.test", "0844444444"); N1 = db.find_partner(email="new@c.test"); PT.activate(N1, "owner")
AG.submit_lesson(N1["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
ln = db.add_lead("https://new-d.co.th", "new-d.co.th", source="audit"); PT.attribute(ln, db.get_partner(N1["id"])["code"])
k = len(ALERTS)
q3, msg = AG.make_quote(db.get_partner(N1["id"]), ln, "year", ["th"])
assert q3["approval"] == "pending" and "ทีมเจอ.AI" in msg and len(ALERTS) == k + 1
ah = owner.get(f"/admin/leads/{ln}").text
owner.post(f"/admin/quotes/{q3['id']}/send", data={"csrf_token": csrf_of(ah)} if 'name="csrf_token"' in ah else {})
assert db.get_quote(q3["id"])["status"] == "sent" and db.get_quote(q3["id"])["approval"] == "approved"
print("certified agent sends instantly · no team lead → admin approves by sending OK")

# ---------- สถานะดีล: รอจังหวะต้องมีวัน · ไม่ได้ดีลต้องมีเหตุผล · มีใบเดินอยู่ = ระบบคุม ----------
assert AG.open_quote(ls) is None and "คุยแล้ว" in AG.set_deal(S1, ls, "met")
assert AG.set_deal(S1, ls, "nurture") == "รอจังหวะ: ใส่วันที่จะกลับมาคุย"
assert "อนาคต" in AG.set_deal(S1, ls, "nurture", follow_at=dt.date.today().isoformat())
fut = (dt.date.today() + dt.timedelta(days=10)).isoformat()
assert "รอจังหวะ" in AG.set_deal(S1, ls, "nurture", follow_at=fut) and db.get_lead(ls)["agent_follow_at"] == fut
assert ls not in [l["id"] for l in AG.follow_due()] and ls in [l["id"] for l in AG.follow_due(fut)]
assert AG.set_deal(S1, ls, "lost") == "ไม่ได้ดีล: เลือกเหตุผลก่อน"
assert "แพง" in AG.set_deal(S1, ls, "lost", reason="price") and db.get_lead(ls)["agent_lost_reason"] == "price"
assert "ระบบอัปเดตสถานะให้เอง" in AG.set_deal(A1, la, "met")
db.update_lead(lt, agent_status="quote")
assert AG.deal_stage(db.get_lead(lt))[0] == "met"                              # สถานะเก่า "ขอใบเสนอราคา" → คุยแล้ว
print("deal statuses: nurture needs date · lost needs reason · quote-driven stages locked OK")

# ---------- ใบเสนอราคา PDF แบบบริษัท: ลายเซ็นเมื่อข้อมูลครบ ----------
import base64
sh = owner.get("/admin/settings").text
assert "ลายเซ็น/ตราบริษัท" in sh
png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
assert owner.post("/admin/settings/company/signature", files={"signature": ("s.png", png, "image/png")}).status_code == 403   # ต้องมี CSRF
assert not db.get_setting("company_signature")
r = owner.post("/admin/settings/company/signature", files={"signature": ("s.png", png, "image/png")}, data={"csrf_token": csrf_of(sh)})
assert db.get_setting("company_signature").startswith("data:image/png;base64,")
r = owner.post("/admin/settings/company/signature", files={"signature": ("s.gif", b"GIF89a" + b"0" * 20, "image/gif")}, data={"csrf_token": csrf_of(sh)})
assert "รองรับเฉพาะ PNG หรือ JPG" in r.text
assert db.get_setting("company_signature").startswith("data:image/png")          # ไฟล์ผิดชนิดไม่ทับ
q4 = db.get_quote(q3["id"])
pg = cust.get(f"/q/{q4['token']}").text
assert "ยังไม่มีลายเซ็นบริษัท" in pg                                          # ยังไม่มีชื่อบริษัท/เลขภาษี
for k_, v_ in (("company_name", "บริษัท เจอเอไอ จำกัด"), ("company_tax_id", "0105555555555"), ("company_signer", "สมชาย ใจดี กรรมการ")):
    db.set_setting(k_, v_)
pg = cust.get(f"/q/{q4['token']}").text
assert "ผู้เสนอราคา ในนาม บริษัท เจอเอไอ จำกัด" in pg and "data:image/png;base64," in pg and "ยังไม่มีลายเซ็นบริษัท" not in pg
print("corporate PDF quote: signature block waits for company details OK")

# ---------- flag ปิดอีกครั้ง = กลับแบบเดิม ----------
F.set_enabled("agent_closing", False)
assert AG.make_quote(S1, ls, "year", ["th"])[0] is None and AG.contract()["version"] == 1
assert "ขอใบเสนอราคาจากทีม" in dash_all(login_as(S1), S1['token'])
print("agent_closing_smoke OK")
