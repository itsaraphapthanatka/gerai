"""กองลีดให้ตัวแทน (agent_pool): Prospecting ติดกลุ่มธุรกิจ → เข้ากองเมื่อเปิด · ระบบไม่ทักลีดในกองเอง
ตัวแทนเห็นเฉพาะกลุ่มที่ถนัด · ต้องผ่านบทบังคับ · ใครรับก่อนได้ไป · เพดานต่อวัน · 7 วันไม่ติดต่อ = คืนกอง · เจ้าของเปิด/ปิดในตั้งค่า"""
import os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-pool-"), "smoke.db")
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["LITELLM_BASE_URL"] = ""
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.agent_pool as POOL
import app.partners as PT
import app.pipeline as P
import app.followup as FU
from app.main import app
from agent_dash_pages import dash_all

db.init_db()
db.set_setting("agent_welcome", "0")                  # วิดีโอต้อนรับตัวแทนทดสอบแยกใน agent_welcome_smoke.py
P.alert_admins = lambda *a, **kw: None
PW = bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode()
F.set_enabled("sales_agents", True)


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login_as(p):
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)})
    return cl


def agent(name, email, inds):
    AG.apply(name, email, "0810000000", industries=inds)
    p = db.find_partner(email=email)
    PT.activate(p, "owner")
    return db.get_partner(p["id"])


A1 = agent("Clinic Ann", "ann@pool.test", ["clinic"])
B1 = agent("Food Bob", "bob@pool.test", ["food"])
N1 = agent("All Nok", "nok@pool.test", [])

# จัดกลุ่มจากคำค้น/ชื่อธุรกิจ
assert POOL.industry_of("คลินิกทันตกรรม จัดฟัน กรุงเทพ") == "clinic" and POOL.industry_of("ร้านอาหาร คาเฟ่ เชียงใหม่") == "food"
assert POOL.industry_of("สำนักงานบัญชี รับทำบัญชี") == "pro" and POOL.industry_of("อะไรก็ไม่รู้") is None

# กองปิด: ติดกลุ่มแต่ไม่เข้ากอง ระบบทักตามเดิม
l0 = db.add_lead("https://old-clinic.test", "old-clinic.test", source="prospect")
POOL.mark(l0, "คลินิกทันตกรรม จัดฟัน กรุงเทพ")
x = db.get_lead(l0)
assert x["industry"] == "clinic" and not x["pool_at"] and not POOL.held(x)
print("pool off: industry tagged, not pooled, system outreach unchanged OK")

# เจ้าของเปิดกองในตั้งค่า
tid = db.create_tenant("owner@pool.test", PW, "Owner", is_admin=True); db.set_staff(tid, "owner")
own = TestClient(app); own.post("/login", data={"email": "owner@pool.test", "password": "pw123456"})
h = own.get("/admin/settings").text
assert 'name="pool_on"' in h and "ส่งลีดเข้ากองให้ตัวแทนขายกดรับ" in h
own.post("/admin/settings/prospect", data={"segments": "", "daily": "10", "enabled": "1", "pool_on": "1", "pool_daily": "2"})
assert POOL.on() and POOL.daily_cap() == 2
print("settings: owner turns pool on with daily cap OK")


def pooled(dom, q, score=50, email=""):
    lid = db.add_lead(f"https://{dom}", dom, source="prospect", name=dom.split(".")[0])
    db.update_lead(lid, score=score, email=email or None, notes=f"พบจากคำค้น: {q}", status="new")
    POOL.mark(lid, q)
    return lid


c1 = pooled("smile-dental.test", "คลินิกทันตกรรม จัดฟัน กรุงเทพ", 72, "hi@smile-dental.test")
c2 = pooled("glow-clinic.test", "คลินิก ความงาม ภูเก็ต", 60)
f1 = pooled("noodle-house.test", "ร้านอาหาร คาเฟ่ เชียงใหม่", 55)
u1 = pooled("mystery.test", "อะไรสักอย่าง ชลบุรี", 40)
assert db.get_lead(c1)["pool_at"] and POOL.held(db.get_lead(c1))

# ระบบไม่ทักลีดในกองเอง (CEO ร่างทัก · SDR ติดตาม)
db.update_lead(c1, audit_json=json.dumps({"checks": []}))
assert P.ceo_propose(db.get_lead(c1)) is None
db.update_lead(c2, status="contacted")
assert "ตัวแทน" in FU.eligible(db.get_lead(c2))
db.update_lead(c2, status="new")
print("pooled leads: CEO outreach and SDR follow-up skipped OK")

