# Golden file tests

Golden file tests leggen de verwachte output van een berekening vast als
JSON-snapshot en vergelijken die bij elke run strikt met de actuele output.
Gebruikt om regressies te vangen in kritieke berekeningen die tijdens
refactors 1:1 identiek moeten blijven aan productie.

## Wanneer gebruik je ze

- **Financiele berekeningen**: order-totaal, BTW, kortingen, facturen. Een
  cent verschil mag nooit stil doorlekken.
- **Recept-calc**: ingredient hoeveelheden, kostprijs, parent-recept
  uitrollen.
- **Complexe output**: packing slip regels, CSV exports, PDF velden.

Niet voor: simpele booleaanse checks, randomness-afhankelijke output,
of tests met veel tijd-afhankelijkheid (tenzij je de tijd mockt).

## De helper

```python
from tests.golden import assert_golden

def test_something(self) -> None:
    result = some_calculation(...)
    snapshot = {
        "total": result.total,
        "lines": [
            {"name": line.name, "value": line.value}
            for line in result.lines
        ],
    }
    assert_golden("some_calculation_basic", snapshot)
```

`assert_golden(name, actual)` vergelijkt `actual` met
`tests/golden/fixtures/<name>.json`. `Decimal` waarden worden automatisch
als string geserialiseerd (precisie bewaren, geen float rounding).

## Workflow: nieuwe golden toevoegen

1. Schrijf de test, bouw het snapshot-dict, roep `assert_golden("naam", snapshot)`.
2. Draai de test. Die faalt met "fixture bestaat niet".
3. Draai met de update env var om de fixture te genereren:
   ```
   GOLDEN_UPDATE=1 python manage.py test tests.golden.test_my_thing
   ```
4. Open `tests/golden/fixtures/naam.json`, lees wat er in staat. **Klopt
   wat je ziet?** Als nee: test aanpassen, niet de JSON handmatig editen.
5. Draai de test nog eens zonder env var. Nu groen.
6. Commit helper-wijziging + test + fixture samen.

## Workflow: bewuste wijziging (de golden update gebruiken)

Stel je wijzigt een berekening met opzet (nieuwe BTW rate, andere rounding,
extra veld in de snapshot). De test faalt dan met een diff. Controleer de
diff zorgvuldig:

1. Draai de test, lees de diff-output.
2. Is elke verandering verwacht? Ja: update met
   `GOLDEN_UPDATE=1 python manage.py test tests.golden`.
3. Draai `git diff tests/golden/fixtures/` om te zien wat er veranderd is.
   **Dit is je laatste check**: elke regel in die diff is een bewuste
   gedragswijziging.
4. Nee: je hebt een regressie geintroduceerd, fix de code.

De update env var is een expliciete, bewuste handeling. Draai 'm nooit
automatisch in CI.

## Fixture formaat

- JSON, `indent=2`, `sort_keys=True`, `ensure_ascii=False`.
- `Decimal` als string (`"12.50"` niet `12.5`).
- Trailing newline aan het eind (git-friendly).
- Fixture-bestanden horen in `tests/golden/fixtures/` en gaan mee in git.

## Achtergrond

Zie `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 1.7. Doel: vangnet tegen
gedragsregressie in Tier 2.8 (orders/models split) en Tier 3.1 (recipes
rebuild). Plan regel 213: "oude berekeningen moeten 1:1 identiek blijven
met nieuwe, geverifieerd via golden files."
