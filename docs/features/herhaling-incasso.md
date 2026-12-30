# Automatische incasso op vaste bestellingen

## Gedeelde API-rolgrens

Alle herhalingen-acties, inclusief lijst, CRUD en acties met eigen permissions,
vereisen een actieve klant in de huidige tenant of personeel vanaf employee.
Een cashier heeft geen personeelsbevoegdheden voor herhalingen. Heeft deze
gebruiker ook een klantaccount, dan gelden uitsluitend diens eigen klantrechten.
De bestaande superuser- en demo-uitzonderingen blijven gelden.
`HerhalingToegang` in `recurring_orders/permissions.py` bewaakt de ingang;
querysets, serializers en objectrechten gebruiken dezelfde `is_medewerker`.
Tests: `recurring_orders.tests_api_rolgrens`, naast de bestaande API- en incassotests.
De deploy-smoke kiest eveneens een actieve gebruiker vanaf employee (of de
bestaande demo/superuser-uitzondering); een kassamedewerker is geen geldig
personeels-happy-path. Tests: `recurring_orders.tests_smoke_recurring_orders`.

> Status: in aanbouw (PLAN_HERHALING_INCASSO, COMMIT_1 t/m COMMIT_20). Deze doc groeit
> per commit mee; secties die nog niet bestaan zijn als "volgt in COMMIT_x" gemarkeerd.

## Wat het doet

Een bakker zet een vaste bestelling op "Automatische incasso". De klant krijgt een mail,
bevestigt de bestelling op een eigen pagina en betaalt de eerste keer via iDEAL. Die eerste
betaling is meteen de machtiging. Daarna hoeft de klant niets meer te doen: de bestelling
staat elke keer klaar, eens per maand komt de verzamelfactuur en twee dagen later wordt het
bedrag automatisch afgeschreven. Sluit de bakkerij, dan vervallen de klaarstaande
herhaal-bestellingen voor die dagen, dus er wordt nooit afgeschreven voor brood dat er niet
was. In het herhalingen-overzicht ziet de bakker per klant of de machtiging nog wacht, loopt,
mislukt is of teruggeboekt.

## Waarom het bestaat

Een klant van Het Lekkerste Winkeltje vroeg of haar wekelijkse bestelling een vaste bestelling
kon worden met automatische incasso. Vandaag kan dat alleen "op rekening": de klant krijgt een
factuur en moet elke maand zelf overmaken. Dat kost de bakker naloopwerk en de klant een
handeling die niets toevoegt. Met een machtiging loopt het geld vanzelf mee met het brood, en
blijft de bakker eigenaar van het moment: eerst de factuur, dan pas de afschrijving.

## Vaste bestelling vanuit de webshop-checkout

Een ingelogde klant kan meteen kiezen om dezelfde bestelling te herhalen. In de checkout kan dat
alleen bij afhalen: `_validate_recurring_checkout` en de serializer weigeren een bezorging, ook al
laat de poort (`self_start`) bezorgen sinds 8 sep 2026 toe (apart item in de vault). Een gast kan
het ook, met activatie via de mail: zie `docs/features/vaste-bestelling-als-gast.md`. Zonder geldige
machtiging is de checkoutbetaling meteen de eerste incassobetaling; de machtiging staat dan op
`pending` (ingelogd) of `awaiting_activation` (gast, telt nergens mee tot de klik). De voorgestelde eerste
herhaaldatum is de gekozen fulfilment-datum plus zeven dagen en schuift mee als de klant die datum
wijzigt. Zodra de klant de startdatum zelf bewerkt,
blijft die handmatige keuze staan. Het uitlegblok noemt de regels, het gekozen ritme en het
bedrag per keer met de juiste btw-aanduiding.

De eerste herhaaldatum moet strikt na de afhaaldatum van de bronbestelling liggen. De API en de
centrale service dwingen dezelfde regel af, zodat een directe servicecall hem niet kan omzeilen.
Legacy-herhalingen zonder bronbestelling behouden de bestaande datumvalidatie; ook oude
bronbestellingen zonder afhaaldatum kunnen niet tegen een ontbrekende grens worden vergeleken.

De eerste checkout-POST bevat geneste ritmevelden zonder klant- of order-id uit de browser. De
server leidt beide af en bewaart order plus pending intentie in één transactie. Replay hergebruikt
beide rijen bij dezelfde sleutel en payload en weigert een afwijkende intentie. De browser doet
geen tweede herhaal-POST en bewaart geen herstelpoging in `sessionStorage`. De bevestigingspagina
leest de intentie opnieuw van de server en toont alleen de serverstatus: wachtend op betaling,
afgewezen, actief, of wachtend op bevestiging van de incasso-aanvraag per e-mail.

De trackinglink bewijst alleen dat iemand de orderbevestiging mag bekijken. Herhaalstatus en de
status van een incasso-aanvraag zijn accountgegevens: alleen het actieve account dat aan dezelfde
tenant en klant als de order gekoppeld is, krijgt die informatie. Voor een gast of een ander
ingelogd account stopt de contextservice met een lege context, vóór de schedulelookup en vóór het
opbouwen van uitleg of POST-opties.

De checkoutkeuze wordt vóór activatie duurzaam bewaard als één tenant- en klantgebonden
`RecurringCheckoutIntent` per bronorder. Zij bevat losse, gevalideerde ritme- en betaalvelden en
kan als `pending`, `activated` of `rejected` eindigen. Alleen een geactiveerde intentie verwijst naar
haar `OrderSchedule`; de generator leest uitsluitend actieve schedules en negeert intenties.

De activatie volgt uitsluitend uit serverwaarheid. Mollie- en BTCPay-uitkomsten worden na het
vastleggen van het betaalfeit verwerkt; `cod`, `on_account`, demo en EUR 0 volgen na succesvolle
orderacceptatie. De activatieservice verifieert tenant, klant, orderstatus en het betaalfeit opnieuw,
maakt maximaal één schedule en zet intentie plus schedulekoppeling atomair vast. Een dubbele callback
is een no-op. Een activatiefout wordt gelogd maar draait het betaalfeit of de geaccepteerde order niet
terug. Als een verouderde browserasset toch nog het oude clientpad uitvoert, adopteert de service
een al passend schedule.

Render-check COMMIT_10, 2 september 2026: de pending serverstatus is lokaal met echte
checkoutdata gecontroleerd op 1440 px en exact 375 px. De kaart toont alleen de wachttekst,
zonder tweede POST-knop, overflow of afgebroken tekst. Tijdelijke artifacts:
`/private/tmp/checkout-recurring-pending-desktop.png` en
`/private/tmp/checkout-recurring-pending-375.png`.

## Waar de code leeft

Voorlopig, groeit per commit mee.

- `payments/models_mandate.py` -> `DirectDebitMandate`: het mandaat per klant (status, Mollie-id,
  eerste betaling, bevestig-moment en -snapshot, laatste mislukking). Tenant-gescoopt via
  `TenantQuerySet.as_manager()`; re-export in `payments/models.py` zodat `from payments.models
  import DirectDebitMandate` blijft werken.
- `customers/models.py` -> `Customer.mollie_customer_id`: het klant-id bij Mollie, nodig om een
  betaling aan een mandaat te hangen. Geen secret, gewoon een referentie.
- `core/models/tenant.py` -> `Tenant.direct_debit_enabled`: de platform-poort. Uit = de keuze
  bestaat niet voor die bakkerij.
- `recurring_orders/models/template.py` -> `PAYMENT_METHOD_CHOICES` met `direct_debit`: de keuze
  op de herhaling-template.
- `audit_checks/tenant_scoping.py` -> `EXPECTED_TENANT_MODEL_COUNT`: teller van tenant-modellen,
  81 sinds `DirectDebitMandate`.
- `recurring_orders/services/generate.py` -> `_order_payment_method_for(template)`: vertaalt de
  keuze `direct_debit` naar een `on_account`-order, zodat de cron-order het gewone factuurspoor
  volgt en direct naar `processing` gaat.
- `payments/tests_mandate_datamodel.py` -> `DirectDebitMandateModelTests`,
  `DirectDebitMandateTenantScopingTests`, `RecurringPaymentMethodChoicesTests`.
- `payments/services_direct_debit.py` -> `verify_direct_debit_ready(tenant)`: kan het
  Mollie-profiel een machtiging aan? Fail-closed, gecachet per uur per bakkerij. Mollie houdt twee
  lijsten bij: `sequenceType="first"` (waarmee je een machtiging ophaalt) en `"recurring"`
  (waarmee je afschrijft). iDEAL moet in de first-lijst staan, SEPA-incasso in eender welke van de
  twee.
- `recurring_orders/tests_generate_direct_debit.py` -> `OrderPaymentMethodForTemplateTests`,
  `GenerateDueOrderDirectDebitTests`.
- `payments/tests_direct_debit_profile.py` -> `VerifyDirectDebitReadyTests`.
- `recurring_orders/services/mandate_invite.py` -> `make_mandate_invite_token(mandate)` en
  `load_mandate_invite(token, tenant)`: het ondertekende token van de bevestiglink. Scope
  `recurring-mandate`, eigen salt, zeven dagen geldig, payload met tenant, mandaat en
  `invite_sent_at`. Weigert ook een aanvraag die is ingetrokken: de herhaling moet nog wachten
  (`awaiting_confirmation`). `confirm_mandate_request` heeft datzelfde vangnet en geeft dan
  `withdrawn`: geen order, geen betaling, geen `ScheduleOrderLink`. De bezoeker leest in alle
  gevallen exact dezelfde neutrale tekst als bij een verlopen link.
- `recurring_orders/services/mandate.py` -> `request_mandate(...)` (herhaling in de wacht
  aanmaken: `is_active=False` plus `awaiting_confirmation=True`, mandaat op `pending`,
  `log_activity`), `direct_debit_refusal_reason(...)` (de vijf poorten met hun leesbare reden) en
  `account_possible_for(...)`. Bestaat er al een geldige machtiging, dan zet
  `start_mandate_for_schedule` de herhaling meteen aan en wist hij het wachten in dezelfde stap;
  anders zou de rij tegelijk lopen en wachten en dat weigert de CheckConstraint.
