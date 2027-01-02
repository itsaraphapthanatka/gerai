"""ทดสอบแผน LINE OA รอบ 3: ขั้นเส้นทางชุดเดียว · ป้ายผู้ดูแล · หน้าผู้ใช้ทั้งหมด (สิทธิ์ ตัวกรอง CSV ย้ายผู้ดูแล ส่ง LINE) · แดชบอร์ด · โควตา LINE · ผู้ดูแลตอนจ่ายเงิน
รัน: python people_smoke.py  (DB ชั่วคราว ไม่ยิงเน็ต)"""
import os, re, tempfile, datetime as dt, json, html as H
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="jorai-people-"), "t.db")
os.environ.update({"GEO_AUTORUN": "0", "GEO_DEEP_AUDIT": "0", "AI_BASE_URL": "http://127.0.0.1:9", "LITELLM_BASE_URL": ""})
os.environ.pop("DATABASE_URL", None)
import bcrypt
from fastapi.testclient import TestClient
import app.main as M, app.db as db, app.flags as F, app.people as P, app.dashboard as D, app.line_oa as LO, app.agents as A, app.pipeline as PL, app.agent_line as AL, app.crm_customers as CC
db.init_db()
PL.RUN_INLINE = True; PL.alert_admins = lambda *a, **k: None
import app.mailer as mailer
mailer.send = lambda *a, **k: None
sent = []
LO._post = lambda path, payload: (sent.append((path, payload)), True)[1]
now = dt.datetime.now(); iso = lambda d=0: (now + dt.timedelta(days=d)).isoformat(timespec="seconds")
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt(rounds=4)).decode()


def ten(email, name, role=None, admin=True):
    i = db.create_tenant(email, PW, name, is_admin=admin)
    if role: db.set_staff(i, role)
    return i


def login(email):
    c = TestClient(M.app); assert c.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return c


def lead(dom, days=0, audit=True, source="audit", **f):
    i = db.add_lead(f"https://{dom}", dom, source=source)
    with db.get_conn() as c: c.execute(db.q("UPDATE leads SET created_at=? WHERE id=?"), (iso(-days), i))
    own = f.pop("owner", None)
    db.update_lead(i, **({"audit_at": iso(-days), "token": f"tk{i}"} if audit else {}), **f)
    if own:
        with db.get_conn() as c: c.execute(db.q("UPDATE leads SET owner_staff_id=? WHERE id=?"), (own, i))
    return i


def quote(lid, status="sent", net=4900, **f):
    q = PL.create_quote(db.get_lead(lid), "pro", created_by="admin", cycle="month"); db.update_quote(q["id"], status=status, **f); return q["id"]


own_id, s1, s2, fin = ten("own@x.test", "เจ้าของ"), ten("s1@x.test", "พนักงานหนึ่ง", "sales"), ten("s2@x.test", "พนักงานสอง", "sales"), ten("fin@x.test", "บัญชี", "finance")
mk = ten("mk@x.test", "การตลาด", "marketing")
F.set_enabled("sales_agents", True); F.set_enabled("customer360", True)
boss = db.add_partner(name="หัวหน้าเอ", kind="agent", status="active", email="boss@x.test", code="boss1"); db.update_partner(boss, is_team_lead=1)
ag = db.add_partner(name="ตัวแทนบี", kind="agent", status="active", email="ag@x.test", code="agb"); db.update_partner(ag, team_lead_id=boss, line_uid="U" + "a" * 32)
ap = db.add_partner(name="ผู้สมัคร", kind="agent", status="applied", email="ap@x.test", code="apx")
ref = db.add_partner(name="เอเจนซีซี", kind="agency", status="active", email="ref@x.test", code="refc")

