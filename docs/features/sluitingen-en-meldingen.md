# Sluitingen en meldingen

## Wat het doet

Een mededeling kan optioneel bestellingen blokkeren voor een of meer pickup-locaties. Zo'n blokkerende mededeling is een **sluiting**: de geblokkeerde dagen verdwijnen uit de checkout-agenda (rood, niet kiesbaar) en een herhaalafspraak die zo'n dag raakt schuift door naar de eerste afhaal na de sluiting. De bakker beheert dit in dezelfde Mededelingen-tab: per mededeling een "blokkeert bestellingen"-toggle plus een keuze van locaties (leeg = alle locaties). Optioneel toont de sluiting via de bestaande kanalen ook een banner of mail; laat de bakker alle kanalen uit, dan is het een stille sluiting (de dag staat wel dicht in de agenda, maar de klant ziet geen melding). Losse dagen (1e/2e kerstdag) en periodes (zomersluiting) gaan via dezelfde start- en einddatum. Sinds v2.135.0 staat de keuze van locaties los van de blokkeer-toggle en geldt die ook voor de mails: een mededeling met locaties gaat alleen naar klanten die daar ophalen (zie `docs/features/mededelingen.md`, sectie "Per afhaallocatie en met foto").

## Waarom het bestaat

Bakkers willen losse feestdagen of periodes dichtzetten, per locatie, met of zonder klant-melding, zonder de drukke dagen ertussen mee te sluiten. Dit lost tracker #16 (losse feestdagen) en het tracker-item "meerdere geplande sluitingen" op, en vervangt de enkele `Tenant.vacation_mode`-datumrange (één periode, tenant-breed, geen per-locatie).

**Relatie tot Mededelingen.** Dit is een uitbreiding van de bestaande Mededelingen-feature (`docs/features/mededelingen.md`), geen nieuw los systeem. Een sluiting *is* een mededeling die ook blokkeert; ze hergebruikt het `Announcement`-model, de banner- en mail-kanalen, de form en de settings-tab.

**Bewuste herziening van een eerdere richtlijn.** `mededelingen.md` zei eerder: niet vakantiemodus naar deze app migreren, en als sluitingen ooit komen ze als een los `ScheduledClosure`-model naast `Announcement` neerzetten. Die richtlijn is hier bewust herzien. Reden: ze stamde uit de tijd dat sluitingen en mededelingen werden gezien als losse features die toevallig onder dezelfde tab leven. We maken er nu één samenhangende feature van - een sluiting met optionele melding is precies één `Announcement` die ook blokkeert, niet twee gekoppelde modellen. Het oude "niet doen"-punt in `mededelingen.md` wordt daarom in een latere commit van dit plan herschreven.

## Waar de code leeft

- `announcements/models.py` → `Announcement` uitgebreid met `blocks_orders` (bool) en `pickup_locations` (M2M naar `orders.PickupLocation`, leeg = alle locaties). `clean()` staat een blokkerende sluiting zonder kanaal toe (stille sluiting); voor niet-blokkerende mededelingen blijft minimaal een kanaal verplicht.
- `announcements/forms.py` → `AnnouncementForm` met de nieuwe velden; de locatie-queryset is tenant-gescoped (vangnet tegen pks van een andere tenant).
- `announcements/services.py` → `blocked_dates_for(tenant, location, window)`: de enige bron voor "welke dagen zijn dicht", gedeeld door checkout-API, B2B-herinnering en de cron.
- `announcements/services.py` → `customer_visible_closure_message_for(tenant, location, on_date)`: de tekst uit het sluitingsbericht, maar alleen als die mededeling minstens een klant-kanaal aan heeft staan en een niet-lege body heeft. In alle andere gevallen `None`, zodat de caller terugvalt op een neutrale standaardzin. Dit is de grendel tegen een STILLE sluiting die zijn interne briefje aan klanten laat zien: `blocked_dates_for` geeft de body ook dan terug, want die reden is voor de bakker.
- `announcements/services.py` → `blocking_period_end_for(tenant, location, on_date)`: tweede uitgang van diezelfde bron, met dezelfde tenant- en locatie-scoping. Geeft de einddatum van de sluiting die `on_date` dekt, of `None` als die dag open is. Bij overlappende sluitingen de verste einddatum, zodat een caller in één sprong het hele blok passeert. Doet een eigen gerichte query, dus zonder de `MAX_BLOCKED_LOOKAHEAD`-horizon van de venster-variant: een sluiting die verder dan 120 dagen weg ligt is hier wél zichtbaar.
- `orders/services/available_dates.py` → geblokkeerde datums verdwijnen uit `get_available_dates`; `is_pickup_date_available` is het fail-closed vangnet voor callers die de buitendeur overslaan.
- `api/views/webshop_dates.py` → `checkout_config` geeft naast `available_dates` ook `closed_dates` terug (datums + reden, inclusief stille sluitingen).
- `static/js/webshop/calendar-utils.js` → een dag in `closed_dates` rendert rood en niet-klikbaar, met de reden in een tooltip.
- `recurring_orders/management/commands/generate_recurring_orders.py` → per-schedule skip op een gesloten dag via `blocked_dates_for`.
- `recurring_orders/services/closure_shift.py` → `shift_past_closure(schedule)`: verzet `next_run_date` naar de eerste afhaal na de sluiting, aansluitende sluitingen in een sprong, en nooit naar een datum die zelf al voorbij is. Die ondergrens is nodig omdat de cron schedules ophaalt met alleen een bovengrens: een afspraak die maanden geleden op een gesloten dag vast kwam te staan komt binnen met een datum ver in het verleden, en het einde van die oude sluiting ligt dan ook in het verleden. Zonder ondergrens zou de klantmail een afhaaldag noemen die al geweest is. Bewust zonder capaciteitsvalidatie: een volle doeldag mag het doorschuiven niet blokkeren, want dan staat de afspraak weer stil. Fail-closed bij een kapotte config, ontbrekende locatie of de hop-limiet: datum blijft staan, logregel eronder.
- `orders/forms.py::OrderDetailEditForm` + `orders/services/order_edit.py::update_pickup_date` → de backoffice afhaaldatum-wijziging weigert een gesloten dag (buitendeur + fail-closed vangnet) via dezelfde `blocked_dates_for`. Zie `docs/features/order-wijziging.md`.
- `templates/settings/_tab_mededelingen.html` → blokkeert-toggle, "Stil"-badge bij een blokkerende mededeling zonder kanaal, en de locatiekolom (sinds v2.135.0 bij elke mededeling, niet alleen bij een blokkade). De locatiekeuze zelf staat in `templates/mededelingen/form.html`, als eigen kaart.
- `templates/emails/recurring_closure_shifted.html` + `render_recurring_closure_shifted` → de klantmail bij een verschuiving: eigen copy (niet de pauze-mail, want de klant heeft niets gepauzeerd), met de oude en de nieuwe afhaaldatum en de tekst van de bakker als die zichtbaar is. Een keer per verschuiving, verstuurd vanuit `shift_past_closure` na de hele lus, met idempotency-key op (schedule, nieuwe datum). De renderer haalt de sluitingstekst zelf op, zodat er geen vrije bakkerstekst in de task-args belandt en de zichtbaarheidsregel op verzendmoment geldt.
- `templates/emails/tenant_vacation_skip_notice.html` + `notifications/context/recurring_orders.py` → de gebundelde melding aan de bakker toont per klant de oude en de nieuwe afhaaldatum, en markeert een afspraak die niet verzet kon worden als "nog niet verzet" zodat een vastzitter zichtbaar blijft. De idempotency-key hangt aan de set nieuwe datums: een volgende sluiting geeft een verse melding, dezelfde sluiting niet opnieuw. De cron draait per kwartier, dus die key is het enige wat tussen de bakker en een mail-kraan staat.

