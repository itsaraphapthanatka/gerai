"""ผู้ช่วยตรวจภาพในคลังภาพแบรนด์: ให้โมเดลเทียบภาพที่สร้างกับรูปจริง แล้วชี้จุดที่ต่าง

เป็นแค่ตัวช่วยชี้จุด ไม่อนุมัติและไม่ตัดภาพทิ้งเอง — คนยังต้องเทียบกับรูปจริงก่อนอนุมัติเสมอ
ตรวจไม่สำเร็จ = ไม่มีผล (ไม่ใช่ "ผ่าน") · ค่าใช้จ่ายรวมในวงเงินภาพของแบรนด์
"""
from __future__ import annotations

import base64
import io
import json
import os

MODEL = os.getenv("ART_CHECK_MODEL", "gpt-6.2-sol")
PRICE_IN, PRICE_OUT = 2.00, 10.00                       # ดอลลาร์ต่อล้านโทเคน
POST = None                                             # เทสต์แทนการยิงเน็ต: f(body) -> (status, json)
EST_USD = 0.015                                         # กันเงินต่อภาพ (ลองจริง ~0.005–0.011)
SIDE = 1400                                             # ย่อด้านยาวก่อนส่ง (ตัวหนังสือบนฉลากยังอ่านออก)

# หัวข้อที่ตรวจ → ข้อความเตือน (แปลตอนแสดง)
POINTS = {
    "shape": "รูปทรงหรือส่วนประกอบไม่ตรงรูปจริง",
    "text": "ตัวหนังสือ ฉลาก หรือโลโก้ไม่ตรงรูปจริง",
    "color": "สีของตัวแบบไม่ตรงรูปจริง",
    "count": "จำนวนชิ้นหรือจำนวนส่วนไม่ตรงรูปจริง",
    "extra": "มีตัวหนังสือ โลโก้ หรือสิ่งผิดรูปที่ไม่ควรมี",
}
_V = {"type": "string", "enum": ["ok", "different", "unsure"]}
_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["seen", *POINTS, "note_th"],
           "properties": {"seen": {"type": "string"}, **{k: _V for k in POINTS}, "note_th": {"type": "string"}}}

_PAIR = """You check advertising images for a brand before a person approves them. Image 1 is the real photo. Image 2 is an AI-made advertising image that must show the SAME {what}.

First, in "seen", list the concrete features you compare in both images: outline, parts, openings, caps, doors, windows, roof, every readable word on labels or signs, main colours, and how many of each part. Keep it under 90 words. Count parts separately in each image.

Then judge each point on image 2 against image 1:
- shape: outline, proportions or main parts were added, removed, moved or redesigned. Number of small fittings belongs to count, not shape.
- text: words, label layout or logo on the subject changed, are misspelled, mirrored, or became gibberish. Text too small to read in both images is ok. Text that was on image 1 as an overlaid watermark does not count.
- color: the subject's own colours or materials changed. A mild warm or cool tint from the new lighting is ok. A hue that no longer reads as the same colour, such as a cream liquid turned blue or a grey wall turned green, is different even when the whole scene has that tint. Check body, cap, contents and label separately.
- count: the number of items, or of repeated parts such as doors, windows or pieces, differs for the part of the subject visible in both. Small fittings such as lamps, vents, screws or panels shrink with distance: look again at the far end of the row in image 1, and call it different only when you are certain of both totals. A miscount of one in a row of small fittings is ok.
- extra: image 2 has added text, logos or watermarks, a second copy of the subject, or malformed people, hands or objects.

Allowed and NOT a difference: new background, new lighting, time of day, props and people around the subject, a smaller or larger subject, a slightly different camera distance, a plinth or base under it, and objects removed from the surroundings.
Use "different" only when you can name the specific thing. Use "unsure" when it is hidden or too small to tell.
note_th: one short Thai sentence naming exactly what differs and where, for a shop owner. Empty string when every point is ok."""
_ALONE = """You check an AI-made background image for a brand's advertising before a person approves it. Text will be placed on it later, so it must contain no text, letters, logos, watermarks or product packaging with labels, and nothing malformed such as broken hands, impossible objects or obvious rendering errors.

In "seen", describe the image in under 40 words. Set shape, text, color and count to "ok". Set extra to "different" if any of those problems is present, otherwise "ok".
note_th: one short Thai sentence naming the problem and where. Empty string when there is none."""


def _img(path, im=None) -> dict:
    from PIL import Image
    im = (im or Image.open(path)).convert("RGB")
    im.thumbnail((SIDE, SIDE))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode(), "detail": "high"}


def _call(body: dict, key: str) -> tuple[int, dict]:
    if POST:
        return POST(body)
    import httpx
    r = httpx.post("https://api.openai.com/v1/responses", json=body, headers={"Authorization": f"Bearer {key}"}, timeout=120)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def _text(data: dict) -> str:
    return "".join(c.get("text") or "" for o in data.get("output") or [] if o.get("type") == "message" for c in o.get("content") or [] if c.get("type") == "output_text")


def compare(key: str, made, source=None, subject: str = "product") -> tuple[dict | None, float]:
    """(ผล {หัวข้อ: ok|different|unsure, note}, ดอลลาร์) · ผล None = ตรวจไม่สำเร็จ"""
    what = "building or place" if subject == "place" else "product"
    parts = [{"type": "input_text", "text": _PAIR.format(what=what) if source else _ALONE}]
    parts += [_img(source), _img(made)] if source else [_img(made)]
    status, data = _call({"model": MODEL, "input": [{"role": "user", "content": parts}], "reasoning": {"effort": "low"}, "max_output_tokens": 3000, "store": False,
                          "text": {"format": {"type": "json_schema", "name": "art_check", "strict": True, "schema": _SCHEMA}}}, key)
    u = data.get("usage") or {}
    cost = round(((u.get("input_tokens") or 0) * PRICE_IN + (u.get("output_tokens") or 0) * PRICE_OUT) / 1e6, 4)
    if status != 200:
        return None, cost
    try:
        d = json.loads(_text(data))
        out = {k: d[k] if d[k] in ("ok", "different", "unsure") else "unsure" for k in POINTS}
    except (ValueError, KeyError, TypeError):
        return None, cost
    return {**out, "note": str(d.get("note_th") or "").strip()[:240]}, cost


def view(raw: str | None) -> dict | None:
    """ผลสำหรับหน้าเว็บ {state: ok|look|unsure, points: [ข้อความ], note} · None = ยังไม่ได้ตรวจ"""
    try:
        d = json.loads(raw or "")
        diff = [POINTS[k] for k in POINTS if d[k] == "different"]
        odd = any(d[k] == "unsure" for k in POINTS)
    except (ValueError, KeyError, TypeError):
        return None
    return {"state": "look" if diff else "unsure" if odd else "ok", "points": diff, "note": d.get("note") or "" if diff or odd else ""}
