"""โดเมนหลัก (site_url): ตั้งในหลังบ้าน → ลิงก์ทุกจุดใช้โดเมนใหม่ · โดเมนเดิมพาไปโดเมนใหม่ (GET เท่านั้น)
ไม่พา webhook / ตัวเชื่อมเว็บลูกค้า / healthz / โดเมนอื่นที่ไม่ใช่โดเมนเดิม · เปลี่ยนได้เฉพาะเจ้าของ"""
import os, re, tempfile
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-domain-"), "smoke.db")
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["PUBLIC_BASE_URL"] = "https://old.example.cloud"
os.environ.pop("GEO_BASE_URL", None)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.site_url as SU
import app.pipeline as P
import app.partners as PT
import app.mailer as mailer
from app.main import app

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()


def staff(email, role):
    tid = db.create_tenant(email, PW, email.split("@")[0], is_admin=True)
    db.set_staff(tid, role)
    cl = TestClient(app, base_url="https://old.example.cloud")
    assert cl.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return cl


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


# ยังไม่ตั้ง = ใช้ env เหมือนเดิม ไม่พาไปไหน
assert SU.base() == P.public_base() == PT._base() == mailer._base_url() == "https://old.example.cloud"
assert SU.redirect_for("GET", "old.example.cloud", "/", "") is None
# ตรวจค่าที่พิมพ์
assert SU.normalize("jerai.net") == ("https://jerai.net", "") and SU.normalize("https://jerai.net/") == ("https://jerai.net", "")
assert SU.normalize("jerai.net/s/x")[1] and SU.normalize("javascript:alert(1)")[1] and SU.normalize("not a host")[1]
print("defaults: env base · no redirect · input validation OK")

# หน้าตั้งค่า: เจ้าของเห็นฟอร์ม · แอดมินอื่นเปลี่ยนไม่ได้
own = staff("o@d.test", "owner")
h = own.get("/admin/settings").text
assert 'action="/admin/settings/domain"' in h and "โดเมนหลักของระบบ" in h and "old.example.cloud" in h
mgr = staff("m@d.test", "manager")
hm = mgr.get("/admin/settings").text
if 'action="/admin/settings/domain"' in hm:
    raise AssertionError("non-owner sees the domain form")
r = mgr.post("/admin/settings/domain", data={"domain": "evil.example", "csrf_token": csrf_of(h)}, follow_redirects=False)
assert SU.saved() == "" and db.get_setting("public_base_url") in (None, ""), r.status_code      # หน้านี้ของเจ้าของ: ถูกกันก่อนถึงฟอร์มหรือถูกปฏิเสธ
r = own.post("/admin/settings/domain", data={"domain": "jerai.net/x", "csrf_token": csrf_of(h)})
assert "ใส่แค่ชื่อโดเมน" in r.text and SU.saved() == ""
r = own.post("/admin/settings/domain", data={"domain": "jerai.net"})
assert r.status_code in (400, 403) and SU.saved() == ""                                     # ไม่มี CSRF
r = own.post("/admin/settings/domain", data={"domain": "jerai.net", "csrf_token": csrf_of(h)})
assert r.status_code == 200 and "บันทึกแล้ว" in r.text and db.get_setting("public_base_url") == "https://jerai.net"
print("settings: owner only · CSRF · bad input rejected · saved OK")

# ลิงก์ทุกจุดใช้โดเมนใหม่
assert SU.base() == P.public_base() == PT._base() == mailer._base_url() == "https://jerai.net"
assert "https://jerai.net" in mailer.wrap_html("t", "<p>x</p>", "f") and "old.example.cloud" not in mailer.wrap_html("t", "<p>x</p>", "f")
print("links: pipeline · partners/agents · mailer footer use new domain OK")

