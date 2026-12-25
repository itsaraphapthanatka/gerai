"""ทดสอบเชื่อมเพจแล้วโพสต์อัตโนมัติ (app/social_connect.py) — Meta/Google เป็นตัวปลอม ไม่ยิงเน็ต
ไม่ตั้งแอป = เชื่อมไม่ได้ · OAuth ตรวจ state (ใช้ครั้งเดียว) · เลือกเพจ/IG/โปรไฟล์ · โทเคนเข้ารหัส · หน้าจอไม่แสดงโทเคน
โพสต์เฉพาะที่อนุมัติและถึงเวลา · Facebook / Instagram (มีการ์ดรูป) / Google Business Profile · โทเคนหมดอายุ → แจ้งเชื่อมใหม่
ยกเลิกการเชื่อม = ลบโทเคน + โพสต์ที่อนุมัติกลับไปรอ · ตัวแทนอนุมัติได้เฉพาะช่องทางที่เจ้าของเชื่อมไว้ · แบรนด์คนอื่นแตะไม่ได้"""
import os, re, tempfile, datetime as dt
from urllib.parse import urlparse, parse_qs
if not os.getenv("DATABASE_URL"):
    os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-social-"), "smoke.db")
os.environ["LITELLM_BASE_URL"] = ""
os.environ["AI_BASE_URL"] = "http://127.0.0.1:9"
os.environ["PUBLIC_BASE_URL"] = "https://jerai.net"
for k in list(os.environ):
    if k.startswith("GEO_FLAG_"):
        os.environ.pop(k)
import bcrypt
from fastapi.testclient import TestClient
import app.db as db
import app.flags as F
import app.agents as AG
import app.partners as PT
import app.pipeline as P
import app.post_studio as PS
import app.social_connect as SC
import app.brand_kit as BK
import app.wp_client as W
import app.main as M

db.init_db()
db.set_setting("agent_welcome", "0")
P.alert_admins = lambda *a, **kw: None
P._send_text = lambda *a, **k: "อีเมล"
F.set_enabled("sales_agents", True)
SC.PUBLISH_WAIT = 0
PS.RENDER = lambda html: b"\x89PNG fake"
BK.FETCH_TEXT = lambda u: ""            # ไม่ดึงเว็บลูกค้าจริง (ชุดแบรนด์ทดสอบเต็มใน brand_kit_smoke.py)
BK.FETCH_BYTES = lambda u: None

# ---------- Meta / Google ปลอม ----------
CALLS = []
STATE = {"fb_fail": None}


def fake(method, url, **kw):
    CALLS.append((method, url, kw))
    p = kw.get("params") or {}
    d = kw.get("data") or {}
    if url.endswith("/oauth/access_token"):
        if p.get("code") == "bad":
            return 400, {"error": {"message": "Invalid verification code", "code": 100}}
        return 200, {"access_token": "LONG-USER" if p.get("grant_type") == "fb_exchange_token" else "SHORT-USER"}
    if url.endswith("/me/accounts"):
        assert p["access_token"] == "LONG-USER"
        return 200, {"data": [{"id": "111", "name": "Acme Page", "access_token": "PAGE-TOKEN-SECRET",
                               "instagram_business_account": {"id": "999", "username": "acme.ig"}},
                              {"id": "222", "name": "Other Page", "access_token": "PAGE2"}]}
    if url.endswith("/111/photos"):
        if STATE["fb_fail"]:
            return 400, {"error": STATE["fb_fail"]}
        assert d["access_token"] == "PAGE-TOKEN-SECRET" and d["url"].startswith("https://jerai.net/static/gen/posts/offsite-")
        return 200, {"id": "PH1", "post_id": "111_555"}
    if url.endswith("/111/feed"):
        if STATE["fb_fail"]:
            return 400, {"error": STATE["fb_fail"]}
        assert d["access_token"] == "PAGE-TOKEN-SECRET"
        return 200, {"id": "111_555"}
    if url.endswith("/111_555"):
        return 200, {"permalink_url": "https://www.facebook.com/acme/posts/555"}
    if url.endswith("/999/media"):
        assert d["image_url"].startswith("https://jerai.net/static/gen/posts/offsite-") and d["caption"]
        return 200, {"id": "C1"}
    if url.endswith("/C1"):
        return 200, {"status_code": "FINISHED"}
    if url.endswith("/999/media_publish"):
        assert d["creation_id"] == "C1"
        return 200, {"id": "M1"}
    if url.endswith("/M1"):
        return 200, {"permalink": "https://www.instagram.com/p/abc/"}
    if url == SC.G_TOKEN:
        if d.get("grant_type") == "authorization_code":
            return 200, {"access_token": "G-ACCESS", "refresh_token": "G-REFRESH-SECRET", "expires_in": 3599}
        assert d["refresh_token"] == "G-REFRESH-SECRET"
        return 200, {"access_token": "G-ACCESS-2"}
    if url == SC.G_ACCOUNTS:
        return 200, {"accounts": [{"name": "accounts/77"}]}
    if url.endswith("/accounts/77/locations"):
        return 200, {"locations": [{"name": "locations/88", "title": "Acme สาขาสยาม", "storefrontAddress": {"addressLines": ["สยาม"]}}]}
    if url.endswith("/accounts/77/locations/88/localPosts"):
        assert kw["headers"]["Authorization"] == "Bearer G-ACCESS-2"
        return 200, {"name": "accounts/77/locations/88/localPosts/1", "searchUrl": "https://local.google.com/place?id=1&use=posts"}
    raise AssertionError("ไม่คาดว่าจะเรียก " + url)


