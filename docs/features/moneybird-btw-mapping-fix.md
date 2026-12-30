# Moneybird btw-tarief mapping fix

## De bug

Op 2026-06-01 kregen alle 29 naar Moneybird gesyncte Korenschoof-verkoopfacturen 21% btw
in plaats van het juiste 9%/0%. Twee oorzaken, beide in de tarief-mapping:

1. **Breuk vs percentage.** MadeFlow exporteert een tarief als breuk-string
   (`Decimal(5,4)`, bv. `"0.0900"` — zie `orders/services/invoice_service.py`
   en `orders/models/order_line.py`). De opgeslagen Moneybird-mapping gebruikt
   percentage-sleutels (`"9.0"`). De oude lookup deed een exacte string-match
   (`tax_rates.get("0.0900")`) en vond niets. Bij geen match liet `push_invoice`
   het `tax_rate_id` stilletjes weg, waarna Moneybird zijn administratie-default
   (21%) toepaste: een stille verkeerde-btw-factuur.
2. **Sales vs purchase.** `tax_rates.json` bevat zowel `sales_invoice` als
   `purchase_invoice` tarieven met hetzelfde percentage. De oude build-loop
   filterde niet, dus de laatste op een percentage won — vaak het purchase-id.

## De fix

- **Genormaliseerde lookup** (`orders/services/providers/_tax.py`
  `normalize_vat_rate_to_pct` + `is_zero_vat_rate`, gespiegeld van de
  SnelStart-precedent): query én mapping-sleutels gaan naar percentage en matchen
  met tolerantie `0.01`. `"0.0900"` matcht nu de sleutel `"9.0"`.
- **Fail-closed** (`moneybird.py::_build_line_detail`): een non-zero tarief
  zonder mapping-match laat de sync falen (`AccountingSyncError`) i.p.v. een
  factuur met fout tarief aan te maken. Een 0%-regel zonder mapping mag wel door
  (Moneybird 0% is veilig). Dezelfde helper voedt zowel `push_invoice` als
  `push_credit_note`, zodat de regel op één plek staat.
- **Sales-only build** (`orders/services/accounting_tax_setup.py`
  `build_sales_tax_rate_map`): de mapping bevat alleen `sales_invoice`-ids. De
  OAuth-callback (`orders/views/accounting_oauth.py`) gebruikt deze helper;
  COMMIT_2 hergebruikt hem voor de rebuild van reeds-gekoppelde tenants.

## Vervolgfixes (prod-vondsten 2026-06-06)

Bij de re-sync van Korenschoof kwamen via een canary-factuur twee aanvullende problemen
boven die de mapping-fix zelf niet raakten, beide in `_build_line_detail` /
`_build_detail_lines` (`moneybird.py`):

1. **Verzamelfactuur-tussenkoppen.** Een factuur met meerdere orders heeft per
   order een `order_header`-regel zonder btw-tarief. Die werd als btw-regel
   geexporteerd en liet de fail-closed (terecht) de hele sync stoppen op een leeg
   tarief. Fix: `_build_detail_lines` filtert `type == "order_header"` eruit, net
   als de vat-breakdown dat al deed. 17 van de 29 Korenschoof-facturen blokkeerden hierop.
2. **Afrondingsdrift op de stuksprijs.** MadeFlow toont een afgeronde stuksprijs
   (bv. 2,52) maar rekent de regel met de echte prijs (2 x 2,525 = 5,05 in
   `line_total`). De export stuurde de afgeronde stuksprijs maal het aantal,
   waarna Moneybird zelf herrekende (2,52 x 2 = 5,04) en het factuurtotaal centen
   afweek van de verstuurde factuur (449,58 i.p.v. 449,50). Fix: per regel het
   `line_total` (excl) als één post sturen (`amount` = 1), met het aantal in de
   omschrijving. Moneybird rondt de btw dan per regel af net als MadeFlow's
   `line_tax`, en het totaal sluit tot op de cent.

## Structurele opvolger (btw-afronding-plan, COMMIT_6 2026-06-07)

De per-product-aanpak hierboven (regel 47-53: per regel het `line_total` sturen,
Moneybird rekent de btw per regel) is **vervangen**. Sinds MadeFlow de btw centraal
per tarief over het totaal berekent (`pricing.vat`, zie `docs/features/btw-afronding.md`),
stuurt Moneybird nu **EEN regel per btw-tarief** uit `invoice.vat_breakdown`:

- `_build_vat_detail` bouwt per tarief één detail met het **incl-bedrag**
  (`base + amount`) i.p.v. de excl-grondslag, en de factuur krijgt
  `prices_are_incl_tax: true`. Moneybird haalt de btw dan uit het incl-bedrag
  (`incl x tarief/(1+tarief)`) en krijgt exact ons centrale per-tarief-bedrag terug
  - cruciaal voor B2C (webshop, incl-prijzen): een EUR 2,00-brood blijft 2,00, niet
  1,99 (wat de kale excl-grondslag 1,83 x 9% zou geven).
- De `order_header`-skip is niet meer nodig: de vat_breakdown bevat geen headers.
- De genormaliseerde fail-closed tarief-mapping (`_map_tax_rate_id`) blijft ongewijzigd.

De harde acceptatie blijft een **live readback** (canary-factuur teruglezen,
`total_price_incl_tax == invoice.total_incl_vat`); `status=synced` telt niet als bewijs.

## Waar de code leeft

| Onderdeel | Bestand |
|---|---|
| Normalisatie-helpers | `orders/services/providers/_tax.py` |
| Lookup + fail-closed detail-bouw | `orders/services/providers/moneybird.py` (`_map_tax_rate_id`, `_build_line_detail`) |
| Sales-only mapping-build | `orders/services/accounting_tax_setup.py` |
| OAuth-callback gebruikt build | `orders/views/accounting_oauth.py` |

## Hoe testen

`python manage.py test orders.tests_moneybird_btw --keepdb`. De tests gebruiken
bewust het echte breuk-formaat (`"0.0900"`), niet `"9.0"`: de oude
`tests_moneybird_sync`-fixture gebruikte `"9.0"` en maskeerde daardoor de bug
(zie tripwire 2026-06-01 in het plan). Gedekt: 9%/21%/0%-resolutie, fail-closed
bij onbekend non-zero tarief (geen `sales_invoices`-POST), sales-only build, en
een regressie-guard dat percentage- en breuk-input hetzelfde id geven.

## Niet doen

- Geen exacte string-match meer op het tarief-formaat — altijd normaliseren.
- Geen stille fallback bij geen match — non-zero tarief zonder mapping = falen.
- Exact (`exact.py`) en SnelStart (`snelstart.py`) niet aanraken: niet getroffen.
  Exact stuurt btw als bedrag, SnelStart matcht al genormaliseerd met tolerantie.
- Het export-formaat in `invoice_service.py` niet wijzigen — de fix zit in de
  lookup en de Moneybird-mapping, niet in de bron-snapshot.
- `order_header`-regels nooit als btw-regel naar Moneybird sturen (geen tarief).
- Niet de afgeronde stuksprijs maal aantal naar Moneybird sturen — gebruik het
  `line_total` zodat Moneybird niet herrekent en de bedragen tot op de cent
  kloppen met de verstuurde factuur.

## Zie ook

- `docs/features/snelstart-koppeling.md` — de SnelStart-koppeling en de
  `_normalize_rate_to_pct`-precedent die deze fix spiegelt.
- `docs/features/boekhouding-instellingen-tab.md` — de boekhoud-instellingen en
  hoe een koppeling tot stand komt.
