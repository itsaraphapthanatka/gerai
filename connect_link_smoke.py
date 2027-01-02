"""ทดสอบลิงก์เชื่อมเพจ (app/connect_link.py) — Meta / LINE เป็นตัวปลอม ไม่ยิงเน็ต
ปุ่มเดียวฝั่งแอดมินและตัวแทน: สร้างลิงก์ + ส่งเข้า LINE ลูกค้าแบรนด์ (การ์ด + วิดีโอสอน) · ไม่มี LINE = ได้ลิงก์แชร์เอง · กันกดส่งรัว
หน้าลูกค้าไม่ต้องล็อกอิน: เชื่อม Facebook → อนุญาต → เลือกเพจ → แจ้งแอดมิน/ตัวแทน · ลิงก์ผิด/หมดอายุ/ถูกยกเลิก/ลิงก์เก่า = ใช้ไม่ได้
ลิงก์ใช้กับแบรนด์ของมันเท่านั้น · หน้าจอไม่แสดงโทเคน · คนนอกกดปุ่มส่งของแบรนด์คนอื่นไม่ได้"""
import os, re, tempfile, datetime as dt
from urllib.parse import urlparse, parse_qs, unquote
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-clink-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["PUBLIC_BASE_URL"] = "https://jerai.net"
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
import app.social_connect as SC
import app.connect_link as CL
import app.line_oa as LO
import app.main as M

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
P._send_text = lambda *a, **k: "อีเมล"
F.set_enabled("sales_agents", True)


def fake(method, url, **kw):
    p = kw.get("params") or {}
    if url.endswith("/oauth/access_token"):
        return 200, {"access_token": "LONG-USER" if p.get("grant_type") == "fb_exchange_token" else "SHORT-USER"}
    if url.endswith("/me/accounts"):
        return 200, {"data": [{"id": "111", "name": "JKP Page", "access_token": "PAGE-TOKEN-SECRET",
                               "instagram_business_account": {"id": "999", "username": "jkp.ig"}}]}
    raise AssertionError("ไม่คาดว่าจะเรียก " + url)


SC._req = fake
PUSHED = []
LO.push_messages = lambda uid, msgs: PUSHED.append((uid, msgs)) or True
LO.push = lambda uid, texts: PUSHED.append((uid, texts)) or True
LO.notify_staff = lambda text, link, cards=None: PUSHED.append(("staff", text)) or 1


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def tenant(email, admin=False):
    tid = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(tid, "pro")
    if admin:
        with db.get_conn() as cn:
            cn.execute(db.q("UPDATE tenants SET is_admin=1 WHERE id=?"), (tid,))
    return tid


def brand(tid, name):
    with db.get_conn() as cn:
        return cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"),
                          (tid, name, name.lower().replace(" ", "") + ".co.th", db.now())).fetchone()["id"]


def login(email):
    c = TestClient(M.app, base_url="https://jerai.net")
    c.post("/login", data={"email": email, "password": "pw123456"})
    return c


own_tid = tenant("owner@clink.test")
bid = brand(own_tid, "JKP Property")
other_bid = brand(tenant("x@clink.test"), "Other")
tenant("admin@clink.test", admin=True)
adm = login("admin@clink.test")
SC.meta_app = lambda: {"id": "12345", "secret": "META-SECRET", "config_id": ""}
SC.available = lambda: {"meta": True, "google": False}

