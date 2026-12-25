"""วิดีโอต้อนรับตัวแทน (ตั้งค่า agent_welcome · ค่าเริ่มต้นเปิด): หน้าต่างกลางจอครั้งแรกหลังเข้าสู่ระบบ · ระหว่างยังไม่ดูจบ ทำอย่างอื่นไม่ได้
· เซิร์ฟเวอร์เช็กเวลาที่เปิดดูเอง (กดจบเร็วกว่าความยาววิดีโอ = ไม่ผ่าน) · ปิดในตั้งค่า หรือไม่มีไฟล์ = ไม่บังคับ (แบบเดิม)"""
import os, re, tempfile
from pathlib import Path
os.environ.pop("DATABASE_URL", None)
TMP = tempfile.mkdtemp(prefix="geo-smoke-welcome-")
os.environ["GEO_DB_PATH"] = os.path.join(TMP, "smoke.db")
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
import app.agents_web as AW
import app.partners as PT
import app.pipeline as P
from app.main import app

db.init_db()
P.alert_admins = lambda *a, **kw: None
F.set_enabled("sales_agents", True)
AG.seed_academy()
req = next(l for l in AG.lessons() if l["required"])


def mp4(seconds: int, scale: int = 1000, v1: bool = False) -> bytes:
    """ไฟล์ mp4 จำลองที่มีแค่กล่อง mvhd (พอให้อ่านความยาว)"""
    if v1:
        body = b"\x01\x00\x00\x00" + b"\x00" * 16 + scale.to_bytes(4, "big") + (seconds * scale).to_bytes(8, "big")
    else:
        body = b"\x00\x00\x00\x00" + b"\x00" * 8 + scale.to_bytes(4, "big") + (seconds * scale).to_bytes(4, "big")
    box = b"mvhd" + body + b"\x00" * 80
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + (8 + len(box)).to_bytes(4, "big") + b"moov" + (len(box) + 4).to_bytes(4, "big") + box


media = Path(TMP) / "media"; media.mkdir()
(media / "a.mp4").write_bytes(mp4(115)); (media / "b.mp4").write_bytes(mp4(42, 600, v1=True))
assert round(AG.mp4_seconds(media / "a.mp4")) == 115 and round(AG.mp4_seconds(media / "b.mp4")) == 42
assert AG.mp4_seconds(media / "missing.mp4") == 0
print("mp4 length from mvhd (v0 · v1 · missing) OK")


def csrf_of(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def meta_csrf(html):
    return re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)


def login_as(p):
    cl = TestClient(app)
    tok = AG.issue_login(p["id"], "test").rsplit("/", 1)[1]
    page = cl.get(f"/agent/login/{tok}")
    r = cl.post(f"/agent/login/{tok}", data={"csrf_token": csrf_of(page.text)}, follow_redirects=False)
    assert r.status_code == 303
    return cl


def agent(nm, em):
    AG.apply(nm, em, "0812345678", industries=["clinic"])
    p = db.find_partner(email=em); PT.activate(p, "owner")
    return db.get_partner(p["id"])


AG.MEDIA_DIRS = (media,)
A1 = agent("Agent Welcome", "welcome@w.test")
U = login_as(A1)
base = f"/agent/{A1['token']}"

# ---------- ค่าเริ่มต้นเปิด · ปิดในตั้งค่า = ไม่มีหน้าต่าง ไม่บังคับ ----------
assert AG.welcome_on() and AG.settings()["welcome"]
AG.save_settings(agent_welcome="0")
(media / "welcome.mp4").write_bytes(mp4(115))
h = U.get(base).text
assert 'id="ag-welcome"' not in h and not AG.welcome_due(A1)
assert U.get(base + "/welcome-video").status_code == 404
assert U.get(base + f"/lesson/{req['id']}").status_code == 200
print("setting off → no welcome window, nothing blocked OK")

# ---------- เปิด แต่ไม่มีไฟล์ = ไม่บังคับ ----------
AG.save_settings(agent_welcome="1")
(media / "welcome.mp4").unlink()
assert not AG.welcome_due(db.get_partner(A1["id"])) and 'id="ag-welcome"' not in U.get(base).text
print("setting on without welcome.mp4 → not forced OK")

