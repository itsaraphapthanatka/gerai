"""ทดสอบเมนูล่าง LINE ตามสถานะ (แผน LINE OA รอบ 8, flag line_menu, app/line_menu.py)
· รูปและปุ่มถูกข้อกำหนด LINE · ใครเห็นเมนูไหน · ตั้งเฉพาะคนที่เปลี่ยน · ล้มแล้วลองใหม่ · ลองเมนูคนเดียว · ปิดแล้วเอาออก · sandbox ไม่แตะ · ปุ่มเปิดหน้าและปุ่มตอบในแชต
DB ชั่วคราว ไม่ยิงเครือข่าย"""
import io, os, re, json, tempfile, datetime as dt
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-smoke-mn-"), "smoke.db")
os.environ.update({"LITELLM_BASE_URL": "", "AI_BASE_URL": "http://127.0.0.1:9", "GEO_DEEP_AUDIT": "0", "GEO_LINE_OA_ID": "@jortest", "PROMPTPAY_ID": "0812345678"})
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
from fastapi.testclient import TestClient
from PIL import Image
import app.db as db, app.pipeline as P, app.line_oa as LO, app.flags as F, app.agents as AG, app.partners as PT, app.line_menu as M, app.line_login as LL, app.agent_rollout as R
import app.accounting as AC, app.success as SU, app.mailer as MM, app.deal_line as D, app.team_line as T
from app.main import app, hash_pw

db.init_db(); db.set_setting("agent_welcome", "0")
P.RUN_INLINE = SU.RUN_INLINE = True
SU.HOOKS["autopilot"] = SU.HOOKS["health"] = lambda bid: None
ALERTS, SENT, API, NOTES = [], [], [], []
P.alert_admins = lambda *a, **k: ALERTS.append(a[0])
LO.config = lambda: {"token": "tok", "secret": "sec"}
LO._post = lambda path, payload: SENT.append((path.rsplit("/", 1)[1], payload)) or True
MM.config = lambda *a, **k: None
AC.pdf_bytes = lambda doc: None
AG._notify_agent = lambda p, text, **k: NOTES.append((p["id"], text, json.dumps(k["card"](), ensure_ascii=False) if k.get("card") else ""))
blob = lambda m: json.dumps(m, ensure_ascii=False)
FAIL, SEQ, REAL = set(), [0], M._http


def fake(method, url, **kw):
    path = url.split("/v2/bot")[1]
    API.append((method, path, kw.get("json"), url))
    if any(f in f"{method} {path}" for f in FAIL):
        return 500, {"message": "x"}
    if (method, path) == ("POST", "/richmenu"):
        SEQ[0] += 1
        return 200, {"richMenuId": f"rm{SEQ[0]}"}
    return 200, {}


M._http = fake
clear = lambda: [x.clear() for x in (ALERTS, SENT, API, NOTES)]
U = {n: "U" + n * 32 for n in "0123456789abcdef"}
now = dt.datetime.now().replace(microsecond=0)
menus = lambda: {k: v["id"] for k, v in M._store()["menus"].items()}
linked = lambda: {u: r["menu_key"] for u, r in M._rows().items() if r["menu_id"]}
EV = [0]


def event(uid, type_="postback", data=""):
    EV[0] += 1
    SENT.clear()
    return P.handle_line_webhook({"events": [{"type": type_, "postback": {"data": data}, "source": {"userId": uid}, "replyToken": "rt", "webhookEventId": f"m{EV[0]}"}]})[0]


tap = lambda uid, what: event(uid, data=f"mn:{what}")
csrf = lambda c, url: re.search(r'name="csrf_token" value="([^"]+)"', c.get(url).text).group(1)
client = lambda: TestClient(app, follow_redirects=False)