- `recurring_orders/tests_services_mandate_invite.py` -> `MandateInviteTokenTests`.
- `recurring_orders/serializers_mandate.py` -> `OrderScheduleWithPaymentMethodSerializer`: het
  veld `payment_method` op de bestaande herhalingen-API; `recurring_orders/views.py` gebruikt hem
  als `serializer_class` van `OrderScheduleViewSet`.
- `recurring_orders/tests_services_mandate.py` -> `AccountPossibleForTests`,
  `RequestMandateTests`.
- `recurring_orders/services/mandate_overview.py` -> `build_mandate_overview(mandate)`: de regels,
  het ritme, het afhaalpunt en het bedrag per keer, live geresolved langs hetzelfde prijs-pad als
  de order-creatie. Eén bron voor de bevestigmail, de bevestigpagina én de eenmalige extra's: de
  module levert daarnaast `prijscontext_voor(customer)` en `amount_for_line(line, customer)`, en
  een leesbare regel is een template-regel, een orderregel of een eenmalige extra. Wie hier een
  bedrag nodig heeft, gebruikt deze functies; een tweede rekenpad geeft vroeg of laat een ander
  bedrag dan de factuur.
- `recurring_orders/tests_serializers_mandate.py` -> `MandateApiTests`.
- `recurring_orders/services/mandate.py` -> `send_mandate_invite_mail(mandate)`: zet de mail na
  commit in de queue, met een idempotency-key op `invite_sent_at`.
- `notifications/context/recurring_orders.py` -> `build_recurring_mandate_request_context(...)`;
  `notifications/email_queue/_renderers.py` -> `render_recurring_mandate_request(...)` (maakt de
  bevestiglink pas op verzendmoment); registratie in `notifications/email_queue/tasks.py`, label
  in `notifications/constants.py`.
- `templates/emails/recurring_mandate_request.html` -> de mail zelf (vignet A van het anker).
- `recurring_orders/tests_services_mandate_overview.py` -> `MandateOverviewTests`.
- `payments/services_direct_debit.py` -> `ensure_mollie_customer(customer, tenant)`: het
  Mollie-klant-id waar de machtiging aan hangt, idempotent aangemaakt.
- `payments/services.py` -> `create_payment(..., sequence_type=, mollie_customer_id=, method=)`:
  optionele uitbreiding voor de first-betaling; zonder die argumenten is het gedrag ongewijzigd.
- `recurring_orders/tests_services_mandate_mail.py` -> `MandateInviteMailTests`.
- `payments/tests_services_direct_debit_customer.py` -> `EnsureMollieCustomerTests`,
  `CreatePaymentSequenceTypeTests`.
- `recurring_orders/services/mandate_overview.py` -> `first_confirmable_run_date(schedule)`: de
  eerste afhaaldag die op het ritme valt, buiten een sluiting, en binnen de besteltijd van de
  bakkerij en van het langzaamste product.
- `recurring_orders/services/mandate_confirm.py` -> `confirm_mandate_request(mandate, ip=...)`:
  snapshot vastleggen, de eerste bestelling aanmaken en de iDEAL-betaling met `sequenceType:
  first` starten; `first_order_idempotency_key(...)` maakt de sleutel per poging. De rij-lock
  gebruikt `select_for_update(of=("self",))`: alleen het mandaat wordt gelockt, omdat PostgreSQL
  een kale `FOR UPDATE` weigert op de nullable joins uit `select_related`.
  Bij een nieuwe poging op dezelfde afhaaldag verhuist de `ScheduleOrderLink` van de dode
  bestelling naar de nieuwe (`_link_first_order`). Tot 21 sep 2026 bleef hij op de mislukte staan:
  de betaalde bestelling van die week hing dan nergens aan, was onzichtbaar in Mijn herhalingen en
  daar niet te verzetten (Margreet, KRS-2026-1667/1668). Een link naar een levende bestelling
  blijft staan.
  Dat werkt ook bij een lopende herhaling die naar incasso is omgezet (die staat op `is_active` en
  de cron draait mee): zolang er een machtiging op `pending` staat, schuift de cron een gedekte dag
  niet door (`_wacht_op_eerste_betaling` in `generate.py`), zodat de nieuwe poging op dezelfde dag
  landt.
- `recurring_orders/tests_services_mandate_confirm.py` -> `MandateConfirmTestBase`,
  `ConfirmMandateRequestTests`;
  `recurring_orders/tests_services_mandate_confirm_refusals.py` -> `ConfirmMandateRefusalTests`
  (de weigeringen: al bevestigd, Mollie-fout, bedrag nul, geen haalbare dag).
- `shop/forms.py` -> `MandateConfirmForm`: het akkoord-vinkje plus een honeypot; de buitendeur van
  de publieke bevestigpagina. Tests in `shop/tests_forms.py`.
- `shop/views/recurring_confirm.py` -> `mandate_confirm`: de kaart tonen en bij akkoord de eerste
  betaling starten. Alleen HTTP; geen sessie, dus niets in `tests/auth_entrypoints.json`.
- `templates/webshop/recurring_confirm.html` en `recurring_confirm_result.html` -> vignet B van
  het anker; kale pagina zonder menu, `noindex`, `no-store`.
- `shop/views/recurring_confirm.py` -> `mandate_confirm_return`: de terugkeerpagina na iDEAL;
  vraagt zo nodig één keer bij Mollie na, muteert zelf niets aan het mandaat.
- `shop/urls.py` -> `herhaling/bevestigen/<token>/` en `herhaling/bevestigd/<token>/`. De
  terugkeerpagina draait op een eigen ondertekend token (`make_mandate_return_token`, scope
  `recurring-mandate-return`, twee uur geldig) en heeft een ratelimit: hij vraagt zo nodig de
  status bij Mollie op, dus een opsombaar id zou een rem-loos pad zijn.
- `shop/tests_recurring_confirm.py` -> `MandateConfirmPageTests`;
  `shop/tests_recurring_confirm_return.py` -> `MandateConfirmReturnTests`.
- `payments/models.py` -> `Payment.direct_debit_mandate`: de machtiging waarmee deze betaling is
  afgeschreven, vastgelegd bij het aanmaken. Achteraf is dat niet meer af te leiden. Het is ook
  het harde onderscheid tussen een incasso-betaling en een BTCPay-betaling op dezelfde factuur.
- `payments/services_direct_debit.py` -> `activate_mandate(payment, mollie_payment)` (mandaat-id
  uit het OPGEHAALDE Mollie-object), `handle_first_payment_paid(...)` (mandaat geldig, account,
  herhaling aan) en `is_mandate_first_order(order)` (het faalpad-predicaat).
- `payments/services.py` -> haakje in `process_webhook`, in de `paid`-tak, vóór de
  order-transitie. Twee regels; de logica leeft in de service.
- `recurring_orders/services/mandate.py` -> `ensure_customer_account_for_mandate(mandate)` en
  `activate_schedule_after_mandate(mandate)` (herhaling aan, `awaiting_confirmation` uit).
  Het account krijgt ook een `next_invoice_date` (`_first_monthly_invoice_date`): zonder die datum
  pakt `generate_invoices` het nooit op, en dan komt er geen maandfactuur en geen afschrijving
  (hotfix 13 sep 2026; op prod stonden drie Korenschoof-accounts zonder datum).
- `orders/services/_order_status_email.py` en `shop/views/status.py` -> slaan de eerste
  machtiging-bestelling over: geen "betaling mislukt"-mail, geen retry-pagina.
- `recurring_orders/tests_services_mandate_activation.py` -> `MandateActivationTests`.
- `recurring_orders/services/mandate.py` -> `send_mandate_confirmed_mail(mandate, password_url)`.
- `templates/emails/recurring_mandate_confirmed.html` -> de klantmail.
- `recurring_orders/services/mandate.py` -> `notify_tenant_mandate_confirmed(mandate)`: melding in
  de bel en/of een mail, volgens `tenant.notification_preference`; template
  `templates/emails/baker_mandate_confirmed.html`. Tests in
  `recurring_orders/tests_services_mandate_baker_notify.py`.
- `recurring_orders/tests_services_mandate_confirmed_mail.py` -> `MandateConfirmedMailTests`.
- `recurring_orders/services/mandate_switch.py` -> `send_mandate_ended_mail(mandate, vervallen=)`:
  het bericht als een aanvraag eindigt. Twee mails, één bouwer
  (`build_recurring_mandate_ended_context`) en twee templates
  (`templates/emails/recurring_mandate_withdrawn.html` en `recurring_mandate_expired.html`), want
  alleen de aanleiding verschilt: de klant trok hem in, of de termijn liep af. In beide gevallen
  leest de klant dat er niets is afgeschreven en dat een nieuwe aanvraag altijd kan. Precies één
  mail per machtiging (idempotency-key op het mandaat-id), en géén mail zolang de aanvraag nog voor
  een andere wachtende herhaling doorloopt: dan is er niets geëindigd. Geen bevestiglink in deze
  mails; die aanvraag bestaat niet meer.
- `recurring_orders/tests_services_mandate_ended_mail.py` -> `MandateEndedMailTests`,
  `MandateEndedRenderTests`.
- Volgt in COMMIT_3 t/m COMMIT_18: `payments/services_direct_debit.py` (Mollie-klant, eerste
  betaling, afschrijving, herverificatie, `mandate_display`), `recurring_orders/services/mandate.py`
  (aanvraag, bevestiging, activering), `recurring_orders/services/mandate_invite.py` (token),
  `recurring_orders/services/closure_cancel.py` (sluiting), `shop/views/recurring_confirm.py`
  (publieke bevestigpagina), `recurring_orders/serializers_mandate.py` +
  `recurring_orders/views_mandate.py` (backoffice-API).

- `recurring_orders/services/create.py` -> `stop_schedule(schedule)`: zet `is_active` en
  `awaiting_confirmation` allebei uit en trekt een openstaande aanvraag in
  (`withdraw_mandate_request`). De check gaat op `awaiting_confirmation`, niet op de betaalwijze:
  een lopende incasso-herhaling stoppen laat de machtiging juist staan, want daar kunnen nog
  openstaande facturen aan hangen.

### Sluiting ruimt klaarstaande bestellingen op

- `recurring_orders/services/closure_cancel.py` -> `cancel_recurring_orders_in_closure(tenant)`
  annuleert herhaal-bestellingen waarvan de afhaaldag in een actieve, blokkerende mededeling valt,
  en `after_closure_saved(tenant, actor)` is de fail-open wikkel eromheen.
