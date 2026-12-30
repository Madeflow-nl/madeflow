# ADR-0006: Prijs-storage 6-decimal excl, drie incl-snapshots op OrderLine

- **Status**: Geaccepteerd
- **Datum**: 2026-05-16
- **Context**: Klacht 2026-05-16 dat een product van €2,00 op de webshop als €1,99 verschijnt. Trace toonde aan dat 2-decimal storage van het excl-bedrag voorkomt dat round-trip incl-excl-incl exact is. Zie `docs/plans/PLAN_BTW_ROUND_TRIP_PERMANENT.md`.

## Context

De bakker tikt prijzen in incl BTW (€2,00). De server slaat ze op excl BTW (1,83 bij 9%-categorie). Bij weergave op de webshop wordt 1,83 vermenigvuldigd met 1,09 en afgerond naar 1,99. De 0,000862 die bij de eerste afronding verloren ging, komt niet meer terug. Resultaat: support-meldingen, factuur-discrepanties en wantrouwen ("ik had 2 euro getikt").

Dezelfde drift ontstaat bij `ProductOption.price_adjustment`, `Product.custom_text_fee`, en op orderlines die incl-bedragen voor klant tonen via een berekening uit de excl-kolom. Wat klant op bestelmoment zag is niet keihard vastgelegd: bij een latere prijswijziging zou een herberekende display-prijs uit elkaar lopen met de getoonde prijs.

ADR-0002 legde vast dat DRF Serializers de Form-laag zijn voor JSON-endpoints en dat business rules op twee plekken gecheckt worden (Serializer + Service). Deze ADR bouwt daarop voort: de service-laag is nu ook het exclusieve write-pad voor prijzen, en de cross-field check "exact één van price/price_incl ingevuld op basis van category.display_incl_vat" leeft in zowel de Serializer als de Service.

## Beslissing

Vier regels worden vastgelegd.

### Regel 1: Prijs-storage in 6 decimalen excl BTW

Alle prijs-velden in de database slaan excl BTW op met `decimal_places=6`. Geraakte velden:

- `products.ProductPrice.price` (`max_digits=14, decimal_places=6`).
- `products.ProductOption.price_adjustment` (`max_digits=12, decimal_places=6`).
- `products.Product.custom_text_fee` (`max_digits=14, decimal_places=6`).
- `orders.OrderLine.unit_price` (`max_digits=14, decimal_places=6`).

Conversie incl naar excl gebeurt server-side via `pricing.utils.incl_to_excl()` als canon. De bestaande `pricing.utils.price_excl_to_incl()` blijft de afgeleide retourrichting, met 2-decimal output voor display. Display-rand-afronding (van 6 naar 2 decimaal voor UI, JSON, totalen, Mollie-payment) gaat door de gedeelde helper `pricing.utils.quantize_for_display()`. Geen inline `quantize(Decimal("0.01"))` op andere plekken, geen alternatieve rounding-modes.

Totaal-velden blijven 2 decimaal omdat ze de display-rand zijn (`OrderLine.total_price`, `OrderLine.total_tax`, `Order.total`, etc). Bij het schrijven van deze totalen wordt expliciet door `quantize_for_display()` gehaald.

### Regel 2: Drie incl-snapshots op OrderLine

Op bestelmoment legt de service `orders.services.order_create` drie incl-bedragen vast op `OrderLine`:

- `unit_price_incl`: incl-stukprijs van het product (kolom, 2 decimaal, nullable).
- `custom_text_fee_incl`: incl-prijs van persoonlijke tekst per stuk (kolom, 2 decimaal, nullable).
- `selected_options[i].price_incl`: per optie de incl-toeslag (key in bestaande JSON, 2 decimaal als string).

Snapshots zijn keihard. Edits raken alleen het bedrag van de nieuw toegevoegde regel; bestaande regels behouden hun originele snapshot, ook bij latere prijswijziging op het product. Quantity-wijziging raakt `unit_price_incl` niet, alleen `total_price` (opnieuw berekend met dezelfde unit-incl). Reden: factuur en pakbon moeten exact tonen wat klant zag, en een edit is geen prijscorrectie.

Voor display_incl_vat=False (B2B) zijn deze drie velden NULL. Properties op het model lezen kolom-als-niet-NULL, anders fallback naar de oude formule. Historische orders zonder snapshot blijven zo intact.

### Regel 3: Dual-payload-tolerantie tijdens deploy

