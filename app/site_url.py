"""โดเมนหลักของระบบ — ที่เดียวที่ทุกส่วนใช้สร้างลิงก์ (ลิงก์ตัวแทน ใบเสนอราคา อีเมล LINE รายงาน)

ลำดับ: ค่าที่เจ้าของตั้งในหลังบ้าน (settings.public_base_url) > env PUBLIC_BASE_URL > env GEO_BASE_URL > ค่าเริ่มต้น
เปลี่ยนโดเมนได้จากหน้าเว็บ ไม่ต้องเข้าเซิร์ฟเวอร์ · โดเมนเดิมตาม env จะพาคนที่เปิดหน้าเว็บ (GET) ไปโดเมนใหม่อัตโนมัติ
"""
import os
import re
import time
from urllib.parse import urlparse

DEFAULT = "https://geo.appreview.cloud"
KEY = "public_base_url"
_cache = {"at": 0.0, "val": None}
TTL = 5.0                                   # วินาที · หน้าเดียวสร้างลิงก์หลายสิบครั้ง ไม่ต้องถามฐานข้อมูลทุกครั้ง
# เส้นทางที่เว็บลูกค้า/ระบบภายนอกเรียกข้ามโดเมน — ห้ามพาไปโดเมนใหม่ (ตัวเชื่อมบนเว็บลูกค้า ปลั๊กอิน webhook สุขภาพเซิร์ฟเวอร์)
NO_REDIRECT = ("/e/", "/api/", "/plugin/", "/healthz", "/line/", "/stripe/", "/inbox/")
_HOST_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")
# โดเมนที่ย้ายแล้ว (เจ้าของสั่ง 18 ธ.ค. 2026): เซิร์ฟเวอร์ที่ env ยังเป็นโดเมนเดิม → ใช้โดเมนใหม่ทันทีโดยไม่ต้องตั้งในหลังบ้าน
# ค่าที่ตั้งในหลังบ้านยังชนะเสมอ · เว็บจริง (geo.appreview.cloud) ไม่อยู่ในรายการนี้ จึงไม่ถูกแตะ
MOVED = {"sandbox-geo.appreview.cloud": "https://jerai.net"}


def env_base() -> str:
    return (os.getenv("PUBLIC_BASE_URL") or os.getenv("GEO_BASE_URL") or DEFAULT).strip().rstrip("/")


def saved() -> str:
    """ค่าที่ตั้งในหลังบ้าน (ว่าง = ใช้ env)"""
    now = time.monotonic()
    if _cache["val"] is not None and now - _cache["at"] < TTL:
        return _cache["val"]
    try:
        from . import db
        v = (db.get_setting(KEY) or "").strip().rstrip("/")
    except Exception:
        v = ""
    _cache.update(at=now, val=v)
    return v


def canonical() -> str:
    """โดเมนใหม่ที่ตั้งใจใช้ (หลังบ้าน > รายการย้ายโดเมน) · ว่าง = ยังไม่ย้าย ใช้ env"""
    return saved() or MOVED.get(host_of(env_base()), "")


def base() -> str:
    return canonical() or env_base()


def host_of(url: str) -> str:
    return (urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()


def normalize(raw: str) -> tuple[str, str]:
    """ค่าที่เจ้าของพิมพ์ → (https://host, ข้อผิดพลาด) · รับได้ทั้ง jerai.net, https://jerai.net/ · ไม่รับ path"""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    p = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (p.hostname or "").lower()
    if p.scheme not in ("https", "http") or not _HOST_RE.match(host) or (p.path not in ("", "/")) or p.query:
        return "", "ใส่แค่ชื่อโดเมน เช่น jerai.net"
    if p.scheme == "http" and host not in ("localhost",):
        p = p._replace(scheme="https")
    port = f":{p.port}" if p.port else ""
    return f"{p.scheme}://{host}{port}", ""


def save(raw: str) -> str:
    from . import db
    val, err = normalize(raw)
    if err:
        return err
    db.set_setting(KEY, val)
    _cache.update(at=0.0, val=None)
    return f"ตั้งโดเมนหลักเป็น {val} แล้ว · ลิงก์ใหม่ทั้งหมดใช้โดเมนนี้ และโดเมนเดิมจะพามาที่นี่" if val else f"ล้างค่าแล้ว · ใช้โดเมน {base()}"


def old_hosts() -> set[str]:
    """โดเมนเดิมที่ควรพาไปโดเมนใหม่ = โดเมนตาม env ของเซิร์ฟเวอร์ (ถ้าต่างจากโดเมนหลักที่ตั้งไว้)
    ไม่แตะโดเมนอื่น เพราะเว็บลูกค้าที่ต่อตัวเชื่อมอาจส่ง Host เป็นโดเมนของเขาเอง"""
    new = canonical()
    if not new:
        return set()
    hosts = {host_of(env_base())}
    nh = host_of(new)                                 # www.<โดเมนใหม่> ↔ <โดเมนใหม่> ให้เหลือชื่อเดียว
    hosts.add(nh[4:] if nh.startswith("www.") else f"www.{nh}")
    for extra in (os.getenv("GEO_OLD_HOSTS") or "").split(","):
        if extra.strip():
            hosts.add(host_of(extra.strip()))
    hosts.discard(host_of(new))
    hosts.discard("")
    return hosts


def redirect_for(method: str, host: str, path: str, query: str) -> str | None:
    """URL ปลายทางถ้าคำขอนี้ควรพาไปโดเมนใหม่ ไม่งั้น None"""
    if method not in ("GET", "HEAD") or any(path.startswith(p) for p in NO_REDIRECT):
        return None
    h = (host or "").split(":")[0].lower()
    if not h or h not in old_hosts():
        return None
    return base() + path + (f"?{query}" if query else "")
