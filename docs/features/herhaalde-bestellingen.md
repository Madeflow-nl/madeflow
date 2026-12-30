# Herhaalde bestellingen

## Wat het doet

Een bakker of een B2B-klant (restaurant, kantine, cateraar) maakt van een eenmalige bestelling een vaste afspraak: wekelijks, tweewekelijks, maandelijks, op specifieke weekdagen, of met een eigen interval. Het systeem maakt op elke run-datum automatisch een nieuwe bestelling aan en stuurt de klant een mail met "Beheer je herhaling" knop. De klant kan op zijn shop-pagina "Mijn herhalingen" zijn afspraken pauzeren, stoppen, of bekijken. De bakker kan vanuit klant-detail in de backoffice voor elke klant een afspraak instellen.

Klant-gekozen opties (varianten, allergenen zoals "glutenvrij") uit de template-bestelling worden in elke run meegenomen: de snapshot-IDs op de template-regel worden bij ordercreatie opnieuw door `_resolve_selected_options` opgehaald, zodat de actuele prijs en naam van de optie gebruikt worden. Geinactiveerde opties vallen daar stilzwijgend uit zonder de cron te breken.

Prijzen in het blok "Je vaste bestelling" op Mijn bestellingen (`/account/bestellingen/#vaste-bestelling`, sinds PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21; de oude pagina `/account/mijn-herhalingen/` is een 301) zijn LIVE en niet uit de template-snapshot: `shop/views/recurring.py` doet een bulk-lookup op `ProductPrice` voor alle producten over alle schedules (1 query), met fallback op de parent voor variants. Klant ziet altijd de actuele prijs. Onder elke schedule-card staat de copy "Indicatieve prijs - definitieve prijs volgt bij elke levering" zodat duidelijk is dat de definitieve totaal pas in de gegenereerde order vastligt.

Voor klanten geldt: alleen klanten met rekeningbestel (`allows_on_account=True`) kunnen zelf een herhaling instellen. De bakker mag dat voor elke klant doen, ook zonder rekeningbestel.

## Waarom het bestaat

B2B-klanten plaatsen vaak elke week dezelfde bestelling (kantine bestelt elke vrijdag dezelfde broodjes). Handmatig die bestelling steeds opnieuw plaatsen is foutgevoelig en kost tijd. De bakker wil deze klanten houden zonder dat hij of de klant elke week typt. Automatische herhaling lost dat op: een keer instellen, het systeem doet de rest. Vakantie- en feestdag-skip voorkomen dat er onnodige orders worden gegenereerd. De bevestigingsmail met "Beheer je herhaling" knop houdt de klant in controle zonder dat hij actief moet bevestigen.

## Pauzeren (afhaaldatum-semantiek)

Pauzeren denkt in **afhaaldatum**, niet in "de dag dat de order zeven dagen vooraf wordt aangemaakt". De bakker (of de klant) kiest "pauzeer tot en met X". Dat betekent: geen afhaal in de periode tot en met X; de eerste afhaal is de eerste geplande afhaaldag **ná** X (de grens "tot en met" is inclusief, X valt dus zelf in de pauze).

Wat er bij pauzeren gebeurt:

- **Doorschuiven**: `next_run_date` verspringt naar de eerste geplande afhaaldag ná X. De vaste bestelling loopt door; `schedule_state` meldt hem zolang de pauze loopt als "gepauzeerd" (een variant van lopend, `loopt` blijft True).
- **Venster-orders opruimen**: orders die al aangemaakt waren voor een afhaaldag binnen de pauze (het systeem maakt ze zeven dagen vooruit aan) worden automatisch geannuleerd, **maar alleen zolang ze nog vóór hun cutoff vallen** (`OrderEditService.can_edit`). Een order die de cutoff al gepasseerd is zit in de productie-pipeline en blijft staan. Annuleren gebeurt **zonder** de gebruikelijke per-order annuleringsmail, zodat de klant niet voor elke weggevallen week een losse mail krijgt.
- **Eén pauze-bevestiging**: in plaats daarvan krijgt de klant precies één mail: "Je automatische bestelling is gepauzeerd, je volgende afhaal is weer op [datum]."

Wat er in beeld verandert (besluit van de productowner 3 okt 2026, PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_04; daarvoor gold "geen badge, geen Hervat"): zolang de pauze loopt (`paused_until` vandaag of later) staat er een badge "Gepauzeerd tot {j b}" (klant en bakker, `schedule_state`), en op Mijn herhalingen vervangt de knop **Hervat** de knop Pauzeer. Hervat (`create.resume_schedule`, API `resume/`) wist de pauze en zet `next_run_date` terug op de eerste ritmedag na vandaag die alle gewone toetsen haalt (`ritme_start.eerste_dag_na_hervatten`: niet bezet, sleutel vrij, open, geen sluiting, besteltijd van bakkerij én klant, capaciteit; dezelfde toets als een nieuwe eerste dag na een ritmewissel), nooit later dan de geplande dag. Wat de pauze al annuleerde komt niet terug (die dagen zijn bezet). Hervat op een vaste bestelling die niet gepauzeerd is geeft 400. Geen "Order verschijnt op"-kolom (de zeven-dagen-offset).

Tijdlijn (wekelijkse afspraak, afhaal elke vrijdag, aanmaak zeven dagen vooraf, pauze tot en met vrijdag 27 jun):

```
 vr 20 jun   vr 27 jun   vr 4 jul   vr 11 jul
 afhaal      afhaal      afhaal     afhaal
   |           |           |          |
   v           v           v          v
 [normaal]  [X in pauze] [eerste na pauze]
            geannuleerd   next_run_date
            (geen mail)   aangemaakt 27 jun (7 dagen vooraf)
                          + 1 pauze-bevestiging naar klant
```

Pauze tot en met 27 jun: de afhaal van 27 jun valt in de pauze en vervalt (de al-klaargezette order wordt geannuleerd zonder mail); de eerste afhaal ná de pauze is 4 jul, en die order wordt gewoon zeven dagen ervoor (27 jun) aangemaakt zodat de productietijd intact blijft.

## Template-architectuur (in transitie sinds COMMIT_4)

Tot COMMIT_3 was de template de bestaande `OrderSchedule.template_order`-FK naar `orders.Order`. Een prima v1-oplossing, maar templates en orders zijn semantisch verschillend: prijzen op een order zijn een snapshot, opties zijn historie. Voor klant-edit van recurring schedules (fase 4 in PLAN_ORDER_WIJZIGING) hebben we dedicated template-modellen nodig.

Sinds COMMIT_4 bestaan `ScheduleTemplate` (kop) en `ScheduleTemplateLine` (regel) naast de bestaande FK. Geen koppeling nog: data-migratie in COMMIT_5, dual-write in COMMIT_6, read-overzet in COMMIT_7, deprecation van oude FK in COMMIT_8 (additief, geen DROP). Externe code blijft tot fase 4 via `OrderSchedule.template_order` reizen.

**Migratie-historie**:

- `0003_scheduletemplate_*` (COMMIT_4) - schema: nieuwe tabellen voor ScheduleTemplate + ScheduleTemplateLine.
- `0004_backfill_schedule_templates` (COMMIT_5) - schema + data: voegt `legacy_schedule_id` toe aan ScheduleTemplate en kopieert via `recurring_orders/_backfill_schedule_templates.py::run()` voor elke `OrderSchedule` een ScheduleTemplate plus lines met `selected_options`-snapshot. Idempotent (skipt schedules met bekend `legacy_schedule_id`). Skipt non-pickup-schedules en schedules met `pickup_location IS NULL`. Lege `payment_method` valt terug op `"on_account"`. Backwards verwijdert alleen records met `legacy_schedule_id IS NOT NULL` zodat handmatig aangemaakte templates ongemoeid blijven.
- `0005_orderschedule_template_fk` (COMMIT_6) - schema + data: voegt `OrderSchedule.template` FK (nullable PROTECT) + index `rec_sched_template_idx` toe en koppelt bestaande schedules aan de in COMMIT_5 aangemaakte template via `legacy_schedule_id`. Backwards zet alle FKs weer op NULL.

Het `legacy_schedule_id`-veld is een tijdelijk migratie-spoor. Wordt verwijderd in een latere commit zodra de oude `template_order`-FK is uitgefaseerd (na COMMIT_8 of in een follow-up plan).

**Dual-write fase (COMMIT_6 t/m 7)**:

Achter feature-flag `RECURRING_TEMPLATE_DUAL_WRITE` (default `False` in productie, `True` in test-settings) schrijft `recurring_orders/services/create.py::create_schedule` bij elke nieuwe schedule ook een `ScheduleTemplate` aan en koppelt aan `OrderSchedule.template`. Reads gaan tot COMMIT_7 nog door de oude `template_order`-FK.

Rolback: zet de flag uit. Nieuwe schedules krijgen geen template-FK. Bestaande schedules blijven werken via de oude FK. De toggle is veilig in elke richting.

**Services-directory-split (COMMIT_6)**: `recurring_orders/services.py` is opgesplitst naar `recurring_orders/services/` directory: `create.py` (create/update/pause/resume/stop + business rules), `generate.py` (cron-pad), `template_edit.py` (placeholder fase 4), `audit.py` (placeholder COMMIT_11). Re-exports via `services/__init__.py` houden externe imports werkend.

**Read-overzet (COMMIT_7)**: alle reads in `recurring_orders/` en de shop-views gaan nu door `OrderSchedule.template` (ScheduleTemplate). `_build_line_inputs` neemt nu een `ScheduleTemplate` als argument; `shop_recurring_orders` prefetcht `template__lines__product`. Schedules zonder template krijgen in `generate_due_order` een log-warning en `return None` (cron skipt). In de mijn-herhalingen-UI verschijnt zo'n schedule met een warning-card "Deze afspraak kan niet worden geladen, neem contact met ons op". Backwards-compatible: de oude `template_order`-FK blijft tot COMMIT_8 staan, maar wordt niet meer gelezen.

**`verify_template_consistency`-command (COMMIT_7)**: management-command die per schedule de oude `template_order.lines` met de nieuwe `template.lines` vergelijkt op `(product_id, quantity, selected_options)`. Output: `OK: N` plus `ERROR: N` per divergentie. Exit 0 bij OK, 1 bij errors. Optioneel `--tenant <slug>` voor beperking. Gebruik vóór COMMIT_8 (deprecate) om zeker te zijn dat oude en nieuwe FK consistent zijn:

```
docker exec <web-container> python manage.py verify_template_consistency
```

**Deprecation `OrderSchedule.template_order` (COMMIT_8)**: het veld is sinds 2026-05-15 deprecated maar bewust **niet weggehaald**:

- **Schema**: `null=True, blank=True` (migratie 0006). Bestaande waarden blijven gevuld voor audit-vangnet (6+ maanden).
- **Writes**: `create_schedule` vult `template_order` nog WEL in voor backward-compat met de unique-constraint `unique_active_schedule_per_template_per_customer` en de UI-display "Op basis van bestelling X". Definitieve NULL-write valt buiten dit plan-scope.
- **Reads**: niet meer gebruikt voor logica (alle `*.lines`-lookups gaan via `template`-FK). UI- en backoffice-display gebruiken `template_order.order_number` puur ter informatie.
- **Helper-flag uit**: de `RECURRING_TEMPLATE_DUAL_WRITE`-feature-flag is verwijderd. `_ensure_schedule_template_link` wordt altijd aangeroepen bij `create_schedule`, geen optioneel pad meer.
- **Admin**: `template_order`-veld is read-only.
- **Cleanup-pad**: definitieve `DROP COLUMN`, constraint-vervanging en UI-aanpassing vereisen een apart plan (na 6+ maanden audit-periode).

**Fase 1A is hiermee afgerond**: template-architectuur is omgekat, oude FK is gemarkeerd als audit-only.

## Woorden voor de klant

Eén woordenset in schermen en mails (PLAN_HERHAALBESTELLING_BEGRIJPELIJK, vault
[[klant-bewerkt-de-bestelling-niet-de-afspraak]]). Klanten denken in "mijn brood van zaterdag", niet
in een afspraak.

| Wat | Klant leest |
|---|---|
| De afspraak (`OrderSchedule`) | je vaste bestelling |
| Eén levering (een `Order` uit de vaste bestelling, of een geplande datum) | je bestelling van {dag datum}, bijv. "je bestelling van za 10 okt" |
| Afhalen of bezorgen | levering (nooit "afhaal" als het ook bezorging kan zijn) |

Het ritme heet "Elke zaterdag", "Elke dinsdag en zaterdag" of "Elke maandag, woensdag en vrijdag"
(`mandate_overview._ritme_label`; in de klaar-mail kleingeschreven via `vaste_bestelling_klaar.ritme_tekst`).

Nooit in klantcopy: "run", "herhaling", "afspraak", "automatische bestelling". Backoffice en code
mogen die woorden houden.

### Mail "Je bestelling van ... staat klaar"

Als de generator een bestelling uit de vaste bestelling maakt, krijgt de klant de mail
`auto_recurring_order_created` (template `emails/auto_recurring_order_created.html`, context
`notifications/context/vaste_bestelling_klaar.py`). Onderwerp "Je bestelling van za 10 okt staat
klaar", ordernummer, "Iets erbij of eraf kan tot vr 9 okt 12:00." (zelfde deadline als de schermen;
weg als er geen grens is of hij al voorbij is), "Dit is één keer uit je vaste bestelling, elke
zaterdag.", knop "Bekijk deze bestelling" (order_edit van die order) en klein "Je vaste bestelling
beheren".

