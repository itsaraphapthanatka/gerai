"""ทดสอบการขอรีวิวจากลูกค้าตัวจริง (app/review_requests.py + ส่ง + หน้า /reviews + เลิกรับ /ru/) แบบไม่ส่งอีเมลจริง
ลิงก์หน้ารีวิว · อ่านรายชื่อ · ต้องยืนยันความยินยอม · ขอคนละครั้ง · เพดาน · เลิกรับคลิกเดียว · ลบรายชื่อ · สิทธิ์ · ทุกภาษา"""
import os, re, tempfile, datetime
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-rev-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.review_requests as rr
import app.autopilot as autopilot
import app.channel_plan as cp
import app.db as db
import app.main as M


def _tok(c, url):
    """ฟอร์มของ route ใหม่ต้องมี CSRF (ดู app/csrf.py) · ตั้ง header ครั้งเดียวต่อ session"""
    c.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)


def _blocked(r):
    """ไม่มีสิทธิ์: ไม่มีโทเคน CSRF (403) หรือไม่ใช่เจ้าของ (กลับไปหน้าเข้าสู่ระบบ)"""
    return r.status_code == 403 or (r.headers.get("location") or "").startswith("/login")

# ---- ลิงก์หน้ารีวิว ----
for u, ok in (("https://g.page/r/CabcXYZ/review", True), ("https://search.google.com/local/writereview?placeid=ChIJ", True),
              ("https://maps.app.goo.gl/abc", True), ("https://www.facebook.com/acme/reviews", True),
              ("http://g.page/r/x/review", False), ("https://www.google.com/", False), ("https://evil.com/g.page/review", False),
              ("https://www.facebook.com/acme", False), ("javascript:alert(1)", False)):
    assert rr.valid_review_url(u) is ok, u

# ---- อ่านรายชื่อ ----
rows, bad = rr.parse_contacts("ชื่อ,อีเมล\nสมชาย ใจดี, Somchai@Example.com\nsomchai@example.com\n\"Ann\";ann@x.co\nไม่มีอีเมล\n\ufeffbob@y.io")
assert [r["email"] for r in rows] == ["somchai@example.com", "ann@x.co", "bob@y.io"] and bad == 1, (rows, bad)
assert rows[0]["name"] == "สมชาย ใจดี" and rows[1]["name"] == "Ann" and rows[2]["name"] == ""
assert rr.mask("somchai@example.com") == "so•••••@example.com"
assert rr.batch_size(0, 100) == 20 and rr.batch_size(45, 100) == 5 and rr.batch_size(50, 100) == 0 and rr.batch_size(0, 3) == 3

# ---- ข้อความ: ขอความเห็นตามจริง ไม่มีของแลก มีลิงก์เลิกรับ ----
subj, body = rr.message("Acme", "สมชาย", "https://g.page/r/x/review", "https://jerai.net/ru/t")
assert subj == "Acme ขอฟังความเห็นของคุณ" and "คุณสมชาย" in body and "https://g.page/r/x/review" in body and "https://jerai.net/ru/t" in body
assert "ตามจริง" in body and not re.search(r"ส่วนลด|ของรางวัล|ฟรี|แลก|5 ดาว|ห้าดาว", body)
print("valid_review_url/parse_contacts/message/batch_size OK")

# ---- แผน: รีวิวไม่ทำให้จำนวนบทความต่อรอบพอง ----
S = {"enough": True, "answers": 100, "gap_answers": 80,
     "types": [{"type": t, "gap": g, "answers": g, "hosts": []} for t, g in (("corporate", 30), ("ugc", 40), ("social", 10))],
     "questions": []}
p = cp.make(S, 12)
by = {c["key"]: c["pieces"] for c in p["channels"]}
assert by["review"] > 0 and p["auto_month"] == by["article"] + by["comparison"], (by, p["auto_month"])

