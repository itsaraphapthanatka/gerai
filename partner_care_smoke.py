"""ทดสอบตัวแทนดูแลแบรนด์ (ระยะ 6) บนแดชบอร์ดตัวแทน /agent/<token>/care
เจ้าของให้สิทธิ์: กดยืนยันตัวแทนที่ปิดการขายให้ หรือใส่รหัสตัวแทน · ถอนได้ · ตัวแทนต้องเข้าสู่ระบบ + CSRF
ทำได้เฉพาะที่อนุญาต · ทุกการกระทำบันทึกให้เจ้าของเห็น · หน้าเจ้าของครบทุกภาษา"""
import os, re, tempfile
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-pcare-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
os.environ["GEO_CS"] = "0"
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
import app.main as M

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
P._send_text = lambda *a, **k: "อีเมล"
F.set_enabled("sales_agents", True)


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em)
    PT.activate(p, "owner")
    return db.get_partner(p["id"])


def agent_login(p):
    cl = TestClient(M.app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    return cl


def tenant(email):
    tid = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(tid, "pro")
    return tid


def brand(tid, name):
    with db.get_conn() as cn:
        return cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at,facts) VALUES(?,?,?,?,?) RETURNING id"),
                          (tid, name, name.lower() + ".co.th", db.now(), "เดิม")).fetchone()["id"]


def paid_quote(tid, agent_id):
    with db.get_conn() as cn:
        lid = cn.execute(db.q("INSERT INTO leads(created_at, site_url, domain, status, partner_id) VALUES(?,?,?,?,?) RETURNING id"),
                         (db.now(), "https://acme.co.th", "acme.co.th", "won", agent_id)).fetchone()["id"]
        cn.execute(db.q("INSERT INTO quotes(created_at, lead_id, number, token, package, price, net, first_total, status, tenant_id) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)"), (db.now(), lid, "Q-1", "qt-acme", "pro", 9900, 9900, 9900, "paid", tid))


def owner(email):
    c = TestClient(M.app)
    c.post("/login", data={"email": email, "password": "pw123456"})
    m = re.search(r'name="csrf_token" value="([^"]+)"', c.get(f"/brands/{bid}/partner").text)   # ฟอร์มเจ้าของต้องมี CSRF
    if m:
        c.headers["x-csrf-token"] = m.group(1)
    return c


ANN, BEE = agent("Agent Ann", "ann@care.test"), agent("Agent Bee", "bee@care.test")
tid = tenant("own@test.com")
bid = brand(tid, "Acme")
other_bid = brand(tenant("x@test.com"), "Other")
paid_quote(tid, ANN["id"])                                      # Ann ปิดการขายลูกค้ารายนี้
post = db.add_offsite_post(bid, "facebook", "q", "ข้อความโพสต์ทดลอง https://acme.co.th", "https://acme.co.th", "template", db.now())
post2 = db.add_offsite_post(bid, "facebook", "q2", "โพสต์สอง", "https://acme.co.th", "template", db.now())
other_post = db.add_offsite_post(other_bid, "facebook", "q", "ของแบรนด์อื่น", "https://other.co.th", "template", db.now())
UA, UB = agent_login(ANN), agent_login(BEE)
ba, bb = f"/agent/{ANN['token']}", f"/agent/{BEE['token']}"

# ---- หน้าเก่าแบบ token อย่างเดียวไม่มีแล้ว · ไม่เข้าสู่ระบบ = เข้าไม่ได้ ----
anon = TestClient(M.app)
assert anon.get(f"/partner/{ANN['token']}/brands/{bid}").status_code == 404
assert anon.get(f"{ba}/care", follow_redirects=False).status_code in (303, 307, 404)
assert anon.post(f"{ba}/care/{bid}/facts", data={"facts": "แอบแก้"}, follow_redirects=False).status_code in (303, 403, 404)
# ยังไม่ได้รับสิทธิ์ = เปิดแบรนด์ไม่ได้
assert "ยังไม่มีแบรนด์ที่ให้สิทธิ์คุณ" in UA.get(f"{ba}/care").text and f'href="{ba}/deals"' in UA.get(ba).text
assert UA.get(f"{ba}/care/{bid}").status_code == 404
print("ไม่มีหน้า /partner/<token>/brands · ต้องเข้าสู่ระบบ · ยังไม่ให้สิทธิ์ = 404 OK")

