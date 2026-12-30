"""ทดสอบการ์ด LINE ช่วงปิดการขายถึงเริ่มงาน (แผน LINE OA รอบ 5, flag line_deal, app/deal_line.py) ผ่านเส้นทางจริงของแอป
· ปิด flag = ของเดิม · ใบเสนอราคา ยืนยัน QR แนบสลิป ไม่ผ่าน จ่ายแล้ว ใบเสร็จ · เข้าบัญชีด้วย LINE (ใหม่ = ผูกให้ · บัญชีเดิม = ไม่ผูกเอง)
· ทวงตามเวลา ไม่เกินวันละ 1 หยุดเมื่อลูกค้าคุย · ติดตั้ง ร่าง เผยแพร่ เชื่อมเพจ · แจ้งตัวแทนและหัวหน้าทีม · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-dl-"), "smoke.db")
os.environ.update({"LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_DEEP_AUDIT": "0", "GEO_LINE_OA_ID": "@jortest", "PROMPTPAY_ID": "0812345678"})
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db, app.pipeline as P, app.line_oa as LO, app.flags as F, app.agents as AG, app.deal_line as D, app.line_cards as LC, app.line_login as LL, app.partners as PT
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


aid = db.create_tenant("o@dl.test", hash_pw("pw123456"), "เจ้าของ", is_admin=True)
adm = TestClient(app, follow_redirects=False)
adm.post("/login", data={"email": "o@dl.test", "password": "pw123456"})

# ---------- ปิด flag = ข้อความแบบเดิม ----------
a = lead("shop-a.co.th", U["a"])
q0 = quote(a)
P.send_quote(q0)
assert len(pushes()) == 1 and pushes()[0]["messages"][0]["type"] == "text" and not D.run(dt.datetime.now().replace(hour=10), True)
assert tap(U["a"], f"qt:ask:{q0['id']}") == "postback_ignored"
db.update_quote(q0["id"], status="cancelled")

# ---------- สวิตช์ในหน้าการ์ด LINE ----------
page = adm.get("/admin/line/cards").text
assert 'id="deal-switch"' in page and "ปิดอยู่" in page and "deal_quote" in page
assert adm.post("/admin/line/cards/switch", data={"on": "1"}).status_code == 403
tok = csrf(adm, "/admin/line/cards")
assert adm.post("/admin/line/cards/switch", data={"on": "1", "csrf_token": tok}).status_code == 303 and D.on() and db.get_setting(D.SINCE)
db.set_setting(D.SINCE, "2020-01-01T00:00:00")
for g in LC.gallery():
    assert LP.render(g["message"]) and len(g["message"]["altText"]) <= 400 and len(blob(g["message"])) < 28000, g["key"]
    assert not re.search(r'"label": "[^"]{21,}"', blob(g["message"])), g["key"]
assert web.get("/q/sample/qr.png").headers["content-type"] == "image/png"

# ---------- ใบเสนอราคา: การ์ดใน LINE + อีเมลเดิม ----------
clear()
db.update_lead(a, email="buyer@shop-a.co.th", name="ร้านเอ", status="audited")
q = quote(a)
msg = P.send_quote(q)
c = pushes()[0]["messages"][0]
assert len(pushes()) == 1 and c["type"] == "flex" and "ดูและยืนยัน" in blob(c) and f"qt:ask:{q['id']}" in blob(c) and "ใช้ได้ถึง" in blob(c) and f"/q/{q['token']}" in blob(c) and "สิ่งที่ได้" in blob(c)
assert len(MAILS) == 1 and "ใบเสนอราคา" in MAILS[0][1] and "การ์ดใน LINE" in msg and "อีเมล" in msg
clear(); OK[0] = False
db.update_lead(a, email=None)
P.send_quote(q)
assert [p["messages"][0]["type"] for p in pushes()] == ["flex", "text"]                        # การ์ดไม่ผ่าน = ข้อความแบบเดิม
OK[0] = True
db.update_lead(a, email="buyer@shop-a.co.th")
# ภาษาอื่น / ขอไม่รับ = ไม่มีการ์ด
b = lead("en-b.com", U["b"], lang="en")
clear(); P.send_quote(quote(b)); assert pushes()[0]["messages"][0]["type"] == "text"

# ---------- ปุ่มในแชต ----------
clear()
assert tap(U["b"], f"qt:ask:{q['id']}") == "postback_ignored"                                  # LINE อื่นกดปุ่มของคนนี้ไม่ได้
assert tap(U["a"], f"qt:ask:{q['id']}") == "quote_ask" and len(ALERTS) == 1 and "ทีมเจอ.AI" in blob(SENT) and not pushes()
assert tap(U["a"], f"qt:ask:{q['id']}") == "quote_ask" and len(ALERTS) == 1                      # กดซ้ำไม่แจ้งซ้ำ

# ---------- ทวง: 2 วันไม่เปิด · ใกล้หมดอายุ · หมดอายุ ----------
c1 = lead("shop-c.co.th", U["c"])
qc = quote(c1); P.send_quote(qc)
day = lambda n, h=10: (dt.datetime.now() + dt.timedelta(days=n)).replace(hour=h, minute=0, second=0, microsecond=0)
clear()
assert D.run(day(1), True) == {} and D.run(day(3, 22), True) == {} and not pushes()                  # ยังไม่ครบ · กลางคืน
assert D.run(day(3), True) == {"unopened": 1} and "มีคำถามพิมพ์มา" in blob(pushes()) and len(pushes()) == 1      # ลูกค้า a คุยแล้ว = ไม่ทวง
assert D.run(day(3), True) == {} and D.run(day(4), True) == {}
left = lambda n: db.update_quote(qc["id"], valid_until=(day(5) + dt.timedelta(days=n)).date().isoformat())
left(3); clear(); assert D.run(day(5), True) == {"expiring": 1} and "ราคานี้ยืนได้ถึงวันนั้น" in blob(pushes())
left(-1); clear(); assert D.run(day(5), True) == {} and not pushes()                              # วันเดียวกันส่งไปแล้ว 1
assert D.run(day(6, 11), True) == {"expired": 1} and f"qt:new:{qc['id']}" in blob(pushes())
clear(); assert tap(U["c"], f"qt:new:{qc['id']}") == "quote_new" and "ขอใบเสนอราคาใหม่" in ALERTS[0]
assert D._room(c1, day(6, 12)) is False and D._room(c1, day(20)) is True
q2 = quote(c1); P.send_quote(q2); db.update_quote(q2["id"], sent_at=(dt.datetime.now() - dt.timedelta(days=1)).isoformat(timespec="seconds"))
ev(U["c"], type="message", message={"type": "text", "text": "ขอบคุณครับ"})
db.update_quote(qc["id"], status="cancelled"); db.update_quote(q2["id"], valid_until=day(90).date().isoformat())
clear(); assert D.run(day(21), True) == {} and not pushes()                                       # ลูกค้าพิมพ์มาหลังส่งใบ = หยุดทวง
db.update_quote(q2["id"], status="cancelled")
t0 = dt.datetime.now().replace(hour=10, minute=1)
assert D._tick(t0) and not D._tick(t0 + dt.timedelta(minutes=5)) and D._tick(t0 + dt.timedelta(minutes=12))

# ---------- ตัวแทน + หัวหน้าทีม ----------
F.set_enabled("sales_agents", True)
for nm, em in (("หัวหน้า ตัวอย่าง", "tl@dl.test"), ("แอน ตัวอย่าง", "ann@dl.test")):
    AG.apply(nm, em, "0812345678"); PT.activate(db.find_partner(email=em), "o")
tl, ann = db.find_partner(email="tl@dl.test"), db.find_partner(email="ann@dl.test")
db.update_partner(tl["id"], is_team_lead=1); db.update_partner(ann["id"], team_lead_id=tl["id"])
db.update_lead(a, partner_id=ann["id"])

# ---------- ยืนยัน → QR → สลิป → ไม่ผ่าน → สลิปใหม่ → จ่ายแล้ว ----------
clear()
u = f"/q/{q['token']}"
assert web.get(f"{u}/qr.png").status_code == 404                                                # ยังไม่ยืนยัน
r = web.post(f"{u}/accept", data={"name": "คุณเอ ทดสอบ", "agree": "1"}); assert r.status_code in (302, 303)
c = pushes()[0]["messages"][0]
assert "qr.png" in blob(c) and "#slip" in blob(c) and "จ่ายด้วยบัตร" not in blob(c)
assert re.search(r"openExternalBrowser=1#slip", blob(c)) and web.get(f"{u}/qr.png").content[:4] == b"\x89PNG"
assert [n[0] for n in NOTES] == [ann["id"]] and "ยอมรับใบเสนอราคา" in NOTES[0][1] and "shop-a.co.th" in blob(NOTES[0][2])
real = SP.available; SP.available = lambda: True
assert "จ่ายด้วยบัตร" in blob(D.pay_card(D.quote_view(db.get_quote(q["id"]), db.get_lead(a)), "https://x/q.png", True))
h = web.get(u).text; assert 'id="card"' in h and '<details id="slip"' in h
SP.available = real
assert 'id="slip"' in web.get(u).text
png = b"\x89PNG\r\n\x1a\n" + b"0" * 200
clear()
r = web.post(f"{u}/pay", files={"slip": ("s.png", png, "image/png")}); assert r.status_code in (302, 303), r.text[:300]
assert db.get_quote(q["id"])["status"] == "claimed" and "ได้รับสลิปแล้ว" in blob(pushes()) and D.SLIP_SLA in blob(pushes()) and "แนบสลิป" in NOTES[0][1]
assert "1 ชั่วโมงทำการ" in web.get(u).text
pay = adm.get("/admin/payments").text
assert f'action="/admin/quotes/{q["id"]}/reject"' in pay and all(x in pay for x in D.REASONS)
assert adm.post(f"/admin/quotes/{q['id']}/reject", data={"reason": "x"}).status_code == 403
clear()
tok = csrf(adm, "/admin/payments")
dec = [d["id"] for d in db.list_decisions("proposed", 50) if d["kind"] == "payment"]
r = adm.post(f"/admin/quotes/{q['id']}/reject", data={"reason": D.REASONS[1], "csrf_token": tok}); assert r.status_code == 303
z = db.get_quote(q["id"])
assert z["status"] == "accepted" and z["slip_note"] == D.REASONS[1] and "แนบสลิปใหม่" in blob(pushes()) and D.REASONS[1] in blob(pushes()) and len(MAILS) == 1 and D.REASONS[1] in MAILS[0][2]
assert dec and all(db.get_decision(d)["status"] == "rejected" for d in dec) and D.REASONS[1] in web.get(u).text and "สลิปไม่ผ่าน" in adm.get(f"/admin/leads/{a}").text
assert "does not match" in web.get(u + "?lang=en").text and "ยอดเงินไม่ตรง" in web.get(u + "?lang=th").text
assert "ไม่ได้รอตรวจ" in P.reject_payment(z, "ซ้ำ") and "ใส่เหตุผล" in P.reject_payment(z, " ")
web.post(f"{u}/pay", files={"slip": ("s.png", png, "image/png")})
assert db.get_quote(q["id"])["slip_note"] is None

LL.on = lambda: True
clear()
P.confirm_payment(db.get_quote(q["id"]), "o")
z = db.get_quote(q["id"]); tid, bid = z["tenant_id"], z["brand_id"]
assert z["status"] == "paid" and len(pushes()) == 1, len(pushes())
ms = pushes()[0]["messages"]
assert "ยินดีต้อนรับสู่เจอ.AI" in blob(ms[0]) and "ขั้นที่ 2 จาก 4" in blob(ms[0]) and AG.name_of(ann) in blob(ms[0]) and "/auth/line/app?next=" in blob(ms[0]) and "เข้าด้วย LINE" in blob(ms[0])
assert len(ms) == 2 and "ดาวน์โหลดใบเสร็จ" in blob(ms[1]) and "/doc/" in blob(ms[1])
assert any("รหัสผ่าน" in m[2] or "พร้อมแล้ว" in m[1] for m in MAILS)                              # อีเมลเดิมยังไป
assert db.tenant_line_uids(tid) == [U["a"]]
by = {}
for pid, text, card in NOTES:
    by.setdefault(pid, []).append((text, card))
assert "จ่ายแล้ว" in by[ann["id"]][0][0] and "ปิดการขายได้ 1 ราย" in by[tl["id"]][0][0] and "shop-a" not in blob(by[tl["id"]]) and "ค่าคอมขั้นที่ 2" in by[tl["id"]][0][0], by
clear(); assert D.paid(q["id"], True, False) is False and not SENT                                  # เรียกซ้ำไม่ส่งซ้ำ

# ---------- ใบเสร็จงวดถัดไป ----------
AC.issue_receipt(z, AC._items(z, first=False), "stripe", ("2027-02-01", "2027-02-28"), stripe_ref="in_1", total=100)
assert len(pushes()) == 1 and "ใบเสร็จ" in blob(pushes()) and "2570" in blob(pushes())
clear(); AC.issue_receipt(z, AC._items(z, first=False), "stripe", ("2027-02-01", "2027-02-28"), stripe_ref="in_1", total=100); assert not pushes()

# ---------- เข้าบัญชีด้วย LINE ----------
FAKE = {}
LL.config = lambda: {"id": "123", "secret": "s"}


def fake_http(method, url, **kw):
    if url == LL.TOKEN:
        return 200, {"id_token": "i", "access_token": "a"}
    if url == LL.VERIFY:
        return 200, {"aud": "123", "nonce": kw["data"]["nonce"], "sub": FAKE["uid"], "name": "ทดสอบ"}
    return 200, {"friendFlag": True}


LL._http = fake_http


def via_line(uid, start):
    from urllib.parse import urlsplit, parse_qs
    c = TestClient(app, follow_redirects=False)
    r = start(c)
    FAKE["uid"] = uid
    st = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    return c, c.get(f"/auth/line/callback?code=good&state={st}")


app_start = lambda nxt: (lambda c: c.get("/auth/line/app", params={"next": nxt}))
c, r = via_line(U["a"], app_start(f"/brands/{bid}"))
assert r.headers["location"] == f"/brands/{bid}" and c.get(f"/brands/{bid}").status_code == 200 and c.get("/admin").status_code in (302, 303)
assert c.get("/auth/line/app?next=/account/password").headers["location"] == "/account/password"      # เข้าอยู่แล้ว = ไปเลย
for bad in ("https://evil.test/x", "//evil.test", "/admin", "/brands/../admin", "/appx"):
    assert via_line(U["a"], app_start(bad))[1].headers["location"] == "/app", bad
c, r = via_line(U["d"], app_start("/app"))
assert r.status_code == 404 and "ยังไม่ได้ผูกกับบัญชีลูกค้า" in r.text
main_start = lambda c: c.post("/auth/line/start", data={"kind": "main", "csrf_token": csrf(c, "/login")})
assert via_line(U["a"], main_start)[1].headers["location"] == "/app"
db.link_tenant_line(aid, U["d"], "x"); assert LL.tenant_for(U["d"]) is None                         # ทีมงานไม่เข้าทางลูกค้า
# บัญชีที่มีอยู่ก่อน: อีเมลบนลีดเป็นของใครก็ได้ → ไม่ผูกให้เอง
vic = db.create_tenant("victim@x.test", hash_pw("vicpass123"), "เหยื่อ")
e = lead("shop-e.co.th", U["e"], email="victim@x.test")
qe = quote(e); P.send_quote(qe); P.accept_quote(db.get_quote(qe["id"]), "คนอื่น"); clear()
P.confirm_payment(db.get_quote(qe["id"]), "o")
assert db.get_quote(qe["id"])["tenant_id"] == vic and not db.tenant_line_uids(vic) and via_line(U["e"], app_start("/app"))[1].status_code == 404
assert "/login" in blob(pushes()[0]["messages"][0]) and "ใช้บัญชีเดิม" in blob(pushes())
# ผูกเองจากหน้าบัญชี: ต้องใส่รหัสผ่าน
v = TestClient(app, follow_redirects=False); v.post("/login", data={"email": "victim@x.test", "password": "vicpass123"})
tok = csrf(v, "/account/password")
assert "รหัสผ่านไม่ถูกต้อง" in v.post("/account/line", data={"password": "bad", "csrf_token": tok}).text and v.post("/account/line", data={"password": "vicpass123"}).status_code == 403
r = v.post("/account/line", data={"password": "vicpass123", "csrf_token": tok}); FAKE["uid"] = U["f"]
st = re.search(r"state=([^&]+)", r.headers["location"]).group(1)
assert v.get(f"/auth/line/callback?code=good&state={st}").headers["location"].startswith("/account/password") and db.tenant_line_uids(vic) == [U["f"]]
assert via_line(U["f"], app_start("/app"))[1].headers["location"] == "/app"
assert "ปิดการเข้าด้วย LINE แล้ว" in v.post("/account/line", data={"act": "off", "csrf_token": tok}).text and LL.tenant_for(U["f"]) is None

# ---------- เริ่มงาน: ติดตั้ง · ร่าง · เผยแพร่ · เชื่อมเพจ ----------
for x in db.list_quotes(e):
    db.update_quote(x["id"], brand_id=None)
clear(); assert D.run(day(1), True) == {} and not CHECKS
assert D.run(day(4, 12), True) == {"install": 1} and CHECKS == [bid] and f"/brands/{bid}/assets" in blob(pushes()) and "ติดตั้งตัวเชื่อม" in blob(pushes())
clear(); assert D.run(day(8, 12), True) == {} and [n[0] for n in NOTES] == [ann["id"]] and "ยังไม่ติดตั้งตัวเชื่อม" in NOTES[0][1] and not pushes()
clear(); D.run(day(8, 12), True); assert not NOTES and not pushes()
cid = db.create_content_item(bid, None, "th", "ฟอกสีฟันนานไหม", "", "", "x", "", "auto")
assert D.run(day(8, 12), True) == {"draft": 1} and "ฟอกสีฟันนานไหม" in blob(pushes()) and D.run(day(9, 13), True) == {}
clear(); db.mark_content_published(cid, None, "https://shop-a.co.th/geo/1")
assert D.run(day(9, 14), True) == {"published": 1} and "https://shop-a.co.th/geo/1" in blob(pushes()) and D.run(day(9, 15), True) == {}
clear(); real_i, SU.installed = SU.installed, lambda b: (True, "ok")
SC.available = lambda: {"facebook": True}
assert D.run(day(12), True) == {"connect": 1} and "/connect/k/" in blob(pushes()) and D.run(day(14), True) == {} and D.onboarding(db.get_brand(bid)) == 2
# ของเก่าก่อนเปิดใช้ ไม่ทวง
db.set_setting(D.SINCE, day(1).isoformat(timespec="seconds")); clear(); assert D.run(day(5), True) == {} and not SENT
# งานหลักไม่ล้มเมื่อการ์ดพัง
g = lead("shop-g.co.th", U["0"]); qg = quote(g); D.quote_card = None
P.send_quote(qg); assert db.get_quote(qg["id"])["status"] == "sent" and pushes()[-1]["messages"][0]["type"] == "text"
print("deal_line_smoke: ok")
