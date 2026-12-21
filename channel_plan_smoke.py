"""ทดสอบแผนช่องทางรายเดือน (app/channel_plan.py) แบบไม่ยิงเน็ต
ข้อมูลไม่พอ = ไม่วางแผน · แบ่งงบตามแหล่งที่ AI ใช้ตอนไม่มีเรา (รวมเท่างบ · ขั้นต่ำ 1 · ต่ำกว่า 10% ไม่ทำ)
· จำนวนต่อรอบ Autopilot · ลำดับคำถาม · เลือกหน้าเปรียบเทียบ · Autopilot เขียนตามแผนจริง · หน้าเว็บ"""
import os, re, json, tempfile, datetime
os.environ["LITELLM_BASE_URL"] = ""
os.environ.setdefault("GEO_DEAP_AUDIT", "0")
os.environ.setdefault("GEO_DEEP_AUDIT", "0")
os.environ.setdefault("GEO_CS", "0")
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-plan-"), "smoke.db")
import bcrypt
from fastapi.testclient import TestClient
import app.channel_plan as cp
import app.citation_types as ct
import app.autopilot as autopilot
import app.db as db
import app.main as M


def T(**gap):
    """ผลสรุปจำลอง: gap = จำนวนคำตอบที่ไม่มีเรา ต่อประเภท"""
    return [{"type": t, "label": ct.TYPES[t]["label"], "gap": gap.get(t, 0), "answers": gap.get(t, 0) + 1,
             "hosts": [{"host": f"{t}.example", "n": gap.get(t, 0)}] if gap.get(t) else []} for t in ct.TYPES]


# ---- ข้อมูลไม่พอ / ไม่มีช่องว่าง ----
p = cp.make({"enough": False, "answers": 20, "min_answers": 60})
assert not p["ready"] and p["reason"] == "not_enough" and p["answers"] == 20
assert cp.summary_text(p) == "ยังวางแผนไม่ได้ — ข้อมูลยังน้อย"
assert not cp.make({"enough": True, "gap_answers": 5, "types": T()})["ready"]

# ---- แบ่งงบ: รวมเท่างบพอดี · ขั้นต่ำ 1 · < 10% ไม่ได้ ----
S = {"enough": True, "answers": 120, "gap_answers": 90,
     "types": T(corporate=40, competitor=20, social=30, ugc=6, editorial=4, reference=3, institutional=2),
     "questions": [{"question": "q-corp", "types": {}, "gap_types": {"corporate": 9, "social": 1}},
                   {"question": "q-comp", "types": {}, "gap_types": {"competitor": 7, "corporate": 2}},
                   {"question": "q-soc", "types": {}, "gap_types": {"social": 8}}]}
p = cp.make(S, budget=12)
by = {c["key"]: c for c in p["channels"]}
assert p["ready"] and p["basis"] == "gap" and sum(c["pieces"] for c in p["channels"]) == 12, by
assert by["article"]["pieces"] > by["social"]["pieces"] > by["comparison"]["pieces"] >= 1, {k: c["pieces"] for k, c in by.items()}
assert by["review"]["pieces"] == 0 and by["press"]["pieces"] == 0     # 6/105 และ 4/105 < 10%
assert by["directory"]["weight"] == 5 and by["directory"]["pieces"] == 0   # รวม 2 ประเภท
assert [q["question"] for q in by["article"]["questions"]] == ["q-corp", "q-comp"]
assert by["comparison"]["questions"][0] == {"question": "q-comp", "n": 7}
assert p["auto_month"] == by["article"]["pieces"] + by["comparison"]["pieces"] and p["comparison_questions"] == ["q-comp"]
assert cp.summary_text(p) == f"เดือนนี้ 12 ชิ้น · ระบบทำเอง {p['auto_month']} ชิ้น"
# งบน้อยกว่าช่องทางที่ผ่านเกณฑ์ → เอาตัวหนักสุดก่อน
p2 = cp.make(S, budget=2)
assert {c["key"]: c["pieces"] for c in p2["channels"] if c["pieces"]} == {"article": 1, "social": 1}
# ถูกอ้างครบทุกคำตอบ (ไม่มีช่องว่าง) → ใช้การโผล่ทั้งหมดแทน
p3 = cp.make(dict(S, gap_answers=0), budget=6)
assert p3["ready"] and p3["basis"] == "answers" and sum(c["pieces"] for c in p3["channels"]) == 6
print("make: ไม่พอ/ไม่มีช่องว่าง/แบ่งงบ/ขั้นต่ำ/เกณฑ์ 10%/งบน้อย/ไม่มีช่องว่าง OK")

# ---- งบ · ต่อรอบ · จำนวนของ Autopilot ----
assert cp.budget_for(30) == 12 and cp.budget_for(3) == 3 and cp.budget_for(None) == 12 and cp.budget_for(0) == 12
assert [cp.per_round(m) for m in (0, 1, 4, 5, 8, 40)] == [0, 1, 1, 2, 2, 5]
assert cp.content_count(p, 0) == 0                      # ลูกค้าตั้งวัดอย่างเดียว = เคารพเสมอ
assert cp.content_count(p, 1) == p["auto_round"] and cp.content_count({"ready": False}, 3) == 3
assert cp.content_count({"ready": False}, None) == 1
gaps = [{"question": "zzz"}, {"question": "q-soc"}, {"question": "q-comp"}, {"question": "q-corp"}]
assert [g["question"] for g in cp.order_gaps(gaps, p)] == ["q-comp", "q-corp", "zzz", "q-soc"]   # 9 เท่ากัน → ลำดับเดิม
assert cp.order_gaps(gaps, {"ready": False}) == gaps
assert cp.ctype_for("q-comp", p, "qa") == "comparison" and cp.ctype_for("q-corp", p, "listicle") == "listicle"
assert autopilot.summarize_step("plan", p).startswith("เดือนนี้ 12 ชิ้น")
print("budget/per_round/content_count/order_gaps/ctype_for OK")

