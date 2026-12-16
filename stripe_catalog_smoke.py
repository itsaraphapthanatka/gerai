"""ทดสอบจ่ายบัตรผ่าน Stripe สำหรับใบเสนอราคาแคตตาล็อก (ต่อภาษา · รายปี/2 งวด/4 งวด) — ไม่ยิง Stripe จริง (จำลอง API)
· โหมด test เปิดเสมอ · โหมด live ต้องให้เจ้าของติ๊กเปิด · ราคา inline ตามใบ: ตัดทุก 12/6/3 เดือน ยอด = ราคา × ภาษา × เดือน (รวมโปร) + VAT
· จ่ายงวดแรก → เปิดบัญชี + ใบเสร็จ + ค่าคอมตัวแทน · งวดถัดไป Stripe ตัดเอง → ใบเสร็จ + ค่าคอมงวดนั้น · ไม่ออกใบแจ้งหนี้ PromptPay ซ้ำ
· ลูกค้ายกเลิกกลางปีสัญญา → แจ้งทีมพร้อมจำนวนงวด/ยอดที่ค้าง (ครั้งเดียว) · ครบปีสัญญาแล้วยกเลิก = ไม่มีค้าง"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-stripecat-"), "smoke.db")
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
import app.stripe_pay as SP
import app.execs as X
import app.mailer as mailer
from app.main import app

db.init_db()
ALERTS = []
P.alert_admins = lambda *a, **kw: ALERTS.append(a[0] if a else "")
P._send_text = lambda lead, subject, body, plain=False: "อีเมล"
AG._notify_agent = lambda p, text, **k: None
mailer.config = lambda: {"host": "x"}; mailer.send = lambda *a, **k: None
X.set_mandate("refund_days", 0)
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
WH = "whsec_" + "t" * 32

calls = []


def fake_post(path, data, idem=None):
    calls.append((path, data, idem))
    if path == "/tax_rates":
        return {"id": "txr_7"}
    if path == "/checkout/sessions":
        return {"id": f"cs_test_{len(calls)}", "url": f"https://checkout.stripe.com/c/pay/cs_test_{len(calls)}"}
    raise RuntimeError("unexpected POST " + path)


SP._post = fake_post
SP._get_json = lambda path: (_ for _ in ()).throw(RuntimeError("unexpected GET " + path))

F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
AG.apply("Agent Ann", "ann@s.test", "0812345678")
A1 = db.find_partner(email="ann@s.test"); PT.activate(A1, "owner")
AG.submit_lesson(A1["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"),
              (A1["id"], "condo", "graded", 90, 1, db.now(), db.now()))
A1 = db.get_partner(A1["id"])
la = db.add_lead("https://condo-s.co.th", "condo-s.co.th", source="audit"); PT.attribute(la, A1["code"])
db.update_lead(la, email="buyer@condo-s.co.th")
q, msg = AG.make_quote(A1, la, "half", ["th", "en"])
assert q and q["status"] == "sent", msg
cust = TestClient(app)

# ---------- ไม่มีคีย์ = ไม่มีปุ่ม ----------
assert P.accept_quote(db.get_quote(q["id"]), "คุณบี", "1.2.3.4") == ""
assert "ชำระผ่าน Stripe" not in cust.get(f"/q/{q['token']}").text

# ---------- โหมด live: ต้องให้เจ้าของเปิดก่อน ----------
SP.save_config("sk_live_" + "x" * 24, WH)
assert SP.mode() == "live" and not SP.catalog_ready()
assert "ชำระผ่าน Stripe" not in cust.get(f"/q/{q['token']}").text
assert cust.post(f"/q/{q['token']}/stripe", follow_redirects=False).headers["location"] == f"/q/{q['token']}" and not calls
db.set_setting("stripe_catalog_live", "1")
assert SP.catalog_ready()
db.set_setting("stripe_catalog_live", "")

# ---------- โหมด test: เปิดเสมอ ----------
SP.save_config("sk_test_" + "x" * 24, "")
assert SP.mode() == "test" and SP.catalog_ready()
pg = cust.get(f"/q/{q['token']}").text
assert "ชำระผ่าน Stripe" in pg and "บัตรผ่าน Stripe ซึ่งตัดเงินอัตโนมัติต้นทุกงวด" in cust.get(f"/q/{q['token']}/contract").text
r = cust.post(f"/q/{q['token']}/stripe", follow_redirects=False)
assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/"), r.headers.get("location")
path, prm, idem = [x for x in calls if x[0] == "/checkout/sessions"][-1]
assert prm["mode"] == "subscription" and prm["line_items[0][price_data][currency]"] == "thb"
assert prm["line_items[0][price_data][unit_amount]"] == str(13900 * 2 * 6 * 100)                          # 2 ภาษา × 6 เดือน
assert prm["line_items[0][price_data][recurring][interval]"] == "month" and prm["line_items[0][price_data][recurring][interval_count]"] == "6"
assert "2 ภาษา (ไทย, อังกฤษ)" in prm["line_items[0][price_data][product_data][name]"]
import app.quotes as Q
assert ("line_items[0][tax_rates][0]" in prm) == bool(Q.vat_pct(db.get_quote(q["id"]))) and "line_items[1][price_data][currency]" not in prm and "discounts[0][coupon]" not in prm
assert prm["subscription_data[metadata][catalog]"] == "1" and prm["metadata[quote_id]"] == str(q["id"]) and f"-half-" in idem
print("checkout: test mode on · live needs owner · per-language price every 6 months + VAT, no setup/coupon OK")

# บริษัทจด VAT แล้ว → Stripe บวก VAT ทุกงวด
db.update_quote(q["id"], vat_pct=7)
SP._get_json = lambda path: {"data": []}
cust.post(f"/q/{q['token']}/stripe", follow_redirects=False)
prm = [x for x in calls if x[0] == "/checkout/sessions"][-1][1]
assert prm["line_items[0][tax_rates][0]"] == "txr_7"
db.update_quote(q["id"], vat_pct=0)
# รายปี / 4 งวด
for cyc, months, rate in (("year", 12, 9900), ("quarter", 3, 14900)):
    qq = dict(db.get_quote(q["id"]))
    db.update_quote(q["id"], cycle=cyc)
    it = SP.catalog_items(db.get_quote(q["id"]))
    assert it["line_items[0][price_data][recurring][interval_count]"] == str(months)
db.update_quote(q["id"], cycle="half")

# ---------- จ่ายงวดแรก ----------
SP.save_config("", WH)
q = db.get_quote(q["id"])


def event(typ, obj):
    return json.dumps({"id": "evt_x", "type": typ, "data": {"object": obj}}).encode()


def post(b):
    return cust.post("/stripe/webhook", content=b, headers={"Stripe-Signature": SP.sign(b, WH)}).json()["result"]


sess = {"id": "cs_test_9", "object": "checkout.session", "payment_status": "paid", "customer": "cus_9", "subscription": "sub_9",
        "metadata": {"quote_id": str(q["id"]), "lead_id": str(la)}, "client_reference_id": f"quote-{q['id']}"}
assert post(event("checkout.session.completed", sess)) == "paid"
q = db.get_quote(q["id"])
assert q["status"] == "paid" and q["paid_via"] == "stripe" and q["stripe_subscription_id"] == "sub_9"
assert len(db.list_acct_docs("receipt", lead_id=la)) == 1 and len(AG.lines(pid=A1["id"])) == 1
assert AG.lines(pid=A1["id"])[0]["base"] == 13900 * 2 * 6
# PromptPay ไม่ออกใบแจ้งหนี้งวดถัดไปให้ใบที่ตัดบัตร
paid = ACC._date(q["paid_at"])
ACC.run(dt.datetime.combine(ACC.add_months(paid, 6) - dt.timedelta(days=3), dt.time(9)))
assert not db.list_acct_docs("invoice", lead_id=la)
print("first instalment via Stripe → account + receipt + agent commission · no duplicate PromptPay invoice OK")

# ---------- งวดที่ 2: Stripe ตัดเอง ----------
amt2 = 13900 * 2 * 6 * 100
ts = int(dt.datetime.combine(ACC.add_months(paid, 6), dt.time(9)).timestamp())
inv2 = {"id": "in_2", "object": "invoice", "subscription": "sub_9", "billing_reason": "subscription_cycle", "amount_paid": amt2,
        "lines": {"data": [{"period": {"start": ts, "end": ts + 182 * 86400}}]}}
assert post(event("invoice.paid", inv2)) == "renewed"
assert len(db.list_acct_docs("receipt", lead_id=la)) == 2 and len(AG.lines(pid=A1["id"])) == 2
assert post(event("invoice.paid", inv2)) == "renewed" and len(AG.lines(pid=A1["id"])) == 2                 # ส่งซ้ำไม่ซ้ำ
print("instalment 2 charged by Stripe → receipt + commission for that instalment (idempotent) OK")

# ---------- ยกเลิกกลางปีสัญญา ----------
o = SP.catalog_owed(q, paid + dt.timedelta(days=10))
assert (o["paid_in_year"], o["left"], o["amount"]) == (1, 1, 13900 * 2 * 6)
o = SP.catalog_owed(q, ACC.add_months(paid, 6) + dt.timedelta(days=1))
assert (o["paid_in_year"], o["left"]) == (2, 0)
o = SP.catalog_owed(q, ACC.add_months(paid, 12) + dt.timedelta(days=1))                          # ปีสัญญาที่ 2 งวดแรก
assert (o["paid_in_year"], o["left"]) == (1, 1)

SP.catalog_owed = lambda q, today=None: {"instalments": 2, "paid_in_year": 1, "left": 1, "amount": 166800, "per": 166800}
n = len(ALERTS)
sub = {"id": "sub_9", "object": "subscription", "status": "active", "cancel_at_period_end": True}
assert post(event("customer.subscription.updated", sub)) == "mid-term"
assert len(ALERTS) == n + 1 and "ยังเหลือ 1 งวด" in ALERTS[-1] and "166,800" in ALERTS[-1]
assert post(event("customer.subscription.updated", sub)) == "updated" and len(ALERTS) == n + 1          # แจ้งครั้งเดียว
post(event("customer.subscription.deleted", sub))
assert not any("ยังเหลือ" in a for a in ALERTS[n + 1:])                                                  # แจ้งไปแล้วตอนกดยกเลิก
assert db.get_tenant(q["tenant_id"])["plan"] == "free"
# ครบปีสัญญาแล้วยกเลิก = ไม่มีค้าง
SP.catalog_owed = lambda q, today=None: {"instalments": 2, "paid_in_year": 2, "left": 0, "amount": 0, "per": 166800}
n = len(ALERTS)
assert SP._catalog_cancel_alert(q, db.get_lead(la), "") == "end-of-term" and len(ALERTS) == n
print("cancel mid-contract → team alerted once with instalments/amount owed · end of term = nothing owed OK")
print("stripe_catalog_smoke OK")