# ---------- รูปและโครงเมนูตามข้อกำหนด LINE ----------
signs = json.loads((M.IMG / "menu_signs.json").read_text(encoding="utf-8"))
for k in (*M.ROLES, *M.TABS):
    o, im = M.menu_object(k), M.image(k)
    assert len(im) < 1_000_000 and Image.open(io.BytesIO(im)).size == (o["size"]["width"], o["size"]["height"]) == (2500, 1686)
    assert signs[k] == M.art_sign(k), f"แก้ปุ่มเมนู {k} แล้วยังไม่ได้รัน scripts/build_line_menus.py"
    assert len(o["chatBarText"]) <= 14 and len(o["areas"]) == 6 + (k in M.TABS) and sum(a["bounds"]["width"] * a["bounds"]["height"] for a in o["areas"]) == 2500 * 1686 - (1250 * M.TAB_H if k in M.TABS else 0)
    for a in o["areas"]:
        x = a["action"]
        assert len(x["label"]) <= 20 and (x["type"] != "uri" or len(x["uri"]) <= 1000 and "openExternalBrowser=1" in x["uri"]), x
assert set(M.MENUS) == set(M.ROLES) and [i[0] for i in M.MENUS["team"]["items"] if i not in M.MENUS["agent"]["items"]] == ["ทีมของฉัน"]
print("images and menu objects: ok")

# ---------- คนหลายสถานะ ----------
F.set_enabled("sales_agents", True)
aid = db.create_tenant("o@mn.test", hash_pw("pw123456"), "เจ้าของ", is_admin=True)
adm = client(); adm.post("/login", data={"email": "o@mn.test", "password": "pw123456"})


def lead(dom, uid=None, **f):
    i = db.add_lead(f"https://{dom}", dom, source="audit"); db.update_lead(i, token="TK" + dom[:10], audit_json=json.dumps({"ok": True, "checks": []}), audit_at=db.now(), **({"line_user_id": uid} if uid else {}), **f)
    return i


def agent(nm, em, uid):
    AG.apply(nm, em, "0812345678"); p = db.find_partner(email=em); PT.activate(p, "o"); db.update_partner(p["id"], line_uid=uid, gate_waived=1)
    return db.get_partner(p["id"])


def pay(i):
    q = P.create_quote(db.get_lead(i), "pro", setup=False); q = db.get_quote(q if isinstance(q, int) else q["id"])
    db.update_quote(q["id"], status="claimed"); P.confirm_payment(db.get_quote(q["id"]), "o"); q = db.get_quote(q["id"])
    db.link_tenant_line(q["tenant_id"], db.get_lead(i)["line_user_id"], "paid")
    return q


db.set_line_friend(U["1"], True)                                                                             # คนทั่วไป
l2 = lead("lead-two.co.th", U["2"]); q3 = pay(lead("cust-three.co.th", U["3"]))
ann = agent("แอน ตัวอย่าง", "ann@mn.test", U["4"]); boss = agent("หัวหน้า ตัวอย่าง", "tl@mn.test", U["5"]); AG.set_team_lead(boss["id"], True, "o"); boss = db.get_partner(boss["id"])
LO.set_owner(U["6"]); lead("owner-too.co.th", U["6"])                                                          # เจ้าของที่เคยตรวจเว็บ = ทีมงาน
lead("agent-too.co.th", U["4"])
want = {U["1"]: "guest", U["2"]: "lead", U["3"]: "customer", U["4"]: "agent", U["5"]: "team", U["6"]: "staff"}
assert M.roles(now) == want, M.roles(now)

# ---------- ปิดอยู่ = ไม่ยุ่งกับ LINE ----------
clear(); assert M.run(now) == {} and not API
page = adm.get("/admin/line/menu").text
assert page.count('class="lm"') == 6 and "ปิดอยู่" in page and "ลองใน LINE ของฉัน" in page and 'href="/admin/line/menu"' in page and U["6"] not in page
assert client().get("/admin/line/menu").status_code in (302, 303) and adm.post("/admin/line/menu/switch", data={"on": "1"}).status_code == 403
sid = db.create_tenant("s@mn.test", hash_pw("pw123456"), "ฝ่ายขาย", is_admin=True); db.set_staff(sid, "sales"); sal = client(); sal.post("/login", data={"email": "s@mn.test", "password": "pw123456"})
assert "เปิดใช้เมนูตามสถานะ" not in sal.get("/admin/line/menu").text and sal.post("/admin/line/menu/switch", data={"on": "1", "csrf_token": csrf(sal, "/admin/line/menu")}).status_code in (302, 303, 403) and not F.enabled("line_menu") and not API

