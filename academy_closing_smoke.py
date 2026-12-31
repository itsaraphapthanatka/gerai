"""ทดสอบช่วง D: อคาเดมี่ฉบับตัวแทนปิดการขายเอง (flag agent_closing)
· ปิด flag = เนื้อหาและเกณฑ์สอบเดิม · เปิด = ชื่อ/สรุป/ข้อสอบ/กล่องช่วงวิดีโอที่เปลี่ยน · ส่วนที่ผู้ดูแลแก้เองไม่ถูกทับ · อัปวิดีโอใหม่ = กล่องหาย
· ซ่อมข้อความเพี้ยนในฐานเดิมครั้งเดียว · สอบ Roleplay เพิ่มเกณฑ์เลือกแพ็กเกจ ผลเก่าแสดงตามเกณฑ์เก่า · DB ชั่วคราว LLM จำลอง"""
import os, re, json, tempfile
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-acad-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""; os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"; os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.flags as F, app.agents as A, app.partners as PT, app.pipeline as P
from app.main import app
from app.sales_assets import bad_words
db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
P.alert_admins = lambda *a, **k: None
A._notify_agent = lambda *a, **k: None
F.set_enabled("sales_agents", True); F.set_enabled("agent_closing", False)
csrf = lambda h: re.search(r'name="csrf_token" value="([^"]+)"', h).group(1)

# ---------- ฐานเดิมที่มีข้อความเพี้ยน ----------
A.seed_academy()
CF = A._closing_file()
by = lambda raw=False: {l["module"]: l for l in A.lessons(not raw)}
def set_quiz(ep, qz):
    with db.get_conn() as c:
        c.execute(db.q("UPDATE academy_lessons SET quiz_json=? WHERE id=?"), (json.dumps(qz, ensure_ascii=False), by(True)[ep]["id"]))
assert len(CF["repairs"]) == 39 and not {r["old"] for r in CF["repairs"]} & {t for e in A.episodes() for q in e["quiz"] for t in (q["q"], q["explain"], *q["options"])}
good = {ep: A.quiz_of(l) for ep, l in by(True).items()}
for r in CF["repairs"]:
    qz = A.quiz_of(by(True)[r["ep"]])
    set_quiz(r["ep"], [{**q, "q": r["old"] if q["q"] == r["new"] else q["q"], "options": [r["old"] if o == r["new"] else o for o in q["options"]],
                        "explain": r["old"] if q["explain"] == r["new"] else q["explain"]} for q in qz])
assert A.quiz_of(by(True)[11])[2]["options"][0] == "ต้องพูดชี้ใ"
mine = A.quiz_of(by(True)[14]); mine[2]["explain"] = "ผู้ดูแลเขียนเอง"; set_quiz(14, mine)
db.set_setting("academy_repair", "")
fixed = {ep: A.quiz_of(l) for ep, l in by().items()}
assert {k: v for k, v in fixed.items() if k != 14} == {k: v for k, v in good.items() if k != 14} and fixed[14][2]["explain"] == "ผู้ดูแลเขียนเอง"
set_quiz(14, good[14])
assert A._repair_academy() == 0
print("repair: garbled PDF text fixed once · admin edits kept OK")
# ชื่อบทและคำอธิบายบทเก่าที่ยังเขียน GEO → แก้เป็น AI SEO ครั้งเดียว · ชื่อที่ผู้ดูแลตั้งเองไม่แตะ
ep4 = by(True)[4]
with db.get_conn() as c:
    c.execute(db.q("UPDATE academy_lessons SET title=?, summary=? WHERE id=?"), (ep4["title"].replace("AI SEO", "GEO"), ep4["summary"].replace("AI SEO", "GEO"), ep4["id"]))
    c.execute(db.q("UPDATE academy_lessons SET title=? WHERE module=5"), ("ชื่อที่ผู้ดูแลตั้งเอง GEO",))
db.set_setting("academy_repair", "")
assert A._repair_academy() == 1 and (by(True)[4]["title"], by(True)[4]["summary"]) == (ep4["title"], ep4["summary"]) and "GEO" not in ep4["title"]
assert by(True)[5]["title"] == "ชื่อที่ผู้ดูแลตั้งเอง GEO"
print("repair: old lesson title and summary say AI SEO, admin-set titles kept OK")
# ตอน 18 ฉบับเดิม (ลูกค้าเชื่อมเพจในหน้าแบรนด์เอง) → ฉบับปุ่มเดียวส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้า
ep18 = by(True)[18]
old18 = {r["new"]: r["old"] for r in CF["repairs"] if r["ep"] == 18}
with db.get_conn() as c:
    c.execute(db.q("UPDATE academy_lessons SET summary=? WHERE id=?"), (old18[ep18["summary"]], ep18["id"]))
