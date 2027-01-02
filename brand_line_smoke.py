"""ทดสอบผูก LINE ของลูกค้ากับแบรนด์ (app/brand_line.py) — LINE เป็นตัวปลอม ไม่ยิงเน็ต
แบรนด์ที่ไม่มีใบเสนอราคา: สร้างลิงก์ → ลูกค้าผูกผ่าน LINE Login → ได้การ์ดยืนยัน + การ์ดเชื่อมเพจ → ปุ่มส่งลิงก์เดิมส่งถึง LINE นี้
ยังไม่เป็นเพื่อน = ส่งตอนเพิ่มเพื่อน · ลิงก์ผิด/หมดอายุ/ยกเลิกระหว่างทาง = ผูกไม่ได้ · ผูกแล้วไม่ได้สิทธิ์เข้าระบบ · การเชื่อมเพจหลุด = บอกลูกค้าครั้งเดียว"""
import os, re, tempfile, datetime as dt
from urllib.parse import urlsplit, parse_qs
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-bline-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["PUBLIC_BASE_URL"] = "https://jerai.net"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
import app.db as db, app.flags as F, app.agents as AG, app.partners as PT, app.pipeline as P, app.social_connect as SC
import app.connect_link as CL, app.brand_line as BL, app.customer_line as CU, app.line_login as LL, app.line_oa as LO, app.main as M

db.init_db()
db.set_setting("agent_welcome", "0"); db.set_setting("line_oa_id", "@jeraitest")
P.RUN_INLINE = True
alerts, sent, FAKE, DOWN = [], [], {}, [False]
P.alert_admins = lambda *a, **k: alerts.append(a)
LO.config = lambda: {"token": "t", "secret": "s"}
LO._post = lambda path, body: (not DOWN[0]) and (sent.append((path, body)) or True)
SC.available = lambda: {"meta": True, "google": False, "facebook": True, "instagram": True, "gbp": False}
U = {n: "U" + n * 32 for n in "abcdef"}


def fake_http(method, url, **kw):
    if url == LL.TOKEN:
        return 200, {"id_token": "idt", "access_token": "at"}
    if url == LL.VERIFY:
        return 200, {"aud": kw["data"]["client_id"], "nonce": kw["data"]["nonce"], "sub": FAKE["uid"], "name": FAKE["name"]}
    return 200, {"friendFlag": FAKE["friend"]}


LL._http = fake_http
client = lambda: TestClient(M.app, base_url="https://jerai.net", follow_redirects=False)
tok_of = lambda h: re.search(r'name="csrf_token" value="([^"]+)"', h).group(1)
to = lambda uid: [b["messages"] for p, b in sent if b.get("to") == uid]


def tenant(email, admin=0):
    tid = db.create_tenant(email, M.hash_pw("pw123456"), "T", is_admin=bool(admin))
    db.set_plan(tid, "pro")
    return tid


def login(email):
    c = client(); c.post("/login", data={"email": email, "password": "pw123456"}); return c


def pair(c, page, uid, name="คุณเอ", friend=True, mid=None):
    """เปิดหน้า → กดผูก LINE → กลับจาก LINE · mid = สิ่งที่เกิดระหว่างอยู่หน้า LINE"""
    r = c.post(page + "/line", data={"csrf_token": tok_of(c.get(page).text)})
    assert r.headers["location"].startswith(LL.AUTHORIZE), r.headers["location"]
    st = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    FAKE.update(uid=uid, name=name, friend=friend)
    if mid:
        mid()
    return c.get("/auth/line/callback", params={"code": "good", "state": st})


own = tenant("owner@bl.test"); tenant("admin@bl.test", 1); tenant("x@bl.test")
bid, other = db.create_brand(own, "JKP Demo", "jkp-demo.co.th"), db.create_brand(own, "Other Demo", "other-demo.co.th")
adm = login("admin@bl.test")

# ---------- LINE Login ปิด = ไม่มีปุ่ม บอกเหตุผล ----------
h = adm.get(f"/brands/{bid}/channels").text
assert "LINE ของลูกค้า" in h and "ต้องเปิด LINE Login" in h and "channels/line/new" not in h
ctok, _ = CL.create(bid, "t")
assert "/line" not in re.findall(r'action="([^"]+)"', client().get(f"/connect/k/{ctok}").text).__str__()
LL.save_config("2001234567", "a" * 32); F.set_enabled("line_login", True)
assert BL.on()

