#!/usr/bin/env bash
#
# Pre-commit hook: block new request.POST.get() / request.GET.get() / request.data.get() calls.
# Only checks newly INTRODUCED lines in staged .py files. Lines that are
# also present as deletes in the same diff (knip-en-plak / refactor moves
# zoals een file-split waar git geen rename detecteert) zijn niet flagged.
# Developers should use Django Forms (cleaned_data) or DRF Serializers (validated_data) instead.
#
set -uo pipefail

PATTERN='request\.(POST|GET|data)\.get\('

# Documented exceptions (see CLAUDE.md "Hook-exception"):
# - action = request.POST.get("action", "") dispatch pattern
# - Dynamic payment checkboxes with database PKs in field names
EXCLUDE='request\.POST\.get\(f?"(action|payment_)'

# File-level exceptions: callbacks/middleware that run VOOR de view en dus
# voor de Form. Geen view-input, geen business-validation, alleen tracking-tag.
EXCLUDE_FILES=(
    ':!accounts/axes_helpers.py'  # axes-callbacks: username/IP lookup voor lockout-tracking
)

REPO_PYTHON="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.venv/bin/python3"
DIFF=$("$REPO_PYTHON" -m audit_checks.git_diff -U0 -- '*.py' "${EXCLUDE_FILES[@]}") || exit 1

# Added matching lines (minus exceptions), normalized (strip leading '+')
ADDED=$(printf '%s\n' "$DIFF" \
    | grep -E '^\+[^+]' \
    | grep -E "$PATTERN" \
    | grep -Ev "$EXCLUDE" \
    | sed 's/^\+//' \
    | sort -u || true)

if [ -z "$ADDED" ]; then
    exit 0
fi

# Deleted matching lines (any file in the diff), normalized (strip leading '-')
DELETED=$(printf '%s\n' "$DIFF" \
    | grep -E '^-[^-]' \
    | grep -E "$PATTERN" \
    | sed 's/^-//' \
    | sort -u || true)

# Lines that are added but not also deleted = newly introduced (not a move)
if [ -z "$DELETED" ]; then
    NEW="$ADDED"
else
    NEW=$(comm -23 <(printf '%s\n' "$ADDED") <(printf '%s\n' "$DELETED") || true)
fi

if [ -n "$NEW" ]; then
    echo ""
    echo "=== BLOCKED: raw request.POST.get() / request.GET.get() / request.data.get() detected ==="
    echo ""
    echo "The following NEW lines use request.POST.get(), request.GET.get() or request.data.get():"
    echo ""
    printf '%s\n' "$NEW"
    echo ""
    echo "Use a Django Form (cleaned_data) or DRF Serializer (validated_data) instead. See CLAUDE.md 'Input: altijd via Form (Django) of Serializer (DRF)'."
    echo ""
    exit 1
fi
