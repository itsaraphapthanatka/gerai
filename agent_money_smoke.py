"""ค่าคอมตัวแทนก่อนเปิดใช้จริง: ออกใบเสร็จใหม่ไม่จ่ายซ้ำ · ต่ออายุปีที่ 2 ไม่ได้ค่าคอมอัตโนมัติ · งวดของปีแรกได้ครบ
· ลีดของลูกค้าที่จ่ายแล้ว/ของผู้แนะนำคนอื่น ผูกให้คนใหม่ไม่ได้ · ลิงก์แรกได้ (/p/<code> และ ?ref= ไม่ทับคุกกี้เดิม)"""
import os, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-money-"), "smoke.db")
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
import app.partners as PT
import app.pipeline as P
import app.accounting as ACC
import app.mailer as MA
from app.main import app

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
MA.config = lambda: None
F.set_enabled("sales_agents", True)


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    return db.get_partner(p["id"])


A1, B1 = agent("Agent Ann", "ann@money.test"), agent("Agent Bee", "bee@money.test")

# ---------- ออกใบเสร็จใหม่ (แก้ชื่อ/เลขภาษีผู้ซื้อ) หลังจ่ายค่าคอมแล้ว = ไม่จ่ายซ้ำ ----------
lid = db.add_lead("https://shop-one.co.th", "shop-one.co.th", source="audit")
assert PT.attribute(lid, A1["code"])
q = P.create_quote(db.get_lead(lid), "pro", 0, False, cycle="year")
db.update_quote(q["id"], status="claimed"); P.confirm_payment(db.get_quote(q["id"]), "owner")
rc = db.list_acct_docs("receipt", lead_id=lid)[0]
first = AG.lines(receipt_id=rc["id"])
assert len(first) == 1 and first[0]["amount"] > 0
AG.approve_due(dt.datetime.now() + dt.timedelta(days=1)); AG.mark_paid(A1["id"], "owner")
paid = sum(x["amount"] for x in AG.lines(A1["id"]) if x["status"] == "paid")
assert paid == first[0]["amount"]
ACC.reissue(db.get_acct_doc(rc["id"]), "owner")
new_rc = next(r for r in db.list_acct_docs("receipt", lead_id=lid) if r["status"] != "void")
assert new_rc["id"] != rc["id"]
AG.approve_due(dt.datetime.now() + dt.timedelta(days=1))
ls = [x for x in AG.lines(A1["id"]) if x["status"] != "void"]
assert len(ls) == 1 and ls[0]["status"] == "paid" and ls[0]["receipt_id"] == new_rc["id"], ls      # ย้ายตามไปใบใหม่ สถานะเดิม
assert AG.totals(A1["id"])["approved"] == 0                                                         # ไม่มียอดรอจ่ายซ้ำ
print("reissued receipt after payout: commission moves to the new receipt, nothing payable twice OK")

# ใบที่ค่าคอมยังไม่จ่าย ออกใหม่ = ยังรอจ่ายตามเดิม 1 รายการ
lid_b = db.add_lead("https://shop-b.co.th", "shop-b.co.th", source="audit"); PT.attribute(lid_b, A1["code"])
qb = P.create_quote(db.get_lead(lid_b), "pro", 0, False, cycle="year")
db.update_quote(qb["id"], status="claimed"); P.confirm_payment(db.get_quote(qb["id"]), "owner")
rb = db.list_acct_docs("receipt", lead_id=lid_b)[0]
ACC.reissue(db.get_acct_doc(rb["id"]), "owner")
live_b = [x for x in AG.lines(A1["id"]) if x["lead_id"] == lid_b and x["status"] != "void"]
assert len(live_b) == 1 and live_b[0]["status"] == "pending"
print("reissued receipt before payout: still one pending line OK")

# ---------- ต่ออายุปีที่ 2 (รอบบริการเริ่มเดือนที่ 13) = ไม่มีค่าคอมอัตโนมัติ ----------
q2 = db.get_quote(q["id"])
start = dt.date.fromisoformat(new_rc["period_start"][:10]) if new_rc["period_start"] else dt.date.today()
ren = ACC.issue_receipt(q2, ACC._items(q2, first=False), "promptpay", ACC.period_of(q2, ACC.add_months(start, 12)),
                        total=float(q2["period_total"]), send_mail=False)