# ---- Autopilot ----
steps = [s for s, _ in autopilot.STEPS]
assert steps.index("offsite") < steps.index("reviews") < steps.index("report")
assert autopilot.summarize_step("reviews", {"sent": 3, "failed": 0}) == "ส่งคำขอรีวิว 3 ฉบับ"
assert autopilot.summarize_step("reviews", {"sent": 3, "failed": 1}) == "ส่งคำขอรีวิว 3 ฉบับ · ส่งไม่สำเร็จ 1"

# ---- ของจริงผ่าน DB ----
db.init_db()
tid = db.create_tenant("rev@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Rev")
db.set_plan(tid, "pro")
with db.get_conn() as cn:
    bid = cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"),
                     (tid, "Acme", "acme.co.th", db.now())).fetchone()["id"]
outbox = []
fake = lambda to, subj, text, unsub, name: outbox.append((to, subj, text, unsub, name))
assert M.send_review_requests(bid, send=fake) == {"skip": "ยังไม่ได้ใส่ลิงก์หน้ารีวิว"}
db.set_brand_reviews(bid, "https://g.page/r/abc/review", False)
assert M.send_review_requests(bid, send=fake) == {"skip": "ไม่มีรายชื่อที่ยังไม่ได้ขอรีวิว"}
assert M.run_reviews(bid) == {"skip": "ปิดการส่งอัตโนมัติไว้"}
many = [{"name": f"c{i}", "email": f"c{i}@x.com"} for i in range(60)]
assert db.add_review_contacts(bid, many, "ติ๊กรับข่าวสารตอนสั่งซื้อ") == 60
assert db.add_review_contacts(bid, many[:5], "ซ้ำ") == 0                         # ไม่เพิ่มซ้ำ
now = datetime.datetime(2026, 12, 21, 10)
r1 = M.send_review_requests(bid, send=fake, now=now)
assert r1 == {"sent": 20, "failed": 0} and len(outbox) == 20
to, subj, text, unsub, name = outbox[0]
assert to == "c0@x.com" and name == "Acme" and "/ru/" in unsub and unsub in text and "https://g.page/r/abc/review" in text and "คุณc0" in text
M.send_review_requests(bid, send=fake, now=now)
r3 = M.send_review_requests(bid, send=fake, now=now)
assert r3 == {"sent": 10, "failed": 0} and len(outbox) == 50                     # เพดานวันละ 50
assert M.send_review_requests(bid, send=fake, now=now) == {"skip": "ครบเพดานของวันนี้แล้ว"}
assert len({o[0] for o in outbox}) == 50                                         # ไม่มีใครถูกขอซ้ำ
def boom(*a):
    raise RuntimeError("smtp down secret=abc")
r4 = M.send_review_requests(bid, send=boom, now=now + datetime.timedelta(days=1))
assert r4 == {"sent": 0, "failed": 10}
cnt = db.review_contact_counts(bid)
assert cnt["sent"] == 50 and cnt["failed"] == 10 and cnt["pending"] == 0, cnt
# เปิดส่งอัตโนมัติ: Autopilot ส่ง (ไม่มีรายชื่อค้าง = ข้าม)
db.set_brand_reviews(bid, "https://g.page/r/abc/review", True)
assert M.run_reviews(bid)["skip"] in ("ไม่มีรายชื่อที่ยังไม่ได้ขอรีวิว", "ยังไม่ได้ตั้งค่าอีเมลของระบบ")
print("send: ต้องมีลิงก์ · ไม่ซ้ำ · ต่อรอบ 20 · วันละ 50 · ส่งไม่สำเร็จบันทึก · Autopilot ตามสวิตช์ OK")

