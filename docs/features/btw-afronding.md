# BTW-afronding (centrale module)

## De canonieke methode

BTW wordt **per tarief over het totaal** berekend en in **een keer** afgerond
met `ROUND_HALF_UP`: groepeer de regelbedragen per btw-tarief, tel per tarief op,
en rond dan pas af. Niet per regel afronden en dan optellen.

Er zijn **twee standen**, allebei per tarief over het totaal:

- **excl** (`prices_include_vat=False`, B2B/zakelijk): de regelbedragen zijn excl
  btw; `btw = (som-excl * tarief).quantize(CENTS, ROUND_HALF_UP)`. Dit matcht
  Moneybird per constructie, want **Moneybird rekent zelf `basis * tarief`** (we
  sturen alleen de basis + het tarief, geverifieerd `moneybird.py:122-128`).
- **incl** (`prices_include_vat=True`, B2C/webshop): de regelbedragen zijn incl
  btw (wat de klant betaalde); `btw = (som-incl * tarief/(1+tarief))` afgerond,
  `basis = som-incl - btw`. Daardoor blijft het incl-totaal exact gelijk aan wat
  de klant zag: een brood van EUR 2,00 blijft 2,00 (de excl-stand zou daar 1,99
  van maken, want de opgeslagen excl 1,83 is al afgerond vanaf 1,834862).

De stand wordt op **één plek** bepaald: `orders.services.vat_mode.order_prices_include_vat(order)`.
Order, factuur, creditnota, dagomzet en de providers gebruiken die helper en geven
het resultaat door aan `pricing.vat`, zodat ze nooit van stand verschillen.

## Waarom

- **Norm**: per-regel en per-totaal zijn allebei toegestaan mits consequent,
  maar de gangbare en toekomstvaste methode (UBL/Peppol/ViDA) is per tarief over
  het totaal met rekenkundig afronden (ROUND_HALF_UP). Conform de Belastingdienst.
- **Consistentie**: order, factuur, creditnota, dagomzet en de drie
  boekhoudkoppelingen (Moneybird/Exact/SnelStart) roepen allemaal dezelfde
  functie aan over dezelfde regels. Zelfde input + zelfde functie = zelfde
  uitkomst. Daarmee kan het 1-cent-verschil tussen order en factuur (het
  herhaalde "5e-drama") per constructie niet meer ontstaan.

Visuele uitleg: `docs/mockups/btw-afronding-volledig.html`.

## Waar de code leeft

`pricing/vat.py` - pure functies, Decimal in/out, geen model-imports, geen HTTP,
geen side effects. Sluit aan op `pricing/utils.py` (zelfde `ROUND_HALF_UP`,
hergebruikt de `CENTS`-constante).

- `compute_vat_breakdown(lines, *, prices_include_vat=False) -> dict[Decimal, VatBucket]`:
  per-tarief `VatBucket(base_excl, vat)`, gesorteerd op tarief.
- `compute_totals(lines, *, prices_include_vat=False) -> (total_excl, total_vat, total_incl)`:
  `total_vat` is de som van de per-tarief-btw uit de breakdown (geen tweede
  afronding), dus `sum(breakdown.vat) == total_vat` geldt altijd. In de incl-stand
  is `total_incl` exact gelijk aan de som van de incl-regels.

`lines` is een iterabele van `(amount: Decimal, rate: Decimal)`-tuples; `amount`
is excl btw in de excl-stand en incl btw in de incl-stand. `rate` is een fractie
(`0.09` voor 9%). `VatLine` is een leesbare NamedTuple-alias maar kale tuples
werken net zo goed.

De **mode-helper** `orders.services.vat_mode` leeft in de orders-laag (niet in
`pricing/vat.py`, die blijft puur). `lines_include_vat(order, lines)` leidt de stand
af uit reeds-geladen regels (`OrderLine.unit_price_incl is not None`; B2C-regels
hebben dit gevuld), met fallback op de prijscategorie van de klant voor legacy-regels.
`order_prices_include_vat(order)` is de variant die de regels zelf laadt.

## Wie roept het aan

