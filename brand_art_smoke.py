"""ทดสอบคลังภาพแบรนด์ (app/brand_art.py) — OpenAI และเว็บลูกค้าเป็นตัวปลอม ไม่ยิงเน็ต ไม่เสียเงิน
ดึงรูปจากเว็บตัวเอง · สั่งสร้างได้เฉพาะทีมงาน · เพดานเงิน · คีย์เสียหยุดทั้งชุด · ใช้เฉพาะภาพอนุมัติ · ไม่ซ้ำติดกัน · ข้อความไม่แต่งเพิ่ม"""
import os, re, io, json, base64, tempfile
from pathlib import Path
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-art-"), "smoke.db")
os.environ.update(LITELLM_BASE_URL="", AI_BASE_URL="http://127.0.0.1:9", PUBLIC_BASE_URL="https://jerai.net")
os.environ.pop("OPENAI_IMAGE_API_KEY", None)
import bcrypt
from PIL import Image
from fastapi.testclient import TestClient
import app.db as db
import app.brand_kit as BK
import app.brand_art as BA
import app.brand_art_check as CK
import app.post_studio as PS
import app.social_connect as SC
import app.main as M

db.init_db()
BA.DIR, BA.SYNC = Path(tempfile.mkdtemp(prefix="geo-artf-")), True


def pic(w=1200, h=900, c=(20, 60, 70), mode="RGB", fmt="JPEG"):
    b = io.BytesIO()
    Image.new(mode, (w, h), c).save(b, fmt)
    return b.getvalue()


SITE = {"https://cafe.test": '<meta property="og:image" content="/front.jpg"><a href="/shop/beans">เมล็ด</a><a href="https://other.test/x">x</a><a href="/f.pdf">p</a>'
                             '<img src="/logo.png" alt="logo"><img src="/small.jpg"><img src="/front-copy.jpg"><img src="data:image/png;base64,xx">',
        "https://cafe.test/shop/beans": '<img src="/_next/image?url=%2Fbag.jpg&w=640" alt="ถุงเมล็ดกาแฟ"><img src="/api/media/9/raw?v=1&amp;w=640" alt="แก้ว">'}
SEEN = []
BK.FETCH_TEXT = lambda u: (SEEN.append(u), SITE.get(u.rstrip("/"), ""))[1]


def photo(u):
    if "small" in u:
        return pic(300, 200)
    return pic(c={"bag": (200, 30, 30), "raw": (240, 240, 90)}.get(next((k for k in ("bag", "raw") if k in u), ""), (20, 60, 70)))


BK.FETCH_BYTES = photo


def tenant(email, admin=0):
    t = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(t, "pro")
    with db.get_conn() as c:
        c.execute(db.q("UPDATE tenants SET is_admin=? WHERE id=?"), (admin, t))
    return t


def brand(t, name, domain):
    with db.get_conn() as c:
        return c.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"), (t, name, domain, "2026-12-01")).fetchone()["id"]


def login(email):
    cl = TestClient(M.app, base_url="https://jerai.net")
    cl.post("/login", data={"email": email, "password": "pw123456"})
    return cl


def csrf(cl, b):
    cl.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', cl.get(f"/brands/{b}/brand-kit").text).group(1)
    return cl


adm_t, own_t, oth_t = tenant("adm@art.test", 1), tenant("own@art.test"), tenant("oth@art.test")
bid, obid = brand(own_t, "Cafe Test", "cafe.test"), brand(oth_t, "Other", "")
adm, own, oth = csrf(login("adm@art.test"), bid), csrf(login("own@art.test"), bid), csrf(login("oth@art.test"), obid)
go = lambda cl, path, **d: cl.post(f"/brands/{bid}{path}", data=d, follow_redirects=False).headers["location"]

# ---------- รูปต้นทาง ----------
for cl in (own, oth):                                                       # ไม่ใช่ทีมงาน = สั่งไม่ได้
    assert go(cl, "/art/pull") == "/login" and go(cl, "/art/make", subject="product") == "/login"
