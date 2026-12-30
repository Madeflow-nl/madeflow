# Creditfactuur betekent geld terug

> Gemerged naar `feature` (46e524918, 5 okt 2026) en E2E op de feature-server gedaan; nog niet
> in een release op prod. Plan: `docs/plans/archive/PLAN_CREDITFACTUUR_TERUGSTORTEN.md`.

## Wat het doet
Een creditfactuur betekent: de klant krijgt het bedrag terug op zijn rekening. Er wordt niets
verrekend met de openstaande factuur. De originele factuur blijft precies zoals hij is (bedrag,
betaallink, incasso). Direct na het aanmaken van de creditfactuur start de terugbetaling, ook als de
originele factuur nog niet betaald is.

Twee routes:

| Originele factuur | Route | Wat de bakker doet |
|---|---|---|
| Betaald via Mollie-betaallink of webshop-order | Automatisch: Mollie-refund op die betaling | Niets |
| Onbetaald, overschrijving, contant, bitcoin, incasso | Handmatig: taak "EUR X overmaken naar klant" | Geld overmaken, dan op "Terugbetaald" klikken |

Incasso is altijd handmatig: een SEPA-incasso kan tot 8 weken na afschrijving worden gestorneerd.
Een automatische refund erbovenop kan de klant dubbel geld teruggeven. De bakker beslist per geval.

Eén incasso-, bitcoin- of toonbankbetaling (pin-terminal) op de factuur maakt de route handmatig:
bij een gemengde betaling is niet te zeggen welk deel waarvandaan kwam. "Ruimte" op een betaling is
het bedrag min alle niet-mislukte refunds, dus ook lopende.

Fail-closed: elke twijfel bij de Mollie-route (geen betaling te vinden, geen Mollie-sleutel, restant
van de betaling te laag) valt terug op de handmatige route. Nooit stil niets.

## Waarom het bestaat
De creditmail beloofde "Dit bedrag wordt verrekend met je openstaand saldo", maar niets verrekende:
betaallink en incasso gebruikten altijd het volle factuurbedrag. Tegelijk kreeg een creditfactuur
een vervaldatum van vandaag en werd nooit "betaald", dus stond hij de dag erna als "Te laat" in de
factuurlijst (aanleiding: korenschoof CN-2026-0002, oktober 2026).

## States

| Status | Label | Badge | Wanneer |
|---|---|---|---|
| `refund_open` | Terug te betalen | warning | Handmatige route, nog niet afgevinkt |
| `refund_running` | Terugstorting loopt | neutral | Mollie-refund gestart of wacht op een eerdere refund op dezelfde betaling |
| `refund_failed` | Terugstorting mislukt | danger | Mollie weigerde of annuleerde de refund |
| `refunded` | Terugbetaald | success | Mollie meldt refunded, de bakker klikte "Terugbetaald" / "Zelf overgemaakt", of Moneybird meldt de creditfactuur als betaald (paid-webhook, besluit van de productowner 5 okt) |

Een creditfactuur toont nooit "Open", "Te laat" of "Concept" en heeft geen "Herinnering sturen".

Melding aan de bakker bij een mislukte Mollie-refund: de badge "Terugstorting mislukt" in de groep
"Terug te betalen aan klant" bovenaan de factuurlijst, de reden op het detail, en elke ochtend een
blok "Terugstorting mislukt" in de facturatie-samenvatting van de dagronde (`generate_invoices`,
`credit_refund_sync.failed_credit_refunds`) tot hij is afgehandeld; die mail gaat dan ook uit als er
verder niets te melden is (besluit van de productowner 5 okt).

## Opslag
- `Refund.credit_note` (FK naar `Invoice`, optioneel, `related_name="credit_refunds"`): de refund hoort
  bij deze creditfactuur. Zo'n refund raakt de order nooit (geen `confirm_order_refunded`).
- `Invoice.refunded_at`: moment waarop het geld terug is bij de klant. Bron voor status `refunded`.
- Geen apart route-veld: de route volgt uit wel/geen gekoppelde Refund.
- `Refund.clean()` weigert een creditfactuur van een andere tenant dan die van de betaling.

## Waar de code leeft