# ---------- ลองคนเดียวก่อนเปิด ----------
tok = csrf(adm, "/admin/line/menu"); post = lambda act, **d: adm.post(f"/admin/line/menu/{act}", data={"csrf_token": tok, **d})
r = post("try", key="customer"); assert "notice=" in r.headers["location"] and [a[:2] for a in API] == [("POST", "/richmenu"), ("POST", "/richmenu/rm1/content"), ("POST", f"/user/{U['6']}/richmenu/rm1")] and API[1][3].startswith("https://api-data.line.me/")
assert "เลิกลองเมนูนี้" in adm.get("/admin/line/menu").text
clear(); M.run(dt.datetime.now() + dt.timedelta(minutes=29)); assert not API
M.run(dt.datetime.now() + dt.timedelta(minutes=31)); assert API[0][1] == "/richmenu/bulk/unlink" and API[0][2]["userIds"] == [U["6"]] and not M._rows()     # ครบเวลา = ถอดเอง แม้ยังไม่เปิดใช้
clear(); post("try", key="customer"); assert len(API) == 1; post("try"); assert API[-1][1] == "/richmenu/bulk/unlink" and not M._rows()

# ---------- เปิดใช้ ----------
clear(); FAIL.add("/content"); r = post("switch", on="1"); assert "err=" in r.headers["location"] and not M.flag_on() and any(a[0] == "DELETE" for a in API) and not linked()   # รูปไม่ผ่าน = ไม่เปิด ลบเมนูที่ค้าง
FAIL.clear(); clear(); r = post("switch", on="1"); assert "notice=" in r.headers["location"] and M.flag_on()
assert len(menus()) == 6 and ("POST", f"/user/all/richmenu/{menus()['guest']}") in [a[:2] for a in API] and linked() == {u: k for u, k in want.items() if k != "guest"}
clear(); assert M.run(now) == {} and not API                                                               # ไม่มีใครเปลี่ยน = ไม่เรียก LINE
assert "เปิดอยู่" in adm.get("/admin/line/menu").text
print("preview · switch on: ok")

# ---------- สถานะเปลี่ยน = เมนูเปลี่ยน ----------
db.update_lead(lead("new-one.co.th"), line_user_id=U["1"]); clear(); assert M.run(now) == {"lead": 1} and API[0][2] == {"richMenuId": menus()["lead"], "userIds": [U["1"]]} and len(API) == 1
AG.set_team_lead(ann["id"], True, "o"); db.update_partner(boss["id"], status="paused"); clear()
assert M.run(now) == {"team": 1, "guest": 1} and linked()[U["4"]] == "team" and U["5"] not in linked()                                   # พักตัวแทน = เมนูคนทั่วไป
db.update_partner(boss["id"], status="active"); FAIL.add("bulk"); assert M.run(now) == {"fail": 1}; FAIL.clear(); assert M.run(now) == {"team": 1}                    # ล้ม = รอบหน้าลองใหม่
with db.get_conn() as c:
    c.execute("UPDATE tenants SET plan='free', created_at='2020-01-01T00:00:00', trial_until=NULL WHERE id=?", (q3["tenant_id"],))
assert M.run(now) == {"lead": 1}                                                                           # หมดบริการ = เมนูลีด
inv = AC.issue_invoice(db.get_quote(q3["id"]), now.date() + dt.timedelta(days=5)); assert M.run(now) == {"customer": 1}                          # ยังมีบิลค้าง = เมนูลูกค้า (จ่ายได้)
clear(); event(U["2"], "unfollow"); assert U["2"] not in linked() and M.run(now) == {} and not API                                      # บล็อก = ไม่ตั้ง
event(U["2"], "follow"); assert M.run(now) == {"lead": 1}                                                          # กลับมา = ตั้งใหม่
R.run_jobs(now); assert linked()[U["2"]] == "lead"
clear(); post("try", key="guest"); assert M.run(now) == {} and M._rows()[U["6"]]["menu_key"] == "guest"; post("try"); assert linked()[U["6"]] == "staff"       # ลองระหว่างเปิดใช้ แล้วกลับเมนูจริง
print("status change · fail and retry · block · follow: ok")

