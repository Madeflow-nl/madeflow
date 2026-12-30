# Eenmalig een product toevoegen aan een vaste bestelling

> Status: gebouwd. Eerste versie PLAN_EENMALIG_TOEVOEGEN (4 sep 2026, v2.83.0); uitgebreid met
> PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING (29 sep 2026, branch feature, nog niet live).

## Wat het doet

Een klant met een actieve vaste bestelling kan een product één keer extra laten meegaan met de
eerstvolgende afhaal, zonder de afspraak zelf te wijzigen. Na die ene keer is het extra product
weer weg; de vaste bestelling loopt door zoals hij was. Het bedrag van die ene keer telt gewoon
mee in de maandelijkse incasso of factuur.

Wat het NIET is: een tweede vaste bestelling, en geen wijziging van de template (daar is "Wijzig"
voor).

## Waarom het bestaat

De klantmail over de vaste bestelling (verstuurd 4 sep 2026 aan twee klanten van Het Lekkerste
Winkeltje, pakket staat buiten de repo) belooft: "Wil je een keer iets
extra's? Voeg het dan toe aan je bestelling en klik op eenmalig toevoegen." Tot die knop er is
kan een klant alleen los bestellen of via Wijzig blijvend toevoegen. Vault-item:
`product/webshop/eenmalig-product-toevoegen-aan-vaste-bestelling.md`.

## Beslissingen

### De productowner, 4 sep 2026

1. **Een extra hangt aan "de eerstvolgende run", niet aan een datum.** Na Sla over of Pauzeer
   gaat hij mee naar de nieuwe eerstvolgende afhaal. Er staat daarom geen datum op de regel.
   *Bijgesteld 29 sep 2026*: staat de bestelling voor de eerstvolgende afhaal al klaar en is hij
   nog te wijzigen (vóór de cutoff, niet online betaald), dan gaat de extra direct als aparte regel
   in die bestelling. Anders hangt hij aan de eerstvolgende run die nog gemaakt moet worden.
