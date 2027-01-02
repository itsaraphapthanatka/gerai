"""ทดสอบชุดแบรนด์ (app/brand_kit.py) — เว็บลูกค้าเป็นตัวปลอม ไม่ยิงเน็ต
ดึงโลโก้/สี/ฟอนต์จากเว็บ · ไม่เอาสีเทา · ค่าจากเว็บที่หลุด HTML/CSS ได้ถูกตัดทิ้ง · ข้อความบนการ์ดมาจากแคปชันเท่านั้น
สลับแม่แบบ · ตัวอักษรอ่านออกบนสีหลัก · ดึงจากเว็บครั้งเดียวแล้วเก็บ · หน้าชุดแบรนด์ แก้/บันทึก/ดึงใหม่ · คนอื่นเข้าไม่ได้
Facebook โพสต์รูปไม่ได้ (เรนเดอร์ล้ม) → โพสต์ลิงก์แบบเดิม · Instagram ต้องมีรูป"""
import os, re, json, tempfile
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-kit-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["PUBLIC_BASE_URL"] = "https://jerai.net"
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.brand_kit as BK
import app.post_studio as PS
import app.social_connect as SC
import app.wp_client as W
import app.main as M

db.init_db()
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40

HOME = """<html><head>
<meta name="theme-color" content="#0B6E4F">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="stylesheet" href="/css/site.css">
<link rel="stylesheet" href="https://cdn.other.com/lib.css">
<link href="https://fonts.googleapis.com/css2?family=Prompt:wght@400;700&display=swap" rel="stylesheet">
<meta property="og:image" content="/img/shop-front.jpg">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"Acme","logo":{"@type":"ImageObject","url":"/img/acme-logo.png"}}]}</script>
<style>body{color:#333333;background:#ffffff} .btn{background:#F2A541}</style>
</head><body><img src="/img/hero.jpg" alt="ร้าน"></body></html>"""
CSS = ":root{--brand-primary:#0b6e4f;--accent-color:#f2a541;--gray:#888888} h1{color:#111;font-family:'Kanit',sans-serif}"
PAGES = {"https://acme.test": HOME, "https://acme.test/css/site.css": CSS,
         "https://acme.test/a": '<meta property="og:image" content="https://acme.test/img/post.jpg">'}
FETCHED = []


def fetch(u):
    FETCHED.append(u)
    assert "cdn.other.com" not in u, "ดึง CSS ของเว็บอื่น"
    return PAGES.get(u, "")


BK.FETCH_TEXT = fetch
BK.FETCH_BYTES = lambda u: PNG if u.startswith("https://acme.test/img/") else None

# ---------- ตรวจจากหน้าเว็บ ----------
kit = BK.detect("https://acme.test")
assert kit["logo"] == "https://acme.test/img/acme-logo.png" and kit["logo_from"] == "jsonld", kit
assert kit["primary"] == "#0b6e4f" and kit["accent"] == "#f2a541", kit
assert kit["font"] == "Prompt" and "#333333" not in kit["palette"] and "#888888" not in kit["palette"]
assert "https://acme.test/css/site.css" in FETCHED and not any("cdn.other.com" in u for u in FETCHED)
plain = BK.detect("x", fetch=lambda u: '<link rel="icon" href="/fav.png" sizes="16x16"><link rel="icon" href="/big.png" sizes="192x192">'
                  '<style>h1{font-family:"Segoe UI",Arial}</style>')
assert plain["logo"].endswith("/big.png") and plain["logo_from"] == "favicon"
assert plain["primary"] == BK.DEFAULT["primary"] and plain["font"] == "" and plain["palette"] == []
assert BK.detect("x", fetch=lambda u: "")["source"] == "default"
assert BK.find_logo('<img class="site-logo" src="/l.svg">', "https://a.test")[0] == "https://a.test/l.svg"
assert BK.find_font("", "p{font-family: var(--f), 'Mitr', serif}") == "Mitr"
print("ดึงจากเว็บ: โลโก้ JSON-LD · theme-color + ตัวแปร CSS · ไม่เอาสีเทา · Google Fonts · CSS เฉพาะของเว็บลูกค้า · ไม่เจอ = ค่ากลาง OK")

# ---------- กันค่าแปลก ๆ ----------
assert BK.safe_font("Kanit") == "Kanit" and BK.safe_font("x'</style><script>") == "" and BK.safe_font("a;b{}") == ""
assert BK.safe_src("https://a.test/l.png") and not BK.safe_src("https://a.test/x.png' onerror='alert(1)")
assert not BK.safe_src("javascript:alert(1)") and not BK.safe_src("https://a.test/a).png")
bad = {"logo": "https://x.test/l.png'><script>alert(1)</script>", "primary": "red;}", "accent": "#abc", "font": "x'</style>"}
c = BK.clean(bad)
assert c["logo"] == "" and c["primary"] == BK.DEFAULT["primary"] and c["accent"] == "#aabbcc" and c["font"] == "" and c["source"] == "manual"
h = BK.card_html({**BK.DEFAULT, "font": "x'</style><script>"}, "<b>Acme</b>", "https://acme.test",
                 {"title": "<script>alert(1)</script>", "bullets": ["<i>x</i>"]}, "list", "https://a.test/x.png' onerror='1", None)