SC._req = fake


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def tenant(email):
    tid = db.create_tenant(email, bcrypt.hashpw(b"pw123456", bcrypt.gensalt()).decode(), "T")
    db.set_plan(tid, "pro")
    return tid


def brand(tid, name):
    with db.get_conn() as cn:
        return cn.execute(db.q("INSERT INTO brands(tenant_id,name,domain,created_at) VALUES(?,?,?,?) RETURNING id"),
                          (tid, name, name.lower() + ".co.th", db.now())).fetchone()["id"]


def login(email, bid):
    c = TestClient(M.app, base_url="https://jerai.net")
    c.post("/login", data={"email": email, "password": "pw123456"})
    c.headers["x-csrf-token"] = csrf_of(c.get(f"/brands/{bid}/partner").text)
    return c


tid = tenant("own@social.test")
bid = brand(tid, "Acme")
other_bid = brand(tenant("x@social.test"), "Other")
own = login("own@social.test", bid)
past = (dt.datetime.now() - dt.timedelta(hours=1)).isoformat(timespec="seconds")
future = (dt.datetime.now() + dt.timedelta(days=3)).isoformat(timespec="seconds")
p_fb = db.add_offsite_post(bid, "facebook", "ร้านไหนดี", "โพสต์เฟซบุ๊ก https://acme.co.th", "https://acme.co.th/a", "template", past)
p_later = db.add_offsite_post(bid, "facebook", "ราคาเท่าไร", "โพสต์ภายหลัง", "https://acme.co.th", "template", future)
p_ig = db.add_offsite_post(bid, "facebook", "เปิดกี่โมง", "โพสต์ไอจี", "https://acme.co.th", "template", past)
p_g = db.add_offsite_post(bid, "facebook", "อยู่ที่ไหน", "โพสต์กูเกิล", "https://acme.co.th/map", "template", past)

# ---- ยังไม่ตั้งแอป: เชื่อมไม่ได้ ----
h = own.get(f"/brands/{bid}/channels").text
assert "รอเปิดให้เชื่อม" in h and "/channels/meta/start" not in h
assert "err=noapp" in own.post(f"/brands/{bid}/channels/meta/start", follow_redirects=False).headers["location"]
assert "อนุมัติให้โพสต์อัตโนมัติ" not in own.get(f"/brands/{bid}/offsite").text
assert SC.publish_tick() is None                                                   # เธรดโพสต์: ยังไม่ตั้งแอป = ไม่แตะอะไร
print("ไม่ตั้งแอป = ไม่มีปุ่มเชื่อม ไม่มีปุ่มอนุมัติ OK")

# ---- เธรดโพสต์ไม่ผูกกับ GEO_AUTORUN (jerai.net ปิด GEO_AUTORUN ไว้) ----
import inspect
assert "publish_due" not in inspect.getsource(M._maybe_start_scheduler)           # ไม่วิ่งซ้ำสองทาง
assert "start_publisher" in inspect.getsource(M._startup)
os.environ["GEO_SOCIAL_PUBLISH"] = "0"; assert SC.start_publisher() is False; del os.environ["GEO_SOCIAL_PUBLISH"]
print("เธรดโพสต์: เปิดตอน startup ไม่ขึ้นกับ GEO_AUTORUN · ปิดได้ด้วย GEO_SOCIAL_PUBLISH=0 OK")

# ---- แอดมินตั้งแอป ----
admin_tid = tenant("admin@social.test")
with db.get_conn() as cn:
    cn.execute(db.q("UPDATE tenants SET is_admin=1 WHERE id=?"), (admin_tid,))
