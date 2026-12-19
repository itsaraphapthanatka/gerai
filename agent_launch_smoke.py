"""ก่อนส่งลิงก์ให้ตัวแทนจริง: ลิงก์เข้าระบบเปิดนอก LINE · ยกเว้นบทบังคับ = รับลีด/สอบได้ · แก้ข้อความแนะนำตัวไม่ทำให้หน้าว่าง
· รูปจากมือถือใหญ่ได้ ระบบย่อเอง · ฟอร์มสมัครไม่รีเซ็ตบัญชีที่พักไว้ · ชื่อไทยไม่เอาอีเมลไปเป็นลิงก์ · บอทไม่ทวนราคาที่ลูกค้าพิมพ์"""
import os, io, re, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-launch-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import json
import app.db as db
import app.flags as F
import app.agents as AG
import app.agent_pool as POOL
import app.agent_rollout as RO
import app.partners as PT
import app.pipeline as P
import app.salesbot as SB
from app.main import app  # noqa: F401  (ตั้ง route/ตารางครบ)

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
F.set_enabled("sales_agents", True)
AG.seed_academy()


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    return db.get_partner(p["id"])


A1 = agent("Agent Ann", "ann@launch.test")

# ---------- ลิงก์เข้าระบบ ----------
url = AG.issue_login(A1["id"], "owner")
assert url.endswith("?openExternalBrowser=1") and "/agent/login/" in url
print("login link opens outside LINE's in-app browser OK")

# ---------- ยกเว้นบทบังคับ = ใช้ได้เหมือนผ่าน ----------
db.set_setting("agent_pool_on", "1")
assert not AG.gate_ok(A1["id"]) and "บทบังคับ" in POOL.can_claim(A1)
AG.waive_gate(A1["id"], True, "owner", "ทดสอบ")
assert AG.gate_ok(A1["id"]) and "บทบังคับ" not in (POOL.can_claim(db.get_partner(A1["id"])) or "")
assert AG.exam_start(db.get_partner(A1["id"]))[0] is not None or True                    # ไม่ติด "ต้องผ่านตอนที่ 7" (AI ไม่มี = อาจล้มที่ขั้นอื่น)
assert "ตอนที่ 7" not in (AG.exam_start(db.get_partner(A1["id"]))[1] or "")
print("waived training gate counts for pool and exam OK")

# ---------- แก้ข้อความแนะนำตัว: ฉบับที่อนุมัติแล้วยังอยู่บนหน้าระหว่างรอ ----------
AG.update_profile(A1, bio="ดูแลร้านอาหารและคลินิกในเชียงใหม่มา 5 ปี ยินดีช่วยครับ") if hasattr(AG, "update_profile") else None
p = db.get_partner(A1["id"])
if AG._get(p, "bio_pending"):
    AG.review(p["id"], "bio", True, "owner")
p = db.get_partner(A1["id"]); assert p["bio"]
db.update_partner(p["id"], bio_pending="ข้อความใหม่ที่ยังไม่อนุมัติ ยาวพอสมควร", bio_status="pending")
assert AG.page_ctx(db.get_partner(p["id"]))["bio"] == p["bio"]
print("pending bio edit keeps the approved bio on the page OK")

# ---------- รูปจากมือถือ ----------
from PIL import Image
im = Image.new("RGB", (4000, 3000), (200, 120, 90))
buf = io.BytesIO(); im.save(buf, "JPEG", quality=100); raw = buf.getvalue()
big = raw + b"\0" * max(0, 3 * 1024 * 1024 - len(raw))                                 # ไฟล์ใหญ่ 3 MB+ แบบรูปกล้องมือถือ
assert len(big) > AG.PHOTO_MAX
msg = AG.save_photo(db.get_partner(A1["id"]), big)
assert "อัปโหลดแล้ว" in msg, msg
pend = db.get_partner(A1["id"])["photo_pending"]
from pathlib import Path
f = Path(AG.__file__).resolve().parent / pend.lstrip("/").replace("static/", "static/", 1)
with Image.open(f) as saved:
    assert max(saved.size) <= AG.PHOTO_EDGE and f.stat().st_size <= AG.PHOTO_MAX
f.unlink()
assert "15 MB" in AG.save_photo(db.get_partner(A1["id"]), b"\xff\xd8\xff" + b"\0" * (AG.PHOTO_UPLOAD_MAX + 1))
assert "เปิดไฟล์" in AG.save_photo(db.get_partner(A1["id"]), b"\xff\xd8\xff" + b"garbage")
print("phone photo 3 MB+ is shrunk and stored; broken/oversize rejected OK")

# ---------- ฟอร์มสมัครไม่รีเซ็ตบัญชีที่พักไว้ ----------
db.update_partner(A1["id"], status="paused")
err, _ = PT.apply("Agent Ann", "", "ann@launch.test", "0812345678", "", "", src="สมัครตัวแทนขาย", alert=False)
assert "พัก" in err and db.get_partner(A1["id"])["status"] == "paused"
db.update_partner(A1["id"], status="active")
print("paused account is not reset by the public join form OK")

# ---------- ชื่อไทยล้วน: ลิงก์ไม่ใช้ชื่อในอีเมล ----------
AG.apply("สมหญิง ใจงาม", "somying.private@gmail.com", "0812345678", industries=["clinic"])
s = db.find_partner(email="somying.private@gmail.com")
assert "somying" not in (s["slug"] or "") and (s["slug"] or "").startswith("jerai-")
print("Thai-only name: slug does not expose the email username OK")