### Mail "Je vaste bestelling is gestopt"

Elke stop (klant of bakker, `create.stop_schedule`, in één transactie met het annuleren) zet na commit één mail
`recurring_schedule_stopped` in de queue (idempotency-key per vaste bestelling; context
`notifications/context/vaste_bestelling_gestopt.py`). Hij noemt per bestelling die nog komt "Je
bestelling van do 8 okt gaat nog door (nummer)." (gelezen bij verzenden uit
`levering.klaarstaande_links`). Een ingetrokken aanvraag (wachtte op bevestiging) krijgt alleen de
bestaande intrekmail.

### Factuurritme in mails

Mails noemen het echte factuurritme van het klantaccount (`CustomerAccount.invoice_frequency`) via
`notifications/context/factuurritme.py::factuurritme`: "1x per week", "1x per twee weken" of "1x per
maand". Handmatig, onbekend of op rekening zonder account: de zin valt weg (nooit een verzonnen
ritme). Incasso: altijd "1x per maand", omdat het incasso-pad het account bij de bevestiging op
maandelijks zet (ook als het nu nog een ander ritme heeft). Gebruikt in de aangemaakt-, machtigings-, activatie- en orderbevestigingsmail.
Pauzemail en de knoppen in de klantmails gebruiken "je vaste bestelling" (niet "herhaling" of
"automatische bestelling").

### Statuslabel voor de klant

De klant ziet niet het bakkerswoord (`Order.display_status`, "In behandeling") maar wat hij nog kan
doen. Eén functie: `shop/services/klant_status.py::klant_statuslabel`, gebruikt op Mijn bestellingen
(`_order_card.html` via `orders/services/account_orders_overview.py`), in de bevestigingskaart van
Mijn herhalingen (`levering_preview.order_kaart`) en op de publieke orderstatus-pagina
(`OrderStatusSerializer.status_label`). Backoffice en mails blijven ongemoeid.

Een bestelling uit de vaste bestelling krijgt op Mijn bestellingen het chipje "Vaste bestelling" en
geen knop "Herhaal automatisch" (`OrderCardData.uit_vaste_bestelling`, via de reverse OneToOne
`schedule_link`; de oude test op `order.schedule_link_id` was altijd leeg).

| Stand | Klant ziet |
|---|---|
| pending | Wacht op betaling |
| processing, vóór wijzig-deadline | Besteld, wijzigen kan tot {vr 9 okt 12:00} |
| processing, op of na de deadline | Ligt vast |
| processing, geen deadline bekend (geen cutoff-tijd of leverdag) | Besteld |
| ready_pickup / ready_shipping | Klaar om op te halen / Klaar voor bezorging |
| completed | Opgehaald (afhalen) / Bezorgd (bezorgen) |
| gepland (nog geen order) | Gepland (`klant_status.GEPLAND`) |
| cancelled / refunded / failed | Geannuleerd / Terugbetaald / Betaling mislukt |

De deadline is `recurring_orders/services/levering.py::wijzigen_tot_voor`: de strengste van de
bakkerij-cutoff en de klant-cutoff (prijscategorie, account) op de afhaal- of bezorgdag. Fail-closed:
zonder grens nooit een verzonnen datum.

Dezelfde grens bepaalt ook of de klant mag wijzigen, op elke plek: order_edit (`shop/views/order_edit.py`),
de knop op Mijn bestellingen (`account_orders_overview`, via `levering_te_wijzigen`), het verzet-signaal
in Mijn herhalingen (`movable`) en de klant-API (`orders/api/order_edit_views.py`, deur
`_na_deadline` + vangnet `orders/services/klant_deadline.py::ensure_klant_deadline` in `update_pickup_date`/
`update_pickup_location` voor klant-acties). Het regels-pad heeft alleen de deur: een
Mollie-bijbetaling past de regels pas na betaling toe en mag dan niet alsnog weigeren.

## Gesloten dagen in de agenda

PLAN_LEVERING_ANDERE_DAG COMMIT_1 (1 dec 2026). Een ritmedag die op een blokkerende sluiting valt
(`Announcement` met `blocks_orders`, actief; lege locatielijst = alle afhaalpunten, bezorgen telt
alleen tenantbrede) staat op Mijn bestellingen niet meer als gewone levering. De eerste gesloten
ritmedag van een sluiting wordt één gedempte rij `soort="gesloten"` met `dicht_tot` (laatste dichte
dag; aansluitende sluitingen tellen als één blok) en de tekst "Bakkerij dicht t/m <dag>". Volgende
ritmedagen in dezelfde sluiting vallen weg en tellen niet mee voor `PER_AFSPRAAK`. Gesloten gaat
voor pauze, uitzondering en overgeslagen. Geen lade (verzetten volgt in COMMIT_5); de sluitingstekst
(`body`) komt niet in beeld, want die kan een interne notitie zijn.

Bron: `announcements.services.blocking_periods_for` (één query per agenda, geen horizon) en
`einde_dicht`, dezelfde locatieregel als `blocked_dates_for`. Het generatorgedrag verandert niet:
`closure_shift` schuift de afspraak nog steeds zelf voorbij de sluiting. Omdat de cron dat al
vóór de sluiting doet, telt de agenda vanaf de eerste ritmedag na vandaag (niet vanaf
`next_run_date`); een bestelling die door de sluiting vervallen is (`closure_cancel`) staat als
"gesloten", niet als "overgeslagen"; en de lus springt in één keer over een sluiting heen
(`first_run_after`), zodat ook een lange sluiting bij een dagelijks ritme leveringen erna toont. Een dichte dag vóór `next_run_date` telt
alleen als de reeks toen al liep (`start_date`) en het ritme vanaf die dag precies op
`next_run_date` uitkomt; een verzette (bezette) dichte dag laat de rest van de sluiting zien.
Bekende grens: na een weekdagwissel ziet de agenda een dichte dag op de nieuwe weekdag ook als
ritmedag, omdat de geschiedenis van het ritme niet is opgeslagen. Dichte dagen vóór `next_run_date` komen uit een
eigen voorronde (`_dicht_voor_begin`) die alleen draait als er tussen vandaag en
`next_run_date` een sluiting valt; zo maakt een reeks die ver vooruit begint het rijenbudget niet
op. Loopt die sluiting door over `next_run_date`, dan gaat de gewone lus pas ná de sluiting
verder: één rij per sluiting. Geannuleerde bestellingen worden per bestelling op sluiting getoetst
(`_vervallen_dagen`): vervalt een (verzette) bestelling omdat haar afhaaldag dicht ging, dan staat
er "gesloten" op die afhaaldag en wordt haar ritmedag niet als overgeslagen of gepland getoond. Aanleiding: een vaste
klant zag za 26 dec en de zaterdagen in januari als gewone levering terwijl de bakkerij dicht was.

## Uitzondering per datum

Fase B van PLAN_HERHAALBESTELLING_BEGRIJPELIJK: de klant kan één latere levering anders maken of
overslaan, ook als die bestelling nog niet gemaakt is ("alleen za 17 okt"). Opslag in
`recurring_orders/models/exception.py::ScheduleRunException`:

- Eén per (vaste bestelling, leverdatum) (`unique_run_exception_per_schedule_date`); index op
  (tenant, datum).
- `soort`: `overslaan` (geen regels) of `afwijkend` (regels in het formaat van
  `ScheduleTemplateLine`: `product_id`, `quantity` 1 tot 999, `selected_options`, `custom_text`).
  Geen prijs: die komt bij het genereren uit `pricing.services`.
- `clean` toetst soort, regels en dat elk product bij dezelfde tenant hoort; `save` weigert
  fail-closed een vaste bestelling van een andere tenant.
- Verdwijnt mee met de vaste bestelling (CASCADE). Admin: alleen lezen.

Nog geen lezer: de generator (COMMIT_13), de scope-service (COMMIT_16) en de read-side
(COMMIT_18) gaan hem gebruiken.

### Wat de generator met een uitzondering doet

`generate_due_order` roept na het "dag al gedekt"-vangnet `levering_maken.maak_levering` aan; die vraagt
`regels_voor` (COMMIT_13):

- **Overslaan**: geen order, `next_run_date` schuift door, open extra's blijven staan.
- **Afwijkend**: de afwijkende regels in plaats van de vaste, extra's erbovenop. Past het niet
  helemaal (besluit 3a): wat de gewone vaste bestelling al had gaat altijd mee (een vermindering
  past altijd), wat de klant eenmalig extra vroeg stuk voor stuk zolang het past
  (`services/generate_uitzondering.wat_past`, verkennen in savepoints, rem `MAX_POGINGEN` 20).
  Wat afviel staat op de uitzondering in `niet_ingepland` (`[{product_id, gevraagd, ingepland}]`),
  met `toegepast_op_order`. De klant hoort het in de gewone "staat klaar"-mail (één mail per order):
  onderwerp "..., maar niet alles paste" en de uitleg "Op za 31 okt konden we 2 van je 4x Croissant
  niet meer inplannen, de bakkerij zit vol. Je bestelling is nu ... Wil je iets anders? Kies het tot
  ..." (`notifications/context/niet_ingepland.py`); de knop gaat naar die bestelling. De bakker krijgt
  één melding `recurring_niet_ingepland_bakker` op het meldadres (idempotency per order; zonder
  meldadres niets). Paste er helemaal niets, dan is er geen order en dus geen mail (alleen een log).
- Afwijkend zonder bestelbare regels geldt als overgeslagen, nooit een lege order.
- Sluitingsdag gaat voor: `closure_shift.shift_past_closure` ruimt een uitzondering op de gesloten
  dag op (`vervalt_door_sluiting`); noemen in de mail volgt in COMMIT_15.

### Alleen deze levering anders (scope)

`recurring_orders/services/levering_scope.wijzig_alleen_deze(schedule, datum, actie=...)` (COMMIT_16a),
vakterm recurrence edit scope. Acties: `regels` (andere producten voor die ene levering),
`overslaan` en `gewoon` ("Toch mijn gewone bestelling"). Onder een grendel (vaste bestelling, dan
bestelling):

