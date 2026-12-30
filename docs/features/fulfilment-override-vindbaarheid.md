# Fulfilment-override vindbaarheid (#14)

## Wat het doet

Een klant kan per-klant afwijken van de fulfilment-standaard van zijn klantgroep:
bezorgmodus, gratis-verzending-drempel, minimaal bestelbedrag en besteltijd
vooraf. Vandaag zie je zo'n afwijking alleen door elk klantprofiel los te openen.
Deze feature maakt afwijkingen vindbaar vanuit twee plekken:

- **A** (klantgroep): "N klanten wijken af van deze groep" op de prijscategorie-kaart.
- **B** (klantenlijst): filter "Alleen afwijkend" + een "Override"-markering per rij.

De override-logica zelf (de cascade die de effectieve waarde bepaalt) verandert
niet. Nieuw is alleen een gedeelde **leeslaag** die detecteert welke klanten een
override hebben.

Plan-bron: `docs/plans/PLAN_FULFILMENT_OVERRIDE_VINDBAARHEID.md`. Mockup-anker:
`docs/mockups/fulfilment_override_vindbaarheid.html` (wegwerp, leidend voor layout/copy).

## Waarom

Een bakker stelt klantgroep-standaarden in of beheert klanten en wil in een
oogopslag zien wie van die standaarden afwijkt, zonder elk profiel los te openen.
Een afwijking is bewust losgekoppeld van de groep: verandert de groep morgen, dan
beweegt een override-klant niet mee. Dat onzichtbare verschil willen we tonen.

## Waar de code leeft

- `accounts/services/overridable.py` - `OVERRIDABLE_FIELDS` is de single source of
  truth voor welke velden overrulebaar zijn. `FieldSpec` heeft een `inherit_marker`
  (de waarde die "volgt de klantgroep" betekent: `""` voor de CharField
  `fulfilment_mode`, `None` voor de drie nullables). De sentinel `UNSET` markeert
  een nog niet gezette marker.
- `accounts/services/override_query.py` - de detectie-motor (read-only, geen
  state-wijziging):
  - `overrides_q() -> Q`: OR-conditie "minstens één override ingevuld", opgebouwd
    uit de registry. Tenant-loos; de caller past de tenant-scope toe. Faalt
    fail-closed met `ValueError` als een override-veld geen `inherit_marker` heeft.
  - `deviating_fields(account) -> list[str]`: labels van de velden waarop dit
    account afwijkt, voor de detail-tekst in de UI.

Consumer 1 (COMMIT_2, backend aangesloten) - `customers/views/api.py`
(`customer_list_api`, JSON):

- `_customer_base_queryset` annoteert `has_override` via
  `Exists(CustomerAccount...filter(overrides_q()))` (tenant-scoped) en doet
  `select_related("customeraccount")` voor `deviating_fields`.
- Filter-params via `CustomerListFilterForm` (Django Form, geen rauwe GET):
  - `alleen_afwijkend` (BooleanField) - toont alleen klanten met `has_override=True`.
  - `price_category` (IntegerField, tenant-scoped gevalideerd) - filtert op één groep.
- Elk item in de JSON-response bevat `has_override` (bool) en `deviating_fields`
  (lijst labels, leeg bij klant zonder account).

Consumer 2 (COMMIT_3, frontend aangesloten) - de klantenlijst-UI:

- `core/constants.py` - `has_account` + `has_override` toegevoegd aan
  `CUSTOMER_SORT_KEYS`, zodat de lijst-API op die geannoteerde velden kan sorteren.
- `static/js/customers-list.js` - `overrideFieldsText(item)` maakt de veld-opsomming uit
  `deviating_fields` (voor de tooltip); `accountBadgeClass` geeft de cel-icoon-kleurklasse.
  Sorteren loopt via de gedeelde `sortColumn` uit `list-controller.js`.
- `customer_list_desktop.html` - telefoon-kolom verwijderd; Account, Afwijking en
  Bestellingen hebben **sorteerbare icoon-koppen** (`.dt-flag`): persoon / "≠" / "#"
  (neutraal, `.c-flag--head`) + sort-tri + `data-tooltip`. De cellen tonen per-klant
  icoontjes (`.c-flag`): account groen/grijs, afwijking goud "≠". `.row-deviating`
  randmarkering op de rij.
- `customer_list_mobile.html` - dezelfde cel-icoontjes + `.row-deviating` markering.
- Account-cel-icoon = persoon-SVG (groen actief / grijs inactief); afwijking-cel-icoon =
  "≠" (accent). Uitleg via het globale `[data-tooltip]` (hover/focus, zoals de herhaal-/
  opmerking-icoontjes): account-status resp. "Wijkt af van klantgroep: <veld-namen>".
  Alleen veld-namen, geen waardes (dat zou een extra API-veld vergen, buiten scope).
- `static/css/backoffice/customers-list.css` - `.row-deviating`, `.dt-flag`-kolommen en de
  `.c-flag*`-icoontjes (apart van `orders-list.css` om die god-file niet te belasten).

States: (a) standaard lijst met icoontjes + randmarkering op afwijkende rijen; (b) klik op
een kop-icoon -> sorteren (afwijkers of account-houders bij elkaar); (c) hover/focus op een
icoon -> tooltip met de uitleg.

Ontwerp-noot: t.o.v. de recon-mockup is in COMMIT_3 op verzoek van de gebruiker gekozen
voor compacte vierkante icoontjes met `[data-tooltip]`, is de telefoon-kolom verwijderd en
zijn de kolomtitels vervangen door sorteerbare icoon-koppen (persoon / "≠" / "#"). De
filter-chip "Alleen afwijkend" is geschrapt; vindbaarheid loopt nu via sorteren op de
afwijking-kolom. De API-filter `alleen_afwijkend` (COMMIT_2) blijft bestaan als infra voor
de doorklik vanuit de klantgroep (COMMIT_4), maar wordt in COMMIT_3 niet in de UI gebruikt.

Consumer 3 (COMMIT_4, nog niet aangesloten) - `products/views_settings.py`:
geaggregeerde afwijker-telling per klantgroep, doorklik naar de gefilterde lijst.

## Hoe de detectie werkt

Per override-veld vergelijkt de motor de account-waarde met de inherit-marker van
dat veld. Is de waarde ongelijk aan de marker, dan telt het als afwijking. Het
verschil tussen `""` (leeg tekstveld) en `None` (geen waarde) is daarbij
belangrijk: een nullable veld op `None` betekent "volgt de groep", de CharField op
`""` ook, maar het zijn verschillende markers per veld.

Een override telt ook als de waarde toevallig gelijk is aan de klantgroep-waarde
(de motor kijkt naar de marker, niet naar de groep). Een klant zonder
`CustomerAccount` kan geen override hebben en komt nooit in de detectie voor.

## Hoe je het test

```
python manage.py test accounts.tests_override_query customers.tests_forms customers.tests_api --keepdb -v0 --settings=bakery_backoffice.settings.test
```

## Wat niet te doen

- De cascade-logica in `pricing/services.py` niet aanraken: we lezen de
  override-velden, niet de effectieve waarde.
- `accounts/services/account_settings.py` (write-pad) en de bestaande registry-
  structuur niet refactoren.
- `overrides_q()` zelf geen tenant geven: dat is de verantwoordelijkheid van de
  caller (scoping via `for_tenant(tenant)` of een `OuterRef`-filter).
- Een nieuw override-veld toevoegen zonder `inherit_marker` zetten: de motor faalt
  dan bewust met een `ValueError` in plaats van stilzwijgend verkeerd te detecteren.
