"""Serializer-test-coverage gate (diff-gebaseerd, commit-tijd).

Blokkeert een commit die een NIEUWE top-level class toevoegt aan een
serializer-bestand (``<app>/serializers.py`` of ``<app>/serializers/*.py``)
zonder dat de class-naam voorkomt in een serializer-test van diezelfde app
(``<app>/tests_serializers*.py``, ``<app>/tests/tests_serializers*.py`` of
``<app>/tests/test_serializers*.py``). Sluit de DRF-kant aan op de bestaande
Form-test-coverage (``check_form_test_coverage.sh``): tests in dezelfde commit
voor elke laag waar gebruikersinvoer binnenkomt.

Diff-gebaseerd en forward-looking: alleen nieuw-toegevoegde regels in de staged
diff. De bestaande serializer-classes blijven buiten bereik (bewuste grens; de
gate bewaakt nieuw werk, geen retroactieve schuld - daarom geen allowlist zoals
de Form-gate die wel heeft).

Scope: alleen top-level classes (``^class <Naam>`` op kolom 0). Nested classes
(``Meta``), ingesprongen classes en latere wijzigingen aan bestaande classes
vallen buiten bereik.

De pure functies (``parse_new_serializer_classes``, ``class_has_test``) zijn los
testbaar; ``main()`` haalt de staged diff via git op. Geen Django nodig. Bewust
geen ``meta``/``run`` paar (geen SuperAudit-registratie).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Serializer-bestand: <app-dir>/serializers.py OF onder <app-dir>/serializers/.
# Group 1 = de app-dir (alles voor /serializers), nodig om de test-dir te vinden.
_SERIALIZER_FILE = re.compile(r"^(.+?)/serializers(?:/[^/]+)?\.py$")

# Nieuw-toegevoegde top-level class in een `git diff -U0`: een toegevoegde regel
# (`+`) die op kolom 0 een `class <Naam>` opent. Nested/ingesprongen classes
# (zoals `Meta`) matchen bewust niet.
_ADDED_CLASS = re.compile(r"^\+class (\w+)")

# Diff file-header voor de nieuwe versie van een bestand.
_DIFF_HEADER = re.compile(r"^\+\+\+ b/(.+)$")


@dataclass(frozen=True)
class MissingTest:
    """Een nieuwe serializer-class zonder bijbehorende test."""

    filename: str
    app: str
    classname: str

    def __str__(self) -> str:
        return (
            f"{self.filename}: {self.classname} heeft geen test in "
            f"{self.app}/tests_serializers*.py of {self.app}/tests/test*_serializers*.py"
        )


def parse_new_serializer_classes(diff_text: str) -> list[tuple[str, str, str]]:
    """Lees uit een ``git diff --cached -U0`` tekst de nieuwe serializer-classes.

    Retourneert per nieuw-toegevoegde top-level class in een serializer-bestand
    een tuple ``(filename, app_dir, classname)``. Pure functie: voedbaar met een
    snippet voor de test-of-test.
    """
    results: list[tuple[str, str, str]] = []
    current_file: str | None = None
    current_app: str | None = None

    for line in diff_text.splitlines():
        header = _DIFF_HEADER.match(line)
        if header:
            path = header.group(1)
            match = _SERIALIZER_FILE.match(path)
            if match:
                current_file = path
                current_app = match.group(1)
            else:
                current_file = None
                current_app = None
            continue

        if current_file is None or current_app is None:
            continue

        added = _ADDED_CLASS.match(line)
        if added:
            results.append((current_file, current_app, added.group(1)))

    return results


def class_has_test(classname: str, app_dir: Path) -> bool:
    """True als ``classname`` voorkomt in een serializer-test van de app.

    Zoekt in ``<app>/tests_serializers*.py`` en in ``<app>/tests/`` zowel
    ``tests_serializers*.py`` als ``test_serializers*.py``. Substring-match
    (zoals de form-coverage hook op class-namen), wat import en aanroep dekt.
    """
    candidates: list[Path] = sorted(app_dir.glob("tests_serializers*.py"))
    candidates += sorted((app_dir / "tests").glob("tests_serializers*.py"))
    candidates += sorted((app_dir / "tests").glob("test_serializers*.py"))
    for test_file in candidates:
        try:
            if classname in test_file.read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


def find_violations(diff_text: str, root: Path) -> list[MissingTest]:
    """Combineer: nieuwe serializer-classes zonder test in de app."""
    violations: list[MissingTest] = []
    for filename, app, classname in parse_new_serializer_classes(diff_text):
        if not class_has_test(classname, root / app):
            violations.append(MissingTest(filename=filename, app=app, classname=classname))
    return violations


def _staged_diff() -> str:
    from audit_checks.git_diff import get_diff

    return get_diff("--unified=0", "--no-color", "--", "*.py")


def main() -> int:
    """Scan de staged diff; exit 1 bij een nieuwe serializer-class zonder test."""
    violations = find_violations(_staged_diff(), PROJECT_ROOT)
    if not violations:
        return 0

    print("Serializer-test-coverage: nieuwe serializer-class(es) zonder test:")
    print()
    for violation in violations:
        print(f"  {violation}")
    print()
    print("Voeg in DEZELFDE commit een test toe die de serializer gebruikt, in")
    print("<app>/tests_serializers.py of <app>/tests/tests_serializers.py. Zie CLAUDE.md")
    print("'Form/Serializer tests: verplicht in dezelfde commit'.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
