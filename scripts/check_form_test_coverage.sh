#!/usr/bin/env bash
# Pre-commit hook: check dat elke Form class een dedicated test heeft.
#
# Vindt alle `class XxxForm(...)` definities in **/forms.py bestanden en
# checkt of de class-naam voorkomt in een tests_forms.py in dezelfde app.
# Legacy classes zonder test staan in tests/form_test_allowlist.json.
#
# Conform CLAUDE.md regel "Form/Serializer tests: verplicht in dezelfde
# commit". Zonder deze hook is die regel alleen een afspraak.

set -euo pipefail

python3 - <<'PYEOF'
import json
import re
import sys
from pathlib import Path

# ── Config ──────────────────────────────────────────────────────────
SKIP_CLASSES = {"TenantForm", "TenantModelForm", "DutchDecimalField", "SanitizedCharField"}
SKIP_DIRS = {".venv", "__pycache__", "node_modules", "migrations", ".git", ".claude"}

allowlist_path = Path("tests/form_test_allowlist.json")
if allowlist_path.exists():
    data = json.loads(allowlist_path.read_text())
    allowlist = set(data.get("allowlist", []))
else:
    allowlist = set()

# ── Scan ────────────────────────────────────────────────────────────
form_pattern = re.compile(r"^class\s+(\w+)\s*\(", re.MULTILINE)
missing: list[str] = []

for forms_file in sorted(Path(".").rglob("*/forms.py")):
    # Skip irrelevant dirs
    if any(skip in forms_file.parts for skip in SKIP_DIRS):
        continue

    app_dir = forms_file.parent
    # Test files kunnen op meerdere locaties staan:
    # - legacy `<app>/tests_forms.py`
    # - moderne `<app>/tests/test_forms.py` (na tests-package-rebuild zoals
    #   api/tests/, platform_admin/tests/)
    # - per-form split-files `<app>/tests_forms_<feature>.py` (om budget van
    #   tests_forms.py niet voorbij te groeien, ADR-0001)
    tests_file_legacy = app_dir / "tests_forms.py"
    tests_file_pkg = app_dir / "tests" / "test_forms.py"
    split_files = sorted(app_dir.glob("tests_forms_*.py"))

    content = forms_file.read_text()
    test_content = ""
    for tf in [tests_file_legacy, tests_file_pkg, *split_files]:
        if tf.exists():
            test_content += tf.read_text() + "\n"

    # Normalize path for allowlist lookup (strip leading ./)
    rel_path = str(forms_file).lstrip("./")

    for match in form_pattern.finditer(content):
        class_name = match.group(1)
        if class_name in SKIP_CLASSES:
            continue

        allowlist_key = f"{rel_path}:{class_name}"
        if allowlist_key in allowlist:
            continue

        if class_name not in test_content:
            if tests_file_legacy.exists():
                target = str(tests_file_legacy)
            elif tests_file_pkg.exists():
                target = str(tests_file_pkg)
            else:
                target = f"{app_dir}/tests_forms.py (nieuw)"
            missing.append(f"  {rel_path}: {class_name} — geen test in {target}")

# ── Report ──────────────────────────────────────────────────────────
if missing:
    print("Form test coverage: Form classes zonder dedicated test gevonden.")
    print("Voeg tests toe in <app>/tests_forms.py conform CLAUDE.md")
    print("'Form/Serializer tests: verplicht in dezelfde commit'.")
    print()
    print("Of voeg de class toe aan tests/form_test_allowlist.json als het")
    print("een legacy class is waar retroactief tests voor volgen.")
    print()
    for m in missing:
        print(m)
    sys.exit(1)

sys.exit(0)
PYEOF