# ---------- ขั้นเส้นทาง: ฟังก์ชันเดียว ----------
UID = lambda ch: "U" + ch * 32
L = {"new": lead("new.co.th", 1), "stale": lead("stale.co.th", 5), "cold": lead("cold.co.th", 5, source="prospect"), "talk": lead("talk.co.th", 3, status="contacted", owner=s1, next_action="โทรกลับ", next_at=iso(-1)),
     "meet": lead("meet.co.th", 3, status="call", owner=s2), "quote": lead("quote.co.th", 4, status="quoted", line_user_id=UID("b"), email="buyer@quote.co.th"), "expired": lead("expired.co.th", 9, status="quoted"),
     "lost": lead("lost.co.th", 2, status="lost"), "blocked": lead("blocked.co.th", 2, line_user_id=UID("c")), "unsub": lead("unsub.co.th", 2, line_user_id=UID("d"), unsub_at=iso()),
     "agent": lead("agent.co.th", 4, partner_id=ag), "ref": lead("ref.co.th", 1, partner_id=ref), "old": lead("old.co.th", 60)}
quote(L["quote"], valid_until=iso(5)[:10]); quote(L["expired"], valid_until=iso(-1)[:10])
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO appointments(lead_id,status,slot_start,created_at,updated_at) VALUES(?,?,?,?,?)"), (L["meet"], "confirmed", iso(1), iso(), iso()))
    c.execute(db.q("INSERT INTO appointments(lead_id,status,slot_start,created_at,updated_at) VALUES(?,?,?,?,?)"), (L["new"], "pending_confirmation", (now + dt.timedelta(minutes=70)).isoformat(timespec="minutes"), iso(), iso()))
for u, ok in ((UID("b"), 1), (UID("c"), 0), (UID("d"), 1), (UID("e"), 1), (UID("f"), 0), (UID("a"), 1)): db.set_line_friend(u, bool(ok))
db.upsert_line_identity(UID("e"), "เพื่อนอี", "") if hasattr(db, "upsert_line_identity") else None
t = lambda i: db.get_tenant(i)
R = lambda who=own_id: {r["key"]: r for r in P.rows(t(who))}
rs = R(); k = lambda n: rs[f"l{L[n]}"]
want = {"new": "new", "stale": "new", "cold": "new", "talk": "talk", "meet": "meet", "quote": "quote", "expired": "talk", "lost": "gone", "blocked": "gone", "unsub": "gone", "agent": "new", "ref": "new"}
assert {n: k(n)["stage"] for n in want} == want, {n: k(n)["stage"] for n in want}
assert k("talk")["next"]["late"] and k("talk")["next"]["text"] == "โทรกลับ" and k("quote")["next"]["text"] == "ตามใบเสนอราคา"
assert k("quote")["value"] and k("new")["value"] is None                                              # ไม่เดามูลค่าจากราคาแพ็กเกจ
fr = [r for r in rs.values() if r["role"] == "friend"]
assert sorted(r["stage"] for r in fr) == ["friend", "gone"], fr                                       # เพื่อนที่มีลีดหรือเป็นตัวแทนแล้วไม่ขึ้นซ้ำ
print("stage: 11 ขั้นจากข้อมูลจริง · ใบหมดอายุไม่นับ · เพื่อน LINE ไม่ซ้ำกับลีด/ตัวแทน ✓")

# ---------- ผู้ดูแล ----------
assert P.text(k("agent")["owner"]) == "ตัวแทน · ตัวแทนบี (ทีม หัวหน้าเอ)" and P.text(k("talk")["owner"]) == "เจ้าของระบบ · พนักงานหนึ่ง"
assert P.text(k("new")["owner"]) == "เจ้าของระบบ · ยังไม่มอบหมาย" and k("new")["owner"]["none"] and not k("cold")["owner"]["none"]
assert k("ref")["owner"]["none"] and "พันธมิตร เอเจนซีซี" in k("ref")["owner"]["note"]
db.set_setting("lead_pool_on", "1") if "lead_pool_on" in open("app/agent_pool.py", encoding="utf-8").read() else None
import app.agent_pool as AP
on_ = AP.on; AP.on = lambda: True
pl = lead("pool.co.th", 1, pool_at=iso()); o = R()[f"l{pl}"]["owner"]; assert o["kind"] == "pool" and not o["none"] and P.text(o) == "พูล · รอตัวแทนรับ"
db.update_lead(pl, partner_id=ag, pool_claimed_at=iso(-2), agent_status="new"); o = R()[f"l{pl}"]["owner"]; assert o["kind"] == "agent" and "เหลือ" in o["note"], o
print("owner: ตัวแทน/ทีม · พนักงาน · ยังไม่มอบหมาย · พูล · พันธมิตร ✓")