# ---- ของจริงผ่าน DB: Autopilot เขียนตามแผน ----
db.init_db()
tid = db.create_tenant("plan@test.com", bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "Plan")
db.set_plan(tid, "pro")
with db.get_conn() as c:
    bid = c.execute(db.q("INSERT INTO brands(tenant_id,name,domain,market,created_at) VALUES(?,?,?,?,?) RETURNING id"),
                    (tid, "Acme", "acme.co.th", "widgets", db.now())).fetchone()["id"]
qids = {}
for qq in ("ร้านไหนดี", "เทียบยี่ห้อ", "ราคาเท่าไหร่"):
    qids[qq] = db.add_question(bid, qq) if hasattr(db, "add_question") else None
qs = db.list_questions(bid)
assert len(qs) == 3, qs
at = datetime.datetime.now().isoformat(timespec="microseconds")
rows = []
for e in ("chatgpt", "claude", "perplexity", "gemini"):
    for i in range(16):                                    # 4 เจ้า × 16 = 64 คำตอบ ≥ 60
        q = qs[i % 3]
        cites = {"ร้านไหนดี": ["https://shop-a.com/", "https://shop-b.com/x"],
                 "เทียบยี่ห้อ": ["https://rival.co.th/p", "https://shop-a.com/"],
                 "ราคาเท่าไหร่": ["https://shop-b.com/price"]}[q["question"]]
        rows.append({"engine": e, "question_id": q["id"], "question": q["question"], "citations": cites, "checked_at": at + str(i)})
db.add_ai_visibility(bid, {"checked_at": at, "rows": rows, "asked": 64, "cited": 0, "named": 0, "rate": 0})
db.set_brand_citation_profile(bid, "", "rival.co.th")
s, plan = M.brand_channel_plan(bid)
assert s["answers"] == 64 and plan["ready"] and plan["budget"] == 12, (s["answers"], plan.get("reason"))
pk = {c["key"]: c["pieces"] for c in plan["channels"]}
assert pk["article"] > pk["comparison"] >= 1 and sum(pk.values()) == 12, pk
assert plan["comparison_questions"] == ["เทียบยี่ห้อ"]
# ไม่มีรอบ monitor = ไม่มี gap → ใส่รอบ monitor ที่ทุกข้อยังไม่โผล่
with db.get_conn() as c:
    rid = c.execute(db.q("INSERT INTO monitoring_runs(brand_id,started_at,status) VALUES(?,?,?) RETURNING id"), (bid, db.now(), "done")).fetchone()["id"]
    for q in qs:
        c.execute(db.q("INSERT INTO run_results(run_id,question_id,question,brand_present) VALUES(?,?,?,?)"), (rid, q["id"], q["question"], 0))
made_ctypes = []
orig = M.geo_content.generate_content
M.geo_content.generate_content = lambda b, q, lang, ctype: made_ctypes.append((q, ctype)) or {
    "title": q, "meta_title": q, "meta_desc": q, "body_md": "x", "schema_json": "{}"}
made = M._autopilot_content(dict(db.get_brand(bid)), 2, "draft")
M.geo_content.generate_content = orig
assert [m["question"] for m in made] == ["เทียบยี่ห้อ", "ร้านไหนดี"], made        # คำถามที่มีคู่แข่ง/เว็บธุรกิจมากสุดก่อน
assert made_ctypes[0] == ("เทียบยี่ห้อ", "comparison"), made_ctypes
print("Autopilot: เรียงคำถามตามแผน + คำถามที่มีคู่แข่งเขียนเป็นหน้าเปรียบเทียบ OK")

# ---- หน้าเว็บ ----
cl = TestClient(M.app)
cl.post("/login", data={"email": "plan@test.com", "password": "pw123456"})
page = cl.get(f"/brands/{bid}/citations").text
assert "แผนเดือนนี้" in page and "หน้าเปรียบเทียบ" in page and "ระบบทำเอง" in page and "Autopilot เขียนบทความรอบละ" in page, page[:300]
with db.get_conn() as c:
    c.execute(db.q("UPDATE brands SET autopilot_content=0 WHERE id=?"), (bid,))
assert "Autopilot ตั้งไว้วัดอย่างเดียว" in cl.get(f"/brands/{bid}/citations").text
import app.i18n as I
I.load(force=True)
for lg in [l for l in I.LANGS if l != "th"]:
    main = re.search(r"<main[\s\S]*?</main>", cl.get(f"/brands/{bid}/citations?lang={lg}").text).group(0)
    vis = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>|<[^>]+>", " ", main)
    for qq in ("ร้านไหนดี", "เทียบยี่ห้อ", "ราคาเท่าไหร่"):        # คำถามของลูกค้าเป็นข้อมูล ไม่ต้องแปล
        vis = vis.replace(qq, "")
    left = re.findall(r"\S*[฀-๿]+\S*", vis.replace("เจอ.AI", ""))
    assert not left, (lg, left[:8])
    assert not re.search(r"[฀-๿]", I.tr(cp.summary_text(plan), lg) + I.tr("วางแผนช่องทาง", lg))
print("หน้า /citations: แผนเดือนนี้ + ทุกภาษา OK")
print("channel_plan_smoke OK")
