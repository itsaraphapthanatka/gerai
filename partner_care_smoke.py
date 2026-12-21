"""ทดสอบตัวแทนดูแลแบรนด์ (ระยะ 6): เจ้าของให้สิทธิ์ด้วยรหัส · ถอนได้ · ตัวแทนทำได้เฉพาะที่อนุญาต · ทุกการกระทำบันทึก · ทุกภาษา"""
import os, re, tempfile, secrets
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-pcare-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.main as M

db.init_db()


def tenant(email):
    tid = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(tid, "pro")
    return tid


def brand(tid, name):
    with db.get_conn() as cn:
        return cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at,facts) VALUES(?,?,?,?,?) RETURNING id"),
                          (tid, name, name.lower() + ".co.th", db.now(), "เดิม")).fetchone()["id"]


def partner(code, status="active"):
    tok = secrets.token_urlsafe(16)
    with db.get_conn() as cn:
        pid = cn.execute(db.q("INSERT INTO partners(created_at,status,name,company,email,code,token) VALUES(?,?,?,?,?,?,?) RETURNING id"),
                         (db.now(), status, "ตัวแทน " + code, "Agency " + code, code.lower() + "@ag.co", code, tok)).fetchone()["id"]
    return pid, tok


def login(email):
    c = TestClient(M.app)
    c.post("/login", data={"email": email, "password": "pw123456"})
    return c


tid = tenant("own@test.com")
bid = brand(tid, "Acme")
other_bid = brand(tenant("x@test.com"), "Other")
pid, tok = partner("AGA")
pid2, tok2 = partner("AGB")
_, tok_paused = partner("AGP", "paused")
post = db.add_offsite_post(bid, "facebook", "q", "ข้อความโพสต์ทดลอง https://acme.co.th", "https://acme.co.th", "template", db.now())
post2 = db.add_offsite_post(bid, "facebook", "q2", "โพสต์สอง", "https://acme.co.th", "template", db.now())
other_post = db.add_offsite_post(other_bid, "facebook", "q", "ของแบรนด์อื่น", "https://other.co.th", "template", db.now())
anon = TestClient(M.app)

# ---- ยังไม่ให้สิทธิ์ = เข้าไม่ได้ ----
assert anon.get(f"/partner/{tok}/brands/{bid}", follow_redirects=False).headers["location"] == f"/partner/{tok}"
anon.post(f"/partner/{tok}/brands/{bid}/facts", data={"facts": "แอบแก้"})
assert db.get_brand(bid)["facts"] == "เดิม"

# ---- เจ้าของให้สิทธิ์ ----
own = login("own@test.com")
assert "msg=nocode" in own.post(f"/brands/{bid}/partner/grant", data={"code": "NOPE"}, follow_redirects=False).headers["location"]
assert "msg=nocode" in own.post(f"/brands/{bid}/partner/grant", data={"code": "AGP"}, follow_redirects=False).headers["location"]   # พักอยู่
assert "msg=granted" in own.post(f"/brands/{bid}/partner/grant", data={"code": "aga"}, follow_redirects=False).headers["location"]  # ไม่สนตัวพิมพ์
assert "msg=already" in own.post(f"/brands/{bid}/partner/grant", data={"code": "AGA"}, follow_redirects=False).headers["location"]
# ให้สิทธิ์แบรนด์คนอื่นไม่ได้
own.post(f"/brands/{other_bid}/partner/grant", data={"code": "AGB"})
assert not db.brand_partner_ok(other_bid, pid2)
page = own.get(f"/brands/{bid}/partner").text
assert "Agency AGA" in page and "ตัวแทนไม่เห็นรายชื่อลูกค้า" in page
assert f"/brands/{bid}/partner" in own.get(f"/brands/{bid}").text
print("ให้สิทธิ์: รหัสผิด/พักอยู่ไม่ได้ · ซ้ำไม่ซ้อน · แบรนด์คนอื่นไม่ได้ OK")