- Aangeroepen na het opslaan of bewerken van een mededeling (`announcements/views.py`), na het
  aanzetten ervan (`announcements/views_settings.py`) en als vangnet in de dagelijkse cron
  (`generate_recurring_orders`).
- `notify_closure_cancellations(tenant, summary)` mailt de klant per vervallen dag (idempotency-key
  op herhaling plus datum) en geeft de bakker één gebundelde melding. De sluitingstekst komt pas in
  de renderer en alleen als het bericht ook voor klantogen bedoeld is; een stille sluiting krijgt de
  neutrale standaardzin.
- Mail: `templates/emails/recurring_order_cancelled_by_closure.html`, renderer
  `render_recurring_order_cancelled_by_closure` (in `notifications/email_queue/_renderers_recurring.py`,
  waar ook de twee machtiging-renderers wonen: `_renderers.py` raakte de 1000-regelgrens), context
  `build_recurring_order_cancelled_by_closure_context`.
- Tests: `recurring_orders/tests_services_closure_cancel.py` en
  `recurring_orders/tests_services_closure_cancel_mail.py`.
- De echte leverdag telt, niet de ritmedag (3 dec 2026): een verzette bestelling met een ritmedag in het
  verleden vervalt als haar nieuwe dag dicht gaat, en een bestelling met een leverdag vóór vandaag
  blijft altijd staan. Tests: `recurring_orders/tests_services_closure_cancel_verzet.py`.

### De maandelijkse afschrijving

`Payment` heeft voor nieuwe providerintenties een nullable tenant-id-snapshot en een aparte
providercreatiestatus. Partiële databaseconstraints staan per tenant en doel maximaal één levende
nieuwe intentie toe en maken de idempotentiesleutel per tenant uniek. Legacybetalingen houden lege
nieuwe velden en blijven daardoor geldig. `payments/payment_intent.py` reserveert tenant, doel,
bedrag, methode en providersleutel atomair vóór een externe call en adopteert alleen exact dezelfde
poging. De status onderscheidt gereserveerd, ingediend, ambigue en definitief afgewezen; alleen de
laatste uitkomst opent het doel voor een nieuwe sleutel. De incasso gebruikt per factuur en poging
een stabiele sleutel en geeft die expliciet aan Mollie mee. Een transportfout houdt dezelfde
intentie herneembaar; pas een bewezen, niet-herneembare 4xx-afwijzing maakt het volgende
pogingnummer vrij. De providercall draait buiten het databaseslot.

De Mollie-metadata bevat ook het lokale intentie-id en de sleutel. Komt de webhook binnen nadat de
create-response verloren ging, dan haalt de endpoint de betaling via het tenantgebonden
Mollie-profiel op en koppelt hem alleen aan een intentie met dezelfde tenant, hetzelfde id en
dezelfde sleutel. Zo kan een late webhook de lokale waarheid herstellen zonder een tweede incasso.
COMMIT_13 sluit POS afzonderlijk op hetzelfde protocol aan.

- `payments/services_direct_debit.py` -> `charge_invoice_via_mandate(invoice)` schrijft één
  factuur af en geeft altijd een reden terug (`charged`, `no_mandate`, `zero_amount`,
  `over_limit`, `already_paid`, `pending_exists`, `gate_closed`, `error`).
  `charge_due_invoices_via_mandate(tenant, today, dry_run=)` doet de ronde.
- Aangeroepen in `orders/management/commands/generate_invoices.py`, in dezelfde dagelijkse
  06:00-run, ná het maken en versturen. Facturen worden pas twee dagen na hun `sent_at`
  afgeschreven: de factuurmail is de vooraankondiging.
- De betaling hangt aan de FACTUUR, niet aan een bestelling: een maandfactuur dekt meerdere
  bestellingen en `Payment` staat precies één doel toe.
- Boven EUR 1.000 wordt er niet afgeschreven; de bakker krijgt een melding en de klant houdt zijn
  gewone betaallink.
- `invoice_will_be_debited(invoice)` is de beslisregel die de factuurmail gebruikt: dezelfde
  voorwaarden als de afschrijving, zonder externe calls (hij draait ook in de mail-worker). Staat
  hij op True, dan maakt `orders/services/invoice_email.py` geen betaallink en toont de mail de
  regel "Dit bedrag wordt over 2 dagen automatisch van uw rekening afgeschreven" in plaats van de
  knop; de IBAN-blokken vallen dan ook weg.
- Tests: `payments/tests_services_direct_debit_charge.py` en
  `payments/tests_services_invoice_mail_variant.py`.

### Wat er na de afschrijving gebeurt

- `orders/services/invoice_payment_confirm.py` -> `confirm_invoice_paid_from_mandate(invoice)` is
  de zuster van het bitcoin-pad: zelfde boekhoud-sync, andere herkomst.
  `reopen_invoice_after_chargeback(invoice)` draait dat terug bij een terugboeking, zodat de
  factuur weer open staat en in de herinneringsladder komt.
- `payments/services_direct_debit.py` -> `process_invoice_direct_debit_webhook(mollie_payment_id)`
  herkent een incasso-betaling (een `Payment` met een factuur als doel), haalt de status ALTIJD
  opnieuw bij Mollie op en geeft `None` terug als het er geen is, zodat de gewone
  betaallink-webhook zijn eigen pad loopt. `handle_invoice_payment_status(...)` beslist:
  betaald, mislukt (reden op het mandaat plus melding) of teruggeboekt.
- Boekhouding: `orders/services/accounting_payment_sync.py::_get_mollie_transaction_id` kent een
  geval C voor de incasso-betaling. Die hangt aan de factuur (`order=None`) en er is geen
  betaallink, dus geval A en B vinden hem geen van beide; zonder die tak blijft een afgeschreven
  factuur eeuwig op `accounting_payment_status="pending"` staan.
- Ingang: `payments/views_invoice_webhook.py`.
- `reverify_pending_mandate_payments(tenant)` is het vangnet voor een gemiste webhook: openstaande
  incasso-betalingen ouder dan een dag worden zelf bij Mollie nagevraagd, langs hetzelfde pad.
  Draait in de dagelijkse `generate_invoices`-run. `check_pending_payments` ziet deze betalingen
  niet: die kijkt alleen naar order-betalingen.
- `orders/services/invoice_reminders.py` -> `ReminderDecision.SKIP_DIRECT_DEBIT_PENDING`: zolang er
  een afschrijving loopt is het geld onderweg en stuurt de ladder geen herinnering. De vlag komt
  van de caller (`send_invoice_reminders`), zodat de beslislaag querie-vrij blijft.
- Tests: `orders/tests_services_invoice_direct_debit_confirm.py` en
  `payments/tests_services_direct_debit_webhook.py`.

### Na een mislukte afschrijving

Meldt Mollie een afschrijving als `failed`, `expired` of `canceled` zonder mandaatfout (lege
rekening, storno door de klant), dan biedt de volgende dagronde de factuur opnieuw aan met een
nieuwe sleutel (`incasso:factuur:<id>:poging:<n+1>`) en een nieuwe `payments.create`. Het
pogingnummer in `submit_direct_debit_intent` (`payments/services_direct_debit_intent.py`) telt
daarvoor elke verbruikte poging: definitief afgewezen door de provider (`rejected`) óf daarna
door Mollie als mislukt gemeld (`Payment.status` in `TERMINAL_FAILURE_STATUSES`, gedefinieerd in
`payments/payment_intent.py`). Tot 3 september 2026 telde alleen `rejected` mee; de webhook laat
`provider_creation_status` op `submitted` staan, dus de volgende ronde adopteerde eeuwig dezelfde
sleutel en gaf `pending_exists` terug: één lege rekening betekende nooit meer een incasso voor die
factuur (BTR-2026-0008; in v2.78.1 blokkeerde alleen `status="pending"`).

Twee grenzen blijven staan. Een `submitted` poging zonder uitkomst is en blijft `pending_exists`:
het geld kan onderweg zijn. En een mandaatfout (`_is_mandate_error`) trekt het mandaat in via
`_mark_mandate_failure`, waarna `valid_mandate_for` niets meer vindt en de ronde stopt op
`no_mandate`; opnieuw proberen heeft dan geen zin, de klant moet opnieuw machtigen.

Vangnet in het intentieprotocol: `_adopt` weigert een sleutel waarvan de betaling terminaal
mislukt is (`PaymentIntentAlreadyFailed`), zodat POS en incasso dezelfde regel delen en een
mislukte poging nooit stil als lopende poging terugkomt; de incassolus schuift dan door naar het
volgende nummer. Twee rondes kort na elkaar bouwen dezelfde nieuwe sleutel en de tweede adopteert
de eerste: één create. Tests: `payments/tests_direct_debit_intent_retry.py`.

Feature-server-E2E voor deze fix (DoD, ADR-0005): na `/merge` en `make deploy-test` een
incasso-webhook met een gemockte `failed` op de feature-server afvuren en de volgende
`generate_invoices`-ronde een `poging:2` zien maken. Logfragment (in te vullen):

```
(nog niet gedraaid: wacht op /merge richting 1 en make deploy-test door de productowner)
```

### Wat de bakker ziet

- `payments/services_direct_debit.py` -> `mandate_display(customer)`: label, badge-klasse en
  tooltip per status. Eén bron voor het herhalingen-overzicht, het klantdetail en straks de
  facturenlijst; twee labels voor dezelfde staat maakt de bakker onzeker over zijn geld.
- Kolom "Betaling" in `templates/recurring_orders/overview.html` (betaalwijze plus badge) en in
  `templates/customers/_partials/_recurring.html`. De regel `+ eenmalig: ...` staat bewust alleen
  op `/herhalingen/`: dat is het scherm waar de bakker de dag plant. Context uit `recurring_orders/views.py` en
  `customers/services/customer_detail.py`.
- Het overzicht toont wachtende aanvragen **standaard**, niet achter "Inclusief gestopt": daar moet
  de bakker juist iets mee zolang het nog kan. Het filter is `Q(is_active=True) |
  Q(awaiting_confirmation=True)`; gestopt blijft wel achter het alles-filter. De kolom Status komt
  van `schedule_state()`, en bij een wachtende staat de vervaldatum eronder
  (`mandate_expires_at`: `invite_sent_at` plus zeven dagen, dezelfde bron als de opruimtaak, zodat
  lijst en opruiming nooit iets anders zeggen). Pauzeren staat er dan niet: er loopt niets.
