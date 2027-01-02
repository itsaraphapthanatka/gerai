r"""ทดสอบ db layer บน Postgres จริง — ตั้ง DATABASE_URL ชี้ Postgres ก่อนรัน.

ตัวอย่าง:
  $env:DATABASE_URL="postgresql://postgres:test@127.0.0.1:55432/geotest"
  .\.venv\Scripts\python.exe pg_smoke.py
"""
import json
import os

os.environ.setdefault("SESSION_SECRET", "pg-smoke-only-not-a-real-secret")  # ลิงก์ผูก LINE เก็บแบบเข้ารหัส จึงต้องมีคีย์
import bcrypt
import app.db as db

assert db.IS_PG, "ต้องตั้ง DATABASE_URL ชี้ Postgres ก่อน"
db.init_db()
print("init_db OK (Postgres)")

email = "pgtest@example.com"
t = db.get_tenant_by_email(email)
tid = t["id"] if t else db.create_tenant(email, bcrypt.hashpw(b"pw", bcrypt.gensalt()).decode(), "PG", is_admin=True)
print("tenant id:", tid, "| count_admins:", db.count_admins())

bid = db.create_brand(tid, "PG Brand", "pgbrand.com", "market")
qid = db.add_question(bid, "pg question", "th")
print("brand:", bid, "| question:", qid)

conn = db.get_conn()
cur = conn.execute(
    db.q("INSERT INTO monitoring_runs(brand_id,started_at,status,questions_total,brand_hits,share_of_voice) "
         "VALUES(?,?,?,?,?,?) RETURNING id"),
    (bid, db.now(), "done", 1, 1, 0.5),
)
run_id = cur.fetchone()["id"]
conn.execute(
    db.q("INSERT INTO run_results(run_id,question_id,question,brand_present,top_domains) VALUES(?,?,?,?,?)"),
    (run_id, qid, "pg question", 1, json.dumps(["a.com"])),
)
conn.commit()
conn.close()

runs = db.list_runs(bid)
res = db.get_results(run_id)
allb = [b for b in db.list_all_brands() if b["id"] == bid][0]
print("runs:", len(runs), "| results:", len(res), "| last_run_at:", allb["last_run_at"], "| last_sov:", allb["last_sov"])
assert len(runs) >= 1 and len(res) == 1 and allb["last_run_at"]

cid = db.create_content_item(bid, qid, "th", "T", "MT", "MD", "body", "{}", "template")
db.mark_content_published(cid, 42, "http://x/p")
db.upsert_wp_connection(bid, "https://s.com", "u", "enc", "ok", "connector", "k")
wp = db.get_wp_connection(bid)
assert db.get_content(cid)["status"] == "published" and wp["mode"] == "connector"
print("content:", db.get_content(cid)["status"], "| wp mode:", wp["mode"])
# ---------- หลังบ้านรอบ 3: ผู้ใช้ทั้งหมด + แดชบอร์ด (SQL ชุดเดียวกันต้องใช้ได้บน Postgres) ----------
import datetime as dt
import app.people as P, app.dashboard as D, app.agents as A
now = dt.datetime.now().isoformat(timespec="seconds")
aid = db.create_tenant(f"pg-admin-{bid}@x.test", bcrypt.hashpw(b"x", bcrypt.gensalt(rounds=4)).decode(), "pg admin", is_admin=True)
adm = db.get_tenant(aid)
pa = db.add_partner(name="pg agent", kind="agent", status="active", email=f"pg-agent-{bid}@x.test", code=f"pg{bid}")
lid = db.add_lead(f"https://pg{bid}.example", f"pg{bid}.example", source="audit")
db.update_lead(lid, audit_at=now, line_user_id="U" + "a" * 32)
db.set_line_friend("U" + "a" * 32, True); db.set_line_friend("U" + "b" * 32, True)
by = {r["key"]: r for r in P.rows(adm)}
assert by[f"l{lid}"]["stage"] == "new" and by[f"p{pa}"]["role"] == "agent" and by[f"s{aid}"]["role"] == "staff"
assert P.transfer(adm, f"l{lid}", "me", "none", "", "pg")[0] and db.get_lead(lid)["owner_staff_id"] == aid
buyer = db.create_tenant(f"pg-buyer-{bid}@x.test", "x", "pg buyer")
P.save_owner(buyer, db.get_lead(lid), "pg"); assert db.get_tenant(buyer)["owner_staff_id"] == aid and P.owner_history(buyer)
db.set_setting("owner_backfill", ""); P.backfill_owners()
assert P._uid({"role": "customer", "lead_id": None, "tenant_id": buyer, "key": f"c{buyer}"}) == ""
P.teams(P.rows(adm)); D.nav_counts(adm); b = D.build(adm); assert b["money"] and b["funnel"]["total"] >= 1 and b["system"]
print("people + dashboard on postgres: ok")
# ---------- นัดชุดเดียวใน LINE รอบ 4 (จองทันทีสองปฏิทิน เลื่อน เตือน) ----------
import app.meet as MT, app.appointments as AP, app.agent_meet as AM, app.flags as F, app.line_oa as LO, app.pipeline as PL
LO.config = lambda: {"token": "t", "secret": "s"}; LO._post = lambda *a: True; PL.alert_admins = lambda *a, **k: None; A._notify_agent = lambda *a, **k: None
for _f in ("line_meet", "sales_agents", "agent_closing"):
    F.set_enabled(_f, True)
