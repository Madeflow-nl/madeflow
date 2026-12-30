# Vaste bestelling als gast: kiezen in de checkout, activeren via mail

> Status: in aanbouw (PLAN_VASTE_BESTELLING_ALS_GAST, COMMIT_01 t/m COMMIT_19). Deze doc is het
> anker voor alle commits van dat plan en groeit per commit mee.

Plan-bron: `docs/plans/PLAN_VASTE_BESTELLING_ALS_GAST.md` (variant B, besluiten B1 t/m B5).
Beeld: `docs/mockups/vaste_bestelling_als_gast_flow.html` (checkout, bevestigingspagina, mails,
activatiepagina, vervallen link).
Raakt: `docs/features/vaste-bestelling-zelf-regelen.md` (de vijf ingangen en de poort
`can_start_recurring`), `docs/features/herhaling-incasso.md` (de machtiging) en
`docs/features/account-aanmaken.md` (account alleen na bewijs dat de mailbox van de klant is).

## Wat het doet

Een klant zonder account kiest in de checkout "Vaste bestelling", vinkt actief aan dat hij
toestemming geeft voor maandelijkse automatische incasso en betaalt de eerste bestelling met iDEAL.
Die betaling is meteen de eerste incassobetaling (Mollie first payment) en legt dus de machtiging
vast. Daarna krijgt hij één mail. De klik in die mail bewijst dat de mailbox van hem is, levert zijn
account op en zet de vaste bestelling aan. Klikt hij niet, dan volgt na 48 uur een herinnering; na
72 uur zonder klik vervalt de wens en trekken we de machtiging bij Mollie in. Er wordt dan nooit
afgeschreven. De losse eerste bestelling gaat in elk geval door.

## Waarom zo

Tot nu toe zag een gast de keuze niet (`_validate_recurring_checkout` geeft 403 zonder account,
`orders/services/webshop_checkout.py`). Een account mag pas ontstaan na mailbox-bewijs: dat is de
reparatie van red-team-bevinding R1 (`docs/audit/REDTEAM_2026-08-19.md`). De betaling in de checkout
bewijst niets over de mailbox, want iedereen kan elk e-mailadres invullen. Daarom bestaat de
machtiging na betalen al wel, maar telt ze nergens mee tot de klik.

## Vier klanttypen

| Klanttype | Wat de checkout doet | Mail na betalen | Wanneer staat de vaste bestelling aan |
|---|---|---|---|
| Gast (geen account, of niet ingelogd) | First payment; machtiging `awaiting_activation`; intentie met `requires_activation` | Orderbevestiging "Bevestig je vaste bestelling" met één activatieknop | Na de klik in de mail |
| Account, niet ingelogd | Identiek aan de gast; de checkout verraadt niet dat het adres een account heeft | Idem; na de klik eerst inloggen | Na klik en inloggen |
| Ingelogd, zonder geldige machtiging | First payment; machtiging `pending`; intentie zonder `requires_activation` | Gewone orderbevestiging | Na betaald (webhook), zonder extra mail-stap |
| Ingelogd, met geldige machtiging | Gewone betaling; bestaande machtiging wordt hergebruikt | Gewone orderbevestiging | Na betaald (webhook) |

**Wie ziet de keuze (COMMIT_06).** Een niet-ingelogde bezoeker krijgt in `/bestellen/` de keuze
"Vaste bestelling" zodra de bakkerijpoort open is: `direct_debit_tenant_refusal_reason(tenant)` in
`recurring_orders/services/mandate.py` (poort aan, Mollie-key, gecacht Mollie-profiel), afgesplitst
uit `direct_debit_refusal_reason`, die hem nu zelf aanroept. De checkout-view
(`_gast_herhaling` in `shop/views/checkout.py`) vraagt voor een gast nooit de klant-poort
(`account_possible_for`) en geeft geen reden mee; de context krijgt `customerId: null` en
`requiresActivation: true`. In `checkout-recurring.js` telt `available` dan de activatievlag plus
incasso; de betaalwijze staat vast op incasso. Alleen bij afhalen (template-voorwaarde, en niet bij
`delivery_only`). Kost geen extra query: 8 voor een gast, poort open of dicht
(`shop/tests_checkout_recurring.py`). Een gedeactiveerd account blijft buiten beeld.

