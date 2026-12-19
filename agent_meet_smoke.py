"""ทดสอบช่วง C ของตัวแทนปิดการขายเอง (flag agent_closing)
· ปฏิทินตัวแทน: ตรวจค่า · ลิงก์ประชุม https เท่านั้น · เวลาว่างไม่ทับนัดเดิม
· ลิงก์นัด: เสนอ 2 เวลา → ลูกค้าเลือก+ยินยอม = นัดแล้ว · แจ้งสองฝ่าย · เลื่อน/ยกเลิกเอง · จองชนกันไม่ได้ · .ics · ลิงก์ปิดเมื่อดีลเปลี่ยนมือ/ขอไม่รับ
· เตือน 24 ชม./1 ชม. ครั้งเดียว · เลยเวลา → เตือนบันทึกผล · บันทึกหลังคุย = คุยจริง · ลูกค้าไม่มา
· ใบเตรียมคุย: หลักฐานจากผลตรวจ/ผลถาม AI · เลือกได้ 2 จุด · ใบส่งต่อ: หลังจ่าย → แจ้ง → กรอก → ทีมรับงาน → งานชิ้นแรก
· ตัวชี้วัดตัวแทนและหัวหน้าทีม (ไม่มีชื่อเว็บลูกค้า) · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-meet-"), "smoke.db")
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
import app.agent_meet as AM
import app.agent_prep as PR
import app.agent_handoff as AH
import app.execs as X
from app.main import app
from agent_dash_pages import dash_all
from app.sales_assets import bad_words

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
ALERTS, NOTES, CUST = [], [], []
P.alert_admins = lambda *a, **kw: ALERTS.append(a[0] if a else "")
P._send_text = lambda lead, subject, body, plain=False: (CUST.append((lead["id"], subject, body)), "ส่งอีเมลแล้ว")[1] if lead["email"] else ""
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
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(cl.get(f"/agent/login/{tok}").text)}, follow_redirects=False)
    return cl


owner = staff("owner@m.test", "owner")
F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
ag = []
for nm, em in (("Agent Ann", "ann@m.test"), ("Agent Bee", "bee@m.test"), ("Lead Lee", "lee@m.test")):
    AG.apply(nm, em, "0812345678")
    p = db.find_partner(email=em); PT.activate(p, "owner")
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    with db.get_conn() as c:
        c.execute(db.q("INSERT INTO academy_exams(partner_id,scenario,status,score,passed,started_at,graded_at) VALUES(?,?,?,?,?,?,?)"),
                  (p["id"], "condo", "graded", 90, 1, db.now(), db.now()))
    ag.append(p["id"])
A1, B1, L1 = (db.get_partner(i) for i in ag)
AG.set_team_lead(L1["id"], True, "owner"); AG.move_member(A1["id"], L1["id"], "owner")
A1, L1 = db.get_partner(A1["id"]), db.get_partner(L1["id"])


def lead(dom, email="", p=A1):
    i = db.add_lead(f"https://{dom}", dom, source="audit"); PT.attribute(i, p["code"])
    if email:
        db.update_lead(i, email=email)
    return i


la, lb, lc = lead("clinic-a.co.th", "k@clinic-a.co.th"), lead("hotel-b.co.th"), lead("cafe-c.co.th", "k@cafe-c.co.th")
U, UB = login_as(A1), login_as(B1)
BASE = f"/agent/{A1['token']}"
tok = csrf_of(dash_all(U, BASE))
post = lambda path, **d: U.post(BASE + path, data={"csrf_token": tok, **d})

# ---------- ปฏิทิน ----------
dash = dash_all(U, BASE)
assert 'id="calendar"' in dash and "ตั้งปฏิทินก่อน" in dash and 'id="metrics"' in dash and "ยังไม่มีนัดที่บันทึกผล" in dash
assert "ตั้งปฏิทินนัดคุยก่อน" in AM.offer(A1, la, [])
assert U.post(BASE + "/calendar", data={"days": ["0"], "times": "10:00"}).status_code == 403
for bad, word in (({"days": [], "times": "10:00"}, "เลือกวันที่รับนัด"), ({"days": ["1"], "times": ""}, "ใส่เวลาที่รับนัด"), ({"days": ["1"], "times": "25:00"}, "10:00"),
                  ({"days": ["1"], "times": "10:00", "url": "http://meet.google.com/x"}, "https://"), ({"days": ["1"], "times": "10:00", "url": "javascript:alert(1)"}, "https://")):
    assert word in post("/calendar", **bad).text, bad
    assert not AM.ready(db.get_partner(A1["id"]))
r = post("/calendar", days=[str(i) for i in range(7)], times="10:00, 10:15, 14:00", duration_min="30", lead_hours="4", horizon_days="14", format="video", url="")
assert "บันทึกปฏิทินนัดคุยแล้ว" in r.text and "ยังไม่มีลิงก์ประชุมประจำ" in r.text
A1 = db.get_partner(A1["id"])
S = AM.slots(A1)
assert len(S) > 20 and all(AM.AP.parse(x) >= AM.AP.now() + dt.timedelta(hours=3, minutes=59) for x in S) and all(x.endswith("+07:00") for x in S)
sug = AM.suggest(A1)
assert len(sug) == 2 and sug[0][:10] != sug[1][:10]
print("calendar: validation · https meeting link only · open slots · two suggestions on different days OK")

# ---------- ลูกค้าเลือกเวลา ----------
r = post(f"/lead/{la}/meet", action="offer", slot=sug)
m = AM.active(la)
assert m["status"] == "offered" and AM.offered(m) == sorted(sug) and AG.deal_stage(db.get_lead(la))[0] == "new"          # ส่งลิงก์ ≠ นัดแล้ว
assert f"/meet/{m['token']}" in r.text and "คัดลอกข้อความ" in r.text and AM.AP.label(sug[0]) in r.text
assert not bad_words(AM.invite_text(A1, m))
assert "ไม่พบดีลนี้" in AM.offer(B1, la, []) and UB.post(f"/agent/{B1['token']}/lead/{la}/meet", data={"csrf_token": csrf_of(dash_all(UB, B1['token'])), "action": "offer"}).status_code == 404
cust = TestClient(app)
MU = f"/meet/{m['token']}"
pg = cust.get(MU)
assert pg.status_code == 200 and "noindex" in pg.headers["x-robots-tag"] and "Agent Ann" in pg.text and "ตัวแทนอิสระ" in pg.text and "clinic-a" not in pg.text
assert AM.get(m["id"])["status"] == "offered"                                                          # เปิดดูอย่างเดียวไม่เปลี่ยนอะไร (บอตพรีวิวลิงก์)
assert TestClient(app).get("/meet/" + "x" * 22).status_code == 404
ct = csrf_of(pg.text)
assert cust.post(MU, data={"slot": sug[0], "name": "คุณเอ", "consent": "1"}).status_code == 403
r = cust.post(MU, data={"csrf_token": ct, "slot": sug[0], "name": "คุณเอ"})
assert r.status_code == 422 and "ต้องยินยอม" in r.text and 'value="คุณเอ"' in r.text and re.search(re.escape(sug[0]) + r'" required checked', r.text)
r = cust.post(MU, data={"csrf_token": ct, "slot": "2030-01-01T03:00:00+07:00", "name": "คุณเอ", "consent": "1"})
assert r.status_code == 422 and "ไม่ว่างแล้ว" in r.text and AM.active(la)["status"] == "offered"
NOTES.clear(); CUST.clear()
r = cust.post(MU, data={"csrf_token": ct, "slot": sug[0], "name": "คุณเอ", "consent": "1"})
m = AM.active(la)
assert m["status"] == "confirmed" and m["slot_start"] == sug[0] and m["consent_at"] and m["consent_text"] == AM.CONSENT and m["contact_name"] == "คุณเอ"
assert "นัดคุยกับ Agent Ann" in r.text and "ตัวแทนจะส่งลิงก์ประชุมให้" in r.text and db.get_lead(la)["name"] == "คุณเอ"
assert AG.deal_stage(db.get_lead(la))[0] == "meeting"
assert len(NOTES) == 1 and "ยืนยันนัดคุย" in NOTES[0][1] and "ยังไม่มีลิงก์ประชุม" in NOTES[0][1] and len(CUST) == 1 and MU in CUST[0][2]
cust.post(MU, data={"csrf_token": ct, "slot": sug[0], "name": "คุณเอ", "consent": "1"})
assert len(NOTES) == 1 and len(CUST) == 1                                                              # กดซ้ำไม่ส่งซ้ำ
# เวลาที่จองแล้วหายไป รวมช่วงที่ทับบางส่วน (10:00 กับ 10:15)
left = AM.slots(A1)
t0 = AM.AP.parse(sug[0])
assert sug[0] not in left and not any(abs((AM.AP.parse(x) - t0).total_seconds()) < 1800 for x in left)
assert "นัดไว้แล้ว" in AM.offer(A1, la, [])
# ลิงก์ประชุมเฉพาะนัด
assert "https://" in AM.set_url(A1, la, "http://x.co/a") and not AM.active(la)["url"]
post(f"/lead/{la}/meet", action="url", url="https://meet.google.com/abc-defg-hij")
assert "https://meet.google.com/abc-defg-hij" in cust.get(MU).text and "เปิดห้องประชุม" in dash_all(U, BASE)
ics = cust.get(MU + "/invite.ics")
assert ics.status_code == 200 and "BEGIN:VEVENT" in ics.text and t0.astimezone(dt.timezone.utc).strftime("DTSTART:%Y%m%dT%H%M%SZ") in ics.text
assert all(len(x.encode()) <= 75 for x in ics.text.split("\r\n"))
print("booking: link ≠ booked · consent required · customer confirms → both notified once · overlap blocked · meeting link · .ics OK")

# ---------- ชนกัน · เลื่อน · ยกเลิก ----------
AM.offer(A1, lc, [])
mc = AM.active(lc)
free = next(x for x in AM.slots(A1) if x[:10] != sug[0][:10])
try:                                                                                                   # ช่องถูกจองระหว่างที่ลูกค้าอีกรายกำลังกด
    AM._confirm(mc["id"], A1, sug[0], {})
    raise SystemExit("double booking allowed")
except AM.Taken:
    assert AM.get(mc["id"])["status"] == "offered" and not AM.get(mc["id"])["slot_start"]
assert "ทับกับนัดอื่น" in AM.book_by_agent(A1, lc, (t0 + dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M")) and AM.get(mc["id"])["status"] == "offered"
assert "เลื่อนเวลา" in cust.get(MU + "?move=1").text
NOTES.clear(); CUST.clear()
r = cust.post(MU, data={"csrf_token": ct, "slot": free})
assert AM.active(la)["slot_start"] == free and "เลื่อนนัด" in NOTES[-1][1] and len(CUST) == 1 and sug[0] in AM.slots(A1)
assert AM.active(la)["contact_name"] == "คุณเอ" and AM.active(la)["id"] == m["id"]
NOTES.clear()
cust.post(MU + "/cancel", data={"csrf_token": ct, "reason": "ติดประชุม"})
assert AM.latest(la)["status"] == "cancelled" and AG.deal_stage(db.get_lead(la))[0] == "contacted" and "ติดประชุม" in NOTES[-1][1]
assert "ยกเลิกนัดแล้ว" in cust.get(MU).text and cust.get(MU + "/invite.ics").status_code == 404
assert cust.post(MU, data={"csrf_token": ct, "slot": free, "name": "คุณเอ", "consent": "1"}).status_code == 422 and AM.active(la) is None
# คุยทางโทรศัพท์: ดีลที่มีเบอร์/อีเมลอยู่แล้วไม่ถามอีเมลซ้ำ เบอร์ใหม่ที่ลูกค้ากรอกไม่หาย
db.update_partner(A1["id"], meet_json=json.dumps({**AM.cfg(A1), "format": "phone"})); A1 = db.get_partner(A1["id"])
lp = lead("phone-d.co.th", "old@phone-d.co.th"); db.update_lead(lp, contact="02-000-0000")
AM.offer(A1, lp, []); mp = AM.active(lp); pu_ = f"/meet/{mp['token']}"
h = cust.get(pu_).text
assert 'name="phone"' in h and 'name="email"' not in h and "อีเมลที่คุณเคยให้ไว้" in h and "old@" not in h and "02-000" not in h
cust.post(pu_, data={"csrf_token": ct, "slot": AM.offered(mp)[0], "name": "คุณดี", "phone": "081-111-2222", "consent": "1"})
assert AM.active(lp)["status"] == "confirmed" and any("081-111-2222" in (e["note"] or "") for e in db.list_lead_events(lp))
assert f'value="{AM.offered(mp)[0]}"' not in cust.get(pu_ + "?move=1").text                                  # เลื่อน = ไม่เสนอเวลาเดิมซ้ำ
AM.cancel(AM.active(lp), "agent", "", False); db.update_lead(lp, partner_id=None)
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_meetings WHERE lead_id=?"), (lp,))
db.update_partner(A1["id"], meet_json=json.dumps({**AM.cfg(A1), "format": "video"})); A1 = db.get_partner(A1["id"])
# ตัวแทนบันทึกนัดที่ตกลงกันในแชต
assert "ในอนาคต" in AM.book_by_agent(A1, la, "2020-01-01T10:00") and "ใส่วันและเวลา" in AM.book_by_agent(A1, la, "x")
w = (AM.AP.now() + dt.timedelta(days=3)).replace(hour=18, minute=30)
CUST.clear()
r = post(f"/lead/{la}/meet", action="set", when=w.strftime("%Y-%m-%dT%H:%M"))
assert "บันทึกนัด" in r.text and AM.active(la)["booked_by"] == "agent" and AM.active(la)["token"] != m["token"] and len(CUST) == 1
assert "คัดลอกลิงก์นัดส่งเอง" in AM.book_by_agent(A1, lb, (w + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))           # ไม่มีอีเมล
# ลูกค้าขอไม่รับ / ดีลเปลี่ยนมือ / ปิดดีล
db.update_lead(lb, unsub_at=db.now())
mb = AM.active(lb)
assert "ลิงก์นัดนี้ปิดแล้ว" in TestClient(app).get(f"/meet/{mb['token']}").text and "ขอไม่รับ" in AM.offer(A1, lb, [])
db.update_lead(lb, unsub_at=None)
CUST.clear()
AG.transfer_lead(lb, B1["id"], "ตัวแทนเดิมลาออก", "owner")
assert AM.latest(lb)["status"] == "cancelled" and "ลิงก์นัดนี้ปิดแล้ว" not in TestClient(app).get(f"/meet/{mb['token']}").text
AG.transfer_lead(lb, A1["id"], "โอนกลับให้คนเดิม", "owner")
AM.book_by_agent(A1, lc, (w + dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"))
CUST.clear()
assert "ยกเลิกนัด" in AG.set_deal(A1, lc, "lost", reason="price") and AM.latest(lc)["status"] == "cancelled" and CUST
print("conflicts rolled back · reschedule/cancel by customer · agent records agreed time · opt-out/transfer/lost close the meeting OK")

# ---------- เตือน ----------
m = AM.active(la)
s = AM.AP.parse(m["slot_start"])
run = lambda **d: AM.run_reminders(s - dt.timedelta(**d))
NOTES.clear(); CUST.clear()
assert run(hours=30) == {"h24": 0, "h1": 0, "after": 0}
assert run(hours=23)["h24"] == 1 and run(hours=22)["h24"] == 0 and "พรุ่งนี้" in NOTES[-1][1] and len(CUST) == 1
assert run(minutes=50)["h1"] == 1 and run(minutes=40)["h1"] == 0 and "อีก 1 ชั่วโมง" in CUST[-1][2] and len(CUST) == 2
assert AM.run_reminders(s + dt.timedelta(minutes=10)) == {"h24": 0, "h1": 0, "after": 0}
assert AM.run_reminders(s + dt.timedelta(minutes=31))["after"] == 1 and AM.run_reminders(s + dt.timedelta(minutes=40))["after"] == 0 and len(CUST) == 2
# จองใกล้กว่า 24 ชม. = ไม่ส่งเตือนย้อนหลัง (แต่ 1 ชม. ยังเตือน)
AM._upd(m["id"], reminded_24h=None, reminded_1h=None, nudged_at=None, confirmed_at=AM.AP._iso(s - dt.timedelta(hours=10)))
assert run(hours=9)["h24"] == 0 and run(minutes=50)["h1"] == 1
F.set_enabled("agent_closing", False)
AM._upd(m["id"], reminded_1h=None)
assert run(minutes=50)["h1"] == 0 and TestClient(app).get(f"/meet/{m['token']}").status_code == 404 and U.get(BASE + f"/lead/{la}/prep").status_code == 404
F.set_enabled("agent_closing", True)
print("reminders 24h/1h once to both sides · late booking skips 24h · after-meeting nudge · flag off = silent OK")

# ---------- ใบเตรียมคุย ----------
pu = f"/lead/{la}/prep"
assert "ยังไม่มีผลตรวจ" in U.get(BASE + pu).text and UB.get(f"/agent/{B1['token']}{pu}").status_code == 404
db.update_lead(la, audit_at=db.now(), token="tok-clinic-a", audit_json=json.dumps({"checks": [
    {"key": "llms", "label": "ไฟล์ llms.txt", "status": "fail"}, {"key": "schema", "label": "ข้อมูลโครงสร้าง", "status": "fail"},
    {"key": "sitemap", "label": "แผนผังเว็บ", "status": "fail"}, {"key": "title", "label": "ชื่อหน้า", "status": "pass"}]}, ensure_ascii=False),
    deep_ai_json=json.dumps({"state": "done", "engine": "chatgpt", "at": db.now(), "comp_mentions": {"rival-x.co.th": 2, "zero.co.th": 0}, "rows": [
        {"prompt": "คลินิกใกล้ฉันที่ไหนดี", "status": "absent", "cited": False, "named": False}, {"prompt": "clinic a ดีไหม", "status": "named", "cited": False, "named": True},
        {"prompt": "คลินิกเปิดวันอาทิตย์", "status": "absent", "cited": False, "named": False}, {"prompt": "พัง", "error": "timeout"}]}, ensure_ascii=False))
h = U.get(BASE + pu).text
v = PR.build(A1, db.get_lead(la))
assert v["asked"] == 3 and len(v["miss"]) == 2 and v["ind"] == "clinic" and v["ind_guessed"] and v["ask"] == "คลินิกใกล้ฉันที่ไหนดี" and v["rivals"] == [("rival-x.co.th", 2)]
assert "ไฟล์ llms.txt" in h and "คลินิกเปิดวันอาทิตย์" in h and "เอ่ยถึงธุรกิจนี้ 1 ข้อ" in h and "ห้ามเอ่ยชื่อ" in h and "ข้อกำหนดเรื่องโฆษณา" in h
keys = [x["key"] for x in v["points"]]
assert "ไม่เกิน 2" in post(pu, ind="clinic", picks=keys[:3]).text and not PR.saved(db.get_lead(la))
assert "บันทึกใบเตรียมคุยแล้ว" in post(pu, ind="food", picks=[keys[0], "ai:1", "web:forged"]).text
sv = PR.saved(db.get_lead(la))
assert sv["picks"] == [keys[0], "ai:1"] and sv["ind"] == "food" and len(re.findall(r'name="picks" value="[^"]+" checked', U.get(BASE + pu).text)) == 2
for o in PR.OBJ.values():
    assert not bad_words(" ".join(o[1:]).replace("เราจึงไม่การันตี", "")), o
assert all(k in PR.OBJ for ks in PR.IND_OBJ.values() for k in ks) and set(PR.IND_OBJ) == set(AG.INDUSTRIES)
print("prep sheet: evidence from audit + AI answers · max 2 picks · industry objections · rivals internal only OK")

# ---------- คุยแล้ว / ไม่มา ----------
past = AM.AP._iso(AM.AP.now() - dt.timedelta(hours=1))
AD_FORM = {"goal": "อยากให้คนไข้หาเจอ", "langs": ["th"], "decider": "คุณเอ", "budget": "half", "concerns": "กลัววัดผลไม่ได้"}
AD.save_call(A1, la, AD_FORM, "agent:t")
assert AM.active(la)["status"] == "confirmed"                                                          # ยังไม่ถึงเวลา = ไม่นับว่าคุย
AM._upd(m["id"], slot_start=past)
assert "ถึงเวลานัดแล้ว" in dash_all(U, BASE) and AH.metrics(A1)["waiting"] == 1 and "ยังไม่บันทึกผล" in dash_all(U, BASE)
AD.save_call(A1, la, AD_FORM, "agent:t")
assert AM.latest(la)["status"] == "held" and AG.deal_stage(db.get_lead(la))[0] == "met"
assert "ยังไม่ถึงเวลานัด" in (AM.book_by_agent(A1, lb, (w + dt.timedelta(days=4)).strftime("%Y-%m-%dT%H:%M")), AM.result(A1, lb, True))[1]
AM._upd(AM.active(lb)["id"], slot_start=past)
assert "ลูกค้าไม่มา" in post(f"/lead/{lb}/meet", action="no-show").text and AG.deal_stage(db.get_lead(lb))[0] == "contacted"

# ---------- จ่ายแล้ว → ใบส่งต่อ ----------
hu = f"/lead/{la}/handoff"
assert U.get(BASE + hu).status_code == 404 and AH.save(A1, la, {"promises": "x"})[0] is False
q, msg = AG.make_quote(A1, la, "half", ["th"])
assert q and q["status"] == "sent", msg
db.update_quote(q["id"], status="accepted")
NOTES.clear()
P.confirm_payment(db.get_quote(q["id"]), "owner")
q = db.get_quote(q["id"])
assert q["status"] == "paid" and AH.data(q).get("asked_at") and any("กรอกใบส่งต่อ" in t for _, t, _a in NOTES)
n = len(NOTES); AH.on_paid(q["id"]); assert len(NOTES) == n
assert AH.day7(q) == (dt.date.fromisoformat(q["paid_at"][:10]) + dt.timedelta(days=7)).isoformat()
dash = dash_all(U, BASE)
assert f"/lead/{la}/handoff" in dash and "กรอกใบส่งต่อ" in dash
ADM = f"/admin/leads/{la}"
assert "ตัวแทนยังไม่กรอกใบส่งต่อ" in owner.get(ADM).text
now = dt.datetime.now()
ALERTS.clear(); NOTES.clear()
assert AH.run_reminders(now + dt.timedelta(hours=23)) == 0 and AH.run_reminders(now + dt.timedelta(hours=25)) == 1 and AH.run_reminders(now + dt.timedelta(hours=26)) == 0
assert "ยังไม่ได้กรอกใบส่งต่อ" in NOTES[-1][1] and ALERTS
h = U.get(BASE + hu).text
assert "กลัววัดผลไม่ได้" in h and 'value="คุณเอ"' in h and UB.get(f"/agent/{B1['token']}{hu}").status_code == 404                # เติมจากที่รู้แล้ว
r = post(hu, promises="", contact_name="คุณเอ", contact_value="@khun-a", channel="line", notes="โน้ตยาวที่พิมพ์ไว้")
assert r.status_code == 422 and "โน้ตยาวที่พิมพ์ไว้</textarea>" in r.text and not AH.data(db.get_quote(q["id"])).get("at")
ALERTS.clear()
r = post(hu, promises="บอกลูกค้าว่าจะติดอันดับ 1 ใน 3 เดือน", contact_name="คุณเอ", contact_value="@khun-a", channel="line", best_time="หลังบ่ายสอง", kickoff="1")
assert "ส่งใบส่งต่อให้ทีมแล้ว" in r.text and len(ALERTS) == 1 and "สัญญาผลลัพธ์" in ALERTS[0]                                  # ไม่บล็อก แต่ทีมต้องรู้
a = owner.get(ADM).text
assert "ใบส่งต่อจากตัวแทน" in a and "ติดอันดับ 1 ใน 3 เดือน" in a and "คุยกับลูกค้าให้ตรงกันก่อนเริ่มงาน" in a and "@khun-a" in a and "รับงาน" in a
assert owner.post(ADM + "/handoff", data={"action": "receive"}).status_code == 403 and U.post(ADM + "/handoff", data={"csrf_token": tok, "action": "receive"}, follow_redirects=False).headers["location"] == "/login"
NOTES.clear()
at = csrf_of(a)
owner.post(ADM + "/handoff", data={"csrf_token": at, "action": "receive"})
assert AH.view(AH.quote_of(la))["step"] == "received" and "รับงาน" in NOTES[-1][1] and "คอลเริ่มงาน" in NOTES[-1][1]
assert "ทีมรับงานแล้ว" in post(hu, promises="เปลี่ยน", contact_name="ข", contact_value="ค").text and "ติดอันดับ" in AH.data(db.get_quote(q["id"]))["promises"]
assert "disabled" in U.get(BASE + hu).text
owner.post(ADM + "/handoff", data={"csrf_token": at, "action": "first-work"})
k = len(NOTES)
assert "ส่งงานชิ้นแรก" in NOTES[-1][1] and AH.first_work(la, "x") == "บันทึกไปแล้ว" and len(NOTES) == k
assert "ส่งงานชิ้นแรกให้ลูกค้าแล้ว" in dash_all(U, BASE)
print("handoff: opens on payment · 24h reminder · promises flagged to the team, not hidden · received/first work notify agent once OK")

# ---------- ตัวชี้วัด ----------
k = AH.metrics(A1)
assert k["meet"] == {"n": 1, "of": 2, "pct": 50} and k["quote24"] == {"n": 1, "of": 1, "pct": 100} and k["won"] == {"n": 1, "of": 1, "pct": 100}, k
assert k["days"] == 0.0 and k["n_days"] == 1 and k["lost"] == [{"label": "แพง", "n": 1}] and k["waiting"] == 0
assert AH.metrics(B1)["meet"]["pct"] is None
# คุยแล้วยังไม่ส่งข้อเสนอ: ยังไม่ครบ 24 ชม. = ยังไม่นับ · ครบแล้ว = นับว่าไม่ทัน
AD.save_call(A1, lb, AD_FORM, "agent:t")
assert AH.metrics(A1)["quote24"]["of"] == 1 and AH.metrics(A1, dt.datetime.now() + dt.timedelta(hours=25))["quote24"] == {"n": 1, "of": 2, "pct": 50}
dash = dash_all(U, BASE)
assert "50%" in dash and "1 จาก 2" in dash and "แพง (1)" in dash
t = dash_all(login_as(L1), L1['token'])
assert "ได้คุยตามนัด" in t and "50%" in t and "clinic-a" not in t and not re.search("คุณเอ(?!ง)", t)                                          # หัวหน้าทีมเห็นตัวเลข ไม่เห็นลูกค้า
print("metrics: rates with counts · undecided calls not counted · team lead sees numbers only OK")
print("agent_meet_smoke OK")
