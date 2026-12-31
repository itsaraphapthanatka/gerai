"""สร้างรูปเมนูล่าง LINE (app/static/line/menu_*.png) จาก app/line_menu.MENUS ด้วย Chrome แบบไม่เปิดหน้าต่าง
ใช้: python scripts/build_line_menus.py [ที่อยู่ chrome]   · ต้องต่อเน็ต (ฟอนต์ IBM Plex Sans Thai) · แก้ชื่อปุ่มแล้วต้องรันใหม่ทุกครั้ง"""
import html, io, json, os, pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.pop("DATABASE_URL", None)
os.environ["GEO_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="geo-menus-"), "x.db")      # ไม่แตะฐานข้อมูลจริง
from PIL import Image
from app import line_menu as M

CHROME = sys.argv[1] if len(sys.argv) > 1 else r"C:\Program Files\Google\Chrome\Application\chrome.exe"
# สีหลักของแต่ละบทบาท: (ช่องเด่น, ไอคอน, พื้นไอคอน) ชุดเดียวกับการ์ด LINE (line_cards.TONES)
TONE = {"guest": ("#D63C14", "#D63C14", "#FFF0EA"), "lead": ("#D63C14", "#D63C14", "#FFF0EA"), "customer": ("#14734A", "#14734A", "#E8F6EE"),
        "agent": ("#1F5FBF", "#1F5FBF", "#EAF2FD"), "team": ("#7A3E9D", "#7A3E9D", "#F5ECFA"), "staff": ("#1C1512", "#1C1512", "#EFE8E2")}
ICON = {
    "search": '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.500 5.500"/>',
    "report": '<path d="M6 3.500h9l3.500 3.500v13.500H6z"/><path d="M9.500 16.500v-3M12.300 16.500v-6M15 16.500v-4.500"/>',
    "tag": '<path d="M12.500 3.500h7.500v7.500l-9 9-7.500-7.500z"/><circle cx="16.300" cy="7.700" r="1.200"/>',
    "chat": '<path d="M4 5h16v11.500h-8.500L7 20.500v-4H4z"/><path d="M8.500 9.500h7M8.500 12.500h4.500"/>',
    "door": '<path d="M13.500 4H19v16h-5.500"/><path d="M4.500 12h10M11 8.500l3.500 3.500-3.500 3.500"/>',
    "steps": '<circle cx="6" cy="6" r="2.200"/><circle cx="18" cy="12" r="2.200"/><circle cx="6" cy="18" r="2.200"/><path d="M8.200 6.800l7.600 4.200M15.800 13l-7.600 4.200"/>',
    "calendar": '<path d="M4 6h16v14H4zM4 10.500h16M8.500 3.500v4M15.500 3.500v4"/><path d="M9 15.200l2.200 2 3.800-3.800"/>',
    "mute": '<path d="M6.500 16.500V11a5.500 5.500 0 0 1 9-4.200M17.500 11v5.500H7.500M10 19.500a2.200 2.200 0 0 0 4 0M4 20L20 4"/>',
    "pen": '<path d="M4.500 19.500l1-4.500L16 4.500l3.500 3.500L9 18.500z"/><path d="M13.500 7l3.500 3.500M13 20h7"/>',
    "bill": '<path d="M6 3.500h12v17l-3-2-3 2-3-2-3 2z"/><path d="M9 8.500h6M9 12.500h6"/>',
    "link": '<path d="M10 14.500l4.500-5M9 8.500l1.800-2a4 4 0 0 1 6 5.300L15 14M9 10l-1.800 2a4 4 0 0 0 6 5.300l1.800-2"/>',
    "grid": '<path d="M4 4h7v9H4zM13 4h7v5h-7zM13 11h7v9h-7zM4 15h7v5H4z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 3v2.500M12 18.500V21M3 12h2.500M18.500 12H21M5.600 5.600l1.800 1.800M16.600 16.600l1.800 1.800M18.400 5.600l-1.800 1.800M7.400 16.600l-1.800 1.800"/>',
    "people": '<circle cx="9" cy="8.500" r="3.200"/><path d="M3.500 19.500c0-3.300 2.500-5.300 5.500-5.300s5.500 2 5.500 5.300M16 5.600a3 3 0 0 1 0 5.800M17.500 14.600c2 .7 3 2.500 3 4.900"/>',
    "coin": '<circle cx="12" cy="12" r="8.200"/><path d="M9.800 16.300V7.700h2.900a2.100 2.100 0 0 1 0 4.300H9.800h3.200a2.150 2.150 0 0 1 0 4.300zM11.500 6v12"/>',
    "book": '<path d="M12 6.500C10 5 7 4.500 4 4.800v13.500c3-.3 6 .2 8 1.700 2-1.500 5-2 8-1.700V4.800c-3-.3-6 .2-8 1.700zM12 6.500V20"/>',
    "team": '<circle cx="12" cy="7" r="3"/><circle cx="5.500" cy="10" r="2.200"/><circle cx="18.500" cy="10" r="2.200"/><path d="M7.500 19.500c0-3 2-5 4.500-5s4.500 2 4.500 5M2.500 18c0-2.300 1.200-3.800 3.500-3.800M21.500 18c0-2.300-1.200-3.800-3.500-3.800"/>',
}

SWAP = '<path d="M4 8.500h15M15.500 5l3.500 3.500-3.500 3.500M20 15.500H5M8.500 12L5 15.500 8.500 19"/>'
TAB_CSS = f"""body{{grid-template-rows:{M.TAB_H - 36}px 1fr 1fr}}i{{width:216px;height:216px;margin-bottom:28px}}svg{{width:124px;height:124px}}
.t{{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:14px;background:#fff;border-radius:128px;padding:14px;color:#1C1512}}
.t div{{border-radius:114px;display:flex;align-items:center;justify-content:center;gap:28px}}.t b{{font-size:98px}}.t svg{{width:104px;height:104px;stroke-width:2}}"""


def page(key: str) -> str:
    main, fg, tint = TONE[M.TABS.get(key, key)]
    tab = key in M.TABS
    cells = "".join(f'<div class="c{" on" if i == 0 else ""}"><i><svg viewBox="0 0 24 24">{ICON[ic]}</svg></i><b>{html.escape(lb)}</b><s>{html.escape(sub)}</s></div>'
                    for i, (lb, sub, ic, *_) in enumerate(M.spec(key)["items"]))
    if tab:                                              # แถบสลับ: ด้านที่เปิดอยู่ = แถบทึบ · อีกด้าน = ปุ่มขาวมีลูกศรสลับ
        cells = '<div class="t">' + "".join(f'<div class="on"><b>{n}</b></div>' if s == M.side(key) else f'<div><svg viewBox="0 0 24 24">{SWAP}</svg><b>{n}</b></div>' for s, n in M.SIDES) + "</div>" + cells
    return f"""<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Thai:wght@400;600&display=block">
<style>*{{box-sizing:border-box;margin:0}}html,body{{width:{M.W}px;height:{M.H}px;overflow:hidden}}
body{{background:#F3E9E1;font-family:"IBM Plex Sans Thai",sans-serif;display:grid;grid-template:repeat(2,1fr)/repeat(3,1fr);gap:24px;padding:24px}}
.c{{background:#fff;border-radius:56px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;color:#1C1512}}
i{{width:264px;height:264px;border-radius:50%;background:{tint};display:grid;place-items:center;margin-bottom:44px}}
svg{{width:148px;height:148px;fill:none;stroke:{fg};stroke-width:1.700;stroke-linecap:round;stroke-linejoin:round}}
b{{font-size:106px;font-weight:600;line-height:1.35;white-space:nowrap}}s{{text-decoration:none;font-size:70px;line-height:1.45;color:#5E5249;white-space:nowrap}}
.on{{background:{main};color:#fff}}.on s{{color:rgba(255,255,255,.92)}}.on i{{background:rgba(255,255,255,.18)}}.on svg{{stroke:#fff}}
{TAB_CSS if tab else ""}</style>{cells}"""


def main() -> None:
    tmp, signs = pathlib.Path(tempfile.mkdtemp(prefix="line-menu-")), {}
    for key in (*M.ROLES, *M.TABS):
        src, out = tmp / f"{key}.html", tmp / f"{key}.png"
        src.write_text(page(key), encoding="utf-8")
        subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp / 'prof'}", f"--window-size={M.W},{M.H}",
                        "--virtual-time-budget=8000", f"--screenshot={out}", src.as_uri()], check=True, capture_output=True, timeout=90)
        im = Image.open(out).convert("RGB")
        assert im.size == (M.W, M.H), im.size
        buf = io.BytesIO()
        im.quantize(128, dither=Image.Dither.NONE).save(buf, "PNG", optimize=True)
        assert len(buf.getvalue()) < 1_000_000, (key, len(buf.getvalue()))
        (M.IMG / f"menu_{key}.png").write_bytes(buf.getvalue())
        signs[key] = M.art_sign(key)
        print(key, len(buf.getvalue()) // 1024, "KB")
    (M.IMG / "menu_signs.json").write_text(json.dumps(signs, indent=1) + "\n", encoding="utf-8")


main()