# ---------- ไม่มี LINE ลูกค้า: ได้ลิงก์ไปแชร์เอง ----------
h = adm.get(f"/brands/{bid}/channels").text
assert "ให้ลูกค้าเชื่อมเพจเอง" in h and "สร้างลิงก์เชื่อมเพจ" in h
ct = csrf_of(h)
r = adm.post(f"/brands/{bid}/channels/link/send", data={"csrf_token": ct}, follow_redirects=False)
assert "lsent=noline" in r.headers["location"], r.headers["location"]
h = adm.get(f"/brands/{bid}/channels?lsent=noline").text
url1 = re.search(r'value="(https://jerai\.net/connect/k/[^"]+)"', h).group(1)
tok1 = url1.rsplit("/", 1)[1]
share = re.search(r'href="(https://line\.me/R/share\?text=[^"]+)"', h).group(1)
assert url1 in unquote(share.replace("&amp;", "&")) and not PUSHED
assert url1 in re.search(r'data-line-text="([^"]+)"', h).group(1)
assert url1 in re.search(r'data-t="([^"]+)"', h).group(1)                            # ปุ่มคัดลอก = ลิงก์จริง ไม่ต้องพิมพ์ตาม
row = db.connect_links_of_brand(bid, 1)[0]
assert tok1 not in (row["token_hash"] + row["token_enc"])                           # เก็บแฮช + เข้ารหัส ไม่เก็บรหัสตรง ๆ
print("ไม่มี LINE ลูกค้า → ได้ลิงก์ + ปุ่มแชร์ทาง LINE · รหัสไม่เก็บตรง ๆ OK")

# ---------- มี LINE ลูกค้า (ลีดในใบเสนอราคาของแบรนด์) → ส่งเข้า LINE ปุ่มเดียว ----------
lead = db.add_lead("https://jkpproperty.co.th", "jkpproperty.co.th", email="c@jkp.test")
db.update_lead(lead, line_user_id="Ucustomer1")
qid = db.add_quote(lead, "Q-1", "qtok", "pro", 1000, 0, 1000, False, 0, 1000, "2099-01-01")
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE quotes SET brand_id=?, status='paid' WHERE id=?"), (bid, qid))
LO.config = lambda: {"token": "t", "secret": "s"}
assert db.line_users_of_brand(bid) == ["Ucustomer1"] and db.line_users_of_brand(other_bid) == []
h = adm.get(f"/brands/{bid}/channels").text
assert "ส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้า" in h and "LINE ลูกค้า 1 บัญชี" in h and "Ucustomer1" not in h
r = adm.post(f"/brands/{bid}/channels/link/send", data={"csrf_token": ct}, follow_redirects=False)
assert "lsent=1" in r.headers["location"]
uid, msgs = PUSHED[-1]
assert uid == "Ucustomer1" and msgs[0]["type"] == "flex"
card = str(msgs[0])
tok2 = re.search(r"https://jerai\.net/connect/k/([A-Za-z0-9_-]+)", card).group(1)
assert tok2 != tok1 and "JKP Property" in card
assert CL.state(CL.lookup(tok1)) == "revoked"                                       # ส่งลิงก์ใหม่ = ลิงก์เก่าใช้ไม่ได้
assert TestClient(M.app).get(f"/connect/k/{tok1}").status_code == 410
n = len(PUSHED)
r = adm.post(f"/brands/{bid}/channels/link/send", data={"csrf_token": ct}, follow_redirects=False)
assert "lsent=recent" in r.headers["location"] and len(PUSHED) == n                 # กดซ้ำใน 10 นาที = ไม่ส่งซ้ำ
print("มี LINE ลูกค้า → ส่งการ์ดเข้า LINE ปุ่มเดียว · ลิงก์เก่าถูกยกเลิก · กดซ้ำไม่ส่งซ้ำ · หน้าจอไม่โชว์ LINE ID OK")

# วิดีโอสอน: มีไฟล์ = แนบวิดีโอในแชต + ปุ่มดูวิดีโอ
CL.video_url = lambda: "https://jerai.net/static/guide/connect-page.mp4"
CL.poster_url = lambda: "https://jerai.net/static/guide/connect-page.jpg"
m = CL.line_messages("JKP", "https://jerai.net/connect/k/x")
assert m[1] == {"type": "video", "originalContentUrl": "https://jerai.net/static/guide/connect-page.mp4", "previewImageUrl": "https://jerai.net/static/guide/connect-page.jpg"}
assert "ดูวิดีโอสอน" in str(m[0]) and "connect-page.mp4" in CL.invite_text("JKP", "u", CL.video_url())
print("วิดีโอสอน: แนบในแชต + ปุ่มในการ์ด + ลิงก์ในข้อความแชร์ OK")

