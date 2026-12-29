"""ทดสอบเมื่อ AI บางเจ้าล้มทั้งรอบ: แจ้งแอดมินครั้งเดียว · เตือนซ้ำสัปดาห์ถัดไป · หายแล้วล้างสถานะ · ข้อความจริงเห็นเฉพาะทีมงานและไม่มีคีย์หลุด
· รุ่นโมเดล ChatGPT ต้องไม่ใช่รุ่นที่ถูกปิด และมีราคาในตาราง · ไม่ยิงเครือข่าย"""
import os, tempfile, datetime as dt
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-aialert-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
for k in ("GEO_AI_MODEL_OPENAI", "GEO_OR_MODEL_OPENAI", "GEO_AI_PRICES"):
    os.environ.pop(k, None)
import bcrypt, httpx
from fastapi.testclient import TestClient
import app.db as db, app.ai_visibility as V, app.main as main

db.init_db()
pw = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
adm, own = db.create_tenant("adm@test.local", pw, "Adm", is_admin=True), db.create_tenant("own@test.local", pw, "Own")
bid, bid2 = db.create_brand(own, "Shop", "shop.co.th"), db.create_brand(own, "Shop2", "shop2.co.th")
for b in (bid, bid2):
    db.add_question(b, "q1", "th"); db.add_question(b, "q2", "th")

m = V.MODELS["chatgpt"]
assert m == "gpt-6.2-sol" and V.OR_MODELS["chatgpt"] == "openai/" + m and m in V.prices()["chatgpt"]
assert V.estimate_cost("chatgpt", m, {"in": 1e6, "out": 1e6, "searches": 1000}) == 22.0
from app.redact import redact
for k in ("sk-proj-ABCDEFGHIJKLMNOP", "sk-ant-api03-ABCDEFGHIJKLMNOP", "pplx-ABCDEFGHIJKLMNOP", "AIzaABCDEFGHIJKLMNOP", "AQ.ABCDEFGHIJKLMNOP"):
    assert "ABCDEFGHIJ" not in redact("bad key: " + k), k
assert redact("risk-assessment-for-warehouse task-management-software") == "risk-assessment-for-warehouse task-management-software"
print("รุ่น ChatGPT + ราคา OK")

# ask จริง ผ่าน _post ปลอม: ChatGPT ตอบ 404 พร้อมคีย์ปนมาใน body · Gemini ตอบได้ · อีกสองเจ้าไม่มีคีย์
V.route = lambda e: "direct" if e in ("chatgpt", "gemini") else None
sent, down = [], {"chatgpt": True}
def fake(url, headers, payload):
    if "openai" in url:
        sent.append(payload)
        if down["chatgpt"]:
            r = httpx.Response(404, text='{"error":{"code":"model_not_found","message":"sk-proj_ABCDEFGHIJKLMNOP no model <b>x</b>"}}', request=httpx.Request("POST", url))
            r.raise_for_status()
    return {}
V._post = fake
V.CALLERS = {**V.CALLERS, "gemini": lambda q: {}}
V.PARSERS = {**V.PARSERS, "gemini": lambda raw: ("Shop ดี", ["https://shop.co.th/"]), "chatgpt": lambda raw: ("Shop ดี", ["https://shop.co.th/"])}
V.USAGE = {**V.USAGE, "gemini": lambda raw: {"in": 1, "out": 1, "searches": 1}, "chatgpt": lambda raw: {"in": 1, "out": 1, "searches": 1}}
notes = lambda t=adm: [n["message"] for n in db.list_notifications(t) if "ChatGPT" in n["message"]]

res = main.run_ai_visibility(bid)
assert sent[0]["model"] == m and res["by_engine"]["chatgpt"]["errors"] == 2 and res["by_engine"]["gemini"]["asked"] == 2
assert len(notes()) == 1 and "model_not_found" in notes()[0] and "ABCDEFGHIJ" not in notes()[0], notes()
assert not notes(own)                                                      # ลูกค้าไม่ได้รับข้อความภายใน
main.run_ai_visibility(bid2)
assert len(notes()) == 1                                                   # คีย์เดียวกันทุกแบรนด์ ไม่เตือนซ้ำ
db.set_setting("ai_down:ChatGPT", (dt.datetime.now() - dt.timedelta(days=7) + dt.timedelta(minutes=1)).isoformat())
main.run_ai_visibility(bid)
assert len(notes()) == 2                                                   # สัปดาห์ถัดไปยังล้ม = เตือนอีกครั้ง
print("แจ้งแอดมิน: ครั้งเดียวต่อเจ้า · สัปดาห์ถัดไปเตือนซ้ำ · ไม่มีคีย์หลุด OK")

def page(email, path):
    c = TestClient(main.app); c.post("/login", data={"email": email, "password": "pw123456"})
    r = c.get(path); assert r.status_code == 200, (path, r.status_code); return r.text
for path in (f"/brands/{bid}/ai", f"/brands/{bid}/ai/history"):
    a, o = page("adm@test.local", path), page("own@test.local", path)
    assert "model_not_found" in a, "admin"
    assert "<b>x</b>" not in a and "ABCDEFGHIJ" not in a, "escape"
    assert "model_not_found" not in o, (path, "customer", o[o.find("model_not_found") - 300:][:400])
print("ข้อความผิดพลาดจริง: ทีมงานเห็น ลูกค้าไม่เห็น escape แล้ว OK")

down["chatgpt"] = False
main.run_ai_visibility(bid)
assert not db.get_setting("ai_down:ChatGPT")
down["chatgpt"] = True
main.run_ai_visibility(bid)
assert len(notes()) == 3                                                   # หายแล้วล้มใหม่ = เรื่องใหม่
db.notify_admins = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
db.set_setting("ai_down:ChatGPT", "")
assert main.run_ai_visibility(bid)["rows"]                                 # แจ้งเตือนพัง ผลวัดยังอยู่
print("กลับมาตอบได้ = ล้างสถานะ · แจ้งเตือนพังไม่กระทบผลวัด OK")
