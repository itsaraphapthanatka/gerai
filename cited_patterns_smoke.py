"""ทดสอบการ์ดรูปแบบของหน้าที่ AI อ้าง (app/cited_patterns.py) แบบไม่ยิงเน็ต
เลือก URL · วัดโครงหน้า · อ่านไม่ได้ไม่เดา · ไม่เก็บข้อความต้นฉบับ · ตัดชื่อเว็บต้นฉบับ · ขั้น Autopilot เดือนละครั้ง
· ตัวเขียนบทความได้แนวจากการ์ด · หน้าเว็บ + สิทธิ์ + ทุกภาษา"""
import os, re, json, tempfile, datetime
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-pat-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.cited_patterns as cp
import app.citation_types as ct
import app.autopilot as autopilot
import app.db as db
import app.main as M


def _tok(c, url):
    """ฟอร์มของ route ใหม่ต้องมี CSRF (ดู app/csrf.py) · ตั้ง header ครั้งเดียวต่อ session"""
    c.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)


def _blocked(r):
    """ไม่มีสิทธิ์: ไม่มีโทเคน CSRF (403) หรือไม่ใช่เจ้าของ (กลับไปหน้าเข้าสู่ระบบ)"""
    return r.status_code == 403 or (r.headers.get("location") or "").startswith("/login")

SECRET = "ประโยคต้นฉบับลับห้ามเก็บ"
BODY = ("<p>" + "ระบบโทรศัพท์บนคลาวด์สำหรับธุรกิจ " * 40 + SECRET + "</p>")
PAGE = f"""<html><head><title>Cloud PBX คืออะไร</title><meta name="description" content="คู่มือ">
<script type="application/ld+json">{{"@type":"FAQPage"}}</script></head><body><nav>เมนู</nav>
<article><h2>ข้อดี</h2><ul><li>a</li></ul><h2>ราคา</h2><table><tr><td>x</td></tr></table>
{BODY}<p>ราคา 990 บาท/เดือน</p><img src=a.png></article></body></html>"""
FB = """<html><head><meta property="og:title" content="โพสต์"><meta property="og:image" content="x.jpg">
<meta property="og:description" content="✅ ตู้สาขาบนคลาวด์ ติดตั้งไว ใช้ได้ทุกที่ ราคาเริ่ม 990 บาท #CloudPBX #ตู้สาขา"></head><body>เข้าสู่ระบบ</body></html>"""

# ---- เลือก URL ----
summary = {"types": [
    {"type": ct.YOU, "urls": [{"url": "https://acme.co.th/a", "n": 9}]},
    {"type": ct.CORPORATE, "urls": [{"url": f"https://biz{i}.com/p", "n": 9 - i} for i in range(8)]},
    {"type": ct.SOCIAL, "urls": [{"url": "https://facebook.com/x/posts/1", "n": 3}, {"url": "https://biz0.com/p", "n": 1}]},
    {"type": ct.OTHER, "urls": [{"url": "https://zz.com/", "n": 4}]},
]}
pick = cp.pick_urls(summary)
assert list(pick) == [ct.CORPORATE, ct.SOCIAL] and len(pick[ct.CORPORATE]) == 5 and pick[ct.CORPORATE][0] == "https://biz0.com/p"
assert pick[ct.SOCIAL] == ["https://facebook.com/x/posts/1"]          # ไม่ซ้ำข้ามประเภท
print("pick_urls: ไม่รวมของเรา/อื่น ๆ · ประเภทละ 5 · ไม่ซ้ำ OK")

# ---- วัดโครงหน้า · ไม่มีข้อความต้นฉบับ ----
f = cp.features(PAGE)
assert f["headings"] == 2 and f["lists"] == 1 and f["tables"] == 1 and f["faq"] == 1 and f["price"] == 1 and f["images"] == 1, f
assert f["words"] > 100 and "FAQPage" in f["schema"]
assert SECRET not in json.dumps(f, ensure_ascii=False)
fs = cp.features(FB, social=True)
assert fs["hashtags"] == 2 and fs["price"] == 1 and fs["emoji"] >= 1 and fs["images"] == 1, fs
assert "TITLE: Cloud PBX คืออะไร" in cp.excerpt(PAGE) and "HEADINGS: ข้อดี | ราคา" in cp.excerpt(PAGE)
assert "เมนู" not in cp.excerpt(PAGE)                                  # ตัด nav ทิ้ง
print("features/excerpt OK")

# ---- อ่านไม่ได้ = ไม่เดา ----
pages = {"https://ok1.com/a": (200, PAGE), "https://ok2.com/b": (200, PAGE), "https://gone.com/": (404, ""),
         "https://js.com/": (200, "<html><body><div id=app></div></body></html>"),
         "https://facebook.com/x/posts/1": (200, FB)}
def get(u):
    if u == "https://boom.com/":
        raise RuntimeError("dns")
    return pages[u]