**Wat de checkout van een gast accepteert (COMMIT_07).** Regels en teksten staan één keer in
`orders/services/webshop_checkout_guest.py`: `guest_recurring_refusal` (incasso, een echte `True` als
toestemming, betaalwijze Mollie op de order, open bakkerijpoort) en `recurring_total_refusal` (bedrag
boven nul). Buitendeur: `OrderCreateSerializer._validate_guest_recurring` geeft
`{"recurring_intent": [tekst]}`. Vangnet: `_validate_recurring_checkout` in
`orders/services/webshop_checkout.py` geeft voor `account=None` dezelfde tekst, en de nulcheck
draait binnen de ordertransactie zodat de order terugrolt. De klant komt uit de gewone
`get_or_create_customer_by_email` (tenant-gescopet); de intentie krijgt `requires_activation=True`
en `actor_user=None`. Een ingelogde klant houdt `requires_activation=False`. Geen enkele tekst gaat
over het e-mailadres; de respons is gelijk voor een bekend en een onbekend adres. Tests:
`orders/tests_services_webshop_checkout_guest.py`, met een mutatietest op de hergebruik-regel.

"Log in" staat bij de keuze voor elke niet-ingelogde bezoeker, zodat de link zelf niets verraadt
(COMMIT_16): "Heb je al een account? Log in, dan staat alles meteen goed." `CheckoutRecurring.loginUrl`
bouwt `/account/login/?next=/bestellen/?date=&location=&ritme=` (relatief, dus `shop_login` laat hem
toe via `url_has_allowed_host_and_scheme`; een extern `next` valt terug op de standaardpagina). Terug
in de checkout zet `applyRhythmFromUrl` (vanuit `_applyUrlPreselection`) "Vaste bestelling" weer aan
met dat ritme; een onbekend ritme wordt genegeerd. Tests: `tests-browser/unit/checkout-recurring.spec.js`,
`accounts/tests_shop_login.py`, `shop/tests_checkout_recurring.py`.
Een account is geen machtiging: pas een lopende machtiging (geldig, of wachtend op de bevestiging
van een bakkersaanvraag) slaat de first payment over. Bij zo'n wachtende aanvraag zegt blok 3 dat de
vaste bestelling start zodra de klant de machtiging via de mail bevestigt (`hasPendingMandate`).

Voor alle vier geldt: een vaste bestelling via de checkout kan alleen bij afhalen, alleen met
betaalwijze Mollie en alleen bij een totaal groter dan € 0. Wie incasso kiest, vinkt de toestemming
aan; zonder vinkje geen afrekenen (serializer 400, service fail-closed).

**Betaaltekst per klanttype (COMMIT_18, tekstvoorstel; akkoord van de productowner volgt).** Blok 3
(`templates/webshop/checkout/_pay_section.html`) toont bij incasso drie varianten, gestuurd door
`requiresActivation` en `hasValidMandate` (die laatste alleen bij open incasso, via
`valid_mandate_for`; een bewuste extra query voor ingelogde klanten):
- gast: "Deze eerste bestelling betaal je nu met iDEAL. Daarna krijg je een mail: pas als je daarin
  bevestigt, start je vaste bestelling. Doe je dat niet binnen 3 dagen, dan start hij niet en wordt
  er niets afgeschreven."
- ingelogd zonder machtiging: "Deze eerste bestelling betaal je nu met iDEAL. Daarmee geef je ons
  toestemming om voortaan maandelijks via automatische incasso van je rekening af te schrijven.
  Aanpassen, pauzeren of stopzetten kan altijd via je account."
- ingelogd met machtiging: "Deze bestelling betaal je nu. Daarna loopt je vaste bestelling via je
  bestaande machtiging: 1x per maand krijg je een overzicht en twee dagen later wordt dat bedrag
  automatisch afgeschreven. Aanpassen, pauzeren of stopzetten kan altijd via je account."
Daarmee klopt de tekst weer met de werkelijke flow (tripwire "Incassotekst in de checkout belooft te
veel", 13 sep 2026).

## Toestemming voor incasso

Tekst en versies staan één keer in `recurring_orders/services/consent.py`
(`DIRECT_DEBIT_CONSENT_TEXT`, `DIRECT_DEBIT_CONSENT_VERSIONS`): "Ik geef [bakkerij] toestemming om
maandelijks automatisch af te schrijven voor mijn vaste bestelling." Sinds 61T031 (besluit productowner
2026-11-18) in de paginataal, met een eigen versie per taal (NL 2026-09-13, EN/DE/FR 2026-11-18); het
bewijs bewaart de zin in de taal van de bestelling met `tekst_taal` en de versie van die taal. Buitendeur:
`RecurringCheckoutIntentInputSerializer` weigert `payment_method=direct_debit` zonder
`direct_debit_consent` met "Vink dit aan om je vaste bestelling te starten." Vangnet:
`_validate_recurring_checkout` weigert alles behalve een echte `True`, ook bij een replay. Een client
kan zelf `true` sturen; het bewijs is daarom `build_consent_snapshot` (versie, tekst, tijdstip,
bedrag, regels, ritme) op `RecurringCheckoutIntent.consent_snapshot` plus `consent_ip` (via
`get_client_ip`, dus het echte IP achter Cloudflare). Een replay laat het eerste bewijs staan.
COMMIT_08 zet het bewijs over naar de machtiging. Kiezen voor "op rekening" vraagt geen vinkje.

