#!/usr/bin/env bash
# Gedeelde vangrails voor de restorescripts (BakteamROOD okt 2026, B6).
#
# Gebruik: `. scripts/restore_guard.sh` en dan `restore_guard_check <doel-url> <env-file>`.
# - het doel is altijd een expliciete postgres-URL (nooit stil de app-database uit .env);
# - de doeldatabase moet een wegwerpnaam hebben (drill_restore_* of restore_*), zodat de
#   vangrail ook werkt zonder platte .env en ongeacht hoe de host heet;
# - weigert als het doel dezelfde database is als DATABASE_URL van de app
#   (vergeleken op host, poort en databasenaam, dus los van wachtwoord of opties);
# - `restore_guard_label` geeft host:poort/db zonder gebruikersnaam of wachtwoord,
#   zodat er nooit credentials in terminal of logs komen.

# host:poort/db uit een postgres-URL, zonder credentials; leeg als het geen URL is.
restore_guard_label() {
  local url="$1"
  local re='^postgres(ql)?://([^@/]*@)?([^/:?]+)(:([0-9]+))?/([^?]+)'
  if [[ "$url" =~ $re ]]; then
    printf '%s:%s/%s' "${BASH_REMATCH[3]}" "${BASH_REMATCH[5]:-5432}" "${BASH_REMATCH[6]}"
  fi
}

restore_guard_check() {
  local target="$1"
  local env_file="$2"
  local target_label app_url app_label
  target_label="$(restore_guard_label "$target")"
  if [[ -z "$target_label" ]]; then
    echo "Doel moet een postgres-URL zijn (postgres://gebruiker:wachtwoord@host:poort/db)." >&2
    return 2
  fi
  # Fail-closed, ook zonder platte .env (servers draaien op SOPS): alleen een
  # wegwerpnaam mag. De echte database terugzetten gaat via `make docker-prod-db-restore`.
  if [[ ! "${target_label##*/}" =~ ^(drill_restore|restore)_ ]]; then
    echo "Geweigerd: het doel ($target_label) heeft geen wegwerpnaam. Gebruik een database die begint met drill_restore_ of restore_." >&2
    return 3
  fi
  app_url="${DATABASE_URL:-}"
  if [[ -z "$app_url" && -f "$env_file" ]]; then
    app_url="$(grep -E '^DATABASE_URL=' "$env_file" | tail -n 1 | cut -d= -f2- | tr -d "\"'")"
  fi
  app_label="$(restore_guard_label "$app_url")"
  if [[ -n "$app_label" && "$app_label" == "$target_label" ]]; then
    echo "Geweigerd: het doel ($target_label) is de database van de app. Restore eerst naar een wegwerp-database." >&2
    return 3
  fi
  return 0
}