De DRF-serializer `api/serializers/product_mgmt.py` accepteert zowel `price` (excl, legacy) als `price_incl` (nieuw, voor display_incl_vat=True). De service `products/services/pricing_write.py` kiest welke gebruikt wordt op basis van `category.display_incl_vat`. Bij beide payload-vormen tegelijk: `price_incl` heeft voorrang, log warning.

Reden: tijdens de rolling deploy en bij rollback kan oude JS + nieuwe backend, of nieuwe JS + oude backend draaien. Idem voor toekomstige clients (POS, mobiele app) die niet gelijk meegaan. Backward-compatible accepteren voorkomt downtime en geeft rollback-vrijheid.

### Regel 4: Service-deur met witte lijst

Het exclusieve write-pad voor `ProductPrice`, `ProductOption.price_adjustment` en `Product.custom_text_fee` is `products/services/pricing_write.py`. Direct `ProductPrice.objects.create/save/update` is verboden buiten de witte lijst:

- `products/services/pricing_write.py` (de service zelf).
- `core/tests_seed_demo.py` (demo seed; geen klant-flow).
- Alle `*/tests*.py` en `tests/` (unit-tests mogen direct schrijven voor opzet).
- Alle `*/migrations/*.py` (Django data-migraties moeten direct kunnen).

Een arch-test in `products/tests_architecture.py` bewaakt dit en faalt loud bij regressie. Witte-lijst-uitbreiding vereist motivering in commit-bericht, niet stilletjes.

## Alternatieven overwogen

1. **Integer cents storage** (Stripe-stijl, prijs als `int` aantal centen). Afgewezen: vereist migratie van honderden bestaande callers die `Decimal` verwachten, plus refactor van alle BTW-berekeningen en factuur-totalen. De kosten/baten klopt niet voor onze huidige schaal. `Decimal(6)` lost het round-trip-probleem zonder die migratie.

2. **Reconstructie van bedoelde incl-prijzen via data-migratie** (achteraf rekenen wat bakker waarschijnlijk bedoelde). Afgewezen door gebruiker op 2026-05-16: "ik hertik wel voordat het huilen wordt". Gokken naar bedoelde waarden is risicovoller dan padding plus handmatige correctie van de paar drift-records.

3. **Eén all-in incl-snapshot op OrderLine in plaats van drie aparte velden**. Afgewezen omdat refund- en correctie-flows op opties of custom_text apart granulariteit nodig hebben. Drie velden maakt latere uitbreiding (deelrefund per component) mogelijk zonder schema-migratie.

4. **Backend deployed in een hard cutover zonder dual-payload-tolerantie**. Afgewezen: rolling-deploy tussen backend en JS zou downtime of submit-fouten geven, en rollback van JS zonder backend-rollback zou breken. De extra serializer-regel is goedkoop tegen het deploy-risico.

5. **Geen service-deur, alleen tests-as-discipline**. Afgewezen: bestaande godfiles (orders/models.py, api/views.py) tonen dat alleen discipline niet werkt op de schaal van honderden Python-bestanden. Een arch-test is goedkoop, eenmalig, en automatisch.

## Gevolgen

**Positief**

- Round-trip incl-excl-incl is wiskundig exact tot op 0,000001 cent.
- Snapshots op OrderLine maken facturen en pakbonnen retroactief consistent met wat klant zag.
- Service-deur voorkomt regressie van prijs-write-discipline.
- Dual-payload-tolerantie geeft deploy- en rollback-vrijheid; toekomstige clients (POS, mobiel) kunnen los uitrollen.
- `quantize_for_display()` als single source of truth voorkomt drift-bron-explosie als in `docs/features/btw-afronding-fix.md` (zeven plekken met dezelfde inline-formule).

**Negatief / risico**

- Migratie van excl-precisie raakt drie modellen plus een data-migratie. Bij bestaande prod-data klein (single-tenant), maar wel een DDL-impact.
- Drie nieuwe incl-snapshotvelden op OrderLine vergroten het schema. Aangezien ze nullable zijn en geen indexen nodig hebben, is de impact minimaal.
- Witte lijst kan over tijd uitdijen. Discipline van motivering in commit-bericht is mens-afhankelijk.

**Mitigaties**

- `pricing/tests_round_trip_invariant.py` met drie testklassen (helper-precisie, DB-invariant op echte records, model-meta-precisie) faalt loud bij regressie.
- Property-fallback op OrderLine houdt historische orders correct werkend zonder data-migratie achteraf.
- Arch-test druk WHITELIST als frozenset in code, zodat uitbreiding zichtbaar is in diff.
- Twee deploy-blokken (backend met dual-payload, daarna OrderLine + JS) met smoke-test op feature-server tussen blokken.