# โดเมนเดิมพาไปโดเมนใหม่ (GET) · ไม่แตะ POST webhook ตัวเชื่อม healthz โดเมนอื่น
anon = TestClient(app, base_url="https://old.example.cloud")
r = anon.get("/s/some-agent?ref=line", follow_redirects=False)
assert r.status_code == 301 and r.headers["location"] == "https://jerai.net/s/some-agent?ref=line"
assert anon.get("/", follow_redirects=False).headers["location"] == "https://jerai.net/"
assert anon.head("/how-it-works", follow_redirects=False).status_code == 301
assert anon.get("/healthz", follow_redirects=False).status_code == 200
assert anon.get("/e/KEY.js", follow_redirects=False).status_code != 301
assert anon.post("/line/webhook", content=b"{}", follow_redirects=False).status_code != 301
assert anon.post("/stripe/webhook", content=b"{}", follow_redirects=False).status_code != 301
r = anon.get("/", headers={"x-forwarded-host": "old.example.cloud"}, follow_redirects=False)
assert r.status_code == 301
new = TestClient(app, base_url="https://jerai.net")
assert new.get("/", follow_redirects=False).status_code == 200                               # โดเมนใหม่ไม่วน
cust = TestClient(app, base_url="https://customer-site.co.th")
assert cust.get("/", follow_redirects=False).status_code == 200                              # โดเมนอื่น (เช่นเว็บลูกค้า) ไม่ถูกพา
assert TestClient(app, base_url="http://localhost").get("/", follow_redirects=False).status_code == 200
print("redirect: old domain GET/HEAD → new · webhooks, connector, healthz, other hosts untouched · no loop OK")

# หลังเปลี่ยน หน้าหลังบ้านบนโดเมนเดิมก็ถูกพาไปโดเมนใหม่ (คุกกี้ล็อกอินผูกกับโดเมน → ต้องล็อกอินใหม่ที่โดเมนใหม่)
assert own.get("/admin/settings", follow_redirects=False).headers["location"] == "https://jerai.net/admin/settings"
own2 = TestClient(app, base_url="https://jerai.net")
assert own2.post("/login", data={"email": "o@d.test", "password": "pw123456"}).status_code == 200
# ล้างค่า = กลับไปใช้ env และเลิกพา
h = own2.get("/admin/settings").text
own2.post("/admin/settings/domain", data={"domain": "", "csrf_token": csrf_of(h)})
assert SU.saved() == "" and SU.base() == "https://old.example.cloud" and anon.get("/", follow_redirects=False).status_code == 200

# แซนด์บ็อกซ์: env ยังเป็น sandbox-geo.appreview.cloud → ย้ายไป jerai.net เองโดยไม่ต้องตั้ง · เว็บจริงไม่ถูกแตะ
os.environ["PUBLIC_BASE_URL"] = "https://sandbox-geo.appreview.cloud"
assert SU.base() == P.public_base() == "https://jerai.net" and SU.old_hosts() == {"sandbox-geo.appreview.cloud", "www.jerai.net"}
r = TestClient(app, base_url="https://www.jerai.net").get("/s/x?a=1", follow_redirects=False)
assert r.status_code == 301 and r.headers["location"] == "https://jerai.net/s/x?a=1"           # www → โดเมนหลัก
sb = TestClient(app, base_url="https://sandbox-geo.appreview.cloud")
r = sb.get("/agent/login/abc", follow_redirects=False)
assert r.status_code == 301 and r.headers["location"] == "https://jerai.net/agent/login/abc"
assert sb.get("/healthz", follow_redirects=False).status_code == 200 and sb.post("/line/webhook", content=b"{}", follow_redirects=False).status_code != 301
assert TestClient(app, base_url="https://jerai.net").get("/", follow_redirects=False).status_code == 200
os.environ["PUBLIC_BASE_URL"] = "https://geo.appreview.cloud"
assert SU.base() == "https://geo.appreview.cloud" and SU.old_hosts() == set()
assert TestClient(app, base_url="https://geo.appreview.cloud").get("/", follow_redirects=False).status_code == 200
print("sandbox moves to jerai.net automatically · production untouched OK")
print("domain_smoke OK")
