"""ตัวแทนเพิ่มลีดเอง → ตรวจเว็บให้ทันที ผลเข้าดีลเดิมและใบเตรียมคุย · ปุ่มตรวจเว็บของลีดเก่า/ตรวจไม่สำเร็จ · เพดานต่อวัน
· ระบบยังไม่ทักลูกค้าแทนตัวแทน แม้ลีดมีผลตรวจแล้ว"""
import os, re, tempfile, datetime as dt, json
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-leadaudit-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.agent_pool as POOL
import app.closer as CL
import app.followup as FU
import app.netguard as NG
import app.orchestrator as OR
import app.partners as PT
import app.pipeline as P
import app.site_health as SH
import app.snapshot as SNAP
from app.main import app

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
NG.url_public = lambda u: "internal" not in u                 # ไม่ถาม DNS จริง
F.set_enabled("sales_agents", True)
F.set_enabled("agent_closing", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])
calls, mode = [], {"m": "ok"}


def fake_checks(site, progress=None, timeout=None, deadline=None, **k):
    calls.append(site)
    if mode["m"] == "boom":
        raise RuntimeError("x")
    for key, _ in SNAP.STEPS:
        progress(key)
    down = mode["m"] == "down"
    return {"site": site, "checks": [{"key": "home", "label": "เปิดหน้าแรก", "status": "fail" if down else "ok", "detail": ""},
                                     {"key": "llms", "label": "llms.txt", "status": "fail", "detail": ""},
                                     {"key": "schema", "label": "ข้อมูลโครงสร้าง", "status": "fail", "detail": ""}], "skipped": []}


SH.run_checks = fake_checks
SNAP.RUN_INLINE = True
csrf_of = lambda html: re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    AG.submit_lesson(p["id"], req["id"], [q["answer"] for q in AG.quiz_of(req)])
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(cl.get(f"/agent/login/{tok}").text)}, follow_redirects=False)
    return db.get_partner(p["id"]), cl


A1, U = agent("Agent Ann", "ann@la.test")
B1, UB = agent("Agent Bee", "bee@la.test")
base, bb = f"/agent/{A1['token']}", f"/agent/{B1['token']}"
add = lambda cl, b, **d: cl.post(b + "/leads/new", data={"csrf_token": csrf_of(cl.get(b).text), "consent": "1", **d})
run = lambda cl, b, lid, **d: cl.post(f"{b}/lead/{lid}/audit", data={"csrf_token": csrf_of(cl.get(b + '/find').text), **d}, follow_redirects=False)
n_leads = lambda dom: sum(1 for l in db.list_leads(None, 5000) if l["domain"] == dom)
find = lambda dom: db.find_lead_by_domain(dom)

# ---------- เพิ่มลีด → ตรวจเลย ผลเข้าดีลเดิม ----------
assert "ระบบตรวจเว็บให้ทันที" in U.get(base + "/find").text
r = add(U, base, site="smile.co.th", name="คลินิกยิ้ม", contact="0811111111")
x = find("smile.co.th")
assert r.status_code == 200 and "เริ่มตรวจเว็บให้แล้ว" in r.text and len(calls) == 1 and "smile.co.th" in calls[0], calls
assert n_leads("smile.co.th") == 1 and x["audit_json"] and x["token"] and x["source"] == "agent" and x["partner_id"] == A1["id"] and x["contact"] == "0811111111"
pg = U.get(f"{base}/lead/{x['id']}").text
assert f"/audit/{x['token']}" in pg and ">ดูผลตรวจเว็บ</a>" in pg and f"/lead/{x['id']}/audit\"" not in pg
assert TestClient(app).get(f"/audit/{x['token']}").status_code == 200
pr = U.get(f"{base}/lead/{x['id']}/prep").text
assert "ตรวจเว็บ 3 ข้อ ต้องแก้ 2 ข้อ" in pr and "ยังไม่มีผลตรวจ" not in pr
n = len(calls)
assert "มีผลตรวจเว็บแล้ว" in add(U, base, site="smile.co.th").text and len(calls) == n          # เพิ่มซ้ำ/กดซ้ำ ไม่ตรวจซ้ำ
print("add lead: audited at once · same deal · report + prep use the result · no repeat OK")

# ---------- ระบบไม่ทักแทนตัวแทน ----------
old = (dt.datetime.now() - dt.timedelta(days=3)).isoformat(timespec="seconds")
with db.get_conn() as c:
    c.execute(db.q("UPDATE leads SET created_at=?, score=80, call_json=? WHERE id=?"), (old, json.dumps({"phone": "0811111111"}), x["id"]))
ctl = db.add_lead("https://cold.co.th", "cold.co.th", source="prospect", audit_json=x["audit_json"], score=80)      # ตัวเทียบ: ลีดที่ระบบหาเอง ต้องยังถูกหยิบ
with db.get_conn() as c:
    c.execute(db.q("UPDATE leads SET created_at=?, call_json=? WHERE id=?"), (old, json.dumps({"phone": "0822222222"}), ctl))