assert cp.fetch("https://gone.com/", get)["status"] == "unreadable"
assert cp.fetch("https://js.com/", get) == {"url": "https://js.com/", "status": "unreadable", "reason": "empty"}
assert cp.fetch("https://boom.com/", get)["reason"] == "fetch"
fb = cp.fetch("https://facebook.com/x/posts/1", get)
assert fb["status"] == "ok" and fb["social"] and "ติดตั้งไว" in fb["excerpt"]
print("fetch: 404/หน้าว่าง/ดึงไม่ได้ = อ่านไม่ได้ · โซเชียลใช้ og:description OK")

# ---- การ์ด: stats + style · ตัดชื่อเว็บ · ไม่ถึง 2 หน้าไม่สรุป ----
asked = []
def chat(prompt):
    asked.append(prompt)
    return 'ok ```{"structure":["เปิดด้วยปัญหา","บอกวิธีแก้","ราคา"],"info":["ชื่อรุ่น","ok1.com ดีที่สุด"],' \
           '"tone":"เป็นกันเอง","opening":"ถามคำถาม","tips":["ใส่ตาราง","x","y","z","เกิน"]}```'
ok = [cp.fetch(u, get) for u in ("https://ok1.com/a", "https://ok2.com/b", "https://gone.com/")]
c = cp.card(ct.CORPORATE, ok, "โทรศัพท์", chat)
assert c["stats"]["pages"] == 2 and c["stats"]["tables_pct"] == 100 and c["stats"]["faq_pct"] == 100
assert c["style"]["structure"] == ["เปิดด้วยปัญหา", "บอกวิธีแก้", "ราคา"] and c["style"]["info"] == ["ชื่อรุ่น"], c["style"]
assert len(c["style"]["tips"]) == 4 and c["style"]["tone"] == "เป็นกันเอง"
assert "ห้ามยกประโยค" in asked[0] and "โทรศัพท์" in asked[0]
assert SECRET not in json.dumps(c, ensure_ascii=False)                # ข้อความต้นฉบับไม่หลุดลงการ์ด
assert cp.card(ct.CORPORATE, ok[:1], "", chat) is None
assert cp.card(ct.CORPORATE, ok, "", lambda p: "พัง")["style"] == {}    # AI ตอบเพี้ยน = ไม่มี style แต่ยังมีตัวเลข
hint = cp.writing_hint([c, {"type": ct.SOCIAL, "stats": {"words": 9}, "style": {}}])
assert "typical length" in hint and "structure: เปิดด้วยปัญหา → บอกวิธีแก้ → ราคา" in hint and "100% include a table" in hint
assert "words: 9" not in hint and "~9 words" not in hint              # การ์ดโซเชียลไม่ใช้กับบทความบนเว็บ
print("card/scrub/writing_hint OK")

# ---- Autopilot: เดือนละครั้ง ----
now = datetime.datetime(2026, 12, 21, 9)
plan = autopilot.plan_steps({"patterns": (now - datetime.timedelta(days=5)).isoformat()}, now, 1)
assert plan["patterns"][0] is False and "5 วัน" in plan["patterns"][1]
assert autopilot.plan_steps({"patterns": (now - datetime.timedelta(days=30)).isoformat()}, now, 1)["patterns"][0]
assert autopilot.plan_steps({}, now, 1)["patterns"][0]
assert autopilot.summarize_step("patterns", {"pages": 12, "cards": 3}) == "อ่าน 12 หน้า · การ์ด 3 ประเภท"
assert [s for s, _ in autopilot.STEPS].index("patterns") < [s for s, _ in autopilot.STEPS].index("content")
print("Autopilot step: เดือนละครั้ง OK")

# ---- ของจริงผ่าน DB ----
db.init_db()
tid = db.create_tenant("pat@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Pat")
db.set_plan(tid, "pro")
with db.get_conn() as cn:
    bid = cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,market,created_at) VALUES(?,?,?,?,?) RETURNING id"),
                     (tid, "Acme", "acme.co.th", "โทรศัพท์", db.now())).fetchone()["id"]
assert M.refresh_patterns(bid) == {"skip": "ข้าม — ข้อมูลแหล่งอ้างอิงยังน้อย"}
for qq in ("ตู้สาขาไหนดี", "cloud pbx ราคา"):
    db.add_question(bid, qq)
qs = db.list_questions(bid)
at = datetime.datetime.now().isoformat(timespec="microseconds")
rows = [{"engine": e, "question_id": qs[i % 2]["id"], "question": qs[i % 2]["question"], "checked_at": at + str(i),
         "citations": ["https://ok1.com/a", "https://ok2.com/b", "https://gone.com/"]}
        for e in ("chatgpt", "claude", "perplexity", "gemini") for i in range(16)]