# ---------- เปิด + มีไฟล์ = หน้าต่างกลางจอทุกแท็บ · อย่างอื่นพากลับ ----------
(media / "welcome.mp4").write_bytes(mp4(115))
clock = [1_000_000.0]
AW._clock = lambda: clock[0]
h = U.get(base).text
assert 'id="ag-welcome"' in h and 'aria-modal="true"' in h and f'src="{base}/welcome-video"' in h and "1:55" in h and "เริ่มขั้นแรก" in h
assert 'id="agw-go" disabled' in h                                                  # ปุ่มปิดไว้จนกว่าวิดีโอจบ
for path in ("/find", "/deals", "/money", "/page", "/settings", "/academy"):
    r = U.get(base + path)
    assert r.status_code == 200 and 'id="ag-welcome"' in r.text, path
r = U.get(base + "/welcome-video")
assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
assert U.get(base + "/welcome-video", headers={"Range": "bytes=0-9"}).status_code == 206
for path in (f"/lesson/{req['id']}", "/exam", "/certificate", f"/lead/1/prep"):
    r = U.get(base + path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == base, path
tok = meta_csrf(h)
r = U.post(base + "/contract", data={"csrf_token": tok, "agree": "1"}, follow_redirects=False)
assert r.status_code == 303 and r.headers["location"] == base and not AG.contract_accepted(A1["id"])
r = U.post(base + "/draft", json={"lead_id": 1}, headers={"X-CSRF-Token": tok})
assert r.status_code == 403
other = TestClient(app)                                                                # ไม่ได้เข้าสู่ระบบ = ไม่ได้ไฟล์
assert other.get(base + "/welcome-video", follow_redirects=False).status_code == 401          # 401 ให้หน้าเว็บพาไป /agent/login
print("welcome window on every tab · lessons/exam/forms/JSON blocked until watched · video for owner only OK")

# ---------- กดจบเร็วกว่าความยาววิดีโอ = ไม่ผ่าน · ครบเวลา = ผ่านครั้งเดียว ----------
assert U.post(base + "/welcome-done").status_code == 403                               # ไม่มี CSRF
clock[0] += 60
r = U.post(base + "/welcome-done", headers={"X-CSRF-Token": tok})
assert r.status_code == 409 and "ดูวิดีโอให้จบก่อน" in r.json()["msg"] and not db.get_partner(A1["id"])["welcome_seen_at"]
U.get(base)                                                                            # เปิดหน้าใหม่ = ไม่เริ่มนับเวลาใหม่
clock[0] += 54
r = U.post(base + "/welcome-done", headers={"X-CSRF-Token": tok})
assert r.status_code == 200 and r.json()["ok"] and db.get_partner(A1["id"])["welcome_seen_at"]
h = U.get(base).text
assert 'id="ag-welcome"' not in h
assert U.get(base + f"/lesson/{req['id']}").status_code == 200
r = U.post(base + "/contract", data={"csrf_token": meta_csrf(h), "agree": "1"}, follow_redirects=False)
assert r.status_code == 303 and AG.contract_accepted(A1["id"])
assert U.post(base + "/welcome-done", headers={"X-CSRF-Token": meta_csrf(h)}).json()["ok"]   # ดูแล้ว กดซ้ำไม่พัง
print("finish too early = refused · reload keeps the clock · after full length = saved, window gone, everything open OK")

# ---------- เข้าระบบใหม่ในเบราว์เซอร์อื่นโดยไม่เคยเปิดหน้าต่าง = ยังนับเวลาไม่ได้ ----------
B1 = agent("Agent Fresh", "fresh@w.test")
UB = login_as(B1)
bb = f"/agent/{B1['token']}"
hb = UB.get(bb).text
assert 'id="ag-welcome"' in hb
fresh = login_as(B1)                                                                   # อีกเบราว์เซอร์ ยังไม่เคยเปิดหน้าต่าง
fh = fresh.get(bb + "/find").text                                                      # เปิดหน้าไหนก็ได้ = เริ่มนับ
clock[0] += 5
assert fresh.post(bb + "/welcome-done", headers={"X-CSRF-Token": meta_csrf(fh)}).status_code == 409
print("each browser session counts its own watch time OK")
print("agent_welcome_smoke OK")
