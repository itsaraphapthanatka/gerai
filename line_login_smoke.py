"""ทดสอบ LINE Login (แผน LINE OA รอบ 2): state/nonce/PKCE · ตัวแทนเข้า/ผูก/เปลี่ยน LINE · ลิงก์ผูกใช้ครั้งเดียว · ทีมงานต้องเปิดเอง + ยืนยันรหัสผ่านก่อนเรื่องเงิน
· ปิดการเข้าด้วยอีเมล · ปลดล็อกรายงาน · ไม่ยิงเครือข่าย (แทน line_login._http และ line_oa._post) · DB ชั่วคราว"""
import os, json, tempfile, time, base64, hashlib
from urllib.parse import urlsplit, parse_qs
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["GEO_DEEP_AUDIT"] = "0"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import re
from fastapi.testclient import TestClient
import app.db as db, app.flags as F, app.agents as A, app.line_login as LL, app.line_login_web as LW, app.line_oa as LO, app.leads as L, app.pipeline as P, app.mailer as MM
from app.main import app, hash_pw

db.init_db()
alerts, sent, mails = [], [], []
P.alert_admins = lambda *a, **k: alerts.append(a[0])
P.RUN_INLINE = True
P.deep_audit = getattr(P, "deep_audit", None)
LO.config = lambda: {"token": "tok", "secret": "sec"}
PUSH_OK = [True]
LO._post = lambda path, payload: sent.append((path, payload)) or PUSH_OK[0]
MM.config = lambda *a, **k: {"host": "x"}
MM.is_deliverable = lambda e: True
MM.send = lambda to, subj, html, text=None, **k: mails.append((to, text or html))
U = {n: "U" + (n * 32)[:32] for n in "abcdef0123"}


def client():
    return TestClient(app, follow_redirects=False)


def csrf(c, url):
    r = c.get(url)
    m = re.search(r'name="csrf_token" value="([^"]+)"', r.text)
    assert m, (url, r.status_code, r.headers.get("location"))
    return m.group(1)


FAKE = {}                                                 # สิ่งที่ LINE จะตอบในรอบนี้
CALLS = []


def fake_http(method, url, **kw):
    CALLS.append((url, kw))
    if url == LL.TOKEN:
        return (200, {"id_token": "idt", "access_token": "at"}) if kw["data"]["code"] == "good" else (400, {"error": "invalid_grant"})
    if url == LL.VERIFY:
        return 200, {"aud": FAKE.get("aud", kw["data"]["client_id"]), "nonce": FAKE.get("nonce", kw["data"]["nonce"]), "sub": FAKE["uid"], "name": FAKE.get("name", "ทดสอบ"), "picture": "https://p/x"}
    if url == LL.FRIEND:
        f = FAKE.get("friend", True)
        return (200, {"friendFlag": f}) if f is not None else (400, {})
    return FAKE.get("profile", 200), {}


LL._http = fake_http


def to_line(r):
    assert r.status_code == 303 and r.headers["location"].startswith(LL.AUTHORIZE), (r.status_code, r.headers.get("location"), r.text[:300])
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def back(c, r, uid, code="good", **fake):
    q = to_line(r)
    FAKE.clear(); FAKE.update(uid=uid, **fake)
    return c.get("/auth/line/callback", params={"code": code, "state": q["state"]})


# ---------- ปิดอยู่ = เหมือนเดิม ----------
F.set_enabled("sales_agents", True)
c = client()
assert "เข้าด้วย LINE" not in c.get("/login").text and 'name="password"' in c.get("/agent/login").text
tk = csrf(c, "/agent/login")
assert c.post("/auth/line/start", data={"csrf_token": tk, "kind": "agent"}).status_code == 404
assert LL.save_config("abc", "") and LL.save_config("", "xyz") and LL.save_config("2001234567", "a" * 32) == ""
assert not LL.on() and db.get_setting("line_login_channel_secret") != "a" * 32
F.set_enabled("line_login", True)
assert LL.on()
print("ปิดอยู่ = หน้าเดิม · ค่าผิดรูปไม่ถูกบันทึก · secret เข้ารหัส OK")


def mk_agent(name, status="active", uid=None):
    pid = db.add_partner(name=name, email=f"{name}@agents.test", kind="agent", status=status, code=f"C{name}", token=f"tok-{name}-" + "x" * 20)
    if uid:
        db.update_partner(pid, line_uid=uid)
    return db.get_partner(pid)