In de checkout (`templates/webshop/checkout/_recurring_option.html`, COMMIT_05) staat onder
"Automatische incasso" een echte checkbox met de zin uit `consent_text_for` (context
`direct_debit_consent_text`), minimaal 44 px hoog. Hij staat nooit vooraf aan, ook niet na opnieuw
"Vaste bestelling" kiezen (`checkout-recurring.js`: `consent`, `checkConsent`). Zonder vinkje stopt
`reportValidationErrors` de desktopknop en de mobiele betaalkeuze, met de melding onder het vinkje;
een 400 van de server op `recurring_intent.direct_debit_consent` landt op dezelfde plek. De payload
draagt `direct_debit_consent` alleen bij incasso. Unit-specs: `tests-browser/unit/checkout-recurring.spec.js`.

## Toestanden van de intentie (`RecurringCheckoutIntent`)

| Status | Betekenis | Bestaat vandaag |
|---|---|---|
| `pending` | Order geplaatst, betaling nog niet binnen | Ja |
| `awaiting_activation` | Betaald, herhaling klaargezet maar inactief, wacht op de klik (alleen bij `requires_activation`) | Nieuw (COMMIT_03) |
| `activated` | Herhaling actief | Ja |
| `rejected` | Eerste betaling mislukt, geannuleerd of verlopen | Ja |
| `expired` | Geen klik binnen 72 uur, of activeren kon niet (adres is account bij een andere bakkerij) | Nieuw (COMMIT_03) |

Nieuwe velden (COMMIT_03): `requires_activation`, `activation_stamp`, `activation_mail_sent_at`,
`activation_reminder_sent_at`, `activation_expires_at`.

De overgangen staan in `recurring_orders/services/checkout_intent.py` (`_ALLOWED_FROM`):
`mark_awaiting_activation(intent, schedule, expires_at=...)` koppelt de klaargezette, inactieve
herhaling al via `activated_schedule` en zet een verse stempel; `activate_checkout_intent` accepteert
bij `requires_activation` alleen `awaiting_activation` met precies die herhaling; `expire_intent`
kan alleen vanuit `awaiting_activation` en laat de herhaling als spoor staan. De
databaseconstraint `checkout_intent_state_consistent` dwingt hetzelfde af: wachten vraagt
`requires_activation`, een herhaling en een termijn; vervallen nooit een `activated_at`.
Tests: `recurring_orders/tests_services_checkout_intent_activation.py`.

## Toestanden van de machtiging (`DirectDebitMandate`)

| Status | Betekenis | Telt als open (partial unique) | Kan afschrijven |
|---|---|---|---|
| `awaiting_activation` | First payment van een gast gestart of betaald, nog geen klik | Nee | Nee |
| `pending` | First payment van een ingelogde klant gestart | Ja | Nee |
| `valid` | Machtiging geldig bij Mollie en lokaal geactiveerd | Ja | Ja |
| `failed` | First payment mislukt of Mollie-call faalde | Nee | Nee |
| `revoked` | Ingetrokken (vervallen, dubbel, of door bakker/klant gestopt) | Nee | Nee |

`awaiting_activation` is nieuw (COMMIT_02). Omdat hij niet in `MANDATE_OPEN_STATUSES` staat, kan een
gast met andermans e-mailadres de machtiging van de echte klant nooit blokkeren.

## Overgangen en wie ze maakt

