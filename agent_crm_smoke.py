"""เมนู CRM ตัวแทน (รอบ 2): 8 หน้า + แถบล่างมือถือ · หน้า "วันนี้" (ขั้นต่อไป + งานวันนี้) · กระดานดีล 7 ขั้น + รอจังหวะ/ไม่ได้ดีล
· หน้าดีลเดียว · เพิ่มลีดที่หาเอง (กันซ้ำ · ต้องยืนยันที่มา PDPA) · ลิงก์เก่า (#ส่วน, /tools, LINE) พาไปหน้าใหม่"""
import os, re, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-crm-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.agent_line as AL
import app.agent_pool as POOL
import app.partners as PT
import app.pipeline as P
from app.main import app
import app.snapshot as SNAP

SNAP.start = lambda *a, **k: "started"                # เพิ่มลีดแล้วตรวจเว็บต่อ ทดสอบแยกใน agent_lead_audit_smoke.py (ไม่ต่อเน็ตที่นี่)
db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
P.alert_admins = lambda *a, **kw: None
P._send_text = lambda *a, **k: "อีเมล"
F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login_as(p):
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    return cl


def agent(nm, em, passed=True):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    if passed:
        AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    return db.get_partner(p["id"])


A1, B1, N1 = agent("Agent Ann", "ann@crm.test"), agent("Agent Bee", "bee@crm.test"), agent("New Nok", "nok@crm.test", passed=False)
U, UB, UN = login_as(A1), login_as(B1), login_as(N1)
base, bb = f"/agent/{A1['token']}", f"/agent/{B1['token']}"

# ---------- เมนู 8 หน้า + แถบล่างมือถือ ----------
h = U.get(base).text
for label, path in (("วันนี้", ""), ("หาลูกค้า", "/find"), ("ลูกค้าของฉัน", "/deals"), ("นัดคุย", "/meet"), ("รายได้", "/money"),
                    ("หน้าขายของฉัน", "/page"), ("อคาเดมี่", "/academy"), ("ตั้งค่า", "/settings")):
    assert f'href="{base}{path}"' in h and label in h, label
    assert U.get(base + path).status_code == 200, path
assert 'class="ag-bottom"' in h and "เพิ่มเติม" in h and 'aria-current="page">วันนี้' in h
assert 'aria-current="page">ลูกค้าของฉัน' in U.get(base + "/deals").text
print("menu: 8 pages + mobile bottom bar OK")

# ---------- ส่วนเดิมย้ายไปหน้าที่ถูก ----------
where = {"/page": ['id="link"', 'id="profile"', 'id="qr"', 'id="assets"'], "/find": ['id="addlead"', 'id="chats"', 'id="draft"'],
         "/money": ['id="commission"', 'id="payout"', 'id="metrics"'], "/meet": ['id="meetings"', 'id="calendar"'],
         "/deals": ['id="mycust"', 'id="board"', 'id="help"', 'id="care"'], "/settings": ['id="notify"', 'id="account"'], "/academy": ['id="roleplay"'], "": ['id="tasks"']}
pages = {k: U.get(base + k).text for k in where}
for k, ids in where.items():
    for i in ids:
        assert i in pages[k], (k, i)
        assert all(i not in pages[o] for o in where if o != k), (k, i)
assert "start();\n})();" not in pages["/academy"]                       # ฝึกขายกับ AI ไม่เรียก AI เองทุกครั้งที่เปิดอคาเดมี่
print("sections moved to their pages · roleplay waits for the agent OK")

