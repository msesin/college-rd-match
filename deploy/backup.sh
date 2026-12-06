#!/usr/bin/env bash
# Daily backup of the dashboard database. Keeps 14 days.
# Cron (crontab -e):  33 3 * * * /home/ubuntu/ugs-rd-matching/deploy/backup.sh
# (3:33, apart from the demo's daily rebuild at 4:47, which would wait for the backup's lock)
set -euo pipefail
APP=/home/ubuntu/ugs-rd-matching
OUT=/home/ubuntu/ugs-backups
# A failed backup sends a Telegram alert (docs/alerts.md)
trap '"$APP/.venv/bin/python" "$APP/deploy/service_alerts.py" notify "The daily database backup failed (deploy/backup.sh, line $LINENO). Run it by hand to see why: $APP/deploy/backup.sh"' ERR
# The backups hold every student's answers: readable by this user only (decision 92). Other system users, such as
# the web server's, cannot open the folder or the files.
umask 077
mkdir -p "$OUT"
chmod 700 "$OUT"
STAMP=$(date +%Y%m%d-%H%M)
# sqlite3's online backup is safe while the site is running (a plain file copy may not be)
"$APP/.venv/bin/python" - "$APP/data/db.sqlite3" "$OUT/db-$STAMP.sqlite3" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PY
gzip "$OUT/db-$STAMP.sqlite3"
find "$OUT" -name 'db-*.sqlite3.gz' -mtime +14 -delete
