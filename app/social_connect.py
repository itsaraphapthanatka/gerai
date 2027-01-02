"""เชื่อมบัญชีโซเชียลของลูกค้า แล้วโพสต์ให้อัตโนมัติ (ระยะ 4 ส่วนโพสต์อัตโนมัติ · ขั้น 7 ใน PLAN-offsite-automation.md)

ช่องทาง: facebook (เพจ) · instagram (บัญชีมืออาชีพที่ผูกกับเพจ — ต้องมีรูป ระบบเรนเดอร์การ์ดให้) · gbp (Google Business Profile)
ลำดับ: เจ้าของกด "เชื่อม" → หน้าขออนุญาตของ Meta/Google → callback แลก code เป็นโทเคน → เลือกเพจ/โปรไฟล์ → เก็บแบบเข้ารหัส
โพสต์: เฉพาะโพสต์ที่เจ้าของหรือตัวแทนกด "อนุมัติ" แล้ว (status approved) และถึงวันที่ควรโพสต์ → publish_due() จากเธรด social-publish ทุกนาที
  (start_publisher — แยกจาก GEO_AUTORUN เพราะไม่เรียก AI · jerai.net ปิด GEO_AUTORUN ไว้ ถ้าผูกกับลูปนั้น โพสต์ที่อนุมัติแล้วจะไม่ออกเลย)
โทเคนใช้ไม่ได้ (ถูกถอนสิทธิ์/เปลี่ยนรหัสผ่าน) → ช่องทางเป็น expired + แจ้งเจ้าของให้เชื่อมใหม่ · โพสต์กลับเป็น ready พร้อมเหตุผล
แอป Meta ใช้ชุดเดียวกับเพจของเจอ.AI (settings fb_app_id / fb_app_secret) · Google ใช้ google_oauth_client_id / _secret
ทุกคำขอ HTTP ผ่าน _req() — เทสต์ฉีดตัวปลอมแทนได้ (ไม่ยิงเน็ตจริง)"""
from __future__ import annotations

import datetime as _dt
import json
import os
import secrets
import threading
import time
from urllib.parse import urlencode

from . import db, wp_client

GRAPH = "https://graph.facebook.com/v21.0"
FB_DIALOG = "https://www.facebook.com/v21.0/dialog/oauth"
G_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
G_TOKEN = "https://oauth2.googleapis.com/token"
G_ACCOUNTS = "https://mybusinessaccountmanagement.googleapis.com/v1/accounts"
G_INFO = "https://mybusinessbusinessinformation.googleapis.com/v1"
G_V4 = "https://mybusiness.googleapis.com/v4"

META_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "instagram_basic", "instagram_content_publish")
GOOGLE_SCOPE = "https://www.googleapis.com/auth/business.manage"
CHANNELS = {"facebook": "Facebook", "instagram": "Instagram", "gbp": "Google Business Profile"}
KIND_OF = {"facebook": "meta", "instagram": "meta", "gbp": "google"}
PENDING_MINUTES = 30
MAX_CHARS = {"facebook": 5000, "instagram": 2200, "gbp": 1500}


class AuthError(Exception):
    """โทเคนใช้ไม่ได้แล้ว — ต้องให้เจ้าของเชื่อมใหม่"""


class PublishError(Exception):
    """โพสต์ไม่สำเร็จด้วยเหตุอื่น (ข้อความยาวไป, เพจถูกจำกัด, เน็ตล่ม) — ลองใหม่ได้"""


# ---------- HTTP (เทสต์แทนที่ฟังก์ชันนี้) ----------
def _req(method: str, url: str, **kw) -> tuple[int, dict]:
    import httpx
    r = httpx.request(method, url, timeout=kw.pop("timeout", 30), **kw)
    try:
        body = r.json() if r.content else {}
    except Exception:
        body = {"raw": r.text[:300]}
    return r.status_code, body if isinstance(body, dict) else {"data": body}


# ---------- ตั้งค่าแอป ----------
def meta_app() -> dict | None:
    from . import marketing
    app = marketing.fb_app()
    if app:
        app["config_id"] = (db.get_setting("meta_config_id") or "").strip()
    return app


