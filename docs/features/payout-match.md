# Payout-aansluiting: factuur-matching

Maakt de Mollie-uitbetaling narekenbaar tot op de factuur. De eerste echte
payout-sync op prod (v2.31.0) gaf 6 sluit / 4 bijzonderheden / 0 onverklaard - en
die 4 "bijzonderheden" bleken bij onderzoek gewoon **factuur-betalingen** (5
facturen, ideal, omschrijving "Factuur KRS-2026-XXXX"). Geen fout, maar wel een
black box: de bakker zag "buiten periode" zonder te weten waar het geld vandaan
kwam.

Deze feature (Laag 1) herkent een betaalde factuur in de payout en telt 'm als
herkende omzet - niet langer als bijzonderheid - en toont 'm per stuk mét
factuurnummer in het Uitbetalingen-detail. Eindbeeld: payouts staan op schone
**sluit** tenzij er echt iets onverklaarbaars is, en je kunt elke euro
thuisbrengen (bestelnummer of factuurnummer).

Bouwt voort op `docs/features/reconciliatie.md` (Blok B) en `mollie-connect.md`.
Alles **read-only** richting Mollie (nachtsync) plus een scherm-weergave.

## Veiligheids-kern: de rekensom verandert niet

Factuur-euro's zaten vóór deze feature al in `toegewezen`, via de
`buiten_periode`-bucket. We **herlabelen** dat deel naar `matched_facturen`; de
aansluit-rekensom

```
toegewezen = matched_settlement + matched_facturen + buiten_periode
             + refunds + chargebacks - kosten
restverschil = netto_op_de_bank - toegewezen
```

blijft per constructie gelijk, want de euro's wisselen alleen van bucket. Wat
verandert is de **status**: een payout met (alleen) facturen valt van
*bijzonderheden* naar *sluit*. Deze invariant ligt vast als regressietest
(`test_invariant_hlw_shape_blijft_sluiten`, COMMIT_3), niet als hoop.

## Waar de code leeft

| Laag | Plek | Wat |
|------|------|-----|
| Match-helper (puur) | `payments/payout_invoice_match.py` | `match_invoice_payment(omschrijving, settlement_bedrag, tenant) -> Invoice \| None` |
| Sync | `payments/payout_sync.py` `_match_payments` | factuur-betaling -> `matched_facturen` + per-stuk in `reconciliation` (COMMIT_2) |
| Classify | `payments/payout_classify.py` `classify_payout` | factuur in `toegewezen` + `explained_lines["facturen"]`, geen bijzonderheden (COMMIT_3) |
| Read-side | `payments/views_payout.py` + `templates/payments/_payout_detail.html` | "Factuur KRS-2026-XXXX: € X" per stuk (COMMIT_4) |

De brug = de omschrijving van de Mollie payment-link, gezet bij het versturen van
de factuur: `orders/services/invoice_email.py` -> `"description": f"Factuur {invoice.invoice_number}"`.

## Data-contract

`MolliePayout.periods["reconciliation"]` krijgt twee additieve sleutels (JSONField,
geen migratie):

```json
"reconciliation": {
    "matched_settlement": "...",
    "buiten_periode": "...",
    "refunds": "...",
    "chargebacks": "...",
    "matched_facturen": "138.00",
    "facturen": [{"nummer": "KRS-2026-0031", "bedrag": "138.00"}]
}
```

- `matched_facturen` (som van de `settlement_amount`'s) voedt de classify-rekensom
  en `explained_lines["facturen"]`.
- `facturen` (per stuk) voedt de read-side-regels in het detail.
- Bedrag = `settlement_amount` (wat in de uitbetaling zit), consistent met
  `matched_settlement`/`buiten_periode`. De bedrag-**guard** in de helper
  vergelijkt dat met `invoice.total_incl_vat` (cent-tolerantie 0,02).

## Match-helper: wat het garandeert (fail-safe)

`match_invoice_payment` geeft alleen een `Invoice` terug als:

1. de omschrijving exact `"Factuur <invoice_number>"` is (regex, één token,
   case-insensitive) - anders `None`;
2. er een **betaalde** factuur (`is_paid=True`) met dat nummer bestaat voor
   **deze tenant** (`filter(tenant=...)`, nooit cross-tenant) - de
   `unique_invoice_number_per_tenant`-constraint garandeert hooguit één;
3. `settlement_bedrag` binnen 0,02 van `total_incl_vat` ligt (bedrag-guard).

Bij élke twijfel `None`: de betaling blijft dan gewoon `buiten_periode`.

## Hoe testen

- Helper puur, los getest zonder Mollie: `payments/tests_payout_invoice_match.py`
  (happy + look-alikes: geen prefix / onbetaald / onbekend nummer / afwijkend
  bedrag / andere tenant / lege omschrijving).
- Sync met Mollie volledig gemockt, `TwoTenantTestCase`
  (`payments/tests_payout_sync.py`): factuur-betaling -> `matched_facturen` +
  per-stuk (`test_factuur_betaling_telt_als_matched_facturen`); look-alike zonder
  betaalde factuur blijft `buiten_periode`
  (`test_factuur_lookalike_zonder_betaalde_invoice_blijft_buiten_periode`);
  order-match heeft voorrang (`test_order_match_heeft_voorrang_op_factuur_match`);
  tenant-isolatie (`test_factuur_andere_tenant_niet_gematcht`); de invoice-lookup
  is bounded, geen query per betaling (`test_factuur_lookup_geen_n_plus_one`).
- Classify (`tests_payout_classify.py`): alleen facturen -> sluit
  (`test_alleen_facturen_sluit`); mix order+factuur -> sluit
  (`test_mix_order_en_factuur_sluit`); facturen triggeren geen bijzonderheden
  (`test_facturen_triggeren_geen_bijzonderheden`); een écht buiten-periode-bedrag
  naast facturen blijft bijzonderheden
  (`test_echt_onbekende_betaling_blijft_bijzonderheden`); en de invariant: de
  relabel verandert de rekensom niet (`test_invariant_hlw_shape_blijft_sluiten`).
- Read-side (`payments/tests_payout_views.py`, COMMIT_4): factuur-regel per stuk
  zichtbaar (`test_factuur_regel_zichtbaar_in_detail`); geen blok zonder facturen
  (`test_geen_facturen_geen_factuur_blok`); query-budget ongewijzigd op 16
  (`test_factuur_regel_geen_extra_query`); en het vangnet - een onverklaard verschil
  dat niet aan een webshop-dag hangt (bv. een factuur-only payout) blijft zichtbaar
  als "Onverklaard verschil: € X" (`test_onverklaard_zonder_dag_toont_verschil_vangnet`).

## Wat NIET in deze feature

- **Webshop-order-match** blijft ongewijzigd (werkt; per-dag geaggregeerd).
- **Geen losse-categorie-noodverband** in de payout-code.
- **Losse verkoop via algemene QR** = apart gebouwd als de self-service-ophaalpunt-
  feature (`feature-ophaalpunt-qr`, COMMIT_1-6): een reguliere `tr_`-payment op een
  counter-Order matcht hier vanzelf in - géén nieuwe payout-code. Bewust NIET de
  open-bedrag payment-link uit het oorspronkelijke idee (die matcht niet vanzelf).
  Zie `docs/features/ophaalpunt-qr-verkoop.md`.
- **Historische facturen herclassificeren**: de idempotente nachtrun doet dat
  vanzelf; geen aparte backfill.
