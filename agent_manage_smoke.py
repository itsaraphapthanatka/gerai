"""ตัวแทนลบลีดที่ตัวเองเพิ่ม (ห้ามลบเมื่อมีใบเสนอราคา/นัด/ลูกค้าติดต่อ/ขอไม่รับ/ของคนอื่น) · แก้ชื่อตัวแทนจากหน้าตั้งค่าและหลังบ้าน"""
import os, re, tempfile
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-manage-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from urllib.parse import unquote
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.agent_meet as AM
import app.main as M
import app.partners as PT
import app.pipeline as P
import app.site_health as SH
import app.snapshot as SNAP
from app.main import app

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
real_start, SNAP.start = SNAP.start, lambda *a, **k: "started"
F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
csrf_of = lambda html: re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(cl.get(f"/agent/login/{tok}").text)}, follow_redirects=False)
    return db.get_partner(p["id"]), cl


A1, U = agent("Agent Ann", "ann@mg.test")
B1, UB = agent("Agent Bee", "bee@mg.test")
base, bb = f"/agent/{A1['token']}", f"/agent/{B1['token']}"
send = lambda cl, b, path, **d: cl.post(b + path, data={"csrf_token": csrf_of(cl.get(b + "/find").text), **d}, follow_redirects=False)


def add(dom):
    lid, msg = AG.add_own_lead(A1, dom, "ร้าน", "0811111111", "โน้ต", True)
    assert lid, msg
    return lid


def rows(t, lid):
    with db.get_conn() as c:
        return c.execute(db.q(f"SELECT COUNT(*) AS n FROM {t} WHERE lead_id=?"), (lid,)).fetchone()["n"]


# ---------- ลบได้ ----------
a, keep = add("wrong.co.th"), add("keep.co.th")
db.add_lead_contact(a, name="คุณเอ", phone="0899999999"); db.add_report_version(a, "fp", "{}")
AM._new(a, A1, offered_json="[]")
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO analytics_events(created_at,name,origin,lead_id,source,props_json) VALUES(?,?,?,?,?,?)"), (db.now(), "audit_started", "t", a, "direct", "{}"))
pg = U.get(f"{base}/lead/{a}").text
assert f'action="{base}/lead/{a}/delete"' in pg and "กู้คืนไม่ได้" in pg and "confirm(" in pg
assert U.post(f"{base}/lead/{a}/delete").status_code == 403 and db.get_lead(a)                         # ไม่มี CSRF
assert "ไม่พบดีลนี้" in unquote(send(UB, bb, f"/lead/{a}/delete").headers["location"]) and db.get_lead(a)     # ของคนอื่น
r = send(U, base, f"/lead/{a}/delete")
assert r.headers["location"].startswith(f"{base}/deals?notice=") and "ลบ wrong.co.th แล้ว" in unquote(r.headers["location"])
assert db.get_lead(a) is None and not any(rows(t, a) for t in ("lead_events", "lead_contacts", "report_versions", "agent_meetings", "analytics_events"))
assert db.get_lead(keep) and rows("lead_events", keep) == 1                                            # ลีดอื่นไม่โดน
d = U.get(base + "/deals").text
assert "wrong.co.th" not in d and "keep.co.th" in d and U.get(base).status_code == 200
assert "ลบลีดที่เพิ่มเอง wrong.co.th" in db.get_partner(A1["id"])["notes"]                                # ทีมเห็นว่าใครลบอะไร
assert "ไม่พบดีลนี้" in unquote(send(U, base, f"/lead/{a}/delete").headers["location"])                    # กดซ้ำ
assert add("wrong.co.th") != a                                                                         # เพิ่มใหม่ได้
print("delete own lead: full clean-up · logged · re-add OK")


# ---------- ลบไม่ได้ ----------
def blocked(lid, word, p=A1, cl=U, b=base):
    assert word in (AG.delete_block(p, db.get_lead(lid)) or "")
    pg = cl.get(f"{b}/lead/{lid}").text
    assert f"/lead/{lid}/delete\"" not in pg and word in pg
    loc = unquote(send(cl, b, f"/lead/{lid}/delete").headers["location"])
    assert word in loc and db.get_lead(lid) and rows("lead_events", lid) >= 1


q1 = add("quote.co.th")
db.add_quote(q1, "Q-1", "tok-quote-1", "growth", 9900, 0, 9900, False, 0, 9900, "2099-12-31")
blocked(q1, "ใบเสนอราคา")
with db.get_conn() as c:
    c.execute(db.q("UPDATE quotes SET status='cancelled' WHERE lead_id=?"), (q1,))
blocked(q1, "ใบเสนอราคา")                                                                                # ยกเลิกแล้วก็ยังเป็นเอกสาร
m1 = add("meet.co.th"); mid = AM._new(m1, A1, offered_json="[]")
with db.get_conn() as c:
    c.execute(db.q("UPDATE agent_meetings SET status='confirmed', slot_start='2099-01-01T10:00' WHERE id=?"), (mid,))
