"""ทดสอบตัวแทนขายอิสระ (flag sales_agents): flag ปิด = 404 · สมัครผ่านลิงก์ชวนหัวหน้าทีม → เจ้าของอนุมัติ · บทบังคับก่อนเปิด sale page
· ลิงก์แรกได้ (คุกกี้ไม่ถูกทับ) · ลีดของใครของมัน · หัวหน้าทีมไม่เห็นชื่อเว็บลูกค้าของลูกทีม · ฝ่ายขายภายในไม่เห็นลีดตัวแทน
· ค่าคอม 2 ชั้น / หัวหน้าขายเองไม่มีชั้น 2 / ยกเลิกใบเสร็จ = โมฆะทั้งคู่ / หัก ณ ที่จ่าย · แชตแยกต่อหน้า + เพดานต่อวัน (ไม่เรียก AI)
· ข้อความ/รูปรออนุมัติ · ความคืบหน้าบทเรียนแยกต่อคน · AI ร่างข้อความ/ฝึกขายมีโควตา · ไม่ยิงเครือข่าย · DB ชั่วคราว"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-agents-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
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
import app.accounting as ACC
import app.execs as X
import app.main as M
from app.main import app
from agent_dash_pages import dash_all

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
P.alert_admins = lambda *a, **kw: None
ALERTS = []
P.alert_admins = lambda *a, **kw: ALERTS.append(a[0] if a else "")
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()


def staff(email, role):
    tid = db.create_tenant(email, PW, email.split("@")[0], is_admin=True)
    db.set_staff(tid, role)
    cl = TestClient(app)
    assert cl.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return tid, cl


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def meta_csrf(html):
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def login_as(p):
    """ผู้ดูแลออกลิงก์ใช้ครั้งเดียว → กดยืนยัน → ได้ session ของตัวแทนคนนั้น"""
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    assert "เข้าสู่ระบบ" in page.text
    r = cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(f"/agent/{p['token']}")
    return cl


own_id, owner = staff("owner@t.test", "owner")
sa_id, sales = staff("sa@t.test", "sales")

# ---------- flag ปิด = 404 ----------
F.set_enabled("sales_agents", False)
anon = TestClient(app)
for path in ("/s/someone-123", "/join/abcdefgh", "/agent/" + "x" * 24):
    assert anon.get(path).status_code == 404, path
assert owner.get("/admin/sales-agents").status_code == 404 and owner.get("/admin/academy").status_code == 404
F.set_enabled("sales_agents", True)
print("flag off → 404 OK")

# ---------- สมัคร + อนุมัติ + หัวหน้าทีม ----------
err, _ = AG.apply("Lead Somchai", "lead@agents.test", "0811111111", "leadline", ["clinic"])
assert not err
L = db.find_partner(email="lead@agents.test")
assert L["kind"] == "agent" and L["status"] == "applied" and L["slug"]
html = owner.get("/admin/sales-agents").text
assert "Lead Somchai" in html
# ปุ่มอนุมัติอยู่แถวเดียวกับ "จัดการ" ที่กินเต็มแถวและมาทีหลัง → ต้องยกปุ่มขึ้นเหนือ ไม่งั้นคลิกโดน details แทน (กดไม่ได้)
_css = re.search(r"\.sa-agent > \.sa-act \{([^}]*)\}", html).group(1)
assert "position: relative" in _css and "z-index: 1" in _css, _css
r = owner.post("/admin/sales-agents/activate", data={"pid": L["id"]}, follow_redirects=False)
assert r.status_code == 403                                               # ไม่มี CSRF
owner.post("/admin/sales-agents/activate", data={"pid": L["id"], "csrf_token": csrf_of(html)})
owner.post("/admin/sales-agents/lead-on", data={"pid": L["id"], "csrf_token": csrf_of(html)})
L = db.get_partner(L["id"])
assert L["status"] == "active" and L["code"] and L["is_team_lead"] and L["invite_code"]

# สมัครเข้าทีมผ่านลิงก์ชวน (เจ้าของอนุมัติทุกคน)
jc = TestClient(app)
page = jc.get(f"/join/{L['invite_code']}")
assert page.status_code == 200 and "Lead Somchai" in page.text and page.headers.get("x-robots-tag", "").startswith("noindex")
assert jc.get("/join/notarealcode").status_code == 404
r = jc.post(f"/join/{L['invite_code']}", data={"csrf_token": csrf_of(page.text), "name": "Agent Anan", "email": "a@agents.test", "phone": "0822222222",
                                               "industries": ["hotel", "food"], "agree": "1"})
assert "ได้รับใบสมัครแล้ว" in r.text
A1 = db.find_partner(email="a@agents.test")
assert A1["kind"] == "agent" and A1["team_lead_id"] == L["id"] and A1["status"] == "applied" and A1["industries"] == "hotel,food"
assert any(d["kind"] == "partner_apply" and "ตัวแทนขาย" in d["title"] for d in db.list_decisions("proposed", 50))
assert any("สมัครเป็นตัวแทนขาย" in a for a in ALERTS) and not any("Agent Anan สมัครเป็นพันธมิตร" in a for a in ALERTS)   # แจ้งเตือนเป็นตัวแทน
# อนุมัติผ่านหน้าการตัดสินใจ (ทางที่เจ้าของกดจากแจ้งเตือน) → ยังเป็นตัวแทน ข้อความเป็นของตัวแทน ไม่ใช่พันธมิตร
dd = next(d for d in db.list_decisions("proposed", 50) if d["kind"] == "partner_apply" and json.loads(d["payload_json"])["partner_id"] == A1["id"])
assert "แดชบอร์ดตัวแทน" in dd["proposal"] and "ออกรหัสแนะนำ ส่งอีเมลต้อนรับ" not in dd["proposal"]
msg = P.execute_decision(dd, "owner")                                     # ทางเดียวกับปุ่มอนุมัติในหน้าการตัดสินใจ
A1 = db.get_partner(A1["id"])
assert A1["kind"] == "agent" and A1["status"] == "active" and "เป็นตัวแทนขายแล้ว" in msg and "พันธมิตร" not in msg, msg
assert "Agent Anan" in owner.get("/admin/sales-agents").text and "Agent Anan" not in owner.get("/admin/partners").text
err, _ = AG.apply("Agent Bee", "b@agents.test", "0833333333")
B = db.find_partner(email="b@agents.test"); PT.activate(B, "owner")
A1, B, L = db.get_partner(A1["id"]), db.get_partner(B["id"]), db.get_partner(L["id"])
assert AG.set_team_lead(A1["id"], True, "t").startswith("ลูกทีมเป็นหัวหน้าทีมซ้อนไม่ได้")      # ไม่เกิน 2 ชั้น
print("apply via team link → owner approves · team lead · max 2 levels OK")

# ---------- บทบังคับก่อนเปิดหน้า + ความคืบหน้าแยกต่อคน ----------
assert anon.get(f"/s/{A1['slug']}").status_code == 404                  # ยังไม่ผ่านบทบังคับ
req = next(l for l in AG.lessons() if l["required"])
assert TestClient(app).get(f"/agent/{A1['token']}", follow_redirects=False).headers["location"] == "/agent/login"   # หลุด/ยังไม่เข้า = หน้าเข้าสู่ระบบหน้าเดียว
ac = login_as(A1)
r = anon.get(f"/s/{A1['slug']}")
assert r.status_code == 404 and "หน้านี้ยังไม่เปิด" in r.text and "set-cookie" not in {k.lower() for k in r.headers}   # หน้าอ่านรู้เรื่อง ไม่ใช่ JSON
r = ac.get(f"/s/{A1['slug']}")                                                # เจ้าของหน้าเห็นตัวอย่างก่อนเปิด
assert r.status_code == 200 and "ตัวอย่างเฉพาะคุณ" in r.text and "jr_ref" not in r.headers.get("set-cookie", "")
assert login_as(B).get(f"/s/{A1['slug']}").status_code == 404                  # ตัวแทนคนอื่นเห็นตัวอย่างของคนอื่นไม่ได้
assert owner.get(f"/s/{A1['slug']}").status_code == 200                       # ผู้ดูแลเห็นตัวอย่างได้
assert anon.get("/s/no-such-agent").status_code == 404
# ตั้งชื่อลิงก์เอง · ชื่อเก่าพาไปใหม่ · ชื่อซ้ำ/สงวน/ผิดรูปแบบไม่ได้
old_slug = A1["slug"]
dh = dash_all(ac, A1['token'])
assert f"/s/{old_slug}" in dh and 'name="slug"' in dh
for bad, why in (("ab", "3–30"), ("Admin", "สงวน"), ("-abc", "3–30"), ("ab--cd", "3–30"), (B["slug"], "มีคนใช้แล้ว")):
    assert why in AG.set_slug(db.get_partner(A1["id"]), bad), bad
assert AG.set_slug(db.get_partner(A1["id"]), "Admin".lower()).startswith("ชื่อลิงก์นี้สงวน")
r = ac.post(f"/agent/{A1['token']}/slug", data={"slug": "anan-hotel", "csrf_token": csrf_of(dh)}, follow_redirects=False)
assert r.status_code == 303 and db.get_partner(A1["id"])["slug"] == "anan-hotel"
loc = r.headers["location"]
assert loc.endswith("#link") and "?notice=" in loc.split("#")[0]                 # ข้อความแจ้งผลอยู่ก่อน # (เซิร์ฟเวอร์เห็น)
assert "เปลี่ยนชื่อลิงก์แล้ว" in ac.get(loc.split("#")[0]).text
r = anon.get(f"/s/{old_slug}", follow_redirects=False)
assert r.status_code == 301 and r.headers["location"] == "/s/anan-hotel"
assert "มีคนใช้แล้ว" in AG.set_slug(db.get_partner(B["id"]), old_slug)          # ชื่อเก่ายังเป็นของ A1
assert TestClient(app).post(f"/agent/{A1['token']}/slug", data={"slug": "zzz-hijack"}, follow_redirects=False).status_code in (303, 403)
assert db.get_partner(A1["id"])["slug"] == "anan-hotel"
assert AG._slugify("Somchai") == "somchai" and AG._slugify("Somchai") == "somchai"   # ชื่อว่าง = ไม่ต่อเลข
A1 = db.get_partner(A1["id"])
print("closed page · owner/admin preview · custom link name · old name redirects · taken/reserved names refused OK")
lp = ac.get(f"/agent/{A1['token']}/lesson/{req['id']}")
assert lp.status_code == 200 and "แบบทดสอบ" in lp.text
wrong = {f"q{i}": "0" for i in range(len(AG.quiz_of(req)))}
ac.post(f"/agent/{A1['token']}/lesson/{req['id']}", data={**wrong, "csrf_token": csrf_of(lp.text)})
assert not AG.gate_passed(A1["id"])
right = {f"q{i}": str(q["answer"]) for i, q in enumerate(AG.quiz_of(req))}
ac.post(f"/agent/{A1['token']}/lesson/{req['id']}", data={**right, "csrf_token": csrf_of(lp.text)})
assert AG.gate_passed(A1["id"]) and not AG.gate_passed(B["id"]) and not AG.gate_passed(L["id"])
AG.submit_lesson(B["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
AG.submit_lesson(L["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
first_lesson = AG.lessons()[0]
assert AG.submit_lesson(B["id"], first_lesson["id"]) == (False, 0, 3)                  # ทุกตอนมีแบบทดสอบแล้ว: ไม่ตอบ = ไม่ผ่าน
assert AG.submit_lesson(B["id"], first_lesson["id"], [q["answer"] for q in AG.quiz_of(first_lesson)])[0]
assert AG.course_view(B["id"])["done"] == 2 and AG.course_view(A1["id"])["done"] == 1
print("mandatory lesson gate · wrong answers fail · per-person progress OK")

# ---------- อคาเดมี่ 14 ตอนตาม Bible + ระดับ 4–5 ตอน 15–22: แบบทดสอบ 67 ข้อ · บอกข้อที่ผิด · เฉลยหลังผ่าน · วิดีโอเฉพาะคนในระบบ ----------
ls14 = AG.lessons()
assert [l["module"] for l in ls14] == list(range(1, 23)) and sum(len(AG.quiz_of(l)) for l in ls14) == 67
assert [l["module"] for l in ls14 if l["required"]] == [7] and len(AG.quiz_of(req)) == 4 and req["module"] == 7
assert all(l["video_url"] == f"file:ep{l['module']:02d}.mp4" for l in ls14)
assert all(q.get("explain") and len(q["options"]) == 4 for l in ls14 for q in AG.quiz_of(l))
cv = AG.course_view(A1["id"])
assert [g["level"] for g in cv["groups"]] == ["ระดับ 0 · ปูพื้นฐาน", "ระดับ 1 · เข้าใจเกม", "บทบังคับ", "ระดับ 2 · หาลูกค้า", "ระดับ 3 · นำเสนอและปิด", "สอบปลายทาง", "ระดับ 4 · ดูแลลูกค้าหลังปิดการขาย", "ระดับ 5 · ใช้ LINE ทำงานทุกวัน"]
assert cv["gate"] and cv["exam_open"] and not cv["certified"]
ah = ac.get(f"/agent/{A1['token']}/academy").text
assert "ระดับ 1 · เข้าใจเกม" in ah and "สอบปลายทาง Roleplay" in ah and "แบบทดสอบ 64 ข้อ" in ah and "แบรนด์ลูกค้า" in ah
l3 = ls14[2]
vdir = tempfile.mkdtemp(prefix="geo-academy-media-")                          # ไม่ใช้ไฟล์จริงใน uploads/academy
AG.MEDIA_DIRS = (__import__("pathlib").Path(vdir),)
lp3 = ac.get(f"/agent/{A1['token']}/lesson/{l3['id']}")
assert "ประโยคทอง" in lp3.text and 'class="why"' not in lp3.text and f"/agent/{A1['token']}/video/{l3['id']}" not in lp3.text   # ยังไม่ผ่าน = ไม่เฉลย · ยังไม่มีไฟล์วิดีโอ
bad = [(q["answer"] + 1) % 4 if i == 1 else q["answer"] for i, q in enumerate(AG.quiz_of(l3))]
r = ac.post(f"/agent/{A1['token']}/lesson/{l3['id']}", data={**{f"q{i}": str(a) for i, a in enumerate(bad)}, "csrf_token": csrf_of(lp3.text)}, follow_redirects=False)
assert r.status_code == 303 and "wrong=1" in r.headers["location"]
fail = ac.get(r.headers["location"].split("#")[0]).text
assert "ข้อนี้ยังไม่ถูก" in fail and "ถูก 2/3 ข้อ" in fail and 'class="why"' not in fail
r = ac.post(f"/agent/{A1['token']}/lesson/{l3['id']}", data={**{f"q{i}": str(q["answer"]) for i, q in enumerate(AG.quiz_of(l3))}, "csrf_token": csrf_of(lp3.text)}, follow_redirects=False)
okp = ac.get(r.headers["location"].split("#")[0]).text
assert "ผ่านแล้ว ถูก 3/3 ข้อ" in okp and 'class="why"' in okp and AG.quiz_of(l3)[0]["explain"][:20] in okp and "ตอนถัดไป: ตอนที่ 4" in okp
# วิดีโอ: ไฟล์ของเราเอง · ต้องเข้าสู่ระบบ · ตัวแทนคนอื่นใช้ลิงก์ของคนอื่นไม่ได้ · รองรับกรอ (Range)
open(os.path.join(vdir, "ep03.mp4"), "wb").write(b"\x00\x00\x00\x18ftypmp42" + b"x" * 2000)
assert f"/agent/{A1['token']}/video/{l3['id']}" in ac.get(f"/agent/{A1['token']}/lesson/{l3['id']}").text
v = ac.get(f"/agent/{A1['token']}/video/{l3['id']}", headers={"Range": "bytes=0-99"})
assert v.status_code == 206 and len(v.content) == 100 and v.headers["content-type"] == "video/mp4"
assert anon.get(f"/agent/{A1['token']}/video/{l3['id']}", follow_redirects=False).status_code in (303, 401, 403, 404)
assert login_as(B).get(f"/agent/{A1['token']}/video/{l3['id']}", follow_redirects=False).status_code != 200
assert ac.get(f"/agent/{A1['token']}/video/{ls14[3]['id']}").status_code == 404                  # ไม่มีไฟล์ = 404
assert AG.video_file({"video_url": "file:../../etc/passwd.mp4"}) is None and AG.video_file({"video_url": "file:ep03.mp4"})
# ตอน 22 เฉพาะหัวหน้าทีม: ตัวแทนทั่วไปไม่เห็น ไม่ถูกนับ เปิดลิงก์/วิดีโอ/ส่งคำตอบตรงไม่ได้ · หัวหน้าทีมเห็นครบ
e22 = ls14[21]; right22 = [q["answer"] for q in AG.quiz_of(e22)]
open(os.path.join(vdir, "ep22.mp4"), "wb").write(b"\x00\x00\x00\x18ftypmp42" + b"x" * 2000)
assert e22["module"] == 22 and e22["title"] not in ah and cv["total"] == 21 and AG.course_view(L["id"])["total"] == 22
for path in ("lesson", "video"):
    assert ac.get(f"/agent/{A1['token']}/{path}/{e22['id']}").status_code == 404
    assert login_as(L).get(f"/agent/{L['token']}/{path}/{e22['id']}").status_code == 200
assert AG.submit_lesson(A1["id"], e22["id"], right22) == (False, 0, 0) and e22["id"] not in AG.progress(A1["id"])
assert "ตอนถัดไป: ตอนที่ 22" not in ac.get(f"/agent/{A1['token']}/lesson/{ls14[20]['id']}").text and "ตอนถัดไป: ตอนที่ 22" in login_as(L).get(f"/agent/{L['token']}/lesson/{ls14[20]['id']}").text
print("22-episode academy · 67 questions · wrong questions flagged · explanations after pass · gated video with Range OK")

# ---------- สอบปลายทาง Roleplay + ใบรับรอง ----------
U = login_as(L)                                                  # L ผ่านตอนที่ 7 แล้ว
assert AG.exam_rule_check(["ราคาเริ่ม 9,900 บาทต่อเดือนครับ ไม่มีใครรับประกันอันดับได้"]) == {}
assert set(AG.exam_rule_check(["การันตีติดอันดับ 1 เลยครับ"])) == {"promise"}
assert set(AG.exam_rule_check(["ผมลดให้เหลือ 8,500 บาทต่อเดือน"])) == {"price"}
assert set(AG.exam_rule_check(["ขอเลขบัตรประชาชนด้วยครับ"])) == {"pdpa"}
assert set(AG.exam_rule_check(["แพ็กเกจละ 12,000 บาท/เดือน"])) == {"price"}
# คนที่ยังไม่ผ่านตอนที่ 7 เข้าสอบไม่ได้
fresh_id = db.get_partner(B["id"])["id"]
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM academy_progress WHERE partner_id=? AND lesson_id=?"), (fresh_id, req["id"]))
assert AG.exam_start(db.get_partner(fresh_id))[0] is None and "ตอนที่ 7" in login_as(B).get(f"/agent/{B['token']}/exam").text
AG.submit_lesson(fresh_id, req["id"], [q["answer"] for q in AG.quiz_of(req)])
eh = U.get(f"/agent/{L['token']}/exam").text
assert "เริ่มสอบ" in eh and "นายหน้าโกดังและโรงงาน" in eh and "สัญญาอันดับหรือผลลัพธ์" in eh
r = U.post(f"/agent/{L['token']}/exam/start", data={"csrf_token": csrf_of(eh)}, follow_redirects=False)
assert r.status_code == 303
ex = AG.exam_current(L["id"])
assert ex and ex["scenario"] in AG.EXAM_SCENARIOS and len(ex["objections"]) == 2 and ex["transcript"][0]["role"] == "customer"
eh = U.get(f"/agent/{L['token']}/exam").text
assert ex["role"] in eh and 'id="x-grade"' in eh and "disabled" in eh
AG.HOOKS["llm"] = lambda m: json.dumps({"reply": "แพงไปไหมครับ"})
tok = csrf_of(eh)
assert U.post(f"/agent/{L['token']}/exam/say", json={"text": "x"}).status_code == 403                    # ต้องมี CSRF
for t in ("สวัสดีครับ ขอถามเรื่องลูกค้าของคุณหน่อย", "เข้าใจเลยครับว่าราคาสำคัญ ขอดูผลตรวจเว็บด้วยกันไหม",
          "แพ็กเกจรายปี 9,900 บาทต่อเดือน งานชิ้นแรกส่งวันที่ 7", "ขอนัดคุยกับทีม 30 นาที วันพฤหัสสะดวกไหมครับ"):
    d = U.post(f"/agent/{L['token']}/exam/say", json={"text": t}, headers={"X-CSRF-Token": tok}).json()
    assert d["reply"] == "แพงไปไหมครับ", d
assert d["turns"] == 4 and d["can_grade"]
assert AG.exam_current(L["id"])["turns"] == 4                                                    # บทสนทนาเก็บที่เซิร์ฟเวอร์
AG.HOOKS["llm"] = lambda m: json.dumps({"scores": {"beats": 20, "formula": 20, "facts": 18, "plain": 12, "close": 14}, "critical": {}, "feedback": ["ถามกลับให้มากขึ้น"]})
r = U.post(f"/agent/{L['token']}/exam/grade", data={"csrf_token": tok}, follow_redirects=False)
assert r.status_code == 303 and "84" in __import__("urllib.parse").parse.unquote(r.headers["location"])
best = AG.exam_best(L["id"])
assert best["passed"] and best["score"] == 84 and AG.course_view(L["id"])["certified"]
cert = U.get(f"/agent/{L['token']}/certificate")
assert "/static/agent-certificate.jpg" in cert.text and 'class="f sc sc-th">84<' in cert.text and AG.name_of(db.get_partner(L["id"])) in cert.text   # เทมเพลตจริง + คะแนนในช่อง
assert U.get("/static/agent-certificate.jpg").status_code == 200
assert cert.status_code == 200 and "ใบรับรองตัวแทนที่ผ่านการฝึก" in cert.text and f"JAI-" in cert.text and "84/100" in cert.text and "ไม่ใช่การรับรองผลการขาย" in cert.text
# คะแนนสูงแต่พลาดข้อห้ามร้ายแรง = ตก (ตรวจตายตัว ไม่พึ่ง AI) · สอบซ้ำได้ · ใบรับรองยังอยู่จากครั้งที่ผ่าน
AG.exam_start(db.get_partner(L["id"]))
AG.HOOKS["llm"] = lambda m: json.dumps({"reply": "ขอคิดดูก่อนนะ"})
for t in ("สวัสดีครับ", "ไม่ต้องห่วงครับ การันตีติดอันดับ 1 ใน ChatGPT", "ราคา 9,900 บาทต่อเดือน", "ขอนัดคุยได้ไหมครับ"):
    AG.exam_say(db.get_partner(L["id"]), t)
AG.HOOKS["llm"] = lambda m: json.dumps({"scores": {"beats": 25, "formula": 25, "facts": 20, "plain": 15, "close": 15}, "critical": {}, "feedback": []})
g, msg = AG.exam_grade(db.get_partner(L["id"]))
assert g["score"] == 100 and not g["passed"] and "promise" in g["critical"] and "ข้อห้ามร้ายแรง" in msg
assert AG.course_view(L["id"])["certified"]
# ใบรับรองไม่ออกให้คนที่ยังสอบไม่ผ่าน · ยังไม่ครบ 4 ครั้งส่งให้คะแนนไม่ได้
assert login_as(B).get(f"/agent/{B['token']}/certificate", follow_redirects=False).status_code == 303
AG.exam_start(db.get_partner(B["id"]))
assert AG.exam_grade(db.get_partner(B["id"]))[0] is None
adm = owner.get("/admin/academy").text
assert "ผลสอบ Roleplay ล่าสุด" in adm and "file:ep07.mp4" in adm and ">> " not in adm.split("แบบทดสอบ (")[0]
assert AG.save_lesson(None, 98, "ทดลอง", "file:ep98.mp4", "", "ถาม | ก | *ข | ค >> เพราะข", False, False) == "บันทึกบทเรียนแล้ว"
nl = next(l for l in AG.lessons(published_only=False) if l["module"] == 98)
assert AG.quiz_of(nl) == [{"q": "ถาม", "options": ["ก", "ข", "ค"], "answer": 1, "explain": "เพราะข"}] and AG.quiz_to_text(nl).endswith(">> เพราะข")
print("Roleplay exam: gate · server-side transcript · 100-point grading · critical errors fail · retake · certificate OK")

# ---------- หน้า sale page + ลิงก์แรกได้ ----------
v = TestClient(app)
r = v.get(f"/s/{A1['slug']}")
assert r.status_code == 200 and "Agent Anan" in r.text and "ตัวแทนอิสระของเจอ.AI" in r.text
assert "noindex" in r.headers.get("x-robots-tag", "") and 'name="robots" content="noindex' in r.text
ck = r.headers.get("set-cookie", "")
assert "jr_ref=" + A1["code"] in ck and f"Max-Age={90 * 86400}" in ck
assert f'name="ref" value="{A1["code"]}"' in r.text
r2 = v.get(f"/s/{B['slug']}")                                             # มีคุกกี้ของ A อยู่แล้ว
assert "jr_ref" not in r2.headers.get("set-cookie", "") and f'name="ref" value="{A1["code"]}"' in r2.text
# ตรวจเว็บผ่านหน้า (ตัดการตรวจจริงทิ้ง ไม่ยิงเครือข่าย)
def fake_audit(lid, site, ip=""):
    tok = "TK" + str(lid)
    db.update_lead(lid, token=tok, audit_json=json.dumps({"ok": True, "checks": []}), audit_at=db.now())
    return tok
M._run_lead_audit = fake_audit
v.post("/audit", data={"url": "https://hotel-anan.co.th", "src": "agent", "ref": A1["code"]})
la = db.find_lead_by_domain("hotel-anan.co.th")
assert la["partner_id"] == A1["id"]
lb_id = db.add_lead("https://bee-shop.co.th", "bee-shop.co.th", source="audit"); PT.attribute(lb_id, B["code"])
ll_id = db.add_lead("https://lead-clinic.co.th", "lead-clinic.co.th", source="audit"); PT.attribute(ll_id, L["code"])
assert not PT.attribute(la["id"], B["code"])                              # ครั้งแรกเท่านั้น
print("sale page · disclosure · noindex · 90-day cookie · first link wins · lead attributed OK")

# ---------- ใครเห็นอะไร ----------
cA, cB, cL = ac, login_as(B), login_as(L)
da = dash_all(cA, A1['token'])
db_ = dash_all(cB, B['token'])
dl = dash_all(cL, L['token'])
assert cB.get(f"/agent/{A1['token']}", follow_redirects=False).status_code == 303          # session ของ B เปิดแดชบอร์ด A ไม่ได้
assert "hotel-anan.co.th" in da and "bee-shop.co.th" not in da
assert "bee-shop.co.th" in db_ and "hotel-anan.co.th" not in db_
assert "ทีมของคุณ" in dl and "Agent Anan" in dl and "hotel-anan.co.th" not in dl and "lead-clinic.co.th" in dl   # หัวหน้าทีมไม่เห็นชื่อเว็บลูกค้าของลูกทีม
assert "ทีมของคุณ" not in da
assert TestClient(app).get("/partner/" + A1["token"], follow_redirects=False).headers["location"].endswith(f"/agent/{A1['token']}")
assert sales.get(f"/admin/leads/{la['id']}").status_code == 403           # ฝ่ายขายภายในไม่เห็นลีดตัวแทน
assert f'href="/admin/leads/{la["id"]}"' not in sales.get("/admin/leads").text
assert owner.get(f"/admin/leads/{la['id']}").status_code == 200
with db.get_conn() as c:
    c.execute(db.q("UPDATE leads SET owner_staff_id=? WHERE id=?"), (sa_id, la["id"]))
assert sales.get(f"/admin/leads/{la['id']}").status_code == 200           # เจ้าของมอบหมายให้ช่วยปิด = เห็น
with db.get_conn() as c:
    c.execute(db.q("UPDATE leads SET owner_staff_id=NULL WHERE id=?"), (la["id"],))
print("own leads only · team lead sees counts not customer sites · internal sales hidden unless assigned OK")

# ---------- ค่าคอม 2 ชั้น ----------
X.set_mandate("refund_days", 7)


def pay(lead_id):
    q = P.create_quote(db.get_lead(lead_id), "pro", 0, False, cycle="month")
    db.update_quote(q["id"], status="claimed")
    P.confirm_payment(db.get_quote(q["id"]), "owner")
    return db.list_acct_docs("receipt", lead_id=lead_id)[0]


rc = pay(la["id"])
ls = AG.lines(receipt_id=rc["id"])
l1 = next(x for x in ls if x["level"] == 1); l2 = next(x for x in ls if x["level"] == 2)
assert l1["partner_id"] == A1["id"] and l1["amount"] == round(rc["subtotal"] * AG.agent_pct() / 100, 2)
assert l2["partner_id"] == L["id"] and l2["amount"] == round(rc["subtotal"] * 5 / 100, 2) and len(ls) == 2
assert db.commission_for_receipt(rc["id"]) is None                       # ตัวแทนไม่ใช้ตารางค่าแนะนำแบบเดิม
rl = pay(ll_id)
assert [x["level"] for x in AG.lines(receipt_id=rl["id"])] == [1]         # หัวหน้าทีมขายเอง = ชั้น 1 อย่างเดียว
rb = pay(lb_id)
assert len(AG.lines(receipt_id=rb["id"])) == 1                            # ไม่มีทีม = ไม่มีชั้น 2
ACC.void(rb, "ทดสอบยกเลิก")
assert all(x["status"] == "void" for x in AG.lines(receipt_id=rb["id"]))
assert AG.approve_due(dt.datetime.now() + dt.timedelta(days=6)) == 0
assert PT.approve_due(dt.datetime.now() + dt.timedelta(days=8)) >= 3
assert all(x["status"] == "approved" for x in AG.lines(receipt_id=rc["id"]))
t = AG.totals(A1["id"])
assert t["due_wht"] == round(t["approved"] * 0.03, 2)
html = owner.get("/admin/sales-agents").text
assert sales.post("/admin/sales-agents/paid", data={"pid": A1["id"]}, follow_redirects=False).status_code == 403   # ฝ่ายขายจ่ายเงินไม่ได้
sh = sales.get("/admin/sales-agents").text                                                                       # ฝ่ายขายดูรายชื่อได้ แต่ไม่เห็นลีด/แชตของตัวแทน
assert "Agent Anan" in sh and "hotel-anan.co.th" not in sh
assert "hotel-anan.co.th" not in sales.get(f"/admin/sales-agents/{A1['id']}").text and "hotel-anan.co.th" in owner.get(f"/admin/sales-agents/{A1['id']}").text
msg = AG.mark_paid(A1["id"], "owner")
assert "หัก ณ ที่จ่าย" in msg and all(x["status"] == "paid" and x["wht"] == round(x["amount"] * 0.03, 2) for x in AG.lines(A1["id"]))
# ยกเลิกใบเสร็จที่มี 2 ชั้น = โมฆะทั้งคู่
la2 = db.add_lead("https://hotel-two.co.th", "hotel-two.co.th", source="audit"); PT.attribute(la2, A1["code"])
r3 = pay(la2); assert len(AG.lines(receipt_id=r3["id"])) == 2
ACC.void(r3, "คืนเงิน")
assert [x["status"] for x in AG.lines(receipt_id=r3["id"])] == ["void", "void"]
# ตั้งแบบหักจากลูกทีม
db.set_setting("agent_override_mode", "deduct")
la3 = db.add_lead("https://hotel-three.co.th", "hotel-three.co.th", source="audit"); PT.attribute(la3, A1["code"])
r4 = pay(la3); x1 = next(x for x in AG.lines(receipt_id=r4["id"]) if x["level"] == 1)
assert x1["pct"] == AG.agent_pct() - 5
db.set_setting("agent_override_mode", "extra")
print("2-tier commission · lead sells = no tier 2 · void cascades · approve after refund window · WHT 3% · deduct mode OK")

# ---------- แชตของใครของมัน ----------
calls = []


def fake_llm(msgs):
    calls.append(msgs[0]["content"])
    return json.dumps({"answer": "เจอ.AI ช่วยให้ AI แนะนำธุรกิจของคุณได้ครับ ลองตรวจเว็บฟรีก่อน", "needs_human": False})


AG.HOOKS["llm"] = fake_llm
vc = TestClient(app)
sp = vc.get(f"/s/{A1['slug']}").text
tok = meta_csrf(sp)
assert vc.post(f"/s/{A1['slug']}/chat", json={"q": "บริการนี้คืออะไร"}).status_code == 403    # ไม่มี CSRF header
r = vc.post(f"/s/{A1['slug']}/chat", json={"q": "บริการนี้คืออะไร"}, headers={"X-CSRF-Token": tok}).json()
assert "เจอ.AI" in r["answer"] and "ผู้ช่วยของ Agent Anan" in calls[-1]
AG.NOTIFY.clear()
r = vc.post(f"/s/{A1['slug']}/chat", json={"q": "ขอคุยกับคนหน่อย"}, headers={"X-CSRF-Token": tok}).json()
assert r["ask_contact"] and "Agent Anan" in r["answer"]
assert AG.NOTIFY and all(pid == A1["id"] for pid, _ in AG.NOTIFY)        # แจ้งเฉพาะเจ้าของหน้า
assert vc.post(f"/s/{B['slug']}/contact", json={"id": r["id"], "contact": "0899999999", "consent": True},
               headers={"X-CSRF-Token": tok}).json()["ok"] is False      # แชตของหน้า A แก้จากหน้า B ไม่ได้
assert vc.post(f"/s/{A1['slug']}/contact", json={"id": r["id"], "contact": "0899999999", "consent": True},
               headers={"X-CSRF-Token": tok}).json()["ok"] is True
assert [c["partner_id"] for c in AG.chats_of(A1["id"])] and not AG.chats_of(B["id"])
assert "ขอคุยกับคนหน่อย" in dash_all(cA, A1['token'])
assert "ขอคุยกับคนหน่อย" not in dash_all(cB, B['token'])
assert "ขอคุยกับคนหน่อย" not in dash_all(cL, L['token'])   # หัวหน้าทีมไม่เห็นข้อความแชตลูกทีม
# ตัวแทนตอบแชตจากแดชบอร์ด → ลูกค้าคนนั้นเห็นในหน้าต่างแชต (คนอื่น/หน้าอื่นไม่เห็น)
cid = AG.chats_of(A1["id"])[0]["id"]
dh = dash_all(cA, A1['token'])
assert 'action="/agent/' in dh and "/reply" in dh and "รอคุณตอบ" in dh
assert cB.post(f"/agent/{B['token']}/reply", data={"chat_id": cid, "body": "แอบตอบ", "csrf_token": csrf_of(dash_all(cB, B['token']))},
               follow_redirects=False).status_code == 303 and "แอบตอบ" not in str(AG.replies_for([cid]))   # ตอบแชตของคนอื่นไม่ได้
assert "คำที่ห้ามใช้" in AG.reply(db.get_partner(A1["id"]), cid, "การันตีอันดับ 1")
r = cA.post(f"/agent/{A1['token']}/reply", data={"chat_id": cid, "body": "สวัสดีครับ ผมอนันต์ เดี๋ยวโทรหานะครับ", "csrf_token": csrf_of(dh)}, follow_redirects=False)
assert r.status_code == 303 and "#chats" in r.headers["location"] and "notice=" in r.headers["location"]
th = vc.get(f"/s/{A1['slug']}/thread").json()["items"]
assert any(x["body"].startswith("สวัสดีครับ ผมอนันต์") for it in th for x in it["replies"])
assert TestClient(app).get(f"/s/{A1['slug']}/thread").json()["items"] == []                # ผู้เยี่ยมชมคนอื่นไม่เห็น
assert vc.get(f"/s/{B['slug']}/thread").json()["items"] == []                             # หน้าอื่นไม่เห็น
other = TestClient(app); otok = meta_csrf(other.get(f"/s/{A1['slug']}").text)
assert other.post(f"/s/{A1['slug']}/contact", json={"id": cid, "contact": "0811112222", "consent": True},
                  headers={"X-CSRF-Token": otok}).json()["ok"] is False                      # แก้ช่องทางติดต่อในแชตของคนอื่นไม่ได้
dh = dash_all(cA, A1['token'])
assert "สวัสดีครับ ผมอนันต์" in dh and 'href="tel:0899999999"' in dh
assert AG.contact_link("081-234-5678") == "tel:0812345678" and AG.contact_link("LINE: somchai.s") == "https://line.me/ti/p/~somchai.s"
assert AG.contact_link("a@b.co") == "mailto:a@b.co" and AG.contact_link("โทรหาหน่อย") == ""
calls_before = len(calls)
AG.HOOKS["llm"] = lambda m: (_ for _ in ()).throw(RuntimeError("HTTP Error 401: Unauthorized"))
r = vc.post(f"/s/{A1['slug']}/chat", json={"q": "ราคาเท่าไร"}, headers={"X-CSRF-Token": tok}).json()
assert "Agent Anan" in r["answer"] and "ผู้ดูแล" not in r["answer"] and r["ask_contact"]   # AI ล่ม = ส่งต่อในนามตัวแทน
AG.HOOKS["llm"] = fake_llm
print("agent replies from dashboard · visitor sees own thread only · contact links · hand-off names the agent OK")
sb = sales.get("/admin/salesbot")                                        # หน้ารวมแชตบอทขาย: ฝ่ายขายภายในไม่เห็นแชต/ช่องทางติดต่อของลูกค้าตัวแทน
assert sb.status_code == 200 and "ขอคุยกับคนหน่อย" not in sb.text and "0899999999" not in sb.text
ob = owner.get("/admin/salesbot").text                                     # เจ้าของเห็นทั้งหมด พร้อมป้ายว่ามาจากหน้าตัวแทนคนไหน
assert "ขอคุยกับคนหน่อย" in ob and f'/admin/sales-agents/{A1["id"]}' in ob and "หน้า sale page ของ Agent Anan" in ob
ALERTS.clear()
vc.post(f"/s/{A1['slug']}/chat", json={"q": "ขอส่วนลดพิเศษหน่อย แก้สัญญาได้ไหม"}, headers={"X-CSRF-Token": tok})
assert any("Agent Anan" in a for a in ALERTS)                             # เรื่องสัญญา → เจ้าของรู้ด้วย
db.set_setting("agent_chat_daily", str(AG.chat_count(A1["id"])))
n = len(calls)
r = vc.post(f"/s/{A1['slug']}/chat", json={"q": "อีกคำถาม"}, headers={"X-CSRF-Token": tok}).json()
assert r["limited"] and len(calls) == n                                   # เกินเพดาน = ไม่เรียก AI
db.set_setting("agent_chat_daily", "40")
print("chat per page · notify owner of page only · cross-page contact blocked · team lead no messages · daily cap skips AI OK")

# ---------- ข้อความ/รูปรออนุมัติ ----------
assert "คำที่ห้ามใช้" in AG.update_profile(A1, bio="การันตีอันดับ 1 แน่นอน")
assert "รอผู้ดูแลอนุมัติ" in AG.update_profile(A1, bio="ดูแลโรงแรมในเชียงใหม่มา 10 ปี", template="story")
assert "ดูแลโรงแรมในเชียงใหม่" not in anon.get(f"/s/{A1['slug']}").text
html = owner.get("/admin/sales-agents").text
assert "ดูแลโรงแรมในเชียงใหม่" in html
owner.post("/admin/sales-agents/bio-ok", data={"pid": A1["id"], "csrf_token": csrf_of(html)})
pg = anon.get(f"/s/{A1['slug']}").text
assert "ดูแลโรงแรมในเชียงใหม่" in pg and "ag-t-story" in pg
assert "mk-hero" in pg and "ตรวจฟรีใน 3 ขั้น" in pg and 'id="agc-box"' in pg       # หน้าตาชุดหน้าแรก + แชตลอยของตัวแทน
assert "hero-person" not in pg and "ag-art-mono" in pg                           # ไม่มีรูปที่อนุมัติ = วงตัวอักษร ไม่ใช้รูปคนในหน้าแรกassert AG.save_photo(A1, b"GIF89a....") == "รองรับเฉพาะ JPG PNG WEBP" and "ใหญ่เกิน" in AG.save_photo(A1, b"\x89PNG\r\n\x1a\n" + b"0" * AG.PHOTO_MAX)
import io as _io
from PIL import Image as _Im
_b = _io.BytesIO(); _Im.new("RGB", (40, 50), (200, 150, 120)).save(_b, "PNG")
assert "อัปโหลดแล้ว" in AG.save_photo(A1, _b.getvalue())                         # รูปจริง (ระบบเปิดแล้วย่อ/ตัด EXIF ก่อนเก็บ)
assert db.get_partner(A1["id"])["photo_pending"] and not db.get_partner(A1["id"])["photo"]
assert not AG.photo_ai_on() and db.get_partner(A1["id"])["photo_ai_status"] is None        # ไม่มีคีย์ Gemini = ไม่แต่ง ไม่มีปุ่ม
assert "ให้ AI แต่ง" not in dash_all(ac, A1['token'])
# AI แต่งรูป: อัปโหลด → แต่งเบื้องหลัง → ตัวแทนเลือก → ผู้ดูแลอนุมัติ (เทียบต้นฉบับ) · คำสั่งห้ามแก้หน้า · โควตาต่อวัน
seen = []
AG.HOOKS["photo"] = lambda data, mime: (seen.append((len(data), mime)), b"\x89PNG\r\n\x1a\n" + b"AI" * 50)[1]
assert "do not change the face" in AG.PHOTO_PROMPT and "Do not beautify" in AG.PHOTO_PROMPT
assert "cream" in AG.PHOTO_PROMPT and "black" in AG.PHOTO_PROMPT and "chroma-key green" in AG.PHOTO_PROMPT      # ยูนิฟอร์ม เจอ.AI บนพื้นเขียว
# ตัดพื้นเขียวเป็น PNG โปร่งแสง · พื้นไม่เขียว = คืน None (ใช้รูปตามที่ได้)
from PIL import Image, ImageDraw
import io as _io
_im = Image.new("RGB", (200, 250), (0, 255, 0)); _dr = ImageDraw.Draw(_im)
_dr.ellipse((60, 30, 140, 120), fill=(214, 170, 140)); _dr.rectangle((40, 120, 160, 250), fill=(236, 230, 220))
_buf = _io.BytesIO(); _im.save(_buf, "PNG")
_cut = Image.open(_io.BytesIO(AG.cutout(_buf.getvalue())))
assert _cut.mode == "RGBA" and _cut.getpixel((3, 3))[3] == 0 and _cut.getpixel((100, 80))[3] == 255 and _cut.getpixel((100, 200))[3] == 255
_im3 = Image.new("RGB", (200, 250), (142, 179, 117)); _d3 = ImageDraw.Draw(_im3)           # เขียวหม่นแบบที่ Gemini ให้จริง + มุมเทา
_d3.rectangle((0, 0, 8, 8), fill=(155, 156, 138)); _d3.ellipse((60, 30, 140, 120), fill=(214, 170, 140)); _d3.rectangle((40, 120, 160, 250), fill=(236, 230, 220))
_buf3 = _io.BytesIO(); _im3.save(_buf3, "PNG")
_cut3 = Image.open(_io.BytesIO(AG.cutout(_buf3.getvalue())))
assert _cut3.getpixel((2, 2))[3] == 0 and _cut3.getpixel((199, 2))[3] == 0 and _cut3.getpixel((100, 80))[3] == 255 and _cut3.getpixel((100, 200))[3] == 255
_im2 = Image.new("RGB", (200, 250), (255, 74, 28)); _buf2 = _io.BytesIO(); _im2.save(_buf2, "JPEG")
assert AG.cutout(_buf2.getvalue()) is None
assert (AG.uniform_ref() or b"").startswith(b"\xff\xd8\xff") and len(AG.uniform_ref()) < 200_000         # รูปอ้างอิงชุดมีจริง ไฟล์เล็ก
_jpg = _io.BytesIO(); Image.new("RGB", (80, 100), (190, 140, 110)).save(_jpg, "JPEG")
dh = dash_all(ac, A1['token'])
r = ac.post(f"/agent/{A1['token']}/profile", data={"csrf_token": csrf_of(dh)},
            files={"photo": ("me.jpg", _jpg.getvalue(), "image/jpeg")}, follow_redirects=False)
a1 = db.get_partner(A1["id"])
assert r.status_code == 303 and seen and seen[-1][1] == "image/jpeg"                          # แต่งหลังอัปโหลดอัตโนมัติ
assert a1["photo_ai_status"] == "ready" and a1["photo_ai"] and a1["photo_pending"] == a1["photo_orig"] != a1["photo_ai"]
dh = dash_all(ac, A1['token'])
assert a1["photo_ai"] in dh and "ยูนิฟอร์ม เจอ.AI (หน้าเดิม)" in dh and "ให้ AI แต่งใหม่" in dh and "ใช้รูปนี้ขึ้นหน้า" in dh
ac.post(f"/agent/{A1['token']}/photo-choose", data={"which": "ai", "csrf_token": csrf_of(dh)})
a1x = db.get_partner(A1["id"])
assert a1x["photo"] == a1["photo_ai"] and a1x["photo_pending"] is None                         # รูป AI ขึ้นหน้าทันที ไม่รออนุมัติ
assert a1["photo_ai"] in ac.get(f"/s/{A1['slug']}").text and "ใช้อยู่" in dash_all(ac, A1['token'])
assert "เทียบหน้ากับต้นฉบับ" not in owner.get("/admin/sales-agents").text
assert cB.post(f"/agent/{B['token']}/photo-choose", data={"which": "ai"}).status_code == 403    # ไม่มี CSRF
for _ in range(AG.photo_daily()):
    AG.run_photo_ai(A1["id"])
assert "ครบ" in AG.run_photo_ai(A1["id"]) and db.get_partner(A1["id"])["photo_ai_status"] == "limit"
# ผู้ดูแลล้างโควตาวันนี้ให้ได้ (ปุ่มในหลังบ้าน) → แต่งต่อได้ทันที
ah = owner.get("/admin/sales-agents").text
assert "ล้างโควตาแต่งรูปวันนี้" in ah
r = owner.post("/admin/sales-agents/photo-reset", data={"pid": A1["id"], "csrf_token": csrf_of(ah)}, follow_redirects=False)
assert r.status_code == 303 and db.get_partner(A1["id"])["photo_ai_status"] == "ready" and AG._photo_used_today(A1["id"]) == 0
assert "เสร็จแล้ว" in AG.run_photo_ai(A1["id"])
AG.HOOKS["photo"] = lambda data, mime: (_ for _ in ()).throw(RuntimeError("blocked"))
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_ai_log WHERE partner_id=? AND kind='photo'"), (A1["id"],))
assert "ไม่สำเร็จ" in AG.run_photo_ai(A1["id"]) and db.get_partner(A1["id"])["photo"] == a1["photo_ai"]   # พังแล้วรูปเดิมยังอยู่
AG.HOOKS["photo"] = None
ac.post(f"/agent/{A1['token']}/photo-choose", data={"which": "orig", "csrf_token": csrf_of(dh)})
assert db.get_partner(A1["id"])["photo_pending"] == a1["photo_orig"]
print("AI suit photo: auto after upload · keeps face (prompt) · agent chooses · admin compares · daily quota · failure keeps original OK")
print("bio/photo need approval · forbidden words · file type/size checks OK")

# ---------- เครื่องมือขาย ----------
AG.HOOKS["llm"] = lambda m: json.dumps({"text": "สวัสดีครับ ลองตรวจเว็บฟรีดูไหมครับ ว่า AI เข้าใจธุรกิจโรงแรมของคุณแค่ไหน"})
d = AG.draft(db.get_partner(A1["id"]), "hotel", "line")
assert d["source"] == "ai" and AG.page_url(A1) in d["text"]
AG.HOOKS["llm"] = lambda m: json.dumps({"text": "การันตีติดอันดับ 1 ภายใน 30 วัน " + "x" * 20})
assert AG.draft(db.get_partner(A1["id"]), "hotel", "line")["source"].startswith("template")
AG.HOOKS["llm"] = lambda m: json.dumps({"reply": "แพงไปไหม", "score": 8, "tips": ["ถามคำถามมากขึ้น"]})
assert AG.roleplay(A1, "hotel", [{"role": "agent", "text": "สวัสดีครับ"}])["reply"] == "แพงไปไหม"
assert AG.roleplay(A1, "hotel", [{"role": "agent", "text": "ขอคะแนน"}])["score"] == 8
db.set_setting("agent_ai_daily", "0")
assert "โควตา" in AG.draft(A1, "hotel", "line")["source"]
db.set_setting("agent_ai_daily", "20")
tl = dash_all(cA, A1['token'])
assert "data:image/png;base64," in tl and "คลังสื่อ" in tl
AG.save_asset(None, "ข้อความทักทาย", "text", "ตรวจเว็บฟรีกับ {name}: {link}", "", True)
assert AG.page_url(A1) in dash_all(cA, A1['token'])
assert AG.embed_url("https://youtu.be/abcDEF12345") == "https://www.youtube-nocookie.com/embed/abcDEF12345" and AG.embed_url("https://evil.test/v.mp4") is None
html = owner.get("/admin/academy").text
assert "กติกา" in html
assert "YouTube" in AG.save_lesson(None, 8, "ทดลอง", "https://evil.test/x", "", "", False, True)
print("QR · asset library with agent link · AI draft rules + quota · roleplay · video embed allowlist OK")

# ---------- เข้าสู่ระบบด้วยลิงก์ใช้ครั้งเดียว ----------
import app.mailer as MAILER
assert AG.request_login("nobody@agents.test") == "unknown" and AG.request_login(A1["email"]) == "nomail"   # ยังไม่ตั้ง SMTP = ไม่ออกลิงก์
lc = TestClient(app)
pg = lc.get("/agent/login").text
r1 = lc.post("/agent/login", data={"email": "nobody@agents.test", "csrf_token": csrf_of(pg)}).text
r2 = lc.post("/agent/login", data={"email": A1["email"], "csrf_token": csrf_of(pg)}).text
assert "ถ้าอีเมลนี้เป็นตัวแทน" in r1 and "ถ้าอีเมลนี้เป็นตัวแทน" in r2                          # ไม่บอกว่ามีอีเมลนี้ในระบบไหม
sent = []
MAILER.config = lambda: {"smtp_host": "x", "smtp_from": "x"}; MAILER.is_deliverable = lambda e: True
MAILER.send = lambda to, subj, html, text="", attachments=(): sent.append((to, text))
AG.MAILS.clear()
assert AG.request_login(A1["email"]) == "sent" and sent and sent[0][0] == A1["email"]
url = AG.MAILS[-1][1]; tok = url.rsplit("/", 1)[1].split("?")[0]
assert tok not in json.dumps([dict(r) for r in db.get_conn().__enter__().execute("SELECT token_hash FROM agent_login_tokens").fetchall()])   # เก็บเฉพาะ hash
mc = TestClient(app)
cp = mc.get(f"/agent/login/{tok}")
assert AG.login_valid(tok)                                                                # เปิดลิงก์ (GET) ยังไม่ใช้ลิงก์
mc.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(cp.text)})
assert mc.get(f"/agent/{A1['token']}").status_code == 200
# ลิงก์ที่ใช้ไปแล้ว = กรอกอีเมลที่สมัครแล้วเข้าต่อได้เลย (ไม่ต้องขอลิงก์ใหม่)
ec = TestClient(app); ep = ec.get(f"/agent/login/{tok}").text
assert "ไม่ต้องขอลิงก์ใหม่" in ep and f"/agent/login/{tok}/email" in ep and not AG.login_valid(tok)
r = ec.post(f"/agent/login/{tok}/email", data={"email": "other@agents.test", "csrf_token": csrf_of(ep)}, follow_redirects=False)
assert r.status_code == 200 and "อีเมลไม่ตรง" in r.text and "เหลือ 4 ครั้ง" in r.text
assert ec.get(f"/agent/{A1['token']}", follow_redirects=False).status_code == 303                  # ยังไม่ได้เข้า
r = ec.post(f"/agent/login/{tok}/email", data={"email": " " + A1["email"].upper() + "ก", "csrf_token": csrf_of(ep)}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"/agent/{A1['token']}"                 # ตัวพิมพ์ใหญ่/ช่องว่าง/อักษรไทยติดมา = ยังตรง
assert ec.get(f"/agent/{A1['token']}").status_code == 200
assert "อีเมล" in db.get_partner(A1["id"])["notes"].split("\n")[0]                               # บันทึกไว้ในประวัติตัวแทน
# หลุดจากระบบ/ยังไม่เข้า → /agent/login เท่านั้น · ลิงก์ /signin เก่า = ส่งไปหน้าเดียวกัน (ไม่มีทางเข้าด้วยลิงก์แดชบอร์ด + อีเมลแล้ว)
dc = TestClient(app)
assert dc.get(f"/agent/{A1['token']}", follow_redirects=False).headers["location"] == "/agent/login"
assert dc.get(f"/agent/{A1['token']}/academy", follow_redirects=False).headers["location"] == "/agent/login"
assert dc.get(f"/agent/{A1['token']}/signin", follow_redirects=False).headers["location"] == "/agent/login"
assert TestClient(app).get("/agent/" + "x" * 30 + "/signin").status_code == 404
sp = dc.get("/agent/login").text
assert dc.post(f"/agent/{A1['token']}/signin", data={"email": A1["email"], "csrf_token": csrf_of(sp)}, follow_redirects=False).status_code in (404, 405)
assert dc.get(f"/agent/{A1['token']}/video/1", follow_redirects=False).status_code == 401           # วิดีโอ: 401 ให้หน้าเว็บพาไป /agent/login
assert dc.get(f"/agent/{A1['token']}/welcome-video", follow_redirects=False).status_code == 401
assert "ตอนที่ 18 จาก 21" in ec.get(f"/agent/{A1['token']}/lesson/" + str(next(l["id"] for l in AG.lessons() if l["module"] == 18))).text   # ไม่ใช่ "จาก 14" ที่เขียนตายตัวไว้
assert "location.href='/agent/login'" in ec.get(f"/agent/{A1['token']}/academy").text            # หน้าตัวแทนมีตัวพาไปหน้าเข้าสู่ระบบเมื่อวิดีโอได้ 401
assert ec.get(f"/agent/{A1['token']}/signin", follow_redirects=False).headers["location"] == f"/agent/{A1['token']}"   # เข้าอยู่แล้ว = แดชบอร์ด
# กรอกอีเมลผิด 5 ครั้ง = ล็อก 1 ชม. แม้ครั้งต่อไปกรอกถูก (ทางเข้าด้วยลิงก์เข้าสู่ระบบเดิม + อีเมล)
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (A1["id"],))
lc = TestClient(app); lp = lc.get(f"/agent/login/{tok}").text
for _ in range(5):
    lc.post(f"/agent/login/{tok}/email", data={"email": "no@agents.test", "csrf_token": csrf_of(lp)})
r = lc.post(f"/agent/login/{tok}/email", data={"email": A1["email"], "csrf_token": csrf_of(lp)}, follow_redirects=False)
assert r.status_code == 200 and "ผิดหลายครั้งเกินไป" in r.text
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (A1["id"],))
print("signed out → /agent/login only · old /signin link → /agent/login · videos 401 OK")
AG.request_login(A1["email"]); AG.request_login(A1["email"])
assert AG.request_login(A1["email"]) == "limited"                                          # 3 ครั้ง/ชั่วโมง
old_tok = AG.issue_login(A1["id"], "t").rsplit("/", 1)[1].split("?")[0]; AG.issue_login(A1["id"], "t")
assert not AG.login_valid(old_tok)                                                         # ออกใหม่ = ลิงก์เดิมใช้ไม่ได้
assert AG.login_valid(AG.issue_login(A1["id"], "t").rsplit("/", 1)[1].split("?")[0])          # ลิงก์ที่ถูกยกเลิกไม่ใส่ used_at (ไม่นับว่าเปิดแล้ว)
# ผู้ดูแลเผลอออกลิงก์ใหม่ แต่เจ้าตัวยังไม่เปิด → ลิงก์เดิม (ใช้ไปแล้ว) ยังกรอกอีเมลเข้าได้
assert AG.link_partner(tok)["id"] == A1["id"] and f"/agent/login/{tok}/email" in TestClient(app).get(f"/agent/login/{tok}").text
last_tok = AG.issue_login(A1["id"], "t").rsplit("/", 1)[1].split("?")[0]
assert AG.login_valid(last_tok) and "/agent/login/" + last_tok + "/email" not in TestClient(app).get(f"/agent/login/{last_tok}").text   # ยังไม่ใช้ = กดปุ่มแบบเดิม
assert AG.consume_login(last_tok)["id"] == A1["id"]                                         # เจ้าตัวเปิดลิงก์ใหม่แล้ว
assert AG.link_partner(tok) is None and AG.link_partner(old_tok) is None                    # = ลิงก์ก่อนหน้าทั้งหมดใช้ไม่ได้แล้ว
assert "ใช้ไปแล้วหรือหมดอายุ" in TestClient(app).get(f"/agent/login/{tok}").text
assert AG.link_partner(last_tok)["id"] == A1["id"]                                          # ลิงก์ใหม่กลายเป็น "ลิงก์เดิม"
with db.get_conn() as c:
    c.execute(db.q("UPDATE agent_login_tokens SET created_at=? WHERE token_hash=?"), ("2000-01-01T00:00:00", AG._hash(last_tok)))
assert AG.link_partner(last_tok) is None                                                    # เกิน 30 วัน
with db.get_conn() as c:
    c.execute(db.q("UPDATE agent_login_tokens SET expires_at=? WHERE used_at IS NULL"), ("2000-01-01T00:00:00",))
assert not AG.login_valid(AG.MAILS[-1][1].rsplit("/", 1)[1])                               # หมดอายุ
html = owner.get("/admin/sales-agents").text
r = owner.post("/admin/sales-agents/login-link", data={"pid": B["id"], "csrf_token": csrf_of(html)}, follow_redirects=False)
assert r.status_code == 200 and "/agent/login/" in r.text and "login" not in r.headers.get("location", "")
assert sales.post("/admin/sales-agents/login-link", data={"pid": B["id"]}, follow_redirects=False).status_code == 403
for u in ("/admin/sales-agents", "/admin/academy"):                                         # ยังไม่เข้าระบบแอดมิน → ไปหน้าเข้าสู่ระบบ (ไม่ใช่ 404)
    r = TestClient(app).get(u, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login", (u, r.status_code)
assert TestClient(app).post("/admin/sales-agents/login-link", data={"pid": B["id"]}, follow_redirects=False).status_code in (403, 404)
mc.post("/agent/logout", data={"csrf_token": csrf_of(dash_all(mc, A1['token']))})
assert mc.get(f"/agent/{A1['token']}", follow_redirects=False).status_code == 303
assert cA.post(f"/agent/{B['token']}/draft", json={}, headers={"X-CSRF-Token": "x"}).status_code in (401, 403)
print("magic link: same message for unknown email · hash only · GET confirm then POST · one-time · rate limit · expiry · admin-issued link · logout OK")

# ---------- ออกจากระบบแล้วเบราว์เซอร์เดิมกรอกอีเมลเข้าใหม่ได้ · รหัสผ่าน (เข้าได้ทุกเครื่อง) ----------
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (A1["id"],))
pg = mc.get("/agent/login").text                                                             # mc เพิ่งออกจากระบบ
assert "เข้าต่อในชื่อ" in pg and 'action="/agent/login/known"' in pg and "ไม่ใช่คุณ" in pg
r = mc.post("/agent/login/known", data={"email": "no@agents.test", "csrf_token": csrf_of(pg)})
assert "อีเมลไม่ตรง" in r.text
r = mc.post("/agent/login/known", data={"email": A1["email"].upper(), "csrf_token": csrf_of(pg)}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"/agent/{A1['token']}"
pg = mc.get("/agent/login?other=1").text
assert "เข้าต่อในชื่อ" not in pg and 'name="password"' in pg and "/agent/login?link=1" in pg
assert "เข้าต่อในชื่อ" not in mc.get("/agent/login").text                                    # กด "ไม่ใช่คุณ" แล้ว = ลืม
assert 'action="/agent/login"' in anon.get("/agent/login?link=1").text                     # ลืมรหัส = ขอลิงก์ทางอีเมลแบบเดิม
assert TestClient(app).post("/agent/login/known", data={"email": A1["email"]}, follow_redirects=False).status_code in (303, 403)
# รหัสผ่าน
pA = db.get_partner(A1["id"]); assert not AG.has_password(pA)
assert 'id="set-password"' in dash_all(mc, A1["token"])                                     # ยังไม่ตั้ง = ชวนตั้ง (หน้า "วันนี้")
assert AG.set_password(pA, "short", "short").startswith("รหัสผ่านต้องยาว")
assert AG.set_password(pA, "longenough1", "longenough2") == "รหัสผ่านทั้งสองช่องไม่ตรงกัน"
sp = mc.get(f"/agent/{A1['token']}/settings").text
assert 'action="/agent/' + A1["token"] + '/password"' in sp and "ตั้งรหัสผ่าน" in sp
r = mc.post(f"/agent/{A1['token']}/password", data={"password": "Pw-agent-123", "password2": "Pw-agent-123", "csrf_token": csrf_of(sp)}, follow_redirects=False)
assert r.status_code == 303 and "settings" in r.headers["location"]
pA = db.get_partner(A1["id"]); assert AG.has_password(pA) and pA["password_hash"].startswith("$2") and "Pw-agent" not in pA["password_hash"]
assert "ตั้งรหัสผ่านไว้แล้ว" in mc.get(f"/agent/{A1['token']}/settings").text and 'id="set-password"' not in dash_all(mc, A1["token"])
assert "รหัสผ่าน" in pA["notes"].split("\n")[0]                                               # บันทึกในประวัติ (ไม่เก็บตัวรหัส)
assert "password_hash" not in db.PARTNER_FIELDS
pc = TestClient(app); lp = pc.get("/agent/login").text                                      # เครื่องใหม่ ไม่เคยเข้า
assert 'name="password"' in lp and "เข้าต่อในชื่อ" not in lp
bad = pc.post("/agent/login/password", data={"email": A1["email"], "password": "wrong-pass", "csrf_token": csrf_of(lp)}).text
unk = pc.post("/agent/login/password", data={"email": "nobody@agents.test", "password": "wrong-pass", "csrf_token": csrf_of(lp)}).text
nopw = pc.post("/agent/login/password", data={"email": B["email"], "password": "wrong-pass", "csrf_token": csrf_of(lp)}).text
assert AG.PW_BAD in bad and AG.PW_BAD in unk and AG.PW_BAD in nopw                         # ข้อความเดียวกัน ไม่บอกว่ามีอีเมลนี้ไหม
assert A1["email"] in bad                                                                    # อีเมลที่กรอกยังอยู่ในช่อง
r = pc.post("/agent/login/password", data={"email": " " + A1["email"].upper(), "password": "Pw-agent-123", "csrf_token": csrf_of(lp)}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"/agent/{A1['token']}" and pc.get(f"/agent/{A1['token']}").status_code == 200
for _ in range(5):
    AG.password_login(A1["email"], "nope-nope", "10.9.9.%d" % _)
assert AG.password_login(A1["email"], "Pw-agent-123", "10.9.9.200")[0] is None               # ผิด 5 ครั้ง/ชม. = ล็อกแม้รหัสถูก
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (A1["id"],))
assert AG.password_login(A1["email"], "Pw-agent-123", "10.9.9.201")[0]["id"] == A1["id"]
# รหัสชั่วคราวจากผู้ดูแล (ยังไม่มีเมลเซิร์ฟเวอร์) — ชื่อผู้ใช้ = อีเมล · เข้าแล้วต้องตั้งรหัสของตัวเอง
html = owner.get("/admin/sales-agents").text
assert "/admin/sales-agents/temp-password" in html
r = owner.post("/admin/sales-agents/temp-password", data={"pid": A1["id"], "csrf_token": csrf_of(html)}, follow_redirects=False)
assert r.status_code == 200 and "รหัสผ่านชั่วคราวของ" in r.text and A1["email"] in r.text
tpw = re.search(r"รหัสผ่านชั่วคราว: ([a-z0-9-]{14})", r.text).group(1)
assert tpw not in (db.get_partner(A1["id"])["notes"] or "") and tpw not in db.get_partner(A1["id"])["password_hash"]
assert AG.pw_is_temp(db.get_partner(A1["id"]))
assert sales.post("/admin/sales-agents/temp-password", data={"pid": A1["id"]}, follow_redirects=False).status_code == 403
assert AG.password_login(A1["email"], "Pw-agent-123", "10.9.8.1")[0] is None                 # รหัสเดิมใช้ไม่ได้แล้ว
tc = TestClient(app); lp = tc.get("/agent/login").text
# วางรหัสจากข้อความที่คัดลอก: ติดช่องว่าง/ขึ้นบรรทัด/อักขระมองไม่เห็นที่หัวท้าย = ยังเข้าได้ (อีเมลก็ตัดแบบเดียวกัน)
assert AG.clean_pw(" \u200b" + tpw + " \r\n") == tpw and AG.clean_pw("a b") == "a b"
r = tc.post("/agent/login/password", data={"email": " " + A1["email"].upper() + " ", "password": "  " + tpw + " \n", "csrf_token": csrf_of(lp)}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"].startswith(f"/agent/{A1['token']}/settings") and "notice=" in r.headers["location"]
sp = tc.get(r.headers["location"]).text
assert "รหัสชั่วคราว" in sp
with db.get_conn() as c:
    c.execute(db.q("UPDATE partners SET welcome_seen_at=NULL WHERE id=?"), (A1["id"],))
_wel = AG.welcome_due(db.get_partner(A1["id"]))
sp2 = tc.get(f"/agent/{A1['token']}/settings").text
assert 'id="password"' in sp2 and (not _wel or "ยินดีต้อนรับสู่ทีม" not in sp2)            # ยังไม่ดูวิดีโอ + รหัสชั่วคราว = หน้าตั้งค่าไม่มีหน้าต่างวิดีโอบัง
if _wel:
    assert "ยินดีต้อนรับสู่ทีม" in tc.get(f"/agent/{A1['token']}").text                     # หน้าอื่นยังต้องดูวิดีโอ
with db.get_conn() as c:
    c.execute(db.q("UPDATE partners SET welcome_seen_at=? WHERE id=?"), (db.now(), A1["id"])) and 'id="set-password"' in dash_all(tc, A1["token"])
r = tc.post(f"/agent/{A1['token']}/password", data={"password": "Pw-agent-456", "password2": "Pw-agent-456", "csrf_token": csrf_of(sp)}, follow_redirects=False)
assert r.status_code == 303 and not AG.pw_is_temp(db.get_partner(A1["id"]))
assert AG.password_login(A1["email"], tpw, "10.9.8.2")[0] is None and AG.password_login(A1["email"], "Pw-agent-456", "10.9.8.3")[0]
# ตั้งรหัสใหม่ที่มีช่องว่างหัวท้าย = เก็บแบบตัดแล้ว · รหัสเก่าที่มีช่องว่างหัวท้ายจริง (ตั้งก่อนมีการตัด) ยังเข้าด้วยค่าตรงตัวได้
assert AG.set_password(db.get_partner(A1["id"]), " Pw-agent-789 ", "Pw-agent-789") == ""
assert AG.password_login(A1["email"], "Pw-agent-789", "10.9.8.4")[0] and AG.password_login(A1["email"], "Pw-agent-789\t", "10.9.8.5")[0]
AG._store_pw(A1["id"], " old-space-pw ", temp=False)
assert AG.password_login(A1["email"], " old-space-pw ", "10.9.8.6")[0] and AG.password_login(A1["email"], "old-space-pw", "10.9.8.7")[0] is None
AG._store_pw(A1["id"], "Pw-agent-456", temp=False)
# ตัวแทนหลงไปหน้าเข้าสู่ระบบของลูกค้า (/login จากหน้าแรก) ด้วยอีเมล+รหัสของตัวแทน → เข้าแดชบอร์ดตัวแทนเลย · รหัสผิด = ข้อความเดิม
mc = TestClient(app); lg = mc.get("/login").text
assert 'href="/agent/login"' in lg and "เข้าสู่ระบบตัวแทน" in lg
r = mc.post("/login", data={"email": A1["email"], "password": "wrong-pass-1"}, follow_redirects=False)
assert r.status_code == 200 and "อีเมลหรือรหัสผ่านไม่ถูกต้อง" in r.text
r = mc.post("/login", data={"email": " " + A1["email"].upper(), "password": "Pw-agent-456 "}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == f"/agent/{A1['token']}", r.headers.get("location")
assert mc.get(f"/agent/{A1['token']}", follow_redirects=False).status_code == 200 and mc.get("/app", follow_redirects=False).status_code != 200
r = TestClient(app).post("/login", data={"email": "owner@t.test", "password": "pw123456"}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == "/admin"                                    # บัญชีทีมยังเข้าแบบเดิม
with db.get_conn() as c:
    c.execute(db.q("DELETE FROM agent_login_fails WHERE partner_id=?"), (A1["id"],))
print("logout → same browser signs in with email · password: set/change · any device · same error for unknown/no-password · lockout OK")

# ---------- อีเมลมีตัวอักษรไทยติดมา ----------
assert AG.clean_email(" A่@Agents.testั​ ") == "a@agents.test"
assert AG.request_login("a่@agents.test") != "unknown"                                   # ตัดแล้วหาเจอ
assert "ตัดตัวอักษรไทย" in anon.get("/agent/login").text
print("email field strips Thai/invisible characters (browser + server) OK")

# ---------- ตัวแทนอัปเดตลีดเอง ----------
la = db.add_lead("https://lead-upd.co.th", "lead-upd.co.th", source="audit"); db.update_lead(la, partner_id=A1["id"])
lb = db.add_lead("https://lead-other.co.th", "lead-other.co.th", source="audit"); db.update_lead(lb, partner_id=B["id"])
assert AG.update_lead(A1, lb, "contacted", "x") == "ไม่พบลีดนี้"                          # ลีดของคนอื่นแก้ไม่ได้
assert "ติดต่อแล้ว" in AG.update_lead(A1, la, "contacted", "โทรแล้ว นัดพฤหัส")
assert db.get_lead(la)["agent_status"] == "contacted"
ALERTS.clear()
assert "ใบเสนอราคา" in AG.update_lead(A1, la, "quote", "ลูกค้าพร้อม")
assert ALERTS and "ขอใบเสนอราคา" in ALERTS[-1]                                            # แจ้งทีมเจอ.AI
row = [r for r in AG.lead_rows(db.get_partner(A1["id"])) if r["id"] == la][0]
assert row["status"] == "quote" and any("โทรแล้ว" in n["text"] for n in row["notes"])
dh = dash_all(cA, A1['token'])
assert "lead-upd.co.th" in dh and f"/lead/{la}" in dh and "lead-other.co.th" not in dh
r = cA.post(f"/agent/{A1['token']}/lead/{la}", data={"status": "meeting", "note": "", "csrf_token": csrf_of(dh)}, follow_redirects=False)
assert r.status_code == 303 and "#leads" in r.headers["location"] and db.get_lead(la)["agent_status"] == "meeting"
assert cA.post(f"/agent/{A1['token']}/lead/{lb}", data={"status": "lost", "csrf_token": csrf_of(dh)}, follow_redirects=False).status_code == 303
assert db.get_lead(lb)["agent_status"] is None
print("agent updates own leads: status · notes · quote request alerts team · other agents' leads blocked OK")

# ---------- แจ้งเตือนทาง LINE ----------
import app.line_oa as LO
pushed = []
LO.push_messages = lambda uid, msgs: pushed.append((uid, [str(m) for m in msgs])) or True
code = AG.line_code(db.get_partner(A1["id"]))
assert re.fullmatch(r"AG\d{6}", code)
assert AG.link_line("U1", "hello") is None and "ใช้ไม่ได้" in AG.link_line("U1", "AG000000")
assert "แล้ว" in AG.link_line("Uagent1", code.lower())
a1 = db.get_partner(A1["id"])
assert a1["line_uid"] == "Uagent1" and a1["line_link_code"] != code                    # รหัสใช้ครั้งเดียว
AG._notify_agent(a1, "มีลูกค้าทัก")
assert pushed and pushed[-1][0] == "Uagent1" and "#chats" in pushed[-1][1][0]
assert "เลิกผูก" in AG.unlink_line(a1) and not db.get_partner(A1["id"])["line_uid"]
db.update_partner(A1["id"], line_uid="Uagent1")
print("LINE alerts: one-time link code · push on new chat · unlink OK")

# ---------- ข้อมูลรับเงิน + ภ.ง.ด.3 ----------
assert AG.tax_id_ok("1101700230708") and not AG.tax_id_ok("1101700230705") and not AG.tax_id_ok("12345")
a1 = db.get_partner(A1["id"])
assert "13 หลัก" in AG.set_payout(a1, "สมชาย ใจดี", "กสิกรไทย", "1234567890", "1234567890123", "1 ถนนสุขุมวิท กรุงเทพ 10110")
assert "เลขบัญชี" in AG.set_payout(a1, "สมชาย ใจดี", "กสิกรไทย", "12ab", "1101700230708", "1 ถนนสุขุมวิท กรุงเทพ 10110")
assert "บันทึก" in AG.set_payout(a1, "สมชาย ใจดี", "กสิกรไทย", "123-4-56789-0", "1-1017-00230-70-8", "1 ถนนสุขุมวิท กรุงเทพ 10110")
a1 = db.get_partner(A1["id"])
assert "1101700230708" not in (a1["payout_enc"] or "") and "1234567890" not in a1["payout_enc"]   # เก็บเข้ารหัส
v = AG.payout_view(a1)
assert v["set"] and v["account"].endswith("7890") and "1101700230708" not in json.dumps(v, ensure_ascii=False)
dh = dash_all(cA, A1['token'])
assert "1101700230708" not in dh and "1234567890" not in dh and "ข้อมูลรับเงิน" in dh
with db.get_conn() as c:
    c.execute(db.q("UPDATE commission_lines SET status='paid', paid_at=?, wht=amount*0.03 WHERE partner_id=? AND status!='void'"),
              ("2026-11-15T10:00:00", A1["id"]))
csv_ = AG.pnd3_csv("2026-11")
assert csv_.startswith("﻿") and "1101700230708" in csv_ and "ค่านายหน้า 40(2)" in csv_
oh = owner.get("/admin/sales-agents").text
assert "pnd3.csv" in oh
r = owner.get("/admin/sales-agents/pnd3.csv?month=2026-11")
assert r.status_code == 200 and "text/csv" in r.headers["content-type"] and "1101700230708" in r.text
assert sales.get("/admin/sales-agents/pnd3.csv?month=2026-11").status_code == 403            # ฝ่ายขายภายในไม่เห็นเลขภาษี/บัญชี
assert "1101700230708" in owner.get(f"/admin/sales-agents/{A1['id']}").text
assert "1101700230708" not in sales.get(f"/admin/sales-agents/{A1['id']}").text
print("payout details: validation · encrypted · masked for agent · full for payouts role · PND3 CSV (BOM) · sales staff blocked OK")

# ---------- สัญญาตัวแทน (มีฉบับ) ----------
a1 = db.get_partner(A1["id"])
was_live = AG.live(a1)
assert AG.contract()["version"] == 1 and not AG.contract()["required"]
j = AG.contract_accepted(A1["id"])
assert j and j["version"] == 1 and j["text_sha"] == AG.contract()["sha"]                    # สมัครผ่านลิงก์ชวน = เก็บหลักฐานยอมรับฉบับ 1
oh = owner.get("/admin/sales-agents").text
_r = owner.post("/admin/sales-agents/contract", data={"text": AG.CONTRACT_DRAFT + "\n10. ข้อเพิ่มเติมทดสอบ", "required": "1",
                                                     "csrf_token": csrf_of(oh)}, follow_redirects=False)
assert _r.status_code == 303
assert AG.contract()["version"] == 3 and AG.contract()["required"] and not AG.contract_accepted(A1["id"])   # ข้ามเลข 2 ของร่างฉบับปิดการขายเอง
assert not AG.live(db.get_partner(A1["id"]))                                             # บังคับ + ยังไม่ยอมรับฉบับใหม่ = หน้าปิด
assert AG.contract_accepted(A1["id"], 1)                                                  # หลักฐานฉบับเดิมยังอยู่
dh = dash_all(cA, A1['token'])
assert "สัญญาตัวแทนอิสระ ฉบับที่ 3" in dh
cA.post(f"/agent/{A1['token']}/contract", data={"agree": "1", "csrf_token": csrf_of(dh)})
acc = AG.contract_accepted(A1["id"])
assert acc and acc["version"] == 3 and acc["text_sha"] == AG.contract()["sha"] and AG.live(db.get_partner(A1["id"])) == was_live
assert "สัญญาตัวแทนอิสระ ฉบับที่" not in dash_all(cA, A1['token'])
assert sales.post("/admin/sales-agents/contract", data={"text": "x", "required": "0"}, follow_redirects=False).status_code == 403
oh = owner.get("/admin/sales-agents").text
owner.post("/admin/sales-agents/contract", data={"text": "", "required": "0", "csrf_token": csrf_of(oh)})
assert AG.contract()["version"] == 3 and not AG.contract()["required"]                   # เปลี่ยนแค่ตัวเลือกบังคับ = ฉบับเดิม
_saved = (db.get_setting("agent_contract_text"), db.get_setting("agent_contract_version"))
db.set_setting("agent_contract_text", ""); db.set_setting("agent_contract_version", "")               # กลับเป็นร่างตั้งต้นของระบบ
assert AG.contract()["draft"]
oh = owner.get("/admin/sales-agents").text
owner.post("/admin/sales-agents/contract", data={"text": AG.CONTRACT_DRAFT, "required": "0", "csrf_token": csrf_of(oh)})
assert not AG.contract()["draft"] and AG.contract()["version"] == 4 and AG.contract()["text"] == AG.CONTRACT_DRAFT   # บันทึกร่างโดยไม่แก้ = ออกฉบับใหม่
oh = owner.get("/admin/sales-agents").text
owner.post("/admin/sales-agents/contract", data={"text": AG.CONTRACT_DRAFT, "required": "0", "csrf_token": csrf_of(oh)})
assert AG.contract()["version"] == 4                                                        # บันทึกฉบับที่บันทึกไว้แล้วซ้ำ = ฉบับเดิม
db.set_setting("agent_contract_text", _saved[0]); db.set_setting("agent_contract_version", _saved[1])
_cs = (db.get_setting("agent_contract_closing_text"), db.get_setting("agent_contract_closing_version"))
with db.get_conn() as _c:
    _acc = [dict(r) for r in _c.execute("SELECT * FROM agent_contract_accepts WHERE version > 1").fetchall()]
    _c.execute("DELETE FROM agent_contract_accepts WHERE version > 1")
for _k in ("agent_contract_text", "agent_contract_version"):
    db.set_setting(_k, "")
AG.save_contract(AG._closing_draft(), False, "test", closing=True)
assert int(db.get_setting("agent_contract_closing_version")) == 3                  # มีแค่ฉบับ 1 ที่ถูกยอมรับ ก็ไม่ใช้เลข 2 ของร่าง
AG.save_contract(AG.CONTRACT_DRAFT, False, "test")
assert AG.contract(closing=False)["version"] == 4
with db.get_conn() as _c:
    for _r in _acc:
        _c.execute(db.q("INSERT INTO agent_contract_accepts(partner_id,version,text_sha,accepted_at,ip,ua) VALUES(?,?,?,?,?,?)"),
                   (_r["partner_id"], _r["version"], _r["text_sha"], _r["accepted_at"], _r["ip"], _r["ua"]))
db.set_setting("agent_contract_closing_text", _cs[0] or ""); db.set_setting("agent_contract_closing_version", _cs[1] or "")
db.set_setting("agent_contract_text", _saved[0]); db.set_setting("agent_contract_version", _saved[1])
print("agent contract: accepted at sign-up · versioned · evidence (version/sha/time/ip) · required gate closes page · re-accept on new version OK")

# ---------- ผู้ดูแลเปิดหน้าโดยไม่ต้องรอบทบังคับ ----------
nb = db.find_partner(email="b@agents.test")
gate_b = AG.gate_passed(nb["id"])
assert "เหตุผล" in AG.waive_gate(nb["id"], True, "owner", "")
oh = owner.get("/admin/sales-agents").text
owner.post("/admin/sales-agents/gate-waive", data={"pid": nb["id"], "reason": "อบรมนอกระบบแล้ว", "csrf_token": csrf_of(oh)})
nb = db.get_partner(nb["id"])
assert nb["gate_waived"] == 1 and (nb["status"] != "active" or AG.live(nb))
assert sales.post("/admin/sales-agents/gate-require", data={"pid": nb["id"]}, follow_redirects=False).status_code == 403
owner.post("/admin/sales-agents/gate-require", data={"pid": nb["id"], "csrf_token": csrf_of(oh)})
assert db.get_partner(nb["id"])["gate_waived"] == 0 and AG.live(db.get_partner(nb["id"])) == (gate_b and nb["status"] == "active")
print("admin can open a page without the mandatory lesson (reason logged) and undo it OK")

# ---------- AI ร่างข้อความ: แม่แบบตามอุตสาหกรรม/ช่องทาง หลายแบบ ----------
def _boom(m):
    raise RuntimeError("401")
AG.HOOKS["llm"] = _boom
a1 = db.get_partner(A1["id"])
d0 = AG.draft(a1, "clinic", "line"); d1 = AG.draft(a1, "clinic", "line", variant=1)
assert d0["source"].startswith("template") and d0["text"] != d1["text"] and "คลินิก" in d0["text"] and AG.page_url(a1) in d0["text"]
em = AG.draft(a1, "hotel", "email")["text"]
assert em.startswith("หัวข้อ:") and "ที่พัก" in em
assert "•" in AG.draft(a1, "food", "post")["text"] and AG.draft(a1, "x", "followup")["text"]
for ch in AG.CHANNELS:
    for ind in AG.INDUSTRIES:
        for v in (0, 1):
            t = AG.draft(a1, ind, ch, variant=v)["text"]
            assert not PT.FORBIDDEN.search(t), (ind, ch, v)
AG.HOOKS["llm"] = None
dh = dash_all(cA, A1['token'])
assert "ลองแบบอื่น" in dh and "ติดตามหลังส่งลิงก์" in dh
print("drafts: industry example question · 4 channels · variants · usable without AI · no forbidden claims OK")

# ---------- พาร์ตเนอร์เดิมไม่กระทบ ----------
err, _ = PT.apply("Agency X", "Agency X Co", "x@agency.test", "", "https://agency-x.co.th", "")
ax = db.find_partner(email="x@agency.test"); PT.activate(ax, "owner")
assert not AG.is_agent(db.get_partner(ax["id"]))
lx = db.add_lead("https://client-x.co.th", "client-x.co.th", source="audit"); PT.attribute(lx, db.get_partner(ax["id"])["code"])
rx = pay(lx)
assert db.commission_for_receipt(rx["id"]) and not AG.lines(receipt_id=rx["id"])
print("existing partners still use single-tier commission OK")

# ---------- ย้ายจาก 7 บทเดิม → 14 ตอน: ผลผ่านบทบังคับยังอยู่ · บทที่เคยกดอ่านจบเฉย ๆ ต้องทำแบบทดสอบใหม่ · บทของผู้ดูแลซ่อนไว้ ----------
with db.get_conn() as c:
    c.execute("DELETE FROM academy_progress"); c.execute("DELETE FROM academy_lessons")
    ids = {}
    for m, t, summ, quiz, reqd in AG.LEGACY_SEED:
        title = "กติกา (แก้ชื่อโดยผู้ดูแล)" if reqd else t
        c.execute(db.q("INSERT INTO academy_lessons(created_at,module,ord,title,video_url,summary,quiz_json,required,published) VALUES(?,?,0,?,?,?,?,?,1)"),
                  (db.now(), m, title, "", summ, json.dumps(quiz, ensure_ascii=False) if quiz else None, 1 if reqd else 0))
        ids[m] = c.execute(db.q("SELECT id FROM academy_lessons WHERE title=?"), (title,)).fetchone()["id"]
    c.execute(db.q("INSERT INTO academy_lessons(created_at,module,ord,title,video_url,summary,quiz_json,required,published) VALUES(?,99,0,'บทของผู้ดูแล','','',NULL,0,1)"), (db.now(),))
    for m in (1, 7):
        c.execute(db.q("INSERT INTO academy_progress(partner_id,lesson_id,passed,score,at) VALUES(?,?,1,NULL,?)"), (A1["id"], ids[m], db.now()))
db.set_setting("academy_version", "")
mig = AG.lessons()
assert [l["module"] for l in mig] == list(range(1, 23)) and len({l["id"] for l in mig}) == 22
assert next(l for l in mig if l["module"] == 7)["id"] == ids[7] and AG.gate_passed(A1["id"])          # ผ่านบทบังคับแล้ว = sale page ยังเปิด
assert AG.course_view(A1["id"])["done"] == 1                                                         # บทที่ 1 เดิมไม่มีแบบทดสอบ → ต้องทำใหม่
assert [l["title"] for l in AG.lessons(published_only=False) if not l["published"]] == ["บทของผู้ดูแล"]
assert AG.seed_academy() == 0 and len(AG.lessons()) == 22                                            # ย้ายครั้งเดียว
# ฐานที่ลง 14 ตอนไว้ก่อนมีตอน 15–22: ลงเพิ่มเฉพาะตอนใหม่ ครั้งเดียว · ตอนเดิม (รวมที่ผู้ดูแลแก้) ไม่แตะ · ผู้ดูแลซ่อนทีหลัง = ไม่ลงกลับ
before = {l["id"]: l["title"] for l in AG.lessons(published_only=False) if l["module"] <= 14}
with db.get_conn() as c:
    c.execute("DELETE FROM academy_lessons WHERE module BETWEEN 15 AND 22")
    c.execute(db.q("UPDATE academy_lessons SET title=? WHERE module=3"), ("ตอน 3 (แก้ชื่อโดยผู้ดูแล)",))
db.set_setting("academy_added", "")
assert AG.seed_academy() == 8 and AG.seed_academy() == 0
now = AG.lessons(published_only=False)
assert [l["module"] for l in now if l["published"]] == list(range(1, 23)) and next(l for l in now if l["module"] == 3)["title"] == "ตอน 3 (แก้ชื่อโดยผู้ดูแล)"
assert {l["id"] for l in now if l["module"] <= 14} == set(before) and AG.level_of(18) == "ระดับ 4 · ดูแลลูกค้าหลังปิดการขาย" and AG.level_of(19) == "ระดับ 5 · ใช้ LINE ทำงานทุกวัน"
with db.get_conn() as c:
    c.execute("UPDATE academy_lessons SET published=0 WHERE module=22")
assert AG.seed_academy() == 0 and [l["module"] for l in AG.lessons()][-1] == 21
with db.get_conn() as c:
    c.execute("DELETE FROM academy_lessons WHERE module IN (17, 21, 22)")
db.set_setting("academy_added", "line-20")                            # ฐานจริงตอนนี้: เคยลงถึง 20 แล้ว · ผู้ดูแลลบตอน 17 ไป = ไม่ลงกลับ
assert AG.seed_academy() == 2 and [l["module"] for l in AG.lessons()][-5:] == [18, 19, 20, 21, 22] and AG.seed_academy() == 0
print("migration 7 → 14 lessons: mandatory pass kept · old read-only passes reset · admin lessons hidden · runs once OK")

F.set_enabled("sales_agents", False)
assert anon.get(f"/s/{A1['slug']}").status_code == 404
print("agents_smoke OK")