# ---------- สร้างลิงก์ ----------
ct = tok_of(adm.get(f"/brands/{bid}/channels").text)
assert adm.post(f"/brands/{bid}/channels/line/new").status_code == 403                                          # ไม่มี CSRF
assert "bl=new" in adm.post(f"/brands/{bid}/channels/line/new", data={"csrf_token": ct}).headers["location"]
h = adm.get(f"/brands/{bid}/channels?bl=new").text
link = re.search(r'value="https://jerai\.net(/connect/l/[^"]+)"', h).group(1)
row = db.brand_line_link_of(bid)
assert link.rsplit("/", 1)[1] not in row["token_hash"] + row["token_enc"] and link in re.search(r'data-line-text="([^"]+/connect/l/[^"]+)"', h).group(1)
x = login("x@bl.test"); xt = tok_of(x.get("/login").text) if "csrf_token" in x.get("/login").text else ""
assert x.post(f"/brands/{bid}/channels/line/new", data={"csrf_token": xt}).status_code in (303, 307, 403) and db.brand_line_link_of(bid)["token_hash"] == row["token_hash"]
print("ปิด LINE Login = บอกเหตุผล · สร้างลิงก์ รหัสไม่เก็บตรง ๆ · คนนอกสร้างแทนไม่ได้ OK")

# ---------- ลูกค้าผูก: การ์ดยืนยัน + การ์ดเชื่อมเพจ · ลิงก์เชื่อมเพจที่ส่งไปแล้วยังใช้ได้ ----------
assert db.line_users_of_brand(bid) == []
cu = client(); r = cu.get(link)
assert r.status_code == 200 and "JKP Demo" in r.text and r.headers["referrer-policy"] == "no-referrer" and "no-store" in r.headers["cache-control"]
assert not db.brand_lines(bid) and db.brand_line_link_of(bid)["opened_at"]                                       # เปิดดูเฉย ๆ ไม่ผูก
r = pair(cu, link, U["a"])
assert r.headers["location"] == link + "?line=ok" and "ผูก LINE แล้ว" in cu.get(link + "?line=ok").text
msgs = to(U["a"])
assert len(msgs) == 1 and "JKP Demo" in str(msgs[0][0]) and f"/connect/k/{ctok}" in str(msgs[0][1]), msgs        # ใช้ลิงก์เดิม ไม่ทำให้เสีย
assert CL.state(CL.lookup(ctok)) == "active" and CL.latest(bid)["sent_via"] == "line"
assert db.line_users_of_brand(bid) == [U["a"]] and db.line_users_of_brand(other) == []
assert sum("ผูก LINE แล้ว" in a[0] and "คุณเอ" in a[0] for a in alerts) == 1 and any("ผูก LINE แล้ว" in n["message"] for n in db.list_notifications(own))
assert pair(cu, link, U["a"]).headers["location"].endswith("line=ok") and len(to(U["a"])) == 1 and len(alerts) == 1 and len(db.brand_lines(bid)) == 1   # กดซ้ำ
print("ลูกค้าผูกเอง: การ์ดยืนยัน + เชื่อมเพจด้วยลิงก์เดิม · แจ้งทีมครั้งเดียว · กดซ้ำไม่ส่งซ้ำ OK")

# ---------- ผูกแล้วไม่ได้สิทธิ์เข้าระบบ ----------
assert db.tenants_of_line(U["a"]) == [] and LL.tenant_for(U["a"]) is None and LL.staff_for(U["a"]) is None
assert cu.get("/app").status_code == 303 and cu.get(f"/brands/{bid}/channels").status_code == 303
print("LINE ที่ผูกกับแบรนด์เข้าบัญชีลูกค้าไม่ได้ OK")

# ---------- ยังไม่เป็นเพื่อน → ส่งตอนเพิ่มเพื่อน แทนการ์ดทักทาย ----------
c2 = client(); r = pair(c2, link, U["b"], "คุณบี", friend=False)
assert r.headers["location"].endswith("line=add") and not to(U["b"])
h = c2.get(link + "?line=add").text
assert "เพิ่มเพื่อนเจอ.AI" in h and "line.me/R/ti/p/%40jeraitest" in h and "ยังไม่ได้เพิ่มเพื่อน" in adm.get(f"/brands/{bid}/channels").text
ev = lambda uid, i: P.handle_line_webhook({"events": [{"type": "follow", "source": {"userId": uid}, "replyToken": "rt" + i, "webhookEventId": i}]})
n = len(sent); ev(U["b"], "e1")
assert len(sent) == n + 1 and sent[-1][0] == "/message/reply" and "JKP Demo" in str(sent[-1][1])
ev(U["b"], "e2"); assert "JKP Demo" not in str(sent[-1][1])                                                     # ครั้งต่อไป = ทักทายปกติ
ev(U["f"], "e3"); assert "JKP Demo" not in str(sent[-1][1])                                                     # คนทั่วไปไม่กระทบ
DOWN[0] = True; pair(client(), link, U["c"], "คุณซี"); assert db.brand_lines_waiting(U["c"]) and not to(U["c"])   # LINE ล่ม = ยังค้างไว้
DOWN[0] = False; ev(U["c"], "e4"); assert not db.brand_lines_waiting(U["c"])
print("ยังไม่เป็นเพื่อน/ส่งไม่ผ่าน → ส่งตอนเพิ่มเพื่อนครั้งเดียว · คนอื่นได้การ์ดทักทายเดิม OK")

