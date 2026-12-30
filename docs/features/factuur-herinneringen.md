# Automatische betalingsherinneringen

> Gebouwd op branch `factuur-herinneringen` (2026-07-26), nog niet gemerged en
> nog niet gedeployed. Vóór activering op productie: zie "Voor je dit aanzet".

## Wat het doet
Facturen die over de vervaldatum heen gaan, krijgen automatisch een 1e en een
2e betalingsherinnering. Blijft het daarna stil, dan zet het systeem een
aanmaning klaar. Klaarzetten is geen versturen: de aanmaning gaat pas de deur
uit als de eigenaar hem zelf, na controle, verstuurt.

De bakker zet dit aan in Instellingen > Facturatie en stelt daar het schema in:
hoeveel dagen na de vervaldatum de 1e herinnering gaat, hoeveel dagen daarna de
2e, en hoeveel dagen daarna de aanmaning klaargezet wordt.

## Waarom het bestaat
Debiteuren bleven stil liggen. Op 18 juli stond bij Korenschoof EUR 1.919 als
"achterstallig" open, waarvan EUR 1.256 al betaald bleek; een factuur van drie
maanden oud kreeg pas een herinnering nadat iemand hem handmatig terugvond.
Herinneren was volledig handwerk en dus afhankelijk van wie er toevallig keek.
Tegelijk is een onterechte herinnering aan een klant die net betaald heeft het
duurste dat deze feature kan doen, dus de automaat mag alleen de saaie,
zekere stappen zetten en het oordeel bij de mens laten.

## Waar de code leeft
- `core/models/tenant.py` → `payment_reminders_enabled_at` (leeg = uit, gezet =
  het activeringsmoment), `reminder_1_days_after_due`,
  `reminder_2_days_after_r1`, `dunning_days_after_r2`.
- `core/forms.py::FacturatieForm` → de buitendeur: schakelaar + dagen (1-365),
  weigert een aangezette automaat zonder compleet schema.
- `core/views_settings_bedrijf.py::FacturatieSettingsView` → vertaalt de
  schakelaar naar het tijdstempel en logt de wijziging (`log_activity`).
- `templates/settings/_tab_facturatie.html` → de kaart Betalingsherinneringen.
- `orders/models/invoice.py` → `dunning_ready_at` / `dunning_sent_at` plus de
  afgeleiden `reminder_stage` en `is_dunning_ready`.
- `orders/services/invoice_reminders.py` → `reminder_decision()`: de enige plek
  waar bepaald wordt welke stap een factuur vandaag toe is. Plus `send_reminder()`:
  het enige verzendpad, via de mail-queue.
- `notifications/email_queue/_renderers.py::render_invoice_reminder` +
  registry-entry `invoice_reminder` in `tasks.py` → rendert de mail in de worker.
- `templates/emails/invoice_reminder.html/.txt` → één template voor alle drie de
  treden (`reminder_stage` 1/2/3).
- `orders/management/commands/send_invoice_reminders.py` → het dagelijkse
  cron-commando (09:00): per-tenant loop, `--dry-run`, fail-safe per factuur en
  één gebundelde melding per run.
- `orders/views/invoice_list_api.py::invoice_send_dunning` → het endpoint achter
  de aanmaning-knop (`role_required(ROLE_OWNER)`), plus `dunning_ready` /
  `dunning_sent_at` in `invoice_detail_api` voor de QuickView.
- `templates/orders/invoice_detail.html` + `templates/orders/invoice_list.html` +
  `static/js/invoices-list.js` → de knop en de bevestiging met klantnaam en bedrag.
- `static/css/backoffice/invoices-cards.css` + de kaart-rij in
  `templates/orders/invoice_list.html` + `urgencyGroups()` in
  `static/js/invoices-list.js` → de facturenlijst als kaart-rij, gegroepeerd
  op urgentie.
- `orders/views/invoice_list_api.py::invoice_send_reminder` → de handmatige knop,
  sinds commit 4 op hetzelfde queue-pad als de automaat. Het oude synchrone
  `send_invoice_reminder` in `invoice_email.py` is daarmee vervallen en verwijderd.

## Hoe de ladder werkt
1. **1e herinnering** zodra `vandaag >= vervaldatum + reminder_1_days_after_due`
   en er nog geen herinnering verstuurd is.
2. **2e herinnering** zodra `vandaag >= verzenddatum 1e + reminder_2_days_after_r1`.
3. **Aanmaning klaarzetten** zodra `vandaag >= verzenddatum 2e + dunning_days_after_r2`.

