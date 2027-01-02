# เจอ.AI — GEO Platform

แพลตฟอร์มทำ **GEO/AEO** (ทำให้แบรนด์ถูกค้นเจอ/ถูกอ้างอิงบน AI Search — ChatGPT, Gemini, Perplexity, Google AI) ครบวงจร:

> **คำเรียกบริการ (กติกา)** — ทุกที่ที่ลูกค้าหรือตัวแทนเห็น (หน้าเว็บ รายงาน ใบเสนอราคา บิล อีเมล Stripe ปลั๊กอิน WP วิดีโออบรม) ใช้คำว่า **"AI SEO"** คำเดียว และชื่อสินค้าคือ **"AI SEO Setup"**
> · **GEO** (ทำให้ AI หยิบชื่อไปแนะนำ) และ **AEO** (ทำให้เว็บเป็นคำตอบตรงคำถาม) เป็นศัพท์เทคนิค ใช้ได้ในโค้ด ตัวแปร `GEO_*` เส้นทาง `/geo` หน้าแอดมิน และ prompt ภายใน
> · ถ้าต้องพูดถึง GEO/AEO กับลูกค้าหรือตัวแทน ให้อธิบายว่าเป็นส่วนหนึ่งของ AI SEO เสมอ (ตัวอย่าง: คำอธิบายในรายงานตรวจ `mk/report.html` และตอน 2 "ศัพท์ 10 คำ" ของวิดีโออบรม)

```
1) Monitor    วัด Share of Voice (SoV) — แบรนด์โผล่ในผลค้นกี่คำถาม + ใครครองพื้นที่
2) Generate   สร้างคอนเทนต์ ไทย/อังกฤษ + Schema JSON-LD + meta จากคำถามที่ SoV ต่ำ
3) Publish    ส่งเข้าเว็บลูกค้า — WP REST (บทความ) หรือ Connector plugin (บทความ+schema+meta)
              + ชุดติดตั้ง on-site: llms.txt / robots (AI-bot) / schema องค์กร / geo-sitemap.xml
4) Measure    รัน Monitor ซ้ำ → หน้า Progress เทียบ SoV ก่อน/หลัง (พิสูจน์ผลเป็นตัวเลข)
```

## Stack
- Python 3.13 + FastAPI + SQLite (เริ่มเร็ว ไม่ต้องตั้ง DB; ย้าย Postgres ภายหลังแก้แค่ `app/db.py`)
- ค้นเว็บแบบเลือก backend ได้: `ddgs` (ฟรี) / Brave / Serper
- (ออปชัน) LLM เขียนคอนเทนต์ผ่าน LiteLLM — ไม่มีคีย์ก็ใช้ template ได้
- venv **แยกของตัวเอง** (อย่าใช้ venv ของ hermes)

## ติดตั้ง & รัน (Windows + uv)
```powershell
cd "C:\GEO PLATFORM\geo-platform"
& "C:\Users\User\AppData\Local\hermes\bin\uv.exe" venv --python 3.13 .venv
& "C:\Users\User\AppData\Local\hermes\bin\uv.exe" pip install --python .venv\Scripts\python.exe -r requirements.txt
copy .env.example .env          # แก้ SESSION_SECRET (+ search/LLM ถ้าต้องการ)
# สร้างบัญชีผู้ดูแลคนแรก (รันซ้ำอีเมลเดิม = รีเซ็ตรหัสผ่าน)
.\.venv\Scripts\python.exe create_admin.py admin@geo.local "รหัสผ่านของคุณ" "Operator"
# รัน dev server (--reload-dir app ให้ hot-reload เฝ้าโฟลเดอร์ app เสมอ)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-dir app --port 8099
```
เปิด http://127.0.0.1:8099 → ล็อกอิน admin → เด้งเข้า **/admin** (god-view)

> ⚠️ ต้องใช้ **Python 3.13** — 3.14 ทำ jinja2/starlette stack นี้พัง