## Hoe je het test

- Model (`blocks_orders` + `pickup_locations` + clean-relaxatie): `announcements/tests_models.py`.
- Form (`AnnouncementForm`, tenant-gescopete locatie-queryset): `announcements/tests_forms.py`.
- `blocked_dates_for` en `blocking_period_end_for` (single source of truth voor gesloten dagen): `announcements/tests_services.py`.
- Datamigratie `Tenant.vacation_*` → blokkerende mededeling: `announcements/tests_migration_vacation.py`.
- Banner-rendering (`{% announcement_banner %}` op het website-kanaal): `announcements/tests_webshop_banner.py`.
- Checkout-agenda: `get_available_dates` + `is_pickup_date_available` fail-closed: `orders/tests_available_dates.py`.
- API `closed_dates` (`checkout_config`, opt-in `?with_closed=1`): `api/tests/test_webshop_dates.py`.
- Cron per-schedule skip + gebundelde idempotente skip-mail: `recurring_orders/tests_closure_skip.py`.
- Doorschuiven bij een sluiting (`shift_past_closure`), inclusief aansluitende sluitingen, de fail-closed grenzen, de eenmalige klantmail en de lek-test op een stille sluiting: `recurring_orders/tests_services_closure_shift.py`.

## Wat je hier niet moet doen

- **Niet** de `Tenant.vacation_*`-kolommen verwijderen of hernoemen. Ze blijven staan (additieve-migratieregel) en worden alleen niet meer gelezen. Opruimen is een latere, aparte beslissing.
- **Niet** NL-feestdagen automatisch invullen via een preset-knop. Dat is buiten scope; de basis is vrij-configureerbare losse dagen en periodes.
- **Niet** `next_run_date` op een gesloten dag laten staan in de hoop dat de afspraak vanzelf weer wordt opgepakt. Dat was de oude keuze en het bleek een deadlock: die datum wordt nooit vanzelf een open dag, dus de skip-tak vuurde eeuwig en de afspraak genereerde nooit meer een order (waargenomen op prod, vijf Korenschoof-afspraken twintig dagen stil). Doorschuiven is nu de regel.
- **Niet** de pauze-mail (`auto_recurring_paused`) hergebruiken voor een sluiting. Die zegt letterlijk "Je herhaling is gepauzeerd", terwijl de klant niets pauzeerde; dat leest als een fout van de klant in plaats van een gesloten bakkerij.
- **Niet** de body van een sluiting rechtstreeks in een klantmail zetten. Altijd via `customer_visible_closure_message_for`: een stille sluiting is bewust intern, en `blocked_dates_for` geeft de body ook dan terug. Fail-closed, bij twijfel de standaardzin.
- **Niet** `update_next_run_date` gebruiken vanuit het cron-pad. Die valideert de dagcap en weigert bij een volle dag; in de cron zou dat de deadlock in een nieuwe vorm terugbrengen. Het herstel-commando gebruikt hem juist wel, want daar staat een mens aan de knop.
- Let op: "is deze dag dicht" leeft uitsluitend in `blocked_dates_for` (service). Checkout-API, B2B-herinnering, cron en de backoffice order-edit lezen daaruit; geen losse herimplementaties van de blokkeer-logica elders.