- **Klaarstaande bestelling**: die bestelling verandert, de vaste bestelling niet. Regels via
  `levering_wijzig.breng_regels_naar_stand` (extra's blijven, opties en tekst mee), overslaan =
  annuleren zonder per-order-mail zoals Sla over, gewoon = terug naar de vaste regels van die dag.
  Ligt vast, al betaald of online te betalen: `LeveringVastError`.
- **Geplande datum** (nog geen bestelling): een `ScheduleRunException`. Alleen op de reeks, na vandaag
  en binnen de besteltijd van de klant (anders `GeenLeveringError` of `DateNotBookableError`). Regels
  door de deur van een eenmalige extra (assortiment, leverbaar, prijs, opties, tekst) en de volledige
  capaciteit op die dag (met de open extra's als die met die run meegaan).
- **Andere dag** (`actie="datum"` met `nieuwe_datum`, `services/levering_datum.py`, PLAN_LEVERING_ANDERE_DAG
  COMMIT_3). Een klaarstaande bestelling verhuist via `update_pickup_date`. De nieuwe dag moet open zijn
  (een extra open dag mag), buiten de pauze vallen, nog te bestellen zijn voor deze klant en vrij zijn:
  geen andere levering van deze vaste bestelling, ook geen geplande. Anders `NieuweDagError`.
  Een geplande levering wordt nu al gemaakt (`maak_levering`, alles of niets, met de staat-klaar-mail);
  de link houdt de ritmedag bezet, zodat de cron daar niets maakt. De ritmedag mag dicht zijn, ook als
  `closure_shift` er al voorbij schoof. Een open extra gaat alleen mee als hij bij die ritmedag hoorde.
  Was het de volgende keer, dan schuift `next_run_date` meteen door. Een tweede klik geeft dezelfde
  bestelling; een vervallen bestelling van die ritmedag is niet te verzetten.
- Vaste bestelling loopt niet: `InactiveScheduleError`. Logt `recurring_levering_alleen_deze`
  (scope, datum, soort, actie).

**Deze en alle volgende** (`wijzig_deze_en_volgende`, COMMIT_16b): vanaf die datum geldt de nieuwe
bestelling. Eerdere leveringen blijven zoals ze waren: een geplande krijgt een uitzondering met de
huidige regels, een klaarstaande wordt niet aangeraakt. Eén vaste dag: de gedeelde regels
veranderen. Meerdere vaste dagen (besluit 3a): alleen de set van die weekdag
(`template_regels.nieuwe_regels(weekday=...)`; de eerste keer gekopieerd uit de gedeelde regels).
Klaarstaande bestellingen op of na de datum gaan mee als ze nog te wijzigen zijn, anders blijven ze
staan (`VolgendeUitkomst.blijft_staan`). Zelfde deur als "alleen deze"; logt
`recurring_schedule_changed` en stuurt de bestaande wijzigmail.

**API** (COMMIT_17): `POST /api/order-schedules/<id>/levering/` (eigen actie naast `wijzig/`, dat over
de vaste bestelling als geheel blijft gaan), `IsAuthenticated` + `EigenaarOfMedewerker`. Invoer
`LeveringWijzigSerializer`: `run_date` en `scope` (`alleen_deze` | `deze_en_volgende`) allebei
verplicht, `actie` (`regels` | `overslaan` | `gewoon`, standaard `regels`), `lines` zoals bij
`wijzig/`. Overslaan en terugzetten alleen bij `alleen_deze`. Weigeringen van de service: nette 400
met klanttekst (`veld`), een vaste bestelling die niet loopt: 409. Andermans vaste bestelling: 404.
`actie="datum"` (PLAN_LEVERING_ANDERE_DAG COMMIT_4) vraagt `nieuwe_datum`: alleen bij `alleen_deze`, na
vandaag en niet gelijk aan `run_date`; bij een andere actie mag hij er niet bij. Een weigering om de
nieuwe dag (`NieuweDagError`) geeft 400 met `veld: "nieuwe_datum"`, een om de levering zelf
`veld: "run_date"`. Het antwoord noemt `nieuwe_datum`. Tests: `tests_levering_scope_api.LeveringAndereDagApiTests`.
De lade op Mijn bestellingen (COMMIT_5) krijgt uit `shop/views/agenda.lade_data` de knop "Andere dag",
het datumvenster (morgen t/m 90 dagen) en de zinnen met `%(dag)s`, `%(oud)s` en `%(weekdag)s`, die de lade
met de gekozen datum in de paginataal vult. Een dichte dag opent meteen op de datumkeuze; een dichte
dag in de pauze of met een door de sluiting vervallen bestelling heeft geen lade. "Voortaan" alleen bij
wekelijks of tweewekelijks, voor de eerstvolgende geplande levering terwijl er niets klaarstaat: dan
`POST wijzig/` met `pickup_date` en loopt het ritme vanaf de nieuwe dag door. Staat er al iets klaar,
dan alleen "deze keer" (verzetten zou die bestelling kunnen meenemen).
De "staat klaar"-mail van een verzette levering (COMMIT_6) zegt "Deze levering komt in plaats van
%(dag)s." met de ritmedag uit de link (`notifications/context/vaste_bestelling_klaar._in_plaats_van`).
Zie ook `docs/features/vaste-bestelling-zelf-regelen.md` (Eén levering naar een andere dag).

### Uitzondering vervalt netjes

Een uitzondering vervalt nooit stil (COMMIT_15). `services/uitzondering_opruimen.ruim_uitzonderingen_op`
draait in dezelfde transactie na `update_next_run_date`, `update_frequency`, `pause_schedule` en
`shift_past_closure`: een niet-toegepaste uitzondering vóór de volgende levering, binnen de pauze
of niet op de reeks verdwijnt, net als een weekdag-set van een dag die niet meer in het ritme zit
(vaste weekdagen: buiten het masker; (twee)wekelijks: een andere dag). Wat nog op de reeks valt en
wat al op een order is toegepast blijft. Genoemd: in de wijzigflow als verandering
`uitzondering_vervallen` (wijzigmail-rij "Eenmalige aanpassing ... vervalt" en de melding na
opslaan), in de pauzemail en in de sluitingsmail ("Je eenmalige aanpassing voor za 17 okt vervalt,
want die dag is geen levering meer.", `notifications/context/uitzondering_vervallen.py`).

### Overgeslagen telt nergens als "volgende"

`next_run_date` mag op een overgeslagen datum staan (de generator schuift er pas voorbij als hij die
dag bereikt; de agenda toont hem tot dan als "overgeslagen"). Alles wat "de volgende levering"
noemt gaat daarom via `services/overgeslagen.py` (COMMIT_18): `volgende_niet_overgeslagen`, de
property `OrderSchedule.volgende_levering`, en daardoor `levering._levering_uit` (kaart),
`extra_gaat_mee_met` (een extra gaat naar de eerste levering die doorgaat), Sla over (nooit dubbel
overslaan), de pauze-preview, `schedule_run_label` en de backoffice (overzicht, paneel,
klantdetail). Lijsten halen de overgeslagen dagen in één query (`zet_overgeslagen`, of uit een
`prefetch_related("run_exceptions")`); per kaart geen query. Het paneel en het klantdetail tonen de
komende uitzonderingen ("do 15 okt: overgeslagen", "do 22 okt: alleen deze keer anders (4x ...)",
`bakker_overzicht.uitzonderingen`). `first_confirmable_run_date` blijft bewust zoals hij is: een
vaste bestelling die op bevestiging wacht kan geen uitzondering hebben.

### De agenda van de klant (komende leveringen)

`shop/services/agenda.komende_leveringen(klant, tenant)` (COMMIT_19) geeft alle komende leveringen
op datum, voor de agenda op Mijn bestellingen (pagina in COMMIT_21). Soorten: `los` (gewone
bestelling), `klaarstaand` / `vast` (uit de vaste bestelling, nog te wijzigen of niet), `gepland`,
`afwijkend` (eenmalig anders), `overgeslagen` (uitzondering, of een geannuleerde levering) en
`gepauzeerd` (ritmedag in een lopende pauze). Per vaste bestelling vier leveringen (klaarstaande
tellen mee). Losse en vaste levering op dezelfde dag zijn twee rijen. Deadline: strengste van
bakkerij en klant; statuslabel via `klant_statuslabel(..., wijzigen_tot=...)`. Querytelling hangt
niet af van het aantal leveringen (prefetch van regels, uitzonderingen en komende links; besteltijd
één keer; productnamen van uitzonderingen in één query).

### Eén pagina: Mijn bestellingen is de agenda (COMMIT_21)

`account/bestellingen/` toont **Komend** (orderkaarten en geplande leveringen op datum, via
`shop/views/agenda.komend`), daaronder **Je vaste bestelling** (het blok van de vroegere pagina
Mijn herhalingen, includes `_vaste_bestelling_lijst.html` en `_vaste_bestelling_modals.html` in een
eigen `recurringList()`-root, anker `#vaste-bestelling`) en **Eerder**. Een geplande rij
(`_agenda_rij.html`) zegt wanneer het bestelnummer volgt: leverdag min
`recurring_order_advance_days`, dezelfde drempel als `generate_recurring_orders`. Het blok staat er
zodra de klant een vaste bestelling heeft (rekening, incasso of gast), los van het rekening-vinkje.
`account/mijn-herhalingen/` is een vaste 301 naar `account/bestellingen/#vaste-bestelling` (links in
al verstuurde mails blijven werken); het menu-item Mijn herhalingen is weg. Querybudget van de
pagina: gemeten 72 vóór, 77 na (`accounts/tests_bestellingen_groepen.py`, grens 81).

### De lade: alleen deze of ook alle volgende (COMMIT_22)

"Bekijken / wijzigen" op een geplande rij opent één lade voor de pagina
(`_levering_lade.html`, `static/js/webshop/levering_lade.js`). Data per rij uit
`shop/views/agenda.lade_data` als `json_script`: ritmedag, regels met product, opties en tekst,
en alle zinnen als hele zin. Aantallen met stappers van 44px, Sla deze over, bij "eenmalig anders"
ook Toch mijn gewone bestelling, bij een overgeslagen dag Toch leveren. De scope-vraag is een
radiogroep (`fieldset`/`legend`): bij een week-ritme "alle volgende zaterdagen", bij meerdere
weekdagen alleen die weekdag ("Je dinsdagen blijven zoals ze zijn"), anders "alle volgende
leveringen". Opslaan gaat naar `POST /api/order-schedules/<id>/levering/` (COMMIT_17); de server
toetst alles. Een product dat op die dag niet te krijgen is (eigen besteltijd, geen prijs) of
een klaarstaande bestelling die het niet toelaat geeft een 400 met uitleg (`veld: lines`), die de
lade toont. Na opslaan herlaadt de pagina met een melding in `role="status"` (sessionStorage,
fail-safe). Ook een klaarstaande bestelling uit de vaste bestelling (nog te wijzigen, niet
online betaald) opent dezelfde lade, met "Meer wijzigen (dag, afhaalpunt)" naar de gewone
wijzigpagina. Losse bestellingen, vastliggende en online betaalde houden de wijzigpagina; die zegt
bij een bestelling uit de vaste bestelling: "Dit geldt alleen voor je bestelling van za 10 okt."
met een link naar het blok. De lade heeft de productkiezer van het bewerkpaneel
(`_add_product_mixin.js`, modal buiten het paneel vanwege de transform).

Paste niet alles (mockup 8a/8b): de orderkaart toont dezelfde uitleg als de mail; de lade zegt
"Croissant is vol op za 31 okt. Van de rest kun je nog iets kiezen.", de + van het volle product
staat uit, er is geen scope-vraag, wel Toch mijn gewone bestelling, en de footer zegt "Kiezen kan
tot ...". Kiest de klant zelf, dan is de vraag beantwoord (`niet_ingepland` leeg) en verdwijnt de
uitleg.

### Maillinks via één helper (COMMIT_23)

Alle klantmails linken via `notifications/context/shop_links.py`: `vaste_bestelling_url` (knop
"Bekijk je vaste bestelling", naar `account/bestellingen/#vaste-bestelling`) en `bestelling_url`
(knop "Bekijk deze bestelling", naar de pagina van die bestelling). Host altijd van de tenant;
zonder shop-domein geen knop. De knoppen "Bekijk Mijn herhalingen" en "Naar mijn herhalingen"
heten nu "Bekijk je vaste bestelling" en "Naar je vaste bestelling"; oude links in al verstuurde
mails komen via de 301 op dezelfde plek uit.

### Sla over onthoudt de dag (tripwire F, 4 okt)

Sla over op een levering zonder bestelling (`skip_next_run`) schrijft een
`ScheduleRunException(soort=overslaan)` op die dag en laat `next_run_date` staan, net als
"Sla deze over" in de lade. Generator, agenda en `volgende_levering` slaan die dag over; de
generator stapt er in één run overheen en maakt de week erna in de volgende run (elk kwartier).
Hervatten (`ritme_start.eerste_dag_na_hervatten`) telt overgeslagen dagen als bezet, zodat pauze
plus Hervat een overgeslagen levering niet terugbrengt. Een overgeslagen dag binnen een pauze blijft
staan (de opruimstap laat hem stil liggen), dus ook Sla over, dan pauzeren, dan Hervat houdt hem
overgeslagen. De generator zet `afgehandeld_op` op een uitzondering die hij zonder bestelling
passeert; de opruimstap meldt alleen open keuzes op toekomstige dagen als "vervalt" (mail, toast),
voorbije gaan stil weg. Valt een sluiting op een dag die de klant al oversloeg, dan schuift de cron niets
door en mailt niemand: de generator passeert de dag; het doorschuiven bij een sluiting kiest nooit
een overgeslagen dag als nieuwe dag. Lezers die "de volgende keer" tonen gebruiken `volgende_levering`, nooit de kale
`next_run_date`: de backoffice-wijzigmodal (`wijzig_formulier.volgende_keer`), de datumkiezer
op de kaart (`currentNextRunDate`), de toast na opslaan (API-veld `volgende_levering`) en de
oude waarde in de wijzigmail (`eerste_levering`). Een klaarstaande bestelling overslaan
loopt ongewijzigd via `sla_klaarstaande_over`.

### Deze en alle volgende: de randen (koude blik Fase B)

- Op de gekozen dag zelf geldt de nieuwe vaste bestelling: een open uitzondering daar (eenmalig
  anders of overgeslagen) vervalt.
- Eerdere geplande leveringen houden hun oude regels als uitzondering met `behoud=True`: in de
  agenda "Gepland" (niet "alleen deze keer anders"), bij de bakker "blijft op de oude bestelling".
  Wijzigt de klant later de hele vaste bestelling (kaart), dan wijken die dagen en de weekdag-sets:
  de wijziging geldt dan overal, zonder "vervalt"-melding. Eenmalige keuzes van de klant blijven.
- De wijzigmail zegt "Dit geldt vanaf ...", bij één weekdag "alleen voor je vrijdagen", noemt per
  klaarstaande bestelling of hij is meegegaan of vastlag, en welke eerdere leveringen blijven. Bij
  één weekdag toont de kaart in de mail de regels van die dag.
- Heeft elke dag van het ritme een eigen set, dan toont de kaart per dag wat er komt en begint
  wijzigen bij de set van de volgende levering; kaart én backoffice-modal zeggen vooraf dat opslaan
  voor al je dagen geldt.
- Mails noemen als "vervalt" alleen een eigen eenmalige keuze (eenmalig anders); een overgeslagen
  dag die geen levering meer is, of een vastgezette `behoud`-dag, gaat stil weg (opruimen en
  sluiting).
- Klaarstaand in de lade: alleen het vaste deel gaat heen en weer; eenmalige extra's staan er los
  bij ("Eenmalig erbij: 1x Croissant.") en tellen nooit dubbel. Eén rekensom voor API en lade
  (`levering_scope.vaste_deel_snapshot`), in de agenda uit de prefetch (geen query per
  bestelling). De productkiezer kan een vol product niet ophogen.
- Heeft elke dag een set, dan wordt de set van de volgende levering het geheel vóór een datum- of
  ritmewissel in dezelfde opslag; de waarschuwing noemt alleen de sets die echt vervallen. Ook de
  wijzigmail en toast noemen een overgeslagen dag die wegvalt niet als "vervalt".

### De eerste dag moet kunnen (E2E Fase B, 5 okt)

`recurring_orders/services/eerste_dag.py`: `create_schedule` (via `_validate_schedule_inputs`)
weigert fail-closed een eerste dag (en bij vaste weekdagen elke weekdag) waarop het afhaalpunt dicht
is (`PickupLocation.is_open_on`) of een product uit de bestelling niet te krijgen is
(`Product.is_available_on`), met een hele zin als melding. "Herhaal automatisch" op de
wijzigpagina begint bij `voorstel_eerste_dag`: liefst dezelfde weekdag als de bestelling, anders de
eerste dag die kan (was: morgen, ook als de winkel dicht was). De lade weigert kiezen op een dag dat
het afhaalpunt dicht is; overslaan mag. Aanleiding: E2E op de feature-server maakte een vaste
bestelling op dinsdag bij een winkel die op dinsdag dicht is, met een product voor vr/za. In de checkout zit
dezelfde toets aan de buitendeur (`api/serializers/webshop_order._validate_recurring_eerste_dag`,
nette 400 vóór de betaling) en in het vangnet `save_checkout_intent`. Schuift een late betaling
de start naar een dag die niet kan, dan begint de afspraak op de eerste haalbare ritmedag
(`checkout_activation._haalbare_start`, ook bij de gast-klik in `guest_activation._start_schedule`),
zodat een betaalde wens nooit stil verloren gaat. Kan er binnen het ritme geen enkele dag meer (product uit, afhaalpunt op die
weekdag dicht), dan wordt de wens afgewezen (`reject_checkout_intent`) en krijgt de bakker één mail
`recurring_start_mislukt_bakker` ("Vaste bestelling kon niet starten", met klant, bestelnummer en
reden; `notifications/context/start_mislukt.py`). De betaalde bestelling zelf gaat door; de bakker
belt de klant (keuze van de productowner 5 okt, 1a). Bij de gast-klik bestaat de afspraak al: daar alleen een log
en de oude startdatum. Op de bevestigingspagina leest de klant dan "Je vaste bestelling kon niet starten.
Je bestelling is betaald en gaat gewoon door. De bakkerij neemt contact met je op ..."
(`confirmation_recurring_niet_gestart`), niet "De betaling is niet afgerond" (dat blijft voor een
mislukte betaling). Bij incasso van een ingelogde klant: de webhook van de eerste betaling maakt de
machtiging geldig maar meldt de bakker niet meer "betaalt voortaan automatisch"; dat doet de
checkoutwens pas als de vaste bestelling echt loopt (`checkout_activation._create_schedule_from_intent`).
Wordt de wens afgewezen, dan trekt hij na commit de machtiging van deze checkout in
(`revoke_checkout_mandate_zonder_herhaling`, eerst bij Mollie), behalve als er een andere lopende
of wachtende incasso-herhaling van de klant op leunt; de bakkersmail zegt wat er met de machtiging
gebeurde. Ook elke andere weigering bij het aanmaken (bijvoorbeeld incasso even niet klaar) wordt
zichtbaar afgewezen met die reden in de bakkersmail, zonder de machtiging in te trekken (kan
tijdelijk zijn); niets blijft stil op pending. De melding "betaalt voortaan automatisch" komt alleen
voor een machtiging uit déze checkout, niet voor een al lopende eigen machtiging.
`update_schedule` toetst niet (de bron is dan niet meer de huidige afspraak). Eén pure kern:
`eerste_dag.fout_eerste_dag_bij`.

### Welke regels gelden op een datum

`recurring_orders/services/regels_voor.py::regels_voor(schedule, run_date)` is de enige bron, in
deze volgorde: een uitzondering op die datum (`afwijkend` geeft zijn regels, `overslaan` geen),
dan de regels voor die weekdag (`ScheduleTemplateLine.weekday`, 0 = maandag tot 6 = zondag;
geweigerd daarbuiten door validator en CheckConstraint), dan de gedeelde regels (`weekday` leeg).
Een weekdag-set telt pas als er voor die dag minstens één regel is. Regels uit een uitzondering
komen terug als `UitzonderingRegel` met dezelfde attributen als een template-regel (`pk` leeg).
Twee hulpfuncties ernaast, allebei zonder eigen query (filteren in Python, dus prefetch blijft
werken): `vaste_regels_voor(regels, datum)` (weekdag-set of gedeeld, zonder uitzondering) en
`alleen_gedeeld(regels)` (de vaste bestelling als geheel). Regel: wie over één levering gaat
(generator, volgende levering) leest per datum; wie over de afspraak gaat (kaart, wijzigformulier,
bewerken) leest alleen de gedeelde regels, zodat het gewone wijzigpad een weekdag-set nooit stil
overschrijft. De strengste-besteltijd-toets (`first_confirmable_run_date`) kijkt bewust naar alle
regels. Per datum: `generate._build_line_inputs`, `template_edit._validate_recurring_capacity`,
`extra_lines._requested_lines_with_extra` (de run waar de extra aan hangt) en
`mandate_confirm._line_inputs` (eerste bestelling). Het geheel: `build_schedule_overview`,
`wijzig_formulier` en de kaart (`regels_voor.geheel_bron`: de gedeelde regels, of de set van de
volgende levering als elke dag een eigen set heeft). Het bewerken zelf
(`template_regels.regels_snapshot`/`nieuwe_regels`) raakt de gedeelde regels; daarna wijken de
weekdag-sets en `behoud`-dagen (`vaste_bestelling_wijzig._geheel_vervangt_dagsets`), nooit stil:
klant en bakker zien vooraf `regels_voor.dagsets_hint` en de mail noemt "Aparte bestelling op
vrijdag: vervalt, dit geldt nu voor al je dagen". Een klaarstaande bestelling op een dag met een
eigen set rekent het verschil vanaf die set. Bewust alle regels: `first_confirmable_run_date`,
`products/services/bestelbaar.staat_los_in_afspraak` en `verify_template_consistency`.

## Waar de code leeft

Alle nieuwe code in een eigen Django app `recurring_orders/`. Geen wijzigingen aan bestaande `orders/`, `notifications/services.py`, of API-godfiles.

- `recurring_orders/models/` -> directory met re-exports via `__init__.py`. Submodules:
  - `models/schedule.py`: `OrderSchedule` (de afspraak: frequentie, klant, template-order, status) en `ScheduleOrderLink` (logboek-tabel die per run-datum koppelt aan de gegenereerde bestelling). De link-tabel laat ons later per schedule de gegenereerde bestellingen tonen en een "Herhaling"-badge op orderrijen renderen zonder Order zelf aan te raken.
  - `models/template.py`: `ScheduleTemplate` (kop: tenant, customer, pickup_location, payment_method, notes) en `ScheduleTemplateLine` (regel: product, quantity, selected_options-snapshot). Geen `unit_price` op de line - `Product` blijft source of truth via `pricing.services.resolve_price()`. Cross-tenant `customer` afgevangen door `ScheduleTemplate.clean()`.
  - Externe imports `from recurring_orders.models import X` blijven werken via de re-exports.
  - `models/extra.py`: `ScheduleExtraLine`, eenmalig iets extra's bij de eerstvolgende run. Zie `docs/features/vaste-bestelling-eenmalig-toevoegen.md`.
- `recurring_orders/services.py` -> `create_schedule`, `update_schedule`, `pause_schedule`, `resume_schedule`, `stop_schedule`, `generate_due_order`. Eigenaar van alle schrijf-operaties. Dwingt business rules fail-closed af zodat callers die de Serializer-laag overslaan (management commands, shell, toekomstige code) ook niet door de regels heen kunnen breken.
- `recurring_orders/services/template_edit.py` -> klant-edit van de template (regels, locatie, ritme, eerstvolgende afhaal). De dagcap-check zit in `_validate_capacity_for_lines(lines, on_date, tenant)` op losse `(product, aantal)`-regels; `_validate_recurring_capacity(template, ...)` is daar een dunne schil omheen, zodat de eenmalige extra's dezelfde check gebruiken.
- `recurring_orders/services/levering_maken.py` -> `maak_levering(schedule, run_date, leverdag)`: de bestelstap van de generator. `run_date` bepaalt regels, idempotency-sleutel en link; `leverdag` de afhaal- of bezorgdatum. Een tweede aanroep voor dezelfde `run_date` geeft de bestaande bestelling terug (`nieuw=False`). `met_extras=False` laat open extra's staan. De "staat klaar"-mail is `generate.plan_klaar_mail`. Schuift `next_run_date` niet door, mailt niet en toetst niet of `leverdag` open is: dat doet de aanroeper. De generator geeft twee keer dezelfde dag mee (PLAN_LEVERING_ANDERE_DAG COMMIT_2).
- `recurring_orders/services/order_link.py` -> welke dagen een herhaling gedekt heeft (`dag_is_gedekt`, `bezette_dagen`, `afhaaldag`) plus de voordeur tegen een tweede levering op dezelfde dag (`andere_levering_op`, `dubbele_levering_melding`). Gedeeld door cron, extra-belofte, Mijn herhalingen en `update_pickup_date`.
- `recurring_orders/schedule_helpers.py` -> pure date-functies: `calculate_next_run_date`, `is_tenant_on_vacation(...)`. Geen DB.
- `recurring_orders/management/commands/generate_recurring_orders.py` -> cron-command (elk uur op :04), `--dry-run` en `--tenant <slug>` flags. Vakantie-check per tenant (skip alle schedules + eenmalige notificatie). NL-feestdagen worden NIET automatisch overgeslagen - de bakker bepaalt zelf via openingsdagen en vacation_mode.
- `notifications/context/recurring_orders.py` -> `build_auto_recurring_order_created_context(order, schedule)` plus `build_tenant_vacation_skip_notice_context(tenant, skipped_count)`. Apart van `order_lifecycle.py` zodat we de godfile (`notifications/services.py`) niet aanraken.
- `notifications/email_queue/_renderers.py` -> renderers `render_auto_recurring_order_created` en `render_tenant_vacation_skip_notice` geregistreerd in `MAIL_TYPE_REGISTRY`. Cron callt `enqueue(...)` met juiste mail_type, Celery worker rendert en stuurt. De herhaal-familie eromheen (`recurring_schedule_created`, `recurring_mandate_*`, `recurring_closure_shifted`, `recurring_extra_added`) staat in `_renderers_recurring.py` en wordt in `email_queue/tasks.py` geregistreerd.
- `templates/emails/auto_recurring_order_created.html` plus `.txt` -> klant-mail stijl-extends `base_email.html`, hergebruikt `_pickup_block`, `_customer_details`, `_order_card`, `_contact_block` components.
- `templates/emails/tenant_vacation_skip_notice.html` plus `.txt` -> tenant-mail bij vakantie-skip. Eigen minimale template (geen brandkit-styling want het is interne notificatie).
- `scripts/crontab` -> regel `4 * * * * /app/scripts/run_cron_command.sh generate_recurring_orders >> /app/logs/cron.log 2>&1` (elk uur op :04; takenlijst `core/planning.py`).
- `recurring_orders/serializers.py` -> `OrderScheduleSerializer` (ModelSerializer) plus `OrderSchedulePauseSerializer`. Validate-methoden per veld plus cross-field `validate(attrs)` met allows_on_account-check (ADR-0002 regel 2 laag 1: input). Draagt ook de read-only velden `extra_lines`, `extra_amount` en `extra_gaat_mee_met` voor de eenmalige extra's; de prijsbepalende klantgegevens worden per klant één keer opgehaald en hergebruikt, zodat de lijst niet per kaart opnieuw rekent.
- `recurring_orders/serializers_extra.py` -> `ExtraLineCreateSerializer` (invoer: product binnen de tenant en actief, aantal 1 t/m 20) en `ExtraLineReadSerializer` (uitvoer voor de kaart). Zie `docs/features/vaste-bestelling-eenmalig-toevoegen.md`.
- `recurring_orders/views.py` -> `OrderScheduleViewSet(ExtraLineActionsMixin, MandateActionsMixin, ModelViewSet)` met `permission_classes = [IsAuthenticated]`. Staff (TenantStaff is_active=True of superuser) zien alle tenant-schedules, klanten alleen eigen via `get_customer_account`. Custom `@action` pause/resume/stop; de acties voor betaalwijze en voor de eenmalige extra's staan in eigen modules (`views_mandate.py`, `views_extra.py`) zodat `views.py` niet meegroeit (ADR-0007).
- `recurring_orders/urls.py` -> `DefaultRouter` met `basename="order-schedules"`.
- `bakery_backoffice/urls.py` -> top-level include `path("api/order-schedules/", include("recurring_orders.urls"))` plus `path("herhalingen/", recurring_overview, name="recurring-overview")` voor de backoffice overzichtspagina.
- `recurring_orders/views.py::recurring_overview` -> backoffice overzichtspagina `/herhalingen/` met server-side list en filter actief/inclusief gestopt. `schedule_quickview` in hetzelfde bestand levert het detailpaneel van één afspraak als HTML-fragment; beide views delen `_schedule_queryset()` en `_schedule_row()`, zodat rij en paneel dezelfde gegevens tonen. Zie de sectie "Het overzicht en het detailpaneel".
- `templates/recurring_orders/partials/_quickview.html` en `_schedule_actions.html` -> de paneel-inhoud en de actieknoppen (één partial voor kebab-menu en knoppenbalk, gevoed door `schedule_actions()`).
- `templates/recurring_orders/overview.html` -> de lijst in de rij-opbouw van de bestellingenlijst (`static/css/backoffice/orders-cards.css`), met het zijpaneel en de modals voor betaalwijze en pauze. Een openstaande eenmalige extra is een chip "+" op de rij met de inhoud als tooltip (`+ eenmalig: 1x Rozijnenbrood`), zodat de bakker het ziet vóór hij bakt; de klantkaart toont dat bewust niet. De productregels staan niet meer op de pagina maar in het paneel. Sidebar-link in `templates/base.html` onder "Mijn dag". Zie de sectie "Het overzicht en het detailpaneel".
- `static/js/recurring-list.js` -> `recurringOverview()`, een uitbreiding van `recurringList()` met het zijpaneel: haalt het fragment op, zet de focus op de sluitknop en bij sluiten terug op de rij, Escape sluit.
- `templates/recurring_orders/_schedule_lines_preview.html` -> hergebruikbare partial die `schedule.template_order.lines` toont (aantal, productnaam, stuksprijs, totaal, opmerking). Read-only; wijzigen volgt later via aparte detail-pagina.
- `shop/views/recurring.py` -> `vaste_bestelling_context(account, tenant)` voor het blok "Je vaste bestelling" op Mijn bestellingen (het blok staat er zodra de klant een vaste bestelling heeft); `shop_recurring_orders` is de vaste 301 van `/account/mijn-herhalingen/` naar `/account/bestellingen/#vaste-bestelling` (COMMIT_21).
- `shop/views/agenda.py` + `shop/services/agenda.py` -> de agenda Komend (`komend`, `komende_leveringen`) en de lade-data (`lade_data`); templates `_agenda_rij.html` en `_levering_lade.html`, JS `static/js/webshop/levering_lade.js` (COMMIT_19-22).
- `shop/templates/shop/account/_vaste_bestelling_lijst.html` + `_vaste_bestelling_modals.html` -> de kaarten van de vaste bestelling (Alpine-modal voor pause-datum, de knop "Eenmalig toevoegen" met het blok "Volgende keer extra (eenmalig)"), ingesloten in `bestellingen.html` (was `herhalingen.html`, weg sinds COMMIT_21). CSS in `static/css/shop-vaste-bestelling.css`. De productkiezer is de gedeelde partial `templates/webshop/_add_product_modal.html`, die optionele include-variabelen kent (`add_modal_title`, `add_modal_intro`, `add_modal_close_label`, `add_modal_hide_trigger`).
- `static/js/webshop/recurring_extra.js` -> `recurringExtra(scheduleId)`: de kiezer in eenmalig-modus, die per klik meteen de API aanroept. Deelt de fetch-helpers met `recurring.js` via `window.recurringApiCall` en `window.recurringFormatError`.
- `static/js/webshop/recurring.js` -> twee Alpine-componenten: `recurringList()` voor pauze/stop in het blok "Je vaste bestelling", `recurringCreate(orderId, customerId, redirectUrl, startVoorstel)` voor de "Herhaal automatisch" modal (begint bij de eerste dag die kan, `eerste_dag.voorstel_eerste_dag`). Safari 14 baseline: geen `crypto.randomUUID()`, `Array.at()`, `structuredClone()`, `Object.hasOwn()`.
- `accounts/context_processors.py` -> `customer_account` context-processor zodat `customer_account` globaal beschikbaar is in webshop-templates voor de menu-link conditional.
- `shop/templates/shop/account/bestellingen.html` -> de agenda (Komend / Je vaste bestelling / Eerder), conditional "Herhaal automatisch" knop per order-rij en het label "Vaste bestelling". Geen apart menu-item Mijn herhalingen meer (weg uit account-nav, `gegevens.html`, `instellingen.html`, `order_edit.html` en het mobiele menu in `templates/webshop/base.html`, COMMIT_21).
- `customers/views/detail.py::customer_detail` -> context-uitbreiding met `recurring_schedules` queryset (actieve schedules voor de customer, tenant-scoped).
- `templates/customers/_partials/_recurring.html` (op de klantkaart, tab Bestellingen) -> card "Herhaal-afspraken" met tabel van actieve schedules (frequentie, volgende run, betaling, "Klaar voor de bakkerij" met een link per klaarstaande bestelling uit `bakker_overzicht`, status, eigenaar; tot 30 sep 2026 linkte die kolom naar de oude startbestelling `template_order`). De vaste inhoud staat er altijd open onder de rij via dezelfde `_schedule_lines_preview.html` (per herhaling `bakker_overzicht`, zelfde bron als het paneel); een klant heeft meestal één of twee afspraken, dus geen uitklap en geen paneel. Orderhistorie-tabel toont `.badge--recurring` "Herhaling" naast de status voor orders met `schedule_link`.
- `orders/views/order_list_api.py` -> serialiseert `is_recurring` plus `recurring_label` (formaat: "Wekelijks - volgende 22-05-2026") zodat de Alpine order-list de badge kan tonen naast de status.
- `orders/views/quickview.py` -> levert `recurring_label` context-key door, zichtbaar in quickview-header.
- `static/css/main.css` -> `.badge--recurring` utility-class (paars `#6b4e9e`) gebruikt door order-list, customer-detail order-tabel, en order-quickview.
- `templates/orders/order_detail.html` -> knop "Automatisch herhalen" in page-header met inline Alpine modal (hergebruikt `recurringCreate(orderId, customerId)` uit `static/js/webshop/recurring.js`). Geen aparte thin wrapper nodig: dezelfde component werkt in beide contexten omdat het contract-gebaseerd is.

Feature is na commit 6 volledig opgeleverd. Plan: `docs/plans/PLAN_HERHAALDE_BESTELLINGEN.md`.

### Endpoint-overzicht (na commit 4)

- `GET /api/order-schedules/` - lijst (klanten zien eigen, staff zien alle tenant-schedules)
- `POST /api/order-schedules/` - create (klant moet `allows_on_account=True` + eigen customer; staff mag voor elke klant)
- `GET /api/order-schedules/<id>/` - retrieve (404 bij andere tenant of andere klant)
- `PATCH /api/order-schedules/<id>/` - update via `update_schedule` service
- `DELETE /api/order-schedules/<id>/` - destroy
- `POST /api/order-schedules/<id>/pause/` - body `{"until_date": "YYYY-MM-DD"}`, moet in toekomst. Pauzeren op afhaaldatum "tot en met until_date": schuift `next_run_date` door naar de eerste geplande afhaal ná until_date, annuleert de al-aangemaakte venster-orders (afhaal <= until_date) die nog vóór hun cutoff vallen, zonder per-order annuleringsmail, en stuurt de klant één pauze-bevestiging (`auto_recurring_paused`). `paused_until` blijft als interne marker voor de cron-gate + audit (niet getoond in de UI). Audit-log `kind='window_pause'`. Hele operatie in één transactie.
- `POST /api/order-schedules/<id>/skip-next-run/` - geen body. Schuift precies één afhaal door via `first_run_after` en annuleert de al-aangemaakte order voor de overgeslagen afhaal als die nog vóór de cutoff valt (zit hij in de pipeline, dan blijft hij staan). Stuurt dezelfde pauze-bevestiging met de nieuwe afhaaldatum. Audit-action `next_run_date_changed` (zet geen `paused_until` meer).
- `GET /api/order-schedules/<id>/pause-preview/?until_date=YYYY-MM-DD` - read-only preview (geen mutatie) van de eerste afhaal ná een gekozen pauze-tot-datum, via dezelfde `first_run_after`-engine als de echte pauze (single-source). Retourneert `{"resume_date", "resume_date_display"}`. Permission `OwnsScheduleOrTenantStaff`. De pauze-modal toont hiermee "Eerste afhaal weer op ..." vóór bevestigen.
- `POST /api/order-schedules/<id>/resume/` - clear paused_until. Blijft bestaan voor de API/klant-app, maar wordt niet meer vanuit de backoffice-UI aangeroepen (eerder terug = "volgende pickup verplaatsen", nu via `wijzig/` met `pickup_date`).
- `POST /api/order-schedules/<id>/stop/` - `is_active=False` (soft-delete). Ruimt ook de open eenmalige extra's op (`remove_extra_lines_for_stop`, activity-log `recurring_extra_removed` met reden `stopped`); verbruikte extra's blijven staan als historiek.
- `POST /api/order-schedules/<id>/extra-lines/` - body `{"product_id": N, "quantity": M}`. Zet een product één keer klaar voor de eerstvolgende afhaal (201 met product, aantal en bedrag). Permission `OwnsScheduleOrTenantStaff`. 400 bij onbekend of inactief product, aantal buiten 1 t/m 20, of een volle dagcap; 409 als de afspraak gestopt is of op bevestiging wacht.
- `DELETE /api/order-schedules/<id>/extra-lines/<extra_id>/` - haalt een open extra weg (204). De regel wordt binnen het schedule uit de URL gezocht: andermans of een al verbruikte extra is 404.
- Tot 3 okt 2026 had elk onderdeel een eigen endpoint (`template-lines`, `next-run`, `template-location`, `frequency`, COMMIT_20-22); die zijn weg (404) sinds PLAN_HERHALING_WIJZIGEN_BAKKER COMMIT_11, ook om het rol-gat te dichten (elke actieve medewerker, ook kassa, mocht ze aanroepen). De regels erachter gelden ongewijzigd via dezelfde services in `wijzig/`: regels zonder `unit_price` (prijs server-side), audit `template_lines_changed` op `ScheduleTemplate`; volgende keer niet in het verleden, locatie open op die dag, capaciteit past, audit `next_run_date_changed` (met `requested_date`); afhaalpunt alleen uit de eigen bakkerij en niet tijdelijk, niet op een bezorgafspraak, audit `template_location_changed`; ritme met cross-field-validatie (`specific_weekdays` vereist een mask die overlapt met de open dagen van het afhaalpunt, `custom_interval` 1 tot 365 dagen), audit `frequency_changed`.
  **Staat de eerstvolgende levering al als bestelling klaar, dan verhuist die mee** (`update_pickup_date`, dus met sluiting-, cap- en cutoff-check; de datum-gewijzigd-mail gaat via `transaction.on_commit`) en schuift `ScheduleOrderLink.run_date` mee. Zonder dat meeverhuizen blijft de oude bestelling naast de nieuwe staan en krijgt de klant twee leveringen in een week (Korenschoof 5 sep 2026: za 12 en zo 13 sep; eerder 1 jul 2026).

  **Welke levering de klant bedoelt, bepaalt de afstand** (`verhuist_mee`): ligt de gekozen dag dichter bij een bestelling die al klaarstaat dan bij de eerstvolgende geplande keer, dan bedoelt hij die bestelling. Dat verving een model dat met ritme-periodes werkte en in drie reviewrondes telkens op dezelfde plek stukliep: het ankerde de periode op de vroegste van twee datums, wat alleen klopt als die datum op het ritme-raster ligt. Bij een afspraak op alleen zaterdag en een klant die donderdag koos, rekende het een te korte periode en miste het de bestelling volledig; bij een maandelijkse afspraak verhuisde het juist een bestelling mee die had moeten blijven staan. Afstand kent dat onderscheid niet, werkt voor elke frequentie, en het paneel kan dezelfde afweging maken zonder ritme-kennis in de browser (`pendingRunForSelectedDate` in `recurring_edit.js`), zodat scherm en server niet uit elkaar lopen.

  **Waar de afspraak daarna wijst** (`_eerste_vrije_run`) kent twee strengheden. Leidde het systeem de datum af, omdat er een bestelling meeverhuisde of juist bleef staan, dan mag hij niet vlak naast een bestaande levering landen: "vlak naast" is minder dan een HALVE stap van het ritme, gemeten op de kandidaat. Een hele stap is te streng, want de afstand naar achteren en de stap naar voren zijn niet gelijk zodra het ritme ongelijke stappen kent: bij maandelijks kostte dat een klant stil zijn julilevering (de maand na de kandidaat is soms een dag langer dan die ervoor), en bij een afspraak op alleen maandag een hele week na een eenmalige verzetting naar dinsdag. Wees de klant de dag zelf aan, dan telt zijn keuze en weren we alleen een exacte botsing: op zo'n dag maakt de cron geen bestelling. Sinds 21 sep 2026 schuift hij dan door naar de volgende keer (`_advance_past` in `generate.py`), behalve zolang de eerste incassobetaling loopt. Dat geldt voor een dag met een link of een verzette bestelling. Een dag die alleen nog de idempotency-sleutel van een weggehaalde bestelling draagt, ziet de cron niet als gedekt: daar botst hij nog steeds elke run op de sleutel. Daarom blijft `verbruikt` hier nodig. Verder doorschuiven zou hem stil een hele periode kosten; dat was de fout die een ritmewijziging naar maandelijks een maand liet overslaan. `update_frequency` hanteert diezelfde exacte-botsing-regel.

  **De dag die een verhuisde bestelling verliet telt als bezet**, ook al staat er niets meer. De order houdt namelijk de idempotency-sleutel die op die dag is gebouwd (`recurring-<schedule>-<datum>`, met een unique constraint op `(tenant, idempotency_key)`). Landt de afspraak er alsnog op, dan botst `generate_due_order` elke run op die sleutel zonder `next_run_date` te verhogen, en dat blijft in de logs hangen zonder dat de bakker het ziet. Via het incassopad, dat in `mandate_confirm` een andere sleutel gebruikt, ontstaat er juist wel een tweede bestelling met een tweede incasso.

  **Verzetten buiten Mijn herhalingen laat de link op de ritmedag staan** (21 sep 2026). Backoffice, balie en de webshop-wijzigpagina lopen via `update_pickup_date` en raken de link niet. De ritmedag blijft zo bezet: daar hangt de idempotency-sleutel van de bestelling aan. De levering ligt op de datum van de bestelling zelf. Welke dagen daarmee gedekt zijn, staat op één plek: `recurring_orders/services/order_link.py`. `dag_is_gedekt` vraagt of er op een dag een link staat, of een levende bestelling van deze afspraak die daarheen verzet is. De cron en de extra-belofte (`extra_gaat_mee_met`) stellen allebei die vraag, zodat de mail en de bestelling niet uit elkaar lopen. `bezette_dagen` geeft per link de ritmedag plus de echte afhaaldag, en dat gebruiken `_eerste_vrije_run` en `update_frequency`. `afhaaldag` is de maat voor `dichtstbijzijnde_afhaal`, `verhuist_mee` en het paneel in Mijn herhalingen. Beslissing van de productowner: een bestelling die op een andere ritmedag landt, dekt die dag, dus de klant krijgt één levering. De cron maakt daar niets meer. Staat de bestelling van die dag al klaar, dan weigert de voordeur het verzetten: `andere_levering_op` en `dubbele_levering_melding`, in de klant-serializer, in `OrderDetailEditForm` en fail-closed in `update_pickup_date`. Een klaargezette eenmalige extra schuift in dat geval mee naar de volgende run, net als bij Sla over en Pauzeer (beslissing 1 in `vaste-bestelling-eenmalig-toevoegen.md`). Een eerste versie liet de link meeverhuizen. De koude blik liet zien dat de verlaten ritmedag dan vrijkwam: een ritmewijziging kon daarna op die dag landen, met een botsing op de sleutel of, bij het incassopad, een tweede bestelling. Daarom is dat teruggedraaid.

  Is de bestelling niet meer te wijzigen (cutoff voorbij, in productie, lopende bijbetaling), dan blijft hij staan en verzet alleen de afspraak; het antwoord noemt hem in `stuck_order`, een meeverhuisde in `moved_order`, en het paneel zet zijn bevestiging daarop, want tussen openen en opslaan kan de cutoff verstrijken. Annuleren gebeurt hier nooit: dat zou een al betaalde bestelling zonder terugbetaling wegnemen.

  Verder: vervallen bestellingen (`VERVALLEN_ORDER_STATUSSEN`, gedeeld met het leespad in `shop/views/recurring.py`) tellen niet als levering, want een `ScheduleOrderLink` wordt nergens opgeruimd en een sluiting laat er een staan. De nieuwe dag krijgt dezelfde boekbaarheidstoets als het gewone wijzigpad (`is_pickup_date_available`, dus ook sluitingen en besteltijd; weigering = `DateNotBookableError`, 400). Bezorgafspraken lezen `fulfilment_date` en niet `pickup_date`, dat daar altijd None is.

- `POST /api/order-schedules/<id>/wijzig/` - body (alles optioneel) `{"lines": [{"product_id", "quantity", "selected_option_ids"?, "custom_text"?}], "pickup_location_id": N, "ritme": {"frequency", "weekday_mask", "interval_days"}, "pickup_date": "YYYY-MM-DD", "klaarstaande_order": "..."}` (PLAN_HERHALING_WIJZIGEN_BAKKER). Eén transactie via `wijzig_vaste_bestelling` (zie hieronder). Permissie `EigenaarOfMedewerker`: de klant op zijn eigen afspraak, of een medewerker vanaf employee (kassa 403, ook via de API; beslissing 1a, 2 okt 2026). Afhaalpunt alleen uit de eigen bakkerij (anders 400 op `pickup_location_id`), minimaal één product. 409 bij inactieve afspraak of als de klaarstaande bestelling veranderde; 400 van de service met `{"detail", "veld"}` zodat de modal de melding bij het juiste veld zet. Antwoord: de afspraak plus `veranderingen` (`[{"onderdeel", "oud", "nieuw"}]`), `klaarstaande`, `moved_order`, `stuck_order`. Mail: de klant krijgt bij zijn eigen opslag altijd één mail "Je vaste bestelling is aangepast"; een medewerker kiest met `mail_klant` (zie `docs/features/mail-communicatiesysteem.md`). Code: `views_wijzig.py`, `serializers_wijzig.py`, `permissions.py`.

### Wijzigen in één keer

**Na de koude blik van 3 okt 2026.** (1) Elke bestaande regel draagt `line_id`; de server koppelt precies die regel (`template_regels.koppel`), een regel zonder id is dan nieuw en kaal. Zonder enig `line_id` (oude aanroepers) blijft per product op volgorde gelden. (2) De service wijzigt eerst de vaste afspraak en zet daarna afhaalpunt én regels in één savepoint op de klaarstaande bestelling die bij de start klaarstond (`klaarstaande_wijzig.pas_wijziging_toe_op_klaarstaande`): kan hij één van beide niet dragen, dan blijft hij helemaal zoals hij was en zeggen modal, klant-toast en mail dat. (3) "Volgende keer" in uitkomst en mail is de echte eerstvolgende levering voor en na; blijft een bestelling op zijn dag terwijl de afspraak opschuift, dan heet het "De keer daarna". (4) De klaarstaande bestelling wordt vastgelegd vóór een ritmewissel, en een meegestuurde datum wordt vergeleken met de stand ná het ritme (de modal stuurt bij een ritmewissel altijd de datum uit het veld mee). (5) Een klaarstaande regel met andere opties dan de vaste telt mee bij de vaste regel van dat product (`levering_wijzig._eigenaar`), zodat er geen dubbel aantal bijkomt (test `tests_services_klaarstaande_afwijkend.py`). (6) De modal rekent met hetzelfde aantal als hij opslaat (leeg of 0 wordt 1) en blokkeert een ongeldig ritme. **Ronde 2 (3 okt):** een datum gaat alleen mee als hij anders is dan de volgende keer die op het scherm stond (de modal stuurt hem bij een ritmewissel niet meer vanzelf mee en zegt dan dat de bakkerij hem opnieuw uitrekent); "volgende keer" in de mail is de vroegste echte levering, klaarstaand of gepland (`eerste_levering`); eenmalige extra's worden ook afgetrokken als een vaste regel met optie een kale orderregel overneemt; en via `wijzig/` koppelt de server altijd op `line_id` (`regels_op_id`), ook als geen enkele regel een id draagt. Tests: `tests_services_wijzig_koude_blik.py`.

**Ritmewissel (keuze van de productowner 3 okt, na koude blik ronde 3).** Een bestelling die al klaarstaat blijft altijd op zijn dag; het nieuwe ritme begint daarna (`services/ritme_start.py`, aangeroepen door `update_frequency`, dus voor klant en bakker). Kiest de bakker of klant een dag, dan is dat de eerste keer: na de laatste bezette dag van wat klaarstaat (leverdag én ritmedag), bij vaste weekdagen op een gekozen weekdag, en het afhaalpunt open; anders een 400 bij het ritme. Zonder keuze: met iets klaar de eerste dag in het nieuwe ritme gerekend vanaf de laatste bezette dag (wekelijks naar tweewekelijks met #K op vrijdag 8 mei geeft vrijdag 22 mei); zonder iets klaar blijft de geplande volgende keer als die in het ritme past. Altijd een dag waarop het afhaalpunt open is. Vroeger rekende dit vanaf vandaag: de weekdag van vandaag, soms een week weg of twee leveringen in één week. Bij een ritmewissel is er dus geen verzetstap meer; de modal en Mijn herhalingen zeggen dat de klaarstaande bestelling blijft. De mail zegt het ook ("blijft gewoon staan. Het nieuwe ritme begint daarna."). Een nieuw afhaalpunt wordt getoetst op de dag die in dezelfde wijziging gekozen wordt (`update_template_location(op_datum=...)`), en bij een ritmewissel doet `update_frequency` de open-dag-check tegen het nieuwe punt. Na koude blik ronde 4: een eerste dag valt nooit in een pauze (de cron pakt een afspraak alleen op als `paused_until <= next_run_date`, anders stond hij voorgoed stil; ook het gewone datumpad weigert nu een dag in de pauze), is geen dag waarop al een (ook overgeslagen) bestelling van deze afspraak hoorde, en doorstaat dezelfde toetsen als een gewone datumwijziging (open, sluiting, besteltijd, capaciteit). "Wat klaarstaat" kijkt naar de echte leverdag (`levering.klaarstaande_links`), dus ook een verzette bestelling met een voorbije ritmedag telt mee. Bij een ritmewissel telt een meegestuurde dag altijd als keuze voor de eerste keer; de modal stuurt hem alleen als de bakker het datumveld aanraakte. De mail noemt alle bestellingen die gewoon doorgaan en zegt dat het nieuwe ritme na de laatste begint. Ronde 5: de "nu bestelbaar"-toets (besteltijd, sluitingen) geldt alleen binnen 90 dagen, zoals het bestelvenster zelf, anders weigerde een ritmewissel na een lange pauze elke dag; en het nieuwe ritme begint nooit op een dag waarvoor al een bestelling met die idempotency-sleutel bestaat (een verzette bestelling houdt de sleutel van zijn oude ritmedag, vault `verzetten-in-mijn-herhalingen-maakt-verlaten-ritmedag-vrij`; voor het gewone datumpad staat dat nog open). Tests: `tests_services_ritme_start.py`.

Wijzig in Mijn herhalingen (`static/js/webshop/recurring_edit.js`, `saveAll`) stuurt sinds COMMIT_06 één `POST /api/order-schedules/<id>/wijzig/` met alleen de gewijzigde onderdelen (`wijzigPayload`), in plaats van vier losse calls waarvan bij een fout de eerdere bleven staan. Geen `mail_klant` in de payload: voor de klant stuurt de server altijd de mail "Je vaste bestelling is aangepast". De bewerkstand toont de opties en tekst van een vaste regel als grijze regel onder de naam (`extra` in `edit_initial_lines`, `shop/views/recurring.py`); Wijzig stuurt per regel product, aantal en het `line_id` van de bestaande regel; de server houdt opties en tekst vast. Browser-test: `tests-browser/unit/recurring-edit-saveall.spec.js`. Sinds de E2E van 3 okt noemt de kaart de opties en tekst onder de productnaam, en rekent de bewerkstand met de stukprijs mét optie- en teksttoeslag (regeltotaal van de kaart gedeeld door het aantal), zodat het bedrag in de bewerkstand gelijk is aan de kaart. In de backoffice-modal noemt de mail-keuze regels met maat en opties ("test1 klein (gesneden)"), en is het nieuwe afhaalpunt dicht op de dag van de klaarstaande bestelling, dan belooft hij niet "Geldt ook voor" maar zegt hij dat die bestelling blijft zoals hij was; de server geeft dan de reden "{punt} is op {dag} dicht of vol".

`wijzig_vaste_bestelling` (`recurring_orders/services/vaste_bestelling_wijzig.py`) wijzigt afhaalpunt, ritme, volgende keer en regels in één transactie, in die volgorde (zoals de klant-UI ze los stuurde). Wat `None` is blijft onaangeraakt; een waarde gelijk aan de huidige telt niet als verandering. Faalt een stap (dag dicht, product niet leverbaar, locatie van een andere bakkerij), dan rolt alles terug: geen half opgeslagen wijziging meer. De klaarstaande bestelling houdt zijn eigen savepoint (kan hij het niet dragen, dan blijft hij staan en geldt de wijziging vanaf de keer erna). De datumstap draait met `update_next_run_date(mail=False)`: geen losse datum-mail, de aanroeper plant één mail over de hele wijziging. Uitkomst `WijzigUitkomst`: lijst `Verandering(onderdeel, oud, nieuw)` met onderdelen `afhaalpunt`, `ritme`, `volgende_keer`, `regels`, plus wat er met de klaarstaande bestelling gebeurde. Logt `recurring_schedule_changed` (target `order_schedule`, `changes = {"onderdelen": [...], "door": "klant"|"medewerker"}`) alleen als er iets veranderde. Een ander afhaalpunt zonder nieuwe volgende keer wordt getoetst op de geplande volgende keer; is het daar dicht, dan weigert hij met "{punt} is op {dag} dicht. Kies ook een nieuwe volgende keer waarop dit afhaalpunt open is." (3 okt 2026; eerder "gesloten op deze dag (2026-10-09)" zonder wat te doen).

### Belangrijke ontwerp-keuzes

- **`next_run_date` semantiek**: de pickup-dag die de klant verwacht. Order krijgt `pickup_date = schedule.next_run_date` direct, geen offset. Cron-filter is `next_run_date <= today + tenant.recurring_order_advance_days` (default 7) zodat orders een week voor pickup verschijnen - tijd om te wijzigen of annuleren voor de cutoff. Instelbaar in Bestelproces-instellingen (1-30 dagen). **Nooit in het verleden**: `generate_due_order` schuift een afhaaldatum die al voorbij is eerst door naar de eerstvolgende afhaal vanaf vandaag (`_shift_stale_run_date`) en slaat die run over. Geen inhaalorders voor gemiste dagen; een gepasseerde afhaal is verlopen. De grens is "voor vandaag", dus een afspraak op vandaag genereert gewoon. Zonder deze guard maakte elke achterstand (cron down, container uit, data-ingreep) orders met een afhaaldatum in het verleden: `create_order` toetst de besteltijd alleen voor producten met een eigen ondergrens.
- **Idempotency dubbel beveiligd**: UUID5 `idempotency_key` op Order (DB-constraint blokkeert dubbele insert) PLUS `ScheduleOrderLink` unique constraint op `(schedule, run_date)` als 2e vangnet. Pre-check via `ScheduleOrderLink.objects.filter().exists()` voor de generatie, skip als al gebeurd; `next_run_date` schuift dan door naar de volgende keer.
- **Email exclusief via queue**: `enqueue(mail_type="auto_recurring_order_created", ...)`. Geen parallel-pad in `notifications/services.py` of `accounts/services.py`. Test in `tests_command.py::test_no_parallel_mail_via_django_backend` bewijst dat `mail.outbox` leeg blijft.
- **on_commit**: `enqueue` wordt aangeroepen via `transaction.on_commit(...)` zodat de mail pas verstuurt nadat order + link + schedule-update consistent gecommit zijn. Bij rollback geen mail-zonder-order.
- **Geen interne bestelling als sjabloon**: `_validate_schedule_inputs` (`recurring_orders/services/create.py`) weigert een `template_order` die een interne bestelling voor een eigen verkooppunt is (`INTERN_NIET_HERHALEN`), ook via de API. De bestelpagina toont "Automatisch herhalen" bij zo'n bestelling niet; het voorstel voor volgende week (`docs/features/eigen-verkooppunten.md`) neemt die rol over.
- **Fulfilment**: alleen `pickup` in v1. Delivery en counter worden in `generate_due_order` overgeslagen met log-event (follow-up als blijkt dat klanten dat nodig hebben).
- **Vakantiemodus**: tenant in actieve vakantieperiode (`vacation_mode=True AND vacation_start <= today <= vacation_end`) slaat hele cron-run over voor die tenant. Eenmalige notificatie naar `tenant.notification_email` via queue, idempotency-key `vacation-skip:{tenant_id}:{vacation_start.isoformat()}` voorkomt herhaalde mails binnen dezelfde periode. Klanten ontvangen wel bericht zodra hun eigen afhaaldatum door een sluiting opschuift: mailtype `recurring_closure_shifted`, een keer per verschuiving, met de nieuwe datum en de tekst uit het sluitingsbericht als die voor klanten zichtbaar is. Zie `docs/features/sluitingen-en-meldingen.md`.
- **NL feestdagen**: NIET automatisch geskipt. Aanname dat "bakkerij dicht op NL-feestdag" klopte niet (bakkers werken juist hard rond Pasen/Kerst). Bakker bepaalt zelf via openingsdagen en `vacation_mode` wanneer er geen orders gegenereerd worden.
- **Permission-model API**: `permission_classes = [IsAuthenticated]` op de ViewSet, geen global DEFAULT_PERMISSION_CLASSES (CLAUDE.md Deploy safety regel 2). `get_queryset` filtert tenant-scope plus user-scope (staff = TenantStaff is_active=True of superuser; klant = via `accounts.utils.get_customer_account`). Cross-tenant lekt 404, niet 403.
- **Created_by_tenant server-side**: `Serializer.create` zet `created_by_tenant` op basis van staff-status van request.user. Client kan dit veld in POST-body niet beïnvloeden (read-only). Klant-rol vereist `allows_on_account=True` plus mag alleen eigen customer gebruiken (afgedwongen in Serializer.validate, service als 2e laag).
- **Observability op schedule-mutaties**: `resume_schedule`/`stop_schedule` schrijven een `log_activity` (`action="recurring_schedule_resumed"` / `"recurring_schedule_stopped"`, `target_type="order_schedule"`) via de gedeelde helper `_log_schedule_activity`, zodat pauze/hervat/stop in het support-snapshot en de klant-timeline landen. De helper slikt log-fouten (mag de mutatie nooit blokkeren). De view geeft `actor_user=request.user` door. `pause_schedule`/`skip_next_run` audit'en daarnaast naar `core.AuditLog` (`log_schedule_paused`).

## Hoe je het test

```
python manage.py test recurring_orders --keepdb -v0
```

Test-namen:
- `tests_model.OrderScheduleModelTests` - velddefinities, defaults, unique constraint, indexen
- `tests_model.ScheduleOrderLinkModelTests` - link-tabel, unique constraint, reverse-relation op Order
- `tests_model.TenantIsolationTests` - via `TwoTenantTestCase`, schedules lekken niet tussen tenants
- `tests_service.CreateScheduleHappyPathTests` plus `CreateScheduleValidationTests` plus `CreateScheduleCrossTenantTests` - business rules
- `tests_service.PauseResumeStopTests` - state-transities
- `tests_schedule_helpers.*` - 22 tests voor alle frequency-types en edge cases
- `tests_command.GenerateDueOrderHappyPathTests` - service-laag end-to-end (order + link + schedule update + enqueue)
- `tests_services_order_link.VerzetteHerhaalbestellingTests` - verzette bestelling: link blijft op de ritmedag, ritmedag en afhaaldag allebei gedekt, geen tweede bestelling, ritmewijziging landt niet op de verlaten dag
- `tests_services_order_link.DubbeleLeveringAanDeVoordeurTests` - verzetten naar een dag met een andere levering van dezelfde afspraak wordt geweigerd in serializer, balie-form en service
- `tests_command.GenerateDueOrderDualRouteTests` - geen parallel mail via Django backend tijdens queue-run
- `tests_command.CommandIntegrationTests` - call_command tests met DB-state, dry-run, paused/inactive skip
- `tests_command.CommandTenantIsolationTests` - per-tenant iteratie isoleert correct
- `tests_mail.RendererHappyPathTests` plus `RendererErrorTests` plus `RendererTenantMismatchTests` - email-queue renderer
- `tests_vacation_skip.IsTenantOnVacationTests` - vakantie-periode-check
- `tests_vacation_skip.CommandVacationSkipTests` - tenant skip + eenmalige notificatie
- `tests_serializers.OrderScheduleSerializerHappyTests` plus `InvalidTests` - valid + invalid per veld (CLAUDE.md verplicht)
- `tests_serializers.OrderSchedulePauseSerializerTests` - pause-input validatie
- `tests_api.ViewSetConstructorTests` - vangnet tegen drive-by `permission_classes = []`
- `tests_api.StaffAccessTests` - staff mag CRUD + pause/resume/stop, ook voor klant zonder allows_on_account
- `tests_api.CustomerWithAccountTests` - klant ziet eigen, mag create, kan andermans template/customer niet gebruiken
- `tests_api.CustomerWithoutAccountTests` - klant zonder allows_on_account krijgt 400 bij create
- `tests_api.CrossTenantIsolationTests` - staff van tenant A ziet geen template/schedule van tenant B
- `shop.tests_recurring.RecurringOrdersPageGateTests` - server-side gate: anonymous redirect, klant zonder account 404, klant met allows_on_account=False 404, klant met allows=True render
- `shop.tests_recurring.RecurringOrdersPageRendersSchedulesTests` - actieve schedules zichtbaar, inactieve schedules niet
- `shop.tests_recurring.BestellingenIntegrationTests` - knop + menu-link conditional op allows_on_account
- `customers.tests_recurring_admin.CustomerDetailRecurringCardTests` - card op klant-detail toont eigen schedules, empty-state, geen cross-customer leakage
- `customers.tests_recurring_admin.OrderDetailRecurringButtonTests` - knop + modal-HTML + recurring.js include op order-detail

Handmatige verificatie cron post-deploy:
```
docker exec <cron-container> crontab -l | grep generate_recurring_orders
```

Dry-run lokaal of op feature-server:
```
python manage.py generate_recurring_orders --dry-run
```

## Late betaling en startdatum

Een herhaalintentie uit de checkout activeert pas als de betaling gezaghebbend settlet: de
Mollie-webhook, een late incasso-bevestiging, of een bank-overschrijving die dagen later binnenkomt.
Ligt de gekozen startdatum dan al achter ons, dan schuift `_effective_start_date`
(`recurring_orders/services/checkout_activation.py`) hem stil door naar de eerste dag van het ritme
strikt na vandaag (`first_run_after`, dezelfde bouwsteen als het pauzeren) en activeert de
intentie gewoon. De intentie houdt de oorspronkelijke datum, alleen de schedule krijgt de
doorgeschoven datum; logregel `checkout_intent_start_shifted` bevat beide. Geen klantmail (optie A,
De productowner 3 september 2026): de klant ziet de herhaling in zijn account en op de bevestigingspagina.

Tot 3 september 2026 stierf zo'n intentie stil (BTR-2026-0010): de model-`clean` en
`create_schedule` weigerden allebei een verstreken datum, de settle-hook ving de fout met
`logger.exception` en de betaalde intentie bleef op `pending` staan, met "wacht op betaling" op de
bevestigingspagina. Daarom is de regel "startdatum niet in het verleden" verhuisd: het is
single-field invoervalidatie en staat nu alleen aan de buitendeur
(`RecurringCheckoutIntentInputSerializer.validate`) plus als vangnet in `save_checkout_intent`
(ADR-0002). De model-`clean` bewaakt nog de binding (tenant, klant, afhaalorder, "na de
afhaaldatum") en het ritme. `create_schedule` en `request_mandate` veranderen niet: zij krijgen
een geldige datum. Tests: `CheckoutActivationShiftedStartTests` in
`recurring_orders/tests_services_checkout_activation.py`, plus de weiger-tests in
`api/tests/test_serializers_checkout_intent.py` en `recurring_orders/tests_services_checkout_intent.py`.

Feature-server-E2E voor deze fix (DoD, ADR-0005): na `/merge` en `make deploy-test` een
herhaalintentie met een startdatum van morgen aanmaken, de settle-webhook pas overmorgen laten
komen (of `handle_checkout_intent_outcome` vanuit de shell op de feature-server) en de logregel
`checkout_intent_start_shifted` plus de geactiveerde schedule zien. Logfragment (in te vullen):

```
(nog niet gedraaid: wacht op /merge richting 1 en make deploy-test door de productowner)
```

## Het overzicht en het detailpaneel (backoffice)

`/herhalingen/` is de backoffice-lijst van alle vaste afspraken in de bakkerij, opgebouwd zoals de bestellingenlijst: per afspraak één rij met de klantnaam, het ritme en de volgende afhaaldatum, rechts de badges voor betaling en status, en een kebab-menu met de acties. Op een telefoon (onder 768px) wordt de lijst een kaartweergave. Wie wacht op een machtiging zie je zonder te klikken: de kolom Betaling toont de oranje badge "Wacht op bevestiging" en de kolom Status zegt in gewone tekst wanneer de aanvraag vervalt (bijvoorbeeld "vervalt 14 sep"). Ontbreekt de vervaldatum (het mandaat is al verlopen of ingetrokken terwijl de afspraak nog wacht), dan staat er "Wacht op bevestiging" zonder datum, nooit een lege cel.

Een klik op de rij opent het detailpaneel aan de rechterkant (op een telefoon een bottom drawer). Het paneel haalt zijn inhoud op via `GET /herhalingen/<id>/paneel/` (view `schedule_quickview`, partial `templates/recurring_orders/partials/_quickview.html`) en toont, van boven naar beneden (indeling 30 sep 2026, mockup `docs/mockups/herhalingen-quickview-2026-09-30/`): de klaarstaande bestellingen met dag, nummer, bedrag en de knop "Open bestelling"; de eenmalige extra's met waar ze landen ("zit in Korenschoof-... (do 1 okt)" of "komt in de bestelling van do 8 okt", met "ligt vast" als die bestelling niet meer te wijzigen is); daaronder de info-rijen (frequentie, volgende pickup, afhaalpunt, betaling, aangemaakt door, startdatum, loopt tot), de vaste inhoud met foto's, opties en regelbedragen (`_schedule_lines_preview.html`, uit `bakker_overzicht().vast`, dus uit `schedule.template` en niet uit de oude `template_order`), en de knop "Naar de klantkaart"; onderaan de actieknoppen. Klaarstaande bestellingen en extra's komen uit `bakker_overzicht()` (partial `_quickview_leveringen.html`). Bij een extra die nog weg kan staat "Haal weg" (`haalExtraWeg` in `static/js/recurring-list.js`, bevestigvraag, dan het bestaande `DELETE /api/order-schedules/<id>/extra-lines/<extra_id>/` als medewerker). Een open extra verdwijnt zonder mail; een extra die al in een klaarstaande bestelling zit gaat daar uit, en dan krijgt de klant de bestaande mail "eenmalig aangepast" ("1x ... eraf"), net als wanneer hij het zelf doet. De bevestigvraag zegt welke van de twee er gebeurt. Een variant heet als zijn hoofdproduct; de maat (`variant_name`) staat als apart label in de vaste inhoud en bij de extra's, en de bevestigvraag noemt hem via `ExtraPlek.product_label` ("Colombia Filter (1 kg)"). Het endpoint scoopt op tenant (`for_tenant`, 404 voor een andere bakkerij), vereist de rol employee en logt niets: een paneel openen is lezen, geen gebruikersactie.

**Wat het paneel over de bestellingen zegt komt uit `bakker_overzicht()`** (`recurring_orders/services/bakker_overzicht.py`, 30 sep 2026). Drie vragen, één bron per vraag: de klaarstaande bestellingen (`klaarstaande_links`, om te openen), de eenmalige extra's met waar ze landen (al in welke klaarstaande bestelling, of in de run van `extra_gaat_mee_met`) en of de bakker ze nog kan weghalen (dezelfde regel als `extra_in_order._vergrendel`: nog te wijzigen en niet online betaald), en de vaste inhoud via `build_schedule_overview`, dus uit `schedule.template` zoals de generator. Aanleiding: het paneel las de vaste inhoud uit de oude `template_order`, en die verschilde op prod bij 5 van de 11 actieve herhalingen van wat er gebakken werd. Querykosten: product, btw en hoofdproduct van de regels komen voorgeladen; per herhaling vier vaste queries plus één prijsquery per regel (`resolve_price_for_account`). De klantkaart roept het per herhaling aan; `customers/tests_views.py` bewaakt dat budget op een fixture met echte regels.

Welke acties er gelden komt uit één bron, `schedule_actions()` in `recurring_orders/services/schedule_state.py`, en wordt door één partial getekend (`partials/_schedule_actions.html`) voor zowel het kebab-menu op de rij als de knoppenbalk in het paneel. Lopend: Wijzigen, Betaalwijze wijzigen, Pauzeren, Stoppen. Wachtend: Betaalwijze wijzigen en Aanvraag intrekken (pauzeren slaat nergens op zolang er niets loopt). Gestopt: geen acties. "Mail opnieuw sturen" hangt niet aan de toestand maar aan een openstaande machtiging en komt erbij zodra die er is. In de mockup heette de eerste knop "Bewerken"; tot 3 okt 2026 was de betaalwijze de enige bewerk-actie, dus heette de knop "Betaalwijze wijzigen". Sindsdien is er ook "Wijzigen" (producten, afhaalpunt, ritme, volgende keer); de betaalwijze blijft een eigen knop. In het paneel staan de knoppen op elk scherm in twee rijen van twee.

**Wijzigen** (PLAN_HERHALING_WIJZIGEN_BAKKER, 2 okt 2026) opent een brede modal (`order-detail-modal--large`, op een telefoon de bottom-sheet van dezelfde modal). De schil staat in `overview.html`, de inhoud komt pas bij openen via `GET /herhalingen/<id>/wijzigen/` (view `schedule_wijzigen_fragment` in `views_wijzig_modal.py`, rol employee, alleen een lopende afspraak, anders 404; logt niets). De data komt uit `wijzig_formulier()` (`services/wijzig_formulier.py`) in de context van de KLANT: regels met opties, tekst en maat, de stukprijs uit `build_schedule_overview` (prijscategorie van de klant), de vaste afhaalpunten, per afhaalpunt de dagen die de klant zou kunnen kiezen (zijn besteltijd via `get_effective_cutoff`, open dagen, sluitingen) (Volgende keer is een datumveld begrensd op die dagen; een dag ertussen die niet kan geeft een melding bij het veld en houdt Opslaan uit, keuze van de productowner 3 okt) en de melding of de klaarstaande bestelling meegaat (`klaarstaande_order` gaat terug als 409-grendel). Regels in de opmaak van Bestelling wijzigen (`order-line-row`, `opt-chip`, `text-chip`), zonder stukprijs-kolom. Staat: `recurringWijzig()` in `static/js/recurring-wijzig.js`; Opslaan is pas actief als er iets veranderde, en stuurt één `POST /api/order-schedules/<id>/wijzig/` met alleen de veranderde onderdelen plus `klaarstaande_order` (409-grendel). Bestaande regels gaan als product en aantal (de server houdt hun opties en tekst vast); een nieuwe regel stuurt zijn optie-ids en tekst expliciet. "+ Product toevoegen" opent de gedeelde productkiezer (`productPicker`, `/orders/api/picker-products/`) als tweede overlay in `overview.html`, pas gemount bij openen, met de prijscategorie en btw-weergave van de klant en zonder "Losse verkoop" (`allowFreeLine: false`); de kiezer stuurt `rec-wijzig-product` naar de modal, een gelijke regel (zelfde product, opties en tekst) telt op. Het bedrag van een nieuwe regel is de catalogusprijs van de klantcategorie; na opslaan rekent de server (met eventuele klantkorting). Opslaan opent eerst de mail-keuze (`partials/_wijzig_mail_modal.html`, patroon `_modal_save_mail.html`): het verschil als opsomming ("Baguette: 3 → 4", "Geldt ook voor Korenschoof-..."), dan Annuleren, "Opslaan zonder mail" of "Opslaan + klant mailen" (`mail_klant`); heeft de klant geen e-mailadres, dan alleen "Opslaan" met de zin dat er geen mail gaat. Escape sluit eerst alleen de keuze. Op een telefoon staan de drie knoppen onder elkaar. Na succes herlaadt de pagina (lijst, paneel en chips kloppen dan); 409 maakt de modal verouderd met "Opnieuw laden", een 400 zet de melding bij het veld uit `veld`. Ook op de klantkaart (`customers/_partials/_recurring.html`) staat bij een lopende afspraak de knop "Wijzigen"; hij opent dezelfde modal. De schil (overlay, laden, productkiezer) staat daarom in `partials/_wijzig_schil.html` met de staat in `recurringWijzigSchil()` (`recurring-wijzig.js`), gemengd in `recurringOverview()` en in de x-data van de klantkaart. Op een telefoon verbergt de klantkaart de herhalingentabel (`desktop-table`); sinds 3 okt staat daar per afspraak een kaart (`.rec-klant-mobiel`) met ritme, volgende keer, status, klaarstaande bestellingen, vaste inhoud en de knoppen Wijzigen, Pauzeren en Stoppen (44 px hoog). Valkuil: de beginstand voor de dirty-check wordt berekend op het gewone object vóór Alpine het reactief maakt; een `init()` die reactieve staat leest draait binnen het `x-html`-effect van de schil, en dan rendert elke wijziging de modal opnieuw en zet hem terug. CSS: `static/css/backoffice/_recurring-wijzig.css`. Render-check 2 okt 2026 op 1440, 1024 en 390 px (WebKit via Playwright tegen de lokale devserver), naast `docs/mockups/herhaling-bakker-wijzigen-2026-10-02/wijzigen-en-mailkeuze_RENDER.png`.

Op de rij staat, van links naar rechts: het selectievakje (alleen voor de gelijkenis met de bestellingenlijst, er hangt geen bulk-actie aan), op een muis-desktop het datumblok met de volgende afhaal, de klantnaam, het ritme (op iPad en telefoon met de datum erachter, want daar is het datumblok verborgen), de "!"-chip bij een wachtende aanvraag, de status-badge, de betaling (de machtiging-badge uit `mandate_display`, anders de betaalwijze als grijze badge), de "+"-chip bij een eenmalige extra, de herkomst-chip (B = bakkerij, K = klant zelf) en de kebab. Een gestopte afspraak is gedimd en heeft geen kebab. De rij is met Tab bereikbaar en opent ook met Enter of spatie.

Op de telefoon (onder 768px) is elke afspraak een kaartje met de status als gekleurde kopbalk bovenaan, de naam en het ritme op volle breedte, en rechts de "!"-chip en de kebab. De betaal- en herkomst-chips staan daar niet op de rij (die volgen de conventie van de bestellingenlijst: bijzaak op smal), dus de wachtende rij draagt zelf de oranje kopbalk "Wacht op bevestiging, vervalt 12 sep". Het paneel komt daar als drawer van onderen omhoog, met een sleepgreep; de knoppenbalk wrapt (zoals op elk scherm) zodat elke knop 44px hoog blijft. Op 320px is er geen horizontale scroll.

Bewust anders dan de mockup (`herhalingen_backoffice_stijl_2026-09-05.html`): de knop "Bewerken" heet "Betaalwijze wijzigen" (zie hierboven); de eenmalige extra staat als chip in plaats van als tekstregel onder de datum; de tabs "Alleen actief" en "Inclusief gestopt" hebben geen tellers, want het aantal gestopte afspraken is in de actieve weergave niet bekend; en de kebab is op de telefoon 30px zoals in de bestellingenlijst, de rij zelf is het 44px-klikvlak.

Plan en visuele ankers: `docs/plans/archive/PLAN_HERHALINGEN_IN_LIJSTSTIJL.md`, `docs/plans/archive/herhalingen_backoffice_stijl_2026-09-05.html` en `docs/plans/archive/herhalingen_keuzes_2026-09-06.html`. Render-check gedaan op 7 september 2026 op 1280px, 390px en 320px (Chromium via Playwright tegen de lokale devserver).

## Wat je hier niet moet doen

- **Niet** de business rule "klant-initiated vereist `allows_on_account=True`" alleen in de Serializer zetten. Service moet dezelfde regel ook handhaven, anders kan een management command of shell-aanroep de regel overslaan (ADR-0002 regel 2).
- **Niet** een `from_schedule = ForeignKey(...)` toevoegen aan `orders/models/order.py`. De koppeling loopt via `ScheduleOrderLink`, dat houdt het Order-model schoon en geeft tegelijk per-run-historiek.
- **Niet** de `auto_recurring_order_created` mail in `notifications/services.py` toevoegen. Die file blijft 503 regels (ADR-0001 godfile). De mail leeft als renderer in `notifications/email_queue/_renderers.py` plus context-builder in `notifications/context/recurring_orders.py`.
- **Niet** een parallel-pad voor deze mail-flow in `notifications.services` of `accounts.services`. De cron stuurt EXCLUSIEF via `enqueue()`. Test `tests_command.GenerateDueOrderDualRouteTests` is het vangnet tegen toekomstige drive-by toevoegingen.
- **Niet** de v1-shortcut terugzetten die opties uit template-regels oversloeg (`selected_option_ids=[]` in `_build_line_inputs`). Klant koos glutenvrij in template, kreeg gewoon brood. Opgelost door extractie via `_extract_option_ids(line.selected_options)` met fail-closed gedrag voor onbekende snapshot-vormen (legacy zonder `id`-key wordt overgeslagen, niet gecrasht).
- **Niet** de prijs-rendering in Mijn-herhalingen vervangen door de snapshot uit `OrderLine.unit_price` op de template. Prijzen in dit overzicht zijn LIVE via een bulk `ProductPrice`-lookup; bij prijswijziging ziet de klant direct de nieuwe waarde. Een snapshot zou de klant misleiden tot de eerstvolgende run. De disclaimer onder de card geeft de indicatieve aard expliciet weer.
- **Niet** dezelfde ACTIEVE schedule twee keer aanmaken voor dezelfde `(tenant, customer, template_order)` combinatie. Partial unique constraint op `(tenant, customer, template_order) WHERE is_active=True` blokkeert dit op DB-niveau. Een gestopte (soft-deleted) schedule blijft in de DB voor historie maar blokkeert niet - bakker kan op dezelfde bestelling een nieuwe herhaling instellen na stoppen. Service `create_schedule` + Serializer `validate(attrs)` doen pre-check op `is_active=True` zodat de gebruiker een nette 400 met `template_order: "Er bestaat al een herhaling voor deze bestelling."` krijgt in plaats van een 500 IntegrityError. Wijziging op een bestaande schedule via `update_schedule`.
- **Niet** een "Herhaling"-badge toevoegen aan de backoffice bestel-lijst (`templates/orders/order_list.html`) zonder de orders API uit te breiden. De bestel-lijst is client-side gerendered via `x-for` op items uit `api_list`. Een badge vereist `is_recurring` of `schedule_link_id` in de API-response. Follow-up commit, geen drive-by op de API-godfile.
- **Niet** `generate_due_order(schedule)` aanroepen vanuit shell of view zonder `transaction.atomic` context. De service heeft `@transaction.atomic` decorator en `transaction.on_commit(enqueue)` - daarbuiten werkt de mail-trigger niet voorspelbaar.
- **Niet** `delivery` of `counter` fulfilment ondersteunen in herhalingen zonder bewuste scope-beslissing. v1 doet alleen `pickup`. Andere types worden in de service overgeslagen met log-event.
- **Niet** de cron-frequentie verhogen boven 1x daags zonder de query-budget opnieuw te valideren. Bij hoge schedule-volumes kan dat de database belasten.
- Let op: `ScheduleOrderLink` heeft GEEN tenant FK. Tenant-isolatie loopt via `schedule.tenant` (FK naar OrderSchedule). Bij queries dus `OrderSchedule.objects.for_tenant(tenant)` en daarvanaf `.links` gebruiken, niet `ScheduleOrderLink.objects.all()` zonder tenant-context.
- Let op: `Order.idempotency_key` is UUIDField, geen CharField. Gebruik `_build_idempotency_key(schedule_id, run_date)` helper die UUID5 produceert. Plain strings worden afgewezen door Django's UUIDField cleaning.
- Let op: bij wijziging van `tenant.production_lead_days` wordt de cron-filter `next_run_date <= today + lead_days` dynamisch berekend. Schedules hoeven niet handmatig bijgewerkt te worden.

## Productregels bij extra regel en wijzigen (audit 23 nov 2026, POS-4)

Een product dat een klant aan zijn vaste bestelling toevoegt (extra regel of gewijzigde regels)
loopt langs `ensure_customer_products_allowed`: geen alleen-kassa-product en geen workshop op
rekening. Daarmee kan een workshopplek niet meer zonder de verplichte vooruitbetaling worden bezet.
Tests: `recurring_orders/tests_services_extra_lines.py`, `recurring_orders/tests_template_edit.py`.
