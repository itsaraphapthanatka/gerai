"""ทดสอบอนุมัติโพสต์อัตโนมัติ (app/post_auto.py) — ไม่ยิงเน็ต
เปิดได้เมื่อครบเงื่อนไขและยินยอม · ผ่านทุกข้อ = อนุมัติเอง แจ้งล่วงหน้า เว้นระยะ · ไม่ผ่าน = รอคนพร้อมเหตุผล
ตรวจซ้ำก่อนโพสต์ · คนยกเลิก = ไม่อนุมัติซ้ำ ครบ 2 ครั้งปิดเอง · เปลี่ยน/ยกเลิกเพจ = ปิด · สิทธิ์ · ทุกภาษา"""
import os, re, json, tempfile, datetime as dt
from pathlib import Path
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-pa-"), "smoke.db")
os.environ.update(LITELLM_BASE_URL="", AI_BASE_URL="http://127.0.0.1:9", PUBLIC_BASE_URL="https://jerai.net")
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.brand_art as BA
import app.brand_kit as BK
import app.post_auto as PA
import app.post_studio as PS
import app.social_connect as SC
import app.main as M

db.init_db()
BA.DIR = Path(tempfile.mkdtemp(prefix="geo-paf-"))
BK.FETCH_TEXT, BK.FETCH_BYTES = (lambda u: ""), (lambda u: None)
RENDER_OK, LINKS = [True], []


def render(html):
    if not RENDER_OK[0]:
        raise RuntimeError("gotenberg down")
    return b"\x89PNG fake"


PS.RENDER = render
PA.LINK_OK = lambda u: LINKS.append(u) or "dead" not in u
OUT = []
SC._fb_publish = lambda conn, text, link, image_url=None: OUT.append((text, image_url)) or f"https://www.facebook.com/acme/posts/{len(OUT)}"


def tenant(email, admin=0):
    t = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(t, "pro")
    with db.get_conn() as c:
        c.execute(db.q("UPDATE tenants SET is_admin=? WHERE id=?"), (admin, t))
    return t


def login(email):
    c = TestClient(M.app, base_url="https://jerai.net", follow_redirects=False)
    c.post("/login", data={"email": email, "password": "pw123456"})
    return c


def go(c, url, **data):
    if "x-csrf-token" not in c.headers:
        m = re.search(r'name="csrf_token" value="([^"]+)"', c.get(f"/brands/{bid}/partner").text)
        if m:
            c.headers["x-csrf-token"] = m.group(1)
    return c.post(f"/brands/{bid}{url}", data=data).headers.get("location", "")


t_own, t_adm = tenant("own@pa.test"), tenant("adm@pa.test", 1)
tenant("x@pa.test")
with db.get_conn() as c:
    bid = c.execute(db.q("INSERT INTO brands(tenant_id,name,domain,facts,competitors,created_at) VALUES(?,?,?,?,?,?) RETURNING id"),
                    (t_own, "Acme", "acme.co.th", "โกดังให้เช่า 982 ตร.ม. ค่าเช่า 196,400 บาท/เดือน", "rivalhub.com", "2026-12-01")).fetchone()["id"]
own, adm, other = login("own@pa.test"), login("adm@pa.test"), login("x@pa.test")
LINK = "https://acme.co.th/w/1"
NOW = dt.datetime.now().replace(microsecond=0)
iso = lambda d: d.isoformat(timespec="seconds")
TEXTS = iter(["โกดังพร้อมออฟฟิศในตัว เหมาะกับธุรกิจขนส่งที่ต้องการทั้งพื้นที่เก็บของและที่ทำงานในหลังเดียว",
              "ก่อนเช่าโกดังควรดูทางเข้าออกของรถบรรทุกก่อน ถนนหน้าโครงการกว้างแค่ไหน กลับรถได้หรือไม่",
              "พื้นรับน้ำหนักสำคัญกว่าที่คิด ถ้าวางชั้นสูงหลายระดับ ต้องถามสเปกพื้นให้ชัดตั้งแต่วันแรก",
              "ย้ายคลังสินค้าอย่างไรไม่ให้งานสะดุด แบ่งของเป็นรอบ ย้ายสินค้าหมุนช้าก่อน แล้วค่อยย้ายส่วนที่เหลือ",
              "สัญญาเช่าโกดังมีจุดที่คนมักลืมอ่าน ทั้งค่าส่วนกลาง เงินประกัน และเงื่อนไขการต่อสัญญา",
              "ทำเลใกล้ทางด่วนช่วยลดเวลาขนส่งได้จริงไหม ลองเทียบเส้นทางรถของคุณในชั่วโมงเร่งด่วนดู",
              "แสงธรรมชาติในโกดังช่วยให้ทีมหยิบของสบายตาขึ้น ลองดูหลังคาโปร่งแสงและช่องระบายอากาศ",
              "ระบบดับเพลิงในคลังสินค้าต้องมีอะไรบ้าง เริ่มจากถังดับเพลิง ทางหนีไฟ และป้ายที่มองเห็นง่าย"])


