# Factuur achteraf voor een al betaalde order

Aanleiding 12 nov 2026: Stichting Voorbeeld (KRS-2026-2605) betaalde € 34,00 via iDEAL in de
webshop en € 18,50 aan extra's met de pin bij het afhalen, en wilde daarna een factuur.

## Wat het doet

- **Direct betaald.** `create_invoice_for_orders` zet de factuur binnen de transactie op
  betaald als de betaalde `Payment`s van de orders samen het totaal dekken
  (`markeer_voldaan_door_betalingen`, regel in `betalingen_dekken`). De Moneybird-
  betaalboeking wordt alleen gevlagd als elke betaling een Mollie- of bitcoinkenmerk heeft
  (contant zonder kenmerk kan de sync nooit boeken en bleef anders "in wachtrij"). Dat gebeurt
  vóór `_plan_betaallink`, dus zo'n factuur krijgt nooit een Mollie-betaallink,
  herinnering of aanmaning. Geldt voor elk pad: backoffice-knop "Factuur aanmaken",
  auto-factuur, retour en de kassa. Gedeeltelijk betaald blijft open.
- **Alle betaalwijzen op de PDF.** `_build_payment_context` toont alle betaalde Payments:
  één betaling als methode ("iDEAL", "Pin"), meer als "iDEAL € 34,00 + Pin € 18,50".
  Referentie en "Betaald op" komen van de laatste betaling.
- **Subtotaal sluit op het totaal.** Het PDF-subtotaal is `invoice.total_excl_vat` min
  verzending, niet de som van de per regel afgeronde excl-bedragen. In de incl-stand
  scheelde dat een cent (48,16 + 4,33 = 52,49 onder een totaal van 52,50).

Voorheen: de backoffice-knop liet een betaalde order op een open factuur staan, en de
PDF toonde alleen de eerste Payment zonder sortering ("Pointofsale").

- **Kassaknop "Factuur sturen".** In Kassa > Orders > Geschiedenis krijgt elke afgeronde
  order in de opengeklapte kaart de knop "Factuur sturen". De sheet is voorgevuld uit de
  order en klant (balieklant: leeg), vraagt e-mail en naam of bedrijf (verplicht) plus
  adres, postcode en plaats (optioneel); e-mail via het strenge veld (geen IDN-domeinen). Versturen zet die gegevens op de order, maakt de
  factuur via de gedeelde engine en mailt hem. Heeft de order al een factuur, dan heet de
  knop "Factuur opnieuw sturen" en gaat dezelfde factuur opnieuw naar het adres op de
  factuur; ingevulde gegevens veranderen een bestaande factuur nooit, maar een open factuur
  van een inmiddels betaalde order gaat eerst op betaald. "Al betaald" in de sheet gebruikt
  dezelfde regel als de engine. Geweigerd: split-kind betaald via de moeder (factuur zou
  open blijven en omzet dubbel tellen; backoffice). Balieklant: geen voorinvulling, ook
  niet de billing-defaults "Toonbankverkoop". Rol: kassamedewerker.
- **Geen kassaretour na een factuur.** Een gefactureerde kassaverkoop gaat niet via
  Retour (service, serializer en knop): de betaalde factuur bleef anders staan. Dat loopt
  via een creditfactuur in de backoffice.

## Waar de code zit

- `orders/services/invoice_service.py`: `betalingen_dekken`, `markeer_voldaan_door_betalingen`
- `orders/invoice_context.py`: `_build_payment_context`, `_betaalwijze_tekst`
- `kassa/services/factuur.py`: `stuur_factuur`, `factuur_gegevens`
- `kassa/serializers_factuur.py`, `kassa/views_factuur.py`, routes `api/factuur/` (POST)
  en `api/factuur/<order_id>/` (GET) in `kassa/urls.py`
- `templates/kassa/geschiedenis.html`, `static/js/kassa/geschiedenis_factuur.js`,
  `static/css/kassa/factuur.css`
- Visueel anker: `docs/plans/PLAN_KASSA_FACTUUR_STUREN_MOCKUP.html`

## Testen

- `orders/tests_services_invoice_achteraf_betaald.py` (dekt, deels, mislukt, Moneybird-vlag)
- `orders/tests_invoice_context.py::ContextPaymentTest`
- `kassa/tests_services_factuur.py` (service, balieklant, split-kind, opnieuw sturen)
- `kassa/tests_factuur.py` (serializer, view, tenant-isolatie)
- `kassa/tests_retour.py::RetourGefactureerdTests`
- Render-check 12 nov 2026 op devserver (1024 en 375 px): knop, sheet, versturen,
  "Factuur ... verstuurd naar ..."-regel; factuur betaald, zonder betaallink.

## Buiten scope

De dagomzet telt in de incl-stand nog steeds de per regel afgeronde excl-bedragen op
(48,16 + 4,33 = 52,49 tegen 52,50 ontvangen). Dat raakt Moneybird, SnelStart, Exact, de
CSV-export en de idempotentie-guard van upsell-correcties; apart spoor.

## Deels betaald (splitsen aan de kassa)

Een factuur over een bestelling die al deels betaald is, gaat over het hele bedrag, met het
betaalde deel eraf (`orders/services/factuur_saldo.py`). De PDF toont "Al betaald" en
"Nog te betalen", de betaalkaart, de betaallink en bitcoin vragen alleen de rest, en de mail
en de herinnering noemen beide bedragen. Een factuur heet pas "Betaald" als er niets meer
openstaat; voorheen gebeurde dat al bij de eerste betaling, ongeacht het bedrag.