| Laag | Bestand | Verantwoordelijk voor |
|---|---|---|
| Service | `orders/services/retour_terugbetalen.py` | Retour per post: factuur zo nodig maken en op betaald zetten, dan `create_credit_note_with_refund` voor de ontvangen regels (zie `docs/features/retour.md`) |
| Model | `orders/models/invoice.py:Invoice.credit_refund_status` | Status van een creditfactuur uit `refunded_at` en de laatste credit-refund |
| Service | `payments/refund_service.py:RefundService.initiate` | `amount=` (deelbedrag, nooit boven het restant: `RefundAmountError`) en `credit_note=` (zelfde tenant) |
| Service | `payments/refund_service.py:RefundService._apply_status_change` | Credit-refund gaat naar de credit-service en raakt de order nooit |
| Service | `orders/services/credit_refund_route.py:preview_credit_refund_route` | Verwachte route voor de modal: geen netwerk, niets opslaan; betaallink optimistisch Mollie |
| Service | `orders/services/credit_refund_route.py:resolve_credit_refund_route` | Definitieve route bij aanmaken; betaallink: `tr_`-id bij Mollie ophalen en als `Payment` (factuur, paid) vastleggen, idempotent op `mollie_payment_id` |
| Service | `orders/services/credit_refund_service.py:create_credit_note_with_refund` | Creditfactuur aanmaken (eigen transactie) en daarna direct `start_credit_refund`; logt `credit_note_created` |
| Service | `orders/services/credit_refund_service.py:start_credit_refund` | Idempotent; Mollie-refund, of `queued` achter een lopende refund op dezelfde betaling; anders handmatig. Logt `credit_refund_started` / `credit_refund_manual` |
| Service | `orders/services/credit_note_service.py:create_credit_note` | Ook op een betaalde factuur; alle creditfacturen samen nooit boven het factuurbedrag (row-lock op het origineel) |
| Service | `orders/services/credit_refund_service.py:mark_credit_refunded` | "Terugbetaald" / "Zelf overgemaakt": zet `refunded_at`; geweigerd zolang een Mollie-refund loopt of wacht |
| Service | `orders/services/credit_refund_service.py:retry_credit_refund` | Alleen bij `refund_failed`; nieuwe Mollie-poging op dezelfde betaling |
| Service | `orders/services/credit_refund_service.py:start_next_waiting_credit_refund` | Na een terminale refund (na commit) de oudste wachtende credit-refund op die betaling starten; lukt dat niet, dan zichtbaar mislukt |
| Service | `payments/refund_service.py:RefundService.submit_waiting` | Wachtend `queued`-record alsnog naar Mollie; te groot voor het restant = `failed` zonder call |
| Service | `orders/services/credit_refund_sync.py:sync_credit_refunds_for_webhook` | Factuur-webhook: `tr_` van een betaallink-betaling met credit-refunds wordt hier gesynct en gaat niet naar de incasso-afhandeling |
| Service | `orders/services/credit_refund_sync.py:reverify_open_credit_refunds` | Dagelijks vangnet (in `generate_invoices`, naast de incasso-reverify): open credit-refunds navragen en wachtende starten |
| Service | `orders/services/credit_refund_service.py:on_credit_refund_status_change` | Zet `refunded_at` bij een geslaagde Mollie-refund |
| Form | `orders/forms_credit_note.py` | `CreditNoteCreateForm` (correcties, reden, `send_mail` standaard aan), `CreditRefundActionForm` (terugbetaald / opnieuw) |
| View | `orders/views/credit_note_api.py:credit_note_create` | POST `facturen/api/<id>/create-credit-note/`: aanmaken + terugbetaling starten + mail als het vinkje aan staat (mailfout laat de creditfactuur staan) |
| View | `orders/views/credit_note_api.py:credit_note_route_preview` | POST `facturen/api/<id>/credit-route/` met dezelfde correcties als aanmaken: bedrag (`credit_note_service.preview_credit_note_total`, exact de creditfactuur-berekening), route, eerder teruggestort bedrag en of er een e-mailadres is. Slaat niets op |
| View | `orders/views/credit_note_api.py:credit_refund_action` | POST `facturen/api/<id>/credit-refund/` met `action` = `terugbetaald` of `opnieuw` |
| View | `orders/views/credit_note_api.py:credit_refund_refresh` | POST `facturen/api/<id>/credit-refund/refresh/`: status nu bij Mollie navragen |
| Service | `orders/services/credit_refund_text.py:mail_credit_note` | Creditmail via `send_credit_note_email`; zonder adres of bij een fout `False` |
| Service | `orders/services/credit_refund_text.py:credit_refund_mail_context` | Mailvariant: `refund_via_mollie` (er hangt een refund aan), `original_open`, `credit_amount_display` |
| Mail | `templates/emails/credit_note_email.html` / `.txt` | u-vorm, twee varianten, extra regel als het origineel nog openstaat |
| PDF | `orders/pdf/invoice_reportlab.py:_build_payment_instruction` | Creditfactuur: blok "TERUGBETALING" i.p.v. de betaalinstructie (gold ook voor v2) |
| Service | `orders/services/credit_refund_text.py:credit_refund_detail` | Detailregel per status en welke knoppen (`terugbetaald`, `opnieuw`, `zelf_overgemaakt`, `verversen`) |
| Template | `templates/orders/invoice_detail.html` | Creditfactuur: regel + knoppen; correctieformulier (ook op een betaalde factuur) met route vooraf, mail-vinkje en knop "Maak creditfactuur en stort terug" (Mollie-route) of "Maak creditfactuur" |
| Template/JS | `templates/orders/invoice_list.html`, `static/js/invoices-list.js` | Groep "Terug te betalen aan klant", badge + wat-nu-tekst, rijmenu en quickview zonder herinnering/markeer-betaald |
| View | `orders/views/invoice_list_api.py` | Tellers/tabs: credit nooit Open/Te laat, terugbetaald telt bij Betaald; markeer-betaald en aanmaning weigeren credit |