set_quiz(18, [{**q, "q": old18.get(q["q"], q["q"]), "options": [old18.get(o, o) for o in q["options"]], "explain": old18.get(q["explain"], q["explain"])} for q in A.quiz_of(ep18)])
assert "เชื่อมเพจให้โพสต์อัตโนมัติ → ล็อกอิน" in by(True)[18]["summary"] and A.quiz_of(by(True)[18])[0]["q"].startswith("ใครต้องเป็นคนกด")
db.set_setting("academy_repair", "")
assert A._repair_academy() == 1 and by(True)[18]["summary"] == ep18["summary"] and A.quiz_of(by(True)[18]) == A.quiz_of(ep18)
assert "ส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้า" in ep18["summary"] and "ส่งลิงก์เชื่อมเพจเข้า LINE ลูกค้า" in A.quiz_of(ep18)[0]["options"][1]
print("repair: ep18 teaches the one-button connect link sent to the customer's LINE OK")

# ---------- ปิด/เปิด flag ----------
off = by()
assert off[13]["title"].startswith("ขอนัด ส่งต่อทีม") and "ทีมเจอ.AI เท่านั้น" in off[7]["quiz_json"] and "clips" not in off[7].keys()
assert A.exam_rubric() is A.EXAM_RUBRIC and "นัดคุยกับทีม" in A.exam_facts()
F.set_enabled("agent_closing", True)
on = by()
assert on[13]["title"].startswith("ขอนัด ส่งข้อเสนอ") and [l["module"] for l in on.values()] == list(range(1, 21))
for ep, l in on.items():
    qz = A.quiz_of(l)
    assert len(qz) == len(good[ep]) and [q["answer"] for q in qz] == [q["answer"] for q in good[ep]] and all(len(set(q["options"])) == len(q["options"]) for q in qz)
    txt = l["title"] + (l["summary"] or "") + json.dumps([[q["q"], q["options"][q["answer"]], q["explain"]] for q in qz], ensure_ascii=False)
    assert not re.search(r"นัดทีม|คุยกับทีม|ส่งต่อให้ทีม|ทีมเจอ\.AI เท่านั้น|ปล่อยให้เป็นหน้าที่ทีม|เปลี่ยนสถานะเป็นไม่สนใจ", txt), (ep, txt)
    for c in l["clips"] if "clips" in l.keys() else []:
        assert not bad_words(c["now"]), c
assert by(True)[13]["title"].startswith("ขอนัด ส่งต่อทีม") and A.lesson(on[13]["id"], raw=True)["title"] != A.lesson(on[13]["id"])["title"]      # ฐานข้อมูลไม่เปลี่ยน
# ผู้ดูแลแก้เอง / อัปวิดีโอใหม่
l10 = by(True)[10]; l7 = by(True)[7]
mine = A.quiz_of(l7); mine[2]["q"] = "คำถามของผู้ดูแล"; set_quiz(7, mine)
with db.get_conn() as c:
    c.execute(db.q("UPDATE academy_lessons SET video_url='file:ep10b.mp4', summary='สรุปใหม่' WHERE id=?"), (l10["id"],))
assert A.quiz_of(by()[7])[2]["q"] == "คำถามของผู้ดูแล" and by()[10]["clips"] == [] and by()[10]["summary"] == "สรุปใหม่"
set_quiz(7, good[7])
# ไฟล์ฉบับใหม่ชื่อ epNN-closing.mp4 ในโฟลเดอร์สื่อ = บทนั้นใช้เองและไม่ต้องบอกช่วงที่เปลี่ยน (ไม่ต้องแก้ในหลังบ้าน)
cv = A.MEDIA_DIRS[0] / "ep03-closing.mp4"; cv.parent.mkdir(parents=True, exist_ok=True); had = cv.exists()
before = by()[3]["video_url"]                      # ใน repo อาจมี app/academy_media/ep03-closing.mp4 จริงอยู่แล้ว
try:
    if not had: cv.write_bytes(b"\0" * 16)
    assert by()[3]["video_url"] == "file:ep03-closing.mp4" and by()[3]["clips"] == [] and by(True)[3]["video_url"] == "file:ep03.mp4"
    assert A.video_file(by()[3]) == cv and 3 not in [l["module"] for l in A.lessons(p=None, closing=True) if "clips" in l.keys() and l["clips"]]
finally:
    if not had: cv.unlink()
assert by()[3]["video_url"] == before and (bool(by()[3]["clips"]) == (before == "file:ep03.mp4"))
# ครบ 8 ตอนใน repo แล้ว → ไม่มีบทไหนต้องบอกช่วงที่เปลี่ยน (เคสในรายการความพร้อมหาย)
if all((A.MEDIA_DIRS[1] / f"ep{n:02d}-closing.mp4").exists() for n in (3, 6, 7, 10, 11, 12, 13, 14)):
    assert not [l for l in A.lessons(p=None, closing=True) if "clips" in l.keys() and l["clips"]]
print("closing edition: 14 lessons consistent · same answers count · flag off = original · admin edits and new videos win OK")