def post(text=None, link=LINK, source="llm", due=None, raw=False):
    text = text if raw else f"{text or next(TEXTS)}\n{link}"
    return db.add_offsite_post(bid, "facebook", "เช่าโกดังที่ไหนดี", text, link, source, due or iso(NOW + dt.timedelta(days=5)))


get = db.get_offsite_post
notes = lambda t: [n["message"] for n in db.list_notifications(t)]


def art(n):
    f = f"{bid}-{n}.jpg"
    (BA.DIR / f).write_bytes(b"x")
    with db.get_conn() as c:
        return c.execute(db.q("INSERT INTO brand_art(brand_id,recipe,file,status,tone,created_at) VALUES(?,?,?,?,?,?) RETURNING id"),
                         (bid, "s_light", f, "approved", "dark", db.now())).fetchone()["id"]


# ---- เงื่อนไขก่อนเปิด ----
st = lambda: PA.status(db.get_brand(bid))
assert not st()["ready"] and not st()["connected"]
db.save_brand_channel(bid, "facebook", "111", "Acme Page", M.wp_client.encrypt("T"), None, "owner:x")
arts = [art(i) for i in range(2)]
for i in range(3):
    p = post(f"โพสต์ที่คนอนุมัติ เรื่องที่ {i} " + "กขค"[i] * 40)
    db.approve_offsite_post(p, "facebook", "owner:own@pa.test")
    with db.get_conn() as c:
        c.execute(db.q("UPDATE offsite_posts SET due_at=? WHERE id=?"), (iso(NOW - dt.timedelta(days=9 - i)), p))
    assert not st()["ready"]
assert SC.publish_due(NOW) == {"posted": 3, "failed": 0} and len(OUT) == 3
with db.get_conn() as c:
    c.execute(db.q("UPDATE offsite_posts SET posted_at=? WHERE brand_id=?"), (iso(NOW - dt.timedelta(days=9)), bid))
assert st()["posts"] == 3 and not st()["ready"]                                    # ภาพอนุมัติยังไม่ครบ
assert go(own, "/offsite-auto", on="1", consent="1").endswith("msg=autonotyet#auto") and not PA.conf(db.get_brand(bid))
arts.append(art(2))
assert st()["ready"]
assert go(own, "/offsite-auto", on="1").endswith("msg=autoconsent#auto")
assert go(other, "/offsite-auto", on="1", consent="1") in ("", "/login") and not PA.conf(db.get_brand(bid))
p1 = post()
assert PA.sweep(NOW) == {"approved": 0, "held": 0} and get(p1)["status"] == "ready"   # ยังไม่เปิด = ไม่แตะ
assert go(adm, "/offsite-auto", on="1", consent="1").endswith("msg=autoon#auto")
assert PA.conf(db.get_brand(bid))["by"] == "staff:adm@pa.test" and any("ทีมงานเปิดอนุมัติ" in m for m in notes(t_own))
print("เปิดได้เมื่อ: เชื่อมเพจ · คนอนุมัติออกจริง 3 โพสต์ · ภาพ 3 ภาพ · ยินยอม · เจ้าของ/ทีมงานเท่านั้น OK")