## Omzet één keer: betaald = dagomzet, op rekening = factuur (4 dec 2026)

Een verkoop wordt één keer geboekt en verhuist nooit meer (PLAN_KASSA_GEMENGD_BETALEN COMMIT_8).

- **Betaald bij of vóór de levering** (kassa, webshop online, betalen bij afhalen): de
  betalingen dekken het totaal en de bestelling staat niet op rekening. Dan blijft de verkoop
  in de dagomzet en is de factuur een **kopiebon op naam**: factuurnummer, btw-specificatie,
  voldaan. `Invoice.via_dagomzet` staat aan, `accounting_sync_status` is `via_dagomzet`, er
  gaat niets naar het pakket (`sync_invoice`, `sync_invoice_payment`, `flag_payment_pending`
  stoppen meteen) en er komt geen betaallink. De factuurpagina toont "Voldaan, via dagomzet".
- **Op rekening** (betaald ná de factuur): zoals altijd. De factuur haalt de bestelling uit de
  dagomzet, gaat naar het pakket, en de betaling komt er als ontvangst tegenover.
- **Credit op een kopiebon** (webshopretour, creditfactuur uit de backoffice): het
  creditdocument erft `via_dagomzet` en wordt in `book_credit_note` een min-regel in de
  dagomzet (`orders/services/kopiebon_min_omzet.py`). Datum is de dag van crediteren, met
  dezelfde grootboeken, tarieven en betaalwijze als de verkoop. `Invoice.min_omzet` maakt het
  idempotent.
- **Kassaretour op een kopiebon** mag (`kassa/services/retour.py`): de bestelling gaat op
  terugbetaald (de dagomzetcorrectie van de bestelling), en de kopiebon krijgt een volledig
  creditdocument zonder eigen boeking.
- **Controles**: de dagomzetselectie, de weescontroles (`integrity.py`,
  `accounting_home_check.py`) en de hertelling (`accounting_recount.py`) behandelen een
  kopiebon als "geen factuur". Een kopiebon zonder dagomzet is dus een wees.
- **Rem**: bij een SnelStart-koppeling tot en met 21 dec 2026 het oude gedrag
  (`orders/services/boekketen_rem.py`), zodat de certificering niets merkt.
- Tests: `orders/tests_services_kopiebon.py`, `kassa/tests_retour.py` (RetourKopiebonTests),
  `orders/tests_services_retour_terugbetalen.py`.

## Factuur betalen aan de kassa (4 dec 2026)

Orders › Facturen in de kassa: een open factuur (op rekening) zoeken op nummer of naam en
contant of met pin zonder terminal betalen, in delen kan (PLAN_KASSA_GEMENGD_BETALEN COMMIT_9).

- **Betaling** op de factuur (`Payment.invoice`, `metadata.bron = "kassa_factuur"`), contant in
  de kassalade van het toestel (`BetalingKaslade`). De kastelling telt hem mee
  (`kasgeld_betalingen` kijkt ook naar `invoice__tenant`). Idempotent op de sleutel per tik.
- **Alles betaald**: factuur op betaald en `flag_payment_pending`. De betaalsync legt elke
  kassabetaling vast als ontvangst (`invoice_receipts.kassa_candidates`, kenmerk `kassa-<id>`,
  groep `contant`, `contant@<la>` of `pin`). Exact boekt hem op de rekening van die betaalwijze
  of kassalade; Moneybird boekt elke betaling apart op het grootboek dat de dagomzet voor die
  betaalwijze gebruikt (`payment_target`).
- **Deels betaald**: de factuur blijft open; de ontvangsten gaan pas mee als alles binnen is.
- **SnelStart**: pas vanaf 22 dec 2026 (rem), daarna eerst proberen op de testadministratie.
- Service: `kassa/services/factuur_betalen.py`; API `api/factuur/zoeken/` en
  `api/factuur/betalen/`; scherm `templates/kassa/_facturen.html` en
  `static/js/kassa/facturen.js`. Tests: `kassa/tests_services_factuur_betalen.py`.
- Niet: pin via de terminal (alleen "pin zonder terminal"), en een factuur die deels online
  en deels aan de kassa betaald is boekt alleen de kassadelen als ontvangst.

## Schakelaars per bakkerij (4 dec 2026)

Twee losse schakelaars, beide standaard uit (Django admin):

- `Tenant.factuurroute_aan`: de kopiebon via de dagomzet, met de min-regel bij een credit. Geldt
  voor elke factuur op een betaalde verkoop, ook als de klant in de webshop "ik wil een factuur"
  aanvinkt (`OrderStatusService._auto_create_invoice`). Uit = het oude gedrag: de verkoop gaat
  uit de dagomzet en de factuur naar het pakket.
- `Tenant.factuur_betalen_aan`: factuur betalen aan de kassa (tabblad Orders › Facturen). Een
  optie; uit = het tabblad ontbreekt en de API weigert.

Beide via `orders/services/boekketen_rem` (`factuurroute_aan`, `factuur_betalen_aan`); bij
SnelStart pas na 21 dec.

Beide kolommen hebben een databasestandaard (`db_default=False`), zodat inserts op een oudere
migratiestand of door oude code tijdens een deploy niet vastlopen. De min-regel zoekt de
bestelling van de kopiebon alleen binnen de eigen bakkerij (`tenant_id`).