# ---- ตัวแทนทำงาน ----
dash = anon.get(f"/partner/{tok}").text
assert f"/partner/{tok}/brands/{bid}" in dash and "ไม่รับเงินแทน" in dash
pb = anon.get(f"/partner/{tok}/brands/{bid}").text
assert "Acme" in pb and "ข้อความโพสต์ทดลอง" in pb
anon.post(f"/partner/{tok}/brands/{bid}/facts", data={"facts": "  เปิด 9:00-18:00  "})
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
r = anon.post(f"/partner/{tok}/brands/{bid}/offsite/{post}/posted", data={"post_url": "https://evil.com/x"}, follow_redirects=False)
assert "msg=badurl" in r.headers["location"] and db.get_offsite_post(post)["status"] == "ready"
anon.post(f"/partner/{tok}/brands/{bid}/offsite/{post}/posted", data={"post_url": "https://www.facebook.com/acme/posts/123"})
assert db.get_offsite_post(post)["status"] == "posted"
anon.post(f"/partner/{tok}/brands/{bid}/offsite/{post2}/skip")
assert db.get_offsite_post(post2)["status"] == "skipped"
anon.post(f"/partner/{tok}/brands/{bid}/offsite/{other_post}/skip")                      # โพสต์ของแบรนด์อื่นผ่าน URL แบรนด์นี้
assert db.get_offsite_post(other_post)["status"] == "ready"
anon.post(f"/partner/{tok}/brands/{bid}/offsite/{post2}/delete")                          # การกระทำที่ไม่มี
assert "msg=badurl" in anon.post(f"/partner/{tok}/brands/{bid}/review-url", data={"review_url": "https://evil.com"}, follow_redirects=False).headers["location"]
anon.post(f"/partner/{tok}/brands/{bid}/review-url", data={"review_url": "https://g.page/r/acme/review"})
assert db.get_brand(bid)["review_url"] == "https://g.page/r/acme/review"
# ตัวแทนอีกคน (ไม่ได้รับสิทธิ์) ทำอะไรไม่ได้
anon.post(f"/partner/{tok2}/brands/{bid}/facts", data={"facts": "AGB แก้"})
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
# ตัวแทนไม่เห็นรายชื่อลูกค้า และส่งคำขอรีวิวไม่ได้
db.add_review_contacts(bid, [{"name": "ลับ", "email": "secret@cust.com"}], "หน้าร้าน")
assert "secret@cust.com" not in anon.get(f"/partner/{tok}/brands/{bid}").text
assert anon.post(f"/partner/{tok}/brands/{bid}/reviews/send", follow_redirects=False).status_code in (404, 405)
assert anon.post(f"/brands/{bid}/reviews/send", follow_redirects=False).headers["location"].startswith("/login")
# บันทึกทุกการกระทำ (ที่สำเร็จ)
acts = [a["action"] for a in db.partner_actions(bid)]
assert acts == ["review_url", "skip", "posted", "facts"], acts
assert all(a["partner_id"] == pid for a in db.partner_actions(bid))
log_page = own.get(f"/brands/{bid}/partner").text
assert "https://www.facebook.com/acme/posts/123" in log_page and "แก้ข้อมูลธุรกิจ" in log_page
print("ตัวแทน: แก้ข้อมูล · บันทึก/ข้ามโพสต์ · ลิงก์รีวิว · ไม่เห็นรายชื่อลูกค้า · บันทึกการกระทำ OK")

# ---- พักตัวแทน = เข้าไม่ได้ทันที ----
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE partners SET status='paused' WHERE id=?"), (pid,))
assert anon.get(f"/partner/{tok}/brands/{bid}", follow_redirects=False).status_code in (302, 303, 307)
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE partners SET status='active' WHERE id=?"), (pid,))

# ---- ถอนสิทธิ์ ----
x = login("x@test.com")                                                                   # คนอื่นถอนให้ไม่ได้
x.post(f"/brands/{bid}/partner/{pid}/revoke")
assert db.brand_partner_ok(bid, pid)
assert "msg=revoked" in own.post(f"/brands/{bid}/partner/{pid}/revoke", follow_redirects=False).headers["location"]
assert not db.brand_partner_ok(bid, pid)
assert anon.get(f"/partner/{tok}/brands/{bid}", follow_redirects=False).headers["location"] == f"/partner/{tok}"
anon.post(f"/partner/{tok}/brands/{bid}/facts", data={"facts": "หลังถอน"})
assert db.get_brand(bid)["facts"] == "เปิด 9:00-18:00"
assert f"/partner/{tok}/brands/{bid}" not in anon.get(f"/partner/{tok}").text
assert "msg=granted" in own.post(f"/brands/{bid}/partner/grant", data={"code": "AGA"}, follow_redirects=False).headers["location"]  # ให้ใหม่ได้
assert db.brand_partner_ok(bid, pid) and len(db.partners_of_brand(bid)) == 1
print("พัก/ถอนสิทธิ์: เข้าไม่ได้ทันที · คนอื่นถอนแทนไม่ได้ · ให้ใหม่ได้ OK")

# ---- ทุกภาษา ----
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    for cl, url in ((own, f"/brands/{bid}/partner?lang={lg}&msg=granted"), (anon, f"/partner/{tok}/brands/{bid}?lang={lg}&msg=facts"),
                    (anon, f"/partner/{tok}?lang={lg}")):
        html = cl.get(url).text
        m = re.search(r"<main[\s\S]*?</main>", html) or re.search(r"<body[\s\S]*?</body>", html)
        vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<pre[\s\S]*?</pre>|<textarea[\s\S]*?</textarea>|<[^>]+>", " ", m.group(0))
        for data in ("ตัวแทน AGA", "ตัวแทน AGB", "เปิด 9:00-18:00", "ไทย", "เจอ.AI", "เจอ"):
            vis = vis.replace(data, "")
        left = re.findall(r"\S*[฀-๿]+\S*", vis)
        assert not left, (lg, url, left[:8])
print("ทุกภาษา OK")
print("partner_care_smoke OK")