AP.save_config({**AP.config(), "days": list(range(7)), "times": ["10:00", "14:00"], "horizon_days": 7, "capacity": 5})
ml = db.add_lead(f"https://pgm{bid}.example", f"pgm{bid}.example", source="line"); db.update_lead(ml, line_user_id=f"Um{bid}")
sl = MT.all_slots(db.get_lead(ml))
x, moved = MT.book(db.get_lead(ml), sl[-1], "a", f"Um{bid}"); assert not moved and x["token"] and AP.by_token(x["token"])["topic"] == "a"
x, moved = MT.book(db.get_lead(ml), sl[-2], "", ""); a = AP.active_for_lead(ml); assert moved and a["topic"] == "a" and a["line_user_id"] == f"Um{bid}"
MT.run_reminders(AP.parse(a["slot_start"]) - dt.timedelta(hours=20)); assert AP.get(a["id"])["status"] == "confirmed" and MT.cancel_by_customer("t", a)
AM.save_cfg(db.get_partner(pa), {"days": [str(i) for i in range(7)], "times": "11:00, 16:00", "duration_min": "30", "lead_hours": "2", "horizon_days": "7", "format": "video"})
db.update_lead(ml, partner_id=pa); assert MT.calendar(db.get_lead(ml))[0] == "a"
x, _ = MT.book(db.get_lead(ml), MT.all_slots(db.get_lead(ml))[0], "g", f"Um{bid}"); assert x["kind"] == "a" and x["topic"] == "g" and any(i["lead_id"] == ml for i in MT.agent_list())
print("meetings on postgres: ok")
# ---------- การ์ดใบเสนอราคาถึงเริ่มงาน รอบ 5 (จองกันส่งซ้ำ ทวง ผูก LINE กับบัญชี สลิปไม่ผ่าน) ----------
import app.deal_line as DL, app.line_login as LL
DL.switch(True); du = "U" + f"{bid:032x}"
dl = db.add_lead(f"https://pgd{bid}.example", f"pgd{bid}.example", source="line"); db.update_lead(dl, line_user_id=du)
dq = PL.create_quote(db.get_lead(dl), "pro", setup=False); dq = db.get_quote(dq if isinstance(dq, int) else dq["id"]); PL.send_quote(dq)
old = (dt.datetime.now() - dt.timedelta(days=3)).isoformat(timespec="seconds"); db.set_setting(DL.SINCE, old); db.update_quote(dq["id"], sent_at=old)
ten = dt.datetime.now().replace(hour=10); assert DL.run(ten, True).get("unopened") == 1 and not DL.run(ten, True).get("unopened") and DL._tick(ten) and not DL._tick(ten)
db.note_line_in(du); db.note_line_in(du); assert db.line_last_in(du) and not db.line_blocked(du)
assert PL.accept_quote(db.get_quote(dq["id"]), "คุณพีจี") == ""; PL.claim_payment(db.get_quote(dq["id"]), None)
PL.reject_payment(db.get_quote(dq["id"]), DL.REASONS[0], "pg"); assert db.get_quote(dq["id"])["slip_note"] == DL.REASONS[0] and db.get_quote(dq["id"])["status"] == "accepted"
import app.success as SU; SU.HOOKS["autopilot"] = SU.HOOKS["health"] = lambda b: None
PL.confirm_payment(db.get_quote(dq["id"]), "pg"); dt_id = db.get_quote(dq["id"])["tenant_id"]
assert db.tenant_line_uids(dt_id) == [du] and LL.tenant_for(du)["id"] == dt_id and DL.run(ten, True) is not None
db.unlink_tenant_lines(dt_id); assert LL.tenant_for(du) is None
print("deal cards on postgres: ok")
# ---------- ผูก LINE ของลูกค้ากับแบรนด์ (upsert ลิงก์ จองส่งครั้งเดียว ลบตามแบรนด์) ----------
import app.brand_line as BL9
b9 = db.create_brand(tid, "pg line", f"pgl{bid}.example"); t9a, t9b = BL9.create(b9, "pg"), BL9.create(b9, "pg")
assert not BL9.lookup(t9a) and BL9.resolve("line", t9b) == b9; db.open_brand_line_link(b9)
assert db.link_brand_line(b9, du, "ก", "line") and not db.link_brand_line(b9, du, "ข", "line") and db.brand_lines(b9)[0]["display_name"] == "ข"
assert db.line_users_of_brand(b9) == [du] and len(db.brand_lines_waiting(du)) == 1 and db.claim_brand_line_welcome(b9, du)["via"] == "line" and not db.claim_brand_line_welcome(b9, du)
db.reset_brand_line_welcome(b9, du); assert db.brand_lines_waiting(du) and not db.unlink_brand_line(bid, db.brand_lines(b9)[0]["id"]) and db.unlink_brand_line(b9, db.brand_lines(b9)[0]["id"])
db.link_brand_line(b9, du, "ก", "line"); db.delete_brand(b9); assert not db.brand_lines(b9) and not db.brand_line_link_of(b9)
print("brand line link on postgres: ok")
# ---------- บิล ต่ออายุ พัก หมดสัญญา รอบ 6 (วันที่ใช้ได้ถึง ใบแจ้งหนี้ ไม่ต่ออายุ สลิปใบแจ้งหนี้ไม่ผ่าน) ----------
import app.renew_line as RN, app.accounting as ACC
RN.switch(True); q6 = db.get_quote(dq["id"]); today = dt.date.today()
paid6 = next(today - dt.timedelta(days=n) for n in range(20, 40) if (ACC.add_months(today - dt.timedelta(days=n), 1) - today).days == 5)
db.update_quote(q6["id"], paid_at=dt.datetime.combine(paid6, dt.time(10)).isoformat())
with db.get_conn() as c:
    c.execute(db.q("UPDATE acct_docs SET period_end=? WHERE quote_id=?"), (ACC.period_of(q6, paid6)[1], q6["id"]))