| # | Van | Naar | Eigenaar | Voorwaarde |
|---|---|---|---|---|
| 1 | (geen) | intentie `pending` + machtiging `awaiting_activation` (gast) of `pending` (ingelogd) + Payment met `first_payment` | Checkout (COMMIT_07, COMMIT_08) | Incasso, toestemming, Mollie, totaal > € 0; machtiging en Payment vóór de Mollie-call in één transactie |
| 2 | machtiging (gestart) | `failed` | Checkout (COMMIT_08) | Mollie-call faalt; order volgt het bestaande foutpad |
| 3 | machtiging `awaiting_activation` | `awaiting_activation`, met `mollie_mandate_id` | Webhook (COMMIT_09) | First payment betaald; geen account, geen actieve herhaling, geen machtigingsmail |
| 4 | intentie `pending` | `awaiting_activation`, herhaling inactief met `awaiting_confirmation`, `activation_expires_at` = betaald + 72 uur | Webhook via intentie-uitkomst (COMMIT_10) | `requires_activation`; `create_schedule`, nooit `request_mandate` |
| 5 | machtiging `pending` | `valid`; intentie `activated`, herhaling actief | Webhook (COMMIT_09, bestaand `activate_mandate`) | Ingelogde klant, first payment betaald |
| 6 | machtiging (gestart) + intentie `pending` | `failed` + `rejected` | Webhook (COMMIT_09) | Betaling mislukt, geannuleerd of verlopen; gewone "betaling mislukt"-mail en retry blijven werken |
| 7 | intentie `awaiting_activation` + machtiging `awaiting_activation` | `activated` + `valid`; herhaling actief met doorgeschoven startdatum | Klik op activatielink (COMMIT_12, COMMIT_13) | Nieuw account via Form, of ingelogd als gebruiker van de klant van de intentie |
| 8 | idem | `activated`; nieuwe machtiging `revoked` bij Mollie, herhaling op de bestaande geldige machtiging | Klik (COMMIT_12) | Klantrecord had al een eigen geldige machtiging |
| 9 | idem | `expired` + `revoked` (Mollie-intrek) | Klik (COMMIT_13) | Adres is al een account bij een andere bakkerij |
| 10 | idem, 48 uur zonder klik | ongewijzigd; `activation_reminder_sent_at` gezet, zelfde stempel (eerste link blijft werken) | Cron `process_recurring_activations` (COMMIT_15) | Nog geen herinnering verstuurd |
| 11 | idem, 72 uur zonder klik | `expired` + `revoked`, herhaling gestopt, mail "Je vaste bestelling is niet gestart" | Cron (COMMIT_15) via intrekservice (COMMIT_11) | Mollie-intrek gelukt, of 404 (al ingetrokken) |
| 12 | idem, intrekken faalt | ongewijzigd `awaiting_activation` | Cron (COMMIT_11, COMMIT_15) | Volgende run opnieuw; na 3 mislukte pogingen een fout naar Sentry |

**Eerste incassobetaling in de checkout (COMMIT_08).** `recurring_orders/services/checkout_first_payment.py`:
`checkout_needs_first_payment(intent)` is waar voor een `pending` incasso-intentie van een gast, of
van een ingelogde klant zonder lopende machtiging (`open_mandate_for`). Een klant met een eigen
geldige of wachtende machtiging betaalt gewoon. `start_checkout_first_payment` doet, vanuit
`_start_mollie_payment`: `ensure_mollie_customer`, dan in één transactie machtiging plus `Payment`
met `first_payment` gekoppeld (toestemmingsbewijs mee als `confirmation_snapshot`/`confirmed_ip`),
en pas daarna `create_payment(..., sequence_type="first", method="ideal", payment=...)`.
`create_payment` accepteert daarvoor een vooraf aangemaakt record en weigert een record dat niet
past vóór de Mollie-call. Mollie-fout: machtiging `failed`, de checkout geeft het bestaande
`payment_error`. Gelijktijdig ontstane lopende machtiging (partial unique): niets aanmaken, gewone
betaling. Replay hergebruikt de openstaande betaallink en maakt niets nieuws. Let op: een gast op
een bestaand klantrecord gebruikt diens Mollie-klant-id; afschrijvingen noemen altijd expliciet het
`mandateId`, en COMMIT_11 trekt de gast-machtiging in als de klik uitblijft. Tests:
`recurring_orders/tests_services_checkout_first_payment.py`, mutatietest: koppeling na de call zet
twee tests op rood.

**Webhook (COMMIT_09).** `handle_first_payment_paid` (`payments/services_direct_debit.py`) splitst
eerst af: een machtiging op `awaiting_activation` gaat naar `record_awaiting_mandate_id`
(`payments/services_direct_debit_checkout.py`), die het mandaat-id uit het opgehaalde Mollie-object
vers en gelockt vastlegt en verder niets doet: geen account, geen herhaling, geen mail. Geen id van
Mollie: `failed` plus melding. Een ingelogde klant (`pending`) loopt het bestaande `activate_mandate`-pad,
maar zonder de mail "vaste bestelling bevestigd": die machtiging hangt aan geen herhaling, dus de mail
zou leeg zijn. Mislukt, verlopen of geannuleerd: `fail_checkout_first_payment` zet een checkout-machtiging
op `failed`. `is_mandate_first_order` telt alleen nog de bestaande bevestigroute, dus bij een
checkout-order werken de gewone mislukt-mail en de retry-pagina. Het onderscheid is
`is_checkout_first_payment`: de order heeft een `RecurringCheckoutIntent`. Tests:
`payments/tests_services_direct_debit_checkout_webhook.py`; mutatietest: de gast-tak het
activatiepad laten nemen maakt de R1-test rood.