# ---------- ปุ่มหรือรูปเปลี่ยนรุ่น ----------
old = menus(); real = M.MENUS["lead"]; M.MENUS["lead"] = {**real, "bar": "เมนูใหม่"}; clear()
FAIL.add("POST /richmenu"); assert M.run(now) == {"err": 1} and M._store()["err"]; n = len(API); assert M.run(now + dt.timedelta(minutes=5)) == {} and len(API) == n   # ล้ม = เว้น 30 นาที
FAIL.clear(); res = M.run(now + dt.timedelta(minutes=31)); assert res == {"lead": 3 - (U["3"] in linked() and linked()[U["3"]] == "customer")}, res
assert menus()["lead"] != old["lead"] and menus()["agent"] == old["agent"] and ("DELETE", f"/richmenu/{old['lead']}") in [a[:2] for a in API] and not M._store()["old"] and not M._store()["err"]
M.MENUS["lead"] = real; M.run(now + dt.timedelta(minutes=70))
clear(); r = post("resync"); assert "notice=" in r.headers["location"] and sum(a[:2] == ("POST", "/richmenu") for a in API) == 6 and sum(a[0] == "DELETE" for a in API) == 6 and len(linked()) == 6
print("new version · resync: ok")

# ---------- ปุ่มเปิดหน้าเว็บ ----------
go = lambda c, to: c.get(f"/auth/line/menu/{to}")
assert go(client(), "a-money").headers["location"] == "/agent/login" and go(client(), "c-report").headers["location"] == "/login" and go(client(), "x-y").status_code == 404 and go(client(), "a-xx").status_code == 404
LL.on = lambda: True
db.set_setting("line_login_channel_id", "1234567890"); LL.save_config("1234567890", "a" * 32)
WHO, REAL_FIN = {}, LL.finish


def finish(session, code, state, error):
    pend = session.pop(LL.SESSION)
    return {"kind": pend["kind"], "ctx": pend["ctx"], "name": "ตัวอย่าง", "picture": "", "friend": True, **WHO}


LL.finish = finish


def through(uid, to):
    """กดปุ่มในเมนู → LINE → กลับมา · คืน (client, หน้าที่ไปถึง)"""
    c = client(); r = go(c, to); assert r.status_code == 303 and r.headers["location"].startswith(LL.AUTHORIZE), to
    WHO["uid"] = uid
    return c, c.get("/auth/line/callback?code=x&state=y").headers["location"]


c, to = through(U["4"], "a-money"); at = f"/agent/{ann['token']}"
assert to == at + "/money" and go(c, "a-deals").headers["location"] == at + "/deals" and go(c, "a-meet").headers["location"] == at + "/deals" and go(c, "a-today").headers["location"] == at   # แบบแนะนำลูกค้าไม่มีปฏิทิน
assert go(c, "a-team").headers["location"] == at + "/team"; AG.set_team_lead(ann["id"], False, "o"); assert go(c, "a-team").headers["location"] == at                                  # เมนูค้างหลังพ้นหัวหน้าทีม
F.set_enabled("agent_closing", True); assert go(c, "a-meet").headers["location"] == at + "/meet"
for pg in M.AGENT_PAGES:
    assert c.get(go(c, f"a-{pg}").headers["location"]).status_code == 200, pg
bid = db.list_brands(q3["tenant_id"])[0]["id"]
c, to = through(U["3"], "c-content"); assert to == f"/brands/{bid}/content"
for pg in M.CUSTOMER_PAGES:
    assert go(c, f"c-{pg}").headers["location"].startswith(f"/brands/{bid}") and c.get(go(c, f"c-{pg}").headers["location"]).status_code == 200, pg
