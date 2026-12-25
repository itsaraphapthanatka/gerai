"""ทดสอบแหล่งที่ AI อ้างอิง (app/citation_types.py) แบบไม่ยิงเน็ต
จัดประเภท · เพจโซเชียลของแบรนด์นับเป็นเรา · คู่แข่ง (ตั้งเอง/ระบบเดา) · สรุปสัดส่วน · บันทึกตอนเก็บรายงาน · ดึงรายงานเก่า
· LLM จัดโดเมนที่ไม่รู้จัก (ค่าแอดมินไม่ถูกทับ) · หน้า /brands/<id>/citations · ขั้น citations ของ Autopilot"""
import os, re, json, tempfile
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-citations-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.citation_types as ct
import app.ai_visibility as av
import app.autopilot as autopilot
import app.db as db
import app.main as M


def _tok(c, url):
    """ฟอร์มของ route ใหม่ต้องมี CSRF (ดู app/csrf.py) · ตั้ง header ครั้งเดียวต่อ session"""
    c.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)


def _blocked(r):
    """ไม่มีสิทธิ์: ไม่มีโทเคน CSRF (403) หรือไม่ใช่เจ้าของ (กลับไปหน้าเข้าสู่ระบบ)"""
    return r.status_code == 403 or (r.headers.get("location") or "").startswith("/login")

# ---- กฎจัดประเภท ----
assert ct.rule_type("www.facebook.com".removeprefix("www.")) == ct.SOCIAL
assert ct.rule_type("th-th.facebook.com") == ct.SOCIAL                    # subdomain ของโดเมนที่รู้จัก
assert ct.rule_type("pantip.com") == ct.UGC and ct.rule_type("thairath.co.th") == ct.EDITORIAL
assert ct.rule_type("th.wikipedia.org") == ct.REFERENCE and ct.rule_type("www.dbd.go.th".removeprefix("www.")) == ct.INSTITUTIONAL
assert ct.rule_type("chula.ac.th") == ct.INSTITUTIONAL and ct.rule_type("unknown-shop.com") is None
assert ct.rule_type("notfacebook.com") is None                              # ต้องเป็น subdomain จริง ไม่ใช่แค่ลงท้ายตัวอักษร
print("กฎ: โซเชียล/UGC/สื่อ/ไดเรกทอรี/หน่วยงาน/ไม่รู้จัก OK")

own = ct.parse_urls("https://www.facebook.com/AcmeTH/\nfacebook.com, https://m.facebook.com/AcmeTH")
assert own == ["facebook.com/acmeth"], own                                 # ตัดซ้ำ · ไม่รับโดเมนเปล่า (= ทุกเพจในโลก)
assert ct.own_url("https://web.facebook.com/AcmeTH/posts/123?ref=x", own)
assert not ct.own_url("https://www.facebook.com/AcmeTHX/posts/1", own)     # ชื่อเพจขึ้นต้นเหมือนกันไม่นับ
assert ct.parse_domains("https://www.rival.co.th/x , rival.co.th other.com") == ["rival.co.th", "other.com"]

C = dict(apex="acme.co.th", own_prefixes=own, competitors=["rival.co.th"], host_types={"mag.example": ct.EDITORIAL})
assert ct.classify("https://shop.acme.co.th/a", **C) == (ct.YOU, False)
assert ct.classify("https://facebook.com/AcmeTH/videos/9", **C) == (ct.YOU, False)
assert ct.classify("https://www.rival.co.th/p", **C) == (ct.COMPETITOR, False)
assert ct.classify("https://mag.example/review", **C) == (ct.EDITORIAL, False)   # ประเภทที่ตั้งไว้ก่อนกฎ
assert ct.classify("https://facebook.com/other/posts/1", **C) == (ct.SOCIAL, False)
assert ct.classify("https://random-biz.com/", **C) == (ct.CORPORATE, True)        # ไม่รู้จัก = เดา
print("classify: เรา (โดเมน+เพจ) > คู่แข่ง > ค่าที่ตั้ง > กฎ > เดา OK")

# ---- รายงาน → แถวลิงก์ ----
AI_REP = {"checked_at": "2026-12-20T10:00:00.000001", "rows": [
    {"engine": "chatgpt", "question_id": 1, "question": "q1", "checked_at": "2026-12-20T10:00:00.000001",
     "citations": ["https://acme.co.th/a", "https://rival.co.th/b", "https://rival.co.th/b", "https://pantip.com/topic/1"]},
    {"engine": "claude", "question_id": 1, "question": "q1", "checked_at": "2026-12-20T10:00:00.000001",
     "citations": ["https://rival.co.th/c", "https://www.facebook.com/someone/posts/2", "https://shop-x.com/"]},
    {"engine": "gemini", "question_id": 2, "question": "q2", "checked_at": "2026-12-20T10:00:00.000001", "citations": []},
]}
SERP_REP = {"checked_at": "2026-12-20T11:00:00", "rows": [
    {"kind": "overview", "question_id": 2, "question": "q2", "sources": ["https://shop-x.com/p", "https://thairath.co.th/n"]},
    {"kind": "mode", "question_id": 2, "question": "q2", "status": "error", "sources": []},
]}
rows = ct.rows_from_report("ai", AI_REP) + ct.rows_from_report("aiserp", SERP_REP)
assert len(rows) == 8, rows                                                  # ลิงก์ซ้ำในคำตอบเดียวนับครั้งเดียว
assert {r["engine"] for r in rows} == {"chatgpt", "claude", "google_overview"}
assert all(r["checked_at"] for r in rows) and rows[-1]["host"] == "thairath.co.th"

