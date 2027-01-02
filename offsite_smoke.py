"""ทดสอบโพสต์นอกเว็บ (app/offsite_content.py + ขั้น offsite ของ Autopilot + หน้า /offsite) แบบไม่ยิงเน็ต
ตัวตรวจ (การันตี/คู่แข่ง/ตัวเลขแต่ง/ลิงก์) · แม่แบบเมื่อ AI ผิดกติกา · จำนวนตามแผน · เว้นระยะ · ลิงก์โพสต์ที่รับได้
· โพสต์แล้วนับเป็น "อ้างเรา" · สิทธิ์ · ทุกภาษา"""
import os, re, json, tempfile, datetime
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-off-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.offsite_content as oc
import app.citation_types as ct
import app.autopilot as autopilot
import app.ai_visibility as av
import app.db as db
import app.main as M


def _tok(c, url):
    """ฟอร์มของ route ใหม่ต้องมี CSRF (ดู app/csrf.py) · ตั้ง header ครั้งเดียวต่อ session"""
    c.headers["x-csrf-token"] = re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)


def _blocked(r):
    """ไม่มีสิทธิ์: ไม่มีโทเคน CSRF (403) หรือไม่ใช่เจ้าของ (กลับไปหน้าเข้าสู่ระบบ)"""
    return r.status_code == 403 or (r.headers.get("location") or "").startswith("/login")

LINK = "https://acme.co.th/geo/7"
FACTS = "ตู้สาขาบนคลาวด์ ราคาเริ่ม 990 บาท/เดือน รองรับ 50 ผู้ใช้"

# ---- ตัวตรวจ ----
assert oc.forbidden("การันตีติดหน้าแรก") and not oc.forbidden("ไม่การันตีอันดับ")
assert oc.new_numbers("ราคา 990 บาท รองรับ 50 คน ปี 2026", FACTS) == set()
assert oc.new_numbers("ลด 30% เหลือ 690 บาท", FACTS) == {"30", "690"}
assert oc.mentions("ดีกว่า Yeastar แน่นอน", ["yeastar.com"]) == ["yeastar.com"]
assert oc.mentions("ใช้ระบบ 3CX ได้", ["3cx.com"]) == []          # ชื่อสั้นกว่า 4 ตัวไม่จับ (กันจับผิด) แต่โดเมนเต็มจับ
assert oc.mentions("ดู 3cx.com", ["3cx.com"]) == ["3cx.com"]
assert oc.check("x" * 50 + LINK, FACTS, [], LINK) == []
assert oc.check("x" * 50, FACTS, [], LINK) == ["link"]
print("check: การันตี/ตัวเลขแต่ง/คู่แข่ง/ลิงก์ OK")

# ---- เขียน: AI ดี = ใช้ · AI ผิดกติกา = แม่แบบ ----
brand = {"name": "Acme Cloud"}
card = {"type": "social", "stats": {"words": 90, "hashtags": 3}, "style": {"structure": ["เปิดด้วยปัญหา", "ฟีเจอร์"], "tone": "เป็นกันเอง"}}
prompts = []
good = lambda msgs: prompts.append(msgs[0]["content"]) or json.dumps({"text": "📞 ตู้สาขาบนคลาวด์ ใช้ได้ทุกที่ ราคาเริ่ม 990 บาท/เดือน รองรับ 50 ผู้ใช้ #CloudPBX"})
r = oc.write(brand, "ตู้สาขาไหนดี", LINK, FACTS, card, ["yeastar.com"], llm=good)
assert r["source"] == "llm" and r["text"].endswith(LINK) and "990" in r["text"], r       # ลิงก์ถูกต่อท้ายให้
assert "ลำดับ: เปิดด้วยปัญหา → ฟีเจอร์" in prompts[0] and "ห้ามเอ่ยชื่อบริษัท" in prompts[0] and LINK in prompts[0]
for bad_text, why in (("Acme ดีกว่า Yeastar ทุกด้าน ราคาเริ่ม 990 บาท " + LINK, "competitor"),
                      ("การันตีลูกค้าเพิ่มแน่นอน ใช้ตู้สาขาบนคลาวด์ของเรา " + LINK, "forbidden"),
                      ("ลดพิเศษ 40% เหลือ 590 บาทเท่านั้น ตู้สาขาบนคลาวด์ " + LINK, "numbers")):
    r = oc.write(brand, "ตู้สาขาไหนดี", LINK, FACTS, card, ["yeastar.com"], llm=lambda m, t=bad_text: json.dumps({"text": t}))
    assert r["source"] == "template" and why in r["problems"] and LINK in r["text"], (why, r)
assert oc.write(brand, "q?", LINK, FACTS, llm=lambda m: 1 / 0)["source"] == "template"
assert oc.template("Acme Cloud", "ตู้สาขาไหนดี?", LINK).startswith("❓ ตู้สาขาไหนดี?")
assert oc.style_text(None) == "" and oc.style_text({"skipped": True}) == ""
print("write: ใช้ AI เมื่อผ่าน · แม่แบบเมื่อผิดกติกา/ล้ม OK")