2. **De klant krijgt een korte bevestigingsmail bij het klaarzetten** ("Je vaste bestelling: één
   keer iets extra's", tekstvariant "alleen wat verandert"). Het weghalen stuurt geen mail.
   *Bijgesteld 29 sep 2026*: erbij of eraf in een bestelling die al klaarstaat geeft één mail
   "Je bestelling van {dag datum} is eenmalig aangepast", met wat er veranderde en de hele
   bestelling met het nieuwe totaal.
3. **De bakker ziet klaargezette extra's vóór de run in het backoffice-overzicht.** Hoort bij v1.
4. **Wijzig en Eenmalig toevoegen staan naast elkaar zonder extra uitleg.** Beide knoppen openen
   dezelfde productkiezer, maar Wijzig verandert de template blijvend en heeft een Opslaan-knop,
   terwijl een klik in de eenmalig-kiezer meteen definitief is. Het verschil leunt op de
   knopteksten, de kop van de kiezer en het blok op de kaart. Een uitlegzin onder de knoppenrij en
   een bevestigstap in de eenmalig-kiezer zijn bewust afgewezen: die tweede haalt de snelheid weg
   die het punt van de feature is. Komt hier verwarring uit de praktijk, dan is de uitlegzin de
   eerste stap, niet de bevestigstap.

### De productowner, 29 sep 2026 (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING)

Aanleiding: een klant zette op dinsdag een extra klaar voor donderdag. De bestelling voor die
donderdag stond al klaar, de extra ging een week later mee, en de kaart zei nergens welke dag.

> Status: gebouwd op feature (29 sep 2026), nog niet live. Commits staan in de Commit-voortgang
> van `docs/plans/PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING.md`.

5. **Datums altijd voluit met dag**: "donderdag 01 oktober", nooit "do 1 okt".
6. **Het kruisje haalt een extra uit de klaarstaande bestelling** zolang die nog te wijzigen is.
7. **Sla over bedoelt de eerstvolgende levering**, niet de run daarna. Een klik opent eerst een
   bevestiging met de orderkaart uit Mijn bestellingen (dag, datum, bestelnummer, producten) en een
   regel "Daarna"; de knop herhaalt de datum. Na de cutoff zegt de bevestiging dat die levering
   vastligt en biedt de keer erna aan. Dit vervangt de 1-klik zonder bevestiging.
8. **Pauzeer en Stoppen bevestigen in dezelfde vorm** en zeggen welke bestelling vervalt en welke
   nog doorgaat. Stoppen annuleert een klaarstaande bestelling vóór de cutoff (zoals Pauzeer al
   deed); daarna gaat hij nog door.
9. **Wijzig (producten of locatie) geldt ook voor de klaarstaande bestelling** zolang die vóór de
   cutoff is; na de cutoff vanaf de keer erna. Een melding boven Opslaan zegt welke het is.
10. **Sla over mag nooit twee leveringen annuleren.** Tot 29 sep annuleerde overslaan alle
    klaarstaande, nog te wijzigen bestellingen tot en met de overgeslagen run. Gefixt 29 sep:
    overslaan annuleert alleen de order van precies de overgeslagen run
    (`_cancel_window_orders(..., only_run_date=True)`); Pauzeer houdt het venster.

Mockups (akkoord 29 sep): `docs/mockups/eenmalig_in_klaarstaande_bestelling.html` (de kaart),
`docs/mockups/herhaling_knoppen_en_mail.html` (Sla over, Pauzeer, Stoppen, Wijzig, mail) en
`docs/mockups/sla_over_bevestiging_drie_varianten.html` (gekozen: variant 1).

## De eerstvolgende levering (bron voor kaart en knoppen, 29 sep 2026)

`recurring_orders/services/levering.py` beantwoordt voor elke knop dezelfde vraag: welke levering
raakt dit? `eerstvolgende_levering(schedule)` geeft een `Levering` met de echte afhaaldag, de
klaarstaande order (of None), `te_wijzigen` (volgt `OrderEditService.can_edit`), `aan_te_vullen`
(idem, maar niet bij online betaald), `wijzigen_tot` en de `state` A/B/C uit het UI-anker. Een
klaarstaande order telt alleen als hij niet later ligt dan de geplande run. `wijzigen_tot` is exact
de grens van `is_cutoff_passed` (afhaaldag min `order_cutoff_days`, om `cutoff_time`).
`leveringen_voor(schedules, tenant)` doet hetzelfde voor de hele kaartpagina in één query. Of een klaarstaande
bestelling nog te wijzigen is, zegt `levering_te_wijzigen(order)`: `can_edit` plus de klant-cutoff op
de bezorgdag, want een herhaal-bezorgorder heeft geen `pickup_date` en `can_edit` sloeg de cutoff dan
over (koude blik 29 sep). Die toets geldt voor extra, Wijzig, Sla over, Stoppen en Pauzeren. Annuleren
(Stoppen, Sla over, Pauzeer) gebruikt `mag_vervallen(order)`: te wijzigen én nog geen geld ontvangen
(`al_betaald`: `amount_paid > 0`, dus de betaling zelf en niet de betaalwijze). Een betaalde order gaat
altijd door, want annuleren betaalt niets terug (besluit van de productowner, koude blik ronde 2 en 3);
de bevestigingen zeggen dan "al online betaald en gaat door". De acties richten zich op
`Levering.doel`: de eerste klaarstaande bestelling die nog te wijzigen is, ook als de eerste al vastligt.
Op de afhaaldag staat de bestelling van volgende week al klaar; die bedoelen Eenmalig toevoegen, Sla
over en Wijzig dan, niet de run daarna (koude blik 29 sep). De kaart toont "Volgende:" nog steeds met
de vastliggende bestelling, en de gele melding, het extra-blok en de Wijzig-melding noemen het doel. `nieuwe_extra_landt_op(schedule,
levering)` zegt waar een extra die nu wordt toegevoegd landt (dezelfde keuze als `add_extra_line`).
De kaartpagina zet via `shop/views/recurring_levering.py::annoteer_levering` per kaart
`kaart_state`, `volgende_datum`, `levering_order_number`, `wijzigen_tot`, `nieuwe_extra_datum` en
`extras_in_bestelling` (state B), in twee queries voor de hele pagina.
Tests: `recurring_orders/tests_services_levering.py`.

## Extra direct in de klaarstaande bestelling (29 sep 2026)

`recurring_orders/services/extra_in_order.py::voeg_extra_toe_aan_bestelling` zet een extra in de
bestelling die al klaarstaat, als `Levering.aan_te_vullen` waar is. Onder een grendel (eerst schedule,
dan order) toetst hij opnieuw `OrderEditService.can_edit`, de koppeling met dit schedule en of de
order niet online betaald is; anders `BestellingLigtVastError` en verandert er niets. Daarna dezelfde
deur-checks als een gewone extra op de datum van die order, de cadeauregels
(`ensure_customer_lines_allowed`, vrije regels zonder product tellen daar niet mee) en de regel
via `add_order_line`. Die voegt samen met een gelijke
regel (zelfde product, prijs en opties); de extra onthoudt die regel in `consumed_order_line`. Nog een keer
hetzelfde product telt op bij een eerdere kaart-extra, nooit bij een extra die de generator al in de
order zette (die heeft geen `consumed_order_line` en blijft zijn eigen rij, koude blik 29 sep). Landt de
tweede keer in een andere regel (de prijs veranderde tussendoor), dan krijgt hij een eigen extra-rij,
zodat elk kruisje precies zijn eigen regel raakt (koude blik ronde 2). Logt
`recurring_extra_added_to_order`. Tests: `recurring_orders/tests_services_extra_in_order.py`.

De bestaande ingang blijft de enige: `add_extra_line` probeert eerst
`probeer_in_klaarstaande_bestelling` en valt anders terug op de eerstvolgende run (ook als de cutoff
tussen kaart en klik verstreek). `remove_extra_line` stuurt een extra met `consumed_order_line` naar
`haal_extra_weg_uit_bestelling`: precies `extra.quantity` stuks eraf (een samengevoegde regel gaat
alleen omlaag), en ligt de bestelling vast dan dezelfde `ExtraLineConsumedError` (409) als bij een
door de generator verbruikte extra. Die laatste hebben geen `consumed_order_line` en blijven, zoals
voorheen, niet weg te halen. De API geeft per extra `datum` (dag van zijn bestelling, of de
eerstvolgende run) en `in_bestelling`; de kaart rekent de datum van open extra's één keer per kaart
uit (querybudget).

## Mail "eenmalig aangepast" (29 sep 2026)

Erbij of eraf in een klaarstaande bestelling zet één mail `recurring_order_adjusted` in de wachtrij
(na de commit, alleen met e-mailadres). Onderwerp "Je bestelling van {dag datum} is eenmalig
aangepast"; de eerste zin noemt de wijziging en het bedrag ("1x Croissant erbij, EUR 2,18 extra"),
daarna de hele bestelling in de kaart-component met kop "Je bestelling" en het bestelnummer, de
regels met "(eenmalig)" of "(waarvan N eenmalig)" (bron: `consumed_order_line`), het nieuwe
totaal (incl of excl btw zoals de regels en de klant, koude blik 29 sep), en "Iets erbij of eraf kan tot {cutoff}". Datums voluit met voorloopnul via
`dag_datum_nl`. De context krijgt alleen ids (`order_id`, `schedule_id`, `product_id`,
`quantity`, `richting`): bij weghalen bestaat de extra-rij niet meer. De kaart-component
`_recurring_card.html` kreeg een optionele `kaart_kop`; zonder die blijft de kop "Je vaste
bestelling" voor de andere zes mails. Bestanden: `notifications/context/recurring_order_adjusted.py`,
`templates/emails/recurring_order_adjusted.html`, renderer in `_renderers_recurring.py`.

## Sla over raakt de eerstvolgende levering (29 sep 2026)

`skip_next_run` vraagt eerst `recurring_orders/services/skip_levering.py::sla_klaarstaande_over`. Staat
de eerstvolgende levering klaar en is hij nog te wijzigen (`bepaal_skip` soort "klaarstaand"), dan
wordt precies die bestelling geannuleerd (zonder per-order-mail), schuiven de extra's erin mee naar de
volgende keer (open gezet, of opgeteld bij een open extra voor hetzelfde product, hoogstens 20) en
blijft `next_run_date` staan. Hoorde die order bij de run van `next_run_date` zelf, dan schuift die
één run door, anders zou de generator de dag opnieuw vullen. Onder een grendel opnieuw getoetst: een
klik na de cutoff slaat de geplande run over zoals altijd. Logt `recurring_order_cancelled_by_skip`.
De bevestiging (`auto_recurring_paused`) krijgt de overgeslagen dag mee (`skipped_date`) en zegt dan
"Je levering van {dag datum} gaat niet door." met onderwerp "Je levering van {dag datum} is
overgeslagen"; zonder die dag blijft de pauzemail zoals hij was.

Vooraf toont de kaart wat Sla over gaat doen via `GET /api/order-schedules/<id>/skip-preview/`
(`recurring_orders/views_levering.py`, `IsAuthenticated` + `OwnsScheduleOrTenantStaff`, vorm in
`serializers_levering.py`). De inhoud komt uit `recurring_orders/services/levering_preview.py`:
`skip_preview` (soort "klaarstaand", "vast" of "run", dag en datum voluit, volgende afhaal, tot
wanneer wijzigen kon, extra's die meeschuiven) en `order_kaart` (dezelfde velden als de kaart in
Mijn bestellingen, met "eenmalig" per regel). Een preview muteert niets; de klik beslist opnieuw.

De klik doet wat de bevestiging liet zien, of niets: de klantkaart stuurt bij Sla over de getoonde
`datum` mee en bij Stoppen de bestelnummers onder "Dit vervalt" (`SkipBevestigingSerializer`,
`StopBevestigingSerializer`). Wijkt dat af van wat de server nu zou doen (bijvoorbeeld de cutoff
verstreek tussendoor), dan `LeveringVeranderdError`, een 409 met uitleg in de bevestiging, en verandert
er niets (koude blik 29 sep). Pauzeer doet hetzelfde met `vervalt` in `OrderSchedulePauseSerializer`
(koude blik ronde 2). Zonder die invoer (backoffice) beslist de server zoals voorheen.

Op de kaart opent Sla over eerst die bevestiging (`shop/templates/shop/account/_levering_bevestiging.html`,
logica in `static/js/webshop/recurring_confirm.js`, dat ná `recurring.js` laadt en `window.recurringList`
uitbreidt; `recurring.js` kent de bevestigingen niet, zodat de backoffice het los blijft laden): de orderkaart uit
Mijn bestellingen (`_levering_orderkaart.html`), in E2 de gele melding, een regel "Daarna" en de knop
"Sla {dag datum} over". Fouten staan in de bevestiging, niet meer in `window.alert`. De CSS van de
orderkaart staat sinds 29 sep in `static/css/shop-order-card.css` (verhuisd uit `shop-bestellingen.css`,
Mijn bestellingen laadt beide; voor/na-screenshot pixel voor pixel gelijk op 375 en 1024 px). De tekst
zegt "levering" in plaats van "afhaal", zodat hij ook klopt voor bezorgklanten.

## Stoppen en klaarstaande bestellingen (29 sep 2026)

`stop_schedule` roept eerst `recurring_orders/services/stop_levering.py::annuleer_klaarstaande_bij_stop`
aan: klaarstaande bestellingen die nog te wijzigen zijn vervallen mee (zonder per-order-mail, extra's
erin vervallen ook, log `recurring_order_cancelled_by_stop`); vastliggende gaan door. Alleen als de
klant stopt (`annuleer_klaarstaande=True` vanuit de klant-API): de backoffice toont die bevestiging niet
en de klant krijgt geen mail, dus stoppen door de bakker laat klaarstaande bestellingen staan (koude
blik 29 sep). `GET .../stop-preview/`
(`levering_preview.stop_preview`, `StopPreviewSerializer`) geeft `vervalt`, `gaat_door` (met tot
wanneer wijzigen kon) en de dag van de laatste levering die nog doorgaat.

Pauzeer: `GET .../pause-preview/?until_date=...` geeft naast de hervatdatum nu ook `vervalt` en
`gaat_door` (orderkaarten van wat al klaarstaat in de pauze) en `ook_niet` (geplande runs in de pauze).
Preview en uitvoering kiezen de bestellingen uit dezelfde bron (`create.venster_links` plus
`OrderEditService.can_edit`); een test bewijst dat de preview precies belooft wat pauzeren annuleert.

Op de klantkaart tonen Pauzeer en Stoppen dezelfde bevestiging als Sla over: de orderkaart met
"Vervalt" of "Gaat door", de gele melding bij wat vastligt, voor Pauzeer "Ook {dagen} komt niet." en
de knop "Pauzeer tot en met {dag datum}", voor Stoppen "Daarna"/"Na {dag} komen er geen bestellingen
meer." en "Stop mijn vaste bestelling". Het kale `window.confirm` bij Stoppen is weg op de klantkaart.
Een afspraak die nog op bevestiging wacht houdt "Aanvraag intrekken" via het eigen event
`rec-intrekken` (bestaande `confirmStop`). De backoffice gebruikt `confirmStop` en zijn eigen
pauze-markup nog ongewijzigd.

## Wijzig geldt ook voor de klaarstaande bestelling (29 sep 2026)

`update_template_lines` roept binnen dezelfde transactie
`recurring_orders/services/levering_wijzig.py::pas_regels_toe_op_klaarstaande` aan. Staat de
eerstvolgende levering klaar en is hij aan te vullen (vóór de cutoff, niet online betaald), dan gaat
per gewijzigd product het vaste deel van die order naar de nieuwe stand (niet oud plus verschil: de
klant kan die order al via Mijn bestellingen hebben aangepast, koude blik 29 sep): erbij via hetzelfde pad als een extra (`_regel_erbij`:
cadeau, capaciteit, prijs, samenvoegen; plus leverbaar op die dag), eraf alleen van het vaste deel
van een regel. Het eenmalige deel blijft: kaart-extra's via hun regel, en extra's van de generator
(zonder regel) tellen via order en product mee (koude blik ronde 2). Sinds 3 okt 2026 werkt dit per regel
(product, opties, tekst; zie `herhaalde-bestellingen.md`, "Wijzigen in één keer"); extra's zitten altijd in kale regels. Kan de klaarstaande bestelling het niet dragen (capaciteit, leverbaarheid, cadeau, punt
dicht), dan wordt alleen die order teruggedraaid (savepoint): de vaste bestelling is wel gewijzigd en
de API geeft `klaarstaande: {toegepast: false, reden, datum_tekst}` terug, die de klant na Opslaan
leest (besluit van de productowner, koude blik ronde 3). De view gaat via `levering_wijzig.wijzig_regels` /
`wijzig_locatie`; die weigeren eerst met 409 als het bestelnummer uit de melding (`klaarstaande_order`,
meegestuurd door `recurring_edit.js`) niet meer klopt met wat nu geldt. Na de cutoff of bij online betaald blijft de order staan en geldt de
wijziging vanaf de keer erna. Logt `recurring_template_applied_to_order`.