# ---------- หน้าลูกค้า (ไม่ล็อกอิน) ----------
cu = TestClient(M.app, base_url="https://jerai.net")
r = cu.get(f"/connect/k/{tok2}")
assert r.status_code == 200 and "เชื่อมเพจ JKP Property" in r.text and "เชื่อม Facebook" in r.text
assert r.headers.get("referrer-policy") == "no-referrer" and "noindex" in r.headers.get("x-robots-tag", "")
assert "Other" not in r.text and "c@jkp.test" not in r.text
assert CL.lookup(tok2)["opened_at"]
assert cu.get("/connect/k/not-a-real-token").status_code == 410
r = cu.post(f"/connect/k/{tok2}/meta/start", data={"csrf_token": csrf_of(cu.get(f"/connect/k/{tok2}").text)}, follow_redirects=False)
qs = parse_qs(urlparse(r.headers["location"]).query)
assert urlparse(r.headers["location"]).netloc == "www.facebook.com" and qs["redirect_uri"] == ["https://jerai.net/connect/meta/callback"]
r = cu.get(f"/connect/meta/callback?code=ok&state={qs['state'][0]}", follow_redirects=False)
assert r.headers["location"] == f"/connect/k/{tok2}#choose", r.headers["location"]
h = cu.get(f"/connect/k/{tok2}").text
assert "JKP Page" in h and "jkp.ig" in h and "PAGE-TOKEN-SECRET" not in h
r = cu.post(f"/connect/k/{tok2}/meta/choose", data={"csrf_token": csrf_of(h), "page_id": "111", "with_ig": "1"}, follow_redirects=False)
assert r.headers["location"] == f"/connect/k/{tok2}?done=meta"
conns = SC.connections(bid)
assert conns["facebook"]["account_name"] == "JKP Page" and conns["instagram"]["status"] == "active"
assert "PAGE-TOKEN-SECRET" not in conns["facebook"]["token_enc"]
row = CL.lookup(tok2)
assert CL.state(row) == "used" and "JKP Page" in row["used_note"]
assert dt.datetime.fromisoformat(row["expires_at"]) <= dt.datetime.now() + dt.timedelta(hours=2, minutes=1)   # เชื่อมแล้วปิดใน 2 ชม.
h = cu.get(f"/connect/k/{tok2}?done=meta").text
assert "เชื่อมเรียบร้อยแล้ว" in h and "เชื่อมแล้ว: JKP Page" in h
assert any(x[0] == "staff" and "JKP Page" in x[1] for x in PUSHED)
assert any("ผ่านลิงก์เชื่อมเพจ" in (nt["message"] or "") for nt in db.list_notifications(own_tid))
print("หน้าลูกค้า: ไม่ต้องล็อกอิน → Facebook → เลือกเพจ+IG → บันทึก · แจ้งเจ้าของบัญชีและทีม · ลิงก์ปิดใน 2 ชม. OK")

# ลิงก์หมดอายุ
cu_ct = csrf_of(h)
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE connect_links SET expires_at=? WHERE id=?"), ((dt.datetime.now() - dt.timedelta(minutes=1)).isoformat(timespec="seconds"), row["id"]))
assert cu.get(f"/connect/k/{tok2}").status_code == 410
assert "facebook.com" not in (cu.post(f"/connect/k/{tok2}/meta/start", data={"csrf_token": cu_ct},
                                      follow_redirects=False).headers.get("location") or "")
print("ลิงก์หมดอายุ = 410 และเริ่มเชื่อมไม่ได้ OK")