# ---- ผ่านทุกข้อ = อนุมัติเอง ----
near = post(due=iso(NOW - dt.timedelta(days=1)))                                    # เลยกำหนดแล้ว → ต้องเลื่อนให้มีเวลายกเลิก
r = PA.sweep(NOW)
assert r == {"approved": 2, "held": 0}, (r, get(p1)["auto_hold"], get(near)["auto_hold"])
a, b = get(p1), get(near)
assert a["status"] == b["status"] == "approved" and a["approved_by"] == "auto" and a["art_id"] and LINK in LINKS
da, dn = (dt.datetime.fromisoformat(x["due_at"]) for x in (a, b))
assert min(da, dn) >= NOW + PA.NOTICE and abs((da.date() - dn.date()).days) >= 2, (da, dn)
assert sum("ระบบอนุมัติ 2 โพสต์" in m for m in notes(t_own)) == 1 and sum("ระบบอนุมัติ 2 โพสต์" in m for m in notes(t_adm)) == 1
assert PA.sweep(NOW) == {"approved": 0, "held": 0}
h = own.get(f"/brands/{bid}/offsite").text
assert "ระบบอนุมัติ" in h and "เปิดอยู่" in h and "ดูข้อความ" in h
print("อนุมัติเอง: แจ้งล่วงหน้า ≥ 24 ชม. · ห่างกัน ≥ 2 วัน · แจ้งครั้งเดียว OK")

# ---- ไม่ผ่าน = รอคน ----
bad = {post(source="template"): "template", post("ค่าเช่าพิเศษเพียง 99,000 บาทต่อเดือน สำหรับโกดังพร้อมออฟฟิศหลังนี้"): "numbers",
       post("โกดังของเราดีกว่า Rivalhub ทุกด้าน ทั้งทำเลและพื้นที่ใช้สอย"): "competitor",
       post("โกดังที่ดีที่สุดในย่านนี้ เหมาะกับทุกธุรกิจที่กำลังขยายตัว"): "claim",
       post("อ่านรายละเอียดโกดังและแบบแปลนทั้งหมดได้ที่หน้าเว็บของเรา", link="https://acme.co.th/dead"): "dead",
       post("อ่านรายละเอียดเพิ่มที่ https://evil.test/x และดูแบบแปลนโกดังทั้งหมด"): "site",
       post(get(p1)["text"], raw=True): "same"}
n0 = len(notes(t_own))
for _ in range(3):
    PA.sweep(NOW)
for pid, why in bad.items():
    assert get(pid)["status"] == "ready" and why in get(pid)["auto_hold"].split(","), (why, get(pid)["auto_hold"])
assert sum("ไม่กล้าอนุมัติเอง" in m for m in notes(t_own)) == 2 and len(notes(t_own)) == n0 + 2, notes(t_own)   # รอบละไม่เกิน 5 · ไม่แจ้งซ้ำ
n0 = len(notes(t_own)); PA.sweep(NOW + dt.timedelta(hours=7)); PA.sweep(NOW + dt.timedelta(hours=7))
assert len(notes(t_own)) == n0
assert "มีตัวเลขที่ไม่พบในข้อมูลแบรนด์" in own.get(f"/brands/{bid}/offsite").text
assert set(PA.WHY) >= {w for p in bad for w in get(p)["auto_hold"].split(",")}
for pid in bad:
    db.set_offsite_post(pid, "skipped")
print("ไม่ผ่าน: แม่แบบ/ตัวเลข/คู่แข่ง/คำอ้าง/ลิงก์ตาย/ลิงก์นอกเว็บ/ซ้ำ = รอคน บอกเหตุผล ไม่แจ้งซ้ำ OK")

# ---- ตรวจซ้ำก่อนโพสต์ ----
n_out = len(OUT)
far = NOW + dt.timedelta(days=60)
RENDER_OK[0] = False
first = min((p1, near), key=lambda x: get(x)["due_at"])
second = near if first == p1 else p1
when = lambda x: dt.datetime.fromisoformat(get(x)["due_at"])
assert SC.publish_due(when(first)) == {"posted": 0, "failed": 1}                    # ทำภาพไม่ได้ = ไม่โพสต์แบบไม่มีภาพ
assert get(first)["status"] == "ready" and get(first)["error"]
RENDER_OK[0] = True
PA.sweep(NOW + dt.timedelta(hours=14))
assert get(first)["status"] == "ready" and get(first)["auto_hold"] == "failed" and len(OUT) == n_out
with db.get_conn() as c:
    c.execute(db.q("UPDATE offsite_posts SET text=? WHERE id=?"), (get(second)["text"] + " ราคา 55,555 บาท", second))