def google_app() -> dict | None:
    cid = (db.get_setting("google_oauth_client_id") or "").strip()
    sec = (db.get_setting("google_oauth_client_secret") or "").strip()
    if not cid or not sec:
        return None
    try:
        return {"id": cid, "secret": wp_client.decrypt(sec)}
    except Exception:
        return None


def available() -> dict:
    """ช่องทางไหนเชื่อมได้ (แอดมินใส่ข้อมูลแอปแล้ว)"""
    m, g = bool(meta_app()), bool(google_app())
    return {"facebook": m, "instagram": m, "gbp": g, "meta": m, "google": g}


def save_google_app(client_id: str, client_secret: str, meta_config_id: str | None = None) -> None:
    if client_id.strip():
        db.set_setting("google_oauth_client_id", client_id.strip()[:200])
    if client_secret.strip():
        db.set_setting("google_oauth_client_secret", wp_client.encrypt(client_secret.strip()))
    if meta_config_id is not None:
        db.set_setting("meta_config_id", meta_config_id.strip()[:40])


def redirect_uri(kind: str) -> str:
    from . import site_url
    return site_url.base().rstrip("/") + f"/connect/{kind}/callback"


def new_state() -> str:
    return secrets.token_urlsafe(24)


def auth_url(kind: str, state: str) -> str:
    if kind == "meta":
        app = meta_app()
        if not app:
            raise PublishError("ยังไม่ได้ตั้งค่าแอป Meta")
        p = {"client_id": app["id"], "redirect_uri": redirect_uri("meta"), "state": state, "response_type": "code"}
        if app.get("config_id"):                       # Facebook Login for Business ใช้ config_id แทน scope
            p["config_id"] = app["config_id"]
        else:
            p["scope"] = ",".join(META_SCOPES)
        return FB_DIALOG + "?" + urlencode(p)
    if kind == "google":
        app = google_app()
        if not app:
            raise PublishError("ยังไม่ได้ตั้งค่าแอป Google")
        return G_AUTH + "?" + urlencode({"client_id": app["id"], "redirect_uri": redirect_uri("google"), "state": state,
                                         "response_type": "code", "scope": GOOGLE_SCOPE, "access_type": "offline",
                                         "prompt": "consent", "include_granted_scopes": "true"})
    raise PublishError("ไม่รู้จักช่องทาง")


def _fb_error(body: dict, status: int) -> Exception:
    err = body.get("error") or {}
    msg = (err.get("message") or f"Facebook HTTP {status}")[:200]
    if err.get("code") in (190, 102, 10, 200):          # โทเคนหมดอายุ/ถูกถอน หรือสิทธิ์ไม่พอ → ต้องเชื่อมใหม่
        return AuthError(msg)
    return PublishError(msg)


# ---------- Meta: code → เพจที่ดูแล (+ Instagram ที่ผูกไว้) ----------
def meta_candidates(code: str) -> list[dict]:
    app = meta_app()
    if not app:
        raise PublishError("ยังไม่ได้ตั้งค่าแอป Meta")
    st, b = _req("GET", f"{GRAPH}/oauth/access_token", params={"client_id": app["id"], "client_secret": app["secret"],
                                                               "redirect_uri": redirect_uri("meta"), "code": code})
    short = b.get("access_token")
    if st >= 400 or not short:
        raise _fb_error(b, st)
    st, b = _req("GET", f"{GRAPH}/oauth/access_token", params={"grant_type": "fb_exchange_token", "client_id": app["id"],
                                                               "client_secret": app["secret"], "fb_exchange_token": short})
    user_tok = b.get("access_token") if st < 400 else None
    user_tok = user_tok or short                       # แลกอายุยาวไม่ได้ ใช้ตัวสั้น (token เพจจะหมดอายุเร็ว แต่ยังใช้ได้)
    st, b = _req("GET", f"{GRAPH}/me/accounts", params={"fields": "id,name,access_token,instagram_business_account{id,username}",
                                                        "limit": 100, "access_token": user_tok})
    if st >= 400:
        raise _fb_error(b, st)
    out = []
    for p in b.get("data") or []:
        if not p.get("id") or not p.get("access_token"):
            continue
        ig = p.get("instagram_business_account") or {}
        out.append({"id": str(p["id"]), "name": p.get("name") or "", "token": p["access_token"],
                    "ig_id": str(ig["id"]) if ig.get("id") else "", "ig_username": ig.get("username") or ""})
    return out