## บทบาทผู้ใช้
- **admin (operator)** — เห็นลูกค้าทุกราย + แบรนด์ทุกอัน, เปิด/รันของใครก็ได้, สร้างบัญชีลูกค้าที่ `/admin`
- **ลูกค้า (tenant)** — เห็นเฉพาะแบรนด์ของตัวเอง
- **ปิดรับสมัครเอง** — `/register` เด้งไป `/login`; บัญชีลูกค้าสร้างผ่าน admin เท่านั้น

## ใช้งาน (ต่อ 1 แบรนด์)
1. **เพิ่มแบรนด์ + คำถามเป้าหมาย** (คำถามที่ลูกค้ามักถาม AI)
2. **รันมอนิเตอร์** → ดูรายงาน SoV + ใครครองพื้นที่
3. **สร้างคอนเทนต์ GEO** จากคำถาม (เลือกภาษา) → ได้บทความ + FAQPage JSON-LD + meta (คัดลอกได้)
4. **ชุดติดตั้ง on-site** (`/brands/{id}/assets`) → คัดลอก llms.txt / robots / schema องค์กร / sitemap ไปแปะ
   - **geo-sitemap.xml** อัปเดตเองทุกครั้งที่เผยแพร่คอนเทนต์ — ต้อง proxy/rewrite ให้เสิร์ฟที่ `{โดเมนลูกค้า}/geo-sitemap.xml` (Google ไม่รับ sitemap ข้ามโดเมน) แล้วส่ง URL เข้า Google Search Console
5. **เชื่อมต่อ WordPress** → เผยแพร่คอนเทนต์เป็น **ร่าง** (REST) หรือ **ร่าง+schema** (Connector)
6. **ดูความคืบหน้า** (`/brands/{id}/progress`) → SoV ก่อน/หลัง + กราฟ + รายคำถามที่ขึ้นมาโผล่
7. **เช็คอันดับ Google** (`/brands/{id}/rank`) → อันดับรายคำถาม + ขึ้น/ลงเทียบรอบก่อน
8. **ตรวจสุขภาพเว็บ** (`/brands/{id}/health`) → ดึงเว็บลูกค้ามาตรวจว่ามีอะไรขวาง GEO อยู่
   - เช็ค: `noindex` · soft 404 · เสิร์ฟหน้าถูกตัว · canonical · www→apex · robots (บอท AI + Sitemap)
     · ลิงก์ตายใน llms.txt/sitemap · sitemap ข้ามโดเมน · **Google เก็บเข้า index แล้วหรือยัง** · ความสดของคอนเทนต์
     · **เนื้อหาอยู่ใน HTML ไม่ต้องรอ JS** (เว็บ React/Vite ที่ส่ง `<div id="root"></div>` เปล่า — บอท AI ไม่รัน JS เห็นเว็บว่าง)
     · **ตัวเชื่อมเป็น rewrite ไม่ใช่ redirect** (/geo · llms.txt · geo-sitemap.xml ต้องตอบ 200 บนโดเมนลูกค้า) · ปลั๊กอิน/REST WordPress ยังรับงาน
   - เช็ค index ใช้ผล Search Console จริงถ้าเชื่อมแล้ว (ข้อถัดไป) — ไม่งั้นเดาจาก site: ผ่าน Serper (~2 credit/แบรนด์) ไม่มีคีย์ก็ข้ามไป ไม่ทำให้ตก
   - ทุกข้อมาจากปัญหาที่เคยเกิดจริง — คอนเทนต์ดีแค่ไหนก็ไม่มีผลถ้าเว็บสั่ง noindex ไว้
   - SEO เป็น**เงื่อนไขตั้งต้น**ของ GEO: AI search ดึงจาก index ของ search engine อีกที หน้าที่ไม่ติด index/อันดับต่ำมากแทบไม่ถูกอ้างอิง → ดูคู่กับ SoV เพื่อแยกว่า "ไม่ติด Google" หรือ "คอนเทนต์ไม่ดี"
   - อันดับ **Google จริงต้องใช้ Serper** (ddgs/brave เป็น engine อื่น) — หน้าจะเตือนถ้ายังไม่ได้ตั้งคีย์