# ลิงก์ของแบรนด์อื่นใช้กับ session ที่ชี้แบรนด์นี้ไม่ได้
tok_o, _ = CL.create(other_bid, "test")
assert CL.valid(tok_o, bid) is None and CL.valid(tok_o, other_bid)
# คนนอก (เจ้าของแบรนด์อื่น) กดส่งลิงก์ของแบรนด์นี้ไม่ได้
x = login("x@clink.test")
xh = x.get(f"/brands/{other_bid}/channels").text
r = x.post(f"/brands/{bid}/channels/link/send", data={"csrf_token": csrf_of(xh)}, follow_redirects=False)
assert r.status_code in (303, 307) and "/login" in r.headers["location"]
r = adm.post(f"/brands/{bid}/channels/link/revoke", data={"csrf_token": ct}, follow_redirects=False)
assert "lsent=revoked" in r.headers["location"]
print("ลิงก์ผูกแบรนด์เดียว · คนนอกส่งของแบรนด์อื่นไม่ได้ · ยกเลิกลิงก์ได้ OK")

# ---------- ตัวแทน ----------
AG.apply("Agent Ann", "ann@clink.test", "0812345678", industries=["realestate"])
ann = db.find_partner(email="ann@clink.test")
PT.activate(ann, "owner")
ann = db.get_partner(ann["id"])
db.update_partner(ann["id"], line_uid="Uagent1")
db.grant_brand_partner(bid, ann["id"])
ua = TestClient(M.app, base_url="https://jerai.net")
ltok = AG.issue_login(ann["id"], "test").rsplit("/", 1)[1]
ua.post(f"/agent/login/{ltok}", data={"csrf_token": csrf_of(ua.get(f"/agent/login/{ltok}").text)}, follow_redirects=False)
base = f"/agent/{ann['token']}/care/{bid}"
h = ua.get(base).text
assert "เชื่อมเพจของลูกค้า" in h and "ส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้า" in h and "Facebook: JKP Page" in h and "Ucustomer1" not in h
n = len(PUSHED)
r = ua.post(f"{base}/connect-link", data={"csrf_token": csrf_of(h)}, follow_redirects=False)
assert r.status_code == 303 and len(PUSHED) == n + 1 and PUSHED[-1][0] == "Ucustomer1"
tok3 = re.search(r"/connect/k/([A-Za-z0-9_-]+)", str(PUSHED[-1][1][0])).group(1)
assert CL.lookup(tok3)["created_by"] == f"agent:{ann['id']}"
assert any(a["action"] == "connect_link" for a in db.partner_actions(bid))
h = ua.get(base).text
assert "ส่งเข้า LINE แล้ว" in h and "แชร์ทาง LINE" in h
# ลูกค้าเชื่อมผ่านลิงก์ที่ตัวแทนส่ง → ตัวแทนได้ LINE แจ้ง
SC.stash(bid, "meta", [{"id": "111", "name": "JKP Page", "token": "PAGE-TOKEN-SECRET", "ig_id": "", "ig_username": ""}])
cu2 = TestClient(M.app, base_url="https://jerai.net")
h = cu2.get(f"/connect/k/{tok3}").text
cu2.post(f"/connect/k/{tok3}/meta/choose", data={"csrf_token": csrf_of(h), "page_id": "111"}, follow_redirects=False)
assert any(x[0] == "Uagent1" and "JKP Page" in str(x[1]) for x in PUSHED)
assert any(a["action"] == "connected" for a in db.partner_actions(bid))
# ตัวแทนที่ไม่ได้ดูแลแบรนด์นี้ส่งไม่ได้
db.revoke_brand_partner(bid, ann["id"])
if True:
    assert ua.post(f"{base}/connect-link", data={"csrf_token": csrf_of(ua.get(f"/agent/{ann['token']}/care").text)}, follow_redirects=False).status_code == 404
print("ตัวแทน: ปุ่มเดียวส่งเข้า LINE ลูกค้า · บันทึกให้เจ้าของเห็น · ลูกค้าเชื่อมแล้วแจ้งตัวแทนทาง LINE · ถอนสิทธิ์แล้วส่งไม่ได้ OK")
print("connect_link_smoke OK")