assert SC.publish_due(when(second)) == {"posted": 0, "failed": 0} and get(second)["auto_hold"] == "numbers" and len(OUT) == n_out
assert any("ตรวจซ้ำแล้วไม่ผ่าน" in m for m in notes(t_own))
for p in (first, second):
    db.set_offsite_post(p, "skipped")
good = post()
assert PA.sweep(NOW)["approved"] == 1 and SC.publish_due(when(good)) == {"posted": 1, "failed": 0}
assert get(good)["status"] == "posted" and OUT[-1][1] and PA.proven(bid)["facebook"] == 3      # โพสต์ที่ระบบอนุมัติเองไม่นับเป็นความไว้ใจเพิ่ม
print("ก่อนโพสต์: ตรวจซ้ำ · ทำภาพไม่ได้ = หยุด · โพสต์ล้มแล้วไม่อนุมัติเองซ้ำ OK")

# ---- คนยกเลิก · ปิด ----
c1, c2, c3 = post(), post(), post()
assert PA.sweep(NOW)["approved"] == 3
assert "msg=unapproved" in go(own, f"/offsite/{c1}/unapprove")
PA.sweep(NOW + dt.timedelta(hours=8))
assert get(c1)["status"] == "ready" and get(c1)["auto_hold"] == "cancelled" and PA.conf(db.get_brand(bid))["cancels"] == 1
assert "msg=autopaused" in go(own, f"/offsite/{c2}/unapprove")
assert not PA.conf(db.get_brand(bid)) and get(c3)["status"] == "ready" and any("ปิดอนุมัติอัตโนมัติแล้ว" in m for m in notes(t_adm))
assert "msg=approved" in go(own, f"/offsite/{c1}/approve", channel="facebook") and not get(c1)["auto_hold"]      # คนอนุมัติได้เสมอ
on = lambda: go(own, "/offsite-auto", on="1", consent="1")
assert on().endswith("autoon#auto") and PA.sweep(NOW)["approved"] == 1 and PA.is_auto(get(c3))
assert go(own, "/offsite-auto").endswith("autooff#auto") and get(c3)["status"] == "ready" and get(c1)["status"] == "approved"   # ปิด = คืนเฉพาะที่ระบบอนุมัติ
on(); db.save_brand_channel(bid, "facebook", "111", "Acme Page", M.wp_client.encrypt("T2"), None, "owner:x")
assert PA.conf(db.get_brand(bid))                                                   # เชื่อมเพจเดิมใหม่ = ยังเปิดอยู่
db.save_brand_channel(bid, "facebook", "222", "Other", M.wp_client.encrypt("T"), None, "owner:x")
assert not PA.conf(db.get_brand(bid))
on(); db.delete_brand_channel(bid, "facebook")
assert not PA.conf(db.get_brand(bid)) and not st()["ready"]
print("ยกเลิก 2 ครั้ง = ปิดเอง · ปิดแล้วคืนเฉพาะที่ระบบอนุมัติ · เปลี่ยน/ยกเลิกเพจ = ปิด OK")

# ---- ทุกภาษา ----
db.save_brand_channel(bid, "facebook", "222", "Other", M.wp_client.encrypt("T"), None, "owner:x")
on(); db.hold_offsite_post(c2, ",".join(PA.WHY))
T = json.load(open("app/i18n/post_auto.json", encoding="utf-8"))
assert all(w in T for w in PA.WHY.values()) and all(set(v) == {"en", "zh", "ja", "ko"} and all(v.values()) for v in T.values())
for lang in ("en", "zh", "ja", "ko"):
    h = own.get(f"/brands/{bid}/offsite?lang={lang}").text
    assert T[PA.WHY["numbers"]][lang] in h.replace("&#39;", "'") and PA.WHY["numbers"] not in h, lang
print("ครบ 5 ภาษา OK")
print("ALL OK")