# ---- เลิกรับ (สาธารณะ ไม่ต้องล็อกอิน) ----
tok = outbox[0][3].rsplit("/", 1)[1]
anon = TestClient(M.app)
assert "Acme" in anon.get(f"/ru/{tok}").text
assert anon.post(f"/ru/{tok}").status_code == 200
assert db.review_contact_by_token(tok)["status"] == "unsubscribed"
assert anon.get("/ru/nope", follow_redirects=False).status_code in (302, 303, 307)
db.add_review_contacts(bid, [{"name": "", "email": "c0@x.com"}], "ใหม่")                # เลิกรับแล้วเพิ่มซ้ำ = ไม่ปลุก
assert db.review_contact_by_token(tok)["status"] == "unsubscribed"
assert "/ru/" in M.SELF_DISALLOW
print("/ru/: หน้าเลิกรับ + คลิกเดียว + เพิ่มซ้ำไม่ปลุก OK")

# ---- หน้า /reviews + สิทธิ์ ----
cl = TestClient(M.app)
assert _blocked(cl.post(f"/brands/{bid}/reviews/contacts", data={"contacts": "z@z.com", "consent_source": "หน้าร้าน", "consent_ok": "1"},
               follow_redirects=False))
cl.post("/login", data={"email": "rev@test.com", "password": "pw123456"})
_tok(cl, f"/brands/{bid}/reviews")
page = cl.get(f"/brands/{bid}/reviews").text
assert "ขอรีวิวจากลูกค้า" in page and "c1@x.com" not in page and "c1•@x.com" in page and "ไม่เขียนหรือโพสต์รีวิวแทน" in page
r = cl.post(f"/brands/{bid}/reviews/contacts", data={"contacts": "new@z.com", "consent_source": "หน้าร้าน ๆ", "consent_ok": ""}, follow_redirects=False)
assert "msg=consent" in r.headers["location"]
r = cl.post(f"/brands/{bid}/reviews/contacts", data={"contacts": "new@z.com\nnew2@z.com", "consent_source": "ฟอร์มสมาชิกหน้าร้าน", "consent_ok": "1"}, follow_redirects=False)
assert "msg=added&n=2" in r.headers["location"]
new = [c for c in db.list_review_contacts(bid, "pending")]
assert {c["email"] for c in new} == {"new@z.com", "new2@z.com"} and new[0]["consent_source"] == "ฟอร์มสมาชิกหน้าร้าน" and new[0]["consent_at"]
assert "msg=badurl" in cl.post(f"/brands/{bid}/reviews/settings", data={"review_url": "https://evil.com/x"}, follow_redirects=False).headers["location"]
assert db.get_brand(bid)["review_url"] == "https://g.page/r/abc/review"
cl.post(f"/brands/{bid}/reviews/settings", data={"review_url": "https://g.page/r/abc/review", "auto": ""})
assert not db.get_brand(bid)["review_auto"]
r = cl.post(f"/brands/{bid}/reviews/send", follow_redirects=False)                # ไม่มี SMTP ในเทสต์ = ข้ามพร้อมเหตุผล
assert "msg=skip" in r.headers["location"]
assert "ยังไม่ได้ตั้งค่าอีเมลของระบบ" in cl.get(r.headers["location"]).text
_main = re.search(r"<main[\s\S]*?</main>", cl.get(f"/brands/{bid}/reviews?msg=skip&n=<b>evil</b>").text).group(0)
assert "evil" not in _main                                                                 # ข้อความใน URL ไม่ถูกแสดงในหน้า
cl.post(f"/brands/{bid}/reviews/contacts/{new[0]['id']}/delete")
assert not any(c["email"] == "new@z.com" for c in db.list_review_contacts(bid, limit=999))
# แบรนด์คนอื่นแตะไม่ได้
db.create_tenant("other@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "O")
c2 = TestClient(M.app)
c2.post("/login", data={"email": "other@test.com", "password": "pw123456"})
assert _blocked(c2.post(f"/brands/{bid}/reviews/contacts/{new[1]['id']}/delete", follow_redirects=False))
assert any(c["email"] == "new2@z.com" for c in db.list_review_contacts(bid, limit=999))
with db.get_conn() as cn:
    bid2 = cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"), (tid, "B2", "b2.com", db.now())).fetchone()["id"]
cl.post(f"/brands/{bid2}/reviews/contacts/{new[1]['id']}/delete")                  # ลบผ่านแบรนด์อื่นของตัวเองก็ไม่ได้
assert any(c["email"] == "new2@z.com" for c in db.list_review_contacts(bid, limit=999))
assert f"/brands/{bid}/reviews" in cl.get(f"/brands/{bid}").text
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    for url in (f"/brands/{bid}/reviews?lang={lg}", f"/ru/{tok}?lang={lg}"):
        html = cl.get(url).text if "/brands/" in url else anon.get(url).text
        m = re.search(r"<main[\s\S]*?</main>", html)
        body_ = m.group(0) if m else re.search(r"<body[\s\S]*?</body>", html).group(0)
        vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<pre[\s\S]*?</pre>|<[^>]+>", " ", body_)
        for data in ("ติ๊กรับข่าวสารตอนสั่งซื้อ", "ฟอร์มสมาชิกหน้าร้าน"):
            vis = vis.replace(data, "")
        left = re.findall(r"\S*[฀-๿]+\S*", vis.replace("เจอ.AI", "").replace("ไทย", ""))   # ชื่อภาษาในตัวเลือกภาษา
        assert not left, (lg, url, left[:8])
    for s in ("ส่งคำขอรีวิว 3 ฉบับ", "ส่งคำขอรีวิว 3 ฉบับ · ส่งไม่สำเร็จ 1", "ขอรีวิวจากลูกค้า", "ปิดการส่งอัตโนมัติไว้", "ครบเพดานของวันนี้แล้ว"):
        assert not re.search(r"[฀-๿]", I.tr(s, lg)), (lg, s, I.tr(s, lg))
print("หน้า /reviews: ต้องยืนยันยินยอม · ปิดบังอีเมล · ลบได้ · สิทธิ์ · ทุกภาษา OK")

# ---- ลูกค้าที่ทีมดูแลให้ (โหมดเอเจนซี): รายชื่อ/ความยินยอม/ส่ง/ลบ เป็นของเจ้าของ ทำเองได้ · ตั้งค่ายังล็อก ----
db.set_setting("agency_mode", "1")
page = cl.get(f"/brands/{bid}/reviews").text
assert 'action="/brands/%d/reviews/contacts"' % bid in page and 'action="/brands/%d/reviews/send"' % bid in page
assert 'action="/brands/%d/reviews/settings"' % bid not in page
r = cl.post(f"/brands/{bid}/reviews/contacts", data={"contacts": "m1@z.com", "consent_source": "ฟอร์มสมาชิกหน้าร้าน", "consent_ok": "1"}, follow_redirects=False)
assert "msg=added&n=1" in r.headers["location"]
assert "msg=consent" in cl.post(f"/brands/{bid}/reviews/contacts", data={"contacts": "m2@z.com", "consent_source": "หน้าร้าน ๆ"}, follow_redirects=False).headers["location"]
assert "msg=skip" in cl.post(f"/brands/{bid}/reviews/send", follow_redirects=False).headers["location"]
m1 = next(c for c in db.list_review_contacts(bid, limit=999) if c["email"] == "m1@z.com")
assert "msg=deleted" in cl.post(f"/brands/{bid}/reviews/contacts/{m1['id']}/delete", follow_redirects=False).headers["location"]
assert "managed=1" in cl.post(f"/brands/{bid}/reviews/settings", data={"review_url": "https://g.page/r/zz/review"}, follow_redirects=False).headers["location"]
assert db.get_brand(bid)["review_url"] == "https://g.page/r/abc/review"
db.set_setting("agency_mode", "0")
print("ลูกค้าที่ทีมดูแล: เพิ่มรายชื่อ/ส่ง/ลบเองได้ · ตั้งค่ายังล็อก OK")
print("review_requests_smoke OK")