# ---- จำนวน · คำถาม · เว้นระยะ · ลิงก์โพสต์ ----
plan = {"ready": True, "channels": [{"key": "social", "pieces": 5, "questions": [{"question": "a", "n": 9}, {"question": "b", "n": 3}, {"question": "c", "n": 1}]},
                                    {"key": "article", "pieces": 7, "questions": []}]}
assert oc.wanted(plan) == 5 and oc.wanted({"ready": False}) == 0
assert oc.to_make(plan, 0) == 2 and oc.to_make(plan, 4) == 1 and oc.to_make(plan, 5) == 0
assert oc.pick_questions(plan, {"a"}, 2) == ["b", "c"]
now = datetime.datetime(2026, 12, 21, 8, 30)
assert oc.schedule(2, now) == ["2026-12-21T11:00:00", "2026-12-23T11:00:00"]
assert oc.schedule(1, now, "2026-12-24T11:00:00") == ["2026-12-26T11:00:00"]
for u, ch, ok in (("https://www.facebook.com/acme/posts/pfbid0abc", "facebook", True),
                  ("https://m.facebook.com/share/p/1AbCd/", "facebook", True),
                  ("https://www.facebook.com/permalink.php?story_fbid=1&id=2", "facebook", False),
                  ("https://facebook.com/", "facebook", False),
                  ("https://www.instagram.com/p/Cxyz/", "instagram", True),
                  ("https://www.instagram.com/p/Cxyz/", "facebook", False),
                  ("https://evil.com/facebook.com/x", "facebook", False),
                  ("javascript:alert(1)//facebook.com/x", "facebook", False)):
    assert oc.valid_post_url(u, ch) is ok, (u, ch)
print("to_make/pick_questions/schedule/valid_post_url OK")

# ---- Autopilot ----
assert [s for s, _ in autopilot.STEPS].index("offsite") == [s for s, _ in autopilot.STEPS].index("content") + 1
assert autopilot.summarize_step("offsite", {"made": 2}) == "เขียนโพสต์ 2 ชิ้น รอคัดลอกไปโพสต์"
assert autopilot.summarize_step("offsite", {"skip": "ครบตามแผนเดือนนี้แล้ว"}) == "ครบตามแผนเดือนนี้แล้ว"

# ---- ของจริงผ่าน DB ----
db.init_db()
tid = db.create_tenant("off@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Off")
db.set_plan(tid, "pro")
with db.get_conn() as cn:
    bid = cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,market,created_at) VALUES(?,?,?,?,?) RETURNING id"),
                     (tid, "Acme", "acme.co.th", "โทรศัพท์", db.now())).fetchone()["id"]
    cn.execute(db.q("UPDATE brands SET facts=?, site_context=? WHERE id=?"), (FACTS, "ตู้สาขาบนคลาวด์ ติดตั้งไว " * 30, bid))
assert M.run_offsite(bid)["skip"] == "ข้าม — ยังไม่มีแผนช่องทาง"
for qq in ("ตู้สาขาไหนดี", "cloud pbx ราคา", "ระบบโทรศัพท์ออฟฟิศ"):
    db.add_question(bid, qq)
qs = db.list_questions(bid)
at = datetime.datetime.now().isoformat(timespec="microseconds")
rows = [{"engine": e, "question_id": qs[i % 3]["id"], "question": qs[i % 3]["question"], "checked_at": at + str(i),
         "citations": ["https://www.facebook.com/otherpage/posts/1", "https://biz.com/a", "https://www.facebook.com/x/posts/2"]}
        for e in ("chatgpt", "claude", "perplexity", "gemini") for i in range(18)]
db.add_ai_visibility(bid, {"checked_at": at, "rows": rows, "asked": 72, "cited": 0, "named": 0, "rate": 0})
db.set_brand_citation_profile(bid, "", "rival.example")
_s, pl = M.brand_channel_plan(bid)
assert oc.wanted(pl) >= 1, pl
calls = []
llm = lambda msgs: calls.append(1) or json.dumps({"text": "📞 ตู้สาขาบนคลาวด์ ติดตั้งไว ราคาเริ่ม 990 บาท/เดือน"})
res = M.run_offsite(bid, llm=llm, now=now)
assert res["made"] == oc.to_make(pl, 0) and res["llm"] == res["made"], res
ready = db.list_offsite_posts(bid, status="ready")
assert len(ready) == res["made"] and ready[0]["link"] == "https://acme.co.th" and ready[0]["due_at"] == "2026-12-21T11:00:00"
with db.get_conn() as cn:
    note = cn.execute(db.q("SELECT message, link FROM notifications WHERE tenant_id=? ORDER BY id DESC"), (tid,)).fetchone()
