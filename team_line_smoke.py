"""ทดสอบแจ้งเตือนตัวแทนและหัวหน้าทีม + หน้าตัวแทนแบบใหม่ (แผน LINE OA รอบ 7, flag line_agent, app/team_line.py + app/agent_home.py)
· ปิด flag = เหมือนเดิม · ลีดใหม่/รับรายงาน/ขอให้โทร (รวมเป็นการ์ดเดียว ไม่ซ้ำ) · โอนเข้าออก · ค่าคอม 3 ขั้น · รูป พักบัญชี สัญญา · การ์ดเช้าแบบแนะนำลูกค้า
· หัวหน้าทีม: เข้าทีม ใบรออนุมัติ 4 ชม. ทำการ สรุปจันทร์ ส่งการ์ดหาลูกทีม — ไม่มีชื่อลูกค้า · DB ชั่วคราว ไม่ยิงเครือข่าย"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-tl-"), "smoke.db")
os.environ.update({"LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_DEEP_AUDIT": "0", "GEO_LINE_OA_ID": "@jortest", "PROMPTPAY_ID": "0812345678"})
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db, app.pipeline as P, app.line_oa as LO, app.flags as F, app.agents as AG, app.team_line as T, app.agent_home as H, app.agent_line as L, app.partners as PT, app.people as PP
import app.accounting as AC, app.success as SU, app.mailer as MM, app.line_cards as LC, app.agent_pool as POOL, app.deal_line as D, app.line_login as LL
from app.main import app, hash_pw

db.init_db()
db.set_setting("agent_welcome", "0")
P.RUN_INLINE = SU.RUN_INLINE = True
SU.HOOKS["autopilot"] = SU.HOOKS["health"] = lambda bid: None
ALERTS, SENT, NOTES, MAILS = [], [], [], []
P.alert_admins = lambda *a, **k: ALERTS.append(a[0])
LO.config = lambda: {"token": "tok", "secret": "sec"}
LO._post = lambda path, payload: SENT.append((path.rsplit("/", 1)[1], payload)) or True
MM.config = lambda *a, **k: {"host": "x"}
MM.is_deliverable = lambda e: bool(e)
MM.send = lambda to, subj, html, text=None, **k: MAILS.append((to, subj, text or html))
MM.send_plain = lambda to, subj, text, **k: MAILS.append((to, subj, text))
AC.pdf_bytes = lambda doc: None
real_notify = AG._notify_agent
blob = lambda m: json.dumps(m, ensure_ascii=False)


def notify(p, text, **k):
    NOTES.append((p["id"], text, blob(k["card"]()) if k.get("card") else ""))      # การ์ดพัง = เทสต์ล้ม (ของจริงถอยไปใช้การ์ดธรรมดา)
    real_notify(p, text, **k)


AG._notify_agent = notify
clear = lambda: [x.clear() for x in (SENT, NOTES, ALERTS, MAILS)]
U = {n: "U" + n * 32 for n in "abcdef"}
N = [0]


def tap(uid, data):
    N[0] += 1
    SENT.clear()
    return P.handle_line_webhook({"events": [{"type": "postback", "postback": {"data": data}, "source": {"userId": uid}, "replyToken": "rt", "webhookEventId": f"e{N[0]}"}]})[0]


def csrf(c, url):
    return re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)


def agent(nm, em, uid=None, tl=None):
    AG.apply(nm, em, "0812345678", team_code=tl["invite_code"] if tl else "")
    p = db.find_partner(email=em); PT.activate(p, "o")
    db.update_partner(p["id"], gate_waived=1, **({"line_uid": uid} if uid else {}))
    return db.get_partner(p["id"])


def login(p):
    cl = TestClient(app, follow_redirects=False)
    tok = AG.issue_login(p["id"], "t").rsplit("/", 1)[1]
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf(cl, f"/agent/login/{tok}")})
    return cl


aid = db.create_tenant("o@tl.test", hash_pw("pw123456"), "เจ้าของ", is_admin=True)
adm = TestClient(app, follow_redirects=False)
adm.post("/login", data={"email": "o@tl.test", "password": "pw123456"})
F.set_enabled("sales_agents", True)                                        # โหมดแนะนำลูกค้าก่อน
lead_ = agent("หัวหน้า ตัวอย่าง", "tl@tl.test", U["a"]); AG.set_team_lead(lead_["id"], True, "o"); lead_ = db.get_partner(lead_["id"])
ann = agent("แอน ตัวอย่าง", "ann@tl.test", U["b"])
AUDIT = json.dumps({"ok": True, "checks": []})
now = dt.datetime.now().replace(microsecond=0)


def lead(dom, p=None, audit=True, how="ลิงก์แนะนำ"):
    i = db.add_lead(f"https://{dom}", dom, source="audit")
    db.update_lead(i, token="TK" + dom[:10], email=f"o@{dom}", **({"audit_json": AUDIT, "audit_at": db.now(), "score": 72} if audit else {}))
    if p:
        assert PT.attribute(i, p["code"], how)
    return i


# ---------- ปิด flag ----------
a0 = lead("old.co.th", ann)
assert T.run(now) == {} and not NOTES and L.daily(now)["agents"] == 0 and T.extras(ann, now) == ([], [], [])
AG.review(ann["id"], "bio", True, "o"); AG.transfer_lead(a0, lead_["id"], "ทดสอบปิดอยู่", "o"); AG.transfer_lead(a0, ann["id"], "ทดสอบปิดอยู่", "o")
assert not NOTES and tap(U["b"], f"tl:take:{a0}") == "postback_ignored"

# ---------- สวิตช์ + แกลเลอรี ----------
page = adm.get("/admin/line/cards").text
assert 'id="agent-switch"' in page and "team_week" in page and "ปิดอยู่: ตัวแทน" in page
assert adm.post("/admin/line/cards/switch", data={"on": "1", "what": "agent"}).status_code == 403
db.set_setting(T.SINCE, "")
assert adm.post("/admin/line/cards/switch", data={"on": "1", "what": "agent", "csrf_token": csrf(adm, "/admin/line/cards")}).status_code == 303 and T.on() and not D.on()
since = (now - dt.timedelta(seconds=1)).isoformat(); db.set_setting(T.SINCE, since)
with db.get_conn() as c:
    c.execute("UPDATE lead_events SET created_at='2020-01-01T00:00:00'")   # ของก่อนเปิดไม่ส่งย้อนหลัง


def labels(x):
    if isinstance(x, dict):
        if x.get("type") in ("uri", "postback") and "label" in x:
            yield x["label"]
        for v in x.values():
            yield from labels(v)
    elif isinstance(x, list):
        for v in x:
            yield from labels(v)


for g in T.samples():
    b = blob(g[4])
    assert len(b.encode()) < 30000 and len(g[4]["altText"]) <= 400 and all(len(z) <= 20 for z in labels(g[4])), g[0]
    assert "—" not in b, g[0]
print("off = unchanged · switch · samples: ok")

# ---------- ลีดของตัวแทน ----------
clear(); n1 = lead("new-clinic.co.th", ann)
assert T.run(now, True)["leads"] == 1 and len(NOTES) == 1 and NOTES[0][0] == ann["id"] and "โอกาสขาย 72/100" in NOTES[0][1] and "new-clinic.co.th" in NOTES[0][2]
assert [k for k, _ in SENT] == ["push"] and SENT[0][1]["to"] == U["b"] and not MAILS and T.run(now, True)["leads"] == 0             # ส่ง LINE ครั้งเดียว ไม่มีอีเมลซ้ำ
clear(); n2 = lead("wait-audit.co.th", ann, audit=False); assert T.run(now)["leads"] == 0                                         # รอผลตรวจ
assert T.run(now + dt.timedelta(minutes=11))["leads"] == 1 and "โอกาสขาย" not in NOTES[0][1]                                     # ตรวจไม่จบใน 10 นาที = แจ้งโดยไม่มีคะแนน
clear(); lead("mine.co.th", ann, how=T.OWN); assert T.run(now)["leads"] == 0 and not NOTES                                          # ตัวแทนส่งเข้ามาเอง
clear(); n3 = lead("busy.co.th", ann)
LL.report_messages = lambda *a: [{"type": "text", "text": "x"}]
LL.unlock_report(db.get_lead(n3), {"uid": U["e"], "name": "ลูกค้า", "friend": False})
assert T.run(now)["leads"] == 1 and "รับรายงาน" in NOTES[0][1] and "24 ชม." in NOTES[0][2]                                           # ลีดใหม่+รับรายงาน = การ์ดเดียว
clear(); P.lead_replied(db.get_lead(n3), "อยากคุย", via="LINE"); ALERTS.clear()
assert T.run(now)["leads"] == 1 and "ขอให้ติดต่อกลับ" in NOTES[0][1] and f"tl:take:{n3}" in NOTES[0][2]
db.add_lead_event(n3, "wants_call", "ลูกค้าขอใบเสนอราคาใหม่ Q1 (LINE)", "customer"); clear(); assert T.run(now)["leads"] == 0         # รอบ 5 แจ้งเองแล้ว
assert tap(U["b"], f"tl:take:{n3}") == "agent_take" and SENT[0][0] == "reply" and "รับเรื่องแล้ว" in blob(SENT)
assert any("รับเรื่องที่ลูกค้าขอ" in (e["note"] or "") for e in db.list_lead_events(n3, 20)) and tap(U["a"], f"tl:take:{n3}") == "agent_denied"
clear(); x = lead("gone.co.th", ann); db.update_lead(x, status="unsubscribed"); assert T.run(now)["leads"] == 0 and not NOTES
print("leads: new · report · call · merged · once · take: ok")

# ---------- โอนเข้าออก ----------
clear(); AG.transfer_lead(n1, lead_["id"], "ย้ายเขต", "o")
assert [(p, "ย้ายไป" in t) for p, t, _ in NOTES] == [(ann["id"], True), (lead_["id"], False)]
clear(); AG.transfer_lead(n1, lead_["id"], "กดซ้ำ", "o"); assert not NOTES
owner = db.get_tenant(aid)
r = PP.find(owner, next(r["key"] for r in PP.rows(owner) if r["lead_id"] == n1)); clear()
ok, msg = PP.transfer(owner, r["key"], f"a{ann['id']}", r["owner"]["token"], "โอนคืนให้แอน", "o")
assert ok and [p for p, _, _ in NOTES] == [lead_["id"], ann["id"]] and len(SENT) == 2, (msg, NOTES)                                 # หน้าผู้ใช้ทั้งหมด: คนละใบ ไม่ซ้ำ

# ---------- เข้าทีม ----------
clear(); bee = agent("บี ตัวอย่าง", "bee@tl.test", None, lead_)
assert [p for p, _, _ in NOTES] == [lead_["id"]] and "บี ตัวอย่าง เข้าทีมคุณแล้ว" in NOTES[0][1]
clear(); AG.move_member(ann["id"], lead_["id"], "o"); AG.move_member(ann["id"], None, "o"); AG.move_member(ann["id"], lead_["id"], "o")
assert len(NOTES) == 1; ann = db.get_partner(ann["id"])
print("moves · team join: ok")


# ---------- ค่าคอม 3 ขั้น ----------
def sale(i, ago=0):
    q = P.create_quote(db.get_lead(i), "pro", setup=False); q = db.get_quote(q if isinstance(q, int) else q["id"])
    db.update_quote(q["id"], status="claimed"); P.confirm_payment(db.get_quote(q["id"]), "o")
    if ago:
        at = dt.datetime.combine(now.date() - dt.timedelta(days=ago), dt.time(10))
        with db.get_conn() as c:
            c.execute("UPDATE quotes SET paid_at=? WHERE id=?", (at.isoformat(), q["id"]))
            c.execute("UPDATE acct_docs SET period_start=?, period_end=? WHERE quote_id=?", (*AC.period_of(q, at.date()), q["id"]))
        AC.refresh_dates()
    return db.get_quote(q["id"])


clear(); q1 = sale(n1)
new = [x for x in NOTES if "ได้ค่าคอม" in x[1]]
assert len(new) == 1 and new[0][0] == ann["id"] and "new-clinic.co.th งวดที่ 1" in new[0][1] and "รอพ้นช่วงคืนเงิน" in new[0][2]
clear(); later = now + dt.timedelta(days=60); assert AG.approve_due(later) == 2                                                     # ชั้น 1 ของแอน + ชั้น 2 ของหัวหน้า
assert {p for p, _, _ in NOTES} == {ann["id"], lead_["id"]} and all("กรอกบัญชีรับเงิน" in b for _, _, b in NOTES) and "new-clinic" not in blob([x for x in NOTES if x[0] == lead_["id"]])
clear(); assert AG.approve_due(later) == 0 and not NOTES
AG.mark_paid(ann["id"], "o"); assert len(NOTES) == 1 and "โอนค่าคอมสุทธิ" in NOTES[0][1]
assert "หัก ณ ที่จ่าย" in NOTES[0][2]
print("commission: new · due · paid: ok")

# ---------- บัญชี ----------
clear(); db.update_partner(ann["id"], bio_pending="สวัสดี"); assert AG.review(ann["id"], "bio", False, "o") == "ไม่อนุมัติ แจ้งตัวแทนแล้ว" and "ยังไม่ผ่าน" in NOTES[0][1]
clear(); tok = csrf(adm, "/admin/sales-agents")
for want in ("ถูกพักไว้", "กลับมาใช้งาน"):
    clear(); adm.post("/admin/sales-agents/pause", data={"pid": ann["id"], "csrf_token": tok}); assert len(NOTES) == 1 and want in NOTES[0][1], NOTES
clear(); AG.save_contract("สัญญาฉบับทดสอบ " * 30, False, "o"); assert {p for p, _, _ in NOTES} == {ann["id"], bee["id"], lead_["id"]} and "อ่านและยอมรับ" in NOTES[0][2]
assert [m[0] for m in MAILS] == ["bee@tl.test"]                                                                                      # ไม่ได้ผูก LINE = อีเมล
clear(); AG.save_contract("", True, "o"); assert not NOTES; AG.save_contract("", False, "o")                                          # เปลี่ยนแค่ตัวเลือกบังคับ = ไม่แจ้ง
print("account: ok")

# ---------- การ์ดเช้าของตัวแทนแบบแนะนำลูกค้า ----------
assert not AG.closing_for(ann)
ago = next(n for n in range(20, 40) if (AC.add_months(now.date() - dt.timedelta(days=n), 1) - now.date()).days == 5)
q2 = sale(n2, ago)
with db.get_conn() as c:
    c.execute("UPDATE quotes SET paid_at=? WHERE id=?", ((now - dt.timedelta(days=3)).isoformat(), q1["id"]))
n4 = lead("pool.co.th"); db.update_lead(n4, partner_id=ann["id"], pool_at=db.now(), pool_claimed_at=(now - dt.timedelta(days=6)).isoformat(), agent_status="new")
rows = H.people(ann, now)
by = {r["domain"]: r for r in rows}
assert by["wait-audit.co.th"]["issue"]["kind"] == "renew" and by["wait-audit.co.th"]["stage"] in PP.CUSTOMER_STAGES and by["new-clinic.co.th"]["issue"] is None, by
assert len({r["domain"] for r in rows}) == len(rows) and H.counts(rows)["customer"] == 2 and H.counts(rows)[""] == len(rows)
xs = L.items(ann, now); assert [x["kind"] for x in xs] == ["pool", "cust"], xs
clear(); res = L.daily(now.replace(hour=9)); assert res["agents"] == res["line"] == 1, res
b = blob(SENT); assert "ใกล้คืนกอง" in b and "บันทึกการติดต่อ" in b and "ลูกค้าของคุณ" in b and "ต่ออายุ" in b and SENT[0][1]["to"] == U["b"]
clear(); assert L.daily(now.replace(hour=9))["agents"] == 0 and not SENT                                                            # ไม่มีเรื่องใหม่ = ไม่ส่งซ้ำ
with db.get_conn() as c:
    c.execute("UPDATE tenants SET owner_staff_id=?, owner_partner_id=NULL WHERE id=?", (aid, q2["tenant_id"]))
assert q2["tenant_id"] not in H.tenant_ids(ann["id"])            # ทีมรับไปดูแลเอง = ไม่อยู่ในรายชื่อตัวแทน
with db.get_conn() as c:
    c.execute("UPDATE tenants SET owner_staff_id=NULL, owner_partner_id=? WHERE id=?", (ann["id"], q2["tenant_id"]))
assert q2["tenant_id"] in H.tenant_ids(ann["id"])
print("morning card for referral agents: ok")

# ---------- ใบรออนุมัติ ----------
F.set_enabled("agent_closing", True)
bl = lead("bee-secret.co.th", bee); T.run(now); clear()
q = P.create_catalog_quote(db.get_lead(bl), "year", ["th"], None, created_by="agent:บี", agent_id=bee["id"], approval="pending")
mon = dt.datetime.combine(now.date() - dt.timedelta(days=now.weekday()), dt.time(9))
with db.get_conn() as c:
    c.execute("UPDATE quotes SET created_at=? WHERE id=?", (mon.isoformat(), q["id"]))
assert T.approvals(mon + dt.timedelta(hours=3)) == 0 and T.approvals(mon + dt.timedelta(hours=5)) == 1
assert [p for p, _, _ in NOTES] == [lead_["id"]] and "บี ตัวอย่าง" in NOTES[0][1] and "bee-secret" not in blob(NOTES)
assert T.approvals(mon + dt.timedelta(hours=6)) == 0 and not ALERTS                                                                  # เตือนครั้งเดียว
assert T.approvals(mon + dt.timedelta(days=1, hours=1)) == 1 and len(ALERTS) == 1 and len(NOTES) == 1 and T.approvals(mon + dt.timedelta(days=2)) == 0   # อีก 4 ชม. ทำการ → แอดมิน 1 ครั้ง
assert not T._work_hours(mon.replace(hour=20)) and not T._work_hours(mon + dt.timedelta(days=5))
print("approval reminder: once then admin: ok")

# ---------- สรุปทีมวันจันทร์ ----------
clear(); nm = mon + dt.timedelta(days=7)
assert "weekly" not in T.run(nm + dt.timedelta(days=1), True) and T.run(nm, True)["weekly"] == 1 and T.run(nm, True)["weekly"] == 0
w = [x for x in NOTES if "ทีมของคุณสัปดาห์ก่อน" in x[1]]
assert len(w) == 1 and w[0][0] == lead_["id"] and "ค่าคอมขั้นที่ 2" in w[0][1] and not re.search(r"bee-secret|new-clinic|wait-audit", blob(NOTES))
(c1, c2), (p1, p2) = H.month_window(dt.datetime(2026, 3, 31, 12)); assert c1 == "2026-03-01T00:00:00" and p1 == "2026-02-01T00:00:00" and p2 == "2026-03-01T00:00:00"
print("weekly summary: ok")

# ---------- หน้าตัวแทน ----------
UA, UL, UB = login(ann), login(lead_), login(bee)
base, tb = f"/agent/{ann['token']}", f"/agent/{lead_['token']}"
h = UA.get(base).text
order = [h.index(f'id="{i}"') for i in ("tasks", "funnel", "mycare", "income")]
assert order == sorted(order) and "ทัก gone.co.th" not in h and "wait-audit.co.th" in h and 'href="' + base + '/deals?stage=customer#mycust"' in h
menu = re.search(r'<nav class="ag-tabs ag-menu".*?</nav>', h, re.S).group(0); bottom = re.search(r'<nav class="ag-bottom".*?<details', h, re.S).group(0)
assert re.findall(r'<a [^>]*>([^<]+)</a>', menu)[:4] == ["วันนี้", "ลูกค้าของฉัน", "หาลูกค้า", "นัดคุย"] and "แบรนด์ลูกค้า" not in menu and "ทีมของฉัน" not in menu
assert re.findall(r"</span>([^<]+)</a>", bottom) == ["วันนี้", "ลูกค้าของฉัน", "นัดคุย", "รายได้"], bottom
db.update_lead(n3, agent_status="contacted", agent_follow_at="2026-03-02"); assert "กลับมาคุย จ. 2 มี.ค." in UA.get(f"{base}/deals").text and UA.get(base).status_code == 200
d = UA.get(f"{base}/deals?stage=customer").text; box = d[d.index('id="mycust"'):d.index('id="board"')]
assert "wait-audit.co.th" in box and "new-clinic.co.th" in box and "pool.co.th" not in box and 'aria-current="true"' in box
assert "bee-secret" not in UA.get(f"{base}/deals?all=1").text and UA.get(f"{base}/deals?stage=<script>").status_code == 200
r = UA.get(f"{base}/care"); assert r.status_code == 303 and r.headers["location"] == f"{base}/deals#care"
db.update_partner(bee["id"], gate_waived=0)
with db.get_conn() as c:                                                     # บีสมัครมา 10 วัน ยังไม่เรียน
    c.execute("UPDATE partners SET created_at=? WHERE id=?", ((now - dt.timedelta(days=10)).isoformat(), bee["id"]))
t = UL.get(f"{tb}/team").text
order = [t.index(f'id="{i}"') for i in ("approvals", "needhelp", "team-funnel", "team", "invite")]; assert order == sorted(order), order
assert not re.search(r"bee-secret|new-clinic|wait-audit|busy\.co|pool\.co", t) and "เดือนก่อน" in t and "ค่าคอมขั้นที่ 2" in t
tv = H.team(lead_, now); row = next(r for r in tv["rows"] if r["id"] == ann["id"]); assert row["stages"]["customer"] == 2 and {f["key"]: f["n"] for f in tv["funnel"]}["customer"] == 2
print("agent pages: home · menu · my customers · team: ok")

# ---------- หัวหน้าส่งการ์ด ----------
clear(); url = f"{tb}/team/{ann['id']}/card"; tok = csrf(UL, f"{tb}/team")
assert UL.post(url, data={"kind": "cheer"}).status_code == 403
r = UL.post(url, data={"kind": "cheer", "note": "เก่งมาก", "csrf_token": tok}); assert r.status_code == 303 and r.headers["location"].endswith("#team") and "/team?" in r.headers["location"]
assert len(SENT) == 1 and SENT[0][1]["to"] == U["b"] and "เก่งมาก" in blob(SENT) and "ส่งกำลังใจ" in blob(SENT)
assert "พรุ่งนี้ส่งใหม่ได้" in H.send_member(lead_, ann["id"], "cheer") and "แล้ว" in H.send_member(lead_, bee["id"], "talk") and MAILS[-1][0] == "bee@tl.test" and len(SENT) == 1
assert "ให้กำลังใจแล้ววันนี้" in UL.get(f"{tb}/team").text
other = agent("คนนอก ทีม", "out@tl.test", U["c"]); clear()
assert "ไม่ใช่ลูกทีม" in H.send_member(lead_, other["id"], "cheer") and "ไม่ใช่ลูกทีม" in H.send_member(ann, bee["id"], "cheer") and "ยาวเกิน" in H.send_member(lead_, bee["id"], "cheer", "ก" * 201) and not SENT
assert UB.post(f"/agent/{bee['token']}/team/{ann['id']}/card", data={"kind": "talk", "csrf_token": csrf(UB, f"/agent/{bee['token']}")}).status_code == 303 and not SENT
print("lead sends card to member: ok")

# ---------- hook พังไม่ทำให้งานหลักล้ม ----------
T.moved_card = lambda *a, **k: 1 / 0
assert AG.transfer_lead(n3, bee["id"], "ทดสอบการ์ดพัง", "o") == "โอนลีดแล้ว"
T.switch(False); clear(); lead("after-off.co.th", ann); assert T.run(now) == {} and not NOTES
print("team_line_smoke OK")