for pg in M.STAFF_PAGES:
    assert adm.get(go(adm, f"s-{pg}").headers["location"]).status_code in (200, 307), pg
assert through(U["3"], "login")[1] == "/app" and client().get("/services").status_code in (200, 404)

# LIFF ตัวเดียวทุกปุ่ม: ใส่ ID แล้วปุ่มเปิดในแอป LINE · ตัวตนมาจาก ID token ที่ LINE ตรวจแล้วเท่านั้น
uris = lambda k: [a["action"].get("uri", "") for a in M.menu_object(k)["areas"]]
assert client().get("/auth/line/menu").headers["location"] == "/login" and not any("liff" in x for x in uris("staff"))
assert LL.save_liff("abc") and "คนละ channel" in LL.save_liff("9999999999-AbCdEfGh") and not LL.liff_id()
assert LL.save_liff("https://liff.line.me/1234567890-AbCdEfGh") == "" and uris("staff")[1] == "https://liff.line.me/1234567890-AbCdEfGh?to=s-today"
assert uris("customer")[3].endswith("/auth/line/menu/c-channels?openExternalBrowser=1") and all(len(x) < 1000 for x in uris("agent"))   # เชื่อมเพจต้องเข้า Facebook/Google → เบราว์เซอร์
TOK = {}
LL._http = lambda m, u, **kw: (TOK.get(kw["data"]["id_token"]) or (400, {"error": "invalid"})) if u == LL.VERIFY and "nonce" not in kw["data"] else (500, {})
good = lambda uid, aud="1234567890": (200, {"aud": aud, "sub": uid, "name": "ตัวอย่าง"})
TOK.update(ann=good(U["4"]), cust=good(U["3"]), own=good(U["6"]), other=good(U["4"], "777"), new=good(U["8"]))


def liff(to, tok, c=None):
    c = c or client(); h = c.get("/auth/line/menu?to=" + to); assert h.status_code == 200 and "1234567890-AbCdEfGh" in h.text and "no-referrer" == h.headers["referrer-policy"]
    t = re.search(r'name="csrf_token" value="([^"]+)"', h.text).group(1)
    return c, c.post("/auth/line/liff", data={"csrf_token": t, "to": to, "id_token": tok})


assert liff("a-money", "ann")[1].headers["location"] == at + "/money" and liff("c-report", "cust")[1].headers["location"] == f"/brands/{bid}/report"
assert liff("a-money", "bad")[1].status_code == 400 and liff("a-money", "other")[1].status_code == 400 and liff("zz", "ann")[1].status_code == 404 and liff("a-money", "new")[1].status_code == 404
assert client().post("/auth/line/liff", data={"to": "a-money", "id_token": "ann"}).status_code == 403
c, r = liff("s-slips", "own"); assert r.headers["location"] == "/auth/line/staff"                                  # เจ้าของที่ยังไม่เคยผูก = ใส่รหัสผ่านครั้งเดียว
t = csrf(c, "/auth/line/staff"); assert c.post("/auth/line/staff", data={"csrf_token": t, "email": "o@mn.test", "password": "pw123456"}).headers["location"] == "/admin/payments"
assert liff("s-people", "own")[1].headers["location"] == "/admin/people" and liff("s-dash", "", c)[1].headers["location"] == "/admin"
p = adm.get("/admin/settings").text; assert "/auth/line/menu</code>" in p and 'value="1234567890-AbCdEfGh"' in p
db.set_setting("line_login_channel_id", "2222222222"); assert not LL.liff_id() and not any("liff" in x for x in uris("agent")); db.set_setting("line_login_channel_id", "1234567890"); assert LL.save_liff("") == "" and not LL.liff_id()
print("page buttons · LIFF: ok")