assert go(adm, "/art/pull").endswith("msg=pulled")
src = BA.rows(bid, "source")
assert {s["origin"] for s in src} == {"https://cafe.test/front.jpg", "https://cafe.test/bag.jpg", "https://cafe.test/api/media/9/raw?v=1&w=1600"}, [s["origin"] for s in src]
assert not any("other.test" in u or u.endswith(".pdf") for u in SEEN)
bag = next(s for s in src if "bag" in s["origin"])
assert bag["name"] == "ถุงเมล็ดกาแฟ" and bag["page_url"] == "https://cafe.test/shop/beans"
assert go(adm, "/art/pull").endswith("msg=nopull")                           # ไม่ดึงซ้ำ
up = lambda raw: adm.post(f"/brands/{bid}/art/upload", files=[("photos", ("x.jpg", raw, "image/jpeg"))], follow_redirects=False).headers["location"]
assert up(b"<svg onload=alert(1)>").endswith("badfile") and up(pic(400, 300)).endswith("badfile")
assert up(pic(1000, 1000, (0, 0, 0, 0), "RGBA", "PNG")).endswith("uploaded")
u = BA.rows(bid, "source")[-1]
assert Image.open(BA.DIR / u["file"]).getpixel((5, 5))[0] > 250              # พื้นใส → ขาว
adm.post(f"/brands/{bid}/art/{u['id']}/crop")
assert Image.open(BA.DIR / BA.get(u["id"])["file"]).size == (1000, 720)
adm.post(f"/brands/{bid}/art/{u['id']}/remove")
assert len(BA.rows(bid, "source")) == 3
print("รูปต้นทาง: เฉพาะเว็บแบรนด์ · แกะลิงก์ย่อรูป · ไม่เอาโลโก้/รูปเล็ก · ไม่ซ้ำ · ไฟล์ปลอมไม่รับ · เฉพาะทีมงาน OK")

# ---------- สั่งสร้าง ----------
CALLS = []


def fake(ep, body):
    CALLS.append((ep, body))
    c = (230, 240, 240) if "window light" in body["prompt"] else (5, 40, 50)
    return 200, {"data": [{"b64_json": base64.b64encode(pic(1088, 1360, c, fmt="PNG")).decode()}],
                 "usage": {"input_tokens_details": {"text_tokens": 400, "image_tokens": 1000}, "output_tokens": 1600}}


# ตัวตรวจภาพ (app/brand_art_check.py) — ปลอม
CHK, SAY = [], [{}]


def fake_check(body):
    CHK.append(body)
    if SAY[0] is None:
        return 500, {}
    d = {"seen": "x", **{k: "ok" for k in CK.POINTS}, "note_th": "", **SAY[0]}
    return 200, {"output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": json.dumps(d)}]}], "usage": {"input_tokens": 3000, "output_tokens": 400}}


CK.POST = fake_check
BA.POST = fake
assert go(adm, "/art/make", src=bag["id"], rights="1").endswith("nosubject")
assert go(adm, "/art/make", src=bag["id"], subject="product").endswith("norights")
assert go(adm, "/art/make", src=bag["id"], rights="1", subject="product").endswith("nokey") and not CALLS
r = adm.post("/admin/settings/art", data={"ai_key_openai_image": "sk-test-SECRETSECRET99", "art_budget_usd": "0.3"})
assert r.status_code == 200 and "SECRETSECRET" not in r.text and BA.budget() == .3
assert own.post("/admin/settings/art", data={"art_budget_usd": "99"}, follow_redirects=False).headers["location"] == "/login" and BA.budget() == .3
assert go(adm, "/art/make", src=bag["id"], rights="1", subject="product").endswith("budget") and not CALLS
db.set_setting("art_budget_usd", "3")
assert go(adm, "/art/make", src=bag["id"], rights="1", subject="product", brief="กาแฟคั่วสด").endswith("making")
assert sorted(ep for ep, _ in CALLS) == ["edits"] * 3 + ["generations"] * 3
e = next(b for ep, b in CALLS if ep == "edits")
assert e["size"] == "1088x1360" and e["images"][0]["image_url"].startswith("data:image/jpeg") and "กาแฟคั่วสด" in e["prompt"] and "Do not add any text" in e["prompt"]
assert all("{" not in b["prompt"] for _, b in CALLS)
rv = BA.rows(bid, "review")
assert len(rv) == 6 and all(abs(a["cost_usd"] - .068) < 1e-6 for a in rv) and abs(BA.spent(bid) - .408) < 1e-6
assert next(a for a in rv if a["recipe"] == "b_light")["tone"] == "light" and next(a for a in rv if a["recipe"] == "p_studio")["tone"] == "dark"
n = len(CALLS)
assert go(adm, "/art/make", src=bag["id"], rights="1", subject="product").endswith("nothing") and len(CALLS) == n       # กดซ้ำไม่จ่ายซ้ำ
assert {k for k, _ in BA.plan(bid, [src[0]["id"]], "place")} == {"s_light", "s_use", "s_model"}
print("สร้าง: ต้องยืนยันสิทธิ์ + มีคีย์ + อยู่ในวงเงิน · 3 แนว + 3 พื้นหลัง · นับเงินจริง · กดซ้ำไม่จ่ายซ้ำ · คีย์ไม่โผล่ในหน้า OK")

