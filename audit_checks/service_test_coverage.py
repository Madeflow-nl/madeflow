"""Service-test-coverage gate (diff-gebaseerd, commit-tijd).

Blokkeert een commit die een NIEUWE publieke module-level functie toevoegt aan
een service-bestand (``<app>/services.py`` of ``<app>/services/*.py``) zonder dat
de functienaam voorkomt in een service-test van diezelfde app
(``<app>/tests_services*.py`` of ``<app>/tests/test_services*.py``). Trekt de
CLAUDE.md-regel "Form/Serializer tests: verplicht in dezelfde commit" door naar de
service-laag.

Diff-gebaseerd en forward-looking: alleen nieuw-toegevoegde regels in de staged
diff worden bekeken. De ~715 bestaande service-functies en latere wijzigingen aan
bestaande functies blijven buiten bereik (bewuste grens; de gate bewaakt nieuw
werk, geen retroactieve schuld).

Scope: alleen module-level publieke functies (``^def <kleineletter>...``).
Class-methodes (ingesprongen ``def``), private (``_naam``), dunders en
``async def`` vallen buiten bereik (gedocumenteerde grens; services zijn 314
module-functies tegen 37 class-methodes).

De pure functies (``parse_new_service_functions``, ``function_has_test``) zijn los
testbaar met snippets/tmp-dirs; ``main()`` haalt de staged diff via git op en
bedraadt het geheel. Geen Django nodig. Bewust geen ``meta``/``run`` paar, zodat
de SuperAudit-registry (``audit_checks/__init__.py``) deze module niet
auto-registreert.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Service-bestand: <app-dir>/services.py OF onder een <app-dir>/services/ dir.
# Group 1 = de app-dir (alles voor /services), nodig om de test-dir te vinden.
_SERVICE_FILE = re.compile(r"^(.+?)/services(?:/[^/]+)?\.py$")

# Nieuw-toegevoegde module-level publieke functie in een `git diff -U0`:
# een toegevoegde regel (`+`) die op kolom 0 een `def <kleineletter>` opent.
# Ingesprongen (class-methode), `_private`, `__dunder__` en `async def` matchen
# bewust niet.
_ADDED_DEF = re.compile(r"^\+def ([a-z]\w*)\s*\(")

# Diff file-header voor de nieuwe versie van een bestand.
_DIFF_HEADER = re.compile(r"^\+\+\+ b/(.+)$")


@dataclass(frozen=True)
class MissingTest:
    """Een nieuwe publieke service-functie zonder bijbehorende test."""

    filename: str
    app: str
    funcname: str

    def __str__(self) -> str:
        return (
            f"{self.filename}: {self.funcname}() heeft geen test in "
            f"{self.app}/tests_services*.py of {self.app}/tests/test_services*.py"
        )


def parse_new_service_functions(diff_text: str) -> list[tuple[str, str, str]]:
    """Lees uit een ``git diff --cached -U0`` tekst de nieuwe service-functies.

    Retourneert per nieuw-toegevoegde publieke module-level functie in een
    service-bestand een tuple ``(filename, app_dir, funcname)``. Pure functie:
    voedbaar met een snippet voor de test-of-test.
    """
    results: list[tuple[str, str, str]] = []
    current_file: str | None = None
    current_app: str | None = None

    for line in diff_text.splitlines():
        header = _DIFF_HEADER.match(line)
        if header:
            path = header.group(1)
            match = _SERVICE_FILE.match(path)
            if match:
                current_file = path
                current_app = match.group(1)
            else:
                current_file = None
                current_app = None
            continue

        if current_file is None or current_app is None:
            continue

        added = _ADDED_DEF.match(line)
        if added:
            results.append((current_file, current_app, added.group(1)))

    return results


def function_has_test(funcname: str, app_dir: Path) -> bool:
    """True als ``funcname`` voorkomt in een service-test van de app.

    Zoekt in ``<app>/tests_services*.py`` en ``<app>/tests/test_services*.py``.
    Substring-match (zoals de form-coverage hook op class-namen), wat zowel een
    import als een aanroep van de functie dekt.
    """
    candidates: list[Path] = sorted(app_dir.glob("tests_services*.py"))
    candidates += sorted((app_dir / "tests").glob("test_services*.py"))
    for test_file in candidates:
        try:
            if funcname in test_file.read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


def find_violations(diff_text: str, root: Path) -> list[MissingTest]:
    """Combineer: nieuwe service-functies zonder test in de app."""
    violations: list[MissingTest] = []
    for filename, app, funcname in parse_new_service_functions(diff_text):
        if not function_has_test(funcname, root / app):
            violations.append(MissingTest(filename=filename, app=app, funcname=funcname))
    return violations


def _staged_diff() -> str:
    from audit_checks.git_diff import get_diff

    return get_diff("--unified=0", "--no-color", "--", "*.py")


def main() -> int:
    """Scan de staged diff; exit 1 bij een nieuwe service-functie zonder test."""
    violations = find_violations(_staged_diff(), PROJECT_ROOT)
    if not violations:
        return 0

    print("Service-test-coverage: nieuwe service-functie(s) zonder test:")
    print()
    for violation in violations:
        print(f"  {violation}")
    print()
    print("Voeg in DEZELFDE commit een test toe die de functie aanroept, in")
    print("<app>/tests_services.py of <app>/tests/test_services.py. Zie CLAUDE.md")
    print("'Form/Serializer tests: verplicht in dezelfde commit' - dezelfde regel")
    print("geldt nu voor de service-laag (business-logica zonder test = #1 faalmodus).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