# ---------- ปุ่มตอบในแชต ----------
assert tap(U["1"], "report") == "menu_report" and SENT[0][0] == "reply" and len(SENT) == 1
db.set_line_friend(U["7"], True); assert tap(U["7"], "report") == "menu_report_none" and tap(U["7"], "bill") == "menu_bill_none" and tap(U["7"], "nope") == "postback_ignored"
clear(); assert tap(U["7"], "talk") == "menu_talk" and tap(U["7"], "talk") == "menu_talk" and len(ALERTS) == 1 and "ยังไม่เคยตรวจเว็บ" in ALERTS[0]                  # กดซ้ำไม่แจ้งซ้ำ
clear(); assert tap(U["2"], "talk") == "menu_talk" and db.get_lead(l2)["status"] == "call" and len(ALERTS) == 1
assert tap(U["2"], "meet") == "menu_talk"                                                                  # ยังไม่เปิดนัดใน LINE = แจ้งทีม
F.set_enabled("line_meet", True); assert tap(U["2"], "meet").startswith("meet_"); F.set_enabled("line_meet", False)
clear(); assert tap(U["2"], "stop") == "menu_stop_ask" and "mn:stopyes" in blob(SENT) and not db.get_lead(l2)["unsub_at"]
assert tap(U["2"], "stopyes") == "menu_stopped" and db.get_lead(l2)["unsub_at"] and db.get_lead(l2)["status"] == "unsubscribed" and tap(U["2"], "stop") == "menu_stop_already" and M.roles(now)[U["2"]] == "lead"
l3 = q3["lead_id"]; tap(U["3"], "stopyes"); assert db.get_lead(l3)["status"] == "won" and db.get_lead(l3)["unsub_at"]                               # เคยเป็นลูกค้า: ผลการขายไม่เปลี่ยน
with db.get_conn() as cx:
    cx.execute("UPDATE lead_events SET created_at='2020-01-01T00:00:00'")
    cx.execute("DELETE FROM line_deal_msgs")
clear(); assert tap(U["2"], "talk") == "menu_talk" and "เคยขอหยุดรับข้อความ" in ALERTS[0]
assert tap(U["3"], "bill") == "menu_bill"; b = blob(SENT); assert f"/bill/{inv['token']}" in b and "/doc/" in b and "ดูบิลและชำระ" in b and [k for k, _ in SENT] == ["reply"]
clear(); assert tap(U["3"], "care") == "menu_care" and len(ALERTS) == 1 and "แจ้งทีมเจอ.AI แล้วครับ" in blob(SENT)
with db.get_conn() as cx:
    cx.execute("UPDATE tenants SET owner_partner_id=?, owner_staff_id=NULL WHERE id=?", (ann["id"], q3["tenant_id"]))
    cx.execute("DELETE FROM line_deal_msgs")
T.switch(True); clear(); assert tap(U["3"], "care") == "menu_care" and not ALERTS and [n[0] for n in NOTES] == [ann["id"]] and "cust-three.co.th" in NOTES[0][2] and "คุณแอน ตัวอย่าง" in blob(SENT)
assert T.run(dt.datetime.now(), True).get("leads", 0) == 0                                                          # ตัวแทนไม่ได้แจ้งเรื่องเดียวกันซ้ำ
print("chat buttons: ok")