- Tests: `payments/tests_services_mandate_display.py`.
- `recurring_orders/services/mandate_switch.py` -> `set_schedule_payment_method(schedule, ...)`
  (naar incasso zonder geldige machtiging start een aanvraag; weg van incasso laat het mandaat
  staan), `resend_mandate_invite(mandate)` (één per uur; de vorige link vervalt) en
  `withdraw_mandate_request(schedule)` (een openstaande aanvraag intrekken: het mandaat gaat naar
  `revoked` als het nog `pending` is en er geen andere herhaling meer op wacht, `WITHDRAW_KEPT`
  als er nog een wacht). Die laatste muteert bewust alleen het mandaat; de toestand van de
  herhaling zet de aanroeper, zodat er één plek is die bepaalt of een herhaling loopt, wacht of
  gestopt is. Blijft de aanvraag staan voor een andere wachtende herhaling, dan gaat het mandaat
  naar die andere wijzen: anders zou de bevestiglink een bestelling maken op de herhaling die net
  is ingetrokken.
- `recurring_orders/views_mandate.py` -> `MandateActionsMixin` met de acties
  `template-payment-method/` en `mandate-invite/` op `OrderScheduleViewSet`; input via
  `TemplatePaymentMethodSerializer`.
- Tests: `recurring_orders/tests_serializers_mandate_switch.py`.
- UI: de kolom Betaling in `templates/recurring_orders/overview.html` is klikbaar en opent het
  paneel "Betaalwijze wijzigen" (keuzerondjes uit dezelfde `PAYMENT_METHOD_CHOICES`); bij een
  wachtende machtiging staat er een knop "Mail opnieuw sturen". Alpine-component
  `recurringList()` in `static/js/webshop/recurring.js`.
- Aanmaken: de "Automatisch herhalen"-modal (`templates/orders/detail/_toolbar.html`) heeft een
  select Betaalwijze; de incasso-optie staat uitgeschakeld met de reden uit
  `direct_debit_refusal_reason`, dezelfde tekst als de API geeft.
- Facturenlijst: chip "INC" zolang er een afschrijving loopt
  (`orders/views/invoice_list_api.py`, veld `direct_debit_pending`, één query per pagina).
- Webshop "Mijn herhalingen" toont alleen de regel "Betaling: automatische incasso"; omzetten
  regelt de bakkerij (v1).
- Instellingen > Betalingen: de card "Automatische incasso"
  (`templates/settings/_card_direct_debit.html`) toont in welke stand de bakkerij staat:
  beschikbaar, niet beschikbaar op het Mollie-profiel, of uit. Alleen tonen; de stand komt uit
  `payments/views_settings.py::_direct_debit_state`, dat dezelfde profielcheck gebruikt als de
  aanvraag zelf. Tests: `payments/tests_settings_direct_debit_card.py`.

## Hoe je het test

```
python manage.py test payments.tests_mandate_datamodel
python manage.py test recurring_orders.tests_generate_direct_debit
python manage.py test payments.tests_direct_debit_profile
python manage.py test recurring_orders.tests_services_mandate_invite
python manage.py test recurring_orders.tests_services_mandate
python manage.py test recurring_orders.tests_serializers_mandate
python manage.py test recurring_orders.tests_services_mandate_overview
python manage.py test recurring_orders.tests_services_mandate_mail
python manage.py test payments.tests_services_direct_debit_customer
python manage.py test recurring_orders.tests_services_mandate_confirm
python manage.py test recurring_orders.tests_services_mandate_confirm_refusals
python manage.py test shop.tests_recurring_confirm
python manage.py test recurring_orders.tests_services_mandate_activation
python manage.py test recurring_orders.tests_services_mandate_confirmed_mail
python manage.py test recurring_orders.tests_services_closure_cancel
python manage.py test recurring_orders.tests_services_closure_cancel_mail
python manage.py test payments.tests_services_direct_debit_charge
python manage.py test payments.tests_services_invoice_mail_variant
python manage.py test orders.tests_services_invoice_direct_debit_confirm
python manage.py test payments.tests_services_direct_debit_webhook
python manage.py test payments.tests_services_direct_debit_reverify
python manage.py test payments.tests_services_mandate_display
python manage.py test recurring_orders.tests_serializers_mandate_switch
python manage.py test tests.test_tenant_scoping
```

Test namen (COMMIT_1):

- `test_attempt_start_op_een` - een nieuw mandaat begint bij poging 1, zodat een tweede
  eerste-order-poging zichtbaar oploopt.
- `test_tweede_open_mandaat_faalt` - een klant kan niet twee openstaande machtigingen hebben
  (`pending` of `valid`); de database weigert de tweede.
- `test_afgesloten_mandaat_blokkeert_nieuw_mandaat_niet` - naast een `revoked` mandaat mag wel
  een nieuwe `pending` staan, anders kan een klant nooit opnieuw machtigen.
- `test_for_tenant_filtert_andere_tenant_weg` - een mandaat van bakkerij A is onzichtbaar via
  `for_tenant(B)`.
- `test_template_keuzelijst_bevat_direct_debit` - de herhaling-template kent de keuze.
- `test_order_keuzelijst_ongewijzigd` - `Order.PAYMENT_METHOD_CHOICES` blijft op 7 codes: de
  order zelf krijgt geen eigen incasso-code.

Test namen (COMMIT_2):

- `test_direct_debit_wordt_op_rekening` - de vertaaltabel zelf.
- `test_incasso_levert_op_rekening_order_in_processing` - de cron-order van een
  incasso-herhaling is een op-rekening-order die meteen in productie loopt.
- `test_incasso_order_komt_nooit_als_mollie_binnen` - misbruikscenario: een `mollie`-order zou
  onbetaalbaar op `pending` blijven staan.

Test namen (COMMIT_3, profielcheck):

- `test_beide_methodes_aanwezig_is_klaar` - alleen iDEAL plus SEPA-incasso telt als klaar.
- `test_mollie_fout_is_niet_klaar` - fail-closed: geen antwoord van Mollie betekent niet
  doorlaten.
- `test_tweede_vraag_binnen_het_uur_raakt_mollie_niet` - het oordeel wordt een uur bewaard.

Test namen (COMMIT_3, token):

- `test_token_van_andere_bakkerij_wordt_geweigerd` - misbruikscenario: tenant-isolatie.
- `test_afgeronde_machtiging_wordt_geweigerd` - na bevestigen is de link op.
- `test_oude_link_vervalt_na_opnieuw_sturen` - "mail opnieuw sturen" maakt de vorige link dood.

Test namen (COMMIT_3, aanvraag):

- `test_herhaling_wacht_en_mandaat_staat_pending` - de herhaling ontstaat inactief met een
  mandaat op `pending`.
- `test_cron_ziet_de_wachtende_herhaling_niet` - de cron filtert op `is_active=True`, dus er
  wordt niets gebakken zolang de klant niet bevestigd heeft.
- `test_poort_dicht_weigert_zonder_sporen` - een weigering laat geen halve herhaling achter.

Test namen (COMMIT_3, buitendeur):

- `test_incasso_aanmaken_geeft_wachtende_herhaling` - de API levert een herhaling die wacht.
- `test_poort_dicht_geeft_400_met_reden` - dezelfde tekst als de service.
- `test_klant_mag_zichzelf_machtigen` - de klant start zijn eigen vaste bestelling op incasso.
- `test_klant_zonder_rekening_account_mag_incasso_kiezen` - `allows_on_account` is geen
  voorwaarde vooraf maar een gevolg: dat vinkje gaat pas aan als de eerste iDEAL-betaling
  binnen is.
- `test_klant_mag_geen_ander_machtigen` - zichzelf mag, een ander nooit.
- `test_zonder_betaalwijze_blijft_bestaand_gedrag` - een herhaling zonder keuze verandert niet.

Test namen (COMMIT_4, bedrag):

- `test_bedrag_is_inclusief_btw_voor_particulieren` - de klant leest wat hij betaalt.
- `test_product_zonder_prijs_telt_niet_mee` - "Prijs op aanvraag", nooit een stille 0,00.

Test namen (COMMIT_4, mail):

- `test_queue_args_dragen_alleen_een_id` - geen klantdata en geen token in de queue.
- `test_idempotency_key_draagt_het_verzendmoment` - één mail per uitnodiging, een nieuwe mail bij
  opnieuw sturen.
- `test_link_uit_de_mail_laadt_de_machtiging` - de link in de mail werkt echt.
- `test_footer_toont_geen_afmeldknop` - categorie "Alleen voorkeuren".

Test namen (COMMIT_5, Mollie-klant):

- `test_maakt_de_klant_een_keer_aan_en_bewaart_het_id` - idempotent.
- `test_first_zonder_klant_weigert_voor_de_mollie_call` - geld zonder machtiging is de ergste
  uitkomst; die wordt aan de voordeur geweigerd.

Test namen (COMMIT_5, eerste afhaaldag):

- `test_eerste_afhaaldag_is_de_geplande_dag` - de geplande dag als die gewoon kan.
- `test_eerste_afhaaldag_springt_over_een_sluiting_heen` - dicht betekent de volgende keer, niet
  stilletjes toch die dag.

Test namen (COMMIT_5, bevestigen):

- `test_bevestigen_maakt_order_en_first_payment` - de eerste bestelling plus een betaling met
  `sequenceType: first`.
- `test_tweede_klik_hergebruikt_dezelfde_bestelling` - dubbelklik geeft nooit twee bestellingen.
- `test_mislukte_eerste_bestelling_geeft_een_nieuwe_poging` - poging 2 met een eigen sleutel.
- `test_nieuwe_poging_zet_de_orderlink_om_naar_de_nieuwe_bestelling` - de link volgt de bestelling
  die er komt, niet de mislukte.
- `test_link_naar_een_levende_bestelling_blijft_staan` - alleen een dode bestelling raakt zijn link
  kwijt.
- `test_omgezette_herhaling_nieuwe_poging_landt_op_dezelfde_dag` - bij een lopende herhaling die naar incasso
  is omgezet schuift de cron de dag niet weg tijdens de eerste betaling; de nieuwe poging landt op
  dezelfde afhaaldag.