# ---------- จ่ายเงิน → ลูกค้า 1 แถว + จำผู้ดูแล ----------
paid = lead("paid.co.th", 6, partner_id=ag, email="owner@paid.co.th", line_user_id=UID("9")); q1 = quote(paid); PL.confirm_payment(db.get_quote(q1), "own@x.test")
dup = lead("www.paid.co.th", 1, partner_id=ag)                                                        # ลีดซ้ำโดเมนของลูกค้า = แถวเดียวกัน
tid = db.get_quote(q1)["tenant_id"]; assert db.get_tenant(tid)["owner_partner_id"] == ag
rs = R(); c1 = rs[f"c{tid}"]
assert c1["stage"] == "onboard" and P.text(c1["owner"]) == "ตัวแทน · ตัวแทนบี (ทีม หัวหน้าเอ)" and f"l{paid}" not in rs and f"l{dup}" not in rs and c1["value"]
assert P.owner_history(tid)[0]["to_label"].startswith("ตัวแทน")
mk_row = lambda **o: {**{"active": True, "pay": {"key": "paid"}, "next_in": 200, "days": 90}, **o}
assert [P.stage_of_customer(mk_row(**o)) for o in ({}, {"next_in": 10}, {"pay": {"key": "overdue"}}, {"days": 5, "next_in": 10}, {"active": False}, {"active": False, "pay": {"key": "overdue"}})] == \
       ["customer", "renew", "overdue", "onboard", "gone", "paused"] and P.stage_of_customer(mk_row(), True) == "paused"
staff_paid = lead("mine.co.th", 6, owner=s1, email="o@mine.co.th"); q2 = quote(staff_paid); PL.confirm_payment(db.get_quote(q2), "own@x.test"); t2 = db.get_quote(q2)["tenant_id"]
assert db.get_tenant(t2)["owner_staff_id"] == s1
with db.get_conn() as c: c.execute(db.q("UPDATE tenants SET owner_staff_id=NULL WHERE id=?"), (t2,))
db.set_setting("owner_backfill", ""); assert P.backfill_owners() == 1 and db.get_tenant(t2)["owner_staff_id"] == s1 and P.backfill_owners() == 0
print("paid: ลีดรวมเป็นลูกค้า 1 แถว · จำผู้ดูแลตอนจ่าย · เติมลูกค้าเดิมครั้งเดียว ✓")

# ---------- สิทธิ์ ----------
me = R(s1)
assert f"l{L['talk']}" in me and f"l{L['new']}" in me and f"l{L['meet']}" not in me and f"l{L['agent']}" not in me                       # ฝ่ายขาย: ของตัวเอง + ว่าง
assert not any(x.startswith("s") for x in me)
f_ = R(fin); assert not any(x[0] in "lf" for x in f_) and f"c{tid}" in f_ and all(not r["can_assign"] and not r["can_send"] for r in f_.values())
assert P.rows(t(own_id))[0]["key"] and not any(UID(ch) in json.dumps(list(rs.values()), default=str) for ch in "abcdef9")              # ไม่มี LINE user id หลุด
own, sc, fc = login("own@x.test"), login("s1@x.test"), login("fin@x.test")
for c, url in ((own, "/admin/people"), (sc, "/admin/people"), (fc, "/admin/people"), (own, "/admin/teams"), (own, "/admin/accounts"), (own, "/admin/payments"), (own, "/admin"), (sc, "/admin"), (fc, "/admin"), (login("mk@x.test"), "/admin")):
    r = c.get(url); assert r.status_code == 200, (url, r.status_code); assert not re.search(r"U[a-f0-9]{32}", r.text), url
assert sc.get("/admin/teams").status_code == 200 and login("mk@x.test").get("/admin/teams").status_code == 403 and sc.get("/admin/payments").status_code == 403
cu = TestClient(M.app); assert cu.get("/admin/people", follow_redirects=False).headers["location"] == "/login" and cu.get("/admin/people.csv", follow_redirects=False).status_code == 303
print("access: ฝ่ายขายเห็นเฉพาะของตัวเอง · บัญชีไม่เห็นลีด · ไม่มี LINE user id ในหน้า ✓")