s = ct.summarize(rows, "acme.co.th", [], ["rival.co.th"], {}, min_answers=3)
by = {t["type"]: t for t in s["types"]}
assert s["answers"] == 3 and s["links"] == 8 and s["enough"] and s["you_answers"] == 1 and s["gap_answers"] == 2, s
assert by["competitor"]["links"] == 2 and by["competitor"]["answers"] == 2 and by["competitor"]["gap"] == 1
assert by["corporate"]["links"] == 2 and by["corporate"]["gap"] == 2 and by["corporate"]["gap_share"] == 100
assert by["ugc"]["gap"] == 0                                                 # pantip อยู่ในคำตอบที่อ้างเราแล้ว
assert sum(t["share"] for t in s["types"]) == 100
assert s["guessed"] == ["shop-x.com"] and not ct.summarize(rows, "acme.co.th")["enough"]
assert ct.suggest_competitors(rows, "acme.co.th", min_answers=2) == ["rival.co.th", "shop-x.com"]
print("summarize: ลิงก์/คำตอบ/ตอนที่ไม่มีเรา/ข้อมูลพอไหม/เดาคู่แข่ง OK")

# ---- เพจโซเชียลของแบรนด์ = ถูกอ้าง ----
v = av.judge_mention("แนะนำร้านนี้", ["https://www.facebook.com/AcmeTH/posts/1"], "acme.co.th", "Acme", own_urls=own)
assert v["cited"] and v["status"] == av.CITED, v
assert not av.judge_mention("x", ["https://www.facebook.com/AcmeTH/posts/1"], "acme.co.th", "Acme")["cited"]   # แบบเดิม
assert av.brand_social_urls({"name": "x"}) == []
print("judge_mention: โพสต์บนเพจของแบรนด์นับเป็นอ้างอิง OK")

# ---- LLM จัดโดเมน: อ่าน JSON ในข้อความ · ตัดประเภท/โดเมนที่ไม่ได้ถาม · ล้ม = {} ----
got = ct.llm_classify(["a.com", "b.com", "a.com"], chat=lambda p: 'คำตอบ: {"a.com": "editorial", "b.com": "you", "z.com": "ugc"}')
assert got == {"a.com": "editorial"}, got
assert ct.llm_classify(["a.com"], chat=lambda p: 1 / 0) == {} and ct.llm_classify([], chat=None) == {}
print("llm_classify OK")

# ---- DB: บันทึกตอนเก็บรายงาน · ดึงรายงานเก่า · ประเภทโดเมน ----
db.init_db()
tid = db.create_tenant("cit@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Cit")
with db.get_conn() as c:
    bid = c.execute(db.q("INSERT INTO brands(tenant_id,name,domain,market,created_at) VALUES(?,?,?,?,?) RETURNING id"),
                    (tid, "Acme", "acme.co.th", "widgets", db.now())).fetchone()["id"]
fresh = __import__("datetime").datetime.now().isoformat(timespec="microseconds")
rep = json.loads(json.dumps(AI_REP).replace("2026-12-20T10:00:00.000001", fresh))
rep.update(asked=3, cited=1, named=0, rate=33)
db.add_ai_visibility(bid, rep)
assert len(db.list_citations(bid)) == 6
db.record_citations(bid, "ai", rep)                                          # เรียกซ้ำรอบเดิม = ไม่ซ้ำ
assert len(db.list_citations(bid)) == 6
# รายงานเก่าก่อนมีตาราง (ใส่ตรงเข้า ai_serp_checks) → backfill ดึงเข้า ครั้งเดียว
serp = dict(SERP_REP, checked_at=fresh[:19])
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO ai_serp_checks(brand_id,checked_at,report) VALUES(?,?,?)"), (bid, serp["checked_at"], json.dumps(serp)))
assert db.backfill_citations(bid) == 2 and db.backfill_citations(bid) == 0 and len(db.list_citations(bid)) == 8
db.set_host_type("shop-x.com", "reference", "admin")
db.set_host_type("shop-x.com", "editorial", "llm")                          # LLM ทับค่าแอดมินไม่ได้
db.set_host_type("other.com", "ugc", "llm"); db.set_host_type("other.com", "social", "llm")
assert db.host_types() == {"shop-x.com": "reference", "other.com": "social"}
print("db: บันทึก/ไม่ซ้ำ/ดึงรายงานเก่า/ประเภทโดเมน OK")