# ---------- ลิงก์ใช้ไม่ได้ ----------
c3 = client()
assert pair(c3, link, U["d"], mid=lambda: db.drop_brand_line_link(bid)).headers["location"] == link and U["d"] not in db.line_users_of_brand(bid)   # ยกเลิกระหว่างอยู่หน้า LINE
assert c3.get(link).status_code == 410 and c3.get("/connect/l/nope").status_code == 410
t1 = BL.create(bid, "t"); t2 = BL.create(bid, "t"); assert not BL.lookup(t1) and BL.lookup(t2)                   # ลิงก์ใหม่ทับเก่า
assert BL.resolve("connect", t2) is None and BL.resolve("line", ctok) is None and BL.resolve("", t2) is None     # ใช้ข้ามชนิดไม่ได้
c3.get("/login"); k = tok_of(client().get(f"/connect/l/{t2}").text)
assert client().post(f"/connect/l/{t2}/line").status_code == 403 and client().post(f"/connect/z/{t2}/line").status_code in (403, 404)
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE brand_line_links SET expires_at=?"), ((dt.datetime.now() - dt.timedelta(minutes=1)).isoformat(timespec="seconds"),))
assert client().get(f"/connect/l/{t2}").status_code == 410 and BL.view(db.get_brand(bid))["url"] == ""
t3 = BL.create(bid, "t"); BL.MAX = 3
assert pair(client(), f"/connect/l/{t3}", U["d"]).headers["location"].endswith("line=full") and len(db.brand_lines(bid)) == 3
assert "ครบจำนวนแล้ว" in client().get(f"/connect/l/{t3}?line=full").text
BL.MAX = 10
c4 = client(); pg = f"/connect/l/{t3}"                                                                          # กดครั้งแรกแล้วแอปเด้งไปคนละเบราว์เซอร์ → ครั้งที่สองปิดเข้าอัตโนมัติ
go = lambda: c4.post(pg + "/line", data={"csrf_token": tok_of(c4.get(pg).text)}).headers["location"]
assert "disable_auto_login" not in go() and "disable_auto_login=true" in go()
print("ยกเลิก/หมดอายุ/ลิงก์เก่า/ข้ามชนิด/ครบจำนวน = ผูกไม่ได้ · เด้งคนละเบราว์เซอร์ ลองใหม่ได้ OK")

# ---------- ผูกจากหน้าเชื่อมเพจ = ไม่ส่งการ์ดเชื่อมเพจซ้ำ ----------
h = client().get(f"/connect/k/{ctok}").text
assert "รับแจ้งเตือนทาง LINE" in h
c5 = client(); r = pair(c5, f"/connect/k/{ctok}", U["e"], "คุณอี")
assert r.headers["location"] == f"/connect/k/{ctok}?line=ok" and len(to(U["e"])) == 1 and len(to(U["e"])[0]) == 1
assert "ผูก LINE แล้ว" in c5.get(f"/connect/k/{ctok}?line=ok").text

# ---------- หน้าแอดมิน: เห็นชื่อ ไม่เห็น userId · เอาออกได้ เฉพาะแบรนด์นี้ ----------
h = adm.get(f"/brands/{bid}/channels").text
assert "คุณเอ" in h and "คุณอี" in h and not any(u in h for u in U.values()) and "LINE ลูกค้า 4 บัญชี" in h
e = next(r for r in db.brand_lines(bid) if r["line_user_id"] == U["e"])
adm.post(f"/brands/{other}/channels/line/remove", data={"csrf_token": ct, "row": e["id"]}); assert U["e"] in db.line_users_of_brand(bid)
adm.post(f"/brands/{bid}/channels/line/remove", data={"csrf_token": ct, "row": e["id"]}); assert U["e"] not in db.line_users_of_brand(bid)
for lg in ("en", "zh", "ja", "ko"):
    assert "ผูก LINE" not in re.sub(r"(?s)data-(line-text|t)=\"[^\"]*\"", "", adm.get(f"/brands/{bid}/channels?lang={lg}").text.split('id="bline"')[1].split('id="clink"')[0]), lg