# ---- เจ้าของ: ขึ้นชื่อตัวแทนที่ปิดการขายให้กดยืนยัน ----
own = owner("own@test.com")
page = own.get(f"/brands/{bid}/partner").text
assert "Agent Ann" in page and 'name="suggested"' in page and "Agent Bee" not in page
assert "msg=nocode" in own.post(f"/brands/{bid}/partner/grant", data={"suggested": str(BEE["id"])}, follow_redirects=False).headers["location"]  # ปลอมเป็นคนอื่นไม่ได้
assert "msg=granted" in own.post(f"/brands/{bid}/partner/grant", data={"suggested": str(ANN["id"])}, follow_redirects=False).headers["location"]
assert 'name="suggested"' not in own.get(f"/brands/{bid}/partner").text                     # ให้แล้ว ไม่ถามซ้ำ
# รหัสตัวแทน: ต้องเป็นตัวแทนขายที่ active
with db.get_conn() as cn:
    cn.execute(db.q("INSERT INTO partners(created_at,status,kind,name,email,code,token) VALUES(?,?,?,?,?,?,?)"),
               (db.now(), "active", "partner", "Old Partner", "op@x.co", "OLDP1", "old-partner-token-xxxxxx"))
assert "msg=nocode" in own.post(f"/brands/{bid}/partner/grant", data={"code": "OLDP1"}, follow_redirects=False).headers["location"]
assert "msg=nocode" in own.post(f"/brands/{bid}/partner/grant", data={"code": "NOPE"}, follow_redirects=False).headers["location"]
assert "msg=granted" in own.post(f"/brands/{bid}/partner/grant", data={"code": BEE["code"].lower()}, follow_redirects=False).headers["location"]
assert "msg=already" in own.post(f"/brands/{bid}/partner/grant", data={"code": BEE["code"]}, follow_redirects=False).headers["location"]
own.post(f"/brands/{bid}/partner/{BEE['id']}/revoke")
own.post(f"/brands/{other_bid}/partner/grant", data={"code": BEE["code"]})                # แบรนด์คนอื่น
assert not db.brand_partner_ok(other_bid, BEE["id"])
assert f"/brands/{bid}/partner" in own.get(f"/brands/{bid}").text
print("เจ้าของ: ปุ่มยืนยันตัวแทนที่ปิดการขาย · ปลอมไม่ได้ · รหัสต้องเป็นตัวแทนขาย · แบรนด์คนอื่นไม่ได้ OK")

# ---- ตัวแทนทำงาน (ต้องมี CSRF) ----
h = UA.get(f"{ba}/care").text
assert f"{ba}/care/{bid}" in h and "ไม่รับเงินแทน" in h
h = UA.get(f"{ba}/care/{bid}").text
assert "Acme" in h and "ข้อความโพสต์ทดลอง" in h
tok = csrf_of(h)
assert UA.post(f"{ba}/care/{bid}/facts", data={"facts": "ไม่มี csrf"}, follow_redirects=False).status_code in (400, 403)
assert db.get_brand(bid)["facts"] == "เดิม"
UA.post(f"{ba}/care/{bid}/facts", data={"facts": "  เปิด 9:00-18:00  ", "csrf_token": tok})
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
r = UA.post(f"{ba}/care/{bid}/offsite/{post}/posted", data={"post_url": "https://evil.com/x", "csrf_token": tok}, follow_redirects=False)
assert "notice=" in r.headers["location"] and db.get_offsite_post(post)["status"] == "ready"
UA.post(f"{ba}/care/{bid}/offsite/{post}/posted", data={"post_url": "https://www.facebook.com/acme/posts/123", "csrf_token": tok})
assert db.get_offsite_post(post)["status"] == "posted"
UA.post(f"{ba}/care/{bid}/offsite/{post2}/skip", data={"csrf_token": tok})
assert db.get_offsite_post(post2)["status"] == "skipped"
assert UA.post(f"{ba}/care/{bid}/offsite/{other_post}/skip", data={"csrf_token": tok}).status_code == 404
assert db.get_offsite_post(other_post)["status"] == "ready"
assert UA.post(f"{ba}/care/{bid}/offsite/{post2}/delete", data={"csrf_token": tok}).status_code == 404
UA.post(f"{ba}/care/{bid}/review-url", data={"review_url": "https://evil.com", "csrf_token": tok})
assert not db.get_brand(bid)["review_url"]
UA.post(f"{ba}/care/{bid}/review-url", data={"review_url": "https://g.page/r/acme/review", "csrf_token": tok})
assert db.get_brand(bid)["review_url"] == "https://g.page/r/acme/review"
# ตัวแทนอีกคน (ถูกถอนสิทธิ์แล้ว) ทำไม่ได้ · ใช้ token ของคนอื่นก็ไม่ได้
tb = csrf_of(UB.get(bb).text)
assert UB.post(f"{bb}/care/{bid}/facts", data={"facts": "Bee แก้", "csrf_token": tb}).status_code == 404
assert UB.get(f"{ba}/care/{bid}", follow_redirects=False).status_code in (303, 307, 404)
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
# ตัวแทนไม่เห็นรายชื่อลูกค้า และส่งคำขอรีวิวไม่ได้
db.add_review_contacts(bid, [{"name": "ลับ", "email": "secret@cust.com"}], "หน้าร้าน")
assert "secret@cust.com" not in UA.get(f"{ba}/care/{bid}").text
r = UA.post(f"/brands/{bid}/reviews/send", follow_redirects=False)                          # ไม่มีโทเคนเจ้าของ (403) หรือไม่ใช่เจ้าของ
assert r.status_code == 403 or r.headers["location"].startswith("/login")
acts = [a["action"] for a in db.partner_actions(bid)]
assert acts == ["review_url", "skip", "posted", "facts"], acts
log_page = own.get(f"/brands/{bid}/partner").text
assert "https://www.facebook.com/acme/posts/123" in log_page and "แก้ข้อมูลธุรกิจ" in log_page
print("ตัวแทน: ต้องมี CSRF · แก้ข้อมูล · บันทึก/ข้ามโพสต์ · ลิงก์รีวิว · ไม่เห็นรายชื่อลูกค้า · บันทึกการกระทำ OK")