adm = TestClient(M.app, base_url="https://jerai.net")
adm.post("/login", data={"email": "admin@social.test", "password": "pw123456"})
h = adm.get("/admin/settings/social").text
assert "https://jerai.net/connect/meta/callback" in h and "https://jerai.net/connect/google/callback" in h and "pages_manage_posts" in h
adm.post("/admin/settings/social", data={"csrf_token": csrf_of(h), "meta_app_id": "12345", "meta_app_secret": "META-SECRET",
                                         "google_client_id": "gid.apps.googleusercontent.com", "google_client_secret": "G-SECRET"})
assert db.get_setting("fb_app_id") == "12345" and "META-SECRET" not in (db.get_setting("fb_app_secret") or "")
assert SC.meta_app()["secret"] == "META-SECRET" and SC.google_app()["secret"] == "G-SECRET"
assert "META-SECRET" not in adm.get("/admin/settings/social").text
assert own.get("/admin/settings/social", follow_redirects=False).status_code in (303, 307)
assert "แอปเชื่อมเพจลูกค้า" in adm.get("/admin/settings").text or "/admin/settings/social" in adm.get("/admin/settings").text
print("แอดมิน: Redirect URI · บันทึกแอปแบบเข้ารหัส · ลูกค้าเข้าไม่ได้ OK")

# ---- Meta OAuth ----
r = own.post(f"/brands/{bid}/channels/meta/start", follow_redirects=False)
loc = urlparse(r.headers["location"])
qs = parse_qs(loc.query)
assert loc.netloc == "www.facebook.com" and qs["client_id"] == ["12345"] and qs["redirect_uri"] == ["https://jerai.net/connect/meta/callback"]
assert "pages_manage_posts" in qs["scope"][0] and "instagram_content_publish" in qs["scope"][0]
state = qs["state"][0]
# state ผิด = ไม่แลก code
assert "err=state" in own.get(f"/connect/meta/callback?code=ok&state=WRONG", follow_redirects=False).headers["location"]
assert not [c for c in CALLS if c[1].endswith("/oauth/access_token")]
# state ใช้ครั้งเดียว (ถูก pop ไปแล้วตอนผิด) → ต้องเริ่มใหม่
r = own.post(f"/brands/{bid}/channels/meta/start", follow_redirects=False)
state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
assert "err=denied" in own.get(f"/connect/meta/callback?error=access_denied&state={state}", follow_redirects=False).headers["location"]
r = own.post(f"/brands/{bid}/channels/meta/start", follow_redirects=False)
state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
r = own.get(f"/connect/meta/callback?code=ok&state={state}", follow_redirects=False)
assert r.headers["location"].endswith(f"/brands/{bid}/channels#choose")
n_ex = len([c for c in CALLS if c[1].endswith("/oauth/access_token")])
assert "#choose" not in own.get(f"/connect/meta/callback?code=ok&state={state}", follow_redirects=False).headers["location"]  # ซ้ำไม่ได้
assert len([c for c in CALLS if c[1].endswith("/oauth/access_token")]) == n_ex
h = own.get(f"/brands/{bid}/channels").text
assert "Acme Page" in h and "Other Page" in h and "acme.ig" in h and "PAGE-TOKEN-SECRET" not in h
pend = db.get_channel_pending(bid, "meta")
assert "PAGE-TOKEN-SECRET" not in pend["data_enc"]
# คนอื่นเลือกแทนไม่ได้
stranger = login("x@social.test", other_bid)
stranger.post(f"/brands/{bid}/channels/meta/choose", data={"page_id": "111", "with_ig": "1"})
assert not db.list_brand_channels(bid)
own.post(f"/brands/{bid}/channels/meta/choose", data={"page_id": "111", "with_ig": "1"})
conns = SC.connections(bid)
assert set(conns) == {"facebook", "instagram"} and conns["facebook"]["account_name"] == "Acme Page" and conns["instagram"]["account_id"] == "999"
assert "PAGE-TOKEN-SECRET" not in conns["facebook"]["token_enc"] and W.decrypt(conns["facebook"]["token_enc"]) == "PAGE-TOKEN-SECRET"
assert db.get_channel_pending(bid, "meta") is None
assert conns["facebook"]["connected_by"] == "owner:own@social.test"
print("Meta: state ตรวจและใช้ครั้งเดียว · ปฏิเสธ = ไม่เชื่อม · เลือกเพจ + IG · โทเคนเข้ารหัส ไม่โผล่บนหน้าจอ · คนอื่นเลือกแทนไม่ได้ OK")

