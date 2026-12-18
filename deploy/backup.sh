#!/bin/sh
# Nightly compressed dumps in the backups volume, kept for KEEP_DAYS days.
#   sh backup.sh once     take one dump now
#   sh backup.sh loop     take one now, then every 24 hours
set -eu

dump() {
	file="/backups/openclay-$(date -u +%Y%m%dT%H%M%SZ).dump"
	pg_dump --format=custom --file="$file.partial"
	mv "$file.partial" "$file"
	find /backups -name 'openclay-*.dump' -mtime +"${KEEP_DAYS:-14}" -delete
	echo "backup written: $file"
}

case "${1:-once}" in
once) dump ;;
loop)
	while true; do
		dump || echo "backup failed" >&2
		sleep 86400
	done
	;;
*) echo "usage: backup.sh once|loop" >&2; exit 2 ;;
esac