assert not AG.lines(receipt_id=ren["id"]), "renewal year 2 must not accrue"
print("year-2 renewal: no automatic commission OK")

# ---------- แบ่ง 4 งวด: ทุกงวดในปีแรกได้ค่าคอม แม้ออกใบช้ากว่ารอบ ----------
lid4 = db.add_lead("https://shop-four.co.th", "shop-four.co.th", source="audit"); PT.attribute(lid4, A1["code"])
q4 = P.create_catalog_quote(db.get_lead(lid4), "quarter", ["th"], agent_id=A1["id"])
db.update_quote(q4["id"], status="claimed"); P.confirm_payment(db.get_quote(q4["id"]), "owner")
r1 = db.list_acct_docs("receipt", lead_id=lid4)[0]
s4 = dt.date.fromisoformat(r1["period_start"][:10]) if r1["period_start"] else dt.date.today()
q4 = db.get_quote(q4["id"])
for k in (3, 6, 9):
    d = ACC.issue_receipt(q4, ACC._items(q4, first=False), "promptpay", ACC.period_of(q4, ACC.add_months(s4, k)),
                          total=float(q4["period_total"]), send_mail=False)
    with db.get_conn() as c:                                                         # ออกใบช้ากว่ารอบ 40 วัน
        c.execute(db.q("UPDATE acct_docs SET created_at=? WHERE id=?"),
                  ((dt.datetime.combine(ACC.add_months(s4, k), dt.time()) + dt.timedelta(days=40)).isoformat(timespec="seconds"), d["id"]))
    with db.get_conn() as c:
        c.execute(db.q("DELETE FROM commission_lines WHERE receipt_id=?"), (d["id"],))
    assert AG.accrue(db.get_acct_doc(d["id"])), f"quarter instalment month {k} must accrue"
d = ACC.issue_receipt(q4, ACC._items(q4, first=False), "promptpay", ACC.period_of(q4, ACC.add_months(s4, 12)),
                      total=float(q4["period_total"]), send_mail=False)
assert not AG.lines(receipt_id=d["id"])
print("4 instalments: all of year 1 accrue (even late), month 13 does not OK")

# ---------- ผูกลีด: ลูกค้าที่จ่ายแล้ว / โดเมนที่ผู้แนะนำคนอื่นถืออยู่ ----------
dup = db.add_lead("https://shop-one.co.th", "shop-one.co.th", source="audit")        # ลูกค้า shop-one ตรวจเว็บซ้ำจากอีกเครื่อง
assert not PT.attribute(dup, B1["code"]) and not db.get_lead(dup)["partner_id"]
other = db.add_lead("https://fresh.co.th", "fresh.co.th", source="audit"); assert PT.attribute(other, A1["code"])
dup2 = db.add_lead("https://fresh.co.th", "fresh.co.th", source="audit")
assert not PT.attribute(dup2, B1["code"])                                            # ของ A อยู่แล้ว
assert PT.attribute(db.add_lead("https://fresh.co.th", "fresh.co.th", source="audit"), A1["code"])   # A เองได้
print("existing customer / other agent's domain cannot be claimed OK")

# ---------- ลิงก์แรกได้ ----------
cl = TestClient(app)
r = cl.get(f"/p/{A1['code']}", follow_redirects=False)
assert cl.cookies.get("jr_ref") == A1["code"]
r = cl.get(f"/p/{B1['code']}", follow_redirects=False)
assert cl.cookies.get("jr_ref") == A1["code"] and f"ref={A1['code']}" in r.headers["location"]
import app.main as M
from starlette.requests import Request
req = Request({"type": "http", "headers": [(b"cookie", f"jr_ref={A1['code']}".encode())], "query_string": b""})
assert M._ref(req, B1["code"]) == A1["code"]
req0 = Request({"type": "http", "headers": [], "query_string": b""})
assert M._ref(req0, B1["code"]) == B1["code"]
print("first click wins on /p/<code> and ?ref= OK")
print("agent_money_smoke OK")
