#!/bin/sh
# Put the newest commit on main that passed its tests live. The timer runs this
# every two minutes, and it stops at once when there is nothing new.
#   sh deploy/update.sh
set -eu
cd "$(dirname "$0")/.."
compose="docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env"
runs="https://api.github.com/repos/ambrose-hq/OpenClay/actions/workflows/tests.yml/runs?branch=main&event=push&status=success&per_page=1"
failed=.git/failed-update
unfinished=.git/unfinished-update

start() {
	# Caddy and backup read a file from this folder, and only see a new one after a restart.
	$compose up -d --wait --wait-timeout 300 && $compose restart caddy backup
}

back() {
	echo "going back to $live" >&2
	# The earlier version does not start on a newer database, so undo that change first.
	if [ -n "$schema" ]; then
		$compose stop api worker || true
		# Undoing it can drop what people saved since the update, so keep a copy first.
		$compose exec -T backup sh /backup.sh once </dev/null || echo "that copy failed" >&2
		$compose run --rm -T --no-deps api alembic downgrade "$schema" </dev/null || true
	fi
	git checkout -q --detach "$live"
	$compose build && start || echo "$live did not start either. Restore the backup taken before the update." >&2
	rm -f $unfinished
}

git fetch -q origin main
live=$(git rev-parse HEAD)
schema= again=
if [ -s $unfinished ]; then
	again=yes
	# The last update was cut off, for example by a restart of the server.
	read -r live schema <$unfinished || true
	git checkout -q --detach "$live"
fi
[ "$(git rev-parse origin/main)" != "$live" ] || exit 0
next=$(curl -fsS "$runs" | python3 -c 'import json, sys; print(next((run["head_sha"] for run in json.load(sys.stdin)["workflow_runs"]), ""))')
# Wait for tests, never go back to an older commit, and try a bad one only once.
[ -n "$next" ] && [ "$next" != "$live" ] || exit 0
git merge-base --is-ancestor "$live" "$next" || exit 0
if [ "$(cat $failed 2>/dev/null || true)" = "$next" ]; then
	[ -z "$again" ] || back
	exit 0
fi

echo "updating $live to $next"
if [ -z "$again" ]; then
	schema=$($compose exec -T api alembic current 2>/dev/null </dev/null | cut -d " " -f 1)
	echo "$live $schema" >$unfinished
fi
git checkout -q --detach "$next"
# Everything is built and backed up before the running version is touched.
if ! { $compose build && $compose exec -T backup sh /backup.sh once </dev/null; }; then
	# Nothing was started, so the database is as it was, unless the last try got further.
	[ -n "$again" ] || schema=
elif start; then
	rm -f $failed $unfinished
	docker image prune -f >/dev/null
	docker builder prune -f --filter until=168h >/dev/null
	echo "live: $next"
	exit 0
fi
echo "$next" >$failed
echo "update to $next failed" >&2
back
exit 1