## Geld nooit dubbel terug
- Een creditfactuur heeft hoogstens één lopende of wachtende refund; een tweede klik op "Opnieuw
  proberen" zet niets in de wachtrij, en een wachtende refund van een creditfactuur die al terug of
  onderweg is wordt geannuleerd. Knoppen hebben een grendel tegen een dubbele klik.
- Dubbel ingediend (verloren antwoord, tweede tabblad): dezelfde regels en reden binnen 2 minuten op
  dezelfde factuur geven de bestaande creditfactuur terug (`DuplicateCreditNoteError`, `is_new=False`);
  geen tweede refund en geen tweede mail.
- Per factuurregel nooit meer stuks crediteren dan erop stonden (`credit_line_index` in de
  creditregels; oudere creditregels tellen op productnaam). Het correctieformulier begint nog bij de
  originele aantallen; de server weigert met "Van X is al n gecrediteerd; er kan nog m bij.".
- Wachtrij: andere wachtende refunds tellen niet als lopend; de oudste start eerst, daarna de
  volgende. Een credit-refund negeert onbekende Mollie-refunds met een ander bedrag (bv. via het
  dashboard) in plaats van vast te lopen.
- Een creditfactuur betekent altijd terugbetalen (besluit van de productowner 5 okt): via Mollie als het bedrag
  nog op de betaling past, anders maakt de bakker het over. De klant krijgt altijd een van die twee
  heldere zinnen. Is er op de betaling al eerder geld teruggegaan buiten creditfacturen om (kassa,
  annulering), dan ziet de bakker dat vóór het aanmaken in het formulier: "Let op: op deze betaling is
  al EUR Y teruggestort ... Deze creditfactuur betaalt EUR X extra terug." (`earlier_refunded_amount`).
  De controle gebeurt dus vooraf door de bakker, niet achteraf richting de klant.
- Refunds via het Mollie-dashboard kent MadeFlow niet lokaal. Vlak voor het versturen vergelijkt een
  credit-refund Mollie's `amountRefunded` met wat MadeFlow kent (plus eigen verloren pogingen); is het
  meer, dan stopt hij met "Op deze betaling is buiten MadeFlow al geld teruggestort" (status mislukt,
  geen Mollie-call). Een onbekende Mollie-refund wordt alleen overgenomen als deze creditfactuur zelf
  een verloren poging heeft.
- Wachtrij: mislukt of vervalt de oudste wachtende, dan start de volgende in dezelfde ronde; het
  vangnet kijkt ook naar wachtende order-refunds. Mislukt een wachtende annuleringsrefund, dan krijgt
  de betaling de foutregel en de bakker de gewone faalmail (zoals bij een annulering zonder wachtrij).