db.add_ai_visibility(bid, {"checked_at": at, "rows": rows, "asked": 64, "cited": 0, "named": 0, "rate": 0})
db.set_brand_citation_profile(bid, "", "rival.example")       # ไม่ให้ระบบเดาว่าเว็บในเทสต์เป็นคู่แข่ง
orig_fetch, orig_card = cp.fetch, cp.card
cp.fetch = lambda u, g=None: orig_fetch(u, get)
cp.card = lambda t, p, m="", ch=None: orig_card(t, p, m, chat)
res = M.refresh_patterns(bid)
cp.fetch, cp.card = orig_fetch, orig_card
assert res == {"pages": 2, "cards": 1}, res
last = db.last_pattern_cards(bid)
raw = json.dumps(last, ensure_ascii=False)
assert last["cards"][0]["type"] == ct.CORPORATE and last["cards"][0]["unreadable"] == [{"url": "https://gone.com/", "reason": "http 404"}]
assert SECRET not in raw and "ระบบโทรศัพท์บนคลาวด์สำหรับธุรกิจ ระบบ" not in raw
for _ in range(4):
    db.add_pattern_cards(bid, last["cards"])
with db.get_conn() as cn:
    assert cn.execute(db.q("SELECT COUNT(*) n FROM pattern_cards WHERE brand_id=?"), (bid,)).fetchone()["n"] == 3
# ตัวเขียนบทความได้แนวจากการ์ด
assert "structure: เปิดด้วยปัญหา" in M._pattern_hint(bid)
with db.get_conn() as cn:
    rid = cn.execute(db.q("INSERT INTO monitoring_runs(brand_id,started_at,status) VALUES(?,?,?) RETURNING id"), (bid, db.now(), "done")).fetchone()["id"]
    for q in qs:
        cn.execute(db.q("INSERT INTO run_results(run_id,question_id,question,brand_present) VALUES(?,?,?,?)"), (rid, q["id"], q["question"], 0))
seen = []
orig_llm = M.geo_content._llm_generate
M.geo_content._llm_generate = lambda b, q, lang, ctype: seen.append(b["cited_pattern"] if "cited_pattern" in b.keys() else "") or None
M._autopilot_content(db.get_brand(bid), 1, "draft")
M.geo_content._llm_generate = orig_llm
assert seen and "typical length" in seen[0], seen
print("DB: ข้ามเมื่อข้อมูลน้อย · บันทึกการ์ด · เก็บ 3 รอบ · บทความได้แนวจากการ์ด OK")

# ---- หน้าเว็บ + สิทธิ์ ----
cl = TestClient(M.app)
assert _blocked(cl.post(f"/brands/{bid}/citations/patterns", follow_redirects=False))
cl.post("/login", data={"email": "pat@test.com", "password": "pw123456"})
_tok(cl, f"/brands/{bid}/citations")
page = cl.get(f"/brands/{bid}/citations").text
assert "หน้าที่ AI อ้างเขียนแบบไหน" in page and "เปิดด้วยปัญหา → บอกวิธีแก้ → ราคา" in page and "อ่านไม่ได้ 1 หน้า" in page
assert SECRET not in page
r = cl.post(f"/brands/{bid}/citations/patterns", follow_redirects=False)
assert r.headers["location"].endswith("patterns=wait#patterns")      # เพิ่งอ่าน → วันละครั้ง
other = db.create_tenant("other@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "O")
c2 = TestClient(M.app)
c2.post("/login", data={"email": "other@test.com", "password": "pw123456"})
assert _blocked(c2.post(f"/brands/{bid}/citations/patterns", follow_redirects=False))
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    main = re.search(r"<main[\s\S]*?</main>", cl.get(f"/brands/{bid}/citations?lang={lg}").text).group(0)
    vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", main)
    for data in ("ตู้สาขาไหนดี", "เปิดด้วยปัญหา", "บอกวิธีแก้", "ราคา", "ชื่อรุ่น", "เป็นกันเอง", "ถามคำถาม", "ใส่ตาราง"):
        vis = vis.replace(data, "")                                     # การ์ดจาก AI / คำถามลูกค้า = ข้อมูล ไม่แปล
    left = re.findall(r"\S*[฀-๿]+\S*", vis.replace("เจอ.AI", ""))
    assert not left, (lg, left[:8])
    for s in ("อ่าน 12 หน้า · การ์ด 3 ประเภท", "ทำแล้วเมื่อ 5 วันก่อน (เดือนละครั้ง)", "อ่านหน้าที่ AI อ้าง", "ข้าม — ข้อมูลแหล่งอ้างอิงยังน้อย"):
        assert not re.search(r"[฀-๿]", I.tr(s, lg)), (lg, s, I.tr(s, lg))
print("หน้า /citations: การ์ด + สิทธิ์ + วันละครั้ง + ทุกภาษา OK")
print("cited_patterns_smoke OK")
