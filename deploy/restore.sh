#!/bin/sh
# Restore a dump into the running stack. Stops the API and worker first.
#   sh deploy/restore.sh openclay-20261220T030000Z.dump
set -eu
[ $# -eq 1 ] || { echo "usage: restore.sh <dump file name in the backups volume>" >&2; exit 2; }
compose="docker compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env"
$compose stop api worker mcp
$compose exec -T backup pg_restore --clean --if-exists --no-owner --dbname=openclay "/backups/$1"
$compose start api worker mcp
echo "restored $1"