# ---------- Google: code → refresh token → โปรไฟล์ธุรกิจที่ดูแล ----------
def _g_access(refresh_token: str) -> str:
    app = google_app()
    if not app:
        raise PublishError("ยังไม่ได้ตั้งค่าแอป Google")
    st, b = _req("POST", G_TOKEN, data={"client_id": app["id"], "client_secret": app["secret"],
                                        "refresh_token": refresh_token, "grant_type": "refresh_token"})
    if st >= 400 or not b.get("access_token"):
        if b.get("error") in ("invalid_grant", "unauthorized_client") or st in (400, 401):
            raise AuthError("Google: " + str(b.get("error_description") or b.get("error") or st)[:160])
        raise PublishError(f"Google token HTTP {st}")
    return b["access_token"]


def google_candidates(code: str) -> dict:
    app = google_app()
    if not app:
        raise PublishError("ยังไม่ได้ตั้งค่าแอป Google")
    st, b = _req("POST", G_TOKEN, data={"client_id": app["id"], "client_secret": app["secret"], "code": code,
                                        "redirect_uri": redirect_uri("google"), "grant_type": "authorization_code"})
    if st >= 400 or not b.get("access_token"):
        raise AuthError("Google: " + str(b.get("error_description") or b.get("error") or st)[:160])
    refresh, access = b.get("refresh_token") or "", b["access_token"]
    if not refresh:
        raise AuthError("Google ไม่ส่ง refresh token — ถอนสิทธิ์เจอ.AI ที่ myaccount.google.com/permissions แล้วเชื่อมใหม่")
    hdr = {"Authorization": f"Bearer {access}"}
    st, b = _req("GET", G_ACCOUNTS, headers=hdr)
    if st >= 400:
        raise PublishError(((b.get("error") or {}).get("message") or f"Google HTTP {st}")[:200])
    locs = []
    for acc in b.get("accounts") or []:
        st, lb = _req("GET", f"{G_INFO}/{acc['name']}/locations", headers=hdr,
                      params={"readMask": "name,title,storefrontAddress", "pageSize": 100})
        if st >= 400:
            continue
        for loc in lb.get("locations") or []:
            addr = ", ".join(x for x in ((loc.get("storefrontAddress") or {}).get("addressLines") or []) if x)
            locs.append({"account": acc["name"], "location": loc["name"], "title": loc.get("title") or "", "address": addr})
    return {"refresh": refresh, "locations": locs}


# ---------- เก็บตัวเลือกรอเลือก / บันทึกที่เลือก ----------
def stash(brand_id: int, kind: str, data) -> None:
    db.put_channel_pending(brand_id, kind, wp_client.encrypt(json.dumps(data, ensure_ascii=False)))


def pending(brand_id: int, kind: str):
    row = db.get_channel_pending(brand_id, kind)
    if not row:
        return None
    try:
        age = _dt.datetime.now() - _dt.datetime.fromisoformat(row["created_at"])
        if age > _dt.timedelta(minutes=PENDING_MINUTES):
            db.drop_channel_pending(brand_id, kind)
            return None
        return json.loads(wp_client.decrypt(row["data_enc"]))
    except Exception:
        return None


def public_choices(brand_id: int) -> dict:
    """ตัวเลือกที่แสดงบนหน้าจอ (ไม่มีโทเคน)"""
    out = {}
    m = pending(brand_id, "meta")
    if m is not None:
        out["meta"] = [{"id": p["id"], "name": p["name"], "ig": p["ig_username"]} for p in m]
    g = pending(brand_id, "google")
    if g is not None:
        out["google"] = [{"id": l["location"], "name": l["title"], "address": l["address"]} for l in g["locations"]]
    return out