**Na betaald (COMMIT_10).** `_handle_checkout_intent_outcome` (`recurring_orders/services/checkout_activation.py`)
doet alleen nog iets met een `pending` intentie. Bij `requires_activation` gaat hij naar
`_prepare_guest_activation`: `create_schedule(..., via_mandate=True)` (geen aanmaakmail), herhaling
inactief en bewust zonder `awaiting_confirmation`, template op incasso, en `mark_awaiting_activation` met termijn
`ACTIVATION_WINDOW` (72 uur) vanaf het eerste `paid_at` van de bronorder (anders het moment van
verwerken). Nooit `request_mandate` of `start_mandate_for_schedule`. Een verstreken startdatum schuift
door via `_effective_start_date`. Een ingelogde klant zonder machtiging loopt het bestaande pad: de
webhook maakte de machtiging al geldig, `request_mandate` hergebruikt die en de herhaling staat
meteen aan. Tests: `recurring_orders/tests_services_checkout_guest_activation.py`; mutatietest: zonder
de gast-tak worden vijf tests rood.

**Waarom niet `awaiting_confirmation` (fix na COMMIT_10).** Dat veld lezen klantbrede paden van de
bestaande machtigingsflow: `_activeer_meewachtende_herhalingen` zet bij een geldige machtiging álle
wachtende herhalingen van de klant aan, en `withdraw_mandate_request` en `expire_mandate_requests`
tellen ze als wachtende aanvraag. Op het klantrecord van een vaste klant zou een gast-herhaling dan
aangaan op diens machtiging, vóór de klik. Het wachten zit daarom alleen op de intentie. Gevolg: in
de backoffice staat de klaargezette gast-herhaling tot de klik tussen de gestopte herhalingen, en in
"Mijn herhalingen" van de klant staat hij niet. Regressietest: `GuestScheduleIsolationTests`.

**Intrekken bij Mollie (COMMIT_11).** `payments/services_direct_debit_revoke.py`:
`revoke_activation_mandate(mandate, reason=...)` weigert alles behalve een checkout-machtiging op
`awaiting_activation` (`refused`). Met Mollie-id: eerst
`client.customers.get(cid).mandates.delete(mdt_id)` (404 telt als al weg), pas daarna lokaal
`revoked` met activity-log. Mollie-fout: status blijft `awaiting_activation`, `revoke_attempts` loopt
op, bij de derde poging een fout naar Sentry. Zonder Mollie-id (webhook nog niet binnen): alleen
lokaal `revoked` (`local_only`); komt de webhook later, dan legt `revoke_late_mandate` (vanuit
`handle_first_payment_paid`) het id vast en trekt meteen in. `close_guest_activation(intent, reason=...)`
trekt de machtiging van de intentie in (`mandate_for_intent`, tenant-gescopet) en zet de intentie pas
daarna op `expired`; bij `retry` blijft de wens wachten. Tests:
`payments/tests_services_direct_debit_revoke.py`; mutatietest: lokaal intrekken vóór de Mollie-call
maakt de fouttest rood.

Nog geen `mollie_mandate_id` bij verval (webhook nog niet binnen): lokaal afsluiten, en bij een
latere webhook meteen intrekken.

## De hergebruik-regel (B3)

Een intentie met `requires_activation` hergebruikt nooit een bestaande machtiging en maakt de
herhaling nooit actief vóór de klik. De bestaande `request_mandate`-tak, die een geldige machtiging
van het klantrecord hergebruikt en de herhaling meteen start (`recurring_orders/services/mandate.py`,
`start_mandate_for_schedule`), wordt voor zulke intenties niet gebruikt. Reden: een gast wordt op
e-mailadres aan een bestaand klantrecord gekoppeld (`customers/services/customer_lookup.py`); zonder
deze regel zou een vreemde met het adres van een vaste klant diens machtiging aan het werk zetten.

## Wat schrijft af

Alleen een machtiging met status `valid` en een `mollie_mandate_id` schrijft af:

- `valid_mandate_for` filtert op `valid` (`payments/services_direct_debit.py`).
- `invoice_will_be_debited` en `charge_due_invoices_via_mandate` schrijven elke onbetaalde gemailde
  factuur af op zo'n geldige machtiging, los van herhalingen.
- De lookup van een open machtiging kijkt naar `MANDATE_OPEN_STATUSES` (`pending`, `valid`).

`awaiting_activation` valt buiten beide sets en schrijft dus nooit af, ook niet als het klantrecord
openstaande facturen heeft. COMMIT_02 legt dat vast in
`payments/tests_services_mandate_awaiting_activation.py`, met een mutatietest: laat
`valid_mandate_for` ook `awaiting_activation` meenemen en vijf tests worden rood.

Ook de backoffice-badge (`mandate_display`, "het laatste mandaat wint") slaat `awaiting_activation`
over. Anders zou een gast met het adres van een vaste klant diens badge "Machtiging actief"
verdringen, terwijl de gast-machtiging nog niet van die klant is.