De treden ankeren op `last_reminder_sent_at`, de wérkelijke verzenddatum, niet
op de vervaldatum. Een handmatig verstuurde herinnering schuift de ladder
daardoor op in plaats van dat de automaat er dwars doorheen loopt.

`reminder_decision()` geeft nooit een verzendbesluit bij twijfel. De skips:
`SKIP_DISABLED` (automaat uit), `SKIP_PAID`, `SKIP_CREDIT_NOTE`, `SKIP_DRAFT`
(nooit verstuurd), `SKIP_BEFORE_ACTIVATION`, `SKIP_NO_EMAIL`,
`SKIP_DUNNING_DONE`, `SKIP_MISSING_REMINDER_DATE` (teller zonder anker),
`SKIP_NOT_DUE_YET` en `SKIP_WAITING_FOR_ACCOUNTING`.

**Wachttijd bij betaald per bank (COMMIT_15).** Bij een koppeling met een pakket
dat betaald per bank meldt (`Capabilities.open_invoices`, nu Exact) schuift elke
trede `ACCOUNTING_PAID_WAIT_DAYS` dagen op (platforminstelling, standaard 5; keuze
eigenaar 30 nov 2026: geen veld per bakkerij). De boekhouder heeft die dagen om af
te letteren; `sync_accounting_paid` (08:30) zet de factuur daarna op betaald. In
de tussentijd is de uitkomst `SKIP_WAITING_FOR_ACCOUNTING` ("wacht op het
boekhoudpakket" in de melding van de run) en belooft de klok-chip de opgeschoven
datum. `accounting_wait_days(tenant)` bepaalt de dagen (één query); de beslislaag
zelf blijft query-vrij.

## De mails
Eén template-paar voor alle drie de treden; `reminder_stage` (1, 2 of 3) kiest
banner, onderwerp en aanhef-alinea's. De betaalgegevens, de betaallink en de
kruisings-clausule staan daardoor op één plek.

| Trede | Onderwerp | Toon |
|---|---|---|
| 1 | Betalingsherinnering factuur X | feitelijk, "de vervaldatum is N dagen verstreken" |
| 2 | Tweede betalingsherinnering factuur X | verwijst naar de eerdere herinnering, "zo spoedig mogelijk" |
| 3 | Aanmaning factuur X | formeel, 14-dagen-termijn, uitnodiging voor een betalingsregeling |

Elke mail sluit af met de kruisings-clausule: "Heeft uw betaling deze
herinnering gekruist? Dan kunt u deze mail als niet verzonden beschouwen." De
aanmaning noemt bewust geen incassokosten, rente of gerechtelijke stappen; dat
zijn claims die eerst waargemaakt moeten kunnen worden (bewaakt door
`test_dunning_makes_no_legal_claims`).

De idempotency-key ankert op de teller zoals die vóór verzending stond
(`invoice-reminder:{id}:{reminder_count}`, en `invoice-dunning:{id}` voor de
aanmaning). Een tweede cron-run op dezelfde dag ziet dezelfde stand en wordt
door de queue geweigerd; een bewuste volgende trede heeft een andere stand.

## De dagelijkse run
`send_invoice_reminders` draait om 09:00, bewust ná de nachtelijke
betaal-reconciliatie en ná `sync_accounting_paid` (08:30, betaald per bank uit
het boekhoudpakket, zie `docs/features/exact-koppeling.md`): hoe verser de betaalstatus, hoe kleiner de kans op een
herinnering aan iemand die al betaald heeft. Per tenant, met demo-uitsluiting,
`--dry-run` en fail-safe per factuur (één kapotte factuur stopt de run niet).

De DB-voorselectie (`_open_invoices`) is grof: onbetaald, verstuurd, geen
creditnota, aanmaning nog niet klaargezet. De echte beslissing blijft bij
`reminder_decision()`; de voorselectie bestaat alleen zodat een tenant met veel
facturen niet elke ochtend zijn hele historie door de beslislaag haalt.

Per run komt er één gebundelde melding in de bel (`payment_reminders_run`, link
naar `/orders/facturen/`): aantal verstuurd, aantal in aanmaning-fase, aantal
niet herinnerd met reden. Een run zonder nieuws maakt géén melding, anders wordt
de bel dagelijkse ruis. De melding is gewoon wegklikbaar en géén system-managed
type: het is een verslag van vanochtend, geen open toestand die pas mag
verdwijnen als hij opgelost is.

**Let op**: een wijziging in `scripts/crontab` wordt pas actief na een redeploy
van de cron-service; de crontab wordt bij containerstart geïnstalleerd.

## Wat de lijst-API levert
Per factuurrij (`/orders/facturen/api/list/`) én in de QuickView
(`.../detail/`), uit dezelfde helper `_reminder_fields`:

| Veld | Betekenis |
|---|---|
| `days_overdue` | dagen over de vervaldatum; 0 bij betaald of nog niet verlopen |
| `reminder_stage` | 0, 1 of 2 (afgeleid uit `reminder_count`, geplafonneerd) |
| `dunning_ready` / `dunning_sent_at` | staat de aanmaning klaar / is hij verstuurd |
| `next_action` | `{label, on}` van de volgende automatische stap, of `null` |
| `status` / `status_label` / `status_badge_class` | uit `core/constants.py` |

De statuslabels komen uit `INVOICE_STATUS_LABELS` in `core/constants.py`, de
enige mapping die er nog is: `Concept` (draft en final), `Open` (sent),
`Te laat` (overdue), `Betaald` (paid). De frontend mapt niets meer zelf; hij
toont wat de API meestuurt.

Let op: de status kijkt naar `sent_at`. Een nooit verstuurde factuur heet
`Concept` en niet `Open`, en `overdue` vereist een verzenddatum: een factuur die
de klant nooit gekregen heeft kan niet te laat betaald zijn. De tabs Open en
Te laat filteren op dezelfde eis, zodat elke onbetaalde factuur in precies één
tab valt (Open, Te laat of Niet verstuurd) in plaats van dubbel te tellen.
In de lijst heet zo'n factuur ook in de rij zelf "Niet verstuurd" en nooit "N dg te laat"
(`lateChipText` in `static/js/invoices-list.js`), ook als de vervaldatum voorbij is.

`next_action` komt uit `next_step()` in de beslislaag en niet uit een eigen
berekening in de view. De klok-chip in de lijst mag nooit een datum beloven die
de cron van morgen niet waarmaakt; `test_step_matches_what_the_cron_will_do`
bewaakt dat de aangekondigde datum ook echt tot `SEND_R1` leidt.

## De facturenlijst
De lijst is een kaart-rij in de stijl van het bestellingenoverzicht, gegroepeerd
op urgentie in plaats van op datum: Aanmaning-fase, 2e herinnering verstuurd,
1e herinnering verstuurd, Te laat nog niet herinnerd, Niet verstuurd, Nog niet
over datum, Betaald. Lege groepen vallen weg.

Een factuur die nog niet verstuurd is (geen `sent_at`, niet betaald, geen
creditfactuur) staat in de groep "Niet verstuurd", ook als de vervaldatum al
voorbij is: de klant heeft hem nooit gekregen en kan dus niet te laat zijn. De
groep heeft de neutrale opmaak en dezelfde naam als het tabblad. Een betaald
concept staat bij Betaald.

Die volgorde is het hele punt van de feature: wat het langst wacht staat boven,
en de groep "Te laat, nog niet herinnerd" maakt zichtbaar wat vroeger stilletjes
bleef liggen. Binnen een groep geldt de servervolgorde, zodat de sorteerknop
blijft werken zonder een tweede sorteerpad in de JS.

Per rij: klant, factuurnummer, bedrag, "X dg te laat", statusbadge, de
trede-chips H1/H2/AAN in oplopende kleurzwaarte, en de klok-chip met de volgende
automatische stap. Onder 900px stapelt de rij naar twee regels; onder 560px valt
de klok-chip weg, want dan is er geen ruimte meer voor iets dat pas morgen speelt.

Geen selectie-vinkje: de facturenlijst heeft geen bulk-actie, en een vinkje dat
nergens toe leidt is een belofte die de UI niet waarmaakt. De mobiele
action-sheet is met de oude tabel meeverdwenen; het kebab-menu werkt nu op alle
breedtes.

## De aanmaning versturen
De knop verschijnt op het factuurdetail en in de QuickView zodra
`is_dunning_ready` waar is: klaargezet, nog niet verstuurd, nog niet betaald.
Het endpoint controleert die drie voorwaarden zelf opnieuw; de zichtbaarheid van
een knop is geen autorisatie.

De bevestiging noemt klantnaam én bedrag, zodat je niet "ja" bevestigt maar "ja,
aan deze klant, voor dit bedrag". De knop gebruikt `--color-danger-dark` en niet
`--color-error`: die laatste haalt met witte tekst maar 3.35:1 en zakt daarmee
door WCAG AA heen.

## Hoe je het test
```
python manage.py test orders.tests_send_invoice_reminders
python manage.py test orders.tests_services_invoice_reminders
python manage.py test orders.tests_invoice_renderer
python manage.py test orders.tests_invoice_email_templates
python manage.py test orders.tests_invoice_models
python manage.py test core.tests_settings_facturatie
```

Test namen:
- `test_r1_on_day_after_due` - de 1e herinnering valt op de dag na de vervaldatum.
- `test_r2_anchors_on_actual_send_date_not_due_date` - een late handmatige 1e
  herinnering schuift de 2e mee op.
- `test_due_before_activation_skipped` - aanzetten stuurt geen golf mails naar
  bestaande achterstanden.
- `test_r2_without_send_date_skipped` - een teller zonder verzenddatum leidt tot
  niets doen, niet tot gokken.
- `test_saving_again_keeps_existing_activation_moment` - gewoon opslaan
  verschuift de lopende ladder niet.

## Wat je hier niet moet doen
- **Niet** de beslissing dupliceren. De facturenlijst, de lijst-API en het
  cron-commando moeten allemaal via `reminder_decision()` lopen; een tweede
  berekening in de UI laat scherm en mail uit elkaar lopen.
- **Niet** de aanmaning als derde waarde in `reminder_count` proppen. Het is een
  eigen spoor (`dunning_ready_at` / `dunning_sent_at`) juist omdat er een
  menselijke controle tussen zit.
- **Niet** de aanmaning automatisch laten versturen. Dat is een expliciete keuze
  van de eigenaar, geen instelling die "later wel eens aan kan".
- **Niet** `var(--color-danger)` gebruiken; die CSS-variabele bestaat niet in de
  runtime-tokens. Het BrandKit-veld heet `color_danger`, maar `branding/views.py`
  schrijft hem weg als `--color-error` (met `--color-danger-dark` als donkere
  variant). `docs/reference/DESIGN_SYSTEM.md` noemt op dit punt nog de oude naam.
- **Niet** een tweede verzendpad bouwen naast `send_reminder()`. Het synchrone
  `send_invoice_reminder` in `invoice_email.py` is juist verwijderd omdat knop en
  cron anders elk hun eigen teller-ophoging en idempotentie zouden hebben.
- **Niet** de activeringsgrens omzeilen om "de achterstand op te halen". Die
  grens bestaat om te voorkomen dat aanzetten een golf mails naar bestaande
  klanten stuurt; oude achterstanden herinner je met de handmatige knop.
- **Niet** datumlogica testen op de live klok. De treden liggen op exacte
  kalenderranden; gebruik `FrozenTimeMixin` (de determinisme-guardrail blokkeert
  anders).
- **Niet** `strftime("%B")` gebruiken voor datums in klantmails. Dat volgt de
  C-locale en levert Engelse maandnamen op; gebruik `date_format(d, "j F Y")`
  uit `django.utils.formats`, dat de projecttaal (nl-nl) volgt.
- Let op: `timezone.localdate()` is in tests op bronniveau gepatcht met één
  vaste retourwaarde. Code die de lokale datum van een *tijdstempel* nodig heeft
  gebruikt daarom `timezone.localtime(moment).date()` (`_local_date()`),
  anders vallen alle tijdstempels in tests op dezelfde dag en testen de
  randgevallen niets.

## Voor je dit aanzet
De automaat staat per tenant uit tot iemand de schakelaar omzet. Dat is bewust:
de eerste keer aanzetten stuurt echte mails naar echte klanten.

Af te vinken vóór activering op productie:

1. **Mollie-callback-E2E.** De webhook-bug waardoor facturen nooit op betaald
   werden gezet is gefixt (commit 3e0c0834, idempotent), maar de E2E op de échte
   Mollie-callback is op de feature-server nooit uitgevoerd. Zolang die niet
   bewezen is, kan een betaalde factuur als onbetaald in de ladder blijven staan.
   Dat is precies het scenario dat een klant een onterechte aanmaning oplevert.
2. **Cron-dry-run op de feature-server.** `send_invoice_reminders --dry-run`
   moet de juiste treden tonen voor testfacturen op alle randen: dag +1, H1+14,
   H2+7, betaald, concept, creditnota, automaat uit, vervaldatum vóór
   activering, geen e-mailadres.
3. **Redeploy van de cron-service.** De crontab wordt bij containerstart
   geïnstalleerd; zonder redeploy draait de nieuwe regel niet.
4. **Eén testfactuur de hele ladder door**: H1 en H2 ontvangen (met de
   kruisings-clausule), aanmaning klaargezet met de melding in de bel, aanmaning
   handmatig verstuurd, `log_activity` zichtbaar in het support-snapshot.

Buiten scope gehouden, bewust: het verschil tussen klantnaam en betaalnaam (de
Korenschoof-les dat een winkelklant betaalt onder een andere handelsnaam). Dat raakt het
handmatig afvinken van overschrijvingen, niet deze automaat.