- `test_bedrag_van_nul_weigert_zonder_bestelling` - geen betaling betekent geen machtiging.
- `test_mollie_fout_laat_de_bestelling_staan` - de klant kan het gewoon opnieuw proberen.

Test namen (COMMIT_6):

- `test_kaart_toont_regels_ritme_afhaalpunt_en_bedrag` - wat de klant leest.
- `test_token_van_andere_bakkerij_geeft_hetzelfde_antwoord` - geen enumeratie-verschil tussen
  "bestaat niet" en "hoort hier niet".
- `test_gevulde_honeypot_start_geen_betaling` - een bot komt niet bij Mollie.
- `test_openstaande_betaling_wordt_bij_mollie_nagevraagd` - de klant hoeft niet op de webhook te
  wachten.
- `test_machtiging_van_andere_bakkerij_is_onzichtbaar` - de terugkeerpagina is tenant-gescoopt.

Test namen (COMMIT_7):

- `test_machtiging_wordt_geldig_met_het_id_van_mollie` - het id komt uit het opgehaalde object.
- `test_zonder_machtiging_van_mollie_blijft_de_herhaling_stil` - wel geld, geen machtiging: de
  bakker krijgt een melding.
- `test_tweede_webhook_doet_niets` - idempotent.
- `test_ingetrokken_machtiging_wordt_niet_hersteld` - een late betaling maakt een intrekking niet
  ongedaan.
- `test_herhaling_gaat_aan_vanaf_de_afhaal_na_de_eerste` - geen dubbele bestelling op de eerste
  dag.

Test namen (COMMIT_8):

- `test_een_mail_per_machtiging` - idempotency-key op het mandaat.
- `test_nieuw_account_krijgt_de_wachtwoord_link` - zonder die link kan de klant nooit inloggen.
- `test_inbox_geeft_alleen_een_melding` / `test_email_geeft_alleen_een_mail` - de bakker kiest
  zijn kanaal.

Test namen (COMMIT_9):

- `test_klaarstaande_order_in_de_sluiting_vervalt` - het gat: de order stond al klaar, de sluiting
  kwam erna.
- `test_afgehaalde_order_wordt_nooit_geannuleerd` - wat al bij de klant is, blijft van de klant.
- `test_gewone_order_wordt_niet_aangeraakt` - alleen herhaal-bestellingen.
- `test_sluiting_van_a_laat_orders_van_b_staan` - tenant-isolatie.
- `test_aanzetten_van_een_sluiting_ruimt_op` - de hook zit op het aanzetten, niet alleen op het
  aanmaken.
- `test_stille_sluiting_lekt_de_tekst_niet` - een intern briefje gaat nooit naar de klant.
- `test_tweede_ronde_geeft_dezelfde_sleutel` - herhaalde cron-beurten mailen niet opnieuw.

Test namen (COMMIT_11):

- `test_afschrijven_maakt_een_recurring_betaling` - sequenceType recurring met klant en mandaat.
- `test_niet_verstuurde_factuur_wordt_nooit_afgeschreven` - zonder vooraankondiging geen incasso.
- `test_factuur_van_gisteren_wacht_nog` - de klant krijgt twee dagen.
- `test_poort_dicht_schrijft_nooit_af` - een geldig mandaat is niet genoeg.
- `test_fout_bij_een_klant_stopt_de_ronde_niet`.

Test namen (COMMIT_12):

- `test_mail_toont_de_afschrijf_regel_en_geen_knop` - geen dubbelbetaling.
- `test_beslisregel_is_onwaar_als_de_poort_dicht_is` - mail en afschrijving lopen nooit uiteen.
- `test_er_wordt_geen_betaallink_gemaakt` - ook geen Mollie-call.

Test namen (COMMIT_13, boeking):

- `test_terugboeking_zet_de_factuur_terug_op_open` - er is geen geld, dus de factuur is open.
- `test_tweede_keer_boekt_niet_dubbel`.
- `test_mandaatfout_stopt_de_machtiging` - opnieuw proberen heeft geen zin.
- `test_webhook_haalt_de_status_bij_mollie_op` - de webhook-body wordt nooit geloofd.
- `test_onbekende_betaling_laat_het_andere_pad_door`.
- `test_betaling_van_gisteren_wordt_nagevraagd` / `test_verse_betaling_wordt_met_rust_gelaten` -
  het vangnet voor een gemiste webhook.
- `test_lopende_incasso_slaat_de_herinnering_over` - geen herinnering terwijl het geld onderweg is.

Test namen (COMMIT_15):

- `test_wachtend_is_oranje_met_verzenddatum` / `test_actief_is_groen` - de vijf statussen uit het
  anker.
- `test_laatste_machtiging_wint` - na intrekken en opnieuw aanvragen telt de nieuwe stand.

Test namen (COMMIT_16):

- `test_wisselen_naar_incasso_start_een_aanvraag` - de klant krijgt de bevestigmail.
- `test_herhaling_blijft_lopen_bij_het_wisselen` - een lopende herhaling stopt niet.
- `test_wisselen_weg_van_incasso_laat_het_mandaat_staan`.
- `test_opnieuw_sturen_maakt_de_oude_link_ongeldig` - er is altijd precies één geldige link.
- `test_binnen_een_uur_geen_tweede_mail`.

## E2E op prod (draaiboek, nog niet gedraaid)

De hele suite hierboven draait met een gemockte Mollie. Dit is de enige echte proef (ADR-0005).
Vink af tijdens het draaien en vervang deze sectie daarna door het bewijs: logplak met timestamps
en Mollie-ids, plus de screenshots.

**Waarom prod en niet de feature-server.** ADR-0005 wil deze proef op de feature-server. Mollie
keurt SEPA-incasso goed per website-profiel, en op 31 aug 2026 is dat gebeurd voor profiel
**Korenschoof BV**, het profiel van de prod-tenant. Het profiel van `testbakker-feature` heeft die
goedkeuring niet: daar geeft Mollie alleen `creditcard` terug in de first- en recurring-lijst, dus
de poort blijft daar dicht en er valt niets te testen. Besluit van de productowner, 31 aug 2026: de proef gaat op
prod, met een testklant die meedoet. De prijs van dat besluit staat hieronder bij stap 6: drie
faalpaden zijn op prod niet te forceren en blijven alleen door unit-tests gedekt.

Host: `deploy@prod-server`, pad `/srv/bakery-platform`, container `bakery-platform-web-1`,
tenant-slug `korenschoof`. Live Mollie-key, profiel Korenschoof BV, maximum EUR 1.000 per afschrijving.

> **Elke betaling hieronder is echt geld.** De eerste iDEAL-betaling gaat van de rekening van de
> testklant naar de Mollie-rekening van de bakkerij, de afschrijving een maand later ook.
> Terugstorten kan, maar is een handmatige refund in het Mollie-dashboard. Elke `docker exec` met
> `manage.py` op deze host is rood: die kan schrijven, mailen en Mollie aanroepen.

### 0. Vooraf (rood, de productowner)

- [ ] `feature` naar `main` mergen, release-tag, `make deploy-prod`.
- [ ] Sanity: `ssh deploy@prod-server 'docker exec bakery-platform-web-1 python manage.py migrate --check'`
      moet zeggen dat er niets openstaat. Vijf nieuwe migraties, allemaal schema-only.
- [ ] Weet wat deze deploy voor **alle** tenants verandert: de sluiting-opruiming
      (`recurring_orders/services/closure_cancel.py`) zit niet achter de incasso-poort. Vanaf nu
      annuleert een blokkerende mededeling de klaarstaande herhaal-bestellingen op die dagen en
      krijgen die klanten daar een mail over. Dat is het gedrag dat we wilden, maar het is nieuw.
