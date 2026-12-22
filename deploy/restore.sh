#!/bin/sh
# Replace the running stack's database with a dump. All or nothing: a damaged
# dump, or any error, leaves the current data as it was.
#   sh deploy/restore.sh openclay-20261220T030000Z.dump
set -eu
[ $# -eq 1 ] || { echo "usage: restore.sh <dump file name in the backups volume>" >&2; exit 2; }
compose="docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env"
sql=/backups/restore.sql
trap '$compose exec -T backup rm -f $sql' EXIT
# Read the whole dump before stopping anything.
$compose exec -T backup pg_restore --no-owner --file=$sql "/backups/$1"
$compose stop api worker mcp
# Clear the schema first, so tables newer than the dump cannot break later migrations.
status=0
$compose exec -T backup psql --quiet --output=/dev/null --set=ON_ERROR_STOP=1 --single-transaction --dbname=openclay \
	--command="DROP SCHEMA public CASCADE; CREATE SCHEMA public AUTHORIZATION pg_database_owner" \
	--file=$sql || status=$?
$compose start api worker mcp
[ $status -eq 0 ] || { echo "restore failed, the database is unchanged" >&2; exit 1; }
echo "restored $1"
