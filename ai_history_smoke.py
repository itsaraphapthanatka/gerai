"""ทดสอบประวัติคำตอบ AI: รวมทุกรอบรายคำถาม · ข้อที่เรียกไม่สำเร็จไม่เข้าตัวหาร · escape คำตอบ · ลูกค้าคนอื่นเปิดไม่ได้ · ไม่ยิงเครือข่าย"""
import os, tempfile, json
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-aihist-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
import bcrypt
from fastapi.testclient import TestClient
import app.db as db, app.ai_visibility as V, app.results as RS, app.marketing as M
from app.main import app

db.init_db()
pw = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
own, other = db.create_tenant("own@test.local", pw, "Own"), db.create_tenant("other@test.local", pw, "Other")
bid, empty = db.create_brand(own, "Shop", "https://shop.co.th/th"), db.create_brand(own, "New", "new.co.th")


def row(engine, q, status, answer="", links=()):
    return {"engine": engine, "question": q, "status": status, "cited": status == "cited", "named": status in ("cited", "named"),
            "others": [], "citations": list(links), "answer": answer, "reason": ""}


def add(day, rows):
    db.add_ai_visibility(bid, V.summarize(rows, day + "T03:30:00", "shop.co.th"))


add("2026-11-02", [row("gemini", "q1", "cited", "แนะนำ Shop <script>x</script>", ["https://www.shop.co.th/geo/1", "https://notshop.co.th/", "https://rival.test/?u=shop.co.th"]),
                   row("chatgpt", "q1", "named", "Shop ดี"), row("gemini", "q2", "absent"), row("chatgpt", "q2", "absent"), row("claude", "q1", "skip")])
add("2026-11-09", [row("gemini", "q3", "error"), row("chatgpt", "q3", "error")])                     # ทั้งรอบเรียกไม่สำเร็จ
add("2026-11-16", [row("gemini", "q1", "absent"), row("gemini", "q3", "named", "ลอง Shop"), row("chatgpt", "q1", "error"), row("chatgpt", "q3", "unsearched")])

h = V.history([r["report"] for r in db.list_ai_visibility(bid, 200)] + ["พัง", None], "https://shop.co.th/th")
assert [r["at"] for r in h["rounds"]] == ["2026-11-16", "2026-11-09", "2026-11-02"], h["rounds"]
assert (h["hits"], h["answered"]) == (3, 6) and [r["failed"] for r in h["rounds"]] == [1, 2, 0] and h["rounds"][0]["unusable"] == 1
assert [q["question"] for q in h["won"]] == ["q1", "q3"] and [q["question"] for q in h["lost"]] == ["q2"]
q1 = h["won"][0]
assert q1["answered"] == 3 and q1["last_at"] == "2026-11-16" and len(q1["hits"]) == 2                 # เคยแนะนำแล้วหลุด = ยังอยู่ในประวัติ
assert next(a for a in q1["hits"] if a["engine"] == "Gemini")["own_links"] == ["https://www.shop.co.th/geo/1"]
print("history: รวมทุกรอบ · ไม่นับข้อที่เรียกไม่สำเร็จ · แยกลิงก์ของเราถูกโดเมน OK")

s = RS.visibility(bid)["series"]
assert [(x["at"], x["hits"], x["asked"]) for x in s] == [("2026-11-02", 2, 4), ("2026-11-16", 1, 2)], s   # รอบที่ล่มทั้งรอบ = ไม่ได้วัด
assert M.ai_trend(bid) is None                                                                         # เหลือรอบที่ถามครบรอบเดียว เทียบไม่ได้
print("visibility: ตัวหาร = คำตอบที่ได้จริง OK")

c = TestClient(app)
U = f"/brands/{bid}/ai/history"
assert c.get(U, follow_redirects=False).headers["location"] == "/login"
c.post("/login", data={"email": "own@test.local", "password": "pw123456"})
r = c.get(U)
assert r.status_code == 200 and "2026-11-02" in r.text and "แนะนำ 2 จาก 3 คำตอบ" in r.text and "เรียกไม่สำเร็จ 2 ข้อ" in r.text, r.text[-3000:]
assert "<script>x</script>" not in r.text and "&lt;script&gt;x" in r.text
assert "ยังไม่มีผลถาม AI" in c.get(f"/brands/{empty}/ai/history").text and U in c.get(f"/brands/{bid}/ai").text
o = TestClient(app)
o.post("/login", data={"email": "other@test.local", "password": "pw123456"})
r = o.get(U, follow_redirects=False)
assert r.status_code in (302, 303) and r.headers["location"] == "/app"
print("หน้าเว็บ: เจ้าของเปิดได้ · คนอื่นเปิดไม่ได้ · คำตอบถูก escape · แบรนด์ใหม่ไม่ล้ม OK")