# ---- Google OAuth ----
r = own.post(f"/brands/{bid}/channels/google/start", follow_redirects=False)
qs = parse_qs(urlparse(r.headers["location"]).query)
assert qs["scope"] == [SC.GOOGLE_SCOPE] and qs["access_type"] == ["offline"] and qs["redirect_uri"] == ["https://jerai.net/connect/google/callback"]
own.get(f"/connect/google/callback?code=gcode&state={qs['state'][0]}")
h = own.get(f"/brands/{bid}/channels").text
assert "Acme สาขาสยาม" in h and "G-REFRESH-SECRET" not in h
own.post(f"/brands/{bid}/channels/google/choose", data={"location": "locations/88"})
assert SC.connections(bid)["gbp"]["account_name"] == "Acme สาขาสยาม" and SC.active_channels(bid) == ["facebook", "gbp", "instagram"]
print("Google: offline access · เลือกโปรไฟล์ · refresh token เข้ารหัส OK")

# ---- อนุมัติ ----
h = own.get(f"/brands/{bid}/offsite").text
assert "อนุมัติให้โพสต์อัตโนมัติ" in h and "/brands/%d/channels" % bid in h
assert "msg=noconn" in own.post(f"/brands/{bid}/offsite/{p_fb}/approve", data={"channel": "line"}, follow_redirects=False).headers["location"]
assert "/login" in stranger.post(f"/brands/{bid}/offsite/{p_fb}/approve", data={"channel": "facebook"}, follow_redirects=False).headers["location"]
assert db.get_offsite_post(p_fb)["status"] == "ready"
for pid, ch in ((p_fb, "facebook"), (p_later, "facebook"), (p_ig, "instagram"), (p_g, "gbp")):
    assert "msg=approved" in own.post(f"/brands/{bid}/offsite/{pid}/approve", data={"channel": ch}, follow_redirects=False).headers["location"]
row = db.get_offsite_post(p_ig)
assert row["status"] == "approved" and row["channel"] == "instagram" and row["approved_by"] == "owner:own@social.test"
assert "รอโพสต์อัตโนมัติ" in own.get(f"/brands/{bid}/offsite").text
print("อนุมัติ: ต้องเชื่อมช่องทางก่อน · แบรนด์คนอื่นไม่ได้ · บันทึกว่าใครอนุมัติ OK")

# ---- โพสต์เมื่อถึงเวลา ----
import app.scheduler_lease as SL
F.set_enabled("scheduler_lease", True)
assert SL.acquire(SC.LEASE, owner="other-process")
assert SC.publish_tick() is None and db.get_offsite_post(p_fb)["status"] == "approved"      # อีกโปรเซสถือ lease อยู่ = ไม่โพสต์ซ้ำ
SL.release(SC.LEASE, owner="other-process")
CALLS.clear()
res = SC.publish_tick()                                            # รอบเดียวกับเธรด social-publish (ตั้งแอปแล้ว + ถือ lease)
assert res == {"posted": 3, "failed": 0}, res
assert db.get_offsite_post(p_fb)["post_url"] == "https://www.facebook.com/acme/posts/555" and db.get_offsite_post(p_fb)["status"] == "posted"
feed = next(c for c in CALLS if c[1].endswith("/111/photos"))                                  # โพสต์รูปการ์ดแบรนด์ ลิงก์อยู่ในข้อความ
assert feed[2]["data"]["caption"].startswith("โพสต์เฟซบุ๊ก") and feed[2]["data"]["caption"].endswith("https://acme.co.th/a")
assert db.get_offsite_post(p_fb)["image_url"]
assert db.get_offsite_post(p_ig)["post_url"] == "https://www.instagram.com/p/abc/" and db.get_offsite_post(p_ig)["image_url"]
gp = next(c for c in CALLS if c[1].endswith("/localPosts"))
assert gp[2]["json"]["summary"] == "โพสต์กูเกิล" and gp[2]["json"]["callToAction"] == {"actionType": "LEARN_MORE", "url": "https://acme.co.th/map"}
assert gp[2]["json"]["media"][0]["mediaFormat"] == "PHOTO" and gp[2]["json"]["media"][0]["sourceUrl"].startswith("https://jerai.net/")
assert db.get_offsite_post(p_g)["post_url"].startswith("https://local.google.com/")
assert db.get_offsite_post(p_later)["status"] == "approved"                                    # ยังไม่ถึงเวลา
assert "https://www.facebook.com/acme/posts/555" in db.offsite_post_urls(bid)                  # นับเป็น "อ้างเรา"
assert any("โพสต์ทาง Facebook แล้ว" in n["message"] for n in db.list_notifications(tid))
assert SC.publish_due() == {"posted": 0, "failed": 0}                                           # ไม่โพสต์ซ้ำ
print("โพสต์ถึงเวลา: Facebook (รูป + ลิงก์) · Instagram (การ์ดรูป) · Google (ปุ่มดูเพิ่ม) · ยังไม่ถึงเวลาไม่โพสต์ · ไม่ซ้ำ OK")