# ---------- AI เทียบกับรูปจริง ----------
assert sorted(len(b["input"][0]["content"]) for b in CHK) == [2, 2, 2, 3, 3, 3] and not any(b["store"] for b in CHK)      # มีรูปจริง = ส่งคู่ · พื้นหลัง = ภาพเดียว
assert all(CK.view(a["check_json"])["state"] == "ok" for a in rv) and "AI ไม่พบจุดที่ต่าง" in own.get(f"/brands/{bid}/art").text
x = next(a for a in rv if a["recipe"] == "p_life")
with db.get_conn() as c:
    c.execute(db.q("UPDATE brand_art SET check_json=NULL WHERE id=?"), (x["id"],))
assert own.post(f"/brands/{bid}/art/check", follow_redirects=False).headers["location"] == "/login"
n, SAY[0] = len(CHK), None
assert go(adm, "/art/check").endswith("nocheck") and CK.view(BA.get(x["id"])["check_json"]) is None                        # ตรวจล้ม = ไม่มีผล ไม่ใช่ผ่าน
SAY[0] = {"text": "different", "note_th": "ชื่อบนถุงสะกดผิด <b>"}
assert go(adm, "/art/check").endswith("checked") and len(CHK) == n + 2
a = BA.get(x["id"])
assert a["status"] == "review" and CK.view(a["check_json"]) == {"state": "look", "points": [CK.POINTS["text"]], "note": "ชื่อบนถุงสะกดผิด <b>"}   # เตือนเฉย ๆ ไม่ตัดทิ้งเอง
h = own.get(f"/brands/{bid}/art").text
assert "AI พบจุดที่ควรดู" in h and "สะกดผิด &lt;b&gt;" in h and "สะกดผิด" not in own.get(f"/brands/{bid}/art?lang=en").text
own.get(f"/brands/{bid}/art?lang=th")
SAY[0] = {}
assert go(adm, "/art/check").endswith("checked") and len(CHK) == n + 2                                                      # ตรวจแล้วไม่จ่ายซ้ำ
assert CK.view("{}") is None and CK.view(json.dumps({**{k: "ok" for k in CK.POINTS}, "count": "unsure"}))["state"] == "unsure"
print("AI ตรวจภาพ: เทียบคู่กับรูปจริง · เตือนแต่ไม่ตัดสินแทนคน · ล้ม = ไม่มีผล · นับเงิน · ไม่ตรวจซ้ำ OK")

# ---------- ล้มเหลว ----------
b2 = brand(own_t, "B2", "")
BA.POST, CALLS[:] = (lambda ep, b: (CALLS.append(ep), (401, {"error": {"code": "invalid_api_key"}}))[1]), []
BA.WORKERS = 1
assert BA.order(db.get_brand(b2), BA.plan(b2, [], "product"), "t") == ""
assert len(CALLS) == 1 and len(BA.rows(b2, "failed")) == 3 and BA.spent(b2) == 0                    # คีย์เสีย = หยุดทั้งชุด


def boom(ep, b):
    raise TimeoutError("x")


BA.POST = boom
f = BA.rows(b2, "failed")[0]
adm.post(f"/brands/{b2}/art/{f['id']}/again")
assert BA.get(f["id"])["status"] == "removed" and BA.spent(b2) == BA.EST_USD                         # หมดเวลา = อาจถูกคิดเงินแล้ว นับไว้
a = BA._add(b2, "b_form", "making")
with db.get_conn() as c:
    c.execute(db.q("UPDATE brand_art SET created_at='2026-01-01T00:00:00' WHERE id=?"), (a,))