x = db.get_lead(x["id"])
assert POOL.held(x) and P.ceo_propose(x) is None and not POOL.held(db.get_lead(ctl))
ids = [c["lead"]["id"] for c in CL.call_list(limit=50)]
assert ctl in ids and x["id"] not in ids
with db.get_conn() as c:
    c.execute(db.q("UPDATE leads SET call_json=NULL WHERE id IN (?,?)"), (x["id"], ctl))
OR.plan(dt.datetime.now())
with db.get_conn() as c:
    rows = [dict(t) for t in c.execute("SELECT * FROM agent_tasks").fetchall()]
ref = [json.loads(t["args_json"])["lead_ids"] for t in rows if t["kind"] == "refind"]
assert ref and ctl in ref[0] and x["id"] not in ref[0], ref
db.update_lead(x["id"], partner_id=None)
assert not POOL.held(db.get_lead(x["id"]))                                                          # ถอนจากตัวแทนแล้ว = กลับเป็นลีดของทีม
db.update_lead(x["id"], partner_id=A1["id"])
print("agent's own lead stays untouched: no outreach · no call list · no contact re-search OK")

# ---------- ลีดเก่าไม่มีผล → ปุ่มตรวจเว็บ ----------
lo = db.add_lead("https://old.co.th", "old.co.th", source="agent"); db.update_lead(lo, partner_id=A1["id"], agent_status="new")
pg = U.get(f"{base}/lead/{lo}").text
assert f'action="{base}/lead/{lo}/audit"' in pg and ">ตรวจเว็บ</button>" in pg and ">ดูผลตรวจเว็บ</a>" not in pg
pr = U.get(f"{base}/lead/{lo}/prep").text
assert f'formaction="{base}/lead/{lo}/audit"' in pr
n = len(calls)
assert U.post(f"{base}/lead/{lo}/audit").status_code == 403 and run(UB, bb, lo).status_code == 404 and len(calls) == n      # ไม่มี CSRF · ดีลของคนอื่น
assert UB.get(f"{bb}/lead/{lo}/audit-state").status_code == 404 and TestClient(app).get(f"{base}/lead/{lo}/audit-state").status_code == 401
r = run(U, base, lo, back="prep")
assert r.headers["location"].startswith(f"{base}/lead/{lo}/prep?notice=") and len(calls) == n + 1
s = U.get(f"{base}/lead/{lo}/audit-state").json()
assert s["state"] == "done" and s["url"].endswith("/audit/" + db.get_lead(lo)["token"])
print("older lead: button on deal and prep · CSRF · owner only OK")

# ---------- กำลังตรวจ / ล้ม / เปิดเว็บไม่ได้ ----------
mode["m"] = "boom"
add(U, base, site="boom.co.th"); b = find("boom.co.th")
pg = U.get(f"{base}/lead/{b['id']}").text
assert "ตรวจเว็บไม่สำเร็จ" in pg and "ตรวจอีกครั้ง" in pg and ">ดูผลตรวจเว็บ</a>" not in pg and b["partner_id"] == A1["id"]
mode["m"] = "down"
run(U, base, b["id"])
assert "เปิดเว็บนี้ไม่ได้" in U.get(f"{base}/lead/{b['id']}").text
mode["m"] = "ok"
run(U, base, b["id"])
assert AG.audit_state(db.get_lead(b["id"]))["state"] == "done"
SNAP._save(lo, {"state": "running", "updated_at": db.now(), "steps": []})
pg = U.get(f"{base}/lead/{lo}").text
assert f'data-audit="{base}/lead/{lo}/audit-state"' in pg and "กำลังตรวจเว็บ" in pg
n = len(calls); run(U, base, lo); assert len(calls) == n                                            # กดซ้ำระหว่างตรวจ
print("running · failed · site down · retry OK")

# ---------- เว็บภายใน + เพดานต่อวัน ----------
li = db.add_lead("https://internal.co.th", "internal.co.th", source="agent"); db.update_lead(li, partner_id=A1["id"])
assert AG.start_audit(A1, li) == (False, "ตรวจเว็บนี้ไม่ได้ เช็กที่อยู่เว็บอีกครั้ง") and len(calls) == n
AG.AUDITS_PER_AGENT_PER_DAY = db.count_actor_events("agent_audit", f"agent:{A1['id']}", "2000")
r = add(U, base, site="over.co.th")
assert "ครบ" in r.text and find("over.co.th")["partner_id"] == A1["id"] and len(calls) == n            # ลีดยังเพิ่มได้ แค่ไม่ตรวจ
add(UB, bb, site="bee.co.th"); assert len(calls) == n + 1                                             # เพดานแยกรายตัวแทน
F.set_enabled("agent_closing", False)
assert ">ดูผลตรวจเว็บ</a>" in U.get(base + "/deals").text and ">ตรวจเว็บ</button>" in U.get(base + "/deals").text        # โหมดแนะนำลูกค้าใช้ได้เหมือนกัน
print("agent_lead_audit_smoke OK")
