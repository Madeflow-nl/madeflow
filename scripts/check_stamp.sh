#!/bin/bash
# Testslot voor releases: onthoudt voor welke stand van de code de volledige testrun slaagde.
#
#   scripts/check_stamp.sh write    na een geslaagde `make docker-test-pg`
#   scripts/check_stamp.sh verify   vooraf in `make release`
#
# De stempel is de tree-hash van HEAD, niet de commit: een merge zonder inhoudelijk verschil
# (feature -> main) houdt dezelfde tree en telt dus mee. Hij staat in de gedeelde git-map, zodat
# een run op de feature-worktree ook geldt in de main-worktree. Wijzigingen die alleen docs/ en
# *.md raken (changelog, plannen) maken een stempel niet ongeldig, en het versienummer ook niet
# (VERSION en de regel __version__ = "..."): de release-commit hoogt dat alleen op main op,
# waardoor een groene run op feature anders nooit gold voor de merge naar main.
set -euo pipefail

MAX_STEMPELS=30
STAMP_FILE="$(git rev-parse --git-common-dir)/madeflow-check-ok"

geen_code_verschil() {
  git diff --quiet -I '^__version__ = "[^"]*"$' "$1" HEAD -- . \
    ':(exclude)docs' ':(exclude,glob)**/*.md' ':(exclude)VERSION'
}

case "${1:-}" in
  write)
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
      echo "Testslot: geen stempel gezet, er staan niet-vastgelegde wijzigingen."
      echo "          Commit eerst en draai de tests opnieuw voor een geldige stempel."
      exit 0
    fi
    tree="$(git rev-parse 'HEAD^{tree}')"
    {
      echo "$tree $(git rev-parse --short HEAD) $(date +%Y-%m-%dT%H:%M)"
      [ -f "$STAMP_FILE" ] && grep -v "^$tree " "$STAMP_FILE" || true
    } | head -n "$MAX_STEMPELS" > "$STAMP_FILE.tmp"
    mv "$STAMP_FILE.tmp" "$STAMP_FILE"
    echo "Testslot: stempel gezet voor $(git rev-parse --short HEAD)."
    ;;
  verify)
    if [ "${FORCE:-}" = "1" ]; then
      echo "Testslot: overgeslagen met FORCE=1."
      exit 0
    fi
    if [ -f "$STAMP_FILE" ]; then
      while read -r tree commit moment; do
        if git cat-file -e "$tree" 2>/dev/null && geen_code_verschil "$tree"; then
          echo "Testslot: tests geslaagd op $commit ($moment)."
          exit 0
        fi
      done < "$STAMP_FILE"
    fi
    echo "ERR: voor deze stand van de code is geen geslaagde testrun bekend."
    echo "     Draai eerst: make check"
    echo "     (of: make release FORCE=1 voor een hotfix bij een storing)"
    exit 1
    ;;
  *)
    echo "Gebruik: scripts/check_stamp.sh write|verify"
    exit 2
    ;;
esac