# ---- โทเคนหมดอายุ ----
STATE["fb_fail"] = {"message": "Error validating access token: session expired", "type": "OAuthException", "code": 190}
res = SC.publish_due(now=dt.datetime.now() + dt.timedelta(days=4))
assert res == {"posted": 0, "failed": 1}
row = db.get_offsite_post(p_later)
assert row["status"] == "ready" and "เชื่อมใหม่" in row["error"]
assert SC.connections(bid)["facebook"]["status"] == "expired" and "facebook" not in SC.active_channels(bid)
assert any("หมดอายุ" in n["message"] for n in db.list_notifications(tid))
h = own.get(f"/brands/{bid}/offsite").text
assert "เชื่อมใหม่แล้วอนุมัติอีกครั้ง" in h
assert "หมดอายุ — เชื่อมใหม่" in own.get(f"/brands/{bid}/channels").text
STATE["fb_fail"] = {"message": "(#100) Message too long", "code": 100}
db.set_brand_channel_status(bid, "facebook", "active")
db.approve_offsite_post(p_later, "facebook", "owner:x")
assert SC.publish_due(now=dt.datetime.now() + dt.timedelta(days=4)) == {"posted": 0, "failed": 1}
assert SC.connections(bid)["facebook"]["status"] == "active" and "Message too long" in db.get_offsite_post(p_later)["error"]
STATE["fb_fail"] = None
print("โทเคนหมดอายุ → ช่องทางหมดอายุ + แจ้งเชื่อมใหม่ · ผิดพลาดอื่น → กลับไปรอพร้อมเหตุผล ช่องทางยังใช้ได้ OK")

# ---- ตัวแทน ----
AG.apply("Agent Ann", "ann@social.test", "0812345678", industries=["clinic"])
ann = db.find_partner(email="ann@social.test")
PT.activate(ann, "owner")
ann = db.get_partner(ann["id"])
db.grant_brand_partner(bid, ann["id"])
ua = TestClient(M.app)
tok = AG.issue_login(ann["id"], "test").rsplit("/", 1)[1]
ua.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(ua.get(f"/agent/login/{tok}").text)}, follow_redirects=False)
base = f"/agent/{ann['token']}/care/{bid}"
h = ua.get(base).text
assert "อนุมัติให้โพสต์อัตโนมัติ" in h
ct = csrf_of(h)
db.delete_brand_channel(bid, "gbp")
ua.post(f"{base}/offsite/{p_later}/approve", data={"channel": "gbp", "csrf_token": ct})
assert db.get_offsite_post(p_later)["status"] == "ready"                                       # ไม่ได้เชื่อม = ไม่อนุมัติ
ua.post(f"{base}/offsite/{p_later}/approve", data={"channel": "facebook", "csrf_token": ct})
row = db.get_offsite_post(p_later)
assert row["status"] == "approved" and row["approved_by"] == f"agent:{ann['id']}"
assert "รอโพสต์อัตโนมัติ" in ua.get(base).text
ua.post(f"{base}/offsite/{p_later}/unapprove", data={"csrf_token": ct})
assert db.get_offsite_post(p_later)["status"] == "ready"
assert [a["action"] for a in db.partner_actions(bid, 5)][:2] == ["unapprove", "approve"]
assert "/channels/meta/start" not in h                                                          # ตัวแทนเชื่อมบัญชีแทนเจ้าของไม่ได้
print("ตัวแทน: อนุมัติเฉพาะช่องทางที่เจ้าของเชื่อม · ยกเลิกได้ · บันทึกให้เจ้าของเห็น OK")

# ---- ยกเลิกการเชื่อม ----
db.approve_offsite_post(p_later, "facebook", "owner:x")
own.post(f"/brands/{bid}/channels/facebook/disconnect")
assert "facebook" not in SC.connections(bid) and db.get_offsite_post(p_later)["status"] == "ready"
stranger.post(f"/brands/{bid}/channels/instagram/disconnect")
assert "instagram" in SC.connections(bid)
print("ยกเลิกการเชื่อม: ลบโทเคน · โพสต์ที่อนุมัติกลับไปรอ · คนอื่นยกเลิกแทนไม่ได้ OK")

# ---- ลบแบรนด์ = ลบการเชื่อมด้วย ----
db.delete_brand(bid)
assert not db.list_brand_channels(bid)
print("ALL OK")
