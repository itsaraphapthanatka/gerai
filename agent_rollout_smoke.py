"""ทดสอบช่วง E: เปิดตัวแทนปิดการขายเองทีละกลุ่ม
· ค่าเริ่มต้นเดิม (flag เปิด + ไม่เคยเลือกขอบเขต) = ทุกคน · โหมดกลุ่มนำร่อง: คนในกลุ่มได้เครื่องมือใหม่ คนนอกกลุ่มเป็นแบบเดิมทุกหน้า
· หัวหน้านอกกลุ่มอนุมัติไม่ได้ · ถอดคนที่มีดีลค้างไม่ได้ · สัญญา 2 ฉบับ เลขไม่ซ้ำ · เจ้าของเท่านั้น · เช็กความพร้อมจากค่าจริง · DB ชั่วคราว ไม่ส่งอะไรออกนอก"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-roll-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""; os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"; os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith(("GEO_FLAG_", "PROMPTPAY", "STRIPE", "SMTP")):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.flags as F, app.agents as A, app.partners as PT, app.pipeline as P, app.agent_rollout as RO, app.agent_meet as AM, app.agent_deals as AD, app.agent_handoff as AH
from app.main import app
from agent_dash_pages import dash_all
db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
ALERTS, NOTES = [], []
P.alert_admins = lambda *a, **k: ALERTS.append(a[0] if a else "")
P._send_text = lambda *a, **k: "อีเมล"
A._notify_agent = lambda p, text, **k: NOTES.append((p["id"], text))
F.set_enabled("sales_agents", True); F.set_enabled("agent_closing", False)
csrf = lambda h: re.search(r'name="csrf_token" value="([^"]+)"', h).group(1)
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
def staff_client(email, role):
    tid = db.create_tenant(email, PW, email, is_admin=True); db.set_staff(tid, role)
    c = TestClient(app); assert c.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200; return c
own, mgr = staff_client("owner@r.test", "owner"), staff_client("mgr@r.test", "manager")
A.seed_academy(); req = next(l for l in A.lessons() if l["required"])
def agent(name, email, cert=True):
    A.apply(name, email, "0812345678"); p = db.find_partner(email=email); PT.activate(p, "o")
    A.submit_lesson(p["id"], req["id"], [q["answer"] for q in A.quiz_of(A.lesson(req["id"], p=p["id"]))])
    if cert:
        with db.get_conn() as c:
            c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"), (p["id"], "condo", "graded", 90, 1, db.now(), db.now()))
    return db.get_partner(p["id"])
def cli(p):
    c = TestClient(app); t = A.issue_login(p["id"], "t").rsplit("/", 1)[1]
    c.post(f"/agent/login/{t}", data={"csrf_token": csrf(c.get(f"/agent/login/{t}").text)}, follow_redirects=False); return c
def lead(p, dom):
    lid = db.add_lead(f"https://{dom}", dom, source="audit"); db.update_lead(lid, partner_id=p["id"], email=f"a@{dom}"); return lid
R = lambda p: db.get_partner(p["id"])
def act(action, c=own, **d):
    d["csrf_token"] = csrf(c.get("/admin/sales-agents").text)
    r = c.post(f"/admin/sales-agents/{action}", data=d); assert r.status_code == 200, (action, r.status_code); return r.text
note = lambda h: re.search(r'id="notice"[^>]*>([^<]*)', h).group(1)
L, X, Y, N = agent("หัวหน้า", "l@r.test"), agent("นำร่อง", "x@r.test"), agent("นอกกลุ่ม", "y@r.test"), agent("มือใหม่", "n@r.test", cert=False)
A.set_team_lead(L["id"], True, "o"); A.move_member(N["id"], L["id"], "o"); L, N = R(L), R(N)
cx, cy = cli(X), cli(Y); lx, ly, ln = lead(X, "x.example"), lead(Y, "y.example"), lead(N, "n.example")

# ---------- ค่าเริ่มต้นเดิม ----------
assert RO.mode() == "off" and not A.closing_for(X)
F.set_enabled("agent_closing", True)
assert RO.mode() == "all" and A.closing_for(X) and A.closing_for() and A.contract()["version"] == 2
F.set_enabled("agent_closing", False)
print("default: flag without a chosen scope = everyone (unchanged) OK")

# ---------- เปิดเป็นกลุ่มนำร่อง ----------
assert "เฉพาะเจ้าของ" in act("rollout", mgr, mode="pilot") and RO.mode() == "off" and 'id="rollout"' not in mgr.get("/admin/sales-agents").text
assert "เฉพาะเจ้าของ" in act("pilot-on", mgr, pid=X["id"]) and not A._get(R(X), "closing_pilot")
assert "ยังไม่มีใครในกลุ่ม" in note(act("rollout", mode="pilot")) and RO.mode() == "pilot" and not A.closing_for(R(X)) and not A.closing_for()
assert "เพิ่ม นำร่อง เข้ากลุ่มแล้ว" in note(act("pilot-on", pid=X["id"])) and any(i == X["id"] and "สิทธิ์ปิดการขายเอง" in t for i, t in NOTES)
X = R(X); assert A.closing_for(X) and A.closing_for(X["id"]) and not A.closing_for(Y)
bx, by = f"/agent/{X['token']}", f"/agent/{Y['token']}"
hx, hy = dash_all(cx, bx), dash_all(cy, by)
assert 'id="board"' in hx and "สัญญาตัวแทนอิสระ ฉบับที่ 2" in hx and 'id="help"' in hx
assert 'id="board"' not in hy and "ฉบับที่ 1" in hy and 'id="help"' not in hy and "ขอใบเสนอราคาจากทีม" in hy
for path in (f"/lead/{ly}/call", f"/lead/{ly}/prep"):
    assert cy.get(by + path).status_code == 404 and cx.get(bx + path.replace(str(ly), str(lx))).status_code == 200
assert A.make_quote(Y, ly, "year", ["th"])[0] is None
tok = csrf(hy); assert cy.post(f"{by}/help", data={"csrf_token": tok, "kind": "tech", "body": "ถามหน่อยครับ"}).status_code == 404
cy.post(f"{by}/lead/{ly}", data={"csrf_token": tok, "status": "quote"}); assert db.get_lead(ly)["agent_status"] == "quote" and any("ขอใบเสนอราคา" in a for a in ALERTS)
e13 = next(l for l in A.lessons() if l["module"] == 13)["id"]
assert "ขอนัด ส่งข้อเสนอ" in cx.get(f"{bx}/lesson/{e13}").text and "ขอนัด ส่งต่อทีม" in cy.get(f"{by}/lesson/{e13}").text and 'id="changed"' not in cy.get(f"{by}/lesson/{e13}").text
assert "รอบจ่ายตรงกับลูกค้า" in cx.get(f"{bx}/exam").text and "รอบจ่ายตรงกับลูกค้า" not in cy.get(f"{by}/exam").text
assert A.exam_facts(Y) == A.EXAM_FACTS != A.exam_facts(X)
print("pilot: members get new tools, contract, lessons and exam · everyone else unchanged on every page OK")

# ---------- หัวหน้านอกกลุ่ม ----------
act("pilot-on", pid=N["id"]); N = R(N)
q, msg = A.make_quote(N, ln, "year", ["th"])
assert q and "รอทีมเจอ.AI" in msg and "ไม่พบใบ" in A.approve_quote(L, q["id"], True)
A.cancel_quote(N, q["id"])
act("pilot-on", pid=L["id"]); L = R(L)
q, msg = A.make_quote(N, ln, "year", ["th"])
assert q and "รอหัวหน้าทีม" in msg and "ใบของลูกทีมที่รออนุมัติ 1" in RO.in_flight(L)
assert "ยังถอด หัวหน้า ไม่ได้" in RO.remove(L, "o") and "ยังถอด มือใหม่ ไม่ได้" in RO.remove(N, "o")
A.cancel_quote(N, q["id"]); assert "ถอด หัวหน้า" in RO.remove(L, "o") and "ถอด มือใหม่" in RO.remove(N, "o")
L, N = R(L), R(N); out = RO.add(L, "o", team=True); assert "หัวหน้า" in out and "มือใหม่" in out; L, N = R(L), R(N)
print("approvals: only a team lead inside the group approves, else the company · add whole team OK")

# ---------- ดีลค้าง ----------
q, _ = A.make_quote(X, lx, "year", ["th"]); assert q["status"] == "sent"
assert "มีใบเสนอราคาที่เปิดอยู่ 1" in note(act("pilot-off", pid=X["id"])) and A.closing_for(R(X))
assert "ตัวแทนออกเองค้างอยู่" in A.transfer_lead(lx, Y["id"], "ลองโอนให้คนนอกกลุ่ม", "o") and db.get_lead(lx)["partner_id"] == X["id"]
AD.close_deal(X, lx, q["id"], "lost", reason="price"); assert A.deal_stage(db.get_lead(lx))[0] == "lost" and RO.in_flight(X) == []
tk = {"csrf_token": csrf(dash_all(cx, bx))}
cx.post(f"{bx}/calendar", data={**tk, "days": [str(i) for i in range(7)], "times": "10:00, 14:00", "duration_min": "30", "lead_hours": "4", "horizon_days": "14", "format": "phone", "url": ""}); X = R(X)
db.update_lead(lx, agent_status="contacted"); cx.post(f"{bx}/lead/{lx}/meet", data={**tk, "action": "offer", "slot": AM.suggest(X)})
mt = AM.active(lx); cu = TestClient(app); MU = f"/meet/{mt['token']}"; assert RO.in_flight(X) == []
ok, _e = AM.book(mt, {"slot": AM.offered(mt)[0], "name": "คุณลูกค้า", "email": "", "phone": "0899999999", "consent": True}); assert ok, _e
assert RO.in_flight(X) == ["นัดที่ยืนยันแล้ว 1"] and "ยังถอด นำร่อง ไม่ได้" in RO.remove(X, "o") and "นัด" in cu.get(MU).text
AM.cancel(AM.active(lx), "agent", "ทดสอบ")
q, _ = A.make_quote(X, lx, "year", ["th"]); db.update_quote(q["id"], status="accepted"); P.confirm_payment(db.get_quote(q["id"]), "o")
assert RO.in_flight(X) == ["ใบส่งต่อที่ยังไม่กรอก 1"]
AH._put(db.get_quote(q["id"]), {**AH.data(db.get_quote(q["id"])), "at": db.now()}); assert RO.in_flight(X) == []
lx = lead(X, "x2.example")
db.update_lead(lx, agent_status="met")
assert "ถอด นำร่อง" in note(act("pilot-off", pid=X["id"])); X = R(X)
assert A.deal_stage(db.get_lead(lx)) == ("meeting", "นัดคุยแล้ว") and 'id="board"' not in dash_all(cx, bx)                       # สถานะใหม่แปลกลับเป็นแบบเดิม
act("pilot-on", pid=X["id"]); X = R(X); assert A.deal_stage(db.get_lead(lx))[0] == "met"
print("in-flight: cannot drop an agent or move an open quote outside the group · statuses map back OK")

# ---------- เปลี่ยนโหมด ----------
with_bad = note(act("rollout", mode="all")); assert "ยังเปิดให้ทุกคนไม่ได้" in with_bad and RO.mode() == "pilot"
assert "เปลี่ยนเป็น" in note(act("rollout", mode="all", force="1")) and A.closing_for(Y)
A.update_lead(Y, ly, "contacted"); qy, m = A.make_quote(R(Y), ly, "half", ["th"]); assert qy, m
n = note(act("rollout", mode="pilot")); assert "นอกกลุ่ม ไว้ในกลุ่ม" in n and A.closing_for(R(Y)), n
assert "มีดีลค้าง" in note(act("rollout", mode="off")) and RO.mode() == "pilot"
assert "เปลี่ยนเป็น" in note(act("rollout", mode="off", force="1")) and RO.mode() == "off" and not A.closing_for(R(X))
act("rollout", mode="pilot"); A.cancel_quote(R(Y), qy["id"]); RO.remove(R(Y), "o"); Y = R(Y)
os.environ["GEO_FLAG_AGENT_CLOSING"] = "1"; assert "จากเซิร์ฟเวอร์" in RO.set_mode("off", "o"); del os.environ["GEO_FLAG_AGENT_CLOSING"]
print("modes: all blocked while not ready · busy agents kept in the group · off needs confirm · server lock OK")

# ---------- สัญญาสองฉบับ ----------
A.accept_contract(Y["id"]); A.accept_contract(X["id"]); assert A.contract_accepted(Y["id"])["version"] == 1 and A.contract_accepted(X["id"])["version"] == 2
base = A.contract()["text"].replace("ฉบับร่าง — ต้องให้ที่ปรึกษากฎหมายตรวจรับรองก่อนใช้จริง", "ฉบับจริง"); act("contract", text=base + "\nข้อความปกติที่ทนายตรวจแล้ว")
assert A.contract(Y)["version"] == 3 and A.contract(X)["version"] == 3 and next(c for c in RO.readiness() if "ฉบับปิดการขายเอง" in c["label"])["state"] == "bad"
act("contract", text=A.contract(closing=True)["text"].replace("ฉบับร่าง — ต้องให้ที่ปรึกษากฎหมายตรวจรับรองก่อนใช้จริง", "ฉบับจริง") + "\nฉบับปิดการขายเองที่ทนายตรวจแล้ว", edition="closing", required="1")
assert A.contract(X)["version"] == 4 and A.contract(X)["closing"] and A.contract(Y)["version"] == 3 and "ฉบับปิดการขายเอง" not in A.contract(Y)["text"]
assert A.contract_accepted(X["id"], 2) and not A.contract_accepted(X["id"]) and not A.live(X) and A.make_quote(X, lx, "year", ["th"])[0] is None
A.accept_contract(X["id"]); assert A.live(X) and A.contract_accepted(X["id"])["text_sha"] == A.contract(X)["sha"]
act("contract", text=A.contract(closing=True)["text"], edition="closing", required="1"); assert A.contract(X)["version"] == 4          # ไม่แก้ = ไม่ขึ้นฉบับ
print("contracts: separate edition for the group · version numbers never reused · evidence kept OK")

# ---------- ความพร้อม ----------
st = lambda k: next(c for c in RO.readiness() if k in c["label"])["state"]
assert st("ช่องทางรับเงิน") == "bad" and st("ตัวเตือนนัด") == "bad" and st("ส่งข้อความ") == "bad"
db.set_setting("promptpay_id", "0812345678"); assert st("ช่องทางรับเงิน") == "ok"
AM.run_reminders(); AD.run_reminders(); assert st("ตัวเตือนนัด") == "ok" and st("สรุปเช้า") == "ok"
db.set_setting("agent_meet_last", (dt.datetime.now() - dt.timedelta(hours=3)).isoformat()); assert st("ตัวเตือนนัด") == "bad"
import app.stripe_pay as SP, app.line_oa as LO, app.mailer as M
SP_mode = SP.mode; SP.mode = lambda: "test"; assert st("บัตรเครดิตเป็นโหมดทดสอบ") == "bad"; SP.mode = SP_mode
ck = {c["label"]: c["ok"] for c in RO.agent_checks(X)}; assert ck["สัญญา"] and ck["ตอนที่ 7"] and ck["ใบรับรอง (เกณฑ์เดิม)"] is False
h = own.get("/admin/sales-agents").text; assert 'id="rollout"' in h and 'id="contract-closing"' in h and "อยู่ในกลุ่ม" in h
# แท็บ: ทุกแท็บมีส่วนของตัวเอง · ลิงก์ # เดิมยังมีอยู่จริง · บันทึกแล้วกลับแท็บเดิม · ข้อผิดพลาดเป็นแถบแดง
import re
tabs = re.findall(r'id="tb-(\w+)"', h); assert tabs == ["agents", "help", "rollout", "sell", "contract", "pay"] == re.findall(r'id="tab-(\w+)"', h), tabs
assert all(h.count(f'id="{x}"') == 1 for x in ("rollout", "help", "cases", "promos", "contract-text", "contract-closing", "settings", "lines"))
assert 'id="tb-rollout"' not in mgr.get("/admin/sales-agents").text                        # แท็บปิดการขายเอง = เจ้าของเท่านั้น
for action, d, at in (("settings", {}, "#settings"), ("promo-add", {"label": "x", "pct": "99", "ends_on": "2099-01-01"}, "#promos"), ("contract", {"required": "1"}, "#contract-text"),
                      ("contract", {"required": "1", "edition": "closing"}, "#contract-closing"), ("pilot-on", {"pid": X["id"]}, "#rollout"), ("help-answer", {}, "#help")):
    r = own.post(f"/admin/sales-agents/{action}", data={"csrf_token": csrf(h), **d}, follow_redirects=False); assert r.headers["location"].endswith(at), (action, r.headers["location"])
assert 'class="err" id="notice"' in act("promo-add", label="โปร", pct="99", ends_on="2099-01-01")
# บังคับยอมรับ: ปุ่มเดียว ไม่แตะข้อความ · ร่างบังคับได้เฉพาะ sandbox · บันทึกร่างเดิมไม่นับว่าตรวจแล้ว
v = A.contract(closing=True)["version"]; keep = db.get_setting("agent_contract_closing_text"); db.set_setting("agent_contract_required", "0"); assert st("ยังไม่บังคับ") == "warn"
act("contract-require"); assert A.contract(closing=True)["required"] and A.contract(closing=True)["version"] == v and st("บังคับยอมรับสัญญา") == "ok"
db.set_setting("agent_contract_required", "0"); db.set_setting("agent_contract_closing_text", A._closing_draft())
assert st("ยังเป็นร่าง") == "warn"; act("contract-require"); assert not A.contract(closing=True)["required"]
sv = LO.config, M.config; LO.config, M.config = (lambda: {"token": "t", "secret": "s"}), (lambda: None); assert st("ส่งข้อความ") == "warn"
os.environ["GEO_ENV"] = "sandbox"; assert st("อีเมล") == "skip"; act("contract-require"); assert A.contract(closing=True)["required"]; del os.environ["GEO_ENV"]
LO.config, M.config = sv; db.set_setting("agent_contract_closing_text", keep)
assert "TZ=Asia/Bangkok" in open("Dockerfile", encoding="utf-8").read()
print("readiness: real settings and job heartbeats · per-agent gaps · old-rubric certificates flagged OK")

# ---------- ตัวเตือนวิ่งเองในแอป ----------
import app.agent_line as AL
calls = []
real = AM.run_reminders, AL.daily
AM.run_reminders, AL.daily = (lambda *a: calls.append("meet")), (lambda *a: calls.append("daily"))
D = lambda h, d=1: dt.datetime(2031, 5, d, h, 30)
RO.run_jobs(D(3)); assert calls == ["meet"]                                                         # กลางคืนไม่ส่งสรุป
calls.clear(); RO.run_jobs(D(9)); RO.run_jobs(D(9)); assert calls == ["meet", "daily", "meet"]        # สรุปวันละครั้ง แม้ cron เรียกซ้ำ
AM.run_reminders = lambda *a: 1 / 0; calls.clear(); RO.run_jobs(D(9, 3)); assert calls == ["daily"]   # ตัวหนึ่งล้ม อีกตัวยังวิ่ง
F.set_enabled("sales_agents", False); calls.clear(); assert RO.run_jobs(D(9, 4)) == {} and not calls; F.set_enabled("sales_agents", True)
AM.run_reminders, AL.daily = real
for k in ("agent_daily_last", "agent_daily_claim", "agent_jobs_last"):
    db.set_setting(k, "")
assert st("สรุปเช้า") == "bad"; RO.run_jobs(dt.datetime.now().replace(hour=22)); assert st("สรุปเช้า") == "ok" and not db.get_setting("agent_daily_last")      # ตัวตั้งเวลาวิ่งแล้ว รอรอบ 9:00
for k in ("agent_meet_last", "agent_daily_last", "agent_daily_claim"):
    db.set_setting(k, "")
RO.run_jobs(dt.datetime.now().replace(hour=10)); assert st("ตัวเตือนนัด") == "ok" and st("สรุปเช้า") == "ok"
os.environ["GEO_AGENT_REMINDERS"] = "0"; assert RO.start_jobs() is False; del os.environ["GEO_AGENT_REMINDERS"]
db.set_setting("agent_meet_last", "")
with TestClient(app) as c:                                                                          # เปิดแอปจริง (startup) โดยไม่มี GEO_AUTORUN
    import time
    for _ in range(50):
        if db.get_setting("agent_meet_last"):
            break
        time.sleep(0.1)
assert db.get_setting("agent_meet_last") and RO.start_jobs() is False                               # เริ่มเธรดครั้งเดียว
print("jobs: run inside the app without GEO_AUTORUN · daily once, daytime only · isolated failures OK")
print("agent_rollout_smoke OK")