9. **Google Search Console** (`/brands/{id}/gsc`) → ข้อมูลจาก Google โดยตรง ไม่ต้องเดา
   - ตั้งบัญชีบริการ (service account JSON) ครั้งเดียวที่ `/admin/settings` แล้วให้ลูกค้าเพิ่มอีเมลของมันเป็นผู้ใช้สิทธิ์ **Full** ใน Search Console ของเว็บตัวเอง
   - ต่อรอบซิงค์: **ส่ง geo-sitemap.xml ให้เอง**ถ้ายังไม่ได้ส่ง · ตรวจ index **รายหน้า** (URL Inspection: อยู่ใน index / อ่านแล้วไม่เก็บ / เห็นแล้วยังไม่อ่าน / ยังไม่รู้จัก / ถูกบล็อก) · คลิก-impressions-อันดับ 28 วัน ทั้งเว็บและรายหน้าคอนเทนต์ · คำค้นที่พาคนมาหน้าคอนเทนต์
   - ไม่มีค่าใช้จ่าย · โควตา URL Inspection 2,000 ครั้ง/property/วัน (จำกัด 40 หน้า/รอบ ตั้งทับได้ด้วย `GEO_GSC_MAX_INSPECT`) · ข้อมูลคลิกช้ากว่าปัจจุบัน ~3 วัน
   - คีย์เก็บเข้ารหัส (Fernet เดียวกับรหัส WordPress) หรือชี้ไฟล์ด้วย `GSC_SERVICE_ACCOUNT_FILE` ใน .env

10. **ความเร็วเว็บ** (`/brands/{id}/speed`) → PageSpeed Insights (Lighthouse) มือถือ + เดสก์ท็อป: คะแนน 4 หมวด, LCP/CLS/TBT, ข้อมูลผู้ใช้จริง (CrUX) ถ้ามี, สิ่งที่ควรแก้เรียงตามเวลาที่ประหยัดได้ · ไม่มีคีย์ก็ใช้ได้ (`PAGESPEED_API_KEY` ไม่บังคับ) · สแกนรายสัปดาห์
11. **Google AI Overview / AI Mode** (`/brands/{id}/ai-serp`) → คำตอบ AI ของ Google เองต่อคำถามเป้าหมาย อ้างอิง/เอ่ยชื่อ/ไม่พูดถึง และแยก "Google ไม่แสดง AI Overview" ออกจากตัวหาร · ผ่าน SerpApi (ใส่คีย์ที่ `/admin/settings`, ~2 search/คำถาม) เพราะ Google ไม่มี API และ Serper ไม่ให้ข้อมูลสองอย่างนี้

12. **รายงาน & ส่งออก** (`/brands/{id}/report`) → รวมทุกตัววัดเป็นหน้าเดียว + "สิ่งที่ควรทำต่อ" จากกฎง่าย ๆ · ดาวน์โหลด **PDF** (Gotenberg ใน compose service `pdf`, ฟอนต์ Sarabun จาก `deploy/fonts`) · **CSV** 7 ชนิด (คอนเทนต์/คำถาม/SoV/อันดับ/AI/Search Console/สุขภาพ) ใส่ BOM ให้ Excel อ่านไทยถูก
13. **ถามข้อมูลแบรนด์** (`/brands/{id}/chat`) → แชตถามเป็นภาษาคน AI ตอบจาก digest ของตัวเลขจริง (ชุดเดียวกับรายงาน) ห้ามเดานอกข้อมูล · ใช้โมเดลเดียวกับที่เขียนคอนเทนต์ (`AI_API_KEY`)

14. **อีเมลแคมเปญ** (`/admin/email`) → ตั้ง SMTP ของตัวเอง (Gmail App Password / SES / Mailgun) → สร้างแคมเปญ ครั้งเดียว/รายสัปดาห์/รายเดือน ส่งถึงทุกลูกค้า, ลูกค้ารายเดียว หรือแบรนด์เดียว · เนื้อความ Markdown ใส่ตัวแปรตัวเลขจริง (`{sov}` `{clicks}` `{next_steps}` …) · แนบ PDF รายงานได้ · log ทุกฉบับ · cron 07:30 ส่งที่ถึงกำหนด (`--email`)

