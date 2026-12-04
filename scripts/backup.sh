#!/bin/sh
# Grava um backup por dia e apaga os de mais de 30 dias.
while true; do
  f="/backups/orcai-$(date +%Y-%m-%d).dump"
  if [ ! -f "$f" ]; then
    if pg_dump -Fc -f "$f.tmp"; then mv "$f.tmp" "$f"; echo "backup: $f"; else rm -f "$f.tmp"; echo "backup falhou" >&2; fi
  fi
  find /backups -name 'orcai-*.dump' -mtime +30 -delete
  sleep 3600
done