assert "<script>" not in h and "onerror" not in h and "&lt;script&gt;" in h and "&lt;b&gt;Acme" in h
print("ค่าจากเว็บ/ฟอร์มที่หลุด HTML หรือ CSS ได้ถูกตัดทิ้ง · ข้อความบนการ์ด escape แล้ว OK")

# ---------- ข้อความ · แม่แบบ · สี ----------
cap = "✨ ร้านกาแฟใกล้ BTS อารีย์ เปิดกี่โมง?\n\n• เปิด 7 โมงทุกวัน\n- มีที่จอดรถ 5 คัน\n3) Wi-Fi ฟรี\n• ข้อที่สี่ไม่เอา\nอ่านต่อ https://acme.test/a #กาแฟ #อารีย์"
t = BK.card_text(cap)
assert t["title"] == "ร้านกาแฟใกล้ BTS อารีย์ เปิดกี่โมง?", t
assert t["bullets"] == ["เปิด 7 โมงทุกวัน", "มีที่จอดรถ 5 คัน", "Wi-Fi ฟรี"], t
assert all(w in cap for b in t["bullets"] for w in b.split()), "การ์ดแต่งข้อความเพิ่ม"
assert BK.card_text("", "คำถามสำรอง")["title"] == "คำถามสำรอง"
assert {BK.pick_template(i, True) for i in range(3)} == {"headline", "list", "photo"}
assert {BK.pick_template(i, False) for i in range(4)} == {"headline", "list"}
assert BK.text_on("#0b6e4f") == "#ffffff" and BK.text_on("#f2d541") == "#111111"
for tpl in ("headline", "list", "photo"):
    h = BK.card_html(kit, "Acme", "https://acme.test", t, tpl, "data:image/png;base64,AAAA", "data:image/png;base64,BBBB")
    assert f'data-template="{tpl}"' in h and "family=Prompt" in h and "acme.test" in h and "https://acme.test" not in h
assert 'data-template="headline"' in BK.card_html(kit, "Acme", "", t, "photo", None, None)     # ไม่มีรูป = ไม่ใช้แบบรูป
assert "<div class='wm'>Acme</div>" in BK.card_html(kit, "Acme", "", t, "headline", None, None)  # ไม่มีโลโก้ = ชื่อแบรนด์
assert BK.to_data_url("https://acme.test/img/x.png").startswith("data:image/png;base64,")
assert BK.to_data_url("https://elsewhere.test/x.png") is None
print("การ์ด: หัวข้อ + ข้อ ๆ จากแคปชัน ไม่แต่งเพิ่ม · สลับ 3 แบบ · ตัวอักษรอ่านออกบนสีหลัก · ไม่มีรูป/โลโก้ก็ยังทำได้ OK")

# ---------- เก็บครั้งเดียว + หน้าชุดแบรนด์ ----------
def tenant(email):
    tid = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(tid, "pro")
    return tid


def login(email, b):
    cl = TestClient(M.app, base_url="https://jerai.net")
    cl.post("/login", data={"email": email, "password": "pw123456"})
    cl.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', cl.get(f"/brands/{b}/partner").text).group(1)
    return cl


def brand(t, name, domain):
    with db.get_conn() as cn:
        return cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"),
                          (t, name, domain, "2026-12-01")).fetchone()[0]


tid = tenant("own@kit.test")
bid = brand(tid, "Acme Coffee", "acme.test/")
other_bid = brand(tenant("other@kit.test"), "Other", "")
FETCHED.clear()
k1 = BK.ensure(db.get_brand(bid))
assert k1["primary"] == "#0b6e4f" and FETCHED and json.loads(db.get_brand(bid)["brand_kit"])["source"] == "auto"
FETCHED.clear()
assert BK.ensure(db.get_brand(bid))["primary"] == "#0b6e4f" and not FETCHED                    # ครั้งต่อไปไม่ดึงเว็บซ้ำ

own, other = login("own@kit.test", bid), login("other@kit.test", other_bid)
h = own.get(f"/brands/{bid}/brand-kit").text
assert h.count("<iframe srcdoc=") == 3 and 'sandbox=""' in h and 'value="#0b6e4f"' in h and "Prompt" in h
assert "ไม่เจอโลโก้" not in h and "/img/acme-logo.png" in h
assert "/brands/%d/brand-kit" % bid in own.get(f"/brands/{bid}").text
r = other.get(f"/brands/{bid}/brand-kit", follow_redirects=False)
assert r.status_code == 303 and "iframe" not in r.text
assert "/login" in other.post(f"/brands/{bid}/brand-kit", data={"primary": "#ff0000"}, follow_redirects=False).headers["location"]
assert "/login" in other.post(f"/brands/{bid}/brand-kit/detect", follow_redirects=False).headers["location"]
assert BK.get(db.get_brand(bid))["primary"] == "#0b6e4f"

