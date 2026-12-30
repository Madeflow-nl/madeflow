# Rapportage-grafiek (lijngrafiek)

## Wat

De Rapportage-pagina (`/orders/rapportage/`) toont de omzet per tijdbucket als een
vloeiende, MadeFlow-groene SVG-lijngrafiek (lijn + bolletjes + lichte groene
vulling + assen/gridlijnen), in plaats van de oude primitieve CSS-staafjes.

Boven de grafiek staat een inzicht-zin in gewone taal die het verhaal vertelt
("Je omzet groeide deze maand 12% t.o.v. vorige maand. Beste dag: za 17 mei,
EUR 910."), en het hoogste datapunt op de lijn is extra gemarkeerd met een groter
bolletje + label (COMMIT_2).

De KPI-tegels (omzet, bestellingen, gem. orderwaarde) tonen hun trend als een
net afgerond gekleurd pilletje (groen omhoog / rood omlaag) met pijl + percentage
en een gedempt "vs vorige <periode>"-regeltje (COMMIT_3). De "Openstaand"-tegel
krijgt bewust GEEN chip (snapshot, geen trendpercentage) en houdt zijn sub-regel
"X facturen, waarvan Y verlopen".

Een segmented schakelaar (Omzet | Bestellingen) wisselt de getoonde reeks; de hele
kaart volgt mee (lijn, y-as, piek én de inzicht-zin/kop). Een aanwijs-tooltip toont
per datapunt de dag + omzet + aantal bestellingen met een verticale leeslijn (hover
op desktop, tap op mobiel). Beide op bestaande `chartItems` (revenue_excl +
order_count), zonder extra netwerk-call (COMMIT_4).

Dit is de kern (COMMIT_1) + suggesties 1-3 (COMMIT_2-4) van een bredere redesign.
Komende toevoegingen (aparte commits, nog niet in deze code):

- COMMIT_5: BTW-blokken + detail-tabel meetrekken in dezelfde kaarttaal.

## Waarom

Van losse, hoekige blokken met een ruwe staafjesgrafiek naar een samenhangend,
modern overzicht dat in een oogopslag laat zien hoe de omzet loopt. Richting A
(rustig & cohesief) uit de goedgekeurde mockup.

## Waar de code leeft

- `templates/orders/reports.html` - de `.rp-chart-card` met de inline `<svg>` en
  de KPI-tegels met de `.trend-chip` (COMMIT_3, puur markup op bestaande
  trendwaarden; "vs vorige <periode>" via een inline period-map, geen nieuwe JS).
- `static/css/backoffice/reports.css` - `.rp-line-*`-styles + `.trend-chip*`-styles;
  de merk-tokens (`--mf-green`/`--mf-green-dark`/`--chip-red-text`) staan op
  `.page-container` zodat grafiek en chips ze delen; royaler afgeronde kaart met
  zachte schaduw.
- `static/js/reports.js` - de Alpine-component `reportsPage`; spreidt de
  chart-mixin in (`...window.ReportsChart.chartMixin()`). `chartItems` blijft de
  databron. `barHeight` (staafjes) is verwijderd.
- `static/js/reports-chart.js` - **nieuw**. Pure helpers (`scale`, `smoothPath`
  met monotone-cubic + clamp op min/max, `areaPath`, `yTicks`, `nearestPoint`) en
  de composeable `chartMixin()`-factory op `window.ReportsChart`. Geladen als los
  `<script>` VOOR `reports.js`, zodat `reports.js` (>400 regels) netto niet groeit
  (ADR-0001). De inzicht-zin (`insightPrefix`/`insightDelta`/`insightPeakText`,
  `insightVisible`/`insightHasTrend`) en piekmarkering (`peakPoint`/`peakLabel`/
  `peakLabelPos`) zitten ook in deze mixin (COMMIT_2). COMMIT_4 voegt de
  metric-state (`chartMetric`, `_metricKey`/`_metricValue`, `chartHeading`) en de
  tooltip (`onChartMove`/`onChartLeave`/`onChartTap`, `tip*`-helpers via
  `nearestPoint`) toe; alles blijft metric-bewust (revenue_excl ↔ order_count).

## Databron (geen backend-wijziging)

Deze feature is een **frontend-only weergavewijziging op de bestaande backend**.
Er is geen nieuwe aggregatie, geen nieuwe query en geen input-laag. De grafiek
hergebruikt de read-only GET-endpoint `reports_chart_api`
(`orders/views/reports_kpi_api.py`), die per tijdbucket `label`, `date`,
`revenue_excl` en `order_count` levert en al tenant-gescoped + owner-gated is.
`fetchAll()` haalt die data al 1x op; de grafiek leest dezelfde `chartItems`,
zonder extra fetch.

## Renderen (waarom geen `<circle>` via x-for)

Alpine 3 herkent een `<template>` binnen SVG-foreign-content niet als template,
waardoor `<circle>`/`<line>` via `x-for` hun bindings nooit verwerken (headless
geverifieerd met de echte Alpine 3.14.8). Daarom:

- De numerieke geometrie (lijn, vulling, bolletjes, gridlijnen) gaat via
  `<path :d="...">`-strings - nul XSS-oppervlak, want puur getallen.
- De tekst-as-labels gaan via `x-html` op een `<g>` (landt correct in de
  SVG-namespace); labeltekst wordt defensief ge-escaped in `reports-chart.js`.

Mobiel: de kop-rij stapelt (titel boven, schakelaar vol-breed) en de SVG-tekst
(as-/piek-labels) krijgt een grotere `font-size` in viewBox-eenheden, omdat die
anders mee-krimpt met de smalle schaal en onleesbaar klein wordt. De
grafiekhoogte volgt de vaste viewBox-verhouding (760x260).

## States

- Periode "Dag" (1 punt, geen uur-data) -> grafiek verborgen.
- Geen omzetdata -> grafiek verborgen, bestaande lege-state in de tabel.
- Andere periode met 1 punt -> melding "Te weinig gegevens voor een grafiek in
  deze periode." in plaats van een halve lijn.
- Alle waarden 0 -> platte lijn op de baseline, geen vulling onder 0.
- Debiteuren-tab -> geen grafiek (bestaand gedrag).

## Hoe testen

Geen unit-tests (geen backend-/datamodel-wijziging). Verificatie via render-check:
lokaal renderen van `/orders/rapportage/` (desktop + mobiel) en vergelijken met het
visueel anker `docs/mockups/rapportage_redesign_definitief.html` (de hero-grafiek-kaart).

## Niet doen

- Geen externe grafiek-bibliotheek (Chart.js/D3); inline SVG zonder dependency.
- Geen nieuwe aggregatie of backend-/API-wijziging.
- Geen gradients als vulling; alleen bestaande tokens + `--mf-green`.
- `reports.js` (>400) netto niet laten groeien; nieuwe logica in `reports-chart.js`.
- Geen trend-chip op "Openstaand" (snapshot, geen trendpercentage).

## Brutowinst (dec 2026)

De rapportage toont naast omzet de **brutowinst**: omzet excl. btw min de
grondstofkosten volgens het recept. Bron: `orders/services/rapportage_brutowinst.py`.

- Kostprijs per stuk komt uit de rekenmotor: `bereken_product(product, 1)` (per stuk
  op het productgewicht), of bij een product zonder stuksgewicht één hele batch
  gedeeld door het aantal stuks. Op de **huidige** ingrediëntprijzen
  (`Ingredient.cost_per_kg`), niet die van de verkoopdatum.
- **Fail-closed**: geen recept, geen gewicht, een ingrediënt zonder prijs of een
  rekenfout = geen kostprijs (`None`), nooit 0 euro. Die omzet telt niet mee in de
  winst; `cost_coverage_pct` zegt over welk deel van de omzet de marge gaat
  ("over 92% van de omzet").
- Marge = winst / omzet van de regels met kostprijs. Nul-euroregels (weggegeven brood)
  kosten grondstof en drukken dus de winst, zoals in de marge-audit van sept 2026.
- Kostprijzen per product staan tien minuten in de cache
  (`rapportage-kostprijs:<tenant>:<product>`), ook "onbekend"; een nieuwe
  ingrediëntprijs is dus binnen tien minuten zichtbaar.
- API-velden: product- en groeps-API per rij `gross_profit` + `gross_margin_pct`;
  KPI-API `gross_profit`, `gross_margin_pct`, `cost_coverage_pct`,
  `profit_trend_percent`/`profit_trend_direction` en `has_previous` (zonder
  bestellingen in de vorige periode geen trend-chip, geen "0%"); grafiek-API per
  bucket `gross_profit`.

Tests: `orders/tests_services_rapportage_brutowinst.py` (dienst) en
`orders/tests_reports_brutowinst.py` (API-velden).

## Rustige opbouw (dec 2026)

Van boven naar beneden, desktop en mobiel dezelfde volgorde:

1. **Werkbalk**: periode (Dag … Jaar), vorige/volgende, en een knop **Filters**
   (locatie, betaalwijze, kanaal). Filters gelden voor tegels, grafiek én tabel en
   staan daarom hier, niet meer in de tabelkaart. Actieve filters tonen een teller.
2. **Vier gelijke kerncijfers**: omzet excl. btw, brutowinst (met marge-pil en
   dekking), bestellingen, gem. orderwaarde. Geen kleurvlakken meer; trend-chip alleen
   als er een vorige periode is.
3. **Openstaand** als één smalle regel (rood bij verlopen facturen) die naar de tab
   Debiteuren springt; het is geen periodecijfer en dus geen tegel.
4. **Grafiek** (ongewijzigd van vorm) met schakelaar Omzet | Brutowinst |
   Bestellingen. De inzichtzin noemt de piek naar de balk: beste dag/week/maand.
5. **Tabel** per product/groep: omzet, brutowinst, marge (pil, rood onder 60%) en
   aandeel met balkje. Eerst de top 15, daarna "Toon alle N". Op mobiel klapt de
   tabel in tot naam, omzet en marge; aantal en winst staan onder de naam.
6. **Onderaan** de btw van de periode en de toelichting (besteldatum, brutowinst).

Weergave-helpers staan in `static/js/reports-weergave.js` (mixin, zodat `reports.js`
niet groeit). Browser-unittest: `tests-browser/unit/rapportage-talen.spec.js`.

## Lagen in de grafiek (dec 2026)

De legenda zijn knoppen. **Omzet** en **Brutowinst** staan standaard samen op één
euro-as (het gat ertussen is de grondstof); één van beide blijft altijd aan.
**Bestellingen** is een eigen weergave: een tweede y-as zou misleiden.
**Vorige periode** legt dezelfde lijnen gestippeld eronder (tweede fetch van de
grafiek-API met `offset - 1`, dezelfde filters).

Uitlijning per vak: de grafiek-API geeft elke bucket van de periode (dag, maandag of
eerste van de maand), ook zonder omzet; buckets na vandaag krijgen `future: true`. De
lijn van deze periode stopt bij vandaag, de as en de vorige periode lopen door tot het
einde van de periode; een langere vorige periode (6 weekvakken tegen 5) wordt
afgekapt. Per bucket geeft de API ook `costed_revenue` (omzet met kostprijs), zodat de
marge in de tooltip dezelfde is als in de tegel. Kleur brutowinst `--mf-profit`
(#C27A2E), naast `--mf-green` gevalideerd op kleurenblindheid (dE 10,5).

## Wat telt als omzet (productowner, 15 dec 2026: "1a 2a 3a")

Bron: `orders/services/rapportage_periode.py`; de views gebruiken `_rapport_qs` en
`_prognose_qs` uit `orders/views/reports_page.py`.

- **Dag**: standaard de **afhaal-/bezorgdag** (`Coalesce(delivery_date, pickup_date,
  besteldag)`; toonbank en digitaal hebben geen van beide en tellen op de besteldag).
  Knop **Afhaaldag | Besteldag** (`?datum=besteld`). Besteld 30 nov voor 15 dec telt dus
  standaard in december. De boekhoud-exports houden de besteldag (standaard van
  `_base_orderline_qs`).
- **T/m vandaag**: tegels, tabel en grafiek tellen t/m vandaag. Wat al besteld is voor
  na vandaag is **prognose**: KPI-veld `planned_excl`, in de omzettegel "Prognose € X"
  en "€ Y al besteld na vandaag", in de grafiek een fijn gestippelde lijn vanaf het
  laatste punt (`planned_excl` per bucket).
- **Betaald of niet**: alles telt mee, behalve interne bestellingen voor een eigen
  verkooppunt (`created_via="intern"`, uitgesloten in `_base_orderline_qs`: geen verkoop);
  `unpaid_excl` ("waarvan € Z nog niet betaald")
  is de omzet van orders die niet `is_paid` zijn en geen betaalde factuur hebben.
  `nog_niet_betaald(tenant, qs)` haalt de orders op via `Order.objects.for_tenant(tenant)`
  (tenant-scoping-poort).
- **Btw**: overal excl. btw; de kolom Aandeel rekent ook excl.
- **Eerlijke trend**: loopt de periode nog, dan vergelijkt de trend met de vorige
  periode t/m hetzelfde punt (`previous_to`, "vs vorige maand t/m 15 nov"), niet met
  de hele vorige periode.
- Bovenaan staat één vaste regel die dit zegt: "Omzet excl. btw · op
  afhaal-/bezorgdag · t/m vandaag (15 dec) · betaald en nog niet betaald".

Tests: `orders/tests_services_rapportage_periode.py`.