- **Factuur** (`orders/services/invoice_service.py`): `_build_vat_breakdown` en
  `_calculate_totals` zijn dunne wrappers om `pricing.vat`. De stand wordt 1x per
  factuur bepaald via `order_prices_include_vat(locked_orders[0])` (1 factuur = 1
  klant = 1 stand) en doorgegeven aan de wrappers. `_vat_lines_from_snapshot`
  voedt per regel het tarief plus: in de excl-stand `line_total` (excl), in de
  incl-stand `line_total + line_tax` (= incl, wat de klant betaalde). `order_header`-regels
  worden overgeslagen. Een verzamelfactuur rondt zo per tarief over de HELE factuur,
  niet per order. De per-tarief-breakdown is de autoritatieve bron: `invoice.total_vat`
  is NIET per definitie gelijk aan `sum(line_items[].line_tax)` (per-regel), en in de
  incl-stand is `invoice.total_excl_vat` de uit-incl-afgeleide grondslag (niet per se
  de som van de display-regel-excls) - dwing die gelijkheden nergens af. Bestaande
  facturen zijn bevroren snapshots en blijven ongemoeid.
- **Order** (`orders/services/order_vat.py:compute_order_totals` + `order.recalculate_totals`):
  het order-TOTAAL komt per tarief via dezelfde module + stand als de factuur, dus
  `order.total == factuurtotaal` per constructie. De per-regel `total_tax` blijft als
  grondslag/display op de OrderLine. Tarief-fallback (`tax_rate` NULL ->
  `product.vat_category.rate`) is identiek aan de factuur.
- **Integriteitscheck** (`orders/services/integrity.py`): `_check_order_total_mismatch`
  en `_fix_order_total_mismatch` berekenen het verwachte totaal via
  `compute_order_totals` (per tarief), zodat ze niet tegen de afrondmethode invechten.
  De tolerantie blijft 0.02 (NIET verhoogd). Per-order 1 query (audit, geen hot path).
- **Creditnota** (`orders/services/credit_note_service.py`): de breakdown + totalen
  lopen via dezelfde factuur-helpers (`_build_vat_breakdown` / `_calculate_totals`),
  in de stand van de oorspronkelijke order (`order_prices_include_vat(invoice.orders.first())`).
  Een regel wordt gecrediteerd op zijn snapshot-`line_total`/`line_tax` (volledige
  regel = exact, deel-credit naar rato), NIET op een herberekening uit de display-stuksprijs.
  Daardoor is een volledige creditnota per constructie de exacte negatieve factuur.
  Shipping telt mee in de breakdown (consistent met de factuur).
- **Order-edit** (`orders/services/order_edit.py`): bij een prijswijziging wordt de
  btw canoniek uit de incl-prijs gehaald met het tarief van de regel
  (`incl * tarief/(1+tarief)`), geen ratio-schaling. Het ordertotaal komt daarna
  per tarief uit `recalculate_totals`.
- **Dagomzet** (`orders/services/daily_revenue.py`): de grondslag (excl) + category-breakdown
  worden per regel opgeteld, maar de btw komt PER TARIEF: per order, in de stand van die
  order (`lines_include_vat`), via `compute_vat_breakdown` - over de dag opgeteld. Daardoor
  sluit de dagomzet-btw met de factuurstroom van dezelfde orders. `total_vat` en
  `vat_breakdown.amount` zijn per-tarief. In de incl-stand is de grondslag per order per
  tarief `incl - btw` (sinds PLAN_DAGOMZET_CENT, 12 nov 2026): de afrondingscent t.o.v.
  de regelsom landt op de categorie met de grootste regel, en `category_breakdown.tax`
  gaat er even ver tegenin, zodat `excl_vat + tax` het betaalde bedrag is. Bedoeld,
  niet terugrepareren; zie `docs/features/dagomzet-robuust.md`. De regelsom staat apart in
  `DailyRevenue.lines_excl_vat`. In de excl-stand blijft alles per regel.