Een nieuw afhaalpunt via Wijzig verhuist de klaarstaande bestelling mee
(`levering_wijzig.verhuis_klaarstaande_naar`, via `update_pickup_location`: tenant, cutoff, open op
die dag, capaciteit). Is het nieuwe punt dicht op die dag, dan `LocationClosedOnDateError` (400) en
blijft de klaarstaande op het oude punt (ook bij een volle capaciteitslaag op die dag; ronde 4) en
verhuist de vaste wel. Logt `recurring_template_location_applied_to_order`.

In de Wijzig-modus staat boven Opslaan, zodra producten of locatie gewijzigd zijn, welke bestelling het
raakt: in B "Dit geldt ook voor je bestelling van {dag datum} ({nummer}), die al klaarstaat. Aanpassen
kan nog tot {cutoff}." (`rec-wijzig-note`), bij online betaald of in C de gele melding "... blijft zoals
hij was. Dit geldt vanaf {volgende run}." De footer-hint (`dateHint` in `recurring_edit.js`) zwijgt
dan (`leveringMelding`), zodat er geen tweede, tegenstrijdige datum staat; bij het verzetten van de dag
of het ritme blijft die hint zoals hij was.

## Het model (COMMIT_1)

`recurring_orders/models/extra.py`, `ScheduleExtraLine`:

| Veld | Betekenis |
|---|---|
| `tenant` | Eigen tenant-FK; alle queries via `for_tenant()` (`TenantQuerySet`). |
| `schedule` | De vaste bestelling (`OrderSchedule`, CASCADE, `related_name="extra_lines"`). |
| `product` | Het extra product (PROTECT). Geen opties en geen vrije tekst in v1. |
| `quantity` | 1 t/m 20 (`EXTRA_LINE_MIN_QUANTITY` / `EXTRA_LINE_MAX_QUANTITY`), afgedwongen in `full_clean()` en straks in serializer en service. |
| `created_by_actor` | Wie het klaarzette: `ActorType` (klant, medewerker, systeem, API). |
| `consumed_at` | Leeg zolang de regel open staat; gevuld zodra de generator hem in een bestelling heeft gezet. |
| `consumed_order` | De bestelling waar de regel in terechtkwam (SET_NULL: historiek overleeft het verwijderen van de order). |
| `consumed_order_line` | De orderregel waar de extra in zit (SET_NULL, migratie `0015`, 29 sep 2026). Het kruisje haalt precies die regel weg, niet een vaste regel met hetzelfde product. |

**Partial unique** `unique_open_extra_per_schedule_product` op `(schedule, product)` met conditie
`consumed_at IS NULL`: per schedule en product hoogstens één open regel. Twee keer hetzelfde
product kiezen telt op bij het aantal (service, COMMIT_2), het maakt nooit een tweede regel. Na
verbruik mag een nieuwe open regel voor hetzelfde product wel. De constraint zit op
databaseniveau, niet alleen in Python.

Migratie `0011_scheduleextraline` is puur additief.

## De service (COMMIT_2)

`recurring_orders/services/extra_lines.py` is de enige schrijflaag:

- `add_extra_line(schedule, product, quantity, *, actor_user, actor_type)`: zet een extra klaar;
  bestaat er al een open regel voor dit product, dan telt het aantal op (nooit een tweede regel).
  Weigert fail-closed met dezelfde foutklassen als Wijzig: gestopt of wachtend
  (`InactiveScheduleError`), product niet in het assortiment of inactief
  (`InvalidProductForTemplateError`; er bestaat geen product-per-afhaalpunt in de code), aantal of
  opgetelde som buiten 1 t/m 20 (`InvalidExtraQuantityError`), dagcap vol (`CapacityExceededError`,
  template plus open extra's plus deze samen, op de run waar de extra aan hangt), en het product
  kan niet op die afhaaldag, of heeft geen bruikbare prijs voor deze klant
  (`ProductNietLeverbaarError`). Die prijscheck staat er om dezelfde reden als de besteltijd: zonder
  prijs in de categorie van de klant laat de generator de extra elke run vallen, blijft hij eeuwig
  staan, en heeft de klant al een bevestigingsmail die iets anders belooft.

**Welke capaciteit telt aan de deur.** `get_effective_available`, de leeskant van dezelfde lagen
die `create_order` toetst, inclusief weekcap, periodelimiet, deegpot en voorraad. Die check is
bewust een voorportaal en geen garantie: hij grendelt de capaciteitsrij niet, hij kent de deegpot
alleen per product en niet als groep, en hij gebruikt niet per se dezelfde instellingen als de
order-creatie (vak-als-plafond en vastgehouden deeg). Hij is er om de klant meteen een nette
melding te geven. Het echte oordeel valt bij het maken van de bestelling, en daar valt de extra
weg zonder de vaste bestelling mee te nemen.

**Besteltijd tegen het aanmaakvenster.** De bestelling van een herhaling wordt
`recurring_order_advance_days` (standaard zeven) dagen voor de afhaal gemaakt. Een product met een
langere besteltijd haalt dat venster nooit, hoe ver vooruit de klant het ook klaarzet: de generator
zou het elke run laten vallen en de extra bleef eeuwig staan met een bevestigingsmail die iets
anders beloofde. Zo'n product wordt daarom aan de deur geweigerd, met het aantal dagen erbij.

**Waarom die laatste check aan de deur staat.** `create_order` weigert een product dat op de
afhaaldag niet beschikbaar is of dat een langere besteltijd heeft, maar daar telt het voor de hele
bestelling. Een extra die daar sneuvelt zou dus de vaste bestelling van die week meeslepen en de
klant met niets achterlaten. De service gebruikt daarom dezelfde bron als de order-creatie
(`is_available_on` plus `effective_min_order_cutoff_days` via `is_pickup_date_too_early`), op de
datum waar de extra aan hangt.
- `remove_extra_line(extra, *, actor_user, actor_type)`: haalt een open regel weg; een verbruikte
  regel is historiek en weigert met `ExtraLineConsumedError`. Geen mail. De API zoekt bij het
  weghalen binnen alle regels van het schedule, niet alleen de open: een regel die de generator net
  verwerkte bestaat wel degelijk en staat op de bestelling, dus die krijgt een 409 met uitleg. Een
  404 zou liegen tegen een klant die het product straks betaalt.
- `extra_gaat_mee_met(schedule) -> date`: `next_run_date` zolang daar geen bestelling voor is
  gemaakt (geen `ScheduleOrderLink`), anders de eerste geplande afhaal erna.
- `open_extra_lines(schedule)`: de open regels om te lezen, met het product erbij.
- `lock_open_extra_lines(schedule)`: dezelfde rijen om te muteren, gelockt en zonder joins.
  `Product.parent` is nullable, dus een `select_related` daarop wordt een left outer join, en
  PostgreSQL weigert `FOR UPDATE` op de nullable kant daarvan. Op SQLite, waar de tests draaien,
  doet een lock niets, dus die fout zou pas in productie zichtbaar worden en dan de generator
  stilleggen. Wie een extra-rij muteert, gebruikt deze variant.

Activity-log: `recurring_extra_added` en `recurring_extra_removed` met product en aantal in `changes`.

## Generator en stoppen (COMMIT_3)

`generate_due_order()` haalt de open extra's van het schedule op (gelockt), zet ze als gewone
orderregels achter de template-regels en verbruikt precies die rijen na `create_order`, binnen
dezelfde transactie. De prijs komt live, net als bij de template.

- **Idempotency-key ongewijzigd**: die blijft `(schedule, run_date)`. Een extra maakt nooit een
  tweede order, en de `ScheduleOrderLink`-guard blijft het eerste vangnet.
- **De vaste bestelling gaat voor**: de generator probeert de bestelling eerst met alle extra's
  erbij. Weigert `create_order` die, dan zoekt hij met verkenningen (elk in een savepoint, dus
  zonder sporen) welke extra's samen wel passen en maakt hij de bestelling met die set. Wat niet
  past blijft open staan voor de eerstvolgende run. Klapt zelfs de kale template, dan gaat de fout
  omhoog; dan is er iets met de vaste bestelling zelf. Een extra mag wegvallen op een capaciteits-,
  beschikbaarheids- of prijsprobleem; dat laatste komt als `ValidationError` uit de prijslookup en
  hoort er expliciet bij, want een product zonder prijs in de categorie van de klant liet anders
  elke run opnieuw klappen. De zoektocht kijkt naar hoogstens tien extra's, omdat elke poging alle
  regels schrijft en het werk anders kwadratisch groeit.

  **Waarom proberen en niet voorspellen.** `create_order` is de enige plek die alle grenzen kent:
  beschikbaarheid, besteltijd, dag-, week- en periodecap, de deegpot als groep, en de voorraad, en
  hij grendelt de capaciteitsrij. Elke poging om dat oordeel elders na te bouwen liep uiteen op een
  detail (de potgroep, vak-als-plafond, vastgehouden deeg, de cutoff-formule), en zo'n afwijking is
  fail-open: de extra glipt door en de hele vaste bestelling wordt geweigerd. Er is nu één waarheid.
- **Precies die rijen**: `consume_extra_lines(schedule, order, extras)` markeert alleen de extra's
  die de generator meegaf. Een extra die tussen bouwen en verbruiken binnenkomt blijft open voor
  de run erna. Een al verbruikte rij wordt overgeslagen.
- **Log**: `recurring_extra_consumed` met het ordernummer, zonder actor (systeemactie).
- **Stoppen** ruimt open extra's op via `remove_extra_lines_for_stop()`, met reden `stopped` in de
  log. Verbruikte regels blijven staan als historiek.
- **Pauzeren en Sla over** raken de extra's niet aan: de extra gaat mee met de nieuwe
  eerstvolgende afhaal (beslissing 1).

## Bevestigingsmail (COMMIT_4)

Mail-type `recurring_extra_added`, dezelfde weg als de pauze-bevestiging: na de commit in de
wachtrij, met idempotency-key `recurring-extra:<schedule_id>:<extra_id>:<aantal>`. Elke echte
wijziging van het aantal levert dus een eigen bevestiging met het juiste bedrag; zonder het aantal
in de sleutel kreeg de klant na een ophoging niets meer en bleef hij zitten met een mail die te
weinig noemde. De sleutel dedupliceert alleen een herhaalde verzending van dezelfde hoeveelheid,
bijvoorbeeld een wachtrij-retry. Een dubbelklik in de browser wordt daar afgevangen, niet hier: de
knop blokkeert tot de pagina herlaadt. Het kruisje (weghalen) stuurt niets. Klant zonder
e-mailadres: geen mail, geen fout.

- **Onderwerp**: "Je vaste bestelling: één keer iets extra's", groene banner "Eenmalig toegevoegd".
- **Tekst** (variant "alleen wat verandert"): wat erbij komt en voor welke afhaaldag, dan wat
  onveranderd blijft (ritme, vaste regels, afhaalpunt), dan dat weghalen kan tot de bestelling
  gemaakt wordt.
- **Bron van de feiten**: `build_schedule_overview` voor de vaste regels en `amount_for_line` voor
  het bedrag van de extra, allebei uit `mandate_overview`; de afhaaldag komt uit
  `extra_gaat_mee_met`. Nooit losse strings, zodat de mail en de kaart niet uit elkaar lopen.
- **Bedragen** volgen de prijscategorie van de klant, inclusief btw waar die zo toont. Zonder live
  prijs noemt de mail geen bedrag in plaats van nul.
- De renderer zoekt de extra binnen de tenant van de wachtrij-taak; een extra uit een andere tenant
  bestaat daar niet en geeft `MailgunPermanent`.

Een extra kent geen opties en geen vrije tekst, maar draagt die velden wel als lege waarden, zodat
de prijsberekening van `mandate_overview` er ongewijzigd op werkt (`LeesbareRegel`).

## API (COMMIT_5)

Twee acties op de bestaande herhalingen-viewset, in een eigen `views_extra.py` zodat `views.py`
niet meegroeit. Permissie is het bestaande `OwnsScheduleOrTenantStaff`: de eigenaar of staff van
de tenant, niemand anders.

| Actie | Route | Antwoord |
|---|---|---|
| Klaarzetten | `POST /api/order-schedules/<id>/extra-lines/` | 201 met id, product, aantal en bedrag |
| Weghalen | `DELETE /api/order-schedules/<id>/extra-lines/<extra_id>/` | 204 |

Invoer loopt door `ExtraLineCreateSerializer` (product binnen de tenant en actief, aantal 1 t/m
20), nooit door `request.data`. Slechte invoer geeft 400 met de veldnaam; de service weigert
daarnaast fail-closed, met 409 bij gestopt of wachtend. Weghalen zoekt de regel binnen het
schedule uit de URL en alleen als hij nog open is: andermans of verbruikte regel is 404.

- De lijst (`GET /api/order-schedules/`) draagt `extra_lines`, `extra_amount` en
  `extra_gaat_mee_met`, zodat de kaart alles in één ronde heeft.

**Query-budget.** De extra's komen uit een prefetch en de prijsbepalende klantgegevens worden per
klant één keer opgehaald en hergebruikt. Wat per kaart overblijft is de prijs van het extra product
en de vraag of de bestelling van de volgende run al bestaat: hooguit drie queries, bewaakt door een
test. Volledig nul zoals het plan noemde haalt dit pad niet; de bulk-prijslookup die de
shop-kaartpagina gebruikt zit in de kaart-commit, niet in deze API.

## Toestanden van de kaart (UI-anker, optie A)

Wordt gebouwd in COMMIT_6; de regels staan hier alvast als contract.

- **Geen extra**: knop "Eenmalig toevoegen" zichtbaar, geen blok.
- **Eén of meer extra's**: blok "Volgende keer extra (eenmalig)" met regels en kruisjes; het bedrag
  per keer toont "+ € X eenmalig".
- **Verbruikt** (run gegenereerd): blok verdwijnt, de regel staat in de bestelling van die dag.
- **Gepauzeerd of wachtend op incasso-bevestiging**: knop uitgeschakeld met uitleg "Eerst hervatten"
  of "Eerst bevestigen".
- **Gestopt**: geen kaart.

## De kaart (COMMIT_6)

Op elke lopende kaart in het blok "Je vaste bestelling" (Mijn bestellingen; tot 5 okt 2026 de pagina Mijn herhalingen) staat een vijfde knop "Eenmalig toevoegen", naast Wijzig,
Sla over, Pauzeer en Stoppen. Hij opent dezelfde productkiezer als de bewerkmodus, in
eenmalig-modus: eigen kop, een uitlegzin, en een klik zet het product meteen klaar via de API. Er
is geen lokale winkelwagen en geen bevestigknop, dus twee waarheden kunnen niet uit elkaar lopen.

De kop van het blok gebruikt `--color-text-accent`, niet `--color-accent`. Een huisstijl-accent mag
licht zijn: dat van Korenschoof (`#ccbc83`) haalt op de witte kaart een contrast van 1.9, ver
onder de 4.5 die tekst nodig heeft. De tekstaccentkleur van diezelfde bakkerij haalt 5.0. Gevonden
door de kaart in de echte huisstijl te renderen, niet in die van de demo-bakkerij.

- **Blok op de kaart**: "Volgende keer extra (eenmalig)" met product, aantal, bedrag en een kruisje
  van 44 bij 44 pixels met een leesbaar label, plus de zin "Volgende keer EUR X, waarvan EUR Y
  eenmalig".
- **Bestelling al gemaakt**: de kaart noemt dat, met de datum waar een nieuwe extra dan aan hangt.
- **Wachtend op bevestiging**: geen knop, wel de uitleg. Gestopt heeft sowieso geen kaart.
- **Verbruikt**: het blok verdwijnt zodra de generator de regel in de bestelling heeft gezet.

Bedragen komen uit de bestaande bulk-prijslookup van de pagina, dezelfde die de vaste regels prijst:
geen tweede prijs-pad en geen query per extra. De JS staat in `recurring_extra.js` en deelt de
fetch-helpers met `recurring.js`; Safari 14 blijft de ondergrens, geen `window.confirm`.

### De kaart sinds 29 sep 2026 (states A/B/C)

"Volgende:" toont de eerstvolgende levering (`volgende_datum`), niet kaal `next_run_date`. Een bestelling
die naar een dag in het verleden verzet is, telt niet meer als volgende (koude blik ronde 4). De regel
"Locatie:" hoort bij dezelfde bestelling (`volgende_locatie`): na een Wijzig van het punt kan de
klaarstaande nog op het oude punt liggen (koude blik ronde 3). In state
B staat eronder "Bestelling {nummer} staat klaar. Iets erbij of eraf kan tot {cutoff}."
(`rec-levering-note`). Het extra-blok staat in `shop/templates/shop/account/_recurring_extra_block.html`:
de gele melding in C (`rec-extra-callout`, brandkit-tokens `--color-warning-bg`/`--color-warning-text`),
het blok "In je bestelling van {dag datum} (eenmalig)" met kruisje ("Haal {product} uit je bestelling
van {dag datum}") in B, en het blok "Extra voor {dag datum} (eenmalig)" voor open extra's. De kiezer
heet "Eenmalig erbij voor {dag datum}". Bedragen incl of excl btw zoals de rest van de kaart. De oude
melding "De bestelling voor ... is al gemaakt" en `bestelling_al_gemaakt` zijn weg. Het API-veld
`extra_gaat_mee_met` blijft de run waar een open extra aan hangt (niet gebruikt door de kaart).

## De bakker en de mail "ingepland" (COMMIT_7)

In het herhalingen-overzicht in de backoffice staat onder de volgende afhaaldatum een regel
"+ eenmalig: 1x Rozijnenbrood" zolang er iets open staat. De bakker ziet dus vóór de run wat er
extra meegaat, met dezelfde prefetch als de klantkaart en alleen binnen zijn eigen tenant.
Sinds v2.99.0 toont het paneel per extra waar hij landt (al in welke klaarstaande bestelling, of
in de bestelling van welke dag), en kan de bakker hem weghalen. Zie `herhaalde-bestellingen.md`,
"Het overzicht en het detailpaneel".

In de mail "Je vaste bestelling is ingepland" krijgt een regel die uit een extra kwam het woord
"(eenmalig)" achter de naam. De bron is `ScheduleExtraLine.consumed_order`, niet een gok op de
volgorde: per verbruikte extra wordt de laatste passende regel gemarkeerd, en vindt hij er geen,
dan blijft er niets gemarkeerd.

## Randgevallen (contract)

- Zelfde product twee keer kiezen: aantal optellen, niet twee regels.
- Product uit assortiment of niet leverbaar op het afhaalpunt: weigeren met de bestaande melding
  uit `template_edit`.
- Dagcap vol voor de volgende run: weigeren met de cap-melding.
- Sla over of Pauzeer nadat een extra is klaargezet: de extra gaat mee naar de nieuwe eerstvolgende
  run (beslissing 1).
  Zat de extra al in een klaarstaande bestelling die vervalt, dan wordt hij weer open gezet (Sla over
  én Pauzeer, via `skip_levering._heropen_extras`; koude blik ronde 2). Een sluiting
  (`closure_cancel`) doet dat nog niet.
- Verzette bestellingen (koude blik ronde 3): de knoppen rekenen op de echte leverdag. De levering-bron
  en Stoppen tellen ook een bestelling met ritmedag in het verleden en leverdag vandaag of later
  (`levering.klaarstaande_links`); het pauzevenster kijkt naar de leverdag (`create.venster_links`),
  dus een naar ná de pauze verzette bestelling blijft staan; Sla over van een bestelling die óp de
  geplande run ligt schuift die run door. De pauze-bevestiging toont ook wat al klaarstaat voor ná de
  pauze (gaat door, met `na_pauze` en de melding "valt na je pauze en gaat gewoon door") en
  "Daarna" noemt de eerste levering die komt.
- De bakker verzet een bestelling naar de dag waar de extra aan hing: die dag is dan gedekt en de
  extra gaat mee naar de volgende run (beslissing 1, 21 sep 2026).
- Stoppen: extra's worden verwijderd.
- Bestelling voor de eerstvolgende afhaal staat al klaar (beslissing 1 bijgesteld 29 sep).
  Tot 29 sep beschreef deze regel een uitgeschakelde knop; die bestond niet, en de melding "is al
  gemaakt" verscheen alleen als `next_run_date` zelf gedekt was, wat na een run bijna nooit zo is.
  Het contract (gebouwd 29 sep 2026):
  - **A, nog niets gemaakt**: blok "Extra voor {dag datum} (eenmalig)", de extra gaat mee met de
    run die straks gemaakt wordt.
  - **B, klaar en te wijzigen**: "Volgende:" noemt die afhaal, met de regel "Bestelling {nummer}
    staat klaar. Iets erbij of eraf kan tot {cutoff}."; de extra gaat direct als aparte regel in
    die bestelling (blok "In je bestelling van {dag datum} (eenmalig)").
  - **C, klaar maar na de cutoff**: gele melding "Je bestelling voor {dag datum} ligt vast.
    Wijzigen kon tot {cutoff}. Wat je nu eenmalig toevoegt, komt in je bestelling van {dag datum}."
    en het blok noemt die latere datum.
  - Online betaalde bestelling (Mollie): valt terug op A voor de run erna; bijbetalen vanuit de
    kaart hoort niet bij deze versie.

## Betrokken bestanden

| Laag | Bestand | Commit |
|---|---|---|
| Model | `recurring_orders/models/extra.py`, `recurring_orders/models/__init__.py` | 1 |
| Migratie | `recurring_orders/migrations/0011_scheduleextraline.py` | 1 |
| Modeltests | `recurring_orders/tests_extra_line_model.py` | 1 |
| Tenant-gate | `audit_checks/tenant_scoping.py` (telling 85 naar 86) | 1 |
| Service | `recurring_orders/services/extra_lines.py`, `recurring_orders/services/template_edit.py` (capaciteitsrefactor), `recurring_orders/tests_services_extra_lines.py` | 2 |
| Generator en stoppen | `recurring_orders/services/generate.py`, `recurring_orders/services/create.py`, `recurring_orders/tests_services_generate_extra.py` | 3 |
| Mail | `notifications/constants.py`, `notifications/context/recurring_orders.py`, `notifications/email_queue/_renderers_recurring.py`, `notifications/email_queue/tasks.py`, `templates/emails/recurring_extra_added.html`, `recurring_orders/tests_services_extra_mail.py` | 4 |
| Serializer en API | `recurring_orders/serializers_extra.py`, `recurring_orders/views_extra.py`, `recurring_orders/views.py`, `recurring_orders/tests_api_extra_lines.py` | 5 |
| Kaartvelden | `recurring_orders/serializers.py`, `recurring_orders/services/mandate_overview.py`, `recurring_orders/tests_api_extra_kaartvelden.py` | 5 |
| Kaart | `shop/templates/shop/account/_vaste_bestelling_lijst.html` (was `herhalingen.html`), `static/js/webshop/recurring_extra.js`, `static/js/webshop/recurring.js`, `templates/webshop/_add_product_modal.html`, `shop/views/recurring.py`, `shop/tests_recurring_extra_card.py` | 6 |
| Levering (bron) | `recurring_orders/services/levering.py`, `recurring_orders/tests_services_levering.py` | 29 sep |
| Extra in bestelling | `recurring_orders/services/extra_in_order.py`, migratie `0015_scheduleextraline_consumed_order_line.py`, `recurring_orders/serializers_extra.py`, `recurring_orders/tests_services_extra_in_order.py`, `recurring_orders/tests_api_extra_lines.py` | 29 sep |
| Mail eenmalig aangepast | `notifications/context/recurring_order_adjusted.py`, `templates/emails/recurring_order_adjusted.html`, `templates/emails/components/_recurring_card.html` (kop) | 29 sep |
| Kaart A/B/C | `shop/views/recurring_levering.py`, `shop/templates/shop/account/_recurring_extra_block.html`, `shop/tests_recurring_levering_card.py` | 29 sep |
| Sla over, Stoppen, Pauzeer | `recurring_orders/services/skip_levering.py`, `stop_levering.py`, `levering_preview.py`, `recurring_orders/views_levering.py`, `recurring_orders/serializers_levering.py`, `templates/emails/auto_recurring_paused.html` | 29 sep |
| Bevestigingen UI | `shop/templates/shop/account/_levering_bevestiging.html`, `_levering_orderkaart.html`, `static/js/webshop/recurring_confirm.js`, `static/css/shop-order-card.css` | 29 sep |
| Wijzig | `recurring_orders/services/levering_wijzig.py`, `recurring_orders/tests_services_wijzig_levering.py`, `static/js/webshop/recurring_edit.js` | 29 sep |
| Backoffice en changelog | `recurring_orders/views.py`, `templates/recurring_orders/overview.html`, `notifications/context/recurring_orders.py`, `templates/emails/components/_product_rows.html`, `CHANGELOG.md`, `recurring_orders/tests_views_overview_extra.py` | 7 |

## Hoe je het test

```
python manage.py test recurring_orders.tests_extra_line_model recurring_orders.tests_services_extra_lines recurring_orders.tests_services_generate_extra recurring_orders.tests_services_extra_mail tests.test_tenant_scoping
```

Sinds 29 sep ook:

```
python manage.py test recurring_orders.tests_services_levering recurring_orders.tests_services_extra_in_order recurring_orders.tests_services_skip_levering recurring_orders.tests_services_levering_preview recurring_orders.tests_services_stop_levering recurring_orders.tests_services_wijzig_levering recurring_orders.tests_services_levering_read_side recurring_orders.tests_pause shop.tests_recurring_levering_card
```

Handmatig (feature-server): een vaste bestelling met een klaarstaande order vóór de cutoff; eenmalig
toevoegen en weghalen (mail), Sla over (bevestiging, order geannuleerd, extra schuift mee), Wijzig
(order verandert mee), daarna hetzelfde na de cutoff (niets aan die order, melding klopt).

## Wat je hier niet moet doen

- Geen datum op een extra regel zetten. Een extra hangt aan "de volgende keer" (beslissing 1).
- Geen tweede open regel voor hetzelfde product forceren; optellen gebeurt in de service.
- Migratie `0011` niet meer wijzigen na merge naar main; correcties via een nieuwe migratie.

Orderkaart in de bevestigingen: een extra die met een vaste regel is samengevoegd krijgt
"waarvan N eenmalig" in plaats van "eenmalig" (`eenmalig_deel` in `order_kaart`; koude blik ronde 4).

Besteltijd: de kaart, de bevestigingen en de mail "eenmalig aangepast" gebruiken
`wijzigen_tot_voor`, de strengste van de bakkerij-cutoff (Mijn bestellingen) en de klant-cutoff
(prijscategorie en account, zoals de checkout). Een klant met 3 dagen besteltijd kan dus niet via
de kaart iets toevoegen wat de checkout al weigert (koude blik ronde 4, besluit van de productowner 3a).

Extra's die de generator meenam tellen op bij de vaste regel van hetzelfde product
(`regels_met_extras`, zelfde samenvoeging als via de kaart); twee regels van één product kan de klant
in Mijn bestellingen niet wijzigen (`price_customer_lines` weigert dat). De extra onthoudt die regel
(`consumed_order_line`, gezet door `consume_extra_lines`). Ze staan dus net zo op de kaart en het kruisje haalt ze eruit zolang
de bestelling te wijzigen is (koude blik ronde 4). Bestellingen van vóór deze wijziging hebben die
koppeling niet; daar blijft de extra buiten de kaart tot de volgende run.

Haalt de klant (Mijn bestellingen) of de balie een extra zelf uit de bestelling, dan volgt de extra
zijn orderregel (`services/extra_regel_bewaking.py`, via signals op `OrderLine`): een verlaging gaat
eerst van het eenmalige deel af (nieuwste extra eerst), een verwijderde regel maakt zijn extra's los
(`consumed_order` leeg, `consumed_at` blijft als historiek). Zo telt Wijzig hem niet meer en schuiven
Sla over en Pauzeer hem niet mee. De eigen services lopen in `eigen_regelwijziging()`. Logt
`recurring_extra_reduced_by_order_edit` / `recurring_extra_removed_by_order_edit` (koude blik ronde 4).
Het verwijder-signaal draait voor élke verwijderde orderregel en kijkt daarom eerst met een kale
bestaansquery of er een extra aan de regel hangt; pas dan volgt de volle query. Eén order of een
hele demo opruimen kost zo geen 7 ms per regel meer (29 nov 2026: demo-clear van 75 s naar 3 s).