# ---- พักไว้ = ดูได้อย่างเดียว · ถอนสิทธิ์ = เข้าไม่ได้ทันที ----
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE partners SET status='paused' WHERE id=?"), (ANN["id"],))
h = UA.get(f"{ba}/care/{bid}").text
assert "ดูได้อย่างเดียว" in h and f"{ba}/care/{bid}/facts\"" in h
UA.post(f"{ba}/care/{bid}/facts", data={"facts": "ตอนพัก", "csrf_token": tok})
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE partners SET status='active' WHERE id=?"), (ANN["id"],))
x = owner("x@test.com")
x.post(f"/brands/{bid}/partner/{ANN['id']}/revoke")                                         # คนอื่นถอนแทนไม่ได้
assert db.brand_partner_ok(bid, ANN["id"])
assert "msg=revoked" in own.post(f"/brands/{bid}/partner/{ANN['id']}/revoke", follow_redirects=False).headers["location"]
assert UA.get(f"{ba}/care/{bid}").status_code == 404
assert UA.post(f"{ba}/care/{bid}/facts", data={"facts": "หลังถอน", "csrf_token": tok}).status_code == 404
assert f"{ba}/care/{bid}" not in UA.get(f"{ba}/care").text
assert 'name="suggested"' in own.get(f"/brands/{bid}/partner").text                         # ถอนแล้ว ขึ้นให้ยืนยันใหม่ได้
print("พัก = ดูอย่างเดียว · ถอนสิทธิ์ = เข้าไม่ได้ทันที · คนอื่นถอนแทนไม่ได้ OK")

# ---- ลูกค้าที่ทีมดูแลให้ (โหมดเอเจนซี ค่าเริ่มต้นของ production): ยังให้/ถอนสิทธิ์ตัวแทนเองได้ ----
db.set_setting("agency_mode", "1")
mtid = tenant("managed@test.com")
mbid = brand(mtid, "Managed")
paid_quote(mtid, ANN["id"])
mo = TestClient(M.app)
mo.post("/login", data={"email": "managed@test.com", "password": "pw123456"})
page = mo.get(f"/brands/{mbid}/partner").text
assert 'name="suggested"' in page and 'name="code"' in page, "managed: ต้องเห็นปุ่มยืนยันและช่องรหัส"
mo.headers["x-csrf-token"] = csrf_of(page)
assert "msg=granted" in mo.post(f"/brands/{mbid}/partner/grant", data={"suggested": str(ANN["id"])}, follow_redirects=False).headers["location"]
assert db.brand_partner_ok(mbid, ANN["id"]) and "ถอนสิทธิ์" in mo.get(f"/brands/{mbid}/partner").text
assert "msg=revoked" in mo.post(f"/brands/{mbid}/partner/{ANN['id']}/revoke", follow_redirects=False).headers["location"]
assert not db.brand_partner_ok(mbid, ANN["id"])
# งานตั้งค่ายังเป็นของทีม: ลิงก์หน้ารีวิว/สวิตช์ส่งเอง ยังล็อกอยู่
assert "managed=1" in mo.post(f"/brands/{mbid}/reviews/settings", data={"review_url": "https://g.page/r/x/review"}, follow_redirects=False).headers["location"]
db.set_setting("agency_mode", "0")
print("ลูกค้าที่ทีมดูแล: ให้/ถอนสิทธิ์ตัวแทนเองได้ · งานตั้งค่ายังล็อก OK")

# ---- หน้าเจ้าของทุกภาษา ----
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    html = own.get(f"/brands/{bid}/partner?lang={lg}&msg=granted").text
    m = re.search(r"<main[\s\S]*?</main>", html) or re.search(r"<body[\s\S]*?</body>", html)
    vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", m.group(0))
    for data in ("เปิด 9:00-18:00", "ไทย", "เจอ.AI", "เจอ"):
        vis = vis.replace(data, "")
    left = re.findall(r"\S*[฀-๿]+\S*", vis)
    assert not left, (lg, left[:8])
print("ทุกภาษา OK")
print("partner_care_smoke OK")