- [ ] In Django admin `direct_debit_enabled` aan voor **alleen** `korenschoof` (fieldset "Automatische
      incasso"). Alle andere tenants blijven op de default `False` en merken niets.

### 1. Afspraak met de testklant

- [ ] De klant weet dat dit een echte test is: hij betaalt eenmalig zijn weekbedrag via iDEAL en
      krijgt daarna de maandfactuur automatisch van zijn rekening afgeschreven.
- [ ] Zijn e-mailadres hoort nog nergens anders in het platform: `User.username` is het e-mailadres
      en dat is platform-breed uniek. Heeft hij al een account bij een andere MadeFlow-bakkerij,
      dan staat de optie straks uitgeschakeld met precies die reden, en is dat geen bug.
- [ ] Noodrem afgesproken (zie stap 7): gaat er iets mis, dan storten we terug via Mollie en zetten
      we de herhaling stop.

### 2. Eerste bewijspunt, zonder iets te doen

- [ ] Instellingen > Betalingen toont de card "Automatische incasso" op **Beschikbaar**. Dit is
      meteen de proef op de fix van 31 aug: iDEAL komt uit de first-lijst, SEPA-incasso uit de
      recurring-lijst. Staat er "niet beschikbaar op je Mollie-profiel", dan hangt de goedkeuring
      nog niet aan de key die op de tenant staat. Het antwoord wordt een uur gecachet.

### 3. Happy path

- [ ] Bestelling van de testklant -> "Automatisch herhalen" -> betaalwijze **Automatische incasso**.
      Staat de optie uitgeschakeld, dan zegt hij zelf waarom (geen e-mailadres, adres al in gebruik,
      poort uit).
- [ ] Herhalingen-overzicht: kolom Betaling toont "Automatische incasso" + oranje
      "Wacht op bevestiging". De herhaling is **inactief**: er wordt nog niets gebakken.
- [ ] Mail "Bevestig je vaste bestelling" bij de klant binnen (screenshot). Regels, ritme,
      afhaalpunt, bedrag, één knop.
- [ ] Klant opent de link op zijn telefoon (screenshot). Kaart met Wat / Wanneer en waar / Zo werkt
      betalen, vinkje, knop met het bedrag.
- [ ] Vinkje + knop -> echte iDEAL-betaling van het weekbedrag.
- [ ] Terug op de bevestigd-pagina: "Je vaste bestelling staat".
- [ ] Backoffice in plaats van de shell: het herhalingen-overzicht toont groen "Machtiging actief"
      en de herhaling staat op actief met een `next_run_date` ná de eerste bestelling. Wil je de
      Mollie-ids erbij, dan kan dat read-only:
      `ssh deploy@prod-server './claude-ro.sh'` (SELECT-only rol, groen). De `manage.py shell`
      van het feature-draaiboek is hier niet nodig.
- [ ] Klantmail "Je vaste bestelling is bevestigd" binnen; bakker ziet de melding in de bel
      (of krijgt de mail, afhankelijk van `notification_preference`).
- [ ] De eerstvolgende reguliere `generate_recurring_orders`-run (elke 15 minuten) zet de
      bestelling klaar. Niet met de hand draaien: dat raakt alle herhalingen van de bakkerij.

### 3b. Tweede aanvraag terwijl de eerste nog wacht

Deze casus had twee koude blikken nodig om boven te komen. Eén machtiging dekt alle vaste
bestellingen van een klant, dus de tweede aanvraag krijgt géén eigen machtiging-rij: hij hangt aan
dezelfde. Elke keer meelopen in het draaiboek.

- [ ] Klant vraagt een tweede vaste bestelling aan terwijl de eerste nog op bevestiging wacht. Er
      komt geen tweede mail en geen tweede machtiging.
- [ ] Beide staan op de klantpagina met de chip `Wacht op jou`, en beide staan in het
      herhalingen-overzicht van de bakker met `Wacht op bevestiging` plus de vervaldatum.
- [ ] De klant bevestigt één keer en betaalt via iDEAL. **Beide** herhalingen gaan lopen (de tweede
      via `_activeer_meewachtende_herhalingen`).
- [ ] Variant: de klant trekt de eerste in terwijl de tweede nog wacht. De machtiging blijft staan,
      de bevestiglink blijft werken en wijst dan naar de tweede herhaling. Er gaat géén mail
      "aanvraag ingetrokken", want de aanvraag loopt gewoon door.

### 4. Sluiting: niet als test aanzetten

Een blokkerende mededeling sluit de webshop voor **alle** klanten op die dag. Dat is op prod geen
vrijblijvende testhandeling.

- [ ] Vink deze stap af op de eerstvolgende **echte** sluiting: de klaarstaande herhaal-bestelling
      gaat op `cancelled`, de klant krijgt één mail "Je vaste bestelling vervalt een keer" met de
      volgende datum, de bakker één gebundelde melding.
- [ ] Tot die dag blijft deze stap open. Het pad is wel gedekt door
      `recurring_orders/tests_services_closure_cancel.py`.

### 5. Factuur en afschrijving: de klok, niet de shell

Op de feature-server zouden we `sent_at` twee dagen terugzetten. Op prod niet: dat is DB-manipulatie
op een echte factuur. `generate_invoices` filtert bovendien op `--tenant`, niet op klant, dus
handmatig draaien maakt en verstuurt de facturen van alle Korenschoof-klanten die eraan toe zijn. Deze stap
loopt dus op de eigen cadans van de klant.

- [ ] Op de factuurdag van de klant: verzamelfactuur + mail **zonder betaalknop**, met de regel over
      afschrijven over 2 dagen en zonder IBAN-blok (screenshot).
- [ ] Facturenlijst toont de chip "INC" en de herinneringsladder zwijgt.
- [ ] Twee dagen later, in de 06:00-run: `Payment` met factuur-doel, in het Mollie-dashboard
      zichtbaar als **recurring** (screenshot).
- [ ] Webhook komt binnen -> factuur betaald, en `accounting_payment_status` blijft niet hangen op
      `pending` (dat was de zwaarste vondst van de koude blik).
- [ ] Boven EUR 1.000 wordt er niet afgeschreven: bakkersmelding + betaallink. Bij een weekbedrag
      van rond de EUR 15 haal je die grens niet, maar het is de grens die Mollie op Korenschoof BV heeft
      gezet.

### 6. Faalpaden: wat op prod wel en niet kan

- [ ] **Wel:** de klant breekt de eerste iDEAL-betaling af. Verwacht: mandaat blijft `pending`, hij
      krijgt **geen** gewone "betaling mislukt"-mail, de retry-pagina stuurt hem door, en opnieuw op
      de bevestiglink klikken werkt.
- **Niet te forceren op prod, bewust overgeslagen:**
  - Afschrijving op `failed`: vereist een rekening zonder saldo bij een echt mens.
  - Webhook onbereikbaar maken: dat is de webhook van alle betalingen van de bakkerij.
  - Terugboeking: alleen als de testklant zelf aanbiedt om bij zijn bank te storneren.

  Deze drie blijven gedekt door de unit-tests met gemockte Mollie
  (`payments/tests_direct_debit_*.py`). Dat is de prijs van een proef op prod, en die is hier
  bewust betaald.

### 7. Noodrem

- [ ] Verder afschrijven stopt direct: `direct_debit_enabled` uit voor `korenschoof`. De poort zit in
      `charge_due_invoices_via_mandate` zelf, dus de eerstvolgende ronde doet niets meer.
- [ ] Herhaling stoppen: paneel Betaalwijze in de backoffice terug naar een andere betaalwijze.
- [ ] Machtiging intrekken: in het Mollie-dashboard, of de klant trekt hem in bij zijn bank.
- [ ] Geld terug: refund in het Mollie-dashboard.

### 8. Bewijs vastleggen

- [ ] Deze sectie vervangen door "E2E op prod (<datum>)" met de logplak en de screenshots.

## De drie toestanden van een vaste bestelling

Een vaste bestelling kent drie toestanden. Ze staan op twee velden van `OrderSchedule`, en met die
twee velden weet je zonder de code te openen waar een herhaling in zit.

| Toestand | `is_active` | `awaiting_confirmation` | Wat er gebeurt |
|---|---|---|---|
| **Loopt** | `True` | `False` | Er wordt gebakken en (bij incasso) afgeschreven. |
| **Wacht op bevestiging** | `False` | `True` | Aangevraagd, nog niet bevestigd. Er wordt niets gebakken en niets afgeschreven. |
| **Gestopt** | `False` | `False` | Bewust beeindigd, door de klant of door de bakker. |

**Pauze is geen aparte toestand.** Een gepauzeerde herhaling loopt: `is_active` blijft `True` en
`pause_schedule` verzet alleen `next_run_date` en `paused_until` (`services/create.py:355-357`).
Dat is een bewust besluit, zie `docs/plans/PLAN_HERHAAL_PAUZE_AFHAALDATUM.md:48`. Wie pauze als
vierde toestand gaat modelleren, breekt het doorschuiven op afhaaldatum.

**Loopt en wacht tegelijk kan niet.** Een `CheckConstraint` op het model verbiedt de combinatie
`is_active=True AND awaiting_confirmation=True`. Reden: twee booleans die samen een toestand vormen
ontsporen stil. Zonder databaseregel is er altijd een pad (een shell, een admin-vinkje, een halve
service-aanroep) dat een rij achterlaat waarvan geen enkel scherm meer weet wat hij is. De
constraint maakt van die stille fout een luide.

`recurring_orders/services/schedule_state.py` -> `schedule_state(schedule)` is de bron voor die
tabel: hij geeft de toestand plus twee labels terug, een voor de klant ("Wacht op jou") en een voor
de bakker ("Wacht op bevestiging"). Zelfde toestand, ander publiek. De functie is puur: alleen de
twee velden van de meegegeven rij, geen query, geen mutatie. Gebruik hem overal waar een scherm de
toestand toont, zodat er niet weer vier plekken ontstaan die elk hun eigen versie vertellen.

`recurring_orders/management/commands/expire_mandate_requests.py` laat de overgang "vervallen"
lopen: elke dag om 07:00 (na de factuurronde van 06:00, waar de afschrijving in zit), per bakkerij
gescoped via `get_non_demo_tenants()`. Een fout bij één bakkerij of één klant stopt de ronde niet.
Hij hergebruikt `stop_schedule` (geen tweede stop-pad) en trekt het mandaat daarna hoe dan ook in:
zolang het op `pending` staat blokkeert het een nieuwe aanvraag, ook als er geen wachtende
herhaling meer aan hangt. `--dry-run` laat zien wat er zou gebeuren zonder iets te wijzigen.

### De overgangen

| Overgang | Van -> naar | Wie | Service |
|---|---|---|---|
| Aanvragen (nieuw) | (bestaat niet) -> wacht | Bakker of klant | `request_mandate` (`services/mandate.py`) |
| Aanvragen (bestaande herhaling omzetten) | loopt -> loopt | Alleen bakker (`REASON_STAFF_ONLY`) | `start_mandate_for_schedule` (`services/mandate.py`) |
| Bevestigen | wacht -> loopt | Klant, via de eerste iDEAL-betaling | `confirm_mandate_request` start de betaling (`services/mandate_confirm.py`); de webhook zet de toestand om via `activate_schedule_after_mandate` en `_activeer_meewachtende_herhalingen` (`services/mandate.py`) |
| Intrekken | wacht -> gestopt | Klant of bakker | `withdraw_mandate_request` (`services/mandate_switch.py`) |
| Vervallen | wacht -> gestopt | Systeem, 7 dagen na de laatst verstuurde uitnodiging | dagelijkse opruimtaak, leest `invite_sent_at` (`payments/models_mandate.py:128`) |
| Stoppen | loopt -> gestopt | Klant of bakker | `stop_schedule` (`services/create.py`) |

Drie dingen die bij die tabel horen:

- **Een lopende herhaling omzetten naar incasso verandert de toestand niet.** Hij loopt al, er
  hangt brood aan, en dat blijft zo terwijl de machtiging wordt opgehaald. Alleen de betaalwijze
  op de template wisselt. Daarom staat er twee keer "loopt".
- **Bevestigen loopt via de webhook, niet via de bevestigpagina.** De klant die op Bevestigen klikt
  start een betaling; pas als Mollie meldt dat die betaald is, gaat de herhaling lopen. Tot dat
  moment blijft hij wachten. Dat is met opzet: een herhaling die aangaat op een belofte bakt brood
  voor een machtiging die er niet is.
- **Vervallen en intrekken komen op hetzelfde uit.** In beide gevallen wordt het mandaat `revoked`
  (als het nog `pending` was en er geen andere herhaling meer op wacht) en gaat
  `awaiting_confirmation` uit. Het verschil zit alleen in wie het deed, en dat staat in de
  activiteitenlog.

**Alleen services zetten deze velden.** Geen view en geen serializer schrijft ze rechtstreeks; in
de API zijn ze read-only, net als `is_active` (`serializers.py:65`). De Django admin is de bekende
uitzondering en staat buiten scope (`recurring_orders/admin.py:11-16`).

### Waarom dit veld er is

Tot 31 aug 2026 waren "wacht op bevestiging" en "gestopt" in de gegevens identiek: allebei
`is_active=False` met `payment_method="direct_debit"` op de template. Daardoor kon
`_activeer_meewachtende_herhalingen` het verschil niet zien en zette de bevestiging van een nieuwe
aanvraag ook een eerder gestopte herhaling weer aan. Dan wordt er brood gebakken en geld
afgeschreven voor een bestelling die de klant zelf had beeindigd. Dat is de schade waar dit veld
tegen beschermt; de rest is ongemak uit dezelfde wortel.

## Wie mag een machtiging starten

De klant mag zichzelf op automatische incasso zetten, de bakker mag het voor elke klant. Dat is een
bewuste wijziging van 31 aug 2026 ten opzichte van de eerste opzet ("alleen bakker-gestart in v1").

De beveiliging zit niet in een rol maar in de flow zelf: er ontstaat pas een machtiging als de
eerste bestelling echt via iDEAL betaald is, en tot dat moment staat de herhaling inactief en wordt
er niets gebakken. Een klant kan zich dus niet "op rekening" praten zonder eerst geld over te maken.

Twee dingen die daarbij horen:

- **`allows_on_account` is geen voorwaarde vooraf, maar een gevolg.** Dat vinkje betekent "mag
  achteraf betalen" en gaat pas aan in `ensure_customer_account_for_mandate`, nadat de eerste
  betaling binnen is. Het vooraf eisen zou de volgorde omdraaien en betekenen dat niemand zichzelf
  ooit kan machtigen. Daarom laat `OrderScheduleSerializer.validate` die eis vallen zodra de klant
  `direct_debit` kiest, en blijft alleen de identiteitscheck staan: je mag het uitsluitend voor je
  eigen klant-record.
- **Geen machtiging op een bestelling van nul** (sinds 13/14 nov 2026). Kost de bronbestelling de
  klant echt niets (100% korting, afhalen, live bedrag nul: `nulpad_voor_bestelling`), dan weigert
  `request_mandate` met `REASON_NIETS_TE_BETALEN`; de eerste iDEAL-betaling van nul kan niet. Zijn
  vaste bestelling loopt op rekening. Kost hij wel iets (bezorgkosten, optie met meerprijs), dan
  staat incasso gewoon open, ook bij 100% korting. Gaat een afspraak naar incasso, dan verliest
  hij het kenmerk `zonder_betaalweg_bedoeld` (`create.kenmerk_na_betaalwijze`). Zie "Bestelling
  van nul euro" in `docs/features/vaste-bestelling-zelf-regelen.md`.
- **Een lopende herhaling omzetten naar incasso blijft bij de bakkerij** (`REASON_STAFF_ONLY` in
  `serializers_mandate.py`). Daar hangt al brood aan; de klant heeft voor het starten zijn eigen
  pad. Test: `test_klant_rol_mag_niet_wisselen_naar_incasso`.

De capaciteitslimiet blijft in beide gevallen gelden: zowel de eerste bestelling
(`mandate_confirm.py`) als de wekelijkse generatie (`generate.py`) draait met
`skip_capacity_check=False`, dus een zelf-gestarte herhaling kan niet langs de dagcap heen.

## Waar de klant landt na het aanmaken

Dit is het stuk dat bij de eerste bouw misging en dat een koude blik eruit haalde: de knop stond
open, de API antwoordde netjes met 201, en daarna liep de klant vast. Drie dingen die bij elkaar
horen en die je samen moet houden als je hier iets verandert:

1. **`shop_recurring_orders` weigerde op `allows_on_account`.** Dat vinkje gaat pas aan nadat de
   eerste iDEAL-betaling binnen is, terwijl de webshop de klant direct na het aanmaken naar deze
   pagina stuurt (`recurring.js`, `redirectUrl`). Wie zichzelf net had aangemeld kreeg dus een 404
   als enige antwoord. Nu telt een lopende of geldige machtiging ook als toegang
   (`_heeft_machtiging`).
2. **De lijst filterde op `is_active=True`.** Een verse incasso-herhaling staat bewust op
   inactief (er wordt nog niets gebakken), dus ook mét toegang zag de klant een lege pagina. De
   lijst toont ook herhalingen die op bevestiging wachten, met een uitleg-blok en zonder de
   knoppen Wijzig, Sla over en Pauzeer: die slaan nergens op zolang hij stilstaat. Stoppen blijft
   wel staan, want een aanvraag intrekken moet altijd kunnen.

   De eerste reparatie las die wacht-stand uit het mandaat: een join op een `pending`
   `DirectDebitMandate` in het filter, plus een tweede query die per herhaling zette of hij wacht.
   Dat werkte maar half, want een tweede herhaling van dezelfde klant krijgt geen eigen
   mandaat-rij (`start_mandate_for_schedule` hergebruikt de bestaande) en was voor de klant dus
   onzichtbaar. De pagina leest nu `awaiting_confirmation` van de rij zelf: het filter is
   `Q(is_active=True) | Q(awaiting_confirmation=True)`, de join en de tweede query zijn weg
   (gemeten: 16 queries naar 15 voor dezelfde pagina met een wachtende kaart). Het label komt van
   `schedule_state()`: chip `Wacht op jou` in de kaartkop (bestaande `.recurring-card-badge`), en
   de knop `Stoppen` heet dan `Aanvraag intrekken`, want dat is wat er gebeurt.
3. **De knop staat overal onder dezelfde voorwaarde.** "Herhaal automatisch" stond op de
   bestellingen-lijst achter `allows_on_account` en op de wijzigpagina achter de incasso-poort.
   Dezelfde klant zag hem dus op de ene pagina wel en op de andere niet, en juist die klant wilde
   zich aanmelden. De voorwaarde staat nu één keer, in
   `recurring_orders/services/self_start.py` -> `can_start_recurring(tenant, customer, account)`,
   en `recurring.js` wordt onder exact diezelfde voorwaarde geladen: een knop zonder gedrag is
   erger dan geen knop.
4. **De betaalkeuze mag geen schijnkeuze zijn.** Heeft de klant geen rekening-account, dan is
   incasso zijn enige weg; "per keer, zoals deze bestelling" zou dan alsnog stuklopen op de
   rekening-eis met een tekst die een consument niets zegt. De modal toont in dat geval geen
   dropdown maar een vaste regel.

**Eén machtiging dekt alle vaste bestellingen van een klant.** Zet iemand er twee klaar voordat hij
bevestigt, dan hangt het mandaat maar aan de eerste; `_activeer_meewachtende_herhalingen` zet bij de
bevestiging ook de rest aan. Dat filtert op `awaiting_confirmation=True`, niet op "inactief met
betaalwijze incasso": die heuristiek beschreef een gestopte herhaling precies zo goed als een
wachtende, en zette dus ook herhalingen aan die de klant zelf had beeindigd. Botst er een op de
partial unique, dan gaat de rest gewoon door: deze lus draait in de Mollie-webhook, en een
IntegrityError die doorslaat betekent geen bevestigmail. De botsende herhaling levert wel een
melding voor de bakker (`recurring_schedule_activation_conflict`), want die komt er niet vanzelf
uit: de klant heeft betaald, zijn machtiging is geldig, en de opruimtaak kijkt juist naar
openstaande machtigingen. Een logregel alleen zou betekenen dat niemand het ooit ziet.
Bestaat er al een geldige machtiging, dan hoeft er niets bevestigd te
worden en gaat een nieuwe herhaling meteen lopen (`start_mandate_for_schedule`). Zonder die twee
takken bleef een tweede herhaling stil liggen: 201, maar nooit brood en nergens zichtbaar.

## De leesplekken van de toestand (nagelopen 31 aug 2026)

Elke plek die iets zegt over "loopt deze herhaling", met het oordeel na de invoering van
`awaiting_confirmation`. Wie hier iets toevoegt, zet het in deze lijst.

| Plek | Wat hij vraagt | Oordeel |
|---|---|---|
| `management/commands/generate_recurring_orders.py` (`is_active=True`) | wat moet ik nu bakken | Ongewijzigd correct: een wachtende aanvraag genereert niets |
| `management/commands/unstick_recurring_schedules.py` | welke lopen vast | Ongewijzigd correct |
| `management/commands/verify_template_consistency.py` | welke controleer ik | Ongewijzigd correct |
| `services/template_edit.py` (4 plekken) | mag je hem bewerken | Ongewijzigd correct: een wachtende bewerk je niet, en de kaart verbergt Wijzig ook |
| `serializers.py` (`is_active` read-only) | API-veld | Ongewijzigd; de toestand wordt alleen door services gezet |
| `recurring_orders/views.py` (`active_count`) | hoeveel lopen er | Aangepast: wachtende worden apart geteld, niet als actief |
| `templates/recurring_orders/overview.html` | wat toont het overzicht | Aangepast: badge uit `schedule_state()` plus de vervaldatum |
| `shop/views/recurring.py` | wat ziet de klant | Aangepast: filter op het veld, geen join met het mandaat meer |
| `templates/customers/_partials/_recurring.html` | wat ziet de bakker bij de klant | **Loog**: hardcodeerde "Actief". Rechtgezet |
| `customers/services/customer_detail.py` | welke herhalingen bij de klant | **Loog door weglating**: active-only, dus een wachtende aanvraag was daar onzichtbaar. Rechtgezet |
| `orders/views/quickview.py` | het label bij een bestelling | **Loog**: zei "gestopt" bij een wachtende. Rechtgezet |
| `orders/views/order_list_api.py` | idem in de lijst-API | **Loog**: zelfde tekst, zelfde fout. Rechtgezet |

Die laatste twee rekenden het label allebei zelf uit, met dezelfde woorden en dus ook dezelfde
fout. Ze lezen nu één bron: `schedule_run_label()` in `recurring_orders/services/schedule_state.py`.
| `management/commands/smoke_recurring_orders.py` | rookproef op stoppen | Ongewijzigd correct |
| `models/schedule.py` (index + partial unique) | databaseniveau | Ongewijzigd; de partial unique blijft op `is_active` |

## Wat je hier niet moet doen

- **Niet** `direct_debit` toevoegen aan `Order.PAYMENT_METHOD_CHOICES`, `core/constants.py` of de
  kassa. Een herhaling met incasso levert gewoon een `on_account`-order op (COMMIT_2); het geld
  loopt via de factuur, niet via de order. Zodra de order een eigen code krijgt, moeten alle 35
  `on_account`-leesplekken, de omzetsets en de boekhoud-mapping mee, en dat is niet de bedoeling.
- **Niet** de vertaling in `generate.py` omkeren of uitbreiden naar andere keuzes. Alleen
  `direct_debit` wordt vertaald; het `mollie`-gat (cron-orders blijven `pending`) is bestaand
  gedrag en valt buiten deze feature.
- **Niet** SEPA-incasso in de first-lijst zoeken. Die lijst gaat over hoe je een machtiging
  ophaalt (iDEAL), niet over hoe je afschrijft. Alleen daar kijken vindt SEPA-incasso nooit, en dan
  blijft de poort dicht terwijl het profiel in orde is.
- **Niet** de profielcheck open-falen bij een Mollie-storing. Doorlaten zonder te weten of het
  profiel incasso kan, levert een machtiging op die later nergens mee afgeschreven kan worden.
- **Niet** `signing.loads` zonder `max_age` of `signing.dumps` zonder salt en scope gebruiken;
  de guardrail in `tests/auth_entrypoint_checks.py` vangt dat, en met reden: de bevestigpagina
  heeft geen login, dus het token is het enige bewijs.
- **Niet** de weigeringsteksten dupliceren. Ze staan één keer, als constanten in
  `recurring_orders/services/mandate.py`; de serializer en straks de modal lezen dezelfde
  waarden. Twee bronnen betekent twee verhalen voor dezelfde bakker.
- **Niet** de herhaling actief aanmaken en later uitzetten. De cron kan er tussen zitten; de
  wacht-stand is precies wat voorkomt dat er brood gebakken wordt voor een machtiging die er
  nog niet is.
- **Niet** het bedrag op twee plekken uitrekenen. De mail en de bevestigpagina lezen allebei
  `build_mandate_overview`; wat de klant leest moet zijn wat hij bevestigt, en dat moet gelijk
  zijn aan wat de order-creatie er straks van maakt.
- **Niet** de bevestiglink in de queue-args zetten. Het token wordt in de renderer gemaakt, op
  verzendmoment: zo hoort de link altijd bij de laatst verstuurde uitnodiging en staat er geen
  bruikbare sleutel in Redis.
- **Niet** een first-betaling starten zonder Mollie-klant. Dan int Mollie wel het geld maar legt
  hij geen machtiging vast, en dat valt pas op als de eerste afschrijving faalt.
- **Niet** de eerste afhaaldag op twee plekken berekenen. `first_confirmable_run_date` levert de
  datum voor zowel de kaart als de bestelling; lopen die uit elkaar, dan bevestigt de klant een
  dag die hij niet krijgt.
- **Niet** de machtiging geldig verklaren bij het bevestigen. Bevestigen start alleen de
  betaling; pas de webhook (COMMIT_7) maakt het mandaat `valid`. Anders staat er een machtiging
  in de backoffice waar Mollie niets van weet.
- **Niet** een `HttpResponseRedirect` naar Mollie sturen na de POST. De CSP van de webshop heeft
  `form-action 'self'` en weigert de hele redirect-keten stil; de klant ziet dan een pagina die
  niets doet. De tussenpagina `payment_redirect.html` is de oplossing (gevonden op productie).
- **Niet** het uitnodigings-token hergebruiken voor de terugkeerpagina. Dat is na een geslaagde
  betaling juist ongeldig (de machtiging staat dan niet meer op `pending`), en dat is precies het
  moment waarop de terugkeerpagina moet werken.
- **Niet** verschillende teksten geven voor een onbekend, verlopen of vreemd token. Dat zou
  verklappen welke tokens bestaan.
- **Niet** het verzendmoment als ISO-string in het token zetten. Dezelfde tijd komt uit de
  database met een andere tijdzone-notatie terug dan uit het geheugen, en dan laadt een net
  gemaakt token niet meer. Het token draagt hele seconden sinds epoch.
- **Niet** de eerste machtiging-bestelling door de gewone "betaling mislukt"-flow laten lopen.
  De retry-pagina maakt een losse betaling (`oneoff`) en daar komt nooit een machtiging uit.
- **Niet** de wachtwoord-link in de renderer opnieuw maken. Het token hoort bij die ene
  gebruiker en dat account heeft geen bruikbaar wachtwoord; de link wordt bij het activeren
  gemaakt en meegegeven.
- **Niet** het cutoff-criterium van het pauzeren overnemen bij een sluiting. Bij pauzeren geldt
  "alleen wat nog te wijzigen is"; bij een sluiting is de bakkerij dicht en valt er niets te
  bakken, dus gaat alles wat niet terminaal is eruit.
- **Niet** de opruimlus zonder vangnet per bestelling laten. Een order in een gelockte
  productiebatch weigert de statusovergang; zonder `try` bleven de al geannuleerde klanten zonder
  mail zitten (de meldingen draaien pas na de lus) en struikelde elke volgende ronde opnieuw op
  dezelfde bestelling.
- **Niet** het opslaan van een mededeling laten falen op de opruimstap. `after_closure_saved` is
  fail-open; de cron doet het anders alsnog.
- **Niet** de Mollie-client of het `Payment`-record buiten de `try` aanmaken. `PaymentService`
  gooit `ImproperlyConfigured` bij een tenant zonder eigen key, en dat zou de hele
  `generate_invoices`-lus meenemen: alle tenants daarna krijgen die ochtend geen facturen.
- **Niet** afschrijven zonder `sent_at`. De factuurmail is de vooraankondiging; zonder mail weet
  de klant van niets en is een incasso niet uit te leggen.
- **Niet** een tweede mail sturen die de afschrijving aankondigt. De factuurmail ís de
  aankondiging; twee mails over hetzelfde bedrag maken een klant onzeker.
- **Niet** een terugboeking als "betaald" laten staan. De klant heeft zijn geld terug; de factuur
  hoort open te staan en de machtiging te stoppen.
- **Niet** "openstaande betaling op de factuur" gelijkstellen aan "incasso onderweg". BTCPay zet
  ook een `Payment` met factuur-doel op `pending`; gebruik `has_pending_direct_debit` /
  `pending_direct_debit_qs`, die op de machtiging-FK filteren. De afschrijving zelf kijkt bewust wél
  breder: loopt er wat dan ook open, dan niet afschrijven, want dat is dubbel geld.
- **Niet** het mandaat van de klant opzoeken bij een mislukte afschrijving. `_mandate_for_payment`
  leest eerst de vastgelegde FK, dan het mandaat-id uit het opgehaalde Mollie-object (voor
  betalingen van vóór die FK), en pas als laatste redmiddel het lopende mandaat. Een late webhook
  van een oude afschrijving trok anders een intussen vers aangevraagde machtiging in, en moest de
  klant opnieuw machtigen zonder dat er iets nieuws mis was.
- **Niet** een query in `reminder_decision` zetten. Die functie is bewust querie-vrij (hij voedt
  ook de lijst-API); de caller geeft `direct_debit_pending` mee.
- **Niet** blind een tweede `DirectDebitMandate` aanmaken. Eén machtiging per klant dekt al zijn
  vaste bestellingen; `open_mandate_for(customer)` is de zachte kant van de partial unique. Zonder
  die lookup werd een tweede herhaling (of een tweede klik op Opslaan) een 500 in plaats van een
  antwoord.
- **Niet** de machtiging intrekken als de bakker weg wisselt van incasso. De klant heeft die
  toestemming gegeven; hij blijft staan en wordt alleen niet gebruikt.
- **Niet** een mandaat opzoeken op alleen de klant. `DirectDebitMandate` draagt zijn eigen
  tenant; de guardrail (`tests/test_tenant_scoping.py`) eist die scoping expliciet, en terecht:
  de volgende wijziging aan zo'n query kan wel over de tenant-grens gaan.
- **Niet** het mandaat-id uit de webhook-body halen. Mollie stuurt in de webhook alleen een
  payment-id; het mandaat-id komt uit het opgehaalde payment-object bij Mollie. Anders is het
  vervalsbaar.
- **Niet** de partial unique-constraint verruimen naar alle statussen. Een klant moet na een
  `revoked` of `failed` mandaat opnieuw kunnen machtigen; de constraint bewaakt alleen dat er
  nooit twee lopende machtigingen tegelijk zijn.
- **Niet** `mollie_customer_id` als geheim behandelen (`EncryptedCharField`): het is een
  referentie, geen sleutel. De sleutel blijft de tenant-`mollie_api_key`.
- Let op: `DirectDebitMandate.first_payment` is een OneToOne naar `Payment` met related_name
  `mandate_request`. De webhook gebruikt precies dat omgekeerde pad om te zien of een betaalde
  betaling een machtiging is. Hernoem het niet zonder COMMIT_7 mee te nemen.
- Let op: `Payment` heeft zelf geen tenant-FK; de tenant komt via order of factuur
  (`payments/payment_target.py`). Het mandaat draagt de tenant daarom wel zelf.
# Betaalwijze van bestaande herhaling

Iedere wijziging van de template-betaalwijze vereist een actieve medewerker
vanaf employee van dezelfde tenant. Dit geldt ook voor op rekening, pin en
onbetaald. Serializer en service handhaven dezelfde rolgrens; een ontbrekende
actor wordt geweigerd. De eigen klant kan zijn eerste incassoaanvraag via het
bestaande betaalpad blijven doen. Een wijziging trekt een mandaat niet in.

## Gelijktijdig wijzigen van klaarstaande bestellingen

Bij "deze en volgende" worden alle betrokken orderrijen in vaste volgorde
vergrendeld vóór de eerste capaciteitsbewerking. Zo kan het wijzigen van de
reeks tegelijk met het verplaatsen van een losse bestelling afronden zonder
een omgekeerde order-/deegpotlock. De datum en bewerkbaarheid worden na het
vergrendelen opnieuw beoordeeld. PostgreSQL-regressie:
`orders/tests_services_order_edit_concurrency_pg.py`.
