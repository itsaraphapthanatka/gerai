# เครื่องทดสอบแยก (Sandbox) — sandbox-geo.appreview.cloud

จุดประสงค์: ลองระบบใหม่ทั้งหมด (flag เปิดครบ) บนเน็ตจริง โดย **ไม่แตะเว็บจริง geo.appreview.cloud**

| | เว็บจริง (เดิม) | Sandbox (ใหม่) |
|---|---|---|
| โดเมน | geo.appreview.cloud | sandbox-geo.appreview.cloud |
| เครื่อง | (เดิม) | edgexpert-1346 |
| โฟลเดอร์ | /opt/geo-platform หรือของเดิม | /website/sandbox-geo.appreview.cloud/html |
| พอร์ต | 127.0.0.1:8095 | 127.0.0.1:9001 |
| container | geo-app · geo-postgres · geo-pdf | geo-sb-app · geo-sb-postgres · geo-sb-pdf |
| ฐานข้อมูล | geo_platform (ข้อมูลลูกค้าจริง) | geo_sandbox (เริ่มว่าง · volume geo-sb-pg-data · ไม่เปิดพอร์ตออกเครื่อง) |
| flag ของใหม่ | ปิด | เปิดเกือบครบ (ดู env.sandbox.example) |
| Google | index ได้ | `GEO_SITE_NOINDEX=1` — ทุกหน้า noindex + robots.txt ปิดทั้งเว็บ |
| อีเมล/LINE/SMS | ตั้งไว้แล้ว | ไม่ได้ตั้ง = ไม่ส่งออก (ห้ามใส่ของจริง) |
| AI เสียเงิน | ตามที่ตั้ง | ปิด (คีย์ว่าง) |

## ติดตั้งครั้งแรก (บน edgexpert-1346)
1. ต้องมี Docker + docker compose
2. `mkdir -p /website/sandbox-geo.appreview.cloud/html`
3. สร้าง `/website/sandbox-geo.appreview.cloud/html/.env.sandbox` จาก `deploy/sandbox/env.sandbox.example`
   ใส่ `POSTGRES_PASSWORD` (`openssl rand -hex 24`) และ `SESSION_SECRET` (`openssl rand -base64 48`) — **ห้ามใช้ค่าของเว็บจริง**
4. จากเครื่องที่มีโค้ด: `bash deploy/sandbox/deploy.sh <ssh-host ของ edgexpert-1346>`
   (สคริปต์ส่ง git HEAD → แตกลงโฟลเดอร์ → `docker compose -p geo-sandbox ... up -d --build` → เช็ก `http://127.0.0.1:9001/login`)
   สคริปต์หยุดเองถ้า hostname ไม่ใช่ edgexpert-1346 หรือ .env.sandbox ยังไม่พร้อม
5. สร้างแอดมินของ sandbox:
   `docker exec -it geo-sb-app python create_admin.py <อีเมล> '<รหัสใหม่>'`
6. ต่อโดเมน → 127.0.0.1:9001 (เลือกตามที่เครื่องใช้)
   - Cloudflare Tunnel: เพิ่ม Public Hostname `sandbox-geo.appreview.cloud` → `http://localhost:9001`
   - หรือ Nginx: `server_name sandbox-geo.appreview.cloud;` + `location / { proxy_pass http://127.0.0.1:9001; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for; }` + certbot
7. ทดสอบ: `https://sandbox-geo.appreview.cloud/login` · `curl -sI https://sandbox-geo.appreview.cloud/ | grep -i x-robots` ต้องเห็น noindex

## อัปเดตรอบถัดไป
commit → `bash deploy/sandbox/deploy.sh <host>` (ข้อมูลใน DB / uploads / .env.sandbox ไม่ถูกทับ)

## ดู log / หยุด / ลบ
```
docker logs -f geo-sb-app
docker compose -p geo-sandbox -f deploy/sandbox/docker-compose.yml --env-file .env.sandbox down      # หยุด (ข้อมูลยังอยู่)
docker compose -p geo-sandbox -f deploy/sandbox/docker-compose.yml --env-file .env.sandbox down -v   # ลบข้อมูล sandbox ทิ้งด้วย
```
คำสั่งทุกตัวระบุ `-p geo-sandbox` — ไม่มีผลกับ container ของเว็บจริง

## ข้อควรรู้
- noindex ไม่ใช่การกันคนเข้า: ใครมีลิงก์ก็เปิดได้ ถ้าไม่อยากให้คนนอกเห็นเลย ใช้ Cloudflare Access ครอบโดเมนนี้
- Sandbox รันบน Postgres — เป็นครั้งแรกที่โค้ดใหม่รันบน Postgres จริง หลังขึ้นแล้วควรรัน
  pg_smoke บนฐานข้อมูลทิ้งแยก (**ห้ามรันบน geo_sandbox** — มันสร้างแอดมินทดสอบรหัสอ่อน):
  ```
  docker exec geo-sb-postgres createdb -U geo geo_pgtest
  docker exec -e DATABASE_URL="postgresql://geo:<POSTGRES_PASSWORD>@geo-sb-postgres:5432/geo_pgtest" geo-sb-app python pg_smoke.py
  docker exec geo-sb-postgres dropdb -U geo geo_pgtest
  ```