ACC.refresh_dates(); end6 = ACC.add_months(paid6, 1) - dt.timedelta(days=1); assert db.get_tenant(dt_id)["paid_until"] == end6.isoformat()
i6 = ACC.issue_invoice(db.get_quote(q6["id"]), end6 + dt.timedelta(days=1)); ACC.claim(i6, None); ACC.reject_claim(db.get_acct_doc(i6["id"]), DL.REASONS[0], "pg")
assert db.get_acct_doc(i6["id"])["status"] == "open" and db.get_acct_doc(i6["id"])["slip_note"] == DL.REASONS[0] and RN.run(ten, True) is not None
ACC.set_renewal(db.get_quote(q6["id"]), False, "pg"); assert db.get_acct_doc(i6["id"])["status"] == "void" and db.get_quote(q6["id"])["cancel_at"] == end6.isoformat()
assert ACC.end_due(end6) == 0 and ACC.end_due(end6 + dt.timedelta(days=1)) == 1 and db.get_tenant(dt_id)["plan"] == "free"
print("renewal on postgres: ok")
# ---------- ตัวแทนและหัวหน้าทีม รอบ 7 (ลีดใหม่จากไทม์ไลน์ ใบรออนุมัติ สรุปทีม หน้าลูกค้าของฉัน) ----------
import app.team_line as TL, app.agent_home as AH7, app.agents as AG7, app.partners as PT7, app.flags as FL7
FL7.set_enabled("sales_agents", True); TL.switch(True); s7 = f"pg7{bid}"
for n7 in ("tl", "m"):
    AG7.apply(f"{n7} pg", f"{n7}{s7}@pg.example", "0812345678"); PT7.activate(db.find_partner(email=f"{n7}{s7}@pg.example"), "pg")
tl7, m7 = (db.find_partner(email=f"{n}{s7}@pg.example") for n in ("tl", "m"))
AG7.set_team_lead(tl7["id"], True, "pg"); AG7.move_member(m7["id"], tl7["id"], "pg"); tl7, m7 = db.get_partner(tl7["id"]), db.get_partner(m7["id"])
l7 = db.add_lead(f"https://{s7}.example", f"{s7}.example", source="audit"); db.update_lead(l7, audit_json="{}", audit_at=db.now(), score=50); PT7.attribute(l7, m7["code"])
n7 = dt.datetime.now(); assert TL.on() and TL.scan_leads(n7) == 1 and TL.scan_leads(n7) == 0
with db.get_conn() as c:
    c.execute(db.q("UPDATE tenants SET owner_partner_id=?, owner_staff_id=NULL WHERE id=?"), (m7["id"], dt_id))
