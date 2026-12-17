# เครื่องทดสอบแยก (Sandbox) — sandbox-geo.appreview.cloud

จุดประสงค์: ลองระบบใหม่ทั้งหมด (flag เปิดเกือบครบ) บนเน็ตจริง โดย **ไม่แตะเว็บจริง geo.appreview.cloud**
ทั้งสองอยู่เครื่องเดียวกัน (edgexpert-1346) แต่แยก compose project / container / เครือข่าย / ฐานข้อมูล

| | เว็บจริง | Sandbox |
|---|---|---|
| โดเมน | geo.appreview.cloud | sandbox-geo.appreview.cloud (Cloudflare Tunnel → localhost:9001) |
| branch ที่ตาม | main | docs/rebuild-stage-00 |
| โฟลเดอร์ | /website/geo.appreview.cloud/geo-platform | /website/sandbox-geo.appreview.cloud/html |
| compose project | geo-platform | geo-sandbox |
| container | geo-app · geo-postgres · geo-pdf | geo-sandbox-app · geo-sandbox-postgres · geo-sandbox-pdf |
| พอร์ต (localhost) | 8095 · pg 5434 | 9001 · pg 5436 |
| ฐานข้อมูล | ข้อมูลลูกค้าจริง | แยก (volume ของ project geo-sandbox) |
| flag ของใหม่ | ปิด | เปิดทุกตัว ยกเว้น line_appointments |
| Google | index ได้ | `GEO_SITE_NOINDEX=1` — ทุกหน้า noindex + robots.txt `Disallow: /` |
| อีเมล/LINE/SMS/Stripe | ตั้งไว้ | ไม่ได้ตั้ง = ไม่ส่งออก (ห้ามใส่ของจริง · ยกเว้น LINE OA ดูด้านล่าง) |
| AI/ค้นหาที่เสียเงิน | ตามที่ตั้ง | คีย์ว่าง |
| งานตั้งเวลา | cron + GEO_AUTORUN | `GEO_AUTORUN=0` ไม่มี cron |

## deploy ทำงานยังไง
push ขึ้น `docs/rebuild-stage-00` → GitHub Actions `.github/workflows/sandbox.yml` (job `sandbox`: build image, pg_smoke บน Postgres, บูตแอป)
→ `/website/edge-configs/autodeploy/autodeploy.sh` (cron ทุก 5 นาที, เป้าหมาย `gerai-sandbox`) เห็น commit ใหม่ที่ CI ผ่าน
→ ff-merge → `docker compose -p geo-sandbox -f docker-compose.yml -f /website/edge-configs/gerai-sandbox/docker-compose.sandbox.yml build/up geo-app`
→ เช็ก `http://127.0.0.1:9001/` ไม่ได้ 200 = ย้อนกลับเวอร์ชันเดิมเอง · log ที่ `/website/edge-configs/autodeploy/autodeploy.log`

ไฟล์ override อยู่นอก checkout โดยตั้งใจ (autodeploy ไม่ deploy ถ้ามีไฟล์ที่ git ติดตามถูกแก้ค้าง) — ห้ามแก้ไฟล์ใน checkout ของ sandbox บนเครื่อง

## ค่าเฉพาะ sandbox
อยู่ใน `/website/sandbox-geo.appreview.cloud/html/.env` (ไม่อยู่ใน git · สำรองไว้ที่ `/website/edge-configs/gerai-sandbox/env.bak-*`)
ส่วนที่เพิ่มสำหรับ sandbox:
```
GEO_SITE_NOINDEX=1
GEO_ENV=sandbox
GEO_FLAG_MARKETING_V2=1   (และ GEO_FLAG_* อื่นทุกตัว ยกเว้น LINE_APPOINTMENTS)
```
แก้ `.env` แล้วต้องสร้าง container ใหม่ (restart เฉย ๆ ไม่อ่าน env ใหม่):
```
cd /website/sandbox-geo.appreview.cloud/html
docker compose -p geo-sandbox -f docker-compose.yml -f /website/edge-configs/gerai-sandbox/docker-compose.sandbox.yml up -d geo-app
```
เปิด/ปิด flag ทีละตัวโดยไม่แตะ `.env` ได้จากหน้า flag ในหลังบ้านของ sandbox — แต่ค่าใน `.env` ชนะค่าในหน้าแอดมิน

## LINE OA ตัวเดียวกับเว็บจริง (ส่งออกอย่างเดียว)
เปิดเองเมื่อ `GEO_ENV=sandbox` (`line_oa.send_only`)
- ใส่ token/secret ชุดเดิมที่ `/admin/settings` (ห้ามออก token ใหม่) และ User ID ของเจ้าของ · Webhook URL ชี้เว็บจริงไว้ตามเดิม
- ทีมงานคนอื่นที่จะรับแจ้งเตือน: เพิ่มในการ์ด LINE หัวข้อ "ทีมงานที่รับแจ้งเตือนด้วย" ด้วย User ID ของแต่ละคน
- ระบบกัน broadcast ทั้งหมด · แจ้งเตือนเจ้าของขึ้นต้น `[sandbox]` · ปุ่ม "คุยต่อใน LINE" ปิดไว้จนกว่าจะใส่ LINE ID เอง
- ปุ่มในการ์ดและการผูก LINE ของตัวแทนใช้ไม่ได้ เพราะต้องผ่าน webhook · โควตาข้อความใช้ร่วมกับเว็บจริง

## ข้อควรรู้
- คำสั่ง docker compose ของ sandbox ต้องมี `-p geo-sandbox` และไฟล์ override ทุกครั้ง ไม่งั้น compose ไปยึด container/image ของเว็บจริง
- noindex ไม่ใช่การกันคนเข้า: ใครมีลิงก์ก็เปิดได้
- Cloudflare แคช robots.txt ไว้ได้หลายชั่วโมง — เปลี่ยนแล้วอยากเห็นทันทีให้ purge cache ในหน้า Cloudflare
- `PROMPTPAY_ID` ใน `.env` ของ sandbox ควรเป็นค่าทดสอบ ไม่ใช่บัญชีรับเงินจริง
- pg_smoke สร้างแอดมินทดสอบรหัสอ่อน — **ห้ามรันบนฐานของ sandbox** (CI รันให้บน Postgres ทิ้งอยู่แล้ว)
