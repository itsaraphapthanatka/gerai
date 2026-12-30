"""ทดสอบนัดชุดเดียวใน LINE (แผน LINE OA รอบ 4, flag line_meet, app/meet.py) ผ่าน webhook จริงของแอป
· ปิด flag = ของเดิม · เลือกเรื่อง → เวลา → นัดสำเร็จทันที · คิวทีม/ปฏิทินตัวแทน · แจ้งตัวแทนเจ้าของลีด · กดซ้ำ การ์ดเก่า ของคนอื่น เวลาชนกัน
· เลื่อน ยกเลิก ยืนยันว่ามา ขอให้โทร · เตือน 24/1 ชม. · ทีมยกเลิก ไม่มา สรุปหลังคุย · หน้า /meet ของทีม · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, threading, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-mt-"), "smoke.db")
os.environ.update({"LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_DEEP_AUDIT": "0", "GEO_LINE_OA_ID": "@jortest"})
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.pipeline as P, app.line_oa as LO, app.flags as F, app.appointments as AP, app.agents as AG, app.agent_meet as AM, app.meet as MT
import app.line_scan as LS, app.line_cards as LC, app.partners as PT, app.agent_deals as AD
from app.main import app

db.init_db()
db.set_setting("agent_welcome", "0")
P.RUN_INLINE = True
ALERTS, SENT, NOTES, MAILS = [], [], [], []
P.alert_admins = lambda *a, **k: ALERTS.append(a[0])
P._send_text = lambda lead, subject, body, plain=False: MAILS.append((lead["id"], subject, body)) or "ส่งอีเมลแล้ว"
LO.config = lambda: {"token": "tok", "secret": "sec"}
LO._post = lambda path, payload: SENT.append((path.rsplit("/", 1)[1], payload)) or True
AG._notify_agent = lambda p, text, **k: NOTES.append((p["id"], text, k["card"]() if k.get("card") else None))
N = [0]


def ev(uid, **e):
    N[0] += 1
    SENT.clear()
    return P.handle_line_webhook({"events": [{"source": {"userId": uid}, "replyToken": "rt", "webhookEventId": f"e{N[0]}", **e}]})[0]


tap = lambda uid, data: ev(uid, type="postback", postback={"data": data})
say = lambda uid, t: ev(uid, type="message", message={"type": "text", "text": t})
blob = lambda m: json.dumps(m, ensure_ascii=False)
last = lambda kind="reply": [p for k, p in SENT if k == kind][-1]["messages"][-1]
datas = lambda m: re.findall(r'"data": "([^"]+)"', blob(m))
slots_of = lambda m: [d for d in datas(m) if d.startswith("mt:slot:")]


def lead(dom, uid, **f):
    i = db.add_lead(f"https://{dom}", dom, source="line")
    db.update_lead(i, line_user_id=uid, contact="LINE", token="TK" + dom.replace(".", "")[:12], audit_json=json.dumps({"ok": True, "checks": []}), audit_at=db.now(), **f)
    return i


a = lead("shop-a.co.th", "Ua")
# ---------- ปิด flag / ยังไม่ตั้งเวลา = ของเดิม ----------
assert tap("Ua", f"mt:pick:{a}") == "postback_ignored" and not SENT and not MT.ready_for(db.get_lead(a))
assert "นัดทีมช่วยอ่านรายงาน" not in blob(LS.report_messages(db.get_lead(a)))
F.set_enabled("line_meet", True)
assert not MT.ready_for(db.get_lead(a)) and tap("Ua", f"mt:pick:{a}") == "meet_slots" and "ยังไม่มีเวลาว่าง" in blob(last()) and not slots_of(last())
AP.save_config({**AP.config(), "days": list(range(7)), "times": ["10:00", "14:00"], "lead_hours": 2, "horizon_days": 7, "url": "https://meet.example.com/team"})
assert MT.ready_for(db.get_lead(a)) and f"mt:pick:{a}" in blob(LS.report_messages(db.get_lead(a)))

# ---------- เรื่อง → เวลา → นัดสำเร็จทันที ----------
assert say("Ua", "นัด") == "meet_topic"
q = [i["action"] for i in last()["quickReply"]["items"]]
assert [x["label"] for x in q] == list(MT.TOPICS.values()) and all(len(x["label"]) <= 20 for x in q)
assert tap("Ua", f"mt:topic:{a}.a") == "meet_slots"
ss = slots_of(last())
assert len(ss) == 6 and len({s[-12:-4] for s in ss}) >= 3 and f"mt:none:{a}" in datas(last()) and f"mt:call:{a}" in datas(last())
assert tap("Ub", ss[0]) == "postback_ignored" and not SENT                              # LINE อื่นกดปุ่มของคนนี้ไม่ได้
ALERTS.clear()
assert tap("Ua", ss[0]) == "meet_booked"
r = AP.active_for_lead(a)
assert r["status"] == "confirmed" and r["topic"] == "a" and r["token"] and r["line_user_id"] == "Ua" and db.get_lead(a)["next_kind"] == "meeting" and db.get_lead(a)["status"] == "call"
assert "นัดเรียบร้อยแล้ว" in blob(last()) and "invite.ics" in blob(last()) and "shop-a.co.th" in blob(last()) and not [1 for k, _ in SENT if k == "push"]      # ตอบด้วย reply อย่างเดียว
assert len(ALERTS) == 1 and "นัดคุย" in ALERTS[0] and "ให้ AI แนะนำ" in ALERTS[0]
assert tap("Ua", ss[0]) == "meet_same" and AP.active_for_lead(a)["version"] == r["version"] and len(ALERTS) == 1            # กดซ้ำไม่จองซ้ำ
past = (AP.now() - dt.timedelta(days=1)).strftime("%Y%m%d") + "1000"
assert tap("Ua", f"mt:slot:{a}.a.{past}") == "meet_not_offered" and tap("Ua", f"mt:slot:{a}.a.209901011000") == "meet_not_offered" and tap("Ua", f"mt:slot:{a}.a.209913991000") == "meet_not_offered"
assert AP.active_for_lead(a)["slot_start"] == r["slot_start"]

# ---------- จัดการนัด: การ์ดเก่า · ยืนยันว่ามา · เลื่อน · ยกเลิก ----------
ref = f"{a}.{AP.slot_code(r['slot_start'])}"
assert tap("Ua", f"mt:come:{ref}") == "meet_come" and AP.active_for_lead(a)["attend_at"]
assert say("Ua", "ขอเลื่อนนัดหน่อยครับ") == "meet_slots" and "เลือกเวลาใหม่" in blob(last())                         # เลื่อน = ไม่ถามเรื่องซ้ำ
new = slots_of(last())[1]
assert tap("Ua", new) == "meet_moved" and "เลื่อนนัดแล้ว" in blob(last())
r2 = AP.active_for_lead(a)
assert r2["id"] == r["id"] and r2["topic"] == "a" and r2["attend_at"] is None and r2["token"] == r["token"]
assert tap("Ua", f"mt:cancel:{ref}") == "meet_stale" and AP.active_for_lead(a)["status"] == "confirmed"           # ปุ่มยกเลิกบนการ์ดของเวลาเก่า
ref2 = f"{a}.{AP.slot_code(r2['slot_start'])}"
assert say("Ua", "ยกเลิกนัด") == "meet_manage" and f"mt:cancel:{ref2}" in datas(last()) and AP.active_for_lead(a)       # ถามก่อนยกเลิก
ALERTS.clear()
assert tap("Ua", f"mt:cancel:{ref2}") == "meet_cancelled" and AP.active_for_lead(a) is None and any("ยกเลิกนัด" in x for x in ALERTS) and not [1 for k, _ in SENT if k == "push"]
assert tap("Ua", f"mt:cancel:{ref2}") == "meet_nothing"
print("team queue: topic, slots, instant booking, stale and foreign buttons, move, cancel OK")

# ---------- สองคนแย่งช่องเดียวกัน · ขอให้โทร · ไม่สะดวก · ไม่มีลีด ----------
b, c = lead("shop-b.co.th", "Ub"), lead("shop-c.co.th", "Uc")
t0, res = AP.slots()[0], []


def grab(i, u):
    try:
        MT.book(db.get_lead(i), t0, "g", u); res.append("ok")
    except (AP.SlotTaken, AP.NotOffered):
        res.append("taken")


ts = [threading.Thread(target=grab, args=x) for x in ((b, "Ub"), (c, "Uc"))]
[t.start() for t in ts]; [t.join() for t in ts]
assert sorted(res) == ["ok", "taken"], res
lose, lu = (c, "Uc") if AP.active_for_lead(b) else (b, "Ub")
assert tap(lu, f"mt:slot:{lose}.g.{AP.slot_code(t0)}") == "meet_not_offered" and "ไม่ว่างแล้ว" in blob(last()) and slots_of(last())
ALERTS.clear()
assert tap(lu, f"mt:call:{lose}") == "meet_ask_phone" and say(lu, "081") == "meet_phone_invalid" and say(lu, "081-234-5678") == "meet_call"
assert "081-234-5678" in db.get_lead(lose)["contact"] and any("โทรหา" in x for x in ALERTS)
assert say(lu, "0899999999") != "meet_call"                                              # ไม่ได้รอเบอร์แล้ว
assert tap(lu, f"mt:none:{lose}") == "meet_none" and tap(lu, f"mt:ask:{lose}") == "meet_ask"
assert say("Unew", "นัด") == "meet_no_lead" and "ที่อยู่เว็บ" in blob(last())
db.update_lead(lose, unsub_at=db.now())
assert tap(lu, f"mt:slot:{lose}.g.{AP.slot_code(AP.slots()[1])}") == "meet_unsub" and AP.active_for_lead(lose) is None
win = b if lose == c else c
assert MT.cancel_by_customer(*MT.active(win))
print("race, call me, other time, no lead, unsubscribed OK")

# ---------- เตือนนัดของทีม ----------
d = lead("shop-d.co.th", "Ud", email="d@shop-d.co.th")
far = [x for x in AP.slots(limit=99) if AP.parse(x) > AP.now() + dt.timedelta(days=3)]
MT.book(db.get_lead(d), far[0], "c", "Ud")
m = AP.active_for_lead(d); s = AP.parse(m["slot_start"])
run = lambda **k: (SENT.clear(), MT.run_reminders(s - dt.timedelta(**k)))[1]
assert run(hours=30) == {"h24": 0, "h1": 0, "after": 0} and run(hours=23)["h24"] == 1 and "ยืนยันว่ามา" in blob(last("push")) and MT.PREP["c"] in blob(last("push"))
assert run(hours=22)["h24"] == 0 and run(minutes=50)["h1"] == 1 and "https://meet.example.com/team" in blob(last("push")) and run(minutes=40)["h1"] == 0
n = len(MAILS); db.set_line_friend("Ud", False)
AP_reset = lambda **f: MT._touch("t", m["id"], **f)
AP_reset(reminded_1h=None); assert run(minutes=50)["h1"] == 1 and len(MAILS) == n + 1 and "/meet/" in MAILS[-1][2]          # บล็อก LINE = อีเมล
db.set_line_friend("Ud", True)

# ---------- หน้า /meet ของทีม ----------
web = TestClient(app); url = f"/meet/{m['token']}"
h = web.get(url).text
assert "ทีมเจอ.AI" in h and "shop-d" not in h and "เพิ่มลงปฏิทิน" in h
ics = web.get(url + "/invite.ics"); assert ics.status_code == 200 and "BEGIN:VEVENT" in ics.text and "DTSTART:" + s.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") in ics.text
h = web.get(url + "?move=1").text
tok = re.search(r'name="csrf_token" value="([^"]+)"', h).group(1); opt = re.findall(r'name="slot" value="([^"]+)"', h)
assert opt and web.post(url, data={"slot": opt[-1]}).status_code == 403
assert web.post(url, data={"csrf_token": tok, "slot": "2020-01-01T10:00:00+07:00"}).status_code == 422
SENT.clear(); web.post(url, data={"csrf_token": tok, "slot": opt[-1]})
assert AP.get(m["id"])["slot_start"] == opt[-1] and "เลื่อนนัดแล้ว" in blob(last("push")) and AP.get(m["id"])["reminded_24h"] is None
web.post(url + "/cancel", data={"csrf_token": tok}); assert AP.get(m["id"])["status"] == "cancelled"
h = web.get(url).text
assert "ยกเลิกนัดแล้ว" in h and "ขอบคุณที่แจ้ง" in h and web.get(url + "/invite.ics").status_code == 404 and web.get("/meet/" + "x" * 22).status_code == 404

# ---------- ทีม: ลิงก์ต่อนัด · ยกเลิกพร้อมเหตุผล · ไม่มา · คุยแล้ว + สรุปครั้งเดียว ----------
db.create_tenant("o@mt.test", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "O", is_admin=True)
adm = TestClient(app); assert adm.post("/login", data={"email": "o@mt.test", "password": "pw123456"}).status_code == 200
page = adm.get("/admin/appointments").text
ct = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
do = lambda i, act, **k: adm.post(f"/admin/appointments/{i}/{act}", data={"csrf_token": ct, **k})
assert "เปิดอยู่: ลูกค้าเลือกเวลาแล้วนัดสำเร็จทันที" in page


def fresh(topic="g"):
    MT.book(db.get_lead(d), [x for x in AP.slots(limit=99) if AP.parse(x) > AP.now() + dt.timedelta(days=2)][0], topic, "Ud"); SENT.clear()
    return AP.active_for_lead(d)["id"]


back = lambda i: MT._touch("t", i, slot_start=AP._iso(AP.now() - dt.timedelta(hours=1)))
i = fresh()
assert "https://" in do(i, "url", url="javascript:alert(1)").text and not AP.get(i)["url"]
do(i, "url", url="https://meet.example.com/one"); assert MT.info("t", AP.get(i))["url"].endswith("/one") and "ลิงก์ประชุมเฉพาะนัดนี้" in adm.get(f"/admin/leads/{d}").text
do(i, "cancel", reason="ทีมติดงานด่วน"); assert "ทีมติดงานด่วน" in blob(last("push")) and f"mt:pick:{d}" in datas(last("push"))
i = fresh(); back(i); do(i, "no-show"); assert AP.get(i)["status"] == "no_show" and "ไม่ได้เจอกัน" in blob(last("push"))
i = fresh(); back(i)
i2 = fresh(); assert i2 != i and AP.get(i)["status"] == "needs_review"                     # เลยเวลาแล้วนัดใหม่ = ไม่ทับนัดเดิม
do(i, "no-show"); assert AP.get(i)["status"] == "no_show" and not SENT                    # มีนัดใหม่แล้ว ไม่ชวนเลือกเวลาอีก
back(i2); assert 'name="recap"' in adm.get("/admin/appointments").text
assert "สัญญาผลลัพธ์" in do(i2, "complete", recap="รับประกันติดอันดับ 1").text and not SENT and AP.get(i2)["status"] == "completed"
do(i2, "recap", recap="เพิ่มหน้าคำถามที่พบบ่อย\nส่งแผนวันศุกร์"); assert "ส่งแผนวันศุกร์" in blob(last("push")) and f"mt:ask:{d}" in datas(last("push"))
SENT.clear(); do(i2, "recap", recap="อีกครั้ง"); assert not SENT
print("team reminders, web page, admin actions, recap once OK")

# ---------- ลีดของตัวแทน: ปฏิทินตัวแทน ----------
F.set_enabled("sales_agents", True); F.set_enabled("agent_closing", True)
AG.apply("Agent Ann", "ann@mt.test", "0812345678"); p = db.find_partner(email="ann@mt.test"); PT.activate(p, "o")
g = lead("clinic-g.co.th", "Ug", partner_id=p["id"])
assert MT.calendar(db.get_lead(g))[0] == "t"                                            # ยังไม่ตั้งปฏิทิน = คิวทีม แต่บอกตัวแทน
NOTES.clear(); MT.book(db.get_lead(g), AP.slots()[3], "u", "Ug"); assert [x for x in NOTES if x[0] == p["id"] and "กับทีมเจอ.AI" in x[1]]
MT.cancel_by_customer(*MT.active(g))
assert "แล้ว" in AM.save_cfg(p, {"days": [str(x) for x in range(7)], "times": "11:00, 16:00", "duration_min": "30", "lead_hours": "2", "horizon_days": "7", "format": "phone"})
p = db.get_partner(p["id"]); NOTES.clear(); ALERTS.clear()
assert MT.calendar(db.get_lead(g))[0] == "a" and tap("Ug", f"mt:pick:{g}") == "meet_topic" and tap("Ug", f"mt:topic:{g}.g") == "meet_slots" and "Agent Ann" in blob(last())
assert tap("Ug", slots_of(last())[0]) == "meet_booked" and "พิมพ์เบอร์โทร" in blob(last())
am = AM.active(g)
assert am["status"] == "confirmed" and am["topic"] == "g" and am["consent_text"] == MT.CONSENT and AP.active_for_lead(g) is None and not ALERTS
assert len([x for x in NOTES if x[0] == p["id"]]) == 1 and "ให้เว็บติด Google" in NOTES[0][1] and "ให้เว็บติด Google" in blob(NOTES[0][2])
assert say("Ug", "081 234 5678") == "meet_phone_saved" and "081 234 5678" in db.get_lead(g)["contact"]
assert "clinic-g.co.th" in adm.get("/admin/appointments").text
assert say("Ug", "เลื่อนนัด") == "meet_slots" and tap("Ug", slots_of(last())[-1]) == "meet_moved" and AM.active(g)["id"] == am["id"]
am = AM.active(g); w = AM.AP.parse(am["slot_start"])
SENT.clear(); AM._upd(am["id"], confirmed_at=AP._iso(w - dt.timedelta(days=5)))
assert AM.run_reminders(w - dt.timedelta(hours=20))["h24"] == 1 and "ยืนยันว่ามา" in blob(last("push"))
assert tap("Ug", f"mt:come:{g}.{AP.slot_code(am['slot_start'])}") == "meet_come" and AM.active(g)["attend_at"] and AM.card(p, db.get_lead(g))["attend"]
AM.save_cfg(p, {"days": [], "times": ""}); db.update_partner(p["id"], meet_json=None)
assert MT.calendar(db.get_lead(g)) is None                                              # ปฏิทินปิดระหว่างมีนัด = ไม่จองซ้อนในคิวทีม
AM._upd(am["id"], slot_start=AP._iso(AP.now() - dt.timedelta(hours=1)))
call, _ = AD.save_call(p, g, {"goal": "อยากให้ AI แนะนำคลินิก", "langs": ["th"], "budget": "unsure"}, "t"); assert call
assert MT.recap_state("a", AM.latest(g, p["id"])) == "ready"
SENT.clear(); assert "แล้ว" in MT.send_recap("a", AM.latest(g, p["id"]), "คุยเรื่องหน้าคำถาม", "t") and "คุยเรื่องหน้าคำถาม" in blob(last("push")) and MT.recap_state("a", AM.latest(g, p["id"])) == "sent"
print("agent calendar: routing, one alert, topic, phone, move, reminders, recap OK")

# ---------- แกลเลอรี + ข้อจำกัดของ LINE + ปิดสวิตช์ ----------
for x in LC.gallery():
    ds = datas(x["message"]); assert all(len(z) <= 300 for z in ds) and len(x["message"].get("altText", "")) <= 400
    for lb in re.findall(r'"action": \{"type": "[a-z]+", "label": "([^"]+)"', blob(x["message"])): assert len(lb) <= 40, lb
assert {"meet_booked", "meet_24h", "meet_1h", "meet_cancel", "meet_missed", "meet_recap"} <= {x["key"] for x in LC.gallery()}
adm.post("/admin/appointments/switch", data={"csrf_token": ct, "on": "0"}); assert not MT.flag_on() and tap("Ua", f"mt:pick:{a}") == "postback_ignored"
assert MT.run_reminders() == {"h24": 0, "h1": 0, "after": 0}
print("meet_smoke OK")
