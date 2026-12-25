#!/bin/sh
# Put the newest commit on main that passed its tests live. The timer runs this
# every two minutes, and it stops at once when there is nothing new.
#   sh deploy/update.sh
set -eu
cd "$(dirname "$0")/.."
compose="docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env"
runs="https://api.github.com/repos/ambrose-hq/OpenClay/actions/workflows/tests.yml/runs?branch=main&event=push&status=success&per_page=1"
failed=.git/failed-update

start() {
	# Caddy and backup read a file from this folder, and only see a new one after a restart.
	$compose up -d --wait --wait-timeout 300 && $compose restart caddy backup
}

git fetch -q origin main
live=$(git rev-parse HEAD)
[ "$(git rev-parse origin/main)" != "$live" ] || exit 0
next=$(curl -fsS "$runs" | python3 -c 'import json, sys; print(next((run["head_sha"] for run in json.load(sys.stdin)["workflow_runs"]), ""))')
# Wait for tests, never go back to an older commit, and try a bad one only once.
[ -n "$next" ] && [ "$next" != "$live" ] || exit 0
git merge-base --is-ancestor "$live" "$next" || exit 0
[ "$(cat $failed 2>/dev/null || true)" != "$next" ] || exit 0

echo "updating $live to $next"
git checkout -q --detach "$next"
# Everything is built and backed up before the running version is touched.
if $compose build && $compose exec -T backup sh /backup.sh once && start; then
	rm -f $failed
	docker image prune -f >/dev/null
	docker builder prune -f --filter until=168h >/dev/null
	echo "live: $next"
	exit 0
fi
echo "$next" >$failed
echo "update to $next failed, going back to $live" >&2
git checkout -q --detach "$live"
$compose build && start || echo "$live did not start either. If $next changed the database, restore the backup taken just now." >&2
exit 1
