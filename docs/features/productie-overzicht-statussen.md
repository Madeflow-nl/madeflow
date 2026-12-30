# Productie-overzicht: welke bestellingen tellen mee

## Wat het doet
Het productie-overzicht (matrix, productielijst-PDF en de dag-API) toont per
bakdag wat er **gemaakt** moet worden / is. Een bestelling die je voltooit
(`completed`) blijft gewoon in het overzicht staan, zodat de bakker na afloop nog
kan zien wat er die dag gebakken is. Geannuleerde, mislukte en terugbetaalde
bestellingen vallen er wel uit.

## Waarom het bestaat
Productie wordt **live afgeleid** uit de orders; er is (nog) geen vastgelegde
snapshot. Voorheen filterde het overzicht op `PRODUCTION_STATUSES`, dat `completed`
niet bevat. Gevolg: zodra de bakker bestellingen voltooide, verdween de productie
van die dag uit beeld en wist niemand meer wat er gemaakt was. Dat is het probleem
dat dit oplost. De input-kant (ingrediënten-verbruik, SKAL-massabalans) telde
`completed` al wel mee via `REVENUE_STATUSES`; nu lijnt de output-kant daarmee uit.

## Waar de code leeft
- `core/constants.py` → `PRODUCTION_OVERVIEW_STATUSES = PRODUCTION_STATUSES + (completed,)`.
  Bewust een aparte constante: `PRODUCTION_STATUSES` houdt zijn betekenis "wat moet
  er nog gebakken worden" (planning), `PRODUCTION_OVERVIEW_STATUSES` is "wat is er
  voor de bakdag gemaakt" (overzicht/registratie).
- `production/services/_production.py` → `get_order_quantities()` en
  `get_production_context()` filteren op `PRODUCTION_OVERVIEW_STATUSES`. Beide voeden
  matrix, PDF's en dag-API.
- `production/tests/test_production.py` → `ProductionServiceTests`.

## Hoe je het test
```
python manage.py test production.tests.test_production
```

Test namen:
- `test_completed_order_blijft_in_productie_overzicht` - voltooide order blijft
  zichtbaar in zowel `get_order_quantities` als `get_production_context`.

## Wat je hier niet moet doen
- **Niet** `completed` aan `PRODUCTION_STATUSES` zelf toevoegen. Die constante
  betekent "nog te bakken" en er pinnen tests op (`core.test_constants`,
  `orders.tests_order_status`). Gebruik `PRODUCTION_OVERVIEW_STATUSES` voor het
  overzicht.
- **Niet** `cancelled` / `failed` / `refunded` meenemen; die horen niet in de
  productie.
- Let op: dit is een **live afgeleide** weergave, geen onveranderlijke registratie.
  Wordt een order later bewerkt, geannuleerd of van bakdag gewijzigd, dan verandert
  het historische productie-overzicht met terugwerkende kracht mee. Voor een
  audit-vaste SKAL-registratie is een aparte, bevroren snapshot nodig (apart
  traject, nog te beslissen).
- Let op: de **bestellingen-overzicht-PDF** (`production/views.py`,
  `bestellingenoverzicht_pdf`) heeft een eigen, hardcoded statuslijst en filtert op
  `pickup_date` i.p.v. `production_date`. Dat is een ander artefact; raak het niet
  aan zonder eigen scope-besluit.

## Matrixpresentatie en regressiecontrole

`production/services/matrix_context.py` bouwt template-lijsten, ingrediëntenweergave, dagkolommen en JavaScript-data uit de geladen productiecontext. De helpers doen nul queries, bewaren de dagvolgorde en delen dezelfde hoeveelheidsobjecten. Afzonderlijke loaders in dezelfde module bewaren de bestaande query- en statuskeuzes. Persoonlijke tekst behoudt zijn eigen selectie zonder voltooide orders.

Tests: `production.tests.test_services_matrix_context`, `production.tests.test_matrix_contract`, `production.tests.test_matrix_view` en `production.tests.test_matrix_v2`. De contractmodule bewaakt ook de volledige viewquerybasis met recepten, voorraad en beide templates.

`production/forms_matrix.py::MatrixPeriodForm` bindt de periode, custom-grenzen, legacy-keuze en geselecteerde dag. Onbekende periode wordt week; een ontbrekend/ongeldig custom-bereik wordt vandaag; omgekeerde grenzen worden omgewisseld. `MatrixDagForm` blijft de dagvalidatie leveren. PDF-invoer houdt het eigen bestaande pad. De matrixcontracttests dekken ook deze Form rechtstreeks.

## Productielijst-PDF: twee indelingen

`production/pdfs/productielijst_pdf.py` (kop en voet: `productielijst_pdf_kop.py`) maakt het printblad
van de matrix, voor de knop op Productie en voor de print-agent.

- **Tot en met drie dagen: staand.** Per dag Besteld, Los en Totaal onder de dagnaam.
- **Vier dagen of meer: liggend**, tot en met zeven dagen naast elkaar op één blad, met smallere
  getalkolommen. Een langere periode loopt door op een volgend blad. Past "Besteld" niet, dan
  heet de kop "Best." en wordt de vakjeskolom smaller; de week blijft op één blad.
- **Eigen verkooppunten:** heeft een punt in de periode een interne bestelling, dan krijgt elke dag
  een kolom per punt tussen Los en Totaal en is Besteld alleen klanten. Het vel kiest dan zelf
  staand of liggend en desnoods minder dagen per blad (zie `docs/features/eigen-verkooppunten.md`).
- Op elk blad een kop (logo en naam van de bakkerij, periode, "stand van") en een voet met het
  bladnummer. De dag van vandaag is gemarkeerd (kleur, het woord "vandaag" en een lijn om het blok)
  en elke productregel heeft per dag een afvinkvakje rechts van Totaal.
- De letter krimpt van 14pt tot 8pt om alles op één blad te houden. Past het dan nog niet (liggend
  meer dan ongeveer 33 regels, staand meer dan ongeveer 52), dan loopt de tabel door op een tweede
  blad met dezelfde kop; de letter wordt niet kleiner.

Maten, kleuren en de rekensom van de grens: `docs/reference/PRINT_DESIGN_SPEC.md` sectie 7a.
Tests: `production.tests.test_productielijst_pdf`. Het werkvel, de pakbon en de factuur delen
bouwstenen met dit blad en mogen er niet door veranderen: `production.tests.test_pdf_vangnet`.
