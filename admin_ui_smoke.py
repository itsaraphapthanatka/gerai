"""ทดสอบหน้าตาหลังบ้าน (เมนูจัดกลุ่ม + แท็บ + ส่วนพับ): ทุกหน้าในเมนูเปิดได้ · แท็บชี้หาส่วนที่มีจริงครบ · id ไม่ซ้ำ
· แท็กปิดครบ · เมนูแต่ละบทบาทเห็นเฉพาะหน้าที่เปิดได้ · หน้าการส่งอีเมลเปิดได้แม้ยังไม่เคยตรวจโดเมน"""
import os, re, json, sys, tempfile, subprocess
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
ROOT = Path(__file__).resolve().parent
d = Path(tempfile.mkdtemp(prefix="jorai-ui-")) / "uat.db"
env = {**os.environ, "PYTHONUTF8": "1"}
env.pop("DATABASE_URL", None)
r = subprocess.run([sys.executable, str(ROOT / "scripts" / "uat_seed.py"), "--db", str(d)], capture_output=True, text=True, env=env, timeout=600)
assert r.returncode == 0, r.stderr[-2000:]
logins = json.loads((d.parent / "uat_logins.txt").read_text(encoding="utf-8"))
os.environ.pop("DATABASE_URL", None)
os.environ.update({"GEO_DB_PATH": str(d), "GEO_AUTORUN": "0", "GEO_DEEP_AUDIT": "0", "AI_BASE_URL": "http://127.0.0.1:9", "LITELLM_BASE_URL": ""})
from fastapi.testclient import TestClient
from app.main import app

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
LOOSE = {"p", "li", "td", "th", "tr", "tbody", "thead", "option", "dt", "dd"}       # HTML ยอมให้ไม่ปิด


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__(); self.stack, self.bad, self.ids, self.tabs, self.panels, self.nested = [], [], Counter(), [], [], []
        self.feed(html); self.bad += [t for t in self.stack if t not in LOOSE]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"): self.ids[a["id"]] += 1
        if a.get("role") == "tab": self.tabs.append((a["id"], a["aria-controls"]))
        if a.get("role") == "tabpanel": self.panels.append((a["aria-labelledby"], a["id"]))
        if tag == "form" and "form" in self.stack: self.nested.append(a.get("action"))
        if tag not in VOID: self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in VOID: return
        while self.stack and self.stack[-1] != tag and self.stack[-1] in LOOSE and tag not in LOOSE: self.stack.pop()
        if self.stack and self.stack[-1] == tag: self.stack.pop()
        elif tag not in LOOSE: self.bad.append("/" + tag)


def login(role):
    c = TestClient(app)
    assert c.post("/login", data={"email": logins[role]["email"], "password": logins[role]["password"]}).status_code == 200, role
    return c


def menu(html):
    nav = html[html.index("<nav"):html.index("</nav>")]
    return [h for h in dict.fromkeys(re.findall(r'href="(/[^"#?]*)"', nav)) if h.startswith("/admin")]


TABBED = {"/admin/accounts", "/admin/settings", "/admin/leads/1", "/admin/decisions", "/admin/sales-agents", "/admin/academy", "/admin/skills", "/admin/revenue",
          "/admin/deliverability", "/admin/email", "/admin/appointments", "/admin/inbox", "/admin/jobs", "/admin/tasks", "/admin/staff", "/admin/marketing"}
own = login("owner"); home = own.get("/admin").text; links = menu(home)
assert len(links) >= 25 and home.count('class="nav-g"') == 8 and {"/admin/sales-agents", "/admin/academy", "/admin/appointments", "/admin/revenue", "/admin/jobs", "/admin/people", "/admin/teams", "/admin/accounts", "/admin/payments", "/admin/today"} <= set(links), links
for p in sorted(set(links) | TABBED | {"/admin/academy?edit=1", "/admin/skills?edit=ceo", "/admin/calls"}):
    x = own.get(p); assert x.status_code == 200, (p, x.status_code)
    g = Page(x.text); dup = [k for k, n in g.ids.items() if n > 1]
    assert not dup and not g.nested and not g.bad, (p, dup, g.nested, g.bad[:5])
    if p in TABBED:
        assert len(g.tabs) >= 2 and sorted(g.tabs) == sorted(g.panels), (p, g.tabs, g.panels)      # ทุกแท็บมีส่วนของมัน และไม่มีส่วนที่ไม่มีแท็บเปิด
    if p in links and p != "/admin/office":
        nav = x.text[x.text.index("<nav"):x.text.index("</nav>")]
        assert 'aria-current="page"' in nav or 'class="active"' in nav or "active" in nav, p        # เมนูบอกได้ว่าอยู่หน้าไหน
print(f"pages: {len(links)} หน้าในเมนูเปิดได้ · แท็บ/ส่วนจับคู่ครบ · id ไม่ซ้ำ · แท็กปิดครบ ✓")

for role in ("sales", "marketing", "finance", "delivery"):
    c = login(role); first = {"sales": "/admin/deals", "marketing": "/admin/marketing", "finance": "/admin/accounting", "delivery": "/admin/delivery"}[role]
    got = menu(c.get(first).text); assert got, role
    for p in got:
        x = c.get(p); assert x.status_code == 200 and "admin_denied" not in str(x.url), (role, p, x.status_code)
assert "/admin/settings" not in menu(login("sales").get("/admin/deals").text)
print("roles: เมนูของแต่ละบทบาทมีแต่หน้าที่เปิดได้ ✓")

x = own.get("/admin/deliverability"); assert x.status_code == 200 and "ยังไม่ได้ตรวจ" in x.text   # เดิมหน้านี้ล้มเมื่อยังไม่เคยตรวจโดเมน
x = own.get("/admin/settings").text
assert all(f'id="{i}"' in x for i in ("line-staff", "company", "models")) and 'id="settings"' in own.get("/admin/appointments").text     # ปลายทางลิงก์จาก LINE/หน้าอื่นยังอยู่
print("links: ปลายทางของลิงก์เดิมยังอยู่ · การส่งอีเมลเปิดได้ก่อนตรวจโดเมน ✓")
x = own.post("/admin/settings/company", data={"name": "บริษัท ตัวอย่าง", "address": "99 ถนนตัวอย่าง", "tax_id": "123"}).text          # กรอกผิด = ยังไม่บันทึก แต่ไม่ทำของที่พิมพ์หาย
assert "ยังไม่ได้บันทึก" in x and 'value="บริษัท ตัวอย่าง"' in x and 'value="123"' in x and 'value="บริษัท ตัวอย่าง"' not in own.get("/admin/settings").text
print("form: ข้อมูลบริษัทผิดแล้วค่าที่พิมพ์ยังอยู่ ✓")
print("admin_ui_smoke OK")