# ---------- ตัวกรอง แท็บ CSV ----------
def keys(**p): return {r["key"] for r in P.context(t(own_id), p)["rows"]}
assert keys(tab="talk") == {f"l{L[n]}" for n in ("talk", "meet", "expired")} and keys(tab="staff") == {f"s{i}" for i in (own_id, s1, s2, fin, mk)}
assert f"l{L['new']}" in keys(owner="none") and not {f"l{L[n]}" for n in ("cold", "lost", "agent")} & keys(owner="none")
assert keys(owner=f"t{boss}") >= {f"l{L['agent']}", f"c{tid}", f"p{ag}"} and keys(owner=f"a{ag}", tab="customer") == {f"c{tid}"} and keys(owner=f"s{s1}", tab="talk") == {f"l{L['talk']}"}
assert keys(q="quote.co") == {f"l{L['quote']}"} and f"l{L['old']}" not in keys(days="30") and keys(line="blocked") >= {f"l{L['blocked']}"}
assert P.clean({"tab": "x'", "owner": "a1 or 1", "days": "9", "stage": "zz", "reach": "zz"}) == P.clean({})
x = own.get("/admin/people?tab=talk&q=talk"); assert "talk.co.th" in x.text and "meet.co.th" not in x.text and "tab=talk" in x.text
evil = lead("evil.co.th", 0, name='=HYPERLINK("http://e","x")'); db.update_lead(evil, contact="<script>1</script>")
r = own.get("/admin/people.csv?q=evil"); assert "'=HYPERLINK" in r.text and r.text.count("\n") == 2 and "no-store" in r.headers["cache-control"]
assert "<script>1</script>" not in own.get("/admin/people?q=evil").text
print("filters: แท็บ ผู้ดูแล ทีม LINE วันที่ คำค้น · CSV ตามตัวกรอง กันสูตร ✓")

# ---------- ย้ายผู้ดูแล ----------
tok = lambda c: re.search(r'name="csrf_token" value="([^"]+)"', c.get("/admin/people").text).group(1)
def move(c, key, to, exp, reason="", back="/admin/people?tab=lead"):
    r = c.post("/admin/people/assign", data={"csrf_token": tok(c), "key": key, "to": to, "expected": exp, "reason": reason, "back": back}, follow_redirects=False); assert r.status_code == 303, r.status_code
    return r.headers["location"]
assert own.post("/admin/people/assign", data={"key": "l1", "to": "me"}, follow_redirects=False).status_code == 403                       # ไม่มี csrf
kn = f"l{L['new']}"; u = move(own, kn, f"s{s2}", "none"); assert "notice=" in u and "tab=lead" in u and db.get_lead(L["new"])["owner_staff_id"] == s2
assert "error=" in move(own, kn, f"s{s1}", "none") and db.get_lead(L["new"])["owner_staff_id"] == s2                                       # จอเก่า = ไม่ทับ
assert "error=" in move(sc, kn, "me", f"s{s2}") and "error=" in move(sc, f"l{L['stale']}", f"s{s2}", "none") and "notice=" in move(sc, f"l{L['stale']}", "me", "none")
assert "error=" in move(sc, f"l{L['stale']}", f"a{ag}", f"s{s1}")                                                                          # ฝ่ายขายมอบให้ตัวแทนไม่ได้
told = []; AL_deliver = AL.deliver; AL.deliver = lambda p, *a: told.append(p["id"]) or "line"
assert "notice=" in move(own, f"l{L['talk']}", f"a{ag}", f"s{s1}"); l_ = db.get_lead(L["talk"]); assert l_["partner_id"] == ag and l_["owner_staff_id"] is None and told == [ag]
assert "error=" in move(own, f"l{L['talk']}", "none", f"a{ag}") and "notice=" in move(own, f"l{L['talk']}", f"s{s1}", f"a{ag}", "ตัวแทนลาออก"); l_ = db.get_lead(L["talk"]); assert l_["partner_id"] is None and l_["owner_staff_id"] == s1
assert "error=" in move(own, f"l{L['ref']}", f"a{ag}", "none") and db.get_lead(L["ref"])["partner_id"] == ref                             # ลีดพันธมิตร: ค่าแนะนำไม่หาย
assert "error=" in move(own, f"c{tid}", f"s{s1}", f"a{ag}") and "notice=" in move(own, f"c{tid}", f"s{s1}", f"a{ag}", "ย้ายให้ทีมใน")
assert db.get_tenant(tid)["owner_staff_id"] == s1 and db.get_tenant(tid)["owner_partner_id"] is None and P.owner_history(tid)[0]["reason"] == "ย้ายให้ทีมใน" and db.get_lead(paid)["partner_id"] == ag   # ค่าคอมไม่เปลี่ยน
assert "error=" in move(own, f"s{s1}", "me", f"s{s1}") and "error=" in move(own, kn, "zzz", f"s{s2}")
for b in ("https://evil.test/admin/people", "//evil.test", "/admin/settings"): assert move(own, "l999", "me", "none", back=b).startswith("/admin/people?error=")
AL.deliver = AL_deliver
print("transfer: ชนกันไม่ทับ · ต้องมีเหตุผล · ฝ่ายขายรับได้แค่ตัวเอง · ค่าคอมและค่าแนะนำไม่เปลี่ยน ✓")

