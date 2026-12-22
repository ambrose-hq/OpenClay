#!/bin/sh
# Nightly compressed dumps in the backups volume, kept for KEEP_DAYS days.
#   sh backup.sh once     take one dump now
#   sh backup.sh loop     take one now, then every 24 hours (10 minutes after a failure)
set -eu
dir="${BACKUP_DIR:-/backups}"

# Check each step here: `set -e` is off inside a function called from `if`.
dump() {
	file="$dir/openclay-$(date -u +%Y%m%dT%H%M%SZ).dump"
	if ! pg_dump --format=custom --file="$file.partial" || ! mv "$file.partial" "$file"; then
		rm -f "$file.partial"
		echo "backup failed" >&2
		return 1
	fi
	# Only a good new backup may replace old ones.
	find "$dir" -name 'openclay-*.dump' -mtime +"${KEEP_DAYS:-14}" -delete
	echo "backup written: $file"
}

case "${1:-once}" in
once) dump ;;
loop)
	while true; do
		if dump; then sleep 86400; else sleep 600; fi
	done
	;;
*) echo "usage: backup.sh once|loop" >&2; exit 2 ;;
esac