half = BA._add(b2, "b_form", "making", file="x.jpg", cost_usd=.06)
with db.get_conn() as c:
    c.execute(db.q("UPDATE brand_art SET created_at='2026-01-01T00:00:00' WHERE id=?"), (half,))
BA.sweep(b2)
assert BA.get(a)["status"] == "failed" and BA.get(half)["status"] == "review" and BA.get(half)["cost_usd"] == .06           # ภาพเสร็จแล้ว ค้างแค่ขั้นตรวจ = ไม่ทิ้ง
BA.POST = fake
print("ล้มเหลว: คีย์เสียหยุดทั้งชุด · หมดเวลานับเงินไว้ · งานค้างถูกเก็บกวาด OK")

# ---------- ข้อความ + แบบ ----------
cap = "เลือกเมล็ดกาแฟอย่างไรให้เหมาะกับคุณ?\nเริ่มจากระดับการคั่วและวิธีชงที่ใช้ประจำ\n- คั่วอ่อน หอมผลไม้\n- คั่วกลาง กลมกล่อม\n- ราคาเริ่มต้น 250 บาทต่อถุง\nhttps://cafe.test/shop/beans #กาแฟ"
t = BA.art_text(cap)
assert t["sub"] == "เริ่มจากระดับการคั่วและวิธีชงที่ใช้ประจำ" and len(t["bullets"]) == 3
assert t["price"] == {"label": "ราคาเริ่มต้น", "num": "250", "unit": "บาทต่อถุง"}
assert BA.layouts(t) == ["promo", "checklist", "qa", "points", "launch", "statement"] or BA.layouts(t)[:4] == ["promo", "checklist", "qa", "points"]
assert BA.art_text("กาแฟ 250 แก้วต่อวัน\nเปิด 8.00 น.")["price"] is None                            # ตัวเลขที่ไม่ใช่ราคา ไม่ขึ้นเป็นราคา
for cap_ in (cap, "ร้านเปิดแล้ว", "", "หัวข้อ\n- ก\n- ข"):
    for sp in ("top", "bottom", "left"):
        assert sp in BA.LAYOUTS[BA.layout_for(BA.art_text(cap_, "ถาม"), sp)]
kit = BK.get(db.get_brand(bid))
words = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<style>.*?</style>", "", h, flags=re.S))).strip()
for lay, rec in (("promo", "p_studio"), ("points", "p_detail"), ("checklist", "b_form"), ("qa", "b_light"), ("launch", "s_use"), ("statement", "s_model")):
    for tone in ("dark", "light"):
        h = BA.card_html(kit, "<b>Cafe</b>", "cafe.test", t, lay, rec, tone, "/x.jpg")
        left = words(h).replace("&lt;b&gt;Cafe&lt;/b&gt;", "").replace("\u00a0", " ")
        for known in (t["title"], t["sub"], *t["bullets"], "ราคาเริ่มต้น", "250", "บาทต่อถุง", "cafe.test", BA.RECIPES[rec][3]):
            left = left.replace(known, "")
        assert not left.strip() and "<b>Cafe" not in h, (lay, left)                                   # ไม่มีข้อความที่ไม่ได้มาจากแคปชัน
assert "สิ่งของในภาพไม่รวม" in BA.card_html(kit, "C", "", t, "launch", "s_use", "dark", "/x.jpg")
assert BA.logo_kind("data:image/png;base64," + base64.b64encode(pic(200, 80, (0, 40, 50, 255), "RGBA", "PNG")).decode()) == "box"
print("การ์ด 6 แบบ: ข้อความจากแคปชันเท่านั้น · ราคาต้องเป็นราคาจริง · ภาพจัดฉากมีข้อความกำกับ · escape OK")

# ---------- อนุมัติ + ใช้กับโพสต์ ----------
def post(text=cap, link="https://cafe.test", ch="facebook"):
    return db.add_offsite_post(bid, ch, "ถาม", text, link, "llm", "2026-12-20")


