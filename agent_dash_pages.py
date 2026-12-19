"""ตัวช่วยเทสต์: แดชบอร์ดตัวแทนแยกเป็นหลายหน้าแล้ว (เมนู CRM รอบ 2) — รวมข้อความทุกหน้า + หน้าดีลทุกใบ ไว้เช็กว่ามี/ไม่มีอะไรในแดชบอร์ด"""
import re

TABS = ("", "/find", "/deals", "/meet", "/money", "/page", "/settings", "/academy", "/team")


def dash_all(client, token: str) -> str:
    """token หรือ "/agent/<token>" ก็ได้"""
    base = token if token.startswith("/agent/") else f"/agent/{token}"
    out = [client.get(f"{base}{t}").text for t in TABS]
    for lid in sorted(set(re.findall(rf'{re.escape(base)}/lead/(\d+)"', out[2])), key=int):
        out.append(client.get(f"{base}/lead/{lid}").text)
    return "\n".join(out)
