"""ทดสอบหน้านโยบาย /privacy /terms /data-deletion: เปิดได้โดยไม่ล็อกอินและไม่ต้องเปิด flag · ไทยและ ?lang=en · ไม่ noindex
· ชื่อ/อีเมลบริษัทมาจากหน้าตั้งค่าบริษัท (ไม่ตั้ง = ไม่มี None/ช่องว่างแปลก) · มีข้อความที่ Meta/Google ตรวจ · ลิงก์ท้ายหน้า · sitemap"""
import os, tempfile
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-legal-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
from fastapi.testclient import TestClient
import app.db as db, app.main as M, app.legal as LG

db.init_db()
c = TestClient(M.app, base_url="https://jerai.net")

# ยังไม่ตั้งข้อมูลบริษัท: เปิดได้ ไม่มี None
for p in LG.PAGES:
    for q, lang in (("", "th"), ("?lang=en", "en")):
        r = c.get(f"/{p}{q}", follow_redirects=False)
        assert r.status_code == 200, (p, lang, r.status_code)
        t = r.text
        assert LG.TITLES[p][lang] in t and LG.EFFECTIVE[lang] in t
        assert "None" not in t and "noindex" not in t.lower() and "noindex" not in r.headers.get("x-robots-tag", "")
        assert 'href="/privacy' in t and 'href="/terms' in t and 'href="/data-deletion' in t
        assert all(s["h"] in t for s in LG.sections(p, lang))
print("3 pages × th/en open without login or flags OK")

# ข้อมูลบริษัทจากหน้าตั้งค่า
db.set_setting("company_name", "บริษัท ทดสอบ จำกัด")
db.set_setting("company_email", "hello@example.test")
db.set_setting("company_tax_id", "0105500000000")
t = c.get("/privacy").text
assert "บริษัท ทดสอบ จำกัด" in t and "hello@example.test" in t and "0105500000000" in t
assert "hello@example.test" in c.get("/data-deletion?lang=en").text and "hello@example.test" in c.get("/terms").text
# ชื่อ/ที่อยู่ภาษาอังกฤษ: ว่าง = หน้าอังกฤษใช้ภาษาไทย · ตั้งแล้ว = หน้าอังกฤษใช้อังกฤษ หน้าไทยยังเป็นไทย
assert "บริษัท ทดสอบ จำกัด" in c.get("/privacy?lang=en").text
db.set_setting("company_address", "1 ถ.ทดสอบ กรุงเทพมหานคร")
db.set_setting("company_name_en", "Test Co., Ltd.")
db.set_setting("company_address_en", "1 Test Road, Bangkok")
en_p, th_p = c.get("/privacy?lang=en").text, c.get("/privacy").text
assert "Test Co., Ltd." in en_p and "1 Test Road, Bangkok" in en_p and "บริษัท ทดสอบ จำกัด" not in en_p and "ถ.ทดสอบ" not in en_p
assert "บริษัท ทดสอบ จำกัด" in th_p and "ถ.ทดสอบ" in th_p and "Test Co., Ltd." not in th_p
assert "Test Co., Ltd." in c.get("/terms?lang=en").text
print("company name/email/tax id come from settings OK")

# ท้ายหน้าทุกหน้า (รวมหน้าแรก) แสดงชื่อบริษัทตามกฎหมาย + ที่อยู่ — Meta Business Verification ตรวจจากหน้าเว็บ
foot = c.get("/privacy").text.split('class="mk-foot-company"')[1].split("</span>")[0]
assert "บริษัท ทดสอบ จำกัด" in foot and "1 ถ.ทดสอบ กรุงเทพมหานคร" in foot, foot
foot_en = c.get("/privacy?lang=en").text.split('class="mk-foot-company"')[1].split("</span>")[0]
assert "Test Co., Ltd." in foot_en and "1 Test Road, Bangkok" in foot_en, foot_en
assert LG.footer_line("th") == "บริษัท ทดสอบ จำกัด · 1 ถ.ทดสอบ กรุงเทพมหานคร"
db.set_setting("company_address", "")
assert LG.footer_line("th") == "บริษัท ทดสอบ จำกัด"
db.set_setting("company_address", "1 ถ.ทดสอบ กรุงเทพมหานคร")
import app.flags as F
F.set_enabled("marketing_v2", True)
home = c.get("/?lang=th").text
assert 'class="mk-foot-company"' in home and "บริษัท ทดสอบ จำกัด · 1 ถ.ทดสอบ กรุงเทพมหานคร" in home
F.set_enabled("marketing_v2", False)
print("footer shows legal company name + address OK")

# ข้อความที่ผู้ตรวจของ Meta/Google มองหา
en = c.get("/privacy?lang=en").text
assert "Limited Use" in en and "Google API Services User Data Policy" in en
assert "Business integrations" in c.get("/data-deletion?lang=en").text
assert "myaccount.google.com/permissions" in c.get("/data-deletion").text
assert "We do not sell personal data" in en
print("Meta/Google required statements present OK")

# ลิงก์ท้ายหน้าชุดใหม่ และ sitemap
foot = open("app/templates/mk/_footer.html", encoding="utf-8").read()
assert all(f'href="/{p}"' in foot for p in LG.PAGES)
locs = [x["loc"] for x in M._self_pages("https://jerai.net")]
assert "https://jerai.net/privacy" in locs and "https://jerai.net/terms" in locs

# sandbox (GEO_SITE_NOINDEX): robots.txt ปิดทั้งเว็บ แต่บอทของ Meta อ่านหน้านโยบาย + หน้าแรกได้ (App Review ต้องสเครป URL เหล่านี้)
from urllib.robotparser import RobotFileParser
_was = M.SITE_NOINDEX
M.SITE_NOINDEX = True
rp = RobotFileParser(); rp.parse(c.get("/robots.txt").text.splitlines())
for ua in ("facebookexternalhit/1.1", "Facebot"):
    assert all(rp.can_fetch(ua, f"https://jerai.net/{p}") for p in LG.PAGES), ua
    assert not rp.can_fetch(ua, "https://jerai.net/admin") and not rp.can_fetch(ua, "https://jerai.net/app")
for ua in ("Googlebot", "bingbot", "GPTBot"):
    assert not any(rp.can_fetch(ua, f"https://jerai.net/{p}") for p in ("", *LG.PAGES)), ua
M.SITE_NOINDEX = _was
print("footer links + sitemap OK")
print("ALL OK")