blocked(m1, "นัดคุย")
u1 = add("unsub.co.th"); db.update_lead(u1, unsub_at=db.now()); blocked(u1, "ขอไม่รับ")
c1 = add("consent.co.th"); db.update_lead(c1, consent=1); blocked(c1, "ติดต่อเข้ามา")
s1 = add("team.co.th"); db.update_lead(s1, status="contacted"); blocked(s1, "ทีมเจอ.AI")
p1 = add("plan.co.th"); db.add_plan_request(p1, "idem-1", name="x", contact_channel="phone", contact_value="081", consents_json="{}"); blocked(p1, "ติดต่อเข้ามา")
# ลีดจากหน้าขาย/กอง = ไม่ใช่ลีดที่เพิ่มเอง · ลีดที่คนอื่นเพิ่มแล้วโอนมา
w = db.add_lead("https://web.co.th", "web.co.th", source="audit"); db.update_lead(w, partner_id=A1["id"])
t1 = add("moved.co.th"); db.update_lead(t1, partner_id=B1["id"])
for lid, p, cl, b in ((w, A1, U, base), (t1, B1, UB, bb)):
    assert AG.delete_block(p, db.get_lead(lid)) is None and "ลบลีดนี้" not in cl.get(f"{b}/lead/{lid}").text
    assert "เฉพาะลีดที่คุณเพิ่มเอง" in unquote(send(cl, b, f"/lead/{lid}/delete").headers["location"]) and db.get_lead(lid)
# ถูกโอนไปพอดีระหว่างกด → ไม่ลบอะไรเลย
try:
    db.delete_own_lead(t1, A1["id"]); raise SystemExit("must fail")
except LookupError:
    assert db.get_lead(t1) and rows("lead_events", t1) >= 1
print("delete blocked: quote · meeting · unsubscribed · customer contact · team · not own OK")

# ---------- ลบระหว่างกำลังตรวจเว็บ ----------
g = add("gone.co.th")


def checks(site, progress=None, **k):
    assert AG.delete_lead(A1, g)[0]
    return {"checks": [{"key": "home", "label": "x", "status": "ok"}], "skipped": []}


SH.run_checks, SNAP.RUN_INLINE = checks, True
real_start(g, "https://gone.co.th")
assert db.get_lead(g) is None and rows("lead_events", g) == 0
print("delete during audit: no leftovers OK")

# ---------- โหมดแนะนำลูกค้า: ปุ่มอยู่ในรายการ ----------
F.set_enabled("agent_closing", False)
d = U.get(base + "/deals").text
assert f"/lead/{keep}/delete\"" in d and f"/lead/{q1}/delete\"" not in d and f'id="delete{w}"' not in d
assert "ลบ keep.co.th แล้ว" in unquote(send(U, base, f"/lead/{keep}/delete").headers["location"]) and db.get_lead(keep) is None
F.set_enabled("agent_closing", True)
print("referral mode: delete from the list OK")

# ---------- แก้ชื่อ: ตัวแทนแก้เอง ----------
code, slug, phone = A1["code"], A1["slug"], A1["phone"]
st = U.get(base + "/settings").text
assert f'action="{base}/name"' in st and 'value="Agent Ann"' in st
r = send(U, base, "/name", name="  แอน   ใจดี\n<b> ")
x = db.get_partner(A1["id"])
assert r.headers["location"].startswith(f"{base}/settings?notice=") and x["name"] == x["display_name"] == "แอน ใจดี b" == AG.name_of(x)
assert (x["code"], x["slug"], x["phone"]) == (code, slug, phone)
assert "อย่างน้อย 2" in unquote(send(U, base, "/name", name=" ").headers["location"]) and AG.name_of(db.get_partner(A1["id"])) == "แอน ใจดี b"
assert U.post(base + "/name", data={"name": "x y"}).status_code == 403
assert send(UB, base, "/name", name="ขโมยชื่อ").headers["location"].startswith("/agent/login") and AG.name_of(db.get_partner(A1["id"])) == "แอน ใจดี b"

# ---------- แก้ชื่อ: แอดมิน ----------
db.create_tenant("owner@mg.test", M.hash_pw("owner-pass-1"), "Owner", is_admin=True)
O = TestClient(app)
O.post("/login", data={"email": "owner@mg.test", "password": "owner-pass-1"})
lst = O.get("/admin/sales-agents").text
assert f'href="/admin/sales-agents/{A1["id"]}#rename">แก้ชื่อ' in lst
pg = O.get(f"/admin/sales-agents/{A1['id']}").text
assert 'action="/admin/sales-agents/rename"' in pg
r = O.post("/admin/sales-agents/rename", data={"csrf_token": csrf_of(pg), "pid": A1["id"], "name": "แอน รักงาน"}, follow_redirects=False)
assert r.headers["location"].startswith(f"/admin/sales-agents/{A1['id']}?notice=")
pg = O.get(f"/admin/sales-agents/{A1['id']}").text
assert "<h1>แอน รักงาน</h1>" in pg and "แก้ชื่อ แอน ใจดี b → แอน รักงาน โดย owner@mg.test" in pg
assert "แอน รักงาน" in O.get("/admin/sales-agents").text and 'value="แอน รักงาน"' in U.get(base + "/settings").text
assert U.post("/admin/sales-agents/rename", data={"csrf_token": csrf_of(U.get(base).text), "pid": B1["id"], "name": "แฮก"}, follow_redirects=False).status_code == 404
assert AG.name_of(db.get_partner(B1["id"])) == "Agent Bee"
print("agent_manage_smoke OK")
