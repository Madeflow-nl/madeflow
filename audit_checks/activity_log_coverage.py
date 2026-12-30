"""Activity-log-coverage gate (diff-gebaseerd, commit-tijd).

Blokkeert een commit die een NIEUWE publieke module-level functie toevoegt aan
een service-bestand (``<app>/services.py`` of ``<app>/services/*.py``) die
modellen muteert, zonder dat de body een audit-log-aanroep bevat en zonder
expliciete marker. Dwingt de CLAUDE.md-conventie "Observability: betekenisvolle
gebruikersactie krijgt log_activity in dezelfde commit" af - de laatste
CLAUDE.md-conventie zonder gate.

Mutatie-heuristiek (bewust smal, gekalibreerd): de body bevat ``.save(``,
``.delete(``, ``.objects.create(``, of ``.update(`` op een regel die ook
``objects``, ``queryset`` of ``qs.`` bevat. Een kale ``.update(``-match zou
``dict.update()`` in pure berekenfuncties als false positive vangen.

Pass-voorwaarden (een van beide volstaat):
1. de body roept ``log_activity(`` aan of een domein-wrapper die matcht op
   ``log_<woord>(`` (bv. ``log_kassa_retour(``, zie ``orders/services/audit.py``);
2. de body bevat de marker-regel ``# audit: geen gebruikersactie - <reden>``
   (IN de functie-body, niet erboven; de reden is verplicht). De marker is de
   zichtbare-keuze-route voor cron-commands en systeem-services die zonder
   gebruikersactie muteren.

Diff-gebaseerd en forward-looking: alleen nieuw-toegevoegde functies in de
staged diff (``+def`` op kolom 0) worden bekeken. Bestaande functies die een
extra mutatie-regel krijgen blijven buiten bereik (bewuste grens, zelfde keuze
als de service-test-coverage gate: nieuw werk bewaken, geen retroactieve
schuld). Body-afbakening: opvolgende ``+``-regels die ingesprongen, leeg of
signatuur-vervolg (``)``/``]``/``}`` op kolom 0) zijn; een andere kolom-0-regel,
hunk-header of file-header beeindigt de body.

Scope-grenzen (zelfde als het precedent ``service_test_coverage.py``): alleen
module-level publieke functies; class-methodes (ingesprongen ``def``), private
(``_naam``), dunders en ``async def`` vallen buiten bereik.

Kalibratie (week-diff v2.19.2..feature, 2026-06-13, geakkordeerd): 79 nieuwe
publieke service-functies, 20 vangsten (waaronder het bekende kassa-log-gat dat
elders al gedicht was - de heuristiek vond het zelf), 0 dict.update-false-
positives; de brede ``.update(``-match had die week ook 0 extra gevangen, de
smalle variant blijft de veilige keuze.

Pure functies los testbaar met diff-snippets, geen Django en geen filesystem
nodig. ``main()`` haalt de staged diff via git op. Bewust geen ``meta``/``run``
paar, zodat de SuperAudit-registry (``audit_checks/__init__.py``) deze module
niet auto-registreert.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

# Service-bestand: <app-dir>/services.py OF onder een <app-dir>/services/ dir.
_SERVICE_FILE = re.compile(r"^(.+?)/services(?:/[^/]+)?\.py$")

# Nieuw-toegevoegde module-level publieke functie in een `git diff -U0`:
# een toegevoegde regel (`+`) die op kolom 0 een `def <kleineletter>` opent.
# Ingesprongen (class-methode), `_private`, `__dunder__` en `async def` matchen
# bewust niet.
_ADDED_DEF = re.compile(r"^\+def ([a-z]\w*)\s*\(")

# Diff file-header voor de nieuwe versie van een bestand.
_DIFF_HEADER = re.compile(r"^\+\+\+ b/(.+)$")

# Mutatie-heuristiek: direct (altijd raak) en .update( alleen in queryset-context.
_MUTATION_DIRECT = re.compile(r"\.save\(|\.delete\(|\.objects\.create\(")
_UPDATE_CALL = re.compile(r"\.update\(")
_QUERYSET_CONTEXT = re.compile(r"objects|queryset|\bqs\.")

# Audit-log-aanroep: log_activity( of een log_<woord>(-wrapper. Matcht niet op
# logger.info( (geen underscore na "log").
_LOG_CALL = re.compile(r"\blog_[a-z]\w*\s*\(")

# Marker met verplichte reden-tekst na de hyphen; lege marker telt niet.
_MARKER = re.compile(r"# audit: geen gebruikersactie - \S")


@dataclass(frozen=True)
class NewServiceFunction:
    """Een nieuw-toegevoegde publieke service-functie met haar body-tekst."""

    filename: str
    funcname: str
    body: str


@dataclass(frozen=True)
class MissingActivityLog:
    """Een nieuwe muterende service-functie zonder log-aanroep en zonder marker."""

    filename: str
    funcname: str

    def __str__(self) -> str:
        return f"{self.filename}: {self.funcname}() muteert zonder audit-log of marker"


def _is_body_line(content: str) -> bool:
    """True als deze toegevoegde regel (zonder ``+``) bij de huidige functie hoort.

    Ingesprongen of lege regels zijn body; ``)``/``]``/``}`` op kolom 0 is
    signatuur- of literal-vervolg. Elke andere kolom-0-regel (volgende def,
    decorator, constante) beeindigt de functie.
    """
    if not content:
        return True
    return content[0].isspace() or content[0] in ")]}"


def parse_new_service_functions(diff_text: str) -> list[NewServiceFunction]:
    """Lees uit een ``git diff --cached -U0`` tekst de nieuwe service-functies.

    Retourneert per nieuw-toegevoegde publieke module-level functie in een
    service-bestand een ``NewServiceFunction`` met de body als tekst. Pure
    functie: voedbaar met een snippet voor de test-of-test.
    """
    results: list[NewServiceFunction] = []
    current_file: str | None = None
    lines = diff_text.splitlines()
    index = 0

    while index < len(lines):
        line = lines[index]
        header = _DIFF_HEADER.match(line)
        if header:
            path = header.group(1)
            current_file = path if _SERVICE_FILE.match(path) else None
            index += 1
            continue

        if current_file is None:
            index += 1
            continue

        added = _ADDED_DEF.match(line)
        if not added:
            index += 1
            continue

        body_lines: list[str] = []
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            if not candidate.startswith("+") or candidate.startswith("+++"):
                break
            content = candidate[1:]
            if not _is_body_line(content):
                break
            body_lines.append(content)
            cursor += 1

        results.append(
            NewServiceFunction(
                filename=current_file,
                funcname=added.group(1),
                body="\n".join(body_lines),
            )
        )
        index = cursor

    return results


def function_mutates(body: str) -> bool:
    """True als de body een model-mutatie bevat volgens de smalle heuristiek."""
    for line in body.splitlines():
        if _MUTATION_DIRECT.search(line):
            return True
        if _UPDATE_CALL.search(line) and _QUERYSET_CONTEXT.search(line):
            return True
    return False


def function_logs_activity(body: str) -> bool:
    """True als de body ``log_activity(`` of een ``log_<woord>(``-wrapper aanroept."""
    return _LOG_CALL.search(body) is not None


def function_has_marker(body: str) -> bool:
    """True als de body de marker ``# audit: geen gebruikersactie - <reden>`` bevat."""
    return _MARKER.search(body) is not None


def find_violations(diff_text: str) -> list[MissingActivityLog]:
    """Combineer: nieuwe muterende service-functies zonder log-aanroep of marker."""
    violations: list[MissingActivityLog] = []
    for function in parse_new_service_functions(diff_text):
        if not function_mutates(function.body):
            continue
        if function_logs_activity(function.body) or function_has_marker(function.body):
            continue
        # Expliciet productbesluit voor de ongeboekte bestelling van een Nepalese tenant.
        # De land- en eigenaarscheck en de gekoppelde signalen vallen onder de servicetests.
        if (
            function.filename == "orders/services/order_delete.py"
            and function.funcname == "verwijder"
            and "with geen_audit():" in function.body
        ):
            continue
        violations.append(
            MissingActivityLog(filename=function.filename, funcname=function.funcname)
        )
    return violations


def _staged_diff() -> str:
    from audit_checks.git_diff import get_diff

    return get_diff("--unified=0", "--no-color", "--", "*.py")


def main() -> int:
    """Scan de staged diff; exit 1 bij een muterende functie zonder log of marker."""
    violations = find_violations(_staged_diff())
    if not violations:
        return 0

    print("Activity-log-coverage: nieuwe muterende service-functie(s) zonder audit-log:")
    print()
    for violation in violations:
        print(f"  {violation}")
    print()
    print("Twee uitwegen, in DEZELFDE commit:")
    print("  1. Roep log_activity(...) aan (core/services/activity_log.py) of een")
    print("     log_<naam>(-domein-wrapper (zie orders/services/audit.py).")
    print("  2. Geen gebruikersactie (cron/systeem)? Zet de marker-regel")
    print("     '# audit: geen gebruikersactie - <reden>' IN de functie-body.")
    print("Zie CLAUDE.md 'Observability': betekenisvolle gebruikersactie krijgt")
    print("log_activity in dezelfde commit (voedt het support-snapshot).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