assert note["link"] == f"/brands/{bid}/offsite" and f"โพสต์ใหม่ {res['made']} ชิ้น" in note["message"]
# รอบต่อไปในเดือนเดียวกัน: ไม่เกินแผน · ไม่ซ้ำคำถาม · เว้นระยะต่อจากโพสต์ที่รอ
res2 = M.run_offsite(bid, llm=llm, now=now)
allp = db.list_offsite_posts(bid)
assert len(allp) <= oc.wanted(pl) and len({p["question"] for p in allp}) == len(allp)
if res2.get("made"):
    assert allp[-1]["due_at"] > ready[-1]["due_at"]
# วัดอย่างเดียว = ไม่เขียนโพสต์
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE brands SET autopilot_content=0 WHERE id=?"), (bid,))
assert M.run_offsite(bid, llm=llm, now=now) == {"skip": "ตั้งไว้วัดอย่างเดียว"}
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE brands SET autopilot_content=1 WHERE id=?"), (bid,))
print("run_offsite: ไม่มีแผนข้าม · ตามแผน · แจ้งเตือน · ไม่ซ้ำ · เว้นระยะ · วัดอย่างเดียว OK")

# ---- หน้าเว็บ + สิทธิ์ + โพสต์แล้วนับเป็นของเรา ----
cl = TestClient(M.app)
pid = ready[0]["id"]
assert _blocked(cl.post(f"/brands/{bid}/offsite/{pid}/posted", data={"post_url": "https://www.facebook.com/x/posts/2"}, follow_redirects=False))
cl.post("/login", data={"email": "off@test.com", "password": "pw123456"})
_tok(cl, f"/brands/{bid}/offsite")
page = cl.get(f"/brands/{bid}/offsite").text
assert "โพสต์นอกเว็บ" in page and "990 บาท" in page and "คัดลอก" in page
r = cl.post(f"/brands/{bid}/offsite/{pid}/posted", data={"post_url": "https://www.facebook.com/permalink.php?story_fbid=1&id=2", "channel": "facebook"}, follow_redirects=False)
assert "msg=badurl" in r.headers["location"] and db.get_offsite_post(pid)["status"] == "ready"
before = M.citation_summary(bid)["you_answers"]
r = cl.post(f"/brands/{bid}/offsite/{pid}/posted", data={"post_url": "https://www.facebook.com/x/posts/2", "channel": "facebook"}, follow_redirects=False)
assert "msg=posted" in r.headers["location"] and db.get_offsite_post(pid)["status"] == "posted"
assert "facebook.com/x/posts/2" in av.brand_social_urls(db.get_brand(bid))
assert M.citation_summary(bid)["you_answers"] > before == 0                          # AI อ้างโพสต์นั้น = อ้างเรา
assert av.judge_mention("…", ["https://facebook.com/x/posts/2?ref=1"], "Acme", "acme.co.th", own_urls=av.brand_social_urls(db.get_brand(bid)))["cited"]
assert "facebook.com/otherpage/posts/1" not in av.brand_social_urls(db.get_brand(bid))
if len(ready) > 1:
    assert "msg=skipped" in cl.post(f"/brands/{bid}/offsite/{ready[1]['id']}/skip", follow_redirects=False).headers["location"]
# แบรนด์คนอื่นแตะไม่ได้
db.create_tenant("other@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "O")
c2 = TestClient(M.app)
c2.post("/login", data={"email": "other@test.com", "password": "pw123456"})
assert _blocked(c2.post(f"/brands/{bid}/offsite/{pid}/skip", follow_redirects=False))
assert db.get_offsite_post(pid)["status"] == "posted"
# โพสต์ของแบรนด์อื่นผ่าน URL ของแบรนด์เรา ไม่ได้
with db.get_conn() as cn:
    bid2 = cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"), (tid, "B2", "b2.com", db.now())).fetchone()["id"]
assert _blocked(cl.post(f"/brands/{bid2}/offsite/{pid}/skip", follow_redirects=False))
assert "/offsite" in cl.get(f"/brands/{bid}").text
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    main = re.search(r"<main[\s\S]*?</main>", cl.get(f"/brands/{bid}/offsite?lang={lg}").text).group(0)
    vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<pre[\s\S]*?</pre>|<[^>]+>", " ", main)
    for qq in ("ตู้สาขาไหนดี", "cloud pbx ราคา", "ระบบโทรศัพท์ออฟฟิศ"):
        vis = vis.replace(qq, "")
    left = re.findall(r"\S*[฀-๿]+\S*", vis.replace("เจอ.AI", ""))
    assert not left, (lg, left[:8])
    for s in ("เขียนโพสต์ 2 ชิ้น รอคัดลอกไปโพสต์", "เขียนโพสต์นอกเว็บ", "ครบตามแผนเดือนนี้แล้ว", "ตั้งไว้วัดอย่างเดียว",
              "📣 Acme: โพสต์ใหม่ 2 ชิ้นพร้อมให้คัดลอกไปโพสต์"):
        assert not re.search(r"[฀-๿]", I.tr(s, lg)), (lg, s, I.tr(s, lg))
print("หน้า /offsite: คิว · ลิงก์ผิดไม่รับ · โพสต์แล้วนับเป็นของเรา · สิทธิ์ · ทุกภาษา OK")
print("offsite_smoke OK")