- Het knopbedrag "Probeer opnieuw" op een geannuleerde bestelling trekt een lopende credit-refund af.
- Oude creditregels zonder `credit_line_index` (van vóór de regelindex) tellen sinds 8 okt 2026 bij precies één factuurregel: dezelfde productnaam en een regel waar de stuks nog in passen, en daarbinnen bij voorkeur hetzelfde bedrag, dan hetzelfde aantal, dan de eerste (`_oude_regel_index`). Zo landen twee oude credits op twee gelijke regels niet allebei op de eerste. Daarvoor telden ze bij elke regel met die naam; op prod blokkeerde CN-2026-0002 (8 Boterkoek, regel van order KRS-2026-1756) zo de tweede Boterkoek-regel op KRS-2026-0105 (6 stuks, order KRS-2026-1671). De som-check op het totaal blijft het vangnet.
- Laatste deel van een regel = restbedrag (sinds 7 okt 2026): maakt een deel-credit een factuurregel compleet na eerdere delen, dan crediteert hij precies wat van die regel nog over is (`_earlier_credits`, `_parse_credit_line` in `orders/services/credit_note_service.py`), in plaats van zelf af te ronden. Anders kwamen twee halve regels (2 x 4,585) uit op 9,18 bij een regel van 9,17, en ging er meer terug dan betaald. Het restbedrag wordt binnen de row-lock berekend. De dubbel-ingediend-check vergelijkt daarom welke regels hoeveel stuks gecrediteerd worden (`_correctie_sleutel`), niet de bedragen: een tweede identieke indiening kan door het restbedrag een cent anders uitkomen en is toch dubbel. Een dubbele indiening gaat (idempotent) nog eens langs `sync_or_queue_invoice`, zodat een creditfactuur waarvan de eerste indiening wegviel vóór de boekhouding-stap toch in Moneybird komt. Som-check: 1 cent speling per creditfactuur voor afronding van deel-credits. Opnieuw proberen zonder ruimte
  gaat niet meer "wachten" maar meldt de reden.
- Annuleren terwijl een credit-refund op de orderbetaling loopt: de rest (betaling min wat al terug of
  onderweg is) wordt een wachtende order-refund (`RefundService.queue_order_refund`) die de wachtrij
  start zodra de credit-refund klaar is. De annuleringsmail telt credit-refunds niet mee.
- Verloren Mollie-antwoord: een refund zonder `re_`-id die mislukte (time-out) of als `queued` bleef
  hangen (> 10 minuten) wordt bij Mollie nagevraagd en overgenomen als hij daar toch bestaat
  (`RefundService.adopt_lost_credit_refund`). "Zelf overgemaakt" doet die check eerst en weigert als
  Mollie de refund heeft of niet bereikbaar is.

## Moneybird
- Mollie-route: is de refund `refunded`, dan zet de credit-hook de boekhoudbetaling op `pending`; de
  achtergrondtaak `sync_accounting_payments` registreert via `sync_invoice_payment` een betaling met
  negatief bedrag, het `re_`-kenmerk en grootboek Tussenrekening Mollie (mapping 1300) op de
  creditfactuur (`accounting_payment_sync._push_credit_refund_payment`). Wacht tot de creditfactuur
  zelf in Moneybird staat; fouten gaan naar failed met de bestaande retry.
- Zelf overgemaakt: geen push; Moneybird lettert de bankmutatie af (zoals handmatig betaald).
- De creditfactuur zelf gaat bij het aanmaken naar de boekhouding (`accounting_sync.sync_or_queue_invoice`,
  volgens de sync-frequentie), ook als de creditmail niet uitgaat. Mislukt die sync, dan staat de
  SYNC-chip ook bij een creditfactuur in de lijst.
- Live geverifieerd 5 okt 2026 op de testadministratie "Developer administratie MadeFlow" (lokaal, de
  feature-server heeft geen Moneybird-koppeling): creditfactuur 2026-0004 met betaling -21,80 en
  kenmerk `re_...` stond daarna op `paid`, open 0,00.

## Read-side
- Dashboard "openstaand" (`orders/views/dashboard.py:_get_outstanding_data`) en Rapportage-tegel
  "Openstaand" (`orders/views/reports_kpi_api.py`): alleen gewone facturen. Voorheen werd een creditfactuur van het openstaande bedrag afgetrokken (verrekening).
- Orderdetail (`payments/refund_totals.py:refund_summary`): een credit-refund telt mee in wat er al
  terug is (`remaining`, `completed`), maar niet als lopende of mislukte terugbetaling van de bestelling.
- Klantsaldo (`customers/models.py`), openstaand-CSV (`orders/views/reports_export.py`) en drift
  sloten credit al uit. Een factuur-CSV met statuskolom bestaat niet.