- **Order-split** (`orders/services/order_split.py`): de children zijn een PARTITIE
  van de parent. De grondslag wordt per regel verdeeld (rest-correctie op de laatste
  child) en het parent-totaal + de parent-btw worden naar rato van de grondslag over
  de children verdeeld (rest op de laatste child). Zo geldt `sum(children) == parent`
  EXACT, zonder verloren/dubbele cent. De children krijgen GEEN verse per-tarief-recalc
  (dat zou per child opnieuw afronden). De child-regels erven `unit_price_incl` zodat
  ze dezelfde stand detecteren als de parent.
- **Actiekorting** (`promotions/services/discount.py`, `docs/features/actiecodes.md`): het
  kortingsbedrag (euro, `percentage_of`, of `sats_to_eur` met de BTCPay-koers, ROUND_HALF_UP in
  `pricing/vat.py`) wordt met `allocate_pro_rata` over de productregels verdeeld en bevroren in
  `total_price`/`total_tax` van die regels; de btw per regel volgt via `vat_from_incl` (incl) of
  `vat_on_excl` (excl). Het ordertotaal komt daarna gewoon uit `recalculate_totals`, dus factuur,
  creditnota, dagomzet en split rekenen zonder eigen kortingslogica. `unit_price` blijft de
  catalogusprijs; `OrderLine.promo_discount` is alleen weergave.

## Hoe testen

`python manage.py test pricing.tests_vat --keepdb`. De tests dekken: 0%-tarief,
lege lijst, gemengde tarieven, halve-cent-grens (412,39 @ 9% -> 37,12), de
regressie-guard (per-regel 37,11 vs per-tarief 37,12) en de invariant.

- **Boekhoudkoppelingen** (`orders/services/providers/{moneybird,exact,snelstart}.py`):
  elke provider stuurt voor factuur + creditnota EEN regel per btw-tarief uit
  `invoice.vat_breakdown` (geen per-product-regels meer), met Decimal (geen
  float/round in de btw-berekening). **Exact** en **SnelStart** nemen de btw als
  expliciet bedrag (`VATAmountFC` / `btwBedrag` = het centrale per-tarief-bedrag),
  dus exact. **Moneybird** herrekent zelf en neemt geen expliciet btw-bedrag;
  daarom sturen we het incl-bedrag (`base + amount`) per tarief met
  `prices_are_incl_tax: true`, zodat Moneybird de btw eruit haalt en ons centrale
  bedrag terugkrijgt - voor B2C (incl) en B2B (excl) gelijk. Fail-closed
  btw-mapping (Moneybird `tax_rate_id` per tarief) blijft. De echte acceptatie is
  een live readback (canary-factuur), niet status=synced.
  **Sinds v2.95.0 (ADR-0014):** heeft een Moneybird-tenant een `ledger_accounts_mapping`, dan
  gaat er per btw-tarief x omzetrekening een regel (met `ledger_account_id`); de canonieke
  grondslag en btw per tarief worden via `pricing.vat.allocate_pro_rata` over die regels
  verdeeld. Moneybird rondt per regel af, dus bij meer dan één rekening binnen een tarief
  kan de btw 1 cent van de PDF afwijken; met omzetrekening per tarief (`omzet_9`/`omzet_21`)
  is het één regel per tarief. Zie `docs/features/dagomzet-externe-factuur.md`.

## Borging

`pricing/tests_vat_borging.py` is een architectuur-test (AST) die afdwingt dat
`pricing.vat` de enige btw-over-totaal-afrond-plek blijft: geen `round()`-builtin
in de core btw-services en geen `round()`/`.quantize()` in de provider-factuur/credit-
paden. Een nieuwe afrondingsplek buiten `pricing/` laat de test FALEN. De
ADR-0006-afweging (pakbon-per-regel mag ≤1 cent van het factuurtotaal afwijken,
optie a geaccepteerd) staat in `docs/adr/0006-prijs-storage-6-decimal-excl.md`.

## Niet doen

- Geen per-regel-afronding voor totalen (eerst per regel afronden, dan optellen).
- Geen kale `.quantize()` op btw-bedragen (default = ROUND_HALF_EVEN, banker's).
- Geen float-`round()` op btw (banker's rounding op floats).
- Geen tweede afrondingsplek introduceren: `pricing/vat.py` is de enige bron.
  Alle stromen roepen deze module aan in plaats van zelf af te ronden. De
  borging-test bewaakt dit.