def choose_meta(brand_id: int, page_id: str, with_ig: bool, by: str) -> str:
    pages = pending(brand_id, "meta")
    pick = next((p for p in pages or [] if p["id"] == page_id), None)
    if not pick:
        raise PublishError("หมดเวลาเลือกเพจ — กดเชื่อมใหม่อีกครั้ง")
    tok = wp_client.encrypt(pick["token"])
    db.save_brand_channel(brand_id, "facebook", pick["id"], pick["name"], tok, None, by)
    note = f"เชื่อมเพจ {pick['name']} แล้ว"
    if with_ig and pick["ig_id"]:
        db.save_brand_channel(brand_id, "instagram", pick["ig_id"], "@" + pick["ig_username"] if pick["ig_username"] else pick["ig_id"],
                              tok, json.dumps({"page_id": pick["id"]}), by)
        note += f" และ Instagram @{pick['ig_username']}"
    db.drop_channel_pending(brand_id, "meta")
    return note


def choose_google(brand_id: int, location: str, by: str) -> str:
    g = pending(brand_id, "google")
    pick = next((l for l in (g or {}).get("locations") or [] if l["location"] == location), None)
    if not pick:
        raise PublishError("หมดเวลาเลือกโปรไฟล์ — กดเชื่อมใหม่อีกครั้ง")
    db.save_brand_channel(brand_id, "gbp", pick["location"], pick["title"], wp_client.encrypt(g["refresh"]),
                          json.dumps({"account": pick["account"]}), by)
    db.drop_channel_pending(brand_id, "google")
    return f"เชื่อม Google Business Profile {pick['title']} แล้ว"


def connections(brand_id: int) -> dict:
    return {r["channel"]: r for r in db.list_brand_channels(brand_id)}


def active_channels(brand_id: int) -> list[str]:
    return [ch for ch, r in connections(brand_id).items() if r["status"] == "active"]


# ---------- โพสต์ ----------
def _fb_publish(conn, text: str, link: str | None, image_url: str | None = None) -> str:
    """มีการ์ดรูป = โพสต์รูป (ลิงก์อยู่ในข้อความ) · ไม่มี = โพสต์ลิงก์แบบเดิม"""
    tok = wp_client.decrypt(conn["token_enc"])
    if image_url:
        msg = text if not link or link in text else f"{text}\n\n{link}"
        st, b = _req("POST", f"{GRAPH}/{conn['account_id']}/photos",
                     data={"url": image_url, "caption": msg[:MAX_CHARS["facebook"]], "access_token": tok})
        if st >= 400 or not (b.get("post_id") or b.get("id")):
            raise _fb_error(b, st)
        pid = b.get("post_id") or b["id"]
    else:
        data = {"message": text[:MAX_CHARS["facebook"]], "access_token": tok}
        if link:
            data["link"] = link
        st, b = _req("POST", f"{GRAPH}/{conn['account_id']}/feed", data=data)
        if st >= 400 or not b.get("id"):
            raise _fb_error(b, st)
        pid = b["id"]
    st, pb = _req("GET", f"{GRAPH}/{pid}", params={"fields": "permalink_url", "access_token": tok})
    return pb.get("permalink_url") or f"https://www.facebook.com/{pid}"


