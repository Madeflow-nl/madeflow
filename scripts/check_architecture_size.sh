#!/usr/bin/env bash
# Pre-commit hook: architecture file-size budget check.
#
# Roept tests.architecture_checks.check_size_violations direct aan via een
# pure Python invocation, zonder Django setup. Draait in milliseconden zodat
# het veilig op elke commit mee kan.
#
# Rationale: zonder deze hook wordt de file-size check pas gevangen bij
# `python manage.py test tests.test_architecture`, wat mensen gemakkelijk
# overslaan tijdens commit time. Gevolg: backstop-overschrijdingen belanden
# stil op main en vergroten de god-files verder. Zie ADR-0007.
#
# Bij violation: splits de file. De per-extensie backstop is een hard plafond,
# geen ophoogbaar getal; de worklist is bevroren legacy die alleen krimpt.

set -euo pipefail

python3 - <<'PYEOF'
import sys
from pathlib import Path

from tests.architecture_checks import SIZE_VIOLATION_HELP, check_size_violations, load_baseline

data = load_baseline()
violations = check_size_violations(
    Path.cwd(),
    set(data["exemptions"]) | set(data["worklist"]),
    data["default_max_lines"],
    data["default_max_lines_by_ext"],
)

if violations:
    print(SIZE_VIOLATION_HELP)
    print()
    for v in violations:
        print(f"  {v}")
    sys.exit(1)

sys.exit(0)
PYEOF