# ---- สรุปของแบรนด์ + ขั้น Autopilot ----
s = M.citation_summary(bid)
assert s["answers"] == 3 and s["profile"]["competitors_guessed"] and s["profile"]["competitors"] == ["rival.co.th"], s["profile"]
assert {t["type"]: t["links"] for t in s["types"]}["reference"] == 2          # shop-x.com ตามค่าที่แอดมินตั้ง
asked = []
orig = ct.llm_classify
ct.llm_classify = lambda hosts, chat=None: asked.append(list(hosts)) or {}
r = M.refresh_citations(bid)
ct.llm_classify = orig
assert asked == [] and r["classified"] == 0                                 # ไม่มีโดเมนที่ยังเดา = ไม่เรียกโมเดล
detail = autopilot.summarize_step("citations", r)
assert detail == "3 คำตอบ · มากสุด คู่แข่ง 25% · ข้อมูลยังน้อย", detail
log = autopilot.run({"id": bid}, {"citations": lambda b: r}, {}, content_n=0)
assert [x for x in log["steps"] if x["step"] == "citations"][0]["status"] == "ok"
print("citation_summary + Autopilot:", detail)

# ---- หน้าเว็บ ----
cl = TestClient(M.app)
cl.post("/login", data={"email": "cit@test.com", "password": "pw123456"})
_tok(cl, f"/brands/{bid}/citations")
p = cl.get(f"/brands/{bid}/citations")
assert p.status_code == 200 and "แหล่งที่ AI อ้างอิง" in p.text and "ข้อมูลยังน้อย" in p.text and "conic-gradient(" in p.text, p.text[:500]
assert "rival.co.th" in p.text and "คู่แข่ง" in p.text
assert "โดเมนที่ระบบยังเดาประเภท" not in p.text                              # ฟอร์มแก้ประเภทเฉพาะแอดมิน
assert cl.get(f"/brands/{bid}").text.count(f"/brands/{bid}/citations") >= 1
r = cl.post(f"/brands/{bid}/citations/profile", data={"social_urls": "https://www.facebook.com/AcmeTH\nfacebook.com",
                                                     "competitors": "https://www.shop-x.com/x"}, follow_redirects=False)
assert r.status_code == 303
b = db.get_brand(bid)
assert b["social_urls"] == "facebook.com/acmeth" and b["competitors"] == "shop-x.com"
s = M.citation_summary(bid)
assert not s["profile"]["competitors_guessed"] and {t["type"]: t["links"] for t in s["types"]}["competitor"] == 2
cl.post(f"/brands/{bid}/citations/profile", data={"social_urls": "", "competitors": "", "auto_competitors": "1"})
assert db.get_brand(bid)["competitors"] is None
assert _blocked(cl.post(f"/brands/{bid}/citations/host-type", data={"host": "x.com", "type": "ugc"}, follow_redirects=False))
other = db.create_tenant("cit2@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Other")
c2 = TestClient(M.app)
c2.post("/login", data={"email": "cit2@test.com", "password": "pw123456"})
assert c2.get(f"/brands/{bid}/citations", follow_redirects=False).status_code == 303   # แบรนด์คนอื่นเปิดไม่ได้
empty = c2.post("/brands", data={"name": "Empty", "domain": "empty.test", "market": "x"})
eid = int(re.search(r"/brands/(\d+)", str(empty.url)).group(1))
assert "ยังไม่มีลิงก์ที่ AI อ้าง" in c2.get(f"/brands/{eid}/citations").text
print("หน้า /citations: แสดงผล · บันทึกเพจ/คู่แข่ง · กลับไปให้ระบบเดา · สิทธิ์ OK")

# ---- ภาษาอื่น: ไม่มีไทยหลงในเนื้อหาหน้า (รวมชื่อประเภทที่มาจากโค้ด) · ข้อความขั้น Autopilot แปลได้ ----
import html as H
import app.i18n as I
I.load(force=True)
db.set_brand_citation_profile(bid, "facebook.com/acmeth", "rival.co.th")
for lg in [l for l in I.LANGS if l != "th"]:
    page = cl.get(f"/brands/{bid}/citations?lang={lg}").text
    main = re.search(r"<main[\s\S]*?</main>", page).group(0)
    vis = H.unescape(re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", main))
    left = re.findall(r"\S*[฀-๿]+\S*", vis.replace("เจอ.AI", ""))
    assert not left, (lg, left[:8])
    t = I.tr(detail, lg)
    assert not re.search(r"[฀-๿]", t), (lg, t)
assert I.tr(detail, "en") == "3 answers · top: Competitors 25% · not enough data yet", I.tr(detail, "en")
print("ภาษาอื่น: หน้า /citations + ข้อความ Autopilot ไม่มีไทยหลง OK")
print("citations_smoke OK")
