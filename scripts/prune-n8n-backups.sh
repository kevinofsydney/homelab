#!/usr/bin/env bash
# Retention for the nightly n8n backups. Plan by default; pass --apply to remove.
# Keeps the 14 newest complete backups, plus the newest complete backup of each of the 8 most
# recent ISO weeks older than those (about 10 weeks in all). A failed run (no COMPLETE marker)
# is removed once it is a day old. Only directories named like 20261210T011500Z are touched.
set -euo pipefail
root="${1:?usage: prune-n8n-backups.sh /mnt/qnap-backups/n8n [--apply]}"
apply="${2:-}"
daily="${N8N_BACKUP_KEEP_DAILY:-14}"
weekly="${N8N_BACKUP_KEEP_WEEKLY:-8}"
[[ -d "$root" ]] || { echo "No backup directory at $root" >&2; exit 2; }
now="$(date -u +%s)"

mapfile -t names < <(find "$root" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended \
  -regex '.*/[0-9]{8}T[0-9]{6}Z' -printf '%f\n' | sort -r)

declare -A weeks=()
kept=0
remove=()
for d in "${names[@]}"; do
  if [[ ! -e "$root/$d/COMPLETE" ]]; then
    started="$(date -u -d "${d:0:4}-${d:4:2}-${d:6:2}T${d:9:2}:${d:11:2}:${d:13:2}Z" +%s)"
    if (( now - started > 86400 )); then remove+=("$d"); fi
    continue
  fi
  if (( kept < daily )); then
    kept=$((kept + 1))
    continue
  fi
  week="$(date -u -d "${d:0:8}" +%G-W%V)"
  if [[ -z "${weeks[$week]:-}" ]] && (( ${#weeks[@]} < weekly )); then
    weeks[$week]=1
    continue
  fi
  remove+=("$d")
done

for d in "${remove[@]}"; do
  if [[ "$apply" == '--apply' ]]; then
    rm -rf -- "${root:?}/$d"
    echo "Removed $d"
  else
    echo "Would remove $d"
  fi
done
echo "Retention: keeping $(( ${#names[@]} - ${#remove[@]} )) of ${#names[@]} backup directories."