# ---------- ส่ง LINE ----------
def snd(c, key, tpl="note", note="สวัสดีครับ ทีมงานขอนัดคุย"):
    r = c.post("/admin/people/send", data={"csrf_token": tok(c), "key": key, "tpl": tpl, "note": note, "back": "/admin/people"}, follow_redirects=False); assert r.status_code == 303
    return "notice=" in r.headers["location"]
kq = f"l{L['quote']}"; assert not snd(own, kq)                                                       # ยังไม่เชื่อม OA
db.set_setting("line_channel_token", "tok"); db.set_setting("line_channel_secret", "sec"); LO.config() or LO.save_config("tok", "sec"); assert LO.config()
sent.clear(); assert snd(own, kq) and len(sent) == 1 and sent[0][1]["to"] == UID("b") and sent[0][1]["messages"][0]["type"] == "flex"
assert any(e["kind"] == "line" and "ข้อความจากทีมงาน" in e["note"] for e in db.list_lead_events(L["quote"], 10))
sent.clear(); assert not snd(own, kq, note="สั้น") and not snd(own, kq, note="ก" * 301) and not snd(own, kq, "report") and not snd(own, kq, "zzz")
assert not snd(own, f"l{L['blocked']}") and not snd(own, f"l{L['unsub']}") and not snd(own, f"l{L['new']}") and not snd(fc, f"c{tid}") and not sent
fk = next(r["key"] for r in P.rows(t(own_id)) if r["role"] == "friend" and r["stage"] == "friend"); assert snd(own, fk, "audit") and sent[-1][1]["to"] == UID("e")
assert snd(own, f"p{ag}") and sent[-1][1]["to"] == UID("a") and snd(own, f"c{tid}") and sent[-1][1]["to"] == UID("9")
print("send: ส่งถึงคนเดียวที่เลือก · บล็อก/ขอไม่รับ/ไม่มี LINE = ไม่ส่ง ✓")

# ---------- แดชบอร์ด: ตัวเลข = รายชื่อที่กดไป ----------
db.set_setting("line_quota", ""); LO.QUOTA_INLINE = True; calls = []
class Rp:
    status_code = 200
    def __init__(s, d): s.d = d
    def json(s): return s.d
g0 = LO.httpx.get; LO.httpx.get = lambda url, **k: (calls.append(url), Rp({"totalUsage": 4100} if "consumption" in url else {"type": "limited", "value": 5000}))[1]
b = D.build(t(own_id)); td = {x["key"]: x for x in b["todo"]}
assert b["line"]["quota"]["pct"] == 82 and len(calls) == 2; D.build(t(own_id)); assert len(calls) == 2                                      # จำไว้ ไม่ถามทุกครั้ง
db.set_setting("line_quota", ""); LO.httpx.get = lambda *a, **k: (calls.append(1), 1 / 0)[1]; assert LO.quota() is None and LO.quota() is None and len(calls) == 3; LO.httpx.get = g0
assert td["soon"]["n"] == 1 and "appts" not in td and td["agents"]["n"] == 1
def shown(url):
    p = dict(x.split("=") for x in url.split("?")[1].split("&")); return P.context(t(own_id), p)["n"]