**Open**

- Recipe-ingredient-pricing (`recipes/`) gebruikt eigen kostprijs-berekening. Niet in scope tenzij blijkt dat het doorlekt naar klant-zichtbare prijzen.
- POS / kassa-flow erft via ProductPrice automatisch de fix, maar de pre-flight grep in COMMIT_7 verifieert dit.
- Latere uitbreiding naar deel-refund per optie/custom_text component is door deze ADR voorbereid; concrete UI volgt in een aparte feature.

## Vervolg: btw per tarief over het totaal (toegevoegd 2026-06-07)

Het btw-afronding-plan (`docs/plans/PLAN_BTW_AFRONDING_CONSISTENT.md`,
`docs/features/btw-afronding.md`) bouwt additief op deze ADR voort. Twee dingen
worden hier expliciet vastgelegd; er wordt niets aan de bovenstaande vier regels
herschreven.

### Pricing.vat is dé btw-over-het-totaal-afrond-plek

Waar Regel 1 `quantize_for_display()` als single-source voor de DISPLAY-rand
vastlegt, is `pricing.vat` nu de single-source voor de btw-AFRONDING over het
totaal: groepeer de grondslag per tarief en rond de btw in één keer af met
ROUND_HALF_UP (excl-stand voor B2B, incl-stand voor B2C). Order, factuur,
creditnota, dagomzet en de drie boekhoudkoppelingen roepen allemaal deze ene
functie aan in de stand van de order (`orders.services.vat_mode`). Een arch-test
`pricing/tests_vat_borging.py` borgt dat er geen tweede afrond-plek (kale
`round()`/`.quantize()` op btw) buiten `pricing/` insluipt.

### Afweging: pakbon-per-regel mag ≤1 cent afwijken van het factuurtotaal (optie a, geaccepteerd)

De pakbon toont per regel het incl-bedrag dat de klant op bestelmoment zag (de
incl-snapshots uit Regel 2; som van de regel-incls). De factuur en het
order-totaal komen nu PER TARIEF over het hele document. Voor B2C zijn die gelijk
(incl-stand totaal = som van de regel-incls). Voor B2B kan het per-tarief-totaal
≤1 cent afwijken van de som van de per-regel-btw.

**Beslissing: optie a - accepteren.** De pakbon blijft per-regel tonen wat de klant
zag (Regel 2), de factuur boekt het juridisch correcte per-tarief-totaal. Het
verschil is hooguit 1 cent op een B2B-document, bewust en uitlegbaar. We verhuizen
de pakbon NIET naar een per-tarief-totaal (optie b): dat zou de "wat klant zag"-
belofte van Regel 2 breken voor een immateriële cent.

### Bekend open ≤1-cent-item: SnelStart-dagomzet

De dagomzet-`vat_breakdown.amount` gaat per tarief (Moneybird/Exact boeken daaruit),
maar `category_breakdown.tax` (per grootboekrekening) blijft analytisch per-regel.
SnelStart's dagomzet-boeking leest die category-tax en kan daardoor ≤1 cent van
Moneybird/Exact afwijken op de DAGOMZET. Bewust niet in dit borging-blok gefixt
(geen functionele wijziging hier); kandidaat voor een losse dagomzet-provider-fix.

## Bronnen

- `docs/plans/PLAN_BTW_ROUND_TRIP_PERMANENT.md` - bron-plan met 11 commits.
- `docs/features/btw-round-trip-permanent.md` - feature-doc met code-paden.
- `docs/features/btw-afronding-fix.md` - eerdere fix (eerste laag, BTW-afronding per stuk i.p.v. per regel). Deze ADR bouwt daarop voort aan de input-kant.
- `docs/adr/0002-drf-serializer-als-form-equivalent.md` - Regel 1 (Serializer = Form-equivalent) en Regel 2 (business rules in 2 lagen). Deze ADR breidt dit toe naar prijs-writes.
- `pricing/utils.py` - locatie van `price_excl_to_incl`, en in deze feature de toegevoegde `incl_to_excl` en `quantize_for_display`.
- `api/views/product_mgmt.py` en `api/serializers/product_mgmt.py` - DRF-pad voor product-prijs-writes.
- `orders/models/order_line.py` - drie incl-snapshotvelden plus property-fallback.
- `orders/services/order_create.py` en `order_edit.py` - service-laag die snapshots vult.
- een intern runbook (niet in de open-source-uitgave) - operationele procedure voor de uiteindelijke prod-deploy.
