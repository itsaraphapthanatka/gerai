"""ทดสอบ stage 19: ข้อมูล UAT สร้างได้ แยกขาด และทุกบทบาทเริ่มจากจุดที่เอกสาร UAT บอกได้จริง
· ฝ่ายขาย/การตลาดเปิดหน้าการเงินไม่ได้ · ฝ่ายบัญชีเปิดได้ · ลูกค้าเห็นพื้นที่งานของตัวเอง · พันธมิตรเห็นแค่สถานะ · ผู้เยี่ยมชมเปิดรายงานได้
· ไม่มี route สำหรับเทสต์/fixture เปิดสู่สาธารณะ"""
import os, re, json, sys, tempfile, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parent
d = Path(tempfile.mkdtemp(prefix="jorai-uat-")) / "uat.db"
env = {**os.environ, "PYTHONUTF8": "1"}
env.pop("DATABASE_URL", None)
r = subprocess.run([sys.executable, str(ROOT / "scripts" / "uat_seed.py"), "--db", str(d)], capture_output=True, text=True, env=env, timeout=600)
assert r.returncode == 0, r.stderr[-2000:]
logins = json.loads((d.parent / "uat_logins.txt").read_text(encoding="utf-8"))
assert set(logins) >= {"owner", "sales", "marketing", "finance", "delivery", "buyer", "partner", "visitor"}

os.environ.pop("DATABASE_URL", None)
os.environ.update({"GEO_DB_PATH": str(d), "GEO_AUTORUN": "0", "GEO_DEEP_AUDIT": "0", "AI_BASE_URL": "http://127.0.0.1:9", "LITELLM_BASE_URL": ""})
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute
from app.main import app


def login(role):
    c = TestClient(app)
    assert c.post("/login", data={"email": logins[role]["email"], "password": logins[role]["password"]}).status_code == 200, role
    return c


START = {"owner": ["/admin", "/admin/tasks", "/admin/jobs", "/admin/delivery", "/admin/revenue", "/admin/today"],
         "sales": ["/admin/today", "/admin/deals"], "marketing": ["/admin/analytics"], "finance": ["/admin/revenue", "/admin/accounting"],
         "delivery": ["/admin/delivery"], "buyer": ["/app", "/app/delivery"]}
for role, paths in START.items():
    c = login(role)
    for p in paths:
        x = c.get(p)
        assert x.status_code == 200, (role, p, x.status_code)
for role in ("sales", "marketing"):
    x = login(role).get("/admin/revenue", follow_redirects=False)
    assert x.status_code in (302, 303, 403) or "รายได้ · ที่มา · ต้นทุน" not in x.text, role          # ไม่ใช่ฝ่ายบัญชี = ไม่เห็นเงิน
x = login("sales").get("/admin/delivery").text                                                     # ดูอย่างเดียว = ไม่เห็นปุ่มสั่งงาน
assert not any(s in x for s in ("/admin/delivery/items/", "ร่างแผนจากผลตรวจ", "ยกเลิกพื้นที่งาน"))
x = login("sales").get("/admin/today").text                                                        # เมนูขายเรียงตามงาน: วันนี้ → ลูกค้าเข้ามา → ปิดการขาย
assert 'href="/admin/today"' in x and 'href="/upgrade"' not in x                                   # ทีมงานไม่เห็นเมนูอัปเกรดของลูกค้า
assert x.index('data-g="users"') < x.index('data-g="sell"') < x.index('data-g="clients"')
assert x.index("nav-pins") < x.index('href="/admin/leads"') < x.index('data-g="users"')                      # ลูกค้าเป้าหมายอยู่เมนูหลักด้านบน (ไม่ซ่อนในหมวด)
assert 'href="/admin/settings"' not in x and 'href="/admin/staff"' not in x                                                                       # ไม่มีสิทธิ์หมวดทีม/ระบบ = ไม่เห็นหัวข้อ
from app import db as _db
_db.set_setting("agency_mode", "1")                                                                 # ลูกค้าที่ทีมดูแลให้: หน้าแบรนด์เหลือ 3 อย่าง
bc = login("buyer")
bid = re.search(r'href="/brands/(\d+)"', bc.get("/app").text).group(1)
x = bc.get(f"/brands/{bid}").text
assert "พื้นที่งานส่งมอบ" in x and "รายงานผลรายเดือน" in x and "คุยกับทีม" in x
assert f'/brands/{bid}/speed' not in x and f'/brands/{bid}/autopilot' not in x and f'href="/brands/{bid}/questions"' not in x
x = login("owner").get(f"/brands/{bid}").text                                               # ทีมงานยังเห็นการ์ดเครื่องมือครบ
assert f'/brands/{bid}/speed' in x
_db.set_setting("agency_mode", "0")
for role in ("owner", "marketing"):
    x = login(role).get("/admin/delivery").text
    assert "ยกเลิกพื้นที่งาน" in x, role
o = login("owner")
assert "พื้นที่งานส่งมอบ:" in o.get("/admin/c360/uat-buyer.example-uat.test").text                      # C360 เห็นสถานะพื้นที่งาน
buyer = login("buyer")
assert "รอคุณอยู่" in buyer.get("/app/delivery").text
anon = TestClient(app)
assert anon.get(logins["visitor"]["url"]).status_code == 200
pg = anon.get(logins["partner"]["url"]).text
assert "uat-buyer.example-uat.test" in pg and "บริการหลัก" not in pg                                  # พันธมิตรเห็นสถานะ ไม่เห็นข้อมูลธุรกิจ
assert "ยังไม่มี — ค่าแนะนำเกิดเมื่อ" not in pg                                                         # ผู้ซื้อที่แนะนำจ่ายแล้ว → มีค่าแนะนำ (ลำดับข้อมูลทดสอบตรงของจริง)
paths = [r.path for r in app.routes if isinstance(r, APIRoute)]
assert not [p for p in paths if re.search(r"(fixture|/debug|/__|/test/|uat)", p)]                       # ไม่มี route ทดสอบ/fixture
print("uat_fixture_smoke OK")