q7 = PL.create_catalog_quote(db.get_lead(l7), "year", ["th"], None, created_by="pg", agent_id=m7["id"], approval="pending")
assert TL.approvals(n7 + dt.timedelta(days=5)) == 1 and dt_id in AH7.tenant_ids(m7["id"]) and isinstance(AH7.people(m7), list)
assert AH7.team(tl7)["month"][0]["now"] == 1 and TL.weekly(n7 + dt.timedelta(days=1)) == 1 and TL.weekly(n7 + dt.timedelta(days=1)) == 0 and "issue" in AH7.people(m7)[0]
print("agents and team on postgres: ok")

# ---------- เมนูล่าง LINE ตามสถานะ รอบ 8 (คำนวณบทบาท ตั้งเมนู ลองคนเดียว ปิด) ----------
import app.line_menu as LM
LO.config, LO.send_only = (lambda: {"token": "t", "secret": "s"}), (lambda: False)
sent8, seq8 = [], [0]


def http8(method, url, **kw):
    seq8[0] += 1; sent8.append((method, url.split("/v2/bot")[1])); return 200, {"richMenuId": f"rm{seq8[0]}"}


LM._http = http8
u8, a8 = f"Umenu{bid}", f"Uagent{bid}"
db.set_line_friend(u8, True); db.update_partner(m7["id"], line_uid=a8)
r8 = LM.roles(); assert r8[u8] == "guest" and r8[a8] == "agent" and r8.get(du) in LM.ROLES, r8
assert LM.switch(True) == "" and LM._rows()[a8]["menu_key"] == "agent" and u8 not in LM._rows() and LM.view(a8)["on"]
db.update_lead(l7, line_user_id=u8); assert LM.run() == {"lead": 1} and LM.run() == {}
assert LM.try_mine(u8, "team")[0] and LM.view(u8)["trying"] == "team"
LM.run(dt.datetime.now() + dt.timedelta(minutes=31)); assert LM._rows()[u8]["menu_key"] == "lead"
db.link_tenant_line(dt_id, u8, "pg"); assert LM._bill(u8, "rt").startswith("menu_bill") and LM._care(u8, "rt") == "menu_care" and LM._stop_yes(u8, "rt") == "menu_stopped"
assert LM.resync() == "" and LM.switch(False) == "" and not any(r["menu_id"] for r in LM._rows().values())
print("line menus on postgres: ok")

# ---------- ตัวแทนลบลีดที่เพิ่มเอง + แก้ชื่อ (ลบถาวร จึงต้องผ่านบน Postgres จริง) ----------
import app.agents as AG9
p9 = db.get_partner(db.add_partner(name="pg del", kind="agent", status="active", email=f"pg-del-{bid}@x.test", code=f"pgx{bid}"))
p9b = db.get_partner(db.add_partner(name="pg other", kind="agent", status="active", email=f"pg-oth-{bid}@x.test", code=f"pgy{bid}"))
new9 = lambda n: AG9.add_own_lead(p9, f"pgdel{n}-{bid}.co.th", "ร้าน", "0811111111", "", True)[0]
has9 = lambda lid: len(db.list_lead_events(lid))
x9, k9, q9 = new9("a"), new9("b"), new9("c")
db.add_lead_contact(x9, name="A"); db.add_report_version(x9, "fp", "{}")
assert AG9.delete_lead(p9b, x9)[0] is False and db.get_lead(x9)
try:
    db.delete_own_lead(x9, p9b["id"]); raise SystemExit("must fail")
except LookupError:
    assert db.get_lead(x9) and has9(x9) and db.list_lead_contacts(x9)          # ผิดเจ้าของ = ย้อนกลับทั้งหมด
assert AG9.delete_lead(p9, x9) == (True, f"ลบ pgdela-{bid}.co.th แล้ว")
assert db.get_lead(x9) is None and not has9(x9) and not db.list_lead_contacts(x9) and not db.list_report_versions(x9) and db.get_lead(k9) and has9(k9)
db.add_quote(q9, f"PGQ-{bid}", f"pgq-{bid}-token", "growth", 9900, 0, 9900, False, 0, 9900, "2099-12-31")
assert AG9.delete_lead(p9, q9)[0] is False and db.get_lead(q9) and not db.delete_own_lead(q9, p9["id"])
assert AG9.rename(p9, "ชื่อใหม่", "pg")[0] and db.get_partner(p9["id"])["name"] == "ชื่อใหม่"
print("delete own lead + rename on postgres: ok")
print("ALL POSTGRES DB TESTS OK")