adm.get("/?lang=th")
print("แอดมินเห็นชื่อ เอาออกได้เฉพาะแบรนด์นี้ · แปลครบ 4 ภาษา OK")

# ---------- การเชื่อมเพจหลุด: บอกลูกค้าครั้งเดียวแม้มีหลายโพสต์ค้าง ----------
db.save_brand_channel(bid, "facebook", "1", "Demo Page", "enc", None, "t")
posts = [dict(id=i, brand_id=bid, channel="facebook", approved_by="t") for i in (901, 902)]
import app.post_auto as PA
db.due_approved_posts = lambda *a: posts; PA.before_publish = lambda *a: ""; db.get_offsite_post = lambda i: posts[0]
real = SC.publish
def boom(post, brand): raise SC.AuthError("token dead")
SC.publish = boom; sent.clear()
assert SC.publish_due()["failed"] == 2
assert [len(to(U[u])) for u in "abc"] == [1, 1, 1] and "หมดอายุ" in str(to(U["a"])[0]) and "/connect/k/" in str(to(U["a"])[0])
with db.get_conn() as cn:                                                                                         # ไม่มี LINE = ไม่สร้างลิงก์ทิ้งไว้
    cn.execute(db.q("DELETE FROM brand_lines WHERE brand_id=?"), (bid,))
k0 = len(db.connect_links_of_brand(bid, 50)); assert not CL.channel_expired(db.get_brand(bid), "Facebook") and len(db.connect_links_of_brand(bid, 50)) == k0
SC.publish = real
print("การเชื่อมเพจหลุด → ลูกค้าได้การ์ดเชื่อมใหม่ครั้งเดียว OK")

# ---------- รายงานรายเดือนถึง LINE ที่ผูกกับแบรนด์ · ลีดขอไม่รับ = ไม่ส่ง ----------
lid = db.add_lead("https://jkp-demo.co.th", "jkp-demo.co.th"); db.link_brand_line(bid, U["a"], "คุณเอ", "line"); db.link_brand_line(bid, U["b"], "คุณบี", "line")
c = {"lead": db.get_lead(lid), "brand": db.get_brand(bid), "tenant": db.get_tenant(own)}
import app.success as SU
SU.lang_of = lambda c: "th"; sent.clear()
assert CU.send_report(c, 2) and len(to(U["a"])) == len(to(U["b"])) == 1
db.update_lead(lid, unsub_at=db.now()); c["lead"] = db.get_lead(lid); sent.clear(); assert not CU.send_report(c, 2) and not sent
print("รายงานรายเดือนถึงทุก LINE ที่ผูก · ขอไม่รับ = ไม่ส่ง OK")

# ---------- ตัวแทน: สร้างลิงก์ได้ เห็นจำนวน ไม่เห็นชื่อ ----------
F.set_enabled("sales_agents", True)
AG.apply("Agent Ann", "ann@bl.test", "0812345678", industries=["realestate"]); p = db.find_partner(email="ann@bl.test"); PT.activate(p, "owner"); p = db.get_partner(p["id"])
db.grant_brand_partner(bid, p["id"]); db.drop_brand_line_link(bid)
ua = client(); lt = AG.issue_login(p["id"], "t").rsplit("/", 1)[1]
ua.post(f"/agent/login/{lt}", data={"csrf_token": tok_of(ua.get(f"/agent/login/{lt}").text)})
base = f"/agent/{p['token']}/care/{bid}"; h = ua.get(base).text
assert "ผูกกับแบรนด์นี้แล้ว 2 บัญชี" in h and "คุณเอ" not in h and U["a"] not in h
assert ua.post(base + "/line-link", data={"csrf_token": tok_of(h)}).status_code == 303 and "/connect/l/" in ua.get(base).text
assert db.brand_line_link_of(bid)["created_by"] == f"agent:{p['id']}"
db.revoke_brand_partner(bid, p["id"])
assert ua.post(base + "/line-link", data={"csrf_token": tok_of(ua.get(f"/agent/{p['token']}/settings").text)}).status_code == 404
db.delete_brand(bid); assert not db.brand_lines(bid) and not db.brand_line_link_of(bid)
print("ตัวแทน: สร้างลิงก์ได้ เห็นแค่จำนวน · ถอนสิทธิ์แล้วทำไม่ได้ · ลบแบรนด์ = ลบการผูกด้วย OK")
print("brand_line_smoke OK")