15. **Autopilot** (`/brands/{id}/autopilot`) → เปิดต่อแบรนด์ แล้วทุกคืนวันอังคารระบบวัดทุกตัว (SoV · อันดับ · Search Console · สุขภาพ · ความเร็ว · ผู้ช่วย AI · AI ของ Google — ของแพงข้ามถ้าเพิ่งทำ) → เขียนคอนเทนต์ให้คำถามที่ยังไม่มี (0–3 ชิ้น/รอบ) → เผยแพร่ตามโหมด (ร่าง/เผยแพร่เลย ตามแผน) → ส่งรายงาน PDF ทางอีเมล + แจ้งเตือน · ทุกขั้นบันทึก log ขั้นไหนล้มขั้นอื่นทำต่อ (`--autopilot`)

## Automation (รันมอนิเตอร์อัตโนมัติ)
- **Batch job** (สำหรับ cron / Task Scheduler):
  ```powershell
  .\.venv\Scripts\python.exe run_monitors.py --due --days 7   # รันเฉพาะแบรนด์ที่ค้างเกิน 7 วัน
  .\.venv\Scripts\python.exe run_monitors.py --all            # รันทุกแบรนด์
  .\.venv\Scripts\python.exe run_monitors.py --brand 3        # แบรนด์เดียว
  .\.venv\Scripts\python.exe run_monitors.py --all --rank    # เช็คอันดับ Google (ไม่ใช่ SoV)
  .\.venv\Scripts\python.exe run_monitors.py --all --gsc     # ซิงค์ Search Console (รันก่อน --health ให้ข้อ index ใช้ของจริง)
  .\.venv\Scripts\python.exe run_monitors.py --all --health  # ตรวจสุขภาพเว็บ + แจ้งเตือน
  .\.venv\Scripts\python.exe run_monitors.py --all --speed   # สแกนความเร็ว PageSpeed
  .\.venv\Scripts\python.exe run_monitors.py --all --aiserp  # Google AI Overview / AI Mode (SerpApi)
  .\.venv\Scripts\python.exe run_monitors.py --email         # ส่งอีเมลแคมเปญที่ถึงกำหนด
  .\.venv\Scripts\python.exe run_monitors.py --autopilot     # รอบ Autopilot ของแบรนด์ที่เปิดไว้
  ```
- **ในแอป** (ไม่ต้องพึ่ง scheduler ภายนอก): ตั้ง `GEO_AUTORUN=1` ใน `.env` → เซิร์ฟเวอร์รันแบรนด์ที่ค้างให้เองทุก `GEO_RUN_CHECK_HOURS` ชั่วโมง

## Search backend
ตั้ง `GEO_SEARCH_BACKEND` ใน `.env` — ใส่คีย์แล้วผลค้นภาษาไทยแม่นขึ้น (ไม่ต้องแก้โค้ด):

| ค่า | ใช้ | ต้องมีคีย์ |
|---|---|---|
| `ddgs` (ดีฟอลต์) | DuckDuckGo ฟรี | — |
| `brave` | Brave Search API (country/lang=th) | `BRAVE_API_KEY` |
| `serper` | Google ผ่าน Serper (gl/hl=th) | `SERPER_API_KEY` |

ถ้า backend จ่ายเงินล่ม/คีย์ผิด → fallback กลับ ddgs อัตโนมัติ

## WordPress Connector plugin
ปลั๊กอินที่ `wordpress-plugin/jor-ai-connector/` — เติมสิ่งที่ WP REST แกนทำไม่ได้ (inject schema ทั้งเว็บ, `/llms.txt`, robots AI-bot, รับ schema+meta จากแพลตฟอร์ม). วิธีติดตั้ง + ทดสอบ: ดู `wordpress-plugin/jor-ai-connector/TESTING.md`

