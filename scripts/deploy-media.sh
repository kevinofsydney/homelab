#!/usr/bin/env bash
set -euo pipefail

mode="${1:---check}"
if [[ $# -gt 1 || ! "$mode" =~ ^--(check|apply|stop)$ ]]; then
  echo 'Usage: deploy-media.sh [--check|--apply|--stop]' >&2
  exit 2
fi

repo="$(cd "$(dirname "$0")/.." && pwd)"
dir="$repo/compose/media"
envfile="$dir/.env"
if [[ ! -f "$envfile" || -L "$envfile" || "$(stat -c '%a:%u' "$envfile")" != 600:0 ]]; then
  echo 'Create compose/media/.env as a root-owned regular file with mode 0600.' >&2
  exit 2
fi

unset MEDIA_LOCAL_ROOT MEDIA_NAS_ROOT MEDIA_NAS_SOURCE MEDIA_UID MEDIA_GID TZ
while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%$'\r'}"
  [[ -z "$line" || "$line" == \#* ]] && continue
  if [[ ! "$line" =~ ^(MEDIA_LOCAL_ROOT|MEDIA_NAS_ROOT|MEDIA_NAS_SOURCE|MEDIA_UID|MEDIA_GID|TZ)=([a-zA-Z0-9_./:-]+)$ ]]; then
    echo 'Invalid media environment entry. Use a permitted key and an unquoted value.' >&2
    exit 2
  fi
  key="${BASH_REMATCH[1]}"
  value="${BASH_REMATCH[2]}"
  if [[ -v "$key" || "$value" == *REPLACE* ]]; then
    echo 'Duplicate or placeholder media setting.' >&2
    exit 2
  fi
  export "$key=$value"
done < "$envfile"

: "${MEDIA_LOCAL_ROOT:?Set MEDIA_LOCAL_ROOT}" "${MEDIA_NAS_ROOT:?Set MEDIA_NAS_ROOT}"
compose=(docker --host unix:///var/run/docker.sock compose --project-name homelab-media
  --project-directory "$dir" --env-file "$envfile" -f "$dir/compose.yml")
# Image digests chosen by the weekly auto-updater (scripts/auto-update-images.py) override the
# reviewed ones in compose.yml, so a reboot keeps the updated versions.
if [[ -f "$dir/auto-update.yml" ]]; then
  compose+=(-f "$dir/auto-update.yml")
fi
if [[ "$mode" == --stop ]]; then
  "${compose[@]}" stop
  exit
fi

if [[ ! "${MEDIA_UID:-}" =~ ^[1-9][0-9]{0,8}$ || ! "${MEDIA_GID:-}" =~ ^[1-9][0-9]{0,8}$ ]]; then
  echo 'Set verified non-root numeric media UID and GID.' >&2
  exit 2
fi

for root in "$MEDIA_LOCAL_ROOT" "$MEDIA_NAS_ROOT"; do
  if [[ "$root" != /* || "$root" == / || "$(realpath -ms -- "$root")" != "$root" ]]; then
    echo 'Each media root must be a canonical absolute directory other than /.' >&2
    exit 2
  fi
done

if ! "$repo/scripts/check-mount.sh" "$MEDIA_NAS_ROOT" "${MEDIA_NAS_SOURCE:?Set the expected NFS source}"; then
  echo 'Media mount check failed.' >&2
  exit 1
fi

for subdir in data data/downloads data/downloads/incomplete data/downloads/movies data/downloads/tv data/media data/media/movies data/media/tv; do
  path="$MEDIA_NAS_ROOT/$subdir"
  if [[ ! -d "$path" || "$(realpath -e -- "$path")" != "$path" ||
        "$(findmnt -n -r -T "$path" -o TARGET | tail -n 1)" != "$MEDIA_NAS_ROOT" ]]; then
    echo 'A required media directory is absent, redirected or on a separate mount.' >&2
    exit 1
  fi
  if ! setpriv --reuid "$MEDIA_UID" --regid "$MEDIA_GID" --clear-groups \
    sh -c '[ -r "$1" ] && [ -w "$1" ] && [ -x "$1" ]' media "$path"; then
    echo "Media identity cannot access required NAS directory: $subdir" >&2
    exit 1
  fi
done

for service in seerr radarr sonarr prowlarr qbittorrent; do
  path="$MEDIA_LOCAL_ROOT/$service"
  if [[ ! -d "$path" || "$(realpath -e -- "$path")" != "$path" ]]; then
    echo "Missing or redirected SSD app state: $service" >&2
    exit 1
  fi
  fstype="$(findmnt -n -r -T "$path" -o FSTYPE)"
  if [[ "$fstype" != ext4 && "$fstype" != xfs && "$fstype" != btrfs ]]; then
    echo "App state must be on local SSD storage: $service" >&2
    exit 1
  fi
  owner="${MEDIA_UID}:${MEDIA_GID}"
  [[ "$service" != seerr ]] || owner=1000:1000
  if [[ "$(stat -c '%u:%g' -- "$path")" != "$owner" ]]; then
    echo "Incorrect SSD app state ownership: $service" >&2
    exit 1
  fi
done

"${compose[@]}" config --quiet
echo 'PASS: exact NAS source, media directory permissions, SSD state and Compose configuration.'
if [[ "$mode" == --apply ]]; then
  if ! "${compose[@]}" up --detach --wait --wait-timeout 240; then
    "${compose[@]}" stop
    exit 1
  fi
else
  echo 'PLAN ONLY.'
fi