ann, bob = mk_agent("ann", uid=U["a"]), mk_agent("bob")
db.set_setting("agent_welcome", "0")

# ---------- ไป LINE: state + nonce + PKCE ----------
c = client()
h = c.get("/agent/login").text
assert "เข้าสู่ระบบด้วย LINE" in h and 'name="password"' not in h and "เข้าด้วยอีเมลแทน" in h
assert 'name="password"' in c.get("/agent/login?email=1").text and 'name="password"' in c.get("/agent/login?other=1").text
tk = csrf(c, "/agent/login")
assert c.post("/auth/line/start", data={"kind": "agent"}).status_code == 403                       # ไม่มี CSRF
r = c.post("/auth/line/start", data={"csrf_token": tk, "kind": "agent"})
q = to_line(r)
assert q["scope"] == "profile openid" and q["bot_prompt"] == "aggressive" and q["code_challenge_method"] == "S256" and q["nonce"] and "disable_auto_login" not in q
assert q["redirect_uri"].endswith("/auth/line/callback") and "a" * 32 not in r.headers["location"]
r = back(c, r, U["a"])
assert r.status_code == 303 and r.headers["location"] == f"/agent/{ann['token']}"
tok_call = next(kw["data"] for u, kw in CALLS if u == LL.TOKEN)
assert base64.urlsafe_b64encode(hashlib.sha256(tok_call["code_verifier"].encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
assert c.get(f"/agent/{ann['token']}").status_code == 200
print("ตัวแทนที่ผูกไว้แล้ว: แตะเดียวเข้าแดชบอร์ด OK")

# ---------- state ผิด / ใช้ซ้ำ / nonce / aud / ยกเลิก / code เสีย ----------
c = client(); tk = csrf(c, "/agent/login")
start = lambda cl=None, **d: (cl or c).post("/auth/line/start", data={"csrf_token": tk, "kind": "agent", **d})
r = start(); q = to_line(r); FAKE.clear(); FAKE.update(uid=U["a"])
n = len(CALLS)
bad = c.get("/auth/line/callback", params={"code": "good", "state": q["state"] + "x"})
assert bad.status_code == 400 and "ลองอีกครั้ง" in bad.text and len(CALLS) == n and 'name="safe" value="1"' in bad.text
assert c.get("/auth/line/callback", params={"code": "good", "state": q["state"]}).status_code == 400    # state ถูกใช้ไปแล้ว
assert client().get("/auth/line/callback", params={"code": "good", "state": q["state"]}).status_code == 400   # คนละเบราว์เซอร์
for kw in ({"nonce": "other"}, {"aud": "999"}):
    assert back(c, start(), U["a"], **kw).status_code == 400
assert back(c, start(), "not-a-uid").status_code == 400
assert back(c, start(), U["a"], code="bad").status_code == 400
q = to_line(start())
r = c.get("/auth/line/callback", params={"error": "access_denied", "state": q["state"]})
assert r.status_code == 400 and "กดยกเลิก" in r.text
assert "disable_auto_login" in to_line(start(safe="1"))
real = time.time
r = start(); time.time = lambda: real() + LL.TTL + 5
try:
    assert back(c, r, U["a"]).status_code == 400
finally:
    time.time = real
assert c.get(f"/agent/{ann['token']}").status_code == 303
print("state/nonce/aud/หมดเวลา/ยกเลิก = ไม่เข้า และมีปุ่มลองใหม่ OK")

# ---------- next: กลับหน้าที่กดจากการ์ด แต่ไปนอกเว็บ/บัญชีอื่นไม่ได้ ----------
c = client(); tk = csrf(c, "/agent/login")                       # คุกกี้เดิมลงนามด้วยเวลาอนาคตตอนเลื่อนนาฬิกา ใช้ต่อไม่ได้
r = c.get(f"/agent/{ann['token']}/deals")
assert r.status_code == 303 and r.headers["location"].startswith("/agent/login?next=")
assert back(c, start(next=f"/agent/{ann['token']}/deals"), U["a"]).headers["location"] == f"/agent/{ann['token']}/deals"
for evil in ("https://evil.test", "//evil.test", f"/agent/{ann['token']}/../../admin", f"/agent/{bob['token']}", "/admin", f"/agent/{ann['token']}//evil", f"/agent/{ann['token']}\\evil", f"/agent/{ann['token']}x"):
    assert back(c, start(next=evil), U["a"]).headers["location"] == f"/agent/{ann['token']}", evil
print("next ปลอดภัย OK")

# ---------- ไม่รู้จัก → อีเมลลิงก์ผูก (คนเปิดลิงก์ต้องเข้า LINE ของตัวเอง) ----------
c = client(); tk = csrf(c, "/agent/login")
r = back(c, start(), U["b"], name="<b>Bob</b>")
assert r.status_code == 404 and "ยังไม่รู้จัก" in r.text and "<b>Bob</b>" not in r.text
tk2 = re.search(r'name="csrf_token" value="([^"]+)"', r.text).group(1)
x = c.post("/auth/line/request", data={"csrf_token": tk2, "email": "nobody@agents.test"})
y = c.post("/auth/line/request", data={"csrf_token": tk2, "email": "bob@agents.test"})
strip = lambda t: re.sub(r'value="[^"]+"|content="[^"]+"', "", t)
assert x.status_code == y.status_code == 200 and strip(x.text) == strip(y.text) and len(mails) == 1 and mails[0][0] == "bob@agents.test"
assert db.get_partner(bob["id"])["line_uid"] is None                                               # พิมพ์อีเมลเฉยๆ ไม่ผูกให้
inv = re.search(r"/auth/line/invite/([\w-]+)", mails[0][1]).group(1)
v = client()                                                                                       # เจ้าของอีเมลเปิดในเครื่องตัวเอง
h = v.get(f"/auth/line/invite/{inv}"); assert h.status_code == 200 and "bob" in h.text
assert db.get_line_invite(LL._hash(inv))                                                           # เปิดดูเฉยๆ ลิงก์ยังไม่ถูกใช้ (ระบบสแกนอีเมล)
vt = csrf(v, f"/auth/line/invite/{inv}")
sent.clear()
r = back(v, v.post(f"/auth/line/invite/{inv}", data={"csrf_token": vt}), U["c"], name="Bob จริง")
assert r.headers["location"] == f"/agent/{bob['token']}" and db.get_partner(bob["id"])["line_uid"] == U["c"]
assert sent and sent[0][1]["to"] == U["c"] and "ผูก LINE สำเร็จ" in sent[0][1]["messages"][0]["altText"]
assert v.get(f"/auth/line/invite/{inv}").status_code == 404                                        # ใช้ครั้งเดียว
print("ผูกผ่านอีเมล: ไม่บอกว่ามีอีเมลไหม · ลิงก์ใช้ครั้งเดียว · ผูก LINE ของคนเปิดลิงก์ OK")

# ---------- LINE ซ้ำ / พัก / ปิด / เปลี่ยน LINE ----------
alerts.clear()
u = LL.new_invite(bob["id"], "admin").rsplit("/", 1)[1].split("?")[0]
vt = csrf(v, f"/auth/line/invite/{u}")
r = back(v, v.post(f"/auth/line/invite/{u}", data={"csrf_token": vt}), U["a"])
assert r.status_code == 409 and alerts and db.get_partner(bob["id"])["line_uid"] == U["c"]
assert LL.invite_partner(u)                                                                        # ไม่สำเร็จ = ลิงก์ยังใช้ได้
u2 = LL.new_invite(bob["id"], "admin").rsplit("/", 1)[1].split("?")[0]
assert LL.invite_partner(u2) and not LL.invite_partner(u)                                          # ออกใหม่ = ลิงก์เก่าใช้ไม่ได้
# เข้าเลยจากลิงก์ ไม่ผ่าน LINE: ไม่แตะ LINE ที่ผูกไว้ · ต้องมี CSRF · ใช้ครั้งเดียว · ปิดอีเมลแล้ว = ไม่มีทางนี้
v2 = client(); h = v2.get(f"/auth/line/invite/{u2}").text; vt = csrf(v2, f"/auth/line/invite/{u2}")
assert "เข้าสู่ระบบเลย" in h and "ไม่ใช่รหัสของเจอ.AI" in h
client().post(f"/auth/line/invite/{u2}/enter", data={"csrf_token": "x"}); assert LL.invite_partner(u2)
db.set_setting("agent_email_login_off", "1")
assert "เข้าสู่ระบบเลย" not in v2.get(f"/auth/line/invite/{u2}").text
v2.post(f"/auth/line/invite/{u2}/enter", data={"csrf_token": vt})
assert LL.invite_partner(u2) and v2.get("/agent/me").headers["location"] == "/agent/login"
db.set_setting("agent_email_login_off", "0")
r = v2.post(f"/auth/line/invite/{u2}/enter", data={"csrf_token": vt})
assert r.status_code == 303 and r.headers["location"] == f"/agent/{bob['token']}" and v2.get("/agent/me").headers["location"] == f"/agent/{bob['token']}"
assert db.get_partner(bob["id"])["line_uid"] == U["c"] and v2.post(f"/auth/line/invite/{u2}/enter", data={"csrf_token": vt}).status_code == 404
print("เข้าเลยจากลิงก์ผูก LINE: ครั้งเดียว · CSRF · เคารพโหมด LINE เท่านั้น OK")
dup = mk_agent("dup", uid=U["d"]); mk_agent("dup2", uid=U["d"])
alerts.clear(); c = client(); tk = csrf(c, "/agent/login")
assert back(c, start(), U["d"]).status_code == 409 and alerts and c.get("/agent/me").headers["location"].startswith("/agent/login")
db.update_partner(dup["id"], status="applied"); db.update_partner(dup["id"] + 1, status="applied")
assert back(c, start(), U["d"]).status_code == 403
db.update_partner(ann["id"], status="paused")
assert back(c, start(), U["a"]).headers["location"] == f"/agent/{ann['token']}"                    # พักไว้ = ยังเข้าดูได้ เหมือนรหัสผ่าน
db.update_partner(ann["id"], status="active")
st = csrf(c, f"/agent/{ann['token']}/settings"); assert "เปลี่ยน LINE" in c.get(f"/agent/{ann['token']}/settings").text
r = back(c, c.post(f"/agent/{ann['token']}/line-connect", data={"csrf_token": st}), U["e"])
assert r.status_code == 303 and db.get_partner(ann["id"])["line_uid"] == U["e"]
assert client().post(f"/agent/{ann['token']}/line-connect", data={"csrf_token": "x"}).status_code in (303, 403)
assert "อีกคน" in A.link_line(U["e"], A.line_code(db.get_partner(bob["id"])))                       # รหัส AG ก็ผูกซ้ำไม่ได้
print("LINE ซ้ำ = ปฏิเสธ + แจ้งแอดมิน · พัก/ปิด · เปลี่ยน LINE OK")

# เข้าด้วยอีเมลอยู่แล้ว ยังไม่ผูก → กด LINE ที่หน้าเข้าสู่ระบบ = ผูกให้เลย
cat = mk_agent("cat")
A.set_password(cat, "Pw-cat-12345", "Pw-cat-12345")
c = client(); tk = csrf(c, "/agent/login?email=1")
assert c.post("/agent/login/password", data={"csrf_token": tk, "email": "cat@agents.test", "password": "Pw-cat-12345"}).headers["location"] == f"/agent/{cat['token']}"
assert "line-band" in c.get(f"/agent/{cat['token']}").text
back(c, start(), U["f"])
assert db.get_partner(cat["id"])["line_uid"] == U["f"] and "line-band" not in c.get(f"/agent/{cat['token']}").text

# ---------- ทีมงาน ----------
own = db.create_tenant("own@t.test", hash_pw("Owner-pass-1"), "Own", is_admin=True)
mgr = db.create_tenant("mgr@t.test", hash_pw("Mgr-pass-123"), "Mgr", is_admin=True); db.set_staff(mgr, "sales")
LO.set_owner(U["0"]); LO.link_staff(mgr, U["1"])
pub = client(); assert "เข้าด้วย LINE" in pub.get("/login").text
def main_login(cl, uid):
    t = csrf(cl, "/login")
    return back(cl, cl.post("/auth/line/start", data={"csrf_token": t, "kind": "main", "next": "/admin/today"}), uid)
for uid in (U["0"], U["1"]):                                                                       # รับแจ้งเตือนอย่างเดียว ≠ เข้าหลังบ้านได้
    cl = client(); assert main_login(cl, uid).headers["location"] == "/auth/line/staff" and cl.get("/admin/today").headers["location"] == "/login"
# ผูกในขั้นเดียว: LINE ที่ยืนยันแล้ว + รหัสผ่านทีมงาน → ไปหน้าที่กดเลย
assert client().get("/auth/line/staff").headers["location"] == "/login"                                 # ไม่ได้มาจาก LINE = ไม่มีฟอร์ม
cl = client(); main_login(cl, U["0"]); h = cl.get("/auth/line/staff"); bt = csrf(cl, "/auth/line/staff"); assert "ผูก LINE กับบัญชีทีมงาน" in h.text and "own@t.test" not in h.text
bind = lambda em, pw, t=bt: cl.post("/auth/line/staff", data={"csrf_token": t, "email": em, "password": pw})
db.create_tenant("cust9@t.test", hash_pw("Cust-pass-9"), "C9")
assert bind("own@t.test", "wrong").status_code == 400 and bind("cust9@t.test", "Cust-pass-9").status_code == 400 and bind("own@t.test", "Owner-pass-1", "x").status_code == 403 and not db.line_staff_identities()
r = bind("own@t.test", "Owner-pass-1"); assert r.headers["location"] == "/admin/today" and cl.get("/admin/staff").status_code == 200 and db.line_staff_identities()[own]["line_user_id"] == U["0"]
assert bind("own@t.test", "Owner-pass-1").headers["location"] == "/login"                                # ใช้ครั้งเดียว
cl = client(); assert main_login(cl, U["0"]).headers["location"] == "/admin/today"                         # ครั้งหน้าแตะเดียว
db.set_line_staff(None, own)
cl = client(); main_login(cl, U["1"]); bt = csrf(cl, "/auth/line/staff"); time.time = lambda: real() + LW.BIND_MIN * 60 + 60
try:
    assert cl.post("/auth/line/staff", data={"csrf_token": bt, "email": "mgr@t.test", "password": "Mgr-pass-123"}).headers["location"] == "/login" and not db.line_staff_identities()
finally:
    time.time = real
def pw_login(email, pw):
    cl = client(); assert cl.post("/login", data={"email": email, "password": pw}).status_code == 303; return cl
o = pw_login("own@t.test", "Owner-pass-1")
ot = csrf(o, "/admin/my-line")
assert o.post("/admin/my-line", data={"csrf_token": ot, "password": "wrong"}).status_code == 400
r = back(o, o.post("/admin/my-line", data={"csrf_token": ot, "password": "Owner-pass-1"}), U["0"])
assert r.headers["location"] == "/admin/my-line?done=1" and db.line_staff_identities()[own]["line_user_id"] == U["0"]
m = pw_login("mgr@t.test", "Mgr-pass-123"); mt = csrf(m, "/admin/my-line")
assert back(m, m.post("/admin/my-line", data={"csrf_token": mt, "password": "Mgr-pass-123"}), U["0"]).status_code == 409   # LINE ของเจ้าของ ผูกซ้ำไม่ได้
s = client(); r = main_login(s, U["0"])
assert r.status_code == 303 and r.headers["location"] == "/admin/today" and s.get("/admin/staff").status_code == 200
print("ทีมงาน: รับแจ้งเตือนอย่างเดียวเข้าไม่ได้ · เปิดเองด้วยรหัสผ่าน · LINE ซ้ำไม่ได้ OK")

# ยืนยันรหัสผ่านก่อนเรื่องเงิน/สิทธิ์
sc = csrf(s, "/admin/my-line")
r = s.post("/admin/settings/line", data={"csrf_token": sc}, headers={"referer": "http://testserver/admin/settings"})
assert r.status_code == 303 and r.headers["location"] == "/admin/confirm-password?next=/admin/settings", r.headers.get("location")
assert s.post(f"/admin/staff/{mgr}/perms", data={"csrf_token": sc, "role": "owner"}).headers["location"].startswith("/admin/confirm-password") and db.get_tenant(mgr)["staff_role"] == "sales"
assert s.post(f"/admin/staff/{mgr}/perms", data={"role": "owner"}, headers={"x-requested-with": "fetch"}).json()["error"] == "confirm_password"
assert "confirm-password" not in s.post("/admin/line/cards/event/send", data={"csrf_token": sc}).headers.get("location", "")   # เรื่องทั่วไปไม่ถาม
# ถามรหัสในหน้าเดิมก่อนส่งฟอร์ม → สิ่งที่กรอกไว้ไม่หาย
js = {"x-requested-with": "fetch"}
assert 'id="step-up"' in s.get("/admin/settings").text and 'id="step-up"' not in o.get("/admin/settings").text
need = lambda p: s.get("/admin/confirm-password", params={"check": p}).json()["need"]
assert need("/admin/settings/art") and need(f"/admin/staff/{mgr}/perms") and not need("/admin/line/cards/event/send")
r = s.post("/admin/confirm-password", data={"csrf_token": sc, "password": "no"}, headers=js)
assert r.status_code == 400 and r.json()["error"] and need("/admin/settings/art")
assert s.post("/admin/confirm-password", data={"csrf_token": sc, "password": "no"}).status_code == 400
assert s.post("/admin/confirm-password", data={"csrf_token": sc, "password": "Owner-pass-1", "next": "//evil.test"}).headers["location"] == "/admin"
assert "confirm-password" not in s.post(f"/admin/staff/{mgr}/perms", data={"csrf_token": sc, "role": "sales"}).headers["location"]
time.time = lambda: real() + LW.CONFIRM_MIN * 60 + 60
try:
    assert s.post(f"/admin/staff/{mgr}/perms", data={"csrf_token": sc, "role": "owner"}).headers["location"].startswith("/admin/confirm-password")
    assert need("/admin/settings/art") and s.post("/admin/confirm-password", data={"csrf_token": sc, "password": "Owner-pass-1"}, headers=js).json()["ok"] and not need("/admin/settings/art")
    s.post("/admin/settings/art", data={"csrf_token": sc, "ai_key_openai_image": "sk-test-image", "art_budget_usd": "3"})
    assert db.get_setting("ai_key_openai_image") == "sk-test-image"
finally:
    time.time = real
assert "confirm-password" not in o.post(f"/admin/staff/{mgr}/perms", data={"csrf_token": ot, "role": "sales"}).headers["location"]   # เข้าด้วยรหัสผ่าน = ไม่ถามซ้ำ
r = back(m, m.post("/admin/my-line", data={"csrf_token": mt, "password": "Mgr-pass-123"}), U["1"])
db.set_disabled(mgr, True)
cl = client(); assert main_login(cl, U["1"]).headers["location"] == "/auth/line/staff"
assert cl.post("/auth/line/staff", data={"csrf_token": csrf(cl, "/auth/line/staff"), "email": "mgr@t.test", "password": "Mgr-pass-123"}).status_code == 400   # ปิดบัญชีแล้ว = LINE เข้าไม่ได้
print("เข้าด้วย LINE: เรื่องเงิน/สิทธิ์/ตั้งค่า ถามรหัสผ่านก่อน และหมดอายุเอง OK")

# ---------- หน้าตั้งค่า + ทดสอบ ----------
h = o.get("/admin/settings").text
assert "/auth/line/callback" in h and "a" * 32 not in h and "LINE Login" in h
for kw, word in (({}, "ใช้ได้ครบ"), ({"profile": 404}, "คนละ provider"), ({"friend": None}, "Linked LINE"), ({"friend": False}, "เพิ่มเพื่อน")):
    assert back(o, o.post("/admin/settings/line-login/test", data={"csrf_token": ot}), U["0"], **kw).headers["location"] == "/admin/settings#line-login"
    assert word in o.get("/admin/settings").text, word
    assert word not in o.get("/admin/settings").text or word in ("Linked LINE", "เพิ่มเพื่อน")
db.note_line_friendship(U["0"], True)
assert not F.enabled("line_report_gate")

# ---------- ชวนทุกคน + ปิดการเข้าด้วยอีเมล ----------
dan = mk_agent("dan"); mails.clear(); sent.clear()
h = o.get("/admin/sales-agents").text
assert "ผูกแล้ว <b>3/4</b>" in h and "ปิดการเข้าด้วยอีเมล</button>" not in h and "ส่งลิงก์ผูก LINE" in h
act = lambda a, cl=None, **d: (cl or o).post(f"/admin/sales-agents/{a}", data={"csrf_token": ot, **d})
act("email-off"); assert not LL.agent_email_off()
act("line-invite-all")
assert [m_[0] for m_ in mails] == ["dan@agents.test"] and len(sent) == 3
act("line-invite-all"); assert len(mails) == 1 and len(sent) == 3                                   # กดซ้ำใน 24 ชม. = ไม่ส่งซ้ำ
r = act("line-invite", pid=dan["id"]); assert r.status_code == 200 and "/auth/line/invite/" in r.text and len(mails) == 2
assert "เข้าด้วย LINE</span>" in o.get("/admin/staff").text
old_link = A.issue_login(cat["id"], "t").rsplit("/", 1)[1]
db.update_partner(dan["id"], line_uid=U["2"]); act("email-off"); assert LL.agent_email_off()
h = o.get("/admin/sales-agents").text; assert "ตั้งรหัสชั่วคราว" not in h and "เปิดให้เข้าด้วยอีเมลอีกครั้ง" in h
c = client()
for path in ("/agent/login", "/agent/login?email=1", "/agent/login?other=1", "/agent/login?link=1"):
    h = c.get(path).text; assert "เข้าสู่ระบบด้วย LINE" in h and 'name="password"' not in h and 'name="email"' not in h, path
tk = csrf(c, "/agent/login")
assert c.post("/agent/login/password", data={"csrf_token": tk, "email": "cat@agents.test", "password": "Pw-cat-12345"}).status_code == 200
c.post("/login", data={"email": "cat@agents.test", "password": "Pw-cat-12345"})
c.post(f"/agent/login/{old_link}", data={"csrf_token": tk})
assert c.get(f"/agent/{cat['token']}").status_code == 303                                          # ทุกทางเดิมปิดจริง
assert "/auth/line/invite/" in A.issue_login(cat["id"], "t") and A.issue_temp_password(cat["id"], "t") is None
assert "เลิกผูกไม่ได้" in A.unlink_line(db.get_partner(cat["id"]))
F.set_enabled("line_login", False)
assert not LL.agent_email_off() and c.post("/agent/login/password", data={"csrf_token": tk, "email": "cat@agents.test", "password": "Pw-cat-12345"}).status_code == 303
F.set_enabled("line_login", True); act("email-on"); assert not LL.agent_email_off()
print("ชวนทุกคนครั้งเดียวต่อวัน · ปิดอีเมลได้เมื่อครบทุกคน · LINE Login ล่ม = อีเมลกลับมาเอง OK")

# ---------- รายงาน: ล็อก / ปลดล็อก ----------
for f in ("report_v2", "plan_request_v2"):
    F.set_enabled(f, True)
REPORT = {"ok": False, "checks": [{"key": "home", "label": "หน้าแรก", "status": "ok"}, {"key": "ai_bots", "label": "เปิดทางบอท AI", "status": "fail", "detail": "GPTBot ถูกกัน"}]}
def mk_lead(dom, **kw):
    lid = db.add_lead(f"https://{dom}", dom, source=kw.pop("source", "audit"), ip="1.2.3.4"); tok = L.new_token()
    db.update_lead(lid, token=tok, audit_json=json.dumps(REPORT, ensure_ascii=False), audit_at=db.now(), **kw); return lid, tok
old_id, old_tok = mk_lead("old.example")
with db.get_conn() as cc:
    cc.execute("UPDATE leads SET created_at='2020-01-01T00:00:00' WHERE id=%d" % old_id)
lid, tok = mk_lead("one.example")
g = client(); assert 'id="unlock"' not in g.get(f"/audit/{tok}").text                              # ยังไม่เปิดล็อก
o.post("/admin/settings/line-login", data={"csrf_token": ot, "login_on": "1", "gate": "1"})
assert LL.gate_on(); db.set_setting("line_gate_since", "2021-01-01T00:00:00")
h = g.get(f"/audit/{tok}").text
assert 'id="unlock"' in h and "รับรายงานทาง LINE" in h and 'id="lanes"' not in h and 'id="methodology"' not in h and 'id="actions"' in h and "ผลเทียบกับคู่แข่ง" not in h
assert 'id="unlock"' in g.get(f"/audit/{tok}?view=full").text                                      # เปิดตารางเต็มข้ามล็อกไม่ได้
assert 'id="unlock"' not in g.get(f"/audit/{old_tok}").text                                        # รายงานเก่าไม่ถูกล็อก
for kw in ({"source": "prospect"}, {"email": "x@y.test"}, {"status": "quoted"}):
    assert 'id="unlock"' not in g.get(f"/audit/{mk_lead('k%d.example' % len(kw), **kw)[1]}").text, kw
assert 'id="unlock"' not in o.get(f"/audit/{tok}").text and 'id="unlock"' in o.get(f"/audit/{tok}?lock=1").text
assert g.get(f"/audit/{tok}/unlock-state").json() == {"open": False}
gt = csrf(g, f"/audit/{tok}"); alerts.clear(); sent.clear()
r = back(g, g.post(f"/audit/{tok}/line-unlock", data={"csrf_token": gt}), U["3"], name="มะลิ")
assert r.headers["location"] == f"/audit/{tok}?line=ok"
ld = db.get_lead(lid)
assert ld["line_user_id"] == U["3"] and ld["unlocked_at"] and ld["line_report_at"] and not ld["consent"] and len(alerts) == 1
assert len(sent) == 1 and sent[0][1]["to"] == U["3"] and "คุณมะลิ" in sent[0][1]["messages"][0]["text"] and sent[0][1]["messages"][1]["type"] == "flex"
h = g.get(f"/audit/{tok}?line=ok").text
assert 'id="lanes"' in h and "ส่งรายงานเข้า LINE แล้ว" in h and 'id="unlock"' not in h and g.get(f"/audit/{tok}/unlock-state").json()["open"]
sent.clear(); back(g, g.post(f"/audit/{tok}/line-unlock", data={"csrf_token": gt}), U["3"])
assert not sent and len(alerts) == 1                                                               # กดซ้ำ = ไม่ส่งซ้ำ ไม่แจ้งซ้ำ
back(g, g.post(f"/audit/{tok}/line-unlock", data={"csrf_token": gt}), U["b"])
assert db.get_lead(lid)["line_user_id"] == U["3"] and not sent                                     # คนอื่นเปิดลิงก์เดียวกัน = ไม่ทับ ไม่ส่ง
follow = lambda uid: P.handle_line_webhook({"events": [{"type": "follow", "source": {"userId": uid}, "replyToken": "rt"}]})
lid2, tok2 = mk_lead("two.example"); sent.clear()
r = back(g, g.post(f"/audit/{tok2}/line-unlock", data={"csrf_token": gt}), U["2"], friend=False)
assert r.headers["location"].endswith("?line=add") and not sent and db.get_lead(lid2)["unlocked_at"] and not db.get_lead(lid2)["line_report_at"]
follow(U["2"])
assert len(sent) == 1 and "two.example" in json.dumps(sent[0][1], ensure_ascii=False) and sent[0][0] == "/message/reply"
waits, slept = [], P.time.sleep                                                                    # โหมดจริงรอเบราว์เซอร์กลับมาก่อน แล้วค่อยเลือกข้อความ
P.RUN_INLINE, P._spawn, spawn = False, (lambda fn: fn()), P._spawn
P.time.sleep = waits.append
sent.clear(); follow(U["a"]); assert waits == [P.FOLLOW_WAIT] and len(sent) == 1
P.time.sleep, P._spawn, P.RUN_INLINE = slept, spawn, True
sent.clear(); follow(U["e"]); assert len(sent) == 1 and "ยินดีที่ได้รู้จัก" in json.dumps(sent[0][1], ensure_ascii=False)   # คนทั่วไป = การ์ดต้อนรับเดิม
lid3, tok3 = mk_lead("three.example"); PUSH_OK[0] = False
back(g, g.post(f"/audit/{tok3}/line-unlock", data={"csrf_token": gt}), U["1"])
assert db.get_lead(lid3)["unlocked_at"] and not db.get_lead(lid3)["line_report_at"]; PUSH_OK[0] = True   # ส่งไม่ผ่าน = เปิดรายงานให้ และส่งใหม่ได้
lid4, tok4 = mk_lead("four.example")
assert g.post(f"/audit/{tok4}/contact", data={"unlock": "1", "email": "bad", "consent": "1"}).status_code == 422 and 'id="unlock"' in g.get(f"/audit/{tok4}").text
g.post(f"/audit/{tok4}/contact", data={"unlock": "1", "email": "a@b.test", "consent": "1"})
assert 'id="unlock"' not in g.get(f"/audit/{tok4}").text
print("รายงาน: ล็อกเฉพาะลีดใหม่ · ปลดด้วย LINE/อีเมล · ส่งครั้งเดียว · follow ส่งรายงานแทนการ์ดต้อนรับ OK")
print("LINE LOGIN SMOKE PASS")
