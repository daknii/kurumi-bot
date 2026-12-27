#!/bin/bash
set -euo pipefail
DUMP_DIR=/discord/bots/dani-dados/dumps
mkdir -p "$DUMP_DIR"
chmod 700 "$DUMP_DIR"
STAMP=$(date -u +%Y%m%d)
FILE="$DUMP_DIR/dani-${STAMP}.sql.gz"
TMP="$FILE.tmp"
docker exec postgres-dani pg_dump -U dani -d dani --no-owner --no-acl | gzip -c > "$TMP"
mv "$TMP" "$FILE"
chmod 600 "$FILE"
find "$DUMP_DIR" -maxdepth 1 -type f -name 'dani-*.sql.gz' -mtime +29 -delete
