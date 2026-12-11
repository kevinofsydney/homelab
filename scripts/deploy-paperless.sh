#!/usr/bin/env bash
# Validate by default. --apply requires explicit operator approval.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
dir="$repo/compose/paperless"
envfile="$dir/.env"
test -f "$envfile" || { echo "Missing $envfile" >&2; exit 2; }
while IFS='=' read -r key value || [[ -n "$key" ]]; do
  value="${value%$'\r'}"
  [[ -z "$key" || "$key" == \#* ]] && continue
  [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "Invalid .env key: $key" >&2; exit 2; }
  # Backups are optional for deployment; the separate backup command validates
  # its own destination before writing. All application values remain required.
  if [[ "$key" != PAPERLESS_BACKUP_MOUNT && "$key" != PAPERLESS_BACKUP_SOURCE && "$value" == *REPLACE* ]]; then
    echo "Replace the .env placeholder for $key" >&2; exit 2
  fi
  export "$key=$value"
done < "$envfile"
"$repo/scripts/check-mount.sh" "$PAPERLESS_NAS_ROOT" "${PAPERLESS_NAS_SOURCE:?Set expected NFS source}"
for subdir in media consume export; do
  test -d "$PAPERLESS_NAS_ROOT/$subdir" || { echo "Missing NAS subdirectory: $subdir" >&2; exit 2; }
done
for subdir in postgres valkey data; do
  test -d "$PAPERLESS_LOCAL_ROOT/$subdir" || { echo "Missing local SSD subdirectory: $subdir" >&2; exit 2; }
done
compose_args=(--project-directory "$dir" --env-file "$envfile" -f "$dir/compose.yml")
# Image chosen by the daily auto-updater (scripts/auto-update-images.py); keeps it after a reboot.
if [[ -f "$dir/auto-update.yml" ]]; then
  compose_args+=(-f "$dir/auto-update.yml")
fi
docker compose "${compose_args[@]}" config --quiet
echo 'PASS: mount, directories and Compose config validated.'
if [[ "${1:-}" != '--apply' ]]; then echo 'PLAN ONLY. Pass --apply after approval.'; exit 0; fi
docker compose "${compose_args[@]}" up -d
docker compose "${compose_args[@]}" ps
