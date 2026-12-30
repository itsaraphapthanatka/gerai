"""ทดสอบการ์ด LINE ช่วงใช้บริการ ต่ออายุ ค้างชำระ พัก และหมดสัญญา (แผน LINE OA รอบ 6, flag line_renew, app/renew_line.py)
· ปิด flag = อีเมลเดิมอย่างเดียว · วันที่ใช้ได้ถึง/ครบสัญญา · ใบแจ้งหนี้+QR+เตือน+สลิปไม่ผ่าน · บัตร: แจ้งก่อนตัด ตัดไม่ผ่าน พัก คืน ยกเลิก เปลี่ยนใจ หมด
· PromptPay ไม่ต่ออายุ · รายปี · สรุปวันจันทร์ · ร่างค้าง · ทดลองใช้ · ตรวจซ้ำ 30 วัน · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-rn-"), "smoke.db")
os.environ.update({"LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_DEEP_AUDIT": "0", "GEO_LINE_OA_ID": "@jortest", "PROMPTPAY_ID": "0812345678"})
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db, app.pipeline as P, app.line_oa as LO, app.flags as F, app.agents as AG, app.deal_line as D, app.renew_line as R, app.billing as B, app.results as RS, app.crm_customers as CC, app.agent_rollout as AR, app.line_cards as LC, app.line_login as LL, app.partners as PT
import app.success as SU, app.mailer as MM, app.quotes as Q, app.stripe_pay as SP, app.social_connect as SC, app.connect_link as CL, app.accounting as AC, app.line_preview as LP
from app.main import app, hash_pw

db.init_db()
db.set_setting("agent_welcome", "0")
P.RUN_INLINE = SU.RUN_INLINE = True
SU.HOOKS["autopilot"] = lambda bid: None
CHECKS = []
SU.HOOKS["health"] = lambda bid: CHECKS.append(bid)
ALERTS, SENT, NOTES, MAILS = [], [], [], []
P.alert_admins = lambda *a, **k: ALERTS.append(a[0])
LO.config = lambda: {"token": "tok", "secret": "sec"}
OK = [True]
LO._post = lambda path, payload: SENT.append((path.rsplit("/", 1)[1], payload)) or OK[0]
AG._notify_agent = lambda p, text, **k: NOTES.append((p["id"], text, k["card"]() if k.get("card") else None))
MM.config = lambda *a, **k: {"host": "x"}
MM.is_deliverable = lambda e: bool(e) and not e.endswith("@geo.local")
MM.send = lambda to, subj, html, text=None, **k: MAILS.append((to, subj, text or html))
import app.deliverability as DV
DV.mx_ok = lambda e: True
AC.pdf_bytes = lambda doc: None
U = {n: "U" + n * 32 for n in "abcdef0123"}
N = [0]
blob = lambda m: json.dumps(m, ensure_ascii=False)
pushes = lambda: [p for k, p in SENT if k == "push"]
clear = lambda: [x.clear() for x in (SENT, NOTES, ALERTS, MAILS)]
web = TestClient(app, follow_redirects=False)


def ev(uid, **e):
    N[0] += 1
    SENT.clear()
    return P.handle_line_webhook({"events": [{"source": {"userId": uid}, "replyToken": "rt", "webhookEventId": f"e{N[0]}", **e}]})[0]


tap = lambda uid, data: ev(uid, type="postback", postback={"data": data})


def lead(dom, uid, **f):
    i = db.add_lead(f"https://{dom}", dom, source="line")
    db.update_lead(i, line_user_id=uid, contact="LINE", token="TK" + dom.replace(".", "")[:12], audit_json=json.dumps({"ok": True, "checks": []}), audit_at=db.now(), **f)
    return i


def quote(lid):
    q = P.create_quote(db.get_lead(lid), "pro", setup=False)
    q = q if not isinstance(q, int) else db.get_quote(q)
    return db.get_quote(q["id"])


def csrf(c, url):
    m = re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text)
    assert m, url
    return m.group(1)


aid = db.create_tenant("o@rn.test", hash_pw("pw123456"), "เจ้าของ", is_admin=True)
adm = TestClient(app, follow_redirects=False)
adm.post("/login", data={"email": "o@rn.test", "password": "pw123456"})

# ---------- เตรียมลูกค้า ----------
F.set_enabled("sales_agents", True)
AG.apply("แอน ตัวอย่าง", "ann@rn.test", "0812345678"); PT.activate(db.find_partner(email="ann@rn.test"), "o")
ann = db.find_partner(email="ann@rn.test")
T0 = dt.date.today()
day = lambda n, h=10: dt.datetime.combine(T0 + dt.timedelta(days=n), dt.time(h))
iso = lambda d: d.isoformat()
LL.on = lambda: True


def customer(dom, uid, ago, cycle="month", stripe=False, agent=False, email=None):
    """ลูกค้าที่จ่ายงวดแรกไปแล้ว ago วัน"""
    i = lead(dom, uid, email=email or f"o@{dom}", **({"partner_id": ann["id"]} if agent else {}))
    q = P.create_quote(db.get_lead(i), "pro", setup=False, cycle=cycle)
    db.update_quote(q["id"], status="claimed", **({"paid_via": "stripe", "stripe_subscription_id": "sub_" + dom[:6], "stripe_customer_id": "cus_x"} if stripe else {}))
    P.confirm_payment(db.get_quote(q["id"]), "o")
    at = day(-ago)
    with db.get_conn() as c:
        c.execute("UPDATE quotes SET paid_at=? WHERE id=?", (at.isoformat(timespec="seconds"), q["id"]))
        c.execute("UPDATE acct_docs SET period_start=?, period_end=? WHERE quote_id=?", (*AC.period_of(q, at.date()), q["id"]))
    q = db.get_quote(q["id"])
    db.link_tenant_line(q["tenant_id"], uid, "paid")
    AC.refresh_dates()
    clear()
    return q


plan = lambda q: db.get_tenant(q["tenant_id"])["plan"]
again = lambda q: db.get_quote(q["id"])
month_end = lambda q, n=1: AC.add_months(AC._date(q["paid_at"]), n) - dt.timedelta(days=1)
only = lambda *ks: {k: v for k, v in R.run(*ks).items()}


def back_to(q, left):
    """ย้ายวันจ่ายให้เหลืออีก left วันก่อนรอบใหม่ (left ติดลบ = เลยแล้ว)"""
    for n in range(1, 70):
        if (month_end({"paid_at": iso(T0 - dt.timedelta(days=n))}) + dt.timedelta(days=1) - T0).days == left:
            return n
    raise AssertionError(left)


# ---------- ปิด flag = ของเดิม ----------
a = customer("shop-a.co.th", U["a"], back_to(None, 7), agent=True)
t = db.get_tenant(a["tenant_id"])
assert t["paid_until"] == iso(month_end(a)) and t["contract_end"] is None
AC.run(day(0)); inv = db.find_acct_doc("invoice", quote_id=a["id"])
assert inv and len(MAILS) == 1 and not pushes() and not NOTES and not R.run(day(0), True)
assert tap(U["a"], f"bl:ask:{a['id']}") == "postback_ignored"
with db.get_conn() as c:
    c.execute("DELETE FROM acct_docs WHERE id=?", (inv["id"],))

# ---------- สวิตช์ + แกลเลอรี ----------
page = adm.get("/admin/line/cards").text
assert 'id="renew-switch"' in page and 'id="deal-switch"' in page and "renew_invoice" in page
assert adm.post("/admin/line/cards/switch", data={"on": "1", "what": "renew"}).status_code == 403
tok = csrf(adm, "/admin/line/cards")
assert adm.post("/admin/line/cards/switch", data={"on": "1", "what": "renew", "csrf_token": tok}).status_code == 303 and R.on() and not D.on()
for g in R.samples():
    m = g[4]; assert LP.render(m) and len(m["altText"]) <= 400 and not re.search(r'"label": "[^"]{21,}"', blob(m)), g[0]

# ---------- PromptPay: ใบแจ้งหนี้ → เตือน → สลิป → ไม่ผ่าน → จ่าย ----------
clear(); AC.run(day(0)); inv = db.find_acct_doc("invoice", quote_id=a["id"])
m = pushes()[0]["messages"][0]
assert len(pushes()) == 1 and len(MAILS) == 1 and f"/bill/{inv['token']}/qr.png" in blob(m) and "openExternalBrowser=1#slip" in blob(m) and "ใบแจ้งหนี้รอบถัดไป" in blob(m)
assert web.get(f"/bill/{inv['token']}/qr.png").content[:4] == b"\x89PNG" and 'id="slip"' in web.get(f"/bill/{inv['token']}").text
clear(); AC.run(day(0)); assert not pushes() and not MAILS
assert R.run(day(1), True) == {} and [n[0] for n in NOTES] == [ann["id"]] and "จะต่ออายุ" in NOTES[0][1]
clear(); R.run(day(2), True); assert not NOTES and not pushes()
for n, word, agent in ((7, "ครบกำหนดชำระวันนี้", 0), (10, "เลยกำหนดชำระ 3 วัน", 1), (14, "เลยกำหนดชำระ 7 วัน", 1)):
    clear(); AC.run(day(n)); assert word in blob(pushes()) and len(MAILS) >= 1 and len(NOTES) == agent, (n, blob(pushes())[:300], NOTES)
clear()
png = b"\x89PNG\r\n\x1a\n" + b"0" * 200
r = web.post(f"/bill/{inv['token']}/pay", files={"slip": ("s.png", png, "image/png")}); assert r.status_code in (302, 303)
assert "ได้รับสลิปแล้ว" in blob(pushes()) and db.get_acct_doc(inv["id"])["status"] == "claimed"
pay = adm.get("/admin/payments").text; assert "ยอดเงินไม่ตรงกับใบแจ้งหนี้" in pay and f'/admin/acct/{inv["id"]}/reject' in pay
assert adm.post(f"/admin/acct/{inv['id']}/reject", data={"reason": "x"}).status_code == 403
clear(); adm.post(f"/admin/acct/{inv['id']}/reject", data={"reason": D.REASONS[0], "csrf_token": csrf(adm, "/admin/payments")})
z = db.get_acct_doc(inv["id"]); assert z["status"] == "open" and z["slip_note"] == D.REASONS[0] and "สลิปยังไม่ผ่าน" in blob(pushes()) and D.REASONS[0] in MAILS[0][2] and D.REASONS[0] in web.get(f"/bill/{inv['token']}").text
assert "ไม่ได้รอตรวจ" in AC.reject_claim(z, "ซ้ำ")
clear(); AC.suspend(a); assert plan(a) == "free" and "พักบริการไว้ก่อน" in blob(pushes()) and f"/bill/{inv['token']}" in blob(pushes()) and "ถูกพักบริการ" in NOTES[0][1] and any("พักบริการ" in x[1] for x in MAILS)
clear(); assert "อยู่แล้ว" in AC.suspend(a) and not pushes()
AC.mark_paid(db.get_acct_doc(inv["id"]), "o")
assert plan(a) == "pro" and len(pushes()) == 1 and "เปิดบริการแล้ว" in blob(pushes()) and "ดาวน์โหลดใบเสร็จ" in blob(pushes())
assert db.get_tenant(a["tenant_id"])["paid_until"] == iso(month_end(a, 2))
rc = db.find_acct_doc("receipt", invoice_id=inv["id"]); AC.void(rc, "ทดสอบยกเลิก"); assert db.get_tenant(a["tenant_id"])["paid_until"] == iso(month_end(a))
clear(); AC.mark_paid(db.get_acct_doc(inv["id"]), "o"); assert "ต่ออายุแล้ว" in blob(pushes())

# ---------- PromptPay: ไม่ต่ออายุ → เปลี่ยนใจ → ไม่ต่อ → 3 วันก่อนหมด → หมด → เหตุผล → ตรวจซ้ำ ----------
b = customer("shop-b.co.th", U["b"], back_to(None, 7), agent=True)
AC.run(day(0)); inv = db.find_acct_doc("invoice", quote_id=b["id"]); clear()
assert "ลูกค้าไม่ต่ออายุ" in adm.get(f"/admin/leads/{b['lead_id']}").text and adm.post(f"/admin/quotes/{b['id']}/renewal", data={"renew": "0"}).status_code == 403
tok = csrf(adm, f"/admin/leads/{b['lead_id']}")
assert adm.post(f"/admin/quotes/{b['id']}/renewal", data={"renew": "0", "csrf_token": tok}).status_code == 303
end = month_end(b)
assert again(b)["cancel_at"] == iso(end) and db.get_acct_doc(inv["id"])["status"] == "void" and "ยกเลิกการต่ออายุแล้ว" in blob(pushes()) and f"bl:keep:{b['id']}" in blob(pushes()) and "ค่าคอม" in NOTES[0][1] and len(MAILS) == 1
row = next(r for r in CC.rows() if r["tenant_id"] == b["tenant_id"]); assert row["cancel_at"] == end and row["next_date"] is None and "ไม่ต่ออายุ ใช้ได้ถึง" in adm.get("/admin/customers").text
clear(); AC.run(day(1)); assert not MAILS and not pushes()
assert tap(U["a"], f"bl:keep:{b['id']}") == "postback_ignored"
assert tap(U["b"], f"bl:keep:{b['id']}") == "renew_keep" and again(b)["cancel_at"] is None
clear(); AC.run(day(1)); assert "ใบแจ้งหนี้รอบถัดไป" in blob(pushes())
AC.set_renewal(again(b), False, "o"); clear()
assert R.run(day(1), True) == {} and R.run(day(3), True) == {"ending": 1} and "หมดบริการ" in blob(pushes()) and len(MAILS) == 1 and R.run(day(4, 12), True) == {}
clear(); AC.run(dt.datetime.combine(end, dt.time(9))); assert plan(b) == "pro"
AC.run(dt.datetime.combine(end + dt.timedelta(days=1), dt.time(9)))
assert plan(b) == "free" and "หมดบริการแล้ว" in blob(pushes()) and len(pushes()[0]["messages"][0]["quickReply"]["items"]) == 4 and any("หมดแล้ว" in x[1] for x in MAILS)
clear(); assert tap(U["b"], f"bl:why2:{b['id']}") == "renew_why" and any("ยังไม่เห็นผล" in (e["note"] or "") for e in db.list_lead_events(b["lead_id"]))
assert tap(U["b"], f"bl:recheck:{b['id']}") == "renew_recheck"
ALERTS.clear(); NOTES.clear(); assert tap(U["b"], f"bl:back:{b['id']}") == "renew_ask" and tap(U["b"], f"bl:back:{b['id']}") == "renew_ask" and len(NOTES) == 1
P.run_lead_audit = lambda lid, site, ip="": db.update_lead(lid, audit_json=json.dumps({"checks": [{"key": "csr", "status": "ok"}, {"key": "robots", "status": "fail"}]}))
clear(); assert R.run(day(20), True) == {} and R.run(day(31), True) == {"recheck": 1} and "ผลตรวจซ้ำ" in blob(pushes()) and R.run(day(32), True) == {}

# ---------- รายปี: สรุปก่อนต่ออายุ + ใบแจ้งหนี้ + อีก 7 วัน ----------
RS.visibility = lambda bid: {"series": [{"at": iso(T0 - dt.timedelta(days=300)), "asked": 20, "hits": 1}, {"at": iso(T0), "asked": 20, "hits": 9}]}
y0 = next(n for n in range(330, 372) if (AC.add_months(T0 - dt.timedelta(days=n), 12) - T0).days == 30)
y = customer("shop-y.co.th", U["c"], y0, "year")
t = db.get_tenant(y["tenant_id"]); assert t["paid_until"] == t["contract_end"] == iso(T0 + dt.timedelta(days=29))
AC.run(day(0)); inv = db.find_acct_doc("invoice", quote_id=y["id"]); clear()
assert R.run(day(0), True) == {"year": 1} and "9" in blob(pushes()) and "รอบแรก AI พูดถึง 1 จาก 20" in blob(pushes()) and f"/bill/{inv['token']}" in blob(pushes())
clear(); R.run(day(1), True); assert "สรุปก่อนต่ออายุ" not in blob(pushes())
wd = next(n for n in (23, 24, 25) if day(n).weekday() != 0)
clear(); assert R.run(day(wd), True) == {"upcoming": 1} and "อีก 7 วันครบกำหนดชำระ" in blob(pushes())
db.update_quote(y["id"], cancel_at=iso(T0 + dt.timedelta(days=29)))
MAILS.clear(); SU.step(next(c for c in SU.customers() if c["quote"]["id"] == y["id"]), day(1)); assert not any("ต่ออายุ" in m[1] for m in MAILS)
db.set_plan(y["tenant_id"], "free")

# ---------- บัตร (Stripe) ----------
SP.available = lambda: True
s = customer("shop-s.co.th", U["d"], back_to(None, 3), stripe=True, agent=True)
sub = s["stripe_subscription_id"]; SUB = {"status": "active", "default_payment_method": {"card": {"last4": "4242"}}}
SP._get_json = lambda path: SUB if isinstance(SUB, dict) else (_ for _ in ()).throw(RuntimeError("x"))
ts = lambda d: int(dt.datetime.combine(d, dt.time(12)).timestamp())
evt = lambda typ, **o: SP.handle_event({"type": typ, "data": {"object": o}})
wk = day(0)
real, SUB = SUB, None; R.run(day(0), True); assert "ตัดบัตรอัตโนมัติ" not in blob(pushes())                    # ถาม Stripe ไม่ได้ = ยังไม่บอก
SUB = {**real, "cancel_at_period_end": True}; R.run(day(0), True); assert "ตัดบัตรอัตโนมัติ" not in blob(pushes())
SUB = real; assert R.run(day(0), True).get("upcoming") == 1 and "4242" in blob(pushes()) and not db.find_acct_doc("invoice", quote_id=s["id"])
clear(); inv = dict(subscription=sub, billing_reason="subscription_cycle", amount_due=990000)
assert evt("invoice.payment_failed", id="in_f", attempt_count=1, next_payment_attempt=ts(T0 + dt.timedelta(days=3)), **inv) == "failed"
assert "ตัดบัตรไม่ผ่าน" in blob(pushes()) and "/auth/line/app?next=/account/billing" in blob(pushes()) and "ระบบจะลองใหม่" in blob(pushes()) and len(MAILS) == 1 and "ตัดบัตรไม่ผ่าน" in NOTES[0][1]
clear(); evt("invoice.payment_failed", id="in_f", attempt_count=1, next_payment_attempt=ts(T0 + dt.timedelta(days=3)), **inv); assert not pushes() and not MAILS
assert evt("invoice.payment_failed", id="in_f", attempt_count=4, next_payment_attempt=None, **inv) == "suspended" and plan(s) == "free" and "พักบริการ" in blob(pushes()) and "อัปเดตบัตร" in blob(pushes())
clear(); evt("customer.subscription.updated", id=sub, status="unpaid"); assert not pushes()
paid = dict(subscription=sub, billing_reason="subscription_cycle", amount_paid=990000, lines={"data": [{"period": {"start": ts(T0), "end": ts(AC.add_months(T0, 1))}}]})
assert evt("invoice.paid", id="in_2", **paid) == "renewed" and plan(s) == "pro" and "เปิดบริการแล้ว" in blob(pushes()) and len(pushes()) == 1
until = AC.add_months(T0, 1) - dt.timedelta(days=1); assert db.get_tenant(s["tenant_id"])["paid_until"] == iso(until) and again(s)["stripe_until"] == iso(until)
clear(); evt("invoice.paid", id="in_2", **paid); assert not pushes()
upd = lambda **o: evt("customer.subscription.updated", id=sub, status="active", **o)
clear(); pe = {"items": {"data": [{"current_period_end": ts(AC.add_months(T0, 1))}]}}
assert upd(cancel_at_period_end=True, **pe) == "updated" and again(s)["cancel_at"] == iso(until) and "ยกเลิกการต่ออายุแล้ว" in blob(pushes()) and "/account/billing" in blob(pushes()) and len(ALERTS) == 1
clear(); upd(cancel_at_period_end=True, **pe); assert not pushes() and not ALERTS
assert upd(cancel_at_period_end=False, **pe) == "updated" and again(s)["cancel_at"] is None and "ต่อบริการตามเดิมแล้ว" in blob(pushes())
assert "Stripe" in AC.set_renewal(again(s), False) and again(s)["cancel_at"] is None
upd(cancel_at_period_end=True, **pe); clear()
assert evt("customer.subscription.deleted", id=sub) == "cancelled" and plan(s) == "free" and "หมดบริการแล้ว" in blob(pushes()) and len(NOTES) == 1
clear(); evt("customer.subscription.deleted", id=sub); assert not pushes()

# ---------- สรุปวันจันทร์ · ร่างค้าง ----------
w = customer("shop-w.co.th", U["e"], 10)
mon = next(day(n) for n in range(0, 7) if day(n).weekday() == 0)
RS.visibility = lambda bid: {"series": [{"at": iso(mon.date() - dt.timedelta(days=8)), "asked": 20, "hits": 2}, {"at": iso(mon.date() - dt.timedelta(days=1)), "asked": 20, "hits": 5}]}
clear(); R.run(mon, True); mine = [p for p in pushes() if p["to"] == U["e"]]
assert len(mine) == 1 and "สรุปสัปดาห์นี้" in blob(mine) and "รอบก่อน 2 จาก 20" in blob(mine)
clear(); R.run(mon.replace(hour=15), True); assert not [p for p in pushes() if p["to"] == U["e"]]
db.create_content_item(w["brand_id"], None, "th", "ร่างเก่า", "", "", "x", "", "auto")
tue = mon + dt.timedelta(days=8); clear(); R.run(tue, True); assert "ร่างรอตรวจ" in blob([p for p in pushes() if p["to"] == U["e"]])
clear(); R.run(tue + dt.timedelta(days=2), True); assert "ร่างรอตรวจ" not in blob(pushes())
RS.visibility = lambda bid: {"series": []}
clear(); R.run(mon + dt.timedelta(days=14), True); assert "สรุปสัปดาห์นี้" not in blob(pushes())                     # ไม่มีอะไรใหม่ = ไม่ส่ง

# ---------- ทดลองใช้ ----------
tr = db.create_tenant("try@rn.test", hash_pw("pw123456"), "ทดลอง"); db.link_tenant_line(tr, U["f"], "account"); db.set_trial_until(tr, iso(T0 + dt.timedelta(days=3)))
clear(); assert R.run(day(0), True).get("trial") == 1 and "ทดลองใช้เหลือ 3 วัน" in blob([p for p in pushes() if p["to"] == U["f"]]) and not R.run(day(1), True).get("trial")
clear(); assert R.run(day(4), True).get("trial") == 1 and "หมดช่วงทดลองใช้แล้ว" in blob(pushes())

# ---------- ทุกภาษา · งานหลักไม่ล้มเมื่อการ์ดพัง · ตัวเตือนถูกเรียกจริง ----------
from app import i18n
src = open("app/renew_line.py", encoding="utf-8").read()
texts = {x for x in re.findall(r'(?<!f)"([^"]*[ก-๙][^"]*)"', src) if re.search(r"\{(dom|date)\}", x) and not re.match("[^ก-๙A-Za-z]", x)} | {"ช่วงทดลองใช้เหลือ {n} วัน", "หมดช่วงทดลองใช้แล้ว"}
assert len(texts) >= 13
for x in texts:
    for lg in ("en", "zh", "ja", "ko"):
        assert i18n.tr(x, lg, dom="d", date="x", n=1) != i18n.tr(x, "th", dom="d", date="x", n=1), (lg, x)
R.invoice_card = None; z = customer("shop-z.co.th", U["0"], back_to(None, 7)); AC.run(day(0)); assert db.find_acct_doc("invoice", quote_id=z["id"]) and len(MAILS) >= 1
hit = []; R.run = lambda now=None, force=False: hit.append(1); AR.run_jobs(day(0)); assert hit
print("renew_line_smoke: ok")
