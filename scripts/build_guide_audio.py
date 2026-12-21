"""สร้างเสียงพากษ์คู่มือ (app/guide.py) เป็น MP3 ใน app/static/guide/audio/ — รันบนเครื่องนักพัฒนา ไม่ใช่ตอนแอปทำงาน

ต้องมี: pip install edge-tts (ไม่อยู่ใน requirements ของแอป) และ ffmpeg/ffprobe ใน PATH
ใช้:  python scripts/build_guide_audio.py           # สร้างเฉพาะประโยคที่ยังไม่มีไฟล์ แล้วลบไฟล์ที่ไม่ใช้แล้ว
      python scripts/build_guide_audio.py --check   # แค่บอกว่าขาดกี่ไฟล์ (exit 1 ถ้าขาด)
ชื่อไฟล์ = hash ของคำพูด+เสียง → แก้ข้อความในคู่มือแล้วรันใหม่ ได้ไฟล์ใหม่เฉพาะที่เปลี่ยน
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("guide", ROOT / "app" / "guide.py")   # โหลดตรง ไม่ผ่าน app/__init__ (ไม่ต้องมี env ของแอป)
guide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guide)

OUT = guide.AUDIO_DIR


def duration(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True, check=True)
    return round(float(r.stdout.strip()), 2)


async def make(text: str, dest: Path, sem: asyncio.Semaphore) -> None:
    import edge_tts
    async with sem:
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "raw.mp3"
            for attempt in range(10):
                try:
                    await edge_tts.Communicate(guide.speech(text), guide.VOICE, rate=guide.RATE).save(str(raw))
                    break
                except Exception as e:  # เน็ตสะดุด/บริการจำกัดความถี่ → รอนานขึ้นเรื่อยๆ แล้วลองใหม่
                    if attempt == 9:
                        raise
                    print("  retry:", str(e)[:80])
                    await asyncio.sleep(min(60, 3 * (attempt + 1)))
            # โมโน 40kbps พอสำหรับเสียงพูด · ตัดเงียบหัวท้ายเล็กน้อย
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-ac", "1", "-b:a", "40k", str(dest)], check=True)
    print("  ✓", dest.name, text[:50])


async def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    texts = list(dict.fromkeys(guide.all_texts()))
    want = {guide.audio_name(t): t for t in texts}
    missing = {n: t for n, t in want.items() if not (OUT / n).exists()}
    print(f"ประโยคทั้งหมด {len(want)} · ขาด {len(missing)}")
    if "--check" in sys.argv:
        return 1 if missing else 0
    sem = asyncio.Semaphore(3)
    res = await asyncio.gather(*(make(t, OUT / n, sem) for n, t in missing.items()), return_exceptions=True)
    bad = [r for r in res if isinstance(r, Exception)]
    for f in OUT.glob("*.mp3"):
        if f.name not in want and not bad:
            f.unlink()
            print("  ลบ", f.name)
    old = {}
    mf = OUT / "manifest.json"
    if mf.exists():
        old = json.loads(mf.read_text(encoding="utf-8"))
    man = {n: old.get(n) or duration(OUT / n) for n in sorted(want) if (OUT / n).exists()}   # ไฟล์ที่ยังไม่มี = ตัวเล่นเดินตามเวลา
    mf.write_text(json.dumps(man, ensure_ascii=False, indent=0), encoding="utf-8")
    if bad:   # รันใหม่จะทำต่อเฉพาะที่ยังขาด
        print(f"ล้ม {len(bad)} ประโยค (บริการเสียงจำกัดความถี่) — รันสคริปต์ซ้ำเพื่อทำต่อ")
        return 1
    print(f"เสร็จ · รวม {sum(man.values()) / 60:.1f} นาที")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
