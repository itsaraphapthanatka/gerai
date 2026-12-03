#!/usr/bin/env bash
# ส่งโค้ดเวอร์ชันที่ commit แล้ว (git HEAD) ขึ้นเครื่อง sandbox แล้ว build/รันใหม่
# ใช้:  bash deploy/sandbox/deploy.sh <ssh-host>
# ไม่แตะเว็บจริง: ใช้เฉพาะโฟลเดอร์ $DEST, compose project geo-sandbox, พอร์ต 127.0.0.1:9001
set -euo pipefail
HOST="${1:?ระบุ ssh host ของเครื่อง edgexpert-1346}"
DEST="/website/sandbox-geo.appreview.cloud/html"
REV="$(git rev-parse --short HEAD)"
TAR="$(mktemp -t geo-sandbox-XXXX).tar.gz"

[ -z "$(git status --porcelain --untracked-files=no)" ] || echo "คำเตือน: มีไฟล์ที่ยังไม่ commit — จะส่งเฉพาะ HEAD ($REV)"
git archive --format=tar.gz -o "$TAR" HEAD
scp "$TAR" "$HOST:/tmp/geo-sandbox-$REV.tar.gz"
rm -f "$TAR"

ssh "$HOST" bash -s -- "$DEST" "$REV" <<'REMOTE'
set -euo pipefail
DEST="$1"; REV="$2"
[ "$(hostname)" = "edgexpert-1346" ] || { echo "หยุด: เครื่องนี้คือ $(hostname) ไม่ใช่ edgexpert-1346"; exit 1; }
mkdir -p "$DEST/uploads" "$DEST/app/static/gen"
# แตกทับเฉพาะโค้ด — .env.sandbox, uploads/, app/static/gen/ ไม่อยู่ใน git จึงไม่ถูกทับ
tar -xzf "/tmp/geo-sandbox-$REV.tar.gz" -C "$DEST"
rm -f "/tmp/geo-sandbox-$REV.tar.gz"
cd "$DEST"
[ -f .env.sandbox ] || { echo "หยุด: ยังไม่มี $DEST/.env.sandbox (คัดลอกจาก deploy/sandbox/env.sandbox.example แล้วใส่ค่าสุ่ม)"; exit 1; }
grep -q CHANGE_ME .env.sandbox && { echo "หยุด: .env.sandbox ยังมีค่า CHANGE_ME"; exit 1; }
echo "$REV" > DEPLOYED_REV
docker compose -p geo-sandbox -f deploy/sandbox/docker-compose.yml --env-file .env.sandbox up -d --build
for i in $(seq 1 30); do
  code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9001/login || true)"
  [ "$code" = "200" ] && { echo "sandbox ขึ้นแล้ว ($REV) → http://127.0.0.1:9001"; exit 0; }
  sleep 2
done
echo "sandbox ยังไม่ตอบ 200 — ดู log: docker logs --tail 80 geo-sb-app"; exit 1
REMOTE