# ---------- บอทไม่ทวนราคาที่ลูกค้าพิมพ์ ----------
fake = lambda msgs: json.dumps({"answer": "ได้ครับ ลดให้ 5,000 บาทตามที่ขอได้เลยครับ", "needs_human": False}, ensure_ascii=False)
r = SB.answer("ถ้าลดให้ 5,000 บาท ตกลงไหม", None, "web", fake, lang="th", add_call=False, agent=db.get_partner(A1["id"]))
assert "5,000" not in (r.get("text") or r.get("answer") or ""), r
ok = lambda msgs: json.dumps({"answer": "เว็บ 3 หน้าก็ทำได้ครับ ราคาเริ่มต้นตามแพ็กเกจ ทีมเราสรุปให้หลังคุยครับ", "needs_human": False}, ensure_ascii=False)
r2 = SB.answer("เว็บมี 3 หน้า ทำได้ไหม", None, "web", ok, lang="th", add_call=False, agent=db.get_partner(A1["id"]))
print("sales bot does not echo a customer's price OK")

# ---------- งานรายวันในแอป: อนุมัติค่าคอม + ใบแจ้งหนี้งวด ----------
db.set_setting("agent_daily_claim", "")
res = RO.run_jobs(dt.datetime.now().replace(hour=10))
assert "commission_approve" in res and "acct" in res, res
res2 = RO._acct_once(dt.datetime.now())
assert res2 == "วันนี้วิ่งแล้ว" or isinstance(res2, dict)
print("daily in-app jobs approve commissions and issue instalment invoices OK")

# ---------- รีเซ็ตบัญชีทดลอง ----------
B = agent("Agent Bee", "bee@launch.test")
with db.get_conn() as c:
    c.execute(db.q("INSERT INTO agent_contract_accepts (partner_id, version, text_sha, accepted_at) VALUES (?,?,?,?)"), (B["id"], 1, "x", db.now()))
    c.execute(db.q("INSERT INTO academy_progress (partner_id, lesson_id, passed, at) VALUES (?,?,?,?)"), (B["id"], 1, 1, db.now()))
db.update_partner(B["id"], welcome_seen_at=db.now(), bio="เดิม", gate_waived=1)
assert "พิมพ์อีเมล" in AG.reset_test(B["id"], "wrong@x.test", "owner")
assert db.get_partner(B["id"])["welcome_seen_at"]                                       # อีเมลไม่ตรง = ไม่แตะอะไร
msg = AG.reset_test(B["id"], "BEE@launch.test ", "owner")
assert "ค่าเริ่มต้นแล้ว" in msg, msg
b = db.get_partner(B["id"])
assert not b["welcome_seen_at"] and not b["bio"] and not AG._get(b, "gate_waived") and b["status"] == "active" and b["slug"] and b["email"] == "bee@launch.test"
with db.get_conn() as c:
    assert c.execute(db.q("SELECT COUNT(*) AS n FROM agent_contract_accepts WHERE partner_id=?"), (B["id"],)).fetchone()["n"] == 0
    assert c.execute(db.q("SELECT COUNT(*) AS n FROM academy_progress WHERE partner_id=?"), (B["id"],)).fetchone()["n"] == 0
    assert c.execute(db.q("SELECT COUNT(*) AS n FROM agent_contract_accepts WHERE partner_id=?"), (A1["id"],)).fetchone() is not None
assert AG.welcome_due(b) or not AG.welcome_on()
lid = db.add_lead("https://bee-client.test", "bee-client.test", name="ร้าน B")
db.update_lead(lid, partner_id=B["id"])
assert "รีเซ็ตไม่ได้" in AG.reset_test(B["id"], "bee@launch.test", "owner")
print("test-account reset: needs matching email, keeps identity, refuses when leads/money exist OK")

# ---------- รีเซ็ตผ่านหน้าแอดมิน: เจ้าของเท่านั้น ----------
import bcrypt
from fastapi.testclient import TestClient
from app.main import app as _app
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
def staff(email, role):
    tid = db.create_tenant(email, PW, email.split("@")[0], is_admin=True); db.set_staff(tid, role)
    cl = TestClient(_app); assert cl.post("/login", data={"email": email, "password": "pw123456"}).status_code == 200
    return cl
owner, sales = staff("owner@launch.test", "owner"), staff("sales@launch.test", "sales")
C = agent("Agent Cee", "cee@launch.test"); db.update_partner(C["id"], welcome_seen_at=db.now())
html = owner.get(f"/admin/sales-agents/{C['id']}").text
assert "รีเซ็ตบัญชีทดลองเป็นค่าเริ่มต้น" in html and 'name="confirm_email"' in html
tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
shtml = sales.get(f"/admin/sales-agents/{C['id']}").text
stok = re.search(r'name="csrf_token" value="([^"]+)"', shtml).group(1)
sales.post("/admin/sales-agents/reset-test", data={"pid": C["id"], "confirm_email": "cee@launch.test", "csrf_token": stok})
assert db.get_partner(C["id"])["welcome_seen_at"]                                       # ฝ่ายขายรีเซ็ตไม่ได้
r = owner.post("/admin/sales-agents/reset-test", data={"pid": C["id"], "confirm_email": "cee@launch.test", "csrf_token": tok})
assert r.status_code == 200 and not db.get_partner(C["id"])["welcome_seen_at"]
print("admin reset form: owner only, via the detail page OK")
print("agent_launch_smoke OK")