p1 = post()
pg = lambda i: db.get_offsite_post(i)
old = own.get(f"/brands/{bid}/offsite/{p1}/card").text
assert "/static/gen/art/" not in old and pg(p1)["art_id"] is None                                   # ยังไม่อนุมัติ = การ์ดเดิม
A = {a["recipe"]: a["id"] for a in rv}
assert go(oth, f"/art/{A['b_form']}/approve") == "/login" and BA.get(A["b_form"])["status"] == "review"
assert go(own, f"/art/{A['b_form']}/again") == "/login"
with db.get_conn() as c:
    ob = c.execute(db.q("SELECT COUNT(*) AS n FROM brand_art WHERE brand_id=? AND status='approved'"), (bid,)).fetchone()["n"]
assert ob == 0
for k in ("b_form", "p_studio", "p_detail"):
    go(own, f"/art/{A[k]}/approve")
assert go(adm, f"/art/{BA.rows(b2)[0]['id']}/approve") == "/login"                                   # ภาพของแบรนด์อื่น
h = own.get(f"/brands/{bid}/offsite/{p1}/card").text
assert "/static/gen/art/" in h and "height:1350px" in h
ids = [p1] + [post(f"โพสต์ที่ {i} ของร้าน") for i in range(6)]
B = db.get_brand(bid)
used = [BA.assign(B, pg(i))["id"] for i in ids]
assert all(x != y for x, y in zip(used, used[1:])) and max(used.count(x) for x in used) - min(used.count(x) for x in set(used)) <= 1, used
assert BA.assign(B, pg(p1))["id"] == used[0]                                                         # ตัวอย่างที่ดู = ภาพที่โพสต์
pm = post("เมล็ดใหม่", "https://www.cafe.test/shop/beans/?utm=1")
assert BA.assign(B, pg(pm))["source_id"] == bag["id"]                                                # ลิงก์ไปหน้าสินค้าไหน ใช้รูปสินค้านั้น
was = pg(p1)["art_id"]
own.post(f"/brands/{bid}/offsite/{p1}/art")
assert pg(p1)["art_id"] not in (None, was)
R = []
PS.render_png, real = (lambda html, w=1080, h=1080: R.append((html, w, h)) or b"\x89PNG"), PS.render_png
PS.GEN_DIR = Path(tempfile.mkdtemp())
SC.ensure_image(pg(p1), B)
assert R[-1][1:] == (1080, 1350) and "data:image/jpeg;base64," in R[-1][0] and "/static/gen/art/" not in R[-1][0]
g = post(ch="gbp")
SC.ensure_image(pg(g), B)
assert R[-1][1:] == (1080, 1080) and pg(g)["image_url"]
gone = pg(g)["art_id"]
go(own, f"/art/{gone}/reject")
assert pg(g)["art_id"] is None and pg(g)["image_url"] is None and BA.assign(B, pg(g))["id"] != gone   # เลิกใช้ภาพ = โพสต์ที่ยังไม่โพสต์เลือกใหม่
for a in BA.rows(bid, "approved"):
    go(own, f"/art/{a['id']}/reject")
SC.ensure_image(pg(ids[-1]), B)
assert R[-1][1:] == (1080, 1080) and "/static" not in R[-1][0]
print("โพสต์: เฉพาะภาพอนุมัติ · ไม่ซ้ำติดกัน · ตรงหน้าสินค้า · เปลี่ยนภาพได้ · 4:5 และ 1:1 · เลิกใช้แล้วเลือกใหม่ · หมดคลังใช้การ์ดเดิม OK")

# ---------- หน้า ----------
for lg in ("th", "en", "zh", "ja", "ko"):
    for cl in (adm, own):
        x = cl.get(f"/brands/{bid}/art", params={"msg": "budget"}, headers={"accept-language": lg}, cookies={"lang": lg})
        assert x.status_code == 200
assert "สร้างภาพใหม่" in adm.get(f"/brands/{bid}/art").text and "art/make" not in own.get(f"/brands/{bid}/art").text
assert "ถุงเมล็ดกาแฟ" not in oth.get(f"/brands/{bid}/art").text
k = BK.clean({"logo_dark": "https://a.test/w.png"})
assert k["logo_dark"] == "https://a.test/w.png" and BK.clean({"logo_dark": "https://a.test/'x"})["logo_dark"] == ""
print("หน้าคลังภาพ: ทีมงานสร้าง · เจ้าของอนุมัติ · คนอื่นไม่เห็น · ครบ 5 ภาษา OK")
print("ALL OK")
