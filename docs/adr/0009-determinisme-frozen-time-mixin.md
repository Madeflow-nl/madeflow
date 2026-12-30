# ADR-0009: Determinisme in tests via FrozenTimeMixin, geen freezegun

- **Status**: Geaccepteerd
- **Datum**: 2026-06-10
- **Context**: Het flaky-tests-determinisme-traject (`docs/plans/PLAN_FLAKY_TESTS_DETERMINISME.md`); terugkerende rood-op-een-bepaalde-dag testfalen.

## Context

De testsuite faalde periodiek op specifieke weekdagen of rond middernacht. De oorzaak was bijna nooit de data en bijna altijd de klok: tests die een weekdag of een relatief datumvenster afleiden van de live klok (`timezone.now()`, `date.today()`) worden weekdag- en middernacht-afhankelijk. Daarnaast lekten gedeelde-state-bronnen (process-brede `LocMemCache`, de class-level domain-cache van `TenantRoutingMiddleware`) tussen test-methodes.

Er bestond al een tijd-mock (`ReportsTimeMixin` in `core/test_base.py`), maar die patchte **per view-module** (`orders.views.reports_page.timezone`). Dat lekte zodra de code-tijd uit een niet-gepatchte bron kwam (bewezen in commit `fd44f18b`). Het project heeft één `requirements.txt` zonder dev/test-split, dus een test-only tijd-library zou de productie-lock raken.

De vraag: hoe maken we tijd-afhankelijke tests deterministisch zonder een nieuwe dependency, en hoe voorkomen we dat de discipline terugsluipt?

## Beslissing

### Regel 1: tijd bevriezen via `FrozenTimeMixin` op Django-bronniveau, geen freezegun

Tests die afhankelijk zijn van de huidige datum/tijd erven `FrozenTimeMixin` (`core/test_base.py`). Die patcht `django.utils.timezone.now` én `django.utils.timezone.localdate` op het module-object zelf (niet per view-module), zodat elke caller die `from django.utils import timezone` doet de bevroren waarde ziet. `ReportsTimeMixin` is een dunne subclass voor backwards-compat. Er komt **geen** `freezegun`/`time-machine` als dependency.

Dekking: `timezone.now()` en `timezone.localdate()`. NIET gedekt: rauwe `datetime.date.today()`/`datetime.datetime.now()` (C-type-methodes, niet aan de bron te patchen zonder freezegun). Code die `date.today()` gebruikt en bevroren moet zijn: gebruik `timezone.localdate()`, of mock lokaal met `@patch`, of zet `created_at`/datums expliciet via `.update()`.

### Regel 2: determinisme-guardrail tegen weekdag-afleiding van de live klok

Een AST-architecture-test (`find_weekday_dependent_clock_in_tests` in `tests/architecture_checks.py`, hard-fail in `tests/test_architecture.py`) blokkeert nieuwe `now()/today().weekday()`-afleidingen in TestCase-klassen zonder freeze-mixin/tijd-mock. Bewust scherp afgebakend op de weekdag-afleiding (de bewezen-flaky shape), niet op elke `now()/today()` (dat is meestal onschuldig en zou de halve suite op een allowlist zetten). Bekende legacy staat op de shrink-only `tests/determinism_allowlist.json` (`pad:ClassName`).

## Alternatieven overwogen

1. **`freezegun`/`time-machine` als (dev-)dependency**. Per-test tijd bevriezen met een volwassen library. Afgewezen omdat er één `requirements.txt` zonder dev/test-split is: de dependency zou in de productie-lock belanden. Heroverwegen mag pas als `FrozenTimeMixin` in de praktijk alsnog lekt (Beslissing A-fallback).
2. **Per-view-module patchen voortzetten** (`ReportsTimeMixin`-stijl). Afgewezen omdat het fragiel is: tijd lekt zodra de code-tijd uit een niet-gepatchte bron komt (bewezen in `fd44f18b`).
3. **Guardrail die ALLE rauwe `now()/today()` in test-setup flagt**. Afgewezen omdat ~193 test-klassen onschuldig `order_date=timezone.now()` e.d. in setUp doen; dat bevriest het hele test-oppervlak op een allowlist en zegt dan niets meer.

## Gevolgen

**Positief**
- Tijd-afhankelijke tests zijn deterministisch zonder nieuwe dependency.
- De guardrail voorkomt dat de bewezen-flaky weekdag-afleiding terugsluipt.
- De bron-patch dekt elke `timezone.*`-caller (incl. de reports-view) in één klap.

**Negatief / risico**
- `FrozenTimeMixin` dekt geen rauwe `date.today()`/`datetime.now()` (C-type); die blijven live tenzij lokaal gemockt.
- De guardrail dekt bewust niet kale `date.today()` in setUp (te veel false-positives), alleen de weekdag-afleiding.

**Mitigaties**
- De `date.today()`-gaten worden sociaal gedekt door de conventie in `docs/CONTRIBUTING.md` "### Tests" + code-review; voorkeur is `timezone.localdate()`.

**Open**
- Twee legacy-klassen op de allowlist (`accounts/tests/test_reminders.py:SendOrderRemindersAccountsCommandTest`, `recurring_orders/tests_template_edit.py:UpdateNextRunDateTests`) migreren naar `FrozenTimeMixin` en uit de allowlist halen (die krimpt alleen).

## Aanvulling (22 november 2026): ook geen datumvenster uit de echte klok

De guardrail dekte alleen de weekdag-afleiding. Een tweede vorm bleek net zo breekbaar: een test
die een datum maakt als "vandaag plus of min een aantal dagen" op de echte klok.
`kassa/tests_services_korting_afhalen` maakte een afhaalorder voor "morgen" en zocht hem in de
weeklijst; op zondag valt morgen in de volgende week. De test was zes dagen per week groen en
hield op zondag 22 november het testslot tegen, en daarmee een release.

Besluit: dezelfde aanpak als voor de weekdag, als tweede guardrail.
- `tests/determinism_checks.py` vindt in testklassen zonder `FrozenTimeMixin` of tijd-mock een
  datum uit de echte klok (`timezone.localdate()`, `date.today()`, `now().date()`) die met een
  `timedelta` wordt verschoven, ook via een tussenvariabele of een attribuut op `self`.
- `tests/test_determinism_datumvenster.py` faalt hard op elke nieuwe overtreding.
- De 315 klassen die dit al deden staan onder `datumvenster_allowlist` in
  `tests/determinism_allowlist.json`. De lijst en het getal in de test mogen alleen omlaag, en een
  klasse die niet meer overtreedt moet eraf (aparte test).
- Een tijdstip (`timezone.now() - timedelta(hours=2)`) valt er bewust buiten: dat hangt niet aan
  de kalender en zou de lijst zonder winst vertienvoudigen.

Open: de 315 bestaande klassen zijn niet nagelopen. Een deel is onschuldig (een datum ver in de
toekomst), een deel kan net zo omvallen als de afhaaltest. De lijst is de werkvoorraad.

## Bronnen

- `docs/plans/PLAN_FLAKY_TESTS_DETERMINISME.md` - het traject + Beslissing A
- `core/test_base.py` - `FrozenTimeMixin` + `ReportsTimeMixin`
- `tests/architecture_checks.py` - `find_weekday_dependent_clock_in_tests`; `tests/test_architecture.py` - hard-fail-test; `tests/determinism_allowlist.json` - shrink-only allowlist
- `docs/CONTRIBUTING.md` "### Tests" - de conventie
- ADR-0007 (size-budget + krimpende worklist) - precedent voor het shrink-only allowlist-mechanisme
