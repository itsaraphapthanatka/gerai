"""คู่มือวิดีโอหลังบ้าน (app/guide.py): ปุ่มคู่มือทุกหน้าหลังบ้าน · วิดีโอต้อนรับเด้งหลัง login ครั้งเดียว · ลูกค้าไม่เห็น
· หน้ารวม /admin/guide · ทุกประโยคมีไฟล์เสียง · selector ทุกตัวอยู่ในเทมเพลตจริง (กันเปลี่ยนหน้าแล้วคู่มือชี้ผิด)"""
import os
import tempfile
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-"), "smoke.db")
import json
import re
from pathlib import Path
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.guide as guide
from app.main import app

db.init_db()
pw = bcrypt.hashpw(b"adminpass", bcrypt.gensalt(rounds=4)).decode()
db.create_tenant("owner@guide.test", pw, "Owner", is_admin=True)
db.create_tenant("buyer@guide.test", pw, "Buyer", is_admin=False)


def gdata(html):
    m = re.search(r'<script type="application/json" id="guide-data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


c = TestClient(app)
r = c.post("/login", data={"email": "owner@guide.test", "password": "adminpass"})
assert str(r.url).rstrip("/").endswith("/admin"), r.url
d = gdata(r.text)
assert d and d["auto_welcome"] is True, "หน้าแรกหลัง login ต้องเด้งวิดีโอต้อนรับ"
assert d["page"]["key"] == "admin" and 'class="guide-btn' in r.text
assert len(d["welcome"]["scenes"]) == len(guide.WELCOME_STEPS) + 1
d2 = gdata(c.get("/admin").text)
assert d2["auto_welcome"] is False, "วิดีโอต้อนรับเด้งครั้งเดียวต่อการเข้าสู่ระบบ"
print("login → welcome once: ok")

r = c.get("/admin/guide")
assert r.status_code == 200 and "คู่มือการใช้งาน" in r.text
for g in guide.GUIDES:
    assert g["title"] in r.text, g["key"]
print("/admin/guide lists", len(guide.GUIDES), "modules: ok")

for path, key in [("/admin/leads", "leads"), ("/admin/settings", "settings"), ("/admin/staff", "staff"),
                  ("/notifications", "notifications"), ("/admin/office", "office"), ("/app", "app")]:
    r = c.get(path)
    assert r.status_code == 200, (path, r.status_code)
    gd = gdata(r.text)
    assert gd and gd["page"] and gd["page"]["key"] == key, (path, gd and gd["page"])
    assert gd["page"]["scenes"][0]["type"] == "card" and len(gd["page"]["scenes"]) == 4 + len(guide.for_path(path)["steps"])
print("page guides render: ok")

c2 = TestClient(app)
r = c2.post("/login", data={"email": "buyer@guide.test", "password": "adminpass"})
assert "guide-data" not in r.text and "guide-btn" not in r.text, "ลูกค้าไม่เห็นคู่มือหลังบ้าน"
assert c2.get("/admin/guide", follow_redirects=False).status_code in (302, 303, 307)
print("customer sees no admin guide: ok")

# ทุกโมดูลมีครบ 4 คำถาม + มีขั้นตอน · ทุกประโยคมีเสียง
for g in guide.GUIDES:
    assert all(g[k].strip() for k in ("what", "who", "why", "result")) and g["steps"], g["key"]
    sc = guide.SCRIPT.get(g["key"])   # บทพูดแยกไฟล์ (guide_script.json) ต้องครบและจำนวนขั้นตรงกับหน้าจอ
    assert sc and all(sc["say"][k].strip() for k in ("what", "who", "why", "result")) and sc["bye"].strip(), g["key"]
    assert len(sc["steps"]) == len(g["steps"]), (g["key"], len(sc["steps"]), len(g["steps"]))
assert set(guide.SCRIPT) == {g["key"] for g in guide.GUIDES}, "บทพูดมีคีย์เกินหรือขาด"
man = json.loads((guide.AUDIO_DIR / "manifest.json").read_text(encoding="utf-8"))
missing = [t for t in guide.all_texts(silent=False) if guide.audio_name(t) not in man or not (guide.AUDIO_DIR / guide.audio_name(t)).exists()]
assert not missing, f"ขาดเสียง {len(missing)} ประโยค — รัน scripts/build_guide_audio.py: {missing[:3]}"
assert guide.SILENT <= {g["key"] for g in guide.GUIDES}
print("narration audio for", len(set(guide.all_texts(silent=False))), "lines: ok · ยังไม่อัดเสียง:", ", ".join(sorted(guide.SILENT)))

# selector ต้องอ้างถึงของที่มีในเทมเพลตจริง: id / class ตัวแรกของ selector ต้องพบในเทมเพลตที่เกี่ยว
tpl = "\n".join(p.read_text(encoding="utf-8") for p in Path("app/templates").glob("*.html") if p.name != "_guide.html")
bad = []
for g in guide.GUIDES:
    for st in g["steps"]:
        for sel in st[0].split("|") + ([st[3]] if len(st) > 3 else []):
            for tok in re.findall(r"#([\w-]+)|\.([\w-]+)", sel):
                name = tok[0] or tok[1]
                if name.startswith(("tab-", "tb-", "sk-")):   # id ที่เทมเพลตประกอบเอง (ui.tabs("key") · sk-<ชื่อเอเจนต์>) → เช็คแค่ส่วนท้าย
                    name = name.split("-", 1)[1]
                if name not in tpl:
                    bad.append((g["key"], sel, name))
assert not bad, bad
print("selectors exist in templates: ok")
print("guide_smoke OK")
