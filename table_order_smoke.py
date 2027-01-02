"""ลำดับตารางใน db._tables(): ทุกตารางต้องถูกสร้างหลังตารางที่มันอ้างถึง (REFERENCES / CREATE INDEX ... ON)

SQLite ยอมให้ REFERENCES ตารางที่ยังไม่มี แต่ Postgres ไม่ยอม → สเมอก์ทั้งชุด (SQLite) ผ่าน แต่เซิร์ฟเวอร์บูตไม่ขึ้นและ deploy ค้าง
(เคยเกิดกับ brand_partners / partner_actions ที่อยู่ก่อน partners) · เทสต์นี้ไม่ต้องมี Postgres
"""
import re

import app.db as db

CREATE = re.compile(r"\s*CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I)
REFS = re.compile(r"\bREFERENCES\s+(\w+)|\bCREATE\s+(?:UNIQUE\s+)?INDEX\b.*?\bON\s+(\w+)\s*\(|\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(\w+)", re.I | re.S)


def order_problems(stmts: list[str]) -> list[str]:
    made, out = set(), []
    for st in stmts:
        m = CREATE.match(st)
        own = m.group(1).lower() if m else None
        for g in REFS.findall(st):
            ref = next(x for x in g if x).lower()
            if ref != own and ref not in made:
                out.append(f"{own or re.sub(r'\s+', ' ', st)[:60]} → {ref} (ยังไม่ได้สร้าง)")
        if own:
            made.add(own)
    return out


# ตัวตรวจต้องจับลำดับผิดได้จริง
assert order_problems(["CREATE TABLE IF NOT EXISTS b (a_id INTEGER REFERENCES a(id))", "CREATE TABLE IF NOT EXISTS a (id INTEGER)"]) == ["b → a (ยังไม่ได้สร้าง)"]
assert order_problems(["CREATE INDEX IF NOT EXISTS ix ON a(id)", "CREATE TABLE IF NOT EXISTS a (id INTEGER)"])
assert order_problems(["CREATE TABLE IF NOT EXISTS a (id INTEGER, p INTEGER REFERENCES a(id))"]) == []      # อ้างตัวเองได้

stmts = db._tables()
assert len(stmts) > 30 and any(CREATE.match(s) and CREATE.match(s).group(1) == "partners" for s in stmts)
bad = order_problems(stmts)
assert not bad, "ตารางที่อ้างถึงตารางที่ยังไม่ได้สร้าง (Postgres จะบูตไม่ขึ้น):\n  " + "\n  ".join(bad)
print(f"{len(stmts)} statements: every table is created after the tables it references OK")
print("table_order_smoke OK")