def _ig_publish(conn, text: str, image_url: str) -> str:
    if not image_url:
        raise PublishError("Instagram ต้องมีรูป — สร้างการ์ดรูปไม่สำเร็จ")
    tok = wp_client.decrypt(conn["token_enc"])
    ig = conn["account_id"]
    st, b = _req("POST", f"{GRAPH}/{ig}/media", data={"image_url": image_url, "caption": text[:MAX_CHARS["instagram"]], "access_token": tok})
    if st >= 400 or not b.get("id"):
        raise _fb_error(b, st)
    cid = b["id"]
    for _ in range(5):                                 # รอ Instagram ดึงรูปเสร็จ (ปกติไม่กี่วินาที)
        st, sb = _req("GET", f"{GRAPH}/{cid}", params={"fields": "status_code", "access_token": tok})
        if sb.get("status_code") in (None, "FINISHED"):
            break
        if sb.get("status_code") == "ERROR":
            raise PublishError("Instagram ดึงรูปไม่ได้")
        time.sleep(PUBLISH_WAIT)
    st, b = _req("POST", f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": tok})
    if st >= 400 or not b.get("id"):
        raise _fb_error(b, st)
    st, pb = _req("GET", f"{GRAPH}/{b['id']}", params={"fields": "permalink", "access_token": tok})
    return pb.get("permalink") or "https://www.instagram.com/"


PUBLISH_WAIT = 3


def _gbp_publish(conn, text: str, link: str | None, image_url: str | None = None) -> str:
    access = _g_access(wp_client.decrypt(conn["token_enc"]))
    acc = json.loads(conn["extra"] or "{}").get("account") or ""
    loc = conn["account_id"]                           # locations/123
    body = {"languageCode": "th", "summary": text[:MAX_CHARS["gbp"]], "topicType": "STANDARD"}
    if link:
        body["callToAction"] = {"actionType": "LEARN_MORE", "url": link}
    if image_url:
        body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": image_url}]
    st, b = _req("POST", f"{G_V4}/{acc}/{loc}/localPosts", json=body, headers={"Authorization": f"Bearer {access}"})
    if st in (401, 403):
        raise AuthError(((b.get("error") or {}).get("message") or f"Google HTTP {st}")[:200])
    if st >= 400 or not b.get("name"):
        raise PublishError(((b.get("error") or {}).get("message") or f"Google HTTP {st}")[:200])
    return b.get("searchUrl") or "https://www.google.com/maps"


def ensure_image(post, brand, required: bool = False) -> str:
    """การ์ดรูปตามชุดแบรนด์ (brand_kit) · ทำครั้งเดียวแล้วเก็บ URL ไว้
    required=False (Facebook/GBP): ทำไม่ได้ = คืน "" แล้วโพสต์แบบไม่มีรูป · required=True (Instagram): ทำไม่ได้ = ส่งต่อ error"""
    if post["image_url"]:
        return post["image_url"]
    from . import post_studio, site_url, brand_kit
    try:
        png, _tpl = brand_kit.render_card(brand, post)
        url = post_studio.save_card(f"offsite-{post['id']}-{secrets.token_hex(4)}", png, site_url.base())
    except Exception:
        if required:
            raise
        return ""
    db.set_offsite_image(post["id"], url)
    return url


def publish(post, brand) -> str:
    """โพสต์หนึ่งชิ้นทางช่องทางของโพสต์นั้น · คืน URL โพสต์ · AuthError / PublishError เมื่อไม่สำเร็จ"""
    conn = db.get_brand_channel(brand["id"], post["channel"])
    if not conn:
        raise PublishError(f"ยังไม่ได้เชื่อม {CHANNELS.get(post['channel'], post['channel'])}")
    if conn["status"] != "active":
        raise AuthError(f"การเชื่อม {CHANNELS.get(post['channel'], post['channel'])} หมดอายุ — เชื่อมใหม่")
    auto = post["approved_by"] == "auto"                 # ระบบอนุมัติเอง = ต้องได้ภาพที่คนอนุมัติ ทำภาพไม่ได้ให้หยุดรอคน
    if post["channel"] == "facebook":
        return _fb_publish(conn, post["text"], post["link"], ensure_image(post, brand, required=auto))
    if post["channel"] == "instagram":
        return _ig_publish(conn, post["text"], ensure_image(post, brand, required=True))
    if post["channel"] == "gbp":
        return _gbp_publish(conn, post["text"], post["link"], ensure_image(post, brand, required=auto))
    raise PublishError("ช่องทางนี้ยังโพสต์อัตโนมัติไม่ได้")


def publish_due(now: _dt.datetime | None = None, limit: int = 10) -> dict:
    """โพสต์ที่อนุมัติแล้วและถึงเวลา · เรียกจากลูปทุกนาที · คืนจำนวนที่โพสต์ได้/ไม่ได้"""
    from . import post_auto
    now = now or _dt.datetime.now()
    done = failed = 0
    for post in db.due_approved_posts(now.isoformat(timespec="seconds"), limit):
        brand = db.get_brand(post["brand_id"])
        if not brand:
            continue
        label = CHANNELS.get(post["channel"], post["channel"])
        conn = db.get_brand_channel(brand["id"], post["channel"])
        was_on = bool(conn) and conn["status"] == "active"
        try:
            if why := post_auto.before_publish(brand, post):
                post_auto.stop(brand, post, why)
                continue
            url = publish(db.get_offsite_post(post["id"]), brand)
        except AuthError as e:
            db.set_brand_channel_status(brand["id"], post["channel"], "expired", str(e)[:300])
            db.unapprove_offsite_post(post["id"], f"การเชื่อม {label} ใช้ไม่ได้แล้ว — เชื่อมใหม่แล้วอนุมัติอีกครั้ง")
            db.add_notification(brand["tenant_id"], f"⚠️ {brand['name']}: การเชื่อม {label} หมดอายุ ระบบยังไม่ได้โพสต์ — กดเชื่อมใหม่",
                                f"/brands/{brand['id']}/channels", "offsite")
            if was_on:                                       # เพิ่งหลุดครั้งนี้ → บอกลูกค้าครั้งเดียว ไม่ใช่ทุกโพสต์ที่ค้าง
                try:
                    from . import connect_link
                    connect_link.channel_expired(brand, label)
                except Exception as x:
                    print(f"social · แจ้งลูกค้าให้เชื่อมใหม่ แบรนด์ {brand['id']} ล้ม: {type(x).__name__}")
            failed += 1
            continue
        except Exception as e:
            db.unapprove_offsite_post(post["id"], f"โพสต์ทาง {label} ไม่สำเร็จ: {str(e)[:200]}")
            db.add_notification(brand["tenant_id"], f"⚠️ {brand['name']}: โพสต์ทาง {label} ไม่สำเร็จ ดูรายละเอียดแล้วอนุมัติใหม่",
                                f"/brands/{brand['id']}/offsite#p{post['id']}", "offsite")
            failed += 1
            continue
        db.set_offsite_post(post["id"], "posted", url)
        db.add_notification(brand["tenant_id"], f"✅ {brand['name']}: โพสต์ทาง {label} แล้ว", url, "offsite")
        done += 1
    return {"posted": done, "failed": failed}


# ---------- เธรดโพสต์ (ไม่ขึ้นกับ GEO_AUTORUN) ----------
PUBLISH_EVERY = 60
LEASE = "social_publish"
_PUB_STARTED = False


def publish_tick() -> dict | None:
    """หนึ่งรอบของเธรดโพสต์ · ยังไม่ตั้งแอป Meta/Google = ไม่ทำอะไร · โปรเซสอื่นถือ lease อยู่ = ข้ามรอบ (กันโพสต์ซ้ำ)"""
    a = available()
    if not (a["meta"] or a["google"]):
        return None
    from . import scheduler_lease
    if not scheduler_lease.acquire(LEASE):
        return None
    from . import post_auto
    try:
        post_auto.sweep()
    except Exception as e:                               # ตรวจล้ม = ไม่อนุมัติเพิ่ม แต่โพสต์ที่คนอนุมัติแล้วต้องออกตามเวลา
        print(f"post-auto · ล้ม: {type(e).__name__}")
    return publish_due()


def start_publisher() -> bool:
    """เริ่มเธรด social-publish ตอนแอปเปิด · ปิดได้ด้วย GEO_SOCIAL_PUBLISH=0 · รอบแรกหลังเปิดแอป 1 นาที"""
    global _PUB_STARTED
    if _PUB_STARTED or os.getenv("GEO_SOCIAL_PUBLISH", "1").strip().lower() in ("0", "false", "no", "off"):
        return False

    def loop():
        while True:
            time.sleep(PUBLISH_EVERY)
            try:
                publish_tick()
            except Exception as e:
                print(f"social-publish · ล้ม: {type(e).__name__}")

    _PUB_STARTED = True
    threading.Thread(target=loop, daemon=True, name="social-publish").start()
    return True