# ---------- ลิงก์เก่าพาไปหน้าใหม่ ----------
r = U.get(base + "/tools", follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"{base}/find#draft"
tok = csrf_of(h)
r = U.post(base + "/payout", data={"csrf_token": tok}, follow_redirects=False)
assert r.headers["location"].startswith(f"{base}/money?notice=") and r.headers["location"].endswith("#payout")
assert AG.dash_sub("lead12") == "/lead/12" and AG.dash_sub("calendar") == "/meet" and AG.dash_sub("contract") == ""
assert AL.page(A1, "#lead7").startswith(AG.dash_url(A1) + "/lead/7?") and AL.page(A1, "#chats").startswith(AG.dash_url(A1) + "/find?")
print("old links: #anchors, /tools and LINE buttons go to the new pages OK")

# ---------- มือใหม่: ขั้นต่อไป ----------
hn = UN.get(f"/agent/{N1['token']}").text
assert "ขั้นต่อไปของคุณ" in hn and "ผ่านบทบังคับในอคาเดมี่" in hn
assert re.search(r'<li class="[^"]*now[^"]*"><a href="/agent/[^"]+/academy">ผ่านบทบังคับ', hn)
print("new agent: highlighted next step OK")

# ---------- เพิ่มลีดที่หาเอง ----------
post = lambda cl, b, **d: cl.post(b + "/leads/new", data={"csrf_token": csrf_of(cl.get(b).text), **d}, follow_redirects=False)
r = post(U, base, site="smile-dental.co.th", name="คลินิกทันตกรรมยิ้ม", contact="hi@smile-dental.co.th")
assert db.find_lead_by_domain("smile-dental.co.th") is None and "addlead" in r.headers["location"]          # ไม่ติ๊กยืนยันที่มา
assert U.post(base + "/leads/new", data={"site": "x.co.th", "consent": "1"}, follow_redirects=False).status_code == 403   # ไม่มี CSRF
r = post(U, base, site="not a site", consent="1")
assert "addlead" in r.headers["location"]
r = post(U, base, site="https://www.smile-dental.co.th/contact", name="คลินิกทันตกรรมยิ้ม", contact="Hi@Smile-Dental.co.th", note="รู้จักเจ้าของ", consent="1")
lid = db.find_lead_by_domain("smile-dental.co.th")["id"]
x = db.get_lead(lid)
assert r.headers["location"].startswith(f"{base}/lead/{lid}?notice=") and x["partner_id"] == A1["id"] and x["source"] == "agent"
assert x["email"] == "hi@smile-dental.co.th" and x["industry"] == "clinic" and x["agent_status"] == "new" and not x["pool_at"]
r = post(UB, bb, site="smile-dental.co.th", consent="1")
assert "addlead" in r.headers["location"] and db.get_lead(lid)["partner_id"] == A1["id"]                   # ของคนอื่น เพิ่มซ้ำไม่ได้
assert "อยู่ในดีลของคุณแล้ว" in AG.add_own_lead(A1, "smile-dental.co.th", consent=True)[1]
assert P.ceo_propose(db.get_lead(lid)) is None
print("add own lead: consent · CSRF · valid site · no duplicates · becomes own deal · system never contacts OK")

# ---------- กระดานดีล + หน้าดีล ----------
lm = db.add_lead("https://met-hotel.co.th", "met-hotel.co.th", source="audit"); PT.attribute(lm, A1["code"]); db.update_lead(lm, agent_status="met")
ln_ = db.add_lead("https://wait-cafe.co.th", "wait-cafe.co.th", source="audit"); PT.attribute(ln_, A1["code"])
db.update_lead(ln_, agent_status="nurture", agent_follow_at=(dt.date.today() - dt.timedelta(days=1)).isoformat())
ll = db.add_lead("https://lost-shop.co.th", "lost-shop.co.th", source="audit"); PT.attribute(ll, A1["code"]); db.update_lead(ll, agent_status="lost")
d = U.get(base + "/deals").text
cols = re.findall(r'<section class="ag-col[^"]*" aria-label="([^"]+)"', d)
assert [c.rsplit(" ", 2)[0] for c in cols] == ["ใหม่", "ติดต่อแล้ว", "นัดคุย", "คุยแล้ว", "เสนอราคา", "รอลูกค้าตอบ", "ปิดได้ ✓"]
col_of = lambda dom: re.search(r'<section class="ag-col[^"]*" aria-label="([^"]+)">(?:(?!</section>).)*' + re.escape(dom), d, re.S).group(1).rsplit(" ", 2)[0]
assert col_of("smile-dental.co.th") == "ใหม่" and col_of("met-hotel.co.th") == "คุยแล้ว"
side = d[d.index('class="ag-side"'):]
assert "wait-cafe.co.th" in side and "lost-shop.co.th" in side and "รอจังหวะ (1)" in side and "ไม่ได้ดีล (1)" in side
assert "ระบบเลื่อนให้เอง" in d and f'href="{base}/lead/{lm}"' in d
lp = U.get(f"{base}/lead/{lm}").text
assert "รายละเอียดดีล" in lp and f'id="lead{lm}"' in lp and "smile-dental" not in lp and "← กลับไปกระดานดีล" in lp
r = UB.get(f"{bb}/lead/{lm}", follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"{bb}/deals"                                      # ดีลของคนอื่น → กลับกระดานตัวเอง
print("deal board: 7 stages + side lanes · card opens one-deal page · others' deals blocked OK")

# ---------- งานวันนี้ ----------
t = U.get(base).text
tasks = t[t.index('id="tasks"'):]
assert "ทัก smile-dental.co.th ครั้งแรก" in tasks and "คุยกับ met-hotel.co.th แล้ว ส่งข้อเสนอภายใน 24 ชม." in tasks
assert "ถึงวันกลับมาคุยกับ wait-cafe.co.th" in tasks and "lost-shop" not in tasks
assert tasks.index("met-hotel") < tasks.index("smile-dental")                                              # เรื่องด่วนกว่าขึ้นก่อน
POOL.save_config(True, "3")
pl = db.add_lead("https://pool-clinic.co.th", "pool-clinic.co.th", source="prospect"); db.update_lead(pl, status="new"); POOL.mark(pl, "คลินิก ความงาม")
assert POOL.claim(A1, pl).startswith("รับ ")
t = U.get(base).text
assert "บันทึกว่าติดต่อ pool-clinic.co.th แล้ว ภายใน 7 วัน" in t and "ทัก pool-clinic.co.th ครั้งแรก" not in t
assert "ลีดที่รับจากกองได้อีกวันนี้" in t and "กองลีดจากระบบ" in U.get(base + "/find").text and "กองลีดจากระบบ" not in t
print("today: tasks sorted by urgency · pool deadline · no duplicates OK")
print("agent_crm_smoke OK")

# ---------- รอบ 3: ★ ทีมของฉัน (หัวหน้าทีมเท่านั้น) ----------
assert "ทีมของฉัน" not in U.get(base).text
r = U.get(base + "/team", follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == base                                              # ไม่ใช่หัวหน้า → กลับหน้าวันนี้
AG.set_team_lead(A1["id"], True, "owner")
for m in (B1, N1):
    db.update_partner(m["id"], team_lead_id=A1["id"])
old = (dt.datetime.now() - dt.timedelta(days=10)).isoformat(timespec="seconds")
with db.get_conn() as c:                                                                                   # มือใหม่สมัครมา 10 วัน ไม่เคยทำอะไร
    c.execute(db.q("UPDATE partners SET created_at=? WHERE id=?"), (old, N1["id"]))
    c.execute(db.q("DELETE FROM academy_progress WHERE partner_id=?"), (N1["id"],))
lb_ = db.add_lead("https://bee-secret-client.co.th", "bee-secret-client.co.th", source="audit"); PT.attribute(lb_, B1["code"])
db.update_lead(lb_, email="owner@bee-secret-client.co.th", agent_status="met")
db.add_lead_event(lb_, "agent_note", "โทรแล้ว", f"agent:{B1['id']}")
t = U.get(base).text
assert f'href="{base}/team"' in t and "★ ทีมของฉัน" in t
tm = U.get(base + "/team").text
assert 'aria-current="page">★ ทีมของฉัน' in tm and 'id="team"' in tm and 'id="invite"' in tm and "data:image/png;base64" in tm
assert "Agent Bee" in tm and "New Nok" in tm and "ยังไม่เคยเข้ามาทำอะไร" in tm and "ยังไม่ผ่านบทบังคับ" in tm
assert "bee-secret-client" not in tm and "owner@bee-secret-client" not in tm                               # PDPA: ไม่มีชื่อเว็บ/ติดต่อลูกค้าของลูกทีม
tv = AG.team_view(db.get_partner(A1["id"]))
bee, nok = (next(r for r in tv["rows"] if r["name"] == n) for n in ("Agent Bee", "New Nok"))
assert bee["open"] == 1 and bee["backlog"] == 1 and bee["idle"] == 0 and not bee["why"] and bee["gate"]
assert nok["why"] and tv["totals"]["help"] == 1 and tv["totals"]["members"] == 2
assert 'id="invite"' not in U.get(base + "/page").text and 'id="team"' not in t                             # ลิงก์ชวน + ตารางทีมย้ายมาหน้าทีม
assert AG.dash_sub("approvals") == "/team"
print("team page: leads only · help flags · totals · invite + QR · no customer details OK")
print("agent_crm_smoke round 3 OK")

# ---------- /meet ในโหมดแนะนำลูกค้า: ไม่มีนัดของตัวเอง → กลับหน้าวันนี้ ไม่ใช่หน้าว่าง ----------
assert U.get(base + "/meet", follow_redirects=False).status_code == 200                                      # โหมดปิดการขาย → เปิดได้
assert "ดีลทั้งหมดของคุณ" in U.get(base + "/money").text                                                # หน้ารายได้โหมดปิดการขายเรียก "ดีล"
F.set_enabled("agent_closing", False)
assert not AG.closing_for(db.get_partner(B1["id"]))
r = UB.get(bb + "/meet", follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == bb
assert f'href="{bb}/meet"' not in UB.get(bb).text                                                             # เมนูไม่มีนัดคุย
m = UB.get(bb + "/money").text; assert "ลีดของคุณ" in m and "ดีลทั้งหมดของคุณ" not in m                       # โหมดแนะนำลูกค้ายังเรียก "ลีด"
F.set_enabled("agent_closing", True)
print("meet page: referral-mode agents go back to today OK")

# ---------- หน้าหลังล็อกอินตัวแทน: ไม่มีเมนูการตลาดทั้งด้านบนและท้ายหน้า (เหลือโลโก้ + ข้อความไม่การันตี) ----------
def chrome(html):
    return re.search(r'<nav class="mk-nav.*?</nav>', html, re.S).group(0) + re.search(r'<footer class="mk-foot.*?</footer>', html, re.S).group(0)
for path in ("", "/deals", f"/lesson/{req['id']}"):
    r = U.get(base + path); assert r.status_code == 200, path
    ch = chrome(r.text)
    for href in ('href="/partners"', 'href="/login"', 'href="/audit"', 'href="/how-it-works"'):
        assert href not in ch, (path, href)
    assert "เปลี่ยนภาษา" not in ch and "ไม่การันตีอันดับ" in ch                     # หน้าตัวแทนเป็นไทยอย่างเดียว = ไม่มีตัวเลือกภาษา
pub = chrome(TestClient(app).get("/agent/login").text)
assert pub.count('href="/partners"') == 2 and pub.count('href="/login"') == 2                                 # หน้าสาธารณะ (หน้าเข้าสู่ระบบตัวแทน) ยังครบทั้งบนและล่าง
assert "เปลี่ยนภาษา" not in pub and "เปลี่ยนภาษา" in TestClient(app).get("/partners").text      # ไม่มีตัวเลือกภาษาในหน้าตัวแทน · หน้าอื่นยังมี
print("agent pages: no marketing links in top bar or footer · public pages unchanged OK")

# ---------- กองลีดเปิด แต่ยังไม่ผ่านบทบังคับ: บอกว่าต้องผ่านก่อน · ไม่โชว์โควตาที่รับไม่ได้ · สะกด "อคาเดมี่" ----------
POOL.save_config(True, "5")
bn = f"/agent/{N1['token']}"
tn, fn = UN.get(bn).text, UN.get(bn + "/find").text
assert "ผ่านบทบังคับในอคาเดมี่ก่อน จึงจะรับลีดจากกองได้" in tn and "บทบังคับในอคาเดมี่แล้ว" not in tn
assert "ลีดที่รับจากกองได้อีกวันนี้" not in tn
assert "กองลีดจากระบบ" in fn and "ผ่านบทบังคับในอคาเดมี่ก่อน แล้วจึงรับลีดได้" in fn and "อคาเดมีก่อน" not in fn
assert "ลีดที่รับจากกองได้อีกวันนี้" in U.get(base).text                                                       # ผ่านแล้ว → ยังเห็นโควตา
print("pool before the gate: clear wording · no quota shown OK")