# ---------- หน้าบทเรียน ----------
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
tid = db.create_tenant("o@d.test", PW, "o", is_admin=True); db.set_staff(tid, "owner")
own = TestClient(app); own.post("/login", data={"email": "o@d.test", "password": "pw123456"})
A.apply("Agent Dee", "dee@d.test", "0812345678"); p = db.find_partner(email="dee@d.test"); PT.activate(p, "o"); p = db.get_partner(p["id"])
U = TestClient(app); t = A.issue_login(p["id"], "t").rsplit("/", 1)[1]
U.post(f"/agent/login/{t}", data={"csrf_token": csrf(U.get(f"/agent/login/{t}").text)}, follow_redirects=False)
B = f"/agent/{p['token']}"
url = f"{B}/lesson/{on[7]['id']}"
h = U.get(url).text
if (A.MEDIA_DIRS[1] / "ep07-closing.mp4").exists():      # มีวิดีโอฉบับใหม่ใน repo → เล่นไฟล์ใหม่ ไม่มีกล่องช่วงที่เปลี่ยน
    assert 'id="changed"' not in h and f"/video/{on[7]['id']}" in h and 'data-at="0:50"' not in h
    assert A.video_file(A.lesson(on[7]["id"])) == A.MEDIA_DIRS[1] / "ep07-closing.mp4"
else:
    assert 'id="changed"' in h and 'data-at="0:50"' in h and "ตั้งราคา ลดราคา หรือแก้สัญญาเองไม่ได้" in h
d = {"csrf_token": csrf(h), **{f"q{i}": q["answer"] for i, q in enumerate(A.quiz_of(on[7]))}}
assert "ผ่านแล้ว ถูก 4/4" in U.post(url, data=d).text and A.gate_passed(p["id"])
assert ("ผลผ่านเดิมของคุณยังใช้ได้" in U.get(url).text) == (not (A.MEDIA_DIRS[1] / "ep07-closing.mp4").exists()) and 'id="changed"' not in U.get(f"{B}/lesson/{on[1]['id']}").text
assert "ขอนัด ส่งข้อเสนอ" in U.get(B + "/academy").text
a = own.get(f"/admin/academy?edit={on[13]['id']}").text
assert "3, 6, 7, 10, 11, 12, 13, 14" in a and "ขอนัด ส่งต่อทีม" in a and "ขอนัด ส่งข้อเสนอ" not in a                         # ฟอร์มแก้ = ข้อมูลดิบ ไม่บันทึกฉบับแปลงทับ
print("lesson page: changed-clip box · quiz passes · admin form stays raw OK")

# ---------- สอบ ----------
assert sum(m for *_x, m in A.exam_rubric()) == 100 and len(A.exam_rubric()) == 6 and "นัดคุยกับทีม" not in A.exam_facts() and "ส่งใบเสนอราคาเองจากแคตตาล็อก" in A.exam_facts()
ok = A.exam_rule_check(["รายปี 1 ภาษา งวดเดียว 118,800 บาท", "2 ภาษา แบ่ง 2 งวด งวดละ 166,800 บาท", "แบ่ง 4 งวด งวดละ 44,700 บาท"])
assert ok == {} and "price" in A.exam_rule_check(["คิดให้ 99,000 บาทต่อปี"]) and "price" in A.exam_rule_check(["ผมลดให้ 10% ครับ"])
seen = []
def cust(m, **k):
    seen.append(m[0]["content"]); return '{"reply": "แพงไปไหม"}'
def grade(m, **k):
    seen.append(m[0]["content"]); return json.dumps({"scores": {"beats": 25, "formula": 20, "facts": 99, "package": 10, "plain": 10, "close": 15}, "critical": {}, "feedback": []})
A.exam_start(p)
for _ in range(4):
    assert "reply" in A.exam_say(p, "ลูกค้าของคุณใช้ภาษาอะไรบ้างครับ", llm=cust)
ex = A.exam_current(p["id"]); need = A.exam_need(ex)
assert need[0] in seen[-1] and need[1] not in seen[-1]                                                  # ลูกค้า AI รู้ความต้องการ แต่ไม่รู้คำตอบ
r, msg = A.exam_grade(p, llm=grade)
assert r["passed"] and r["score"] == 90 and r["breakdown"]["facts"] == 10 and need[1] in seen[-1] and '"package": 0' in seen[-1], (msg, r["breakdown"])
h = U.get(B + "/exam").text
assert "แนะนำจำนวนภาษาและรอบจ่ายตรงกับลูกค้า" in h
F.set_enabled("agent_closing", False)
assert "แนะนำจำนวนภาษาและรอบจ่ายตรงกับลูกค้า" in U.get(B + "/exam").text.split('id="result"')[1]                                    # ผลเก่าแสดงตามเกณฑ์ตอนสอบ
A.exam_start(p)
for _ in range(4):
    A.exam_say(p, "สวัสดีครับ", llm=cust)
assert "ความต้องการของคุณ" not in seen[-1]
r, _ = A.exam_grade(p, llm=grade)
assert r["score"] == 90 and "package" not in r["breakdown"] and "ความต้องการของลูกค้า" not in seen[-1]                                  # 25+20+20+10+15
F.set_enabled("agent_closing", True)
assert "แนะนำจำนวนภาษา" not in U.get(B + "/exam").text.split('id="result"')[1]
print("exam: package criterion · real totals are not wrong prices · each result keeps its own rubric OK")
print("academy_closing_smoke OK")