with db.get_conn() as cn:
    pid = cn.execute(db.q("INSERT INTO offsite_posts(brand_id,channel,question,text,link,status,due_at,created_at,image_url) "
                          "VALUES(?,?,?,?,?,?,?,?,?) RETURNING id"),
                     (bid, "facebook", "เปิดกี่โมง", cap, "https://acme.test/a", "ready", "2026-12-20", "2026-12-01",
                      "https://jerai.net/static/gen/posts/old.png")).fetchone()[0]
r = own.post(f"/brands/{bid}/brand-kit", data={"logo": "https://acme.test/img/new-logo.png", "primary": "#1D4ED8",
                                               "accent": "#facc15", "font": "Kanit"}, follow_redirects=False)
assert "msg=saved" in r.headers["location"]
k2 = BK.get(db.get_brand(bid))
assert (k2["primary"], k2["accent"], k2["font"], k2["logo"], k2["source"]) == ("#1d4ed8", "#facc15", "Kanit", "https://acme.test/img/new-logo.png", "manual")
assert db.get_offsite_post(pid)["image_url"] is None                                           # การ์ดเก่าถูกทิ้ง ทำใหม่ด้วยค่าใหม่
h = own.get(f"/brands/{bid}/brand-kit?msg=saved").text
assert "บันทึกแล้ว" in h and "ค่าที่ใช้อยู่ตอนนี้แก้เองแล้ว" in h and "เปิดกี่โมง?" in h          # ตัวอย่างใช้ข้อความโพสต์จริง
card = own.get(f"/brands/{bid}/offsite/{pid}/card")
assert card.status_code == 200 and "#1d4ed8" in card.text and "family=Kanit" in card.text and "new-logo.png" in card.text
assert "sandbox=''" in card.text and "<script>alert" not in card.text
assert f'data-template=&quot;{BK.pick_template(pid, True)}&quot;' in card.text
if BK.pick_template(pid, True) == "photo":
    assert "https://acme.test/img/post.jpg" in card.text                                        # รูปจริงจากหน้าที่โพสต์ลิงก์ไป
assert other.get(f"/brands/{bid}/offsite/{pid}/card").status_code == 404
assert "msg=detected" in own.post(f"/brands/{bid}/brand-kit/detect", follow_redirects=False).headers["location"]
assert BK.get(db.get_brand(bid))["source"] == "default"                                         # ล้างแล้ว รอดึงใหม่
assert BK.ensure(db.get_brand(bid))["primary"] == "#0b6e4f"
assert BK.post_photo(db.get_brand(bid), {"link": "https://acme.test/a"}) == "https://acme.test/img/post.jpg"
PAGES["https://news.other.test/x"] = '<meta property="og:image" content="https://news.other.test/big.jpg">'
assert BK.post_photo(db.get_brand(bid), {"link": "https://news.other.test/x"}) == "https://acme.test/img/shop-front.jpg"  # เว็บคนอื่น = ใช้รูปหน้าแรกของแบรนด์
print("หน้าชุดแบรนด์: ดึงจากเว็บครั้งเดียวแล้วเก็บ · ตัวอย่าง 3 แบบ · บันทึก = ทิ้งการ์ดเก่า · ดึงใหม่ได้ · คนอื่นเข้า/แก้ไม่ได้ OK")

# ---------- เรนเดอร์จริงผ่าน post_studio + ช่องทางโพสต์ ----------
SEEN = []
PS.RENDER = lambda html: SEEN.append(html) or b"\x89PNG fake"
png, tpl = BK.render_card(db.get_brand(bid), db.get_offsite_post(pid))
assert png.startswith(b"\x89PNG") and tpl in BK.TEMPLATES and "data:image/png;base64," in SEEN[-1]
assert "https://acme.test/img" not in SEEN[-1]                                                  # รูปฝังในไฟล์ เครื่องเรนเดอร์ไม่ต้องไปดึงเว็บลูกค้า

CALLS = []


def fake(method, url, **kw):
    CALLS.append(url)
    if url.endswith("/111/feed"):
        return 200, {"id": "111_9"}
    if url.endswith("/111_9"):
        return 200, {"permalink_url": "https://www.facebook.com/p/9"}
    raise AssertionError(url)


SC._req = fake
db.save_brand_channel(bid, "facebook", "111", "Acme Page", W.encrypt("TOK"), None, "owner:x")


def boom(html):
    raise RuntimeError("gotenberg down")


PS.RENDER = boom
post = db.get_offsite_post(pid)
assert SC.publish(post, db.get_brand(bid)) == "https://www.facebook.com/p/9"
assert any(u.endswith("/111/feed") for u in CALLS) and not any("/photos" in u for u in CALLS)
db.save_brand_channel(bid, "instagram", "999", "acme.ig", W.encrypt("TOK"), None, "owner:x")
try:
    SC.publish({**dict(post), "channel": "instagram"}, db.get_brand(bid))
    raise AssertionError("Instagram ไม่มีรูปต้องไม่โพสต์")
except RuntimeError:
    pass
print("ทำรูปไม่ได้: Facebook โพสต์ลิงก์แบบเดิม · Instagram ไม่โพสต์ (ต้องมีรูป) OK")
print("ALL OK")