# ---------- เป็นทั้งตัวแทนและทีมงาน = แท็บสลับ ----------
MK = lambda: [a for a in API if a[:2] == ("POST", "/richmenu")]
M.run(now); clear(); assert M.run(now) == {} and not API and not set(M.TABS) & set(menus())                               # ไม่มีใครมีสองบทบาท = ไม่สร้างเมนูแท็บ
clear(); assert tap(U["4"], "as-staff") == "menu_switch_none" and M.roles(now)[U["4"]] == "agent" and not API and "เมนูเดียว" in blob(SENT)      # ตัวแทนธรรมดากดเอง (postback ปลอม) = ไม่ได้เมนูทีมงาน
both = agent("เจ้าของ ขายเอง", "own@mn.test", U["6"])
clear(); assert M.run(now) == {"staff_tab": 1} and len(MK()) == 2 and {"agent_tab", "staff_tab"} <= set(menus()) and "team_tab" not in menus() and linked()[U["6"]] == "staff_tab"   # เริ่มที่ทีมงาน และเตรียมอีกด้านไว้แล้ว
assert M.menu_object("staff_tab")["areas"][0] == {"bounds": {"x": 0, "y": 0, "width": 1250, "height": M.TAB_H}, "action": {"type": "postback", "label": "สลับเป็นตัวแทน", "data": "mn:as-agent"}}
assert M.menu_object("agent_tab")["areas"][0]["bounds"]["x"] == 1250 and [a["action"] for a in M.menu_object("agent_tab")["areas"][1:]] == [a["action"] for a in M.menu_object("agent")["areas"]]
clear(); assert tap(U["6"], "as-agent") == "menu_switched" and [a[:2] for a in API] == [("POST", f"/user/{U['6']}/richmenu/{menus()['agent_tab']}")] and not SENT and linked()[U["6"]] == "agent_tab"
clear(); assert M.run(now) == {} and not API                                                                 # รอบถัดไปไม่ดึงกลับ
event(U["6"], "unfollow"); event(U["6"], "follow"); assert M.run(now) == {"agent_tab": 1}                                    # บล็อกแล้วกลับมา = จำด้านเดิม
h = adm.get("/admin/line/menu").text; assert "ตัวแทนและทีมงาน · 1 คน" in h and "ทีมงาน · 1 คน" in h and h.count('src="/static/line/menu_') == 8
FAIL.add("/user/"); clear(); assert tap(U["6"], "as-staff") == "menu_switch_wait" and "1 นาที" in blob(SENT) and linked()[U["6"]] == "agent_tab"; FAIL.clear()
assert M.run(now) == {"staff_tab": 1}                                                                      # LINE ล่ม = รอบหน้าตั้งให้เอง
AG.set_team_lead(both["id"], True, "o"); assert M.run(now) == {} and "team_tab" in menus() and tap(U["6"], "as-agent") == "menu_switched" and linked()[U["6"]] == "team_tab"
clear(); post("try", key="customer"); assert tap(U["6"], "as-staff") == "menu_switched" and linked()[U["6"]] == "staff_tab" and not M._rows()[U["6"]]["preview_until"]
assert post("try", key="staff_tab").headers["location"].startswith("/admin/line/menu?err=")
c = client(); assert go(adm, "s-today").headers["location"] == "/admin/today" and through(U["6"], "a-money")[1] == f"/agent/{both['token']}/money"      # ปุ่มแต่ละด้านเปิดหน้าของบทบาทนั้น
db.update_partner(both["id"], status="paused"); assert M.run(now) == {"staff": 1} and tap(U["6"], "as-agent") == "menu_switch_none"                     # เลิกเป็นตัวแทน = แท็บหาย
print("role tabs: ok")

# ---------- sandbox / ปิด ----------
clear(); LO.send_only = lambda: True
assert M.run(now) == {} and M.switch(True) and not M.try_mine(U["6"], "lead")[0] and not API and "เครื่องทดสอบ" in adm.get("/admin/line/menu").text
LO.send_only = lambda: False
clear(); FAIL.add("bulk/unlink"); assert "กดปิดอีกครั้ง" in M.switch(False) and linked(); FAIL.clear()
clear(); r = post("switch", on="0"); assert "notice=" in r.headers["location"] and not M.flag_on() and not linked() and ("DELETE", "/user/all/richmenu") in [a[:2] for a in API]
clear(); assert M.run(now) == {} and not API and tap(U["1"], "report") == "menu_report"                               # เมนูค้างในเครื่องยังตอบได้
clear(); assert M.switch(True) == "" and not any(a[:2] == ("POST", "/richmenu") for a in API) and len(linked()) >= 5                    # เปิดใหม่ใช้เมนูเดิม
import httpx; M._http = REAL
httpx.request = lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("x")); assert M._http("GET", M.API + "/richmenu/list")[0] == 0
print("line_menu_smoke OK")