assert td["owner"]["n"] == shown(td["owner"]["href"]) > 0
for r in b["funnel"]["rows"]:
    assert r["n"] == shown(f"/admin/people?reach={r['key']}") and r["system"] == shown(f"/admin/people?reach={r['key']}&side=system") and r["agent"] == shown(f"/admin/people?reach={r['key']}&side=agent"), r
    assert r["system"] + r["agent"] == r["n"], r
ns = [r["n"] for r in b["funnel"]["rows"]]; assert ns == sorted(ns, reverse=True) and ns[-1] == 2, ns                                        # paid + mine
assert all(v == shown(f"/admin/people?stage={kk}") for kk, _, v in b["customers"]["by"]) and b["sales"]["top"][0]["name"] == "ตัวแทนบี"
kp = CC.kpis(CC.rows()); assert b["money"]["mrr"] == kp["mrr"] > 0 and b["money"]["diff"] is None and b["money"]["target"]["auto"]
prev = (now.date().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m"); db.set_setting(D.MRR_KEY, json.dumps({prev: 10000}))
b = D.build(t(own_id)); assert b["money"]["target"]["value"] == 11000 and b["money"]["diff"] == round(kp["mrr"] - 10000)
ct = lambda c: re.search(r'name="csrf_token" value="([^"]+)"', c.get("/admin").text).group(1)
assert "notice=" in own.post("/admin/dashboard/target", data={"csrf_token": ct(own), "target": "50,000"}, follow_redirects=False).headers["location"] and D.target(1, now.date()) == {"value": 50000, "auto": False}
assert "error=" in own.post("/admin/dashboard/target", data={"csrf_token": ct(own), "target": "-5"}, follow_redirects=False).headers["location"]
assert sc.post("/admin/dashboard/target", data={"target": "1"}, follow_redirects=False).status_code == 403
s_ = D.build(t(s1)); assert s_["money"] is None and s_["system"] is None and s_["funnel"] and "ค้างชำระ" not in " ".join(x["label"] for x in s_["todo"])
h_ = sc.get("/admin").text; assert "<h2>เงิน</h2>" not in h_ and "<h2>ระบบ AI</h2>" not in h_ and "แก้เป้า</summary>" not in h_ and "<h2>เงิน</h2>" in own.get("/admin").text
print("dashboard: ตัวเลขทุกตัวเท่ากับรายชื่อที่กดไป · เป้า +10% หรือตั้งเอง · โควตาจำไว้ · ตามสิทธิ์ ✓")

# ---------- สลิป เมนู ----------
db.create_payment(tid, "pro", 4900, None) if hasattr(db, "create_payment") else None
quote(L["expired"], status="claimed", claimed_at=iso())
n = D.nav_counts(t(own_id)); assert n["slips"] >= 1 and n["agents"] == 1 and D.nav_counts(t(s1))["slips"] == 0
h = own.get("/admin/payments").text; assert "expired.co.th" in h and "ยืนยันยอดเข้า" in h and "ยืนยันยอดเข้า" in fc.get("/admin/payments").text
nav = own.get("/admin/people?tab=renew").text; nav = nav[nav.index("<nav"):nav.index("</nav>")]
assert nav.count('aria-current="page"') == 1 and re.search(r'href="/admin/people\?tab=renew" class="active"', nav) and nav.count('class="nav-g') == 8
nav = own.get("/admin/staff/history").text; nav = nav[nav.index("<nav"):nav.index("</nav>")]; assert nav.count('aria-current="page"') == 1
tm = P.teams(P.rows(t(own_id))); assert tm[0]["name"] == "หัวหน้าเอ" and tm[0]["members"] == 2 and tm[0]["open"] >= 1
AP.on = on_
print("people_smoke OK")