## Mails

| Moment | Mail | Commit |
|---|---|---|
| Na betalen (gast) | Orderbevestiging met onderwerp "Bevestig je vaste bestelling" en bovenaan één activatieknop; geen losse machtigingsmail, geen accountuitnodiging | COMMIT_14 |
| 48 uur | "Nog één klik voor je vaste bestelling" | COMMIT_14, COMMIT_15 |
| Na de klik | "Je vaste bestelling staat aan" | COMMIT_14 |
| 72 uur of activeren kan niet | "Je vaste bestelling is niet gestart" | COMMIT_14, COMMIT_15 |

**Uitvoering (COMMIT_14a en 14b).** `render_order_confirmation` voegt `build_activation_block(order)` toe
(`notifications/context/guest_activation.py`): bij een wens op `awaiting_activation` onderwerp
"Bevestig je vaste bestelling", banner "Vaste bestelling nog niet gestart", bovenaan
`emails/components/_activation_block.html` met regels, ritme, bedrag, één knop ("Bevestig en maak je
account aan", of "Log in en bevestig" bij een bestaand account), de deadline en de link nog eens als
tekst (voor platte tekst). Het wekelijkse aanbod en de losse accountuitnodiging staan dan uit.
**Race:** de orderbevestiging gaat in de webhook de queue in vóór de wens is klaargezet. Staat de
wens nog op `pending` terwijl de order korter dan `ACTIVATION_PENDING_GRACE` (15 minuten) betaald
is, dan gooit de renderer `MailTransient` en probeert de queue het later opnieuw; daarna gaat de
gewone bevestiging uit, zodat een klant nooit zonder orderbevestiging zit. Losse mails:
`recurring_activation_reminder`, `recurring_activation_done` en `recurring_activation_not_started`
(renderers in `_renderers_recurring.py`, templates `emails/recurring_activation_*.html`), in de queue
via `enqueue_guest_activation_mail` (`recurring_orders/services/guest_activation_mail.py`, na commit,
sleutel per wens, de herinnering per stempel). "Staat aan" gaat mee na een geslaagde klik. Links
altijd op het shop-domein van de bakkerij. Tests: `notifications/tests_guest_activation_mails.py` en
`notifications/tests_guest_activation_standalone_mails.py`; de queue:
`recurring_orders/tests_services_guest_activation_mail.py`.

**Cron (COMMIT_15).** `process_recurring_activations` (elk uur op :20, `scripts/crontab` en
`CRON_JOBS`), per bakkerij met try/except en `--dry-run`. Logica in
`recurring_orders/services/guest_activation_cron.py`, elke stap op de gelockte intentie (dezelfde
rij die de klik lockt): vanaf 24 uur voor het verval (48 uur na betalen) één herinnering met een
ongewijzigde stempel, zodat de link uit de eerste mail tot de termijn blijft werken (`activation_reminder_sent_at`); vanaf het verval
`close_guest_activation` en pas bij gelukt intrekken de niet-gestart-mail; bij een Mollie-fout blijft
de wens wachten voor de volgende run. Een opruimronde (`sweep_orphan_activation_mandates`) trekt
gast-machtigingen in waarvan de wens al actief, afgewezen of vervallen is. Tests:
`recurring_orders/tests_services_guest_activation_cron.py`; mutatietest: zonder de retry-guard gaat de
mail uit terwijl Mollie plat is.

**Bevindingen koude blik (13 sep 2026, vóór de merge naar feature).** (1) Na de klik kreeg het account
maandelijks factureren zonder `next_invoice_date`, en `generate_invoices` filtert op die datum: geen
factuur, geen incasso. `_start_monthly_invoicing` zet de datum nu expliciet. (2) Een betaalde gastwens
zonder bruikbare gast-machtiging (Mollie gaf geen id, of betaald met een gewone betaling) wordt nu
`rejected` in plaats van "bevestig in je mail" te beloven (`_has_usable_guest_mandate`). (3) De
herinnering maakt de link uit de eerste mail niet meer ongeldig, en de knop in de herinnering zegt
"Log in en bevestig" bij een bestaand account (`activation_cta`). De bakkersroute
(`ensure_customer_account_for_mandate`) heeft fout (1) ook; die staat op main en is een apart item.

**Tweede koude blik (13 sep 2026).** (4) De orderbevestiging wacht nog maar
`ACTIVATION_PENDING_GRACE` = 60 seconden op het klaarzetten, ruim binnen de retries van de mailqueue
(ruim 4 minuten); anders belandde de mail in de dead-letter. (5) Een betaalde gastwens die langer dan
een dag op `pending` blijft hangen, wordt door de cron afgesloten
(`close_stuck_pending_guest_intents`): eerst intrekken bij Mollie, dan `rejected`, zonder mail.
(6) Bij een ingelogde klant met een wachtende bakkersaanvraag (`pending`) zegt blok 3 niet meer dat
deze betaling de machtiging vastlegt. (7) De bevestigingspagina zegt bij een afgewezen gastwens niet
meer "De betaling is niet afgerond".

## Activatieroute (B5)

`/vaste-bestelling/activeren/<token>/`, eigen scope en salt, met tenant, intentie-id en stempel,
geldig tot `activation_expires_at`. Niet `herhaling/bevestigen/` hergebruiken: die laadt alleen
`pending`, start een nieuwe betaling en deelt zijn TTL met de bakkersflow. Auth-ingang: ratelimit,
regel in `tests/auth_entrypoints.json`, token-scrub in Sentry, Caddy en PostHog (COMMIT_12).

**Activatieservice (COMMIT_12a).** `recurring_orders/services/guest_activation.py`:
`create_guest_account` maakt via `create_consumer_account` het account op het bestaande klantrecord
met de ingevulde voor- en achternaam op de gebruiker; het klantrecord blijft onaangeroerd en
`allows_on_account` uit. `activate_guest_recurring(intent, account)` werkt op de gelockte intentie:
alleen binnen de termijn en alleen voor het actieve account van precies deze klant (`not_allowed`,
mutatietest). Eigen geldige machtiging van de klant: de nieuwe wordt ingetrokken en de herhaling loopt
op de bestaande (`on_existing_mandate`). Anders wordt de gast-machtiging `valid` en gekoppeld aan de
herhaling. Zonder Mollie-id of bij een botsende bakkersaanvraag gebeurt er niets (`unavailable`). De
herhaling gaat aan met doorgeschoven startdatum; het account krijgt maandelijkse, automatisch
verstuurde facturen (nodig voor de incasso). Tests: `recurring_orders/tests_services_guest_activation.py`.

**Activatietoken (COMMIT_12a).** `recurring_orders/services/guest_activation_token.py`:
`make_activation_token` (salt `recurring-guest-activation`, scope `vaste-bestelling-activeren`, tenant,
intentie, stempel) en `load_activation_link` (fail-closed; `max_age` vier dagen als ruwe grens, de
echte grens is `activation_expires_at` plus de stempel uit de database). Uitkomst `open`, `activated`
(tweede klik) of `expired` (oude stempel, termijn voorbij of vervallen); `None` bij een vervalst token,
een andere bakkerij of een intentie zonder activatieplicht. Tests:
`recurring_orders/tests_services_guest_activation_token.py`.

**Activatiepagina (COMMIT_12b).** Route `shop-guest-recurring-activation`
(`shop/views/recurring_activation.py`), ratelimit 20/min op GET en POST, registry-regel in
`tests/auth_entrypoints.json`. Hergebruik: `SignupActivateForm` (voornaam, achternaam, twee
wachtwoordvelden met `validate_password`) in `shop/account/password_reset_confirm.html` (met de nieuwe
vlaggen `auth_intro` en `zonder_telefoon`), en `webshop/recurring_confirm_result.html` (met optioneel
`knop_url`/`knop_tekst`) voor "Je vaste bestelling staat aan", "Deze link is verlopen", "Deze link
werkt niet" (404) en "Dit kunnen we niet online afronden". POST roept `activate_new_guest` aan
(account plus activatie in één transactie; mislukt de activatie, dan rolt het account terug), logt
in en stuurt terug naar dezelfde URL, die dan de "staat aan"-pagina toont. Een klantrecord met al een
account volgt de randgevallen hieronder. Token-scrub: `core/sentry_filter.py`,
`_posthog_snippet.html` en de `Caddyfile` (pad plus querystring). Tests:
`shop/tests_recurring_activation.py`.

**Randgevallen van de klik (COMMIT_13).** `activation_route(intent)` in
`recurring_orders/services/guest_activation.py` kiest de weg. `existing_account`: het klantrecord heeft
al een account in deze bakkerij; niet ingelogd gaat naar `shop-login?next=<activatie-url>`
(wachtwoordlogin respecteert `next`, de inloglink niet), ingelogd als een ander krijgt "Je bent
ingelogd met een ander account", ingelogd als precies die klant ziet één knop "Bevestig mijn vaste
bestelling" (`GuestActivationConfirmForm`, alleen een honeypot) die `activate_guest_recurring`
aanroept. `address_elsewhere`: geen e-mailadres, of het adres is al een gebruikersnaam zonder
account op dit record (gebruikersnamen zijn platformbreed uniek). Dan kan activeren nooit:
`refuse_address_elsewhere` trekt de machtiging meteen in en laat de wens vervallen
(`close_guest_activation`), en de pagina legt uit dat er niets wordt afgeschreven, met het
telefoonnummer van de bakkerij. Let op: dat gebeurt al bij het openen van de link, ook als een
mailscanner hem opent; de uitkomst is dezelfde, want activeren kan in dit geval nooit.

## Bevestigingspagina

Wacht de wens nog op de klik in de mail (intentie `pending` of `awaiting_activation`), dan staat die
stap **bovenaan**, direct onder "Bedankt", in plaats van de gewone melding "Een bevestiging is
verstuurd": kop "Nog één stap", de zin "Bevestig je vaste bestelling in je mail.", het e-mailadres
dat de klant zelf invoerde (`order.billing_email`, dat de pagina al toont), de deadline en "deze
bestelling gaat hoe dan ook door" (`_confirmation_mail_step.html`, stijl `.email-hint--action` in
`_status.css`). De productowner 13 sep 2026 na de E2E: onderaan las je eroverheen. De kaart onderaan blijft dan
weg; het losse accountblok is verborgen (COMMIT_17).