## Config (.env)
| ตัวแปร | ค่าเริ่มต้น | ความหมาย |
|---|---|---|
| `GEO_DB_PATH` | ./geo_platform.db | ที่อยู่ไฟล์ SQLite |
| `SESSION_SECRET` | — | คีย์ session + ใช้ derive คีย์เข้ารหัส WP credential (ตั้งให้ยาว) |
| `GEO_SEARCH_LIMIT` | 8 | จำนวนผลค้นต่อคำถาม (SoV) |
| `GEO_RANK_PAGES` | 2 | เช็คอันดับ Google ลึกกี่หน้า (Serper เมิน `num` ต้องไล่ page; เจอแล้วหยุด = ประหยัด credit) |
| `GEO_SEARCH_BACKEND` | ddgs | ddgs / brave / serper |
| `BRAVE_API_KEY` / `SERPER_API_KEY` | — | คีย์ search backend |
| `GEO_AUTORUN` | 0 | 1=เปิด auto-run ในแอป |
| `GEO_RUN_INTERVAL_DAYS` | 7 | รันซ้ำเมื่อค้างเกินกี่วัน |
| `GEO_RUN_CHECK_HOURS` | 12 | auto-run เช็คทุกกี่ชั่วโมง |
| `LITELLM_BASE_URL` / `LITELLM_API_KEY` / `LITELLM_MODEL` | — | LLM เขียนคอนเทนต์ (เว้นว่าง = template) |

## โครงสร้างโปรเจกต์
```
app/db.py          SQLite: tenants, brands, target_questions, monitoring_runs,
                   run_results, content_items, wp_connections (+ migrations)
app/geo_worker.py  engine ค้น+วิเคราะห์ SoV · search backend (ddgs/brave/serper)
app/geo_content.py generator คอนเทนต์ ไทย/อังกฤษ + JSON-LD + llms.txt/robots/org schema
app/wp_client.py   WP REST + Connector publish · เข้ารหัส credential (Fernet)
app/main.py        FastAPI: auth, brand/question CRUD, run, report, admin,
                   content, publish, progress, auto-run scheduler
app/templates/     login, dashboard, brand, run, admin, content, assets, progress
create_admin.py    CLI สร้าง/รีเซ็ต admin
run_monitors.py    CLI batch monitoring (cron/scheduler)
wordpress-plugin/jor-ai-connector/   ปลั๊กอิน WP (Phase C) + TESTING.md
*_smoke.py         regression tests
```

## ทดสอบ (regression)
รันแต่ละไฟล์ด้วย venv python โดยชี้ DB ชั่วคราว (ไม่กระทบ db จริง):
```powershell
$env:PYTHONPATH="C:\GEO PLATFORM\geo-platform"; $env:GEO_DB_PATH="$PWD\_t.db"
.\.venv\Scripts\python.exe smoke_test.py       # monitor end-to-end
.\.venv\Scripts\python.exe admin_smoke.py      # admin god-view + ปิดสมัคร
.\.venv\Scripts\python.exe content_smoke.py    # generate คอนเทนต์ + schema + assets
.\.venv\Scripts\python.exe wp_smoke.py         # WP REST publish (mock)
.\.venv\Scripts\python.exe connector_smoke.py  # Connector mode + schema push (mock)
.\.venv\Scripts\python.exe progress_smoke.py   # หน้า progress ก่อน/หลัง
.\.venv\Scripts\python.exe search_smoke.py     # เลือก search backend + fallback
.\.venv\Scripts\python.exe run_smoke.py        # batch job selection
Remove-Item _t.db -ErrorAction SilentlyContinue
```

## Roadmap (เหลือ — งาน scale/go-live)
- [ ] ย้าย SQLite → Postgres + ผูกบิลลิ่งต่อ tenant
- [ ] เปิด public ผ่าน Caddy + โดเมน + security review
- [ ] ทดสอบปลั๊กอิน Connector บน WordPress จริง (ดู TESTING.md)
