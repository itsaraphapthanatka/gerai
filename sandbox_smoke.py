"""ทดสอบสวิตช์ sandbox: GEO_SITE_NOINDEX=1 → ทุกหน้า noindex + robots.txt ปิดทั้งเว็บ · ไม่ตั้ง = แบบเดิม
แยก 2 โปรเซสเพราะค่าอ่านตอน import · ไม่ยิงเครือข่าย · DB ชั่วคราว"""
import os, subprocess, sys, tempfile

CHILD = r'''
import os, sys
from fastapi.testclient import TestClient
import app.db as db; db.init_db()
import app.main as m
c = TestClient(m.app)
on = sys.argv[1] == "1"
r = c.get("/robots.txt"); assert r.status_code == 200
h = c.get("/login")
if on:
    assert r.text.endswith("User-agent: *\nDisallow: /\n"), r.text          # บอททั่วไป/เครื่องมือค้นหา: ปิดทั้งเว็บ
    from urllib.robotparser import RobotFileParser
    rp = RobotFileParser(); rp.parse(r.text.splitlines())
    assert not any(rp.can_fetch(ua, u) for ua in ("Googlebot", "bingbot", "GPTBot") for u in ("/", "/privacy", "/login"))
    assert rp.can_fetch("facebookexternalhit/1.1", "/privacy") and not rp.can_fetch("facebookexternalhit/1.1", "/login")   # Meta อ่านได้แค่หน้านโยบาย
    assert h.headers.get("x-robots-tag") == "noindex, nofollow"
else:
    assert "Disallow: /\n" != r.text.split("User-agent: *\n", 1)[-1]
    assert "x-robots-tag" not in h.headers                          # หน้าสาธารณะของจริงยังให้ค้นเจอได้
print("ok", on)
'''

for val in ("1", ""):
    env = dict(os.environ)
    env.pop("DATABASE_URL", None)
    env.update({"GEO_DB_PATH": os.path.join(tempfile.mkdtemp(prefix="geo-smoke-"), "s.db"), "GEO_SITE_NOINDEX": val,
                "LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_AUTORUN": "0", "PYTHONUTF8": "1"})
    p = subprocess.run([sys.executable, "-c", CHILD, "1" if val else "0"], env=env, capture_output=True, text=True,
                       cwd=os.path.dirname(os.path.abspath(__file__)))
    assert p.returncode == 0, p.stdout + p.stderr
print("sandbox_smoke: ผ่าน")