# แต่ละคนเห็นเฉพาะกลุ่มที่ถนัด (+ ลีดยังไม่จัดกลุ่ม) · ไม่เห็นอีเมล/เบอร์ก่อนรับ
va = POOL.view(A1)
ids = [r["id"] for r in va["rows"]]
assert c1 in ids and c2 in ids and u1 in ids and f1 not in ids and ids[0] == c1          # เรียงตามโอกาสขาย
assert next(r for r in va["rows"] if r["id"] == c1)["email"] is True
assert {f1, u1} <= {r["id"] for r in POOL.view(B1)["rows"]} and c1 not in {r["id"] for r in POOL.view(B1)["rows"]}
assert {c1, c2, f1, u1} <= {r["id"] for r in POOL.view(N1)["rows"]}                         # ไม่เลือกกลุ่ม = เห็นทุกกลุ่ม
print("view: own industries + unclassified · sorted by score · no contact details before claim OK")

# ยังไม่ผ่านบทบังคับ = รับไม่ได้ (หน้าแสดงเหตุผล ไม่มีปุ่ม)
ca = login_as(A1)
page = dash_all(ca, A1['token'])
assert "กองลีดจากระบบ" in page and "ผ่านบทบังคับ" in page and "smile-dental" in page and "hi@smile-dental.test" not in page, ("กองลีดจากระบบ" in page, "ผ่านบทบังคับ" in page, "smile-dental" in page, "hi@smile-dental.test" in page, page[:400])
assert f"/pool/{c1}/claim" not in page
r = ca.post(f"/agent/{A1['token']}/pool/{c1}/claim", data={"csrf_token": csrf_of(page)}, follow_redirects=False)
assert db.get_lead(c1)["partner_id"] is None
AG.gate_passed = lambda pid: True
page = dash_all(ca, A1['token'])
assert f"/pool/{c1}/claim" in page and "รับลีดนี้" in page
print("gate: must pass mandatory lessons before claiming OK")

# รับลีด (ต้องมี CSRF) → เป็นดีลของตัวแทน
assert ca.post(f"/agent/{A1['token']}/pool/{c1}/claim", follow_redirects=False).status_code == 403
r = ca.post(f"/agent/{A1['token']}/pool/{c1}/claim", data={"csrf_token": csrf_of(page)}, follow_redirects=False)
x = db.get_lead(c1)
assert r.status_code == 303 and x["partner_id"] == A1["id"] and x["pool_claimed_at"] and x["agent_status"] == "new"
assert c1 not in {r["id"] for r in POOL.view(N1)["rows"]}
page = dash_all(ca, A1['token'])
assert "smile-dental.test" in page and "ไม่งั้นลีดคืนกอง" in page
assert POOL.claim(N1, c1) == "ลีดนี้ไม่อยู่ในกองแล้ว" or "รับลีดนี้ไปแล้ว" in POOL.claim(N1, c1)
assert POOL.claim(B1, c2) == "ลีดนี้อยู่นอกกลุ่มธุรกิจที่คุณเลือก"
print("claim: CSRF · first come first served · becomes the agent's deal · other industries refused OK")

# เพดานต่อวัน
assert POOL.claim(A1, c2).startswith("รับ ")
assert "รับครบ 2 ราย" in POOL.claim(A1, u1) and db.get_lead(u1)["partner_id"] is None
print("daily cap OK")

# 7 วันไม่บันทึกว่าติดต่อ → คืนกอง · ติดต่อแล้วไม่คืน
old = (dt.datetime.now() - dt.timedelta(days=8)).isoformat(timespec="seconds")
db.update_lead(c1, pool_claimed_at=old); db.update_lead(c2, pool_claimed_at=old, agent_status="contacted")
assert POOL.release_due() == 1
x, y = db.get_lead(c1), db.get_lead(c2)
assert x["partner_id"] is None and x["pool_claimed_at"] is None and x["pool_at"] and y["partner_id"] == A1["id"]
assert any(e["kind"] == "pool_release" for e in db.list_lead_events(c1, 10))
assert c1 in {r["id"] for r in POOL.view(N1)["rows"]}
print("release: 7 days without contact returns to pool · contacted kept OK")

# ปิดกอง = ลีดที่ยังไม่มีใครรับกลับไปให้ระบบทักได้ · ลีดที่ตัวแทนรับแล้วยังเป็นของตัวแทน (ระบบไม่ทัก)
POOL.save_config(False, "2")
assert not POOL.held(db.get_lead(f1)) and POOL.held(db.get_lead(c2))
assert "กองลีดจากระบบ" not in dash_all(ca, A1['token'])
print("agent_pool_smoke OK")
