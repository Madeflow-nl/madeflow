# ADR-0014: Dagomzet als externe verkoopfactuur in Moneybird

- **Status**: Voorgesteld
- **Datum**: 2026-09-27
- **Context**: Recon en plan `PLAN_MONEYBIRD_BTW_AANGIFTE.md` (27 sep 2026) na de vondst dat de btw van de dagomzet ontbrak in het btw-rapport van Moneybird.

## Context

MadeFlow boekt de dagomzet per dag per locatie sinds juni 2026 als memoriaal
(`general_journal_document`) in Moneybird: debet per betaalmethode, credit per
omzetcategorie en credit op "Te betalen btw" (`orders/services/providers/moneybird.py`,
`push_daily_revenue`). De boeking sluit en klopt met MadeFlow, maar heeft geen btw-code.
Het btw-rapport van Moneybird telt alleen documenten met een btw-code, dus de btw van de
dagomzet (Q3 2026: 1.634,34 uit 181 boekingen) stond wel op het grootboek maar niet in
het rapport. De Q2-aangifte was correct omdat die met de hand uit het grootboek is
opgebouwd; dat handwerk is foutgevoelig.

Daarnaast sturen facturen en creditnota's één regel per btw-tarief zonder grootboek
(`_build_vat_detail`), zodat Moneybird de omzet op "Ongecategoriseerde inkomsten" zet
(Q3: 9.434,86). De btw klopt daar wel, de winst-en-verliesrekening niet.

Eerdere trajecten (dagomzet-boekingsfix, dagomzet-robuust, reconciliatie) toetsten steeds
of de boeking intern klopte, niet of hij in de aangifte belandde.

## Beslissing

### Regel 1: dagomzet vanaf 1 oktober 2026 als externe verkoopfactuur

Records met boekdatum op of na 2026-10-01 gaan als `external_sales_invoice` met een vast
contact "Dagomzet", één regel per btw-tarief x Moneybird-grootboek (incl-bedrag,
`tax_rate_id`, `ledger_account_id`) en daarna een betaling per betaalmethode. Mollie
boekt op grootboek Tussenrekening Mollie (`ledger_account_id`), kas en bitcoin op hun
kasboek (`financial_account_id`). Oudere records blijven memoriaal.

### Regel 2: Moneybird-afronding is leidend voor de dagomzet

Moneybird rondt btw per detailregel af. MadeFlow dwingt zijn eigen per-bestelling-bedrag
niet af door regels kunstmatig te knippen; het verschil is centen per dag. De eindtoets
rekent de verwachting op dezelfde manier.

### Regel 3: documenttype en boekdatum per record

Elk dagomzet-record legt vast of het een memoriaal of een externe factuur is. Drift,
correcties en retries kiezen hun pad daarop. Een correctie boekt op haar eigen boekdatum,
zodat een al aangegeven periode niet verandert.

### Regel 4: factuurregels krijgen hun grootboek

Facturen en creditnota's sturen per regel de `ledger_account_id` uit dezelfde
`ledger_accounts_mapping` als de dagomzet. Zonder geconfigureerde mapping blijft het
huidige gedrag; mét mapping maar zonder code faalt de sync dicht.

### Regel 5: de eindtoets is de definitie van klaar

Per maand: btw in `reports/tax` == btw die MadeFlow verwacht, op de cent, en omzet op
"Ongecategoriseerde inkomsten" == 0. Afwijking = finding + bestaand alarm. Verklaren kan per
verschilbedrag, voor een terechte factuur die rechtstreeks in Moneybird is gemaakt (besluit
27 sep); een ander bedrag meldt weer. "Niet gecontroleerd" telt als probleem en wordt
herkeurd tot het klopt.

## Alternatieven overwogen

1. **Memoriaal houden met btw-codes op de regels**. Moneybird telt dat alleen mee met een
   boekhoudersrol of een verborgen instelling, en de API-ondersteuning is niet bevestigd.
   Afgewezen omdat de aangifte dan afhangt van een instelling die niet per API af te
   dwingen of te controleren is.
2. **Gewone `sales_invoice` per dag**. Afgewezen omdat die de eigen factuurnummering
   gebruikt, een verzend-stap kent (kans op mail naar een nep-contact) en als verzonden
   factuur telt, terwijl de dagomzet geen factuur aan een klant is.
3. **Q3 en juni herboeken met terugwerkende kracht**. Afgewezen door de eigenaar: raakt
   afletteringen en een al ingediende aangifte. Historie krijgt een toelichtend memoriaal.
4. **MadeFlow-btw afdwingen door regels te knippen**. Afgewezen: breekbaar, en het verschil
   (Q3: -0,18 totaal, max 0,03 per dag) weegt dat niet op.

## Gevolgen

**Positief**
- De btw van de dagomzet staat in het btw-rapport; de aangifte hoeft niet meer met de hand
  uit het grootboek te komen.
- Omzet staat op het juiste grootboek, ook voor facturen.
- Een ontbrekende of dubbele boeking valt binnen een dag op door de eindtoets.

**Negatief / risico**
- Twee documenttypes naast elkaar tot de oude memoriaal-dagen uitgewerkt zijn.
- Meer API-calls per dag (factuur plus betalingen) en een nieuwe deelfout: factuur wel,
  betaling niet.
- Dagomzet-btw in Moneybird wijkt centen af van de som van de bonnen.

**Mitigaties**
- Documenttype-marker en eigen betaalstatus met retry per record.
- Idempotente lookup op referentie (factuur) en `transaction_identifier` (betaling).
- Eindtoets rekent met dezelfde afronding, tolerantie 0,00.

**Open**
- Exact en SnelStart sturen ook geen grootboek per factuurregel; aparte backlog.
- Verzendkosten naar rato bij gemengde tarieven valt buiten deze beslissing.

## Bronnen

- `docs/plans/PLAN_MONEYBIRD_BTW_AANGIFTE.md` (tripwires van de spike, 27 sep 2026)
- `docs/mockups/moneybird_btw_dagomzet_recon.html` (op main)
- `docs/features/dagomzet-externe-factuur.md`
- `orders/services/providers/moneybird.py` (`push_daily_revenue`, `_build_vat_detail`)
- `docs/features/dagomzet-robuust.md`, `docs/features/reconciliatie.md`, `docs/features/btw-afronding.md`
- ADR-0005 (feature-server-E2E)