`build_confirmation_recurring_context` (`shop/services/confirmation_recurring.py`) doet één
intentie-lookup per order. Een wens met activatieplicht geeft voor iedere bezoeker (ook met alleen de
tracking-token) `confirmation_recurring_mail_step` (wacht op betaling of op de klik) of het gastblok in
`_confirmation_recurring_offer.html` (bevestigd, niet gestart of niet aangezet). Geen accountstatus;
`confirmation_hide_account_prompt` verbergt `_account_prompt.html`. Zonder zo'n wens blijft de pagina
zoals hij was (een gast kost nu één query in plaats van nul). Tests:
`shop/tests_confirmation_guest_recurring.py` en `shop/tests_services_confirmation_recurring.py`. Render
gezien op desktop en telefoonbreedte.

## Betaalwijze bij een vaste bestelling met incasso

Bij een vaste bestelling met incasso kan afrekenen bij afhalen of met bitcoin nooit, ook niet voor een
ingelogde klant (productowner 13 sep 2026). Andere betaalwijzen blijven staan (een gast heeft alleen iDEAL;
een rekeningklant houdt "op rekening"). Het betaalvenster in de checkout toont die twee dan niet
(`updatePaymentMethods` in `static/js/webshop/checkout.js`); blijft er daardoor niets over, dan noemt
`noPaymentForRecurring` de reden in `_pay_section.html`; de buitendeur (`_validate_guest_recurring`
in `api/serializers/webshop_order.py`) en het vangnet (`_validate_recurring_checkout`) weigeren ze met
`recurring_payment_refusal` (`orders/services/webshop_checkout_guest.py`). Een gast valt al onder
`guest_recurring_refusal` (alleen iDEAL). Op rekening blijft elke betaalwijze mogelijk: die klant krijgt
toch een factuur en bevestigt niets. Tests: `orders/tests_services_webshop_checkout_guest.py`
(`RecurringPaymentRefusalTests`).

