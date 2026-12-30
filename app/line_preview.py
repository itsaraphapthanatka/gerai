"""วาดการ์ด Flex ของ LINE เป็น HTML ให้ดูในหลังบ้านก่อนส่ง (ใกล้เคียงของจริง ไม่ใช่ตัวเรนเดอร์ของ LINE)
รองรับเท่าที่ line_cards ใช้: bubble (header/hero/body/footer) · box · text · filler · separator · image"""
from __future__ import annotations
import html
import re

SIZES = {"xxs": 11, "xs": 13, "sm": 14, "md": 16, "lg": 19, "xl": 22, "xxl": 29, "3xl": 35, "4xl": 48, "5xl": 74}
GAPS = {"none": 0, "xs": 2, "sm": 4, "md": 8, "lg": 12, "xl": 16, "xxl": 20}
WIDTH = {"nano": 120, "micro": 160, "deca": 220, "hecto": 241, "kilo": 260, "mega": 300, "giga": 386}
PADS = {"paddingAll": "padding", "paddingTop": "padding-top", "paddingBottom": "padding-bottom", "paddingStart": "padding-left", "paddingEnd": "padding-right"}
JUSTIFY = {"flex-start": "flex-start", "center": "center", "flex-end": "flex-end", "space-between": "space-between"}


def _len(v) -> str:
    v = str(v)
    return f"{GAPS[v]}px" if v in GAPS else v if re.fullmatch(r"\d+(\.\d+)?(px|%)", v) else "0"


def _color(v) -> str:
    return v if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v)) else "#000000"


def _item(x: dict, parent: str, gap: str, first: bool) -> list[str]:
    """สไตล์ของชิ้นนี้ในกล่องแม่: flex + margin (margin ของตัวเองแทน spacing ของแม่)"""
    row = parent in ("horizontal", "baseline")
    flex = x.get("flex", 0 if not row or "width" in x or x["type"] == "separator" else 1)
    st = ["min-width:0", f"flex:{int(flex)} 1 0" if flex and row else f"flex:{int(flex)} 0 auto" if flex else "flex:none"]
    m = x.get("margin", gap)
    if m and not first:
        st.append(f"margin-{'left' if row else 'top'}:{_len(m)}")
    return st


def _node(x: dict, parent: str = "vertical", gap: str = "", first: bool = True) -> str:
    st, kind = _item(x, parent, gap, first), x["type"]
    if kind == "text":
        n = x.get("maxLines")
        st += [f"font-size:{SIZES.get(x.get('size', 'md'), 16)}px", f"color:{_color(x.get('color', '#000000'))}", f"text-align:{ {'end': 'right', 'center': 'center'}.get(x.get('align'), 'left')}", "line-height:1.4"]
        if x.get("weight") == "bold":
            st.append("font-weight:700")
        st.append("white-space:pre-wrap;overflow-wrap:anywhere" if x.get("wrap") else "white-space:nowrap;overflow:hidden;text-overflow:ellipsis")
        if n:
            st.append(f"display:-webkit-box;-webkit-line-clamp:{int(n)};-webkit-box-orient:vertical;overflow:hidden")
        return f"<div style=\"{';'.join(st)}\">{html.escape(x['text'])}</div>"
    if kind == "separator":
        return f"<div style=\"{';'.join(st)};height:1px;background:{_color(x.get('color', '#DDDDDD'))}\"></div>"
    if kind == "filler":
        return f"<div style=\"{';'.join(st)};flex:1\"></div>"
    if kind == "image":
        return _image(x)
    lay = x["layout"]
    st += ["display:flex", "box-sizing:border-box", f"flex-direction:{'column' if lay == 'vertical' else 'row'}"]
    if lay == "baseline":
        st.append("align-items:baseline")
    elif x.get("alignItems"):
        st.append(f"align-items:{JUSTIFY.get(x['alignItems'], 'stretch')}")
    if x.get("justifyContent"):
        st.append(f"justify-content:{JUSTIFY.get(x['justifyContent'], 'flex-start')}")
    st += [f"{css}:{_len(x[k])}" for k, css in PADS.items() if k in x]
    st += [f"{k}:{_len(x[k])}" for k in ("width", "height") if k in x]
    if "backgroundColor" in x:
        st.append(f"background:{_color(x['backgroundColor'])}")
    if "cornerRadius" in x:
        st.append(f"border-radius:{_len(x['cornerRadius'])};overflow:hidden")
    if "borderWidth" in x:
        st.append(f"border:{_len(x['borderWidth'])} solid {_color(x.get('borderColor', '#DDDDDD'))}")
    inner = "".join(_node(c, lay, x.get("spacing", ""), i == 0) for i, c in enumerate(x["contents"]))
    return f"<div style=\"{';'.join(st)}\">{inner}</div>"


def _image(x: dict) -> str:
    w, _, h = str(x.get("aspectRatio", "1:1")).partition(":")
    src = re.sub(r"^https://[^/]+(?=/static/|/q/)", "", x["url"])                     # ภาพของเราเอง → โหลดจากเครื่องนี้
    return f"<img src=\"{html.escape(src)}\" alt=\"\" style=\"display:block;width:100%;aspect-ratio:{int(w)}/{int(h or 1)};object-fit:cover\">"


def render(message: dict) -> str:
    b = message["contents"]
    parts = "".join(_image(b[k]) if k == "hero" and b[k]["type"] == "image" else _node(b[k]) for k in ("header", "hero", "body", "footer") if b.get(k))
    return f"<div class=\"flex-card\" style=\"width:{WIDTH.get(b.get('size', 'mega'), 300)}px;max-width:100%;background:#fff;border-radius:16px;overflow:hidden\">{parts}</div>"