- Payout-aansluiting (`payments/payout_sync.py`): matcht alleen orderbetalingen op `tr_`; een
  credit-refund staat in de settlement onder refunds en wordt daar als refund verklaard.

## Wat de klant leest
De creditmail (u-vorm) zegt woord voor woord wat er gebeurt:
- Mollie: "Wij storten EUR X terug op de rekening waarmee u betaald heeft. U hoeft hiervoor niets te doen."
- Handmatig: "Wij maken EUR X binnenkort naar u over."
- Staat de originele factuur nog open: "Factuur <nr> betaalt u gewoon volledig."

De PDF krijgt de slotregel "Dit bedrag storten wij terug op uw rekening." in een blok
"TERUGBETALING". Voorheen stond op de creditfactuur-PDF het blok "BETAALINSTRUCTIE" met een negatief
bedrag en het IBAN van de bakker, alsof de klant moest betalen.

De gedeelde mail-footer ("Je ontvangt deze e-mail omdat je ...") is nog je-vorm; buiten scope.

## Buiten scope
- Verrekening met openstaand saldo (besluit van de productowner).
- Knop "Klant heeft zelf verrekend" (later).
- Automatische refund op incasso-betalingen (storno-risico).
- Klant-IBAN opslaan in MadeFlow.
- Factuur-/creditmail via de email-queue.

## Hoe testen (E2E feature-server, Mollie-testsleutel)
1. Betaallink-factuur betalen, dan een creditfactuur van EUR 0,01: modal zegt "wordt automatisch
   teruggestort via Mollie", lijst toont "Terugstorting loopt", na de webhook (of "Status
   verversen") "Terugbetaald" en de rij staat bij Betaald.
2. Onbetaalde factuur, creditfactuur: "Terug te betalen", regel "Maak EUR X over naar ...", knop
   "Terugbetaald" met bevestiging, daarna "Terugbetaald (zelf overgemaakt)".
3. Incasso-factuur: altijd handmatig.
4. Tweede creditfactuur op dezelfde betaling terwijl de eerste loopt: wacht ("Wacht op een eerdere
   terugstorting"), start na de eerste; nooit meer terug dan betaald.
5. Creditmail in beide varianten op een eigen adres: u-vorm, geen verrekening, bij een open
   origineel "Factuur <nr> betaalt u gewoon volledig."; PDF met blok "TERUGBETALING".
6. Factuurlijst: creditfactuur nooit in Open/Te laat, geen herinnering of markeer-betaald.
7. Orderdetail van een webshop-order met creditfactuur: geen "terugbetaling mislukt/loopt" van de
   bestelling door de credit-refund.

## Bekende grenzen
- Factuur achteraf bij een betaalde webshoporder (trace COMMIT_23 verkopen per post, 5 okt 2026): de omzet telt niet dubbel (de dagomzet wordt herberekend of gecorrigeerd), maar de factuur blijft open. Alleen het automatische pad (`OrderStatusService._auto_create_invoice`) zet hem op betaald; de knop "Factuur maken" en de PDF-download niet. Gevolg: de creditfactuur kiest de handmatige route in plaats van Mollie, en in Moneybird staat de factuur zonder betaling. Op prod kwam dit op 5 okt niet voor (0 gevallen).
- De gedeelde mail-footer is nog je-vorm ("Je ontvangt deze e-mail omdat je ...").
- Op mobiel (< 560px) staat de wat-nu-tekst niet in de lijstrij (`.inv-next` verborgen); de badge
  wel, en het detail toont de volledige regel.

## De oorspronkelijke factuur gaat mee naar de boekhouding

Een factuur wordt normaal geboekt bij het versturen. Bij een terugbetaling aan een klant die nooit om een factuur vroeg, wordt de factuur alleen gemaakt om te kunnen crediteren en dus nooit gemaild. Die factuur bleef daardoor buiten de boekhouding, terwijl de bestelling al uit de dagomzet was gehaald: de omzet stond te laag en de creditfactuur mislukte omdat het boekhoudpakket de factuur niet kende (gevonden op 22 nov 2026, € 7,00 bij één klant). `book_credit_note` stuurt daarom eerst de oorspronkelijke factuur naar de boekhouding als die betaald of verstuurd is en nog nooit geboekt, zonder mail, en daarna de creditfactuur.