De resultaatpagina na de klik (`webshop/recurring_confirm_result.html`, ook van de gewone
machtigingsflow) toont de gekantelde stempel uit `_status.css`: groen bij gelukt, rood anders.

## Opmaak van de gastmails

Het activatieblok in de orderbevestiging, de herinnering en de staat-aan-mail gebruiken de
standaardonderdelen van de herhaalmails (productowner 13 sep 2026 na de E2E): kop, de kaart "Je vaste
bestelling" (`_recurring_card.html`, nu met productfoto zoals `_product_rows.html`, gevoed door
`recurring_kaart_context` in `notifications/context/recurring_orders.py`), de losse knop
(`_cta_button.html`) en de deadline klein eronder. Geen uitgeschreven link meer: een knop met
`data-plain-link` houdt zijn adres in de tekstversie (`html_to_plain_text`), zodat de activatielink daar
blijft werken. De foto's verschijnen daardoor ook in de andere mails met die kaart (machtiging, vaste
bestelling aangemaakt, eenmalig toegevoegd).

## Buiten scope

Code-in-checkout (OTP), vaste bestelling op rekening voor gasten, afrekenen bij afhalen, bitcoin of
€ 0 met een vaste bestelling, bezorg-herhaling vanuit de checkout, en het toestemmingsvinkje op de
wijzigmodal en de bestaande bevestigroute.

## Hoe test je het

Volgt per commit. Kern: misbruiktests met het e-mailadres van een bestaande klant (met en zonder
geldige machtiging), geen afschrijving op `awaiting_activation`, geen account en geen actieve
herhaling vóór de klik, en een checkout-respons die gelijk is voor een bekend en een onbekend adres.
