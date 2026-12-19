"""ทดสอบการ์ด LINE: สรุปเช้าของตัวแทนข้อความเดียวต่อวัน · ปุ่มในแชต (ร่าง/ติดตามแล้ว) ใช้ได้เฉพาะเจ้าของดีล · LINE ล่ม = อีเมล ไม่ส่งซ้ำสองทาง
· การ์ดรายงานลูกค้าจากผลวัดจริง · ปุ่มทดสอบของเจ้าของ · การ์ดถูกตามข้อกำหนด Flex · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-aline-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""; os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"; os.environ["GEO_DEEP_AUDIT"] = "0"; os.environ["PUBLIC_BASE_URL"] = "https://jor.test"
for k in list(os.environ):
    if k.startswith(("GEO_FLAG_", "SMTP", "STRIPE")):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.flags as F, app.agents as A, app.partners as PT, app.pipeline as P, app.agent_deals as AD, app.agent_handoff as AH, app.agent_line as L, app.customer_line as C
import app.line_oa as LO, app.mailer as M, app.appointments as AP, app.success as S
from app.main import app
db.init_db(); ALERT = P.alert_admins; P.alert_admins = lambda *a, **k: None
POSTS, MAILS, OK = [], [], [True]
LO._post = lambda path, payload: POSTS.append((path, payload)) or OK[0]
M.config = lambda: {"smtp_host": "x"}; M.send_plain = lambda to, subj, text, *a, **k: MAILS.append((to, subj, text)); M.send = lambda to, subj, html, text="", **k: MAILS.append((to, subj, text))
LO.save_config("tok", "sec"); F.set_enabled("sales_agents", True); F.set_enabled("agent_closing", True); A.seed_academy()


def check(m):
    """ข้อกำหนด Flex ที่ทำให้ LINE ปฏิเสธทั้งข้อความ"""
    assert len(json.dumps(m, ensure_ascii=False).encode()) < 30000 and 0 < len(m["altText"]) <= 400 and m["contents"]["type"] == "bubble"
    def walk(x):
        if isinstance(x, list):
            return [walk(v) for v in x]
        if not isinstance(x, dict):
            return
        if x.get("type") == "text":
            assert x["text"].strip() or x["text"] == " "
        if x.get("type") == "box":
            assert x["layout"] in ("vertical", "horizontal", "baseline") and x["contents"]
        a = x.get("action")
        if a:
            assert len(a["label"]) <= 20, a
            assert a["type"] != "uri" or (a["uri"].startswith("https://") and len(a["uri"]) < 1000), a
            assert a["type"] != "postback" or len(a["data"]) <= 300
            assert a["type"] != "clipboard" or len(a["clipboardText"]) <= 1000
        for k, v in x.items():
            assert "olor" not in k or re.fullmatch(r"#[0-9A-Fa-f]{6}", v), (k, v)
            walk(v)
    walk(m["contents"]); return json.dumps(m, ensure_ascii=False)


def agent(name, email, uid):
    A.apply(name, email, "0812345678"); p = db.find_partner(email=email); PT.activate(p, "o")
    req = next(l for l in A.lessons() if l["required"]); A.submit_lesson(p["id"], req["id"], [q["answer"] for q in A.quiz_of(A.lesson(req["id"], p=p["id"]))])
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"), (p["id"], "condo", "graded", 90, 1, db.now(), db.now()))
    db.update_partner(p["id"], line_uid=uid); return db.get_partner(p["id"])
def lead(p, dom):
    i = db.add_lead(f"https://{dom}", dom, source="audit"); db.update_lead(i, partner_id=p["id"], email=f"secret@{dom}", contact="0899999999"); return i
X, Y = agent("แอน", "ann@jor-agents.co.th", "Uann"), agent("บี", "bee@jor-agents.co.th", "Ubee")
la, lb, lc = lead(X, "clinic.example"), lead(X, "hotel.example"), lead(X, "shop.example")
qa, m = A.make_quote(X, la, "year", ["th"]); assert qa, m
qb, m = A.make_quote(X, lb, "half", ["th"]); assert qb, m
sent = dt.date.fromisoformat(db.get_quote(qa["id"])["sent_at"][:10]); at = lambda d, h=9: dt.datetime.combine(sent + dt.timedelta(days=d), dt.time(h, 0))
pushes = lambda: [x for x in POSTS if x[0] == "/message/push"]

# ---------- สรุปเช้า ----------
POSTS.clear(); MAILS.clear()
assert L.daily(at(0))["agents"] == 0 and not POSTS
r = L.daily(at(3)); assert r["follow"] == 2 and r["agents"] == r["line"] == 1 and len(pushes()) == 1 and not MAILS                # 2 ดีล = 1 ข้อความ ไม่มีอีเมลซ้ำ
msg = pushes()[0][1]; assert msg["to"] == "Uann"; t = check(msg["messages"][0])
assert "clinic.example" in t and "hotel.example" in t and "วันนี้มี 2 เรื่อง" in t and f"ag:draft:{la}:{qa['id']}:3" in t and "secret@" not in t and "0899999999" not in t and "✓" not in t
assert "openExternalBrowser=1#leads" in t and L.daily(at(4))["agents"] == 0 and len(pushes()) == 1                               # ไม่มีเรื่องใหม่ = ไม่ส่ง
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO agent_meetings(lead_id,partner_id,token,status,slot_start,duration_min,format,confirmed_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)"),
              (lc, X["id"], "tk1", "confirmed", at(5, 14).replace(tzinfo=AP.TZ).isoformat(), 30, "video", db.now(), db.now(), db.now()))
POSTS.clear(); L.daily(at(5)); t = check(pushes()[0][1]["messages"][0])
assert "14:00" in t and "ยังไม่มีลิงก์ประชุม" in t and "ใส่ลิงก์ประชุม" in t and t.index("shop.example") < t.index("clinic.example")      # นัดวันนี้มาก่อน งานเดิมยังอยู่ในรายการ
OK[0] = False; POSTS.clear(); r = L.daily(at(7)); assert r["email"] == 1 and r["line"] == 0 and len(MAILS) == 1 and "clinic.example" in MAILS[0][2] and len(pushes()) == 2; OK[0] = True; MAILS.clear()
many = L.digest(X, [dict(kind="nurture", lead=1, name="a" * 60, sub="x")] * 9, sent); assert "ดูอีก 4 เรื่อง" in check(many)
print("morning digest: one card per agent · only when something is new · today's meeting first · email only when LINE fails OK")

# ---------- ปุ่มในแชต ----------
ev = lambda uid, data, n=[0]: n.__setitem__(0, n[0] + 1) or {"events": [{"type": "postback", "replyToken": "r", "webhookEventId": f"e{n[0]}", "source": {"userId": uid}, "postback": {"data": data}}]}
def press(uid, data):
    POSTS.clear(); out = P.handle_line_webhook(ev(uid, data)); return out[0], POSTS[0][1]["messages"] if POSTS else []
ref = f"{la}:{qa['id']}:3"
how, ms = press("Uann", "ag:draft:" + ref); assert how == "agent_draft" and ms[0]["type"] == "text" and f"/q/{qa['token']}" in ms[0]["text"] and "clipboard" in check(ms[1]) and POSTS[0][0] == "/message/reply"
for uid in ("Ubee", "Ustranger", ""):
    how, ms = press(uid, "ag:done:" + ref); assert how in ("agent_denied", "postback_ignored") and "clinic.example" not in json.dumps(ms, ensure_ascii=False)
assert "3" not in (AD._log(db.get_lead(la)).get(str(qa["id"]), {}).get("done") or {})
how, ms = press("Uann", "ag:done:" + ref); t = check(ms[0]); assert how == "agent_done" and "บันทึกการติดตามแล้ว" in t and "รอบถัดไปวันที่ 7" in t
assert "3" in AD._log(db.get_lead(la))[str(qa["id"])]["done"] and any("กดจาก LINE" in (e["note"] or "") for e in db.list_lead_events(la, 20))
n = len(db.list_lead_events(la, 50)); assert "บันทึกไว้แล้ว" in json.dumps(press("Uann", "ag:done:" + ref)[1], ensure_ascii=False) and len(db.list_lead_events(la, 50)) == n
assert "ครบทุกรอบแล้ว" in check(press("Uann", f"ag:done:{la}:{qa['id']}:14")[1][0])
A.cancel_quote(X, qb["id"]); assert press("Uann", f"ag:done:{lb}:{qb['id']}:3")[0] == "agent_closed"
assert press("Uann", "ag:done:1:1:99")[0] == "postback_ignored" and press("Uann", "ag:demo")[0] == "agent_demo" and press("Uann", "jp:call:x")[0] == "postback_ignored"
db.update_partner(X["id"], status="paused"); assert press("Uann", "ag:draft:" + ref)[0] == "agent_denied"; db.update_partner(X["id"], status="active")
print("buttons: draft to copy · mark followed once · other LINE accounts, paused agents and closed quotes refused OK")

# ---------- เรื่องด่วน ----------
POSTS.clear(); MAILS.clear(); db.update_quote(qa["id"], status="accepted"); P.confirm_payment(db.get_quote(qa["id"]), "o")
t = " ".join(check(m) for _, b in pushes() if b["to"] == "Uann" for m in b["messages"]); assert "ลูกค้าจ่ายแล้ว" in t and f"/lead/{la}/handoff?openExternalBrowser=1" in t
assert not any(to == X["email"] for to, *_ in MAILS)
import app.agent_meet as AM
mt = AM.active(lc); POSTS.clear(); AM.cancel(mt, "customer", "ติดประชุม"); assert "ลูกค้ายกเลิกนัด" in check(pushes()[0][1]["messages"][0])
POSTS.clear(); A._notify_agent(X, "💬 ลูกค้าถาม", card=lambda: 1 / 0); assert "ลูกค้าถาม" in check(pushes()[0][1]["messages"][0])                  # การ์ดพังก็ยังได้แจ้งเตือน
d = AH.data(db.get_quote(qa["id"])); AH._put(db.get_quote(qa["id"]), {**d, "asked_at": at(8).isoformat()})
assert any(x["kind"] == "handoff" for x in L.items(X, at(10))) and not any(x["kind"] == "handoff" for x in L.items(X, at(8, 12)))
print("instant cards: paid · cancelled meeting · generic fallback · no duplicate email OK")

# ---------- รายงานลูกค้า ----------
tid = db.create_tenant("cust@clinic-real.co.th", "x", "คลินิก"); bid = db.create_brand(tid, "คลินิก", "clinic.example", "ไทย") ; 
def vis(day, hits, n=10):
    rows = [{"engine": "chatgpt" if i % 2 else "gemini", "status": "named" if i < hits else "absent", "named": i < hits, "cited": False} for i in range(n)]
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO ai_visibility(brand_id,asked,cited,named,rate,report,checked_at) VALUES(?,?,?,?,?,?,?)"), (bid, n, 0, hits, hits / n, json.dumps({"rows": rows}), f"2026-12-{day:02d}T08:00:00"))
cust = lambda: {"brand": db.get_brand(bid), "tenant": db.get_tenant(tid), "lead": db.get_lead(la), "quote": db.get_quote(qa["id"]), "paid_at": dt.datetime.now()}
assert "ยังไม่มีผลวัด" in check(C.report_card(C.data(cust(), 1)))
vis(2, 0); vis(9, 0); t = check(C.report_card(C.data(cust(), 1))); assert "AI ยังไม่เอ่ยถึงคุณในรอบนี้" in t and "จำนวนครั้งที่ AI" not in t
vis(16, 4); D_ = C.data(cust(), 2); t = check(C.report_card(D_)); assert D_["series"][-1] == {"at": "2026-12-16", "asked": 10, "hits": 4} and sorted(D_["engines"]) == [("ChatGPT", 2, 5), ("Gemini", 2, 5)]
assert "จาก 10 ครั้งที่ถาม AI" in t and "รอบก่อน 0 จาก 10" in t and f"/brands/{bid}/report?openExternalBrowser=1" in t
POSTS.clear(); MAILS.clear(); how = S._send_report(cust(), 2); assert "LINE" not in how and not pushes() and len(MAILS) == 1                          # ไม่ได้ผูก LINE = อีเมลเดิม
db.update_lead(la, line_user_id="Ucust"); how = S._send_report(cust(), 2); assert "+ การ์ด LINE" in how and pushes()[0][1]["to"] == "Ucust" and len(MAILS) == 2
OK[0] = False; assert "LINE" not in S._send_report(cust(), 2); OK[0] = True
lo = S.lang_of; S.lang_of = lambda c: "en"; assert not C.send_report(cust(), 2); S.lang_of = lo
db.update_lead(la, unsub_at=db.now()); assert not C.send_report(cust(), 2)
print("customer report: real measurements incl. zero · email kept, LINE card added · opt-out and other languages skipped OK")

# ---------- ปุ่มทดสอบ ----------
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(); csrf = lambda h: re.search(r'name="csrf_token" value="([^"]+)"', h).group(1)
def staff(email, role):
    t = db.create_tenant(email, PW, email, is_admin=True); db.set_staff(t, role); c = TestClient(app); c.post("/login", data={"email": email, "password": "pw123456"}); return c
own, mgr = staff("owner@jor-agents.co.th", "owner"), staff("mgr@jor-agents.co.th", "manager")
def test(c):
    POSTS.clear(); MAILS.clear(); r = c.post("/admin/sales-agents/rollout-test", data={"csrf_token": csrf(c.get("/admin/sales-agents").text)}); assert r.status_code == 200
    return re.search(r'id="notice"[^>]*>([^<]*)', r.text).group(1)
assert "เฉพาะเจ้าของ" in test(mgr) and not POSTS and not MAILS
assert "ยังไม่ได้ผูก LINE" in test(own) and "อีเมลแทน" in test(own) and MAILS[0][0] == "owner@jor-agents.co.th" and not pushes()
LO.set_owner("Uowner"); assert "2 ใบ" in test(own) and len(pushes()) == 1 and pushes()[0][1]["to"] == "Uowner"
for m in pushes()[0][1]["messages"]:
    t = check(m); assert "ตัวอย่างสมมติ" in t and "ag:draft" not in t and "ag:done" not in t and m["altText"].startswith("[ทดสอบ]")
OK[0] = False; assert "ส่ง LINE ไม่ได้" in test(own)
print("owner test: sends sample cards to the owner only · clear reason when LINE is not ready OK")

# ---------- sandbox ใช้ OA เดียวกับเว็บจริง ----------
OK[0] = True; db.set_setting("line_owner_user_id", ""); UID = "U" + "a1" * 16
save = lambda c, **d: c.post("/admin/settings/line", data={"csrf_token": csrf(c.get("/admin/settings").text), **d}).text
assert 'name="owner_uid"' not in own.get("/admin/settings").text and "ผูกเจ้าของไม่สำเร็จ" in save(own, owner_uid=UID) and not LO.owner_id()        # เว็บจริงผูกด้วยรหัสในแชตเท่านั้น
assert LO.broadcast(["x"])
os.environ["GEO_ENV"] = "sandbox"; POSTS.clear(); db.set_setting("line_oa_id_auto", "@real")
assert not LO.broadcast(["x"]) and not LO.broadcast_messages([{"type": "text", "text": "x"}]) and not POSTS and LO.oa_id() == ""
h = own.get("/admin/settings").text; assert 'name="owner_uid"' in h and "ส่งออกอย่างเดียว" in h and "พิมพ์รหัส" not in h
assert "ยังไม่ได้ใส่ User ID" in test(own)
for bad in ("Uabc", "@jorai", "C" + "a1" * 16):
    assert "ผูกเจ้าของไม่สำเร็จ" in save(own, owner_uid=bad) and not LO.owner_id()
save(mgr, owner_uid=UID) if "owner_uid" in mgr.get("/admin/settings").text else None; assert not LO.owner_id()
save(own, owner_uid=UID); assert LO.owner_id() == UID and LO.config()["token"] == "tok"
assert "2 ใบ" in test(own) and "ปุ่มในแชตไม่ทำงาน" in own.get("/admin/settings").text and pushes()[0][1]["to"] == UID
POSTS.clear(); LO.notify_owner("hi"); assert POSTS[0][1]["messages"][0]["text"] == "[sandbox] hi"
os.environ.pop("GEO_ENV")
print("sandbox: send-only · no broadcast · owner linked by user ID, owner account only · production unchanged OK")

# ---------- รหัสผูกเจ้าของ: เห็นและยกเลิกได้เฉพาะเจ้าของ ----------
LO.set_owner("Uowner"); assert LO.link_code() in own.get("/admin/settings").text
h = mgr.get("/admin/settings").text; assert LO.link_code() not in h and "เห็นได้เฉพาะบัญชีเจ้าของ" in h and "ยกเลิกการผูก" not in h
k = staff("cfg@jor-agents.co.th", "manager"); r = next(t for t in db.list_staff() if t["email"].startswith("cfg@"))
with db.get_conn() as c:
    c.execute(db.q("UPDATE tenants SET staff_role='custom', staff_perms=? WHERE id=?"), (json.dumps({"settings": "edit"}), r["id"]))
assert "ได้เฉพาะเจ้าของ" in k.post("/admin/settings/line", data={"unlink": "1"}).text and LO.owner_id() == "Uowner"
t = k.post("/admin/settings/line", data={"bot_name": "x"}).text; assert "บันทึกแล้ว" in t and LO.link_code() not in t; db.set_setting("line_bot_name", "")
db.set_setting("line_link_code", "123456"); assert LO.link_code() != "123456"                              # รหัสเก่าที่เคยเห็นใช้ไม่ได้แล้ว
print("owner link code: owner account only · old codes void OK")

# ---------- ทีมงานรับแจ้งเตือนหลายคน ----------
OK[0] = True; LO.set_owner("Uowner"); db.set_setting(LO.STAFF_KEY, ""); seller = staff("sell@jor-agents.co.th", "sales")
tid = {t["email"].split("@")[0]: t["id"] for t in db.list_staff()}; EXP = lambda: [p[1]["to"] for p in POSTS]
def ls(c, name, **d):
    return c.post("/admin/settings/line-staff", data={"csrf_token": csrf(own.get("/admin/settings").text if c is own else c.get("/admin/sales-agents").text), "tid": tid[name], **d})
assert "ทีมงานที่รับแจ้งเตือนด้วย" in own.get("/admin/settings").text and 'id="line-staff"' not in mgr.get("/admin/settings").text
assert ls(mgr, "mgr").status_code == 403 and not LO._staff_codes()                                     # ผู้จัดการแก้ตั้งค่าไม่ได้
assert ls(own, "sell", uid="U" + "b2" * 16).status_code == 200 and not LO.staff_links()                    # เว็บจริงต้องพิมพ์รหัสเอง ใส่ User ID แทนไม่ได้
code = next(iter(LO._staff_codes())); assert code in own.get("/admin/settings").text
assert code not in str([dict(r) for r in db.list_staff_log(20)])                                          # รหัสไม่หลุดในประวัติทีมงาน
assert P.line_text("Uowner", code, "r") == "staff_linked" and not LO.staff_links()                       # เจ้าของพิมพ์รหัสของคนอื่น = ไม่ผูก
assert P.line_text("Usell", code.lower(), "r") == "staff_linked" and LO.staff_links() == {tid["sell"]: "Usell"} and not LO._staff_codes()
assert LO.link_staff_code("Uthief", code) is None and LO.owner_id() == "Uowner"                          # ใช้ครั้งเดียว
ls(own, "mgr"); c2 = LO._staff_codes(); db.set_setting(LO.STAFF_CODE_KEY, json.dumps({k: {**v, "exp": "2020-01-01T00:00:00"} for k, v in c2.items()}))
assert LO.link_staff_code("Umgr", next(iter(c2))) is None; LO.link_staff(tid["mgr"], "Umgr")            # หมดอายุ
POSTS.clear(); assert LO.notify_staff("x", "/admin/leads/1") == 2 and sorted(EXP()) == ["Umgr", "Usell"]
POSTS.clear(); assert LO.notify_staff("x", "/admin/decisions") == 1 and EXP() == ["Umgr"]                # สรุปเช้ามีตัวเลขเงิน: ฝ่ายขายไม่ได้
POSTS.clear(); assert LO.notify_staff("x", "/admin/payments") == 1 and EXP() == ["Umgr"]
POSTS.clear(); ALERT("ลีดใหม่", "/admin/leads/1"); assert sorted(EXP()) == ["Umgr", "Uowner", "Usell"]
o = P.owner_command; P.owner_command = lambda *a: (_ for _ in ()).throw(AssertionError("ทีมงานสั่ง CEO ได้")); P.line_text("Usell", "อนุมัติ 1", "r"); P.owner_command = o
assert "เจ้าของ, " in test(own) and sorted(p[1]["to"] for p in pushes()) == ["Umgr", "Uowner", "Usell"]
LO._post = lambda path, payload: POSTS.append((path, payload)) or payload.get("to") != "Usell"
r = test(own); assert "ส่งไม่ถึง: sell" in r; LO._post = lambda path, payload: POSTS.append((path, payload)) or OK[0]
LO.link_staff(tid["mgr"], "Uowner"); POSTS.clear(); ALERT("x", "/admin/leads/1"); assert EXP().count("Uowner") == 1   # LINE เดียวกับเจ้าของ = ส่งครั้งเดียว
with db.get_conn() as c:
    c.execute(db.q("UPDATE tenants SET disabled=1 WHERE id=?"), (tid["sell"],))
POSTS.clear(); assert LO.notify_staff("x", "/admin/leads/1") == 0 and "บัญชีถูกปิด" in own.get("/admin/settings").text
assert "เลือกบัญชีทีมงาน" in LO.invite_staff(tid["sell"]); ls(own, "sell", act="remove"); assert tid["sell"] not in LO.staff_links()
db.set_setting(LO.STAFF_KEY, json.dumps({str(9000 + i): f"Ux{i}" for i in range(LO.STAFF_MAX)})); assert "ไม่เกิน 10 คน" in LO.invite_staff(tid["mgr"]); db.set_setting(LO.STAFF_KEY, "")
os.environ["GEO_ENV"] = "sandbox"; LO.set_owner(UID)
assert "32 ตัว" in ls(own, "mgr", uid="Uabc").text and "ของเจ้าของอยู่แล้ว" in ls(own, "mgr", uid=UID).text and not LO.staff_links()
ls(own, "mgr", uid="U" + "c3" * 16); assert LO.staff_links() == {tid["mgr"]: "U" + "c3" * 16}; POSTS.clear(); LO.notify_staff("hi", "/admin/leads/1")
assert POSTS[0][1]["messages"][0]["text"] == "[sandbox] hi"; os.environ.pop("GEO_ENV")
print("staff recipients: one-use code in chat · only topics their role can open · receive-only · disabled account stops · sandbox by user ID OK")
print("agent_line_smoke OK")
