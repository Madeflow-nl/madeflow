# Order-wijziging

## Wat het doet

Klant kan een geplaatste bestelling tot een door de bakker ingestelde grens nog wijzigen (regels, datum, locatie). Voorkomt dat zakelijke klanten 3-4 losse extra bestellingen plaatsen voor één vergeten item. Vervangt voor de bakker handmatig "even iets erbij" via telefoon door een self-service shop-flow.

Plan-bron: `docs/plans/PLAN_ORDER_WIJZIGING.md`. Mockup-anker: `docs/plans/PLAN_ORDER_WIJZIGING_MOCKUP.html`.

Sinds COMMIT_9 (2026-05-16) zit de **cutoff-guardrail** op het service-laag-edit-pad. Toekomstige commits (15-17) hangen er de shop-views aan.

## Cutoff als guardrail

Wijzigen mag alleen binnen dezelfde grens als nieuw bestellen. Twee tenant-instellingen:

- `Tenant.cutoff_time` (TimeField, bv. 18:00, nullable)
- `Tenant.order_cutoff_days` (PositiveSmallInteger 0-7, default 1)

Voorbeeld: cutoff_time=18:00 + order_cutoff_days=1 betekent: pickup van zaterdag mag tot vrijdag 18:00 gewijzigd worden. Daarna alleen via "bel de bakkerij".

Gemodelleerd door:

- `orders/services/cutoff.py::is_cutoff_passed(pickup_date, now, cutoff_time, order_cutoff_days)` - pure functie, geen DB-call. Returnt `True` als cutoff verstreken is voor deze pickup-datum. De caller resolvet de cutoff via `pricing.services.get_effective_cutoff(order.tenant)` (order-edit blijft bewust tenant-only, niet klantgroep/klant-aware) en geeft `cutoff_time` + `order_cutoff_days` door.
- `orders/services/cutoff.py::_earliest_pickup_date(now, cutoff_time, order_cutoff_days)` - DRY-helper die ook door `available_dates.get_available_dates()` wordt gebruikt.

**Fail-closed**: tenant zonder `cutoff_time` (None of leeg) krijgt geen tijd-grens; `is_cutoff_passed` returnt dan `False`. Status-check via `NON_EDITABLE_STATUSES` blijft de enige rem voor zo'n tenant.

**Order zonder `pickup_date`** (None, bv. een bezorgorder - `Order.pickup_date` is `null=True`, "Null for delivery orders"): er is geen ophaal-cutoff om te toetsen, dus `is_cutoff_passed` returnt `False`, net als bij een ontbrekende `cutoff_time`. Dezelfde guard zit in `is_pickup_date_too_early`. Zonder die guard deed de helper `None < date` en gaf een `TypeError` (500 op de wijzig-pagina zodra een klant zo'n order opende). De status-check blijft de rem.

## Service-pad

`orders/services/order_edit.py::OrderEditService` is het entry-punt voor alle edit-operaties.

- `OrderEditService.can_edit(order, now=None, *, cutoff_exempt=False) -> bool` - combineert status-check + cutoff-check. `now` is optioneel (default `timezone.localtime()`). `cutoff_exempt=True` slaat de cutoff-check over (balie-pad, zie hieronder); de status- en pending-modification-blokkades blijven ook dan gelden.
- `OrderEditService._ensure_editable(order, action, *, cutoff_exempt=False) -> None` - raised `OrderEditNotAllowed` als `can_edit` False is. Wordt vooraan elke mutatie aangeroepen. `cutoff_exempt` gaat door naar `can_edit`.
- `OrderEditNotAllowed(ValueError)` - exception. Subclass van `ValueError` zodat bestaande `except ValueError`-handlers in `orders/views/order_api.py` blijven werken (backward-compat).

`_ensure_editable` (via `can_edit`) wordt aangeroepen in:
- `update_pickup_date` / `update_pickup_location` (module-level functies)
- `update_order_lines_for_customer` (klant-pad)

`_ensure_lines_editable` (via `can_edit_lines`) wordt aangeroepen in:
- `OrderEditService.update_order_lines`
- `OrderEditService.add_order_line`

## Bijbetaling activeert geen onbetaalde bestelling (BakteamROOD okt 2026)

Een wijziging op een nog onbetaalde Mollie-bestelling kan een bijbetaling opleveren. De activeringsguard (`_guard_pending_to_processing` in `orders/services/order_status.py`) zette een bestelling vroeger in productie zodra er *een* betaalde Payment was, dus ook een bijbetaling van een paar euro na een verlopen of dubbele wijziging (BTR-2026-0001). Sinds BakteamROOD okt 2026 heeft elke Payment een `purpose`: `order` (de bestelling zelf, ook alle bestaande rijen) of `modification` (bijbetaling, gezet door `create_modification_payment`). Alleen een betaalde `order`-betaling activeert. Bewust geen som-regel ("betaald >= totaal"): die blokkeerde het bedoelde pad "verschil contant bij ophalen", waarbij een wijziging onder de online-grens het totaal boven de al betaalde bestelling tilt (koude blik 22 okt). Een betaalde bijbetaling op een onbetaalde bestelling geeft de bestaande alert "betaling zonder activatie" voor de bakker.

Twee gaten eromheen zijn ook dicht. `create_modification_payment` reserveert de wijziging onder `select_for_update` (tijdelijk pending-id `reservering-...`) vóórdat Mollie wordt gebeld, zodat een tweede gelijktijdige wijziging wordt geweigerd; mislukt de Mollie-call, dan komt de reservering vrij. En `cleanup_expired_pending_modifications` draait na de timeout niet meer blind terug maar verwerkt eerst de echte Mollie-status via `settle_expired_pending_modification` (zelfde pad als de webhook): betaald = wijziging toepassen, mislukt/verlopen = terugdraaien, nog open en annuleerbaar (overboeking) = bij Mollie annuleren en terugdraaien, nog open en niet annuleerbaar = laten staan tot Mollie hem laat verlopen, Mollie onbereikbaar = volgende run opnieuw. Past de wijziging niet meer (order intussen afgehaald of geannuleerd), dan wordt teruggedraaid en krijgt de bakker bij een betaalde bijbetaling de alert "Bijbetaling ontvangen, wijziging niet doorgevoerd" (`modification_not_applied`). Een tijdelijke Mollie- of netwerkfout telt niet als "past niet meer": dan blijft alles staan voor de volgende run, ook als een bakkerij geen Mollie-key heeft (koude blik ronde 2). Zonder lokale Payment (gestrande reservering) wordt direct teruggedraaid.

De klant betaalt het verschil niet dubbel (okt 2026, koude blik golf A). "Opnieuw betalen"
(`payment_retry` in `shop/views/status.py`) rekent het ordertotaal min de betaalde
bijbetalingen (`retry_charge_amount` in `payments/services_modification.py`), voor Mollie en
bitcoin. Die betaling heeft `purpose="order"` en activeert de bestelling dus gewoon. Netto:
een terugstorting op een bijbetaling (ook een die nog loopt) telt niet als betaald. Blijft er
niets over, dan start er geen betaling: de klant ziet "Op deze bestelling staat al genoeg
betaald. De bakker kijkt ernaar en neemt contact met je op." zonder betaalknop (409), en de
bakker krijgt de alert "Betaling ontvangen zonder actieve bestelling".

Vervalt een bestelling met netto betaald geld erop (bijvoorbeeld alleen de bijbetaling), via
`cancel_expired_orders` of via de knop "Aanpassen" op de open-orderkaart
(`laat_open_order_vervallen`), dan krijgt de bakker dezelfde alert (dedup per order), zodat dat
geld niet stil verdwijnt. Eén helper voor beide paden: `orders/services/paid_on_cancel.py`,
faalveilig (een fout in de alert wordt gelogd en stopt de annulering of de cronrun niet).

Na de alert "wijziging niet doorgevoerd" staat de bijbetaling als "Te veel betaald" in de
betaalkaart van de (actieve) bestelling, met de knop "Verschil terugstorten" (sinds 22 nov 2026,
`docs/features/mollie-refund.md` "Verschil terugstorten na verlagen"; de nieuwste betaling gaat
eerst, dus de bijbetaling). Hetzelfde geldt als de bakker een betaalde bestelling verlaagt. Bewijs:
`payments/tests_services_retry_amount.py`, `orders/tests_services_paid_on_cancel.py`,
`orders/tests_cancel_expired.py` en `orders/tests_services_open_order.py`, mutatiegetoetst.

## Dezelfde productregels als de checkout (BakteamROOD okt 2026, B3)

De vraag "mag dit product op deze dag besteld worden" (kalenderdag, actief, eigen besteltijd-ondergrens; niet de dagen bij post) staat in één service: `orders/services/product_rules.py::ensure_products_available`. De checkout (`order_create`) roept hem aan, en het wijzigpad van de klant via `ensure_customer_edit_allowed(order, new_lines)`: aan de buitendeur in `OrderLineUpdateSerializer` (nette 400) en als vangnet in `update_order_lines_for_customer`. Daar gelden de dagregels alleen voor producten die nieuw op de bestelling komen (een bestaande regel mag de klant blijven aanpassen of weghalen); de workshopregels (`boeking_mengfout`, `boeking_betaalfout`) gelden voor de hele nieuwe set. Met `cutoff_exempt` (balie, of doorvoeren na een al betaalde wijziging) valt alleen de besteltijd-ondergrens weg: een betaalde bijbetaling mag niet stranden omdat de klok tijdens het betalen doorliep. `quantity` heeft `max_value=MAX_QUANTITY_PER_LINE`, net als de checkout. Tests: `orders/tests_services_order_edit_product_rules.py`.

## De productkiezer volgt de bestelling, niet de deur uit de winkel (23 nov 2026)

De kiezer "Voeg toe uit assortiment" (`static/js/webshop/_add_product_mixin.js`, gedeeld door bestelling wijzigen, vaste bestelling wijzigen en eenmalig toevoegen) haalt de catalogus op met `?deur=ophalen` of `?deur=post`. `ProductListView` en `CategoryListView` (`api/views/webshop_catalog.py::_postdeur`) laten die waarde vóór de deur uit de sessie gaan; zonder of met een onbekende waarde geldt de sessie, dus de winkel zelf verandert niet. Het wijzigscherm zet `post` alleen bij een postbestelling (`order.shipping_method`, context `per_post`); vaste bestellingen gaan nooit per post en vragen altijd `ophalen`.

Aanleiding: een klant die in de winkel "thuis laten bezorgen" had gekozen, zag in de kiezer van haar afhaalbestelling geen brood en zoetwaren meer (alles met `niet_per_post`), sinds de deuren van 31 okt 2026.

De regel zelf staat ook op de server: op een postbestelling weigert `ensure_customer_edit_allowed` een nieuw product met `niet_per_post` (ook een variant van zo'n product), met dezelfde tekst als de checkout. Een regel die er al stond blijft aan te passen. Tests: `api/tests/test_webshop_catalog_deur.py`, `orders/tests_services_order_edit_product_rules.py`, `shop/tests_order_edit.py` (`per_post`) en `tests-browser/unit/add-product-deur.spec.js`.

## Accountkorting en cadeau bij klantwijziging (26 nov 2026)

**Korting alleen als die bij plaatsen gold.** Een klant met accountkorting kan ook als gast bestellen en de gewone prijs betalen; die bestelling hangt aan hetzelfde klantrecord. `price_customer_lines` (en dus `_calculate_diff` en `update_order_lines_for_customer`) prijsde een nieuw product dan toch met de korting: een extra brood op een betaalde bestelling kostte EUR 0. `create_order` legt vast of de korting gold (`Order.accountkorting_bij_plaatsen`, migratie 0113); `_account_voor_nieuwe_regels` volgt dat veld. Voor een bestelling van vóór de migratie (leeg veld) leest hij het af aan de bestaande regels: lijkt hun stukprijs meer op de groepsprijs dan op de gekorte prijs, dan telt het account niet mee. Alleen kale regels tellen (geen cadeau, verzending, optie, teksttoeslag of nulprijs); zonder vergelijkbare regel of bij gelijke stand blijft het account gelden (oud gedrag). De toeslag kleine bestelling leest altijd het echte account (`_nieuwe_prijs`), anders weigert een wijziging onder de toeslaggrens. De productkiezer telt niet op bij een vaste regel (cadeau, bezorgkosten). De productkiezer van het wijzigscherm zet `catalogBestelling` en vraagt de catalogus met `?bestelling=<id>`; `ProductListView._prijs_account` prijst dan via `account_voor_bestelling`, alleen voor een bestelling van de eigen klant.

**Betaalde cadeauorder aanvullen.** Een cadeau zette alle producten vast. Bij een met Mollie betaalde bestelling (`customer_may_add_to_gift_order`) mag de klant de andere regels nu wijzigen; de cadeauregel staat op het scherm zonder knoppen (`vast`) en moet met hetzelfde aantal in de nieuwe regels blijven (`GIFT_LINE_LOCKED`). Zie `docs/features/broodje-als-cadeautje.md`, bundel C2.

Aanleiding: een klant met 100% accountkorting en een betaalde zondagbestelling met cadeau kon er geen brood bij doen, en een extra brood zou EUR 0 hebben gekost. Tests: `orders/tests_services_wijzig_korting_cadeau.py`, `gifts/tests_services_cadeau_aanvullen.py`, `payments/tests_modification_payment.py` (`CalculateDiffDiscountTests`).

## Aantal wijzigen houdt de meerprijs van opties (29 nov 2026)

Bewerkschermen (tafel, afhaal aan de balie, backoffice, agent) sturen bij een aantalswijziging de getoonde stukprijs `unit_price_incl_vat` mee. Bij een B2C-regel is dat de incl-snapshot van alleen het product (ADR-0006); opties en tekstkosten staan er los naast. `update_order_lines` rekende daarmee het regeltotaal opnieuw uit, zodat de meerprijs van een optie bij elke tik op plus of min wegviel (gezien op testbakker-feature: brood + gesneden van EUR 6,09 naar EUR 5,00). `order_line_pricing.stukprijs_incl_bij_bewerken` telt ze er weer bij: bij ongewijzigde prijs exact de stukprijs van het bestelmoment (`unit_price` excl bevat de opties al), bij een nieuwe productprijs die prijs plus de opties. B2B-regels (geen incl-snapshot) blijven ongemoeid. Regels die al verkeerd zijn bijgesteld, worden niet hersteld. Tests: `orders/tests_services_optieprijs_bewerken.py`.

## Backoffice-line-edit: cutoff-exempt

`add_order_line` neemt optioneel `selected_option_ids` en `custom_text` (tekst sinds 3 okt 2026, met dezelfde regel en toeslag als `create_order` via `schone_custom_text`/`apply_custom_text`). Samenvoegen met een bestaande regel gebeurt alleen bij hetzelfde product, dezelfde prijs, dezelfde opties en dezelfde tekst; een stuk zonder tekst gaat dus nooit stil in een regel met "Voor opa" erop.

`update_order_lines` en `add_order_line` lopen via de versoepelde poort `OrderEditService.can_edit_lines` (`_ensure_lines_editable`), niet via `can_edit`. Die poort negeert de cutoff op niet-terminale orders (processing/pending): baliepersoneel mag aan de balie nog een regel toevoegen aan een al-betaalde (mollie) order, ook nadat de bestel-cutoff verstreken is. De cutoff blijft een rem op klant-self-service.

Hard geblokkeerd blijft ook daar: `delivered` / `cancelled` / `refunded`, `completed` (tenzij on_account zonder factuur, zie `completed-onaccount-edit.md`), en een lopende Mollie-bijbetaling (`has_pending_modification`).

Test: `orders.tests_order_edit_cutoff_exempt.LineEditCutoffExemptTests`.

## Backoffice-datum-wijzigen: cutoff-exempt (sinds 2026-06-05)

`update_pickup_date` accepteert een `cutoff_exempt`-keyword (default `False`). De backoffice-orderdetail-POST (`orders/views/order_detail.py`) geeft `cutoff_exempt=True` mee: de balie mag een afhaaldatum verzetten ook nadat de bestel-cutoff verstreken is - dezelfde lijn als de regel-edits hierboven. Scenario: een klant belt "ik haal het vandaag niet, mag het morgen?" en de balie verzet de datum, ook al kan de klant dat zelf niet meer via de shop.

De klant-API (`orders/api/order_edit_views.py`, `actor_type=CUSTOMER`) laat `cutoff_exempt` op `False` staan en blijft dus cutoff-gebonden. Hard geblokkeerd blijft ook op het balie-pad: `delivered` / `cancelled` / `refunded` en een lopende Mollie-bijbetaling (`has_pending_modification`). De capacity-delta-check op de nieuwe datum loopt in beide gevallen.

Een **gesloten dag** (feestdag/sluiting) blijft, anders dan de cutoff, ook op het balie-pad hard geblokkeerd (sinds `fix(orders)` 2026-06-09): `update_pickup_date` weigert een datum die in `blocked_dates_for` zit (fail-closed vangnet) en `OrderDetailEditForm` doet dezelfde check aan de buitendeur voor een nette veld-fout. Dit dichtte het gat dat `update_pickup_date` - anders dan de zuster-functie `update_pickup_location` - geen sluitings-check deed. Zie `docs/features/sluitingen-en-meldingen.md` voor de enige bron `blocked_dates_for`.

`update_pickup_location` / `update_order_lines_for_customer` lopen (nog) wel via `can_edit` zonder exemptie en zijn dus cutoff-gebonden.

Foutafhandeling: de backoffice-POST vangt `OrderEditNotAllowed` en `ValueError` (capaciteit vol) op en toont de reden als nette melding, in plaats van een 500 ("Er ging iets mis").

**Toch doorzetten bij een volle dag (sinds 26 nov 2026).** Strandt een datumwijziging op capaciteit (product of deegpot), dan redirect de POST naar de orderdetail met `?toch_datum=<datum>` (gelezen via `TochDatumForm`). Gaan er een locatie of tijdsblok mee, dan komen die als `toch_locatie` en `toch_blok` in dezelfde query, en een al bevestigd vol tijdsblok als `toch_blok_vol`. De afhaalkaart toont dan "Toch verplaatsen", met of zonder klantmail. Dat formulier staat bewust buiten de `pickupSlotEdit`-component, omdat die zijn velden in de hele component zoekt en anders het gewone Opslaan zou overnemen. De knop stuurt dezelfde poging opnieuw met `force_date_capacity=true`. Dat is een eigen vlag, los van `force_capacity_override` (vol tijdsblok): de twee overrulen elkaar niet. `update_pickup_details(force_capacity=...)` geeft hem alleen voor `ActorType.STAFF` door aan `_apply_pickup_date`, die dan `validate_capacity_delta` overslaat. Hetzelfde geldt voor `_apply_pickup_location`: bij locatie plus datum toetst die stap al op de nieuwe datum. Gesloten dag en dubbele levering blijven hard. De audit-log `pickup_date_changed` krijgt `forced: true`.

**Verplaatsen binnen dezelfde deegbak (sinds 26 nov 2026).** `pool_shortages` laat een wijziging door als de order niet meer deeg vraagt dan hij zelf al in een bak heeft die ook de nieuwe dag bedient (`_eigen_grammen_terug`). Dat geldt ook als de bak al overboekt is, bijvoorbeeld door winkeldeeg uit de productiematrix. Zo blijft een verplaatsing van do naar vr binnen dezelfde bak, of een verlaging, nooit hangen op "nog 0.0 kg". Een verplaatsing naar een dag uit een andere bak krijgt niets terug en wordt gewoon getoetst. Tests: `orders/tests_capacity_delta_dough_pool_verplaatsen.py`.

Tests:
- `orders.tests_pickup_date_change.PickupDateCutoffExemptTests` - datum-wijzigen balie (cutoff-exempt) vs klant (cutoff-gebonden).
- `orders.tests_pickup_date_change.PickupDateChangeViewErrorTests` - geweigerde wijziging geeft melding + redirect, geen 500.
- Gesloten-dag-weigering in twee lagen: `UpdatePickupDateTests.test_closed_day_raises_and_does_not_change` (service), `PickupDateChangeViewErrorTests.test_closed_day_does_not_half_save` (view) en `orders.tests_forms.test_closed_day_for_location_invalid` / `test_closed_via_announcement_invalid` (form).

## Wijzigingshistorie in de Logs-tab (AuditLog)

De Logs-tab op de orderdetail (`templates/orders/detail/_tab_logs.html`) toont naast de statushistorie en split-logs ook de **Wijzigingshistorie**: de `AuditLog`-events van deze order (afhaaldatum/-locatie/-tijdsblok gewijzigd, regel toegevoegd/verwijderd/aangepast, bewerkt-na-afronding).

- Query: `orders/views/order_detail_query.py::order_audit_logs(tenant, order)` - tenant-gescopet, newest-first, `select_related("actor_user")` tegen N+1.
- Weergave: fragment `templates/orders/detail/_audit_logs.html` + de filter `order_tags.audit_description(entry)` die `action` + `field_changes` naar een NL-regel vertaalt. Onbekende acties vallen terug op de ruwe actie-naam (nooit een crash).
- Attributie: backoffice-mutaties loggen als `actor_type=STAFF` op naam van de medewerker; de klant-API als `CUSTOMER`; cron/systeem als `SYSTEM`. Een entry zonder `actor_user` toont het actor-type-label.

Tests: `orders.tests_audit_display.AuditDescriptionTests` (filter per actie) + `PickupDateCutoffExemptTests.test_logs_tab_shows_date_change` (render-check).

## Klant-mail bij datum-wijziging: bevestig-modal + toast

Wijzigt de balie de afhaaldatum in de afhaalkaart (`_pickup_card.html`) en klikt op Opslaan, dan verschijnt een bevestig-modal (`_modal_pickup_mail.html`): **Ja, klant mailen** / **Niet mailen** / **Annuleren**. De keuze zet het hidden veld `notify_customer` ("true"/"false") en submit het form opnieuw via `requestSubmit()`, zodat de bestaande slot-vol-check daarna nog loopt.

- Form: `OrderDetailEditForm.clean_notify_customer` coerct naar bool. Fail-safe default **True** (mailen) bij een ontbrekend/leeg veld, zodat een submit zonder JS het bestaande gedrag houdt. Alleen een expliciete "false" onderdrukt.
- Service: `update_pickup_date(..., send_customer_mail=bool)`. Bij `False` blijft `pickup_date_changed_sent_at` op None: de mutatie + audit-log + production_date-herberekening gebeuren wel, alleen de mail gaat niet uit.
- Toast: bij verzonden mail "...De klant is per mail geïnformeerd over de nieuwe afhaaldatum."; bij onderdrukt "...Er is geen mail naar de klant gestuurd."; anders de generieke "Afhaalgegevens bijgewerkt."
- De modal triggert alleen bij een echte datum-wijziging (Alpine `_dateChanged`), niet bij een locatie- of tijdsblok-only wijziging. De klant-API (`order_edit_views.py`) raakt dit niet en mailt zoals voorheen.

Tests: `PickupDateChangeViewErrorTests.test_toast_mentions_mail_when_notified` / `.test_toast_when_mail_suppressed`, `UpdatePickupDateTests.test_send_customer_mail_false_skips_email`, `OrderDetailEditFormTest.test_notify_customer_*`.

## Gesloten dag: valideren vóór opslaan (geen halve save)

Datum, locatie en tijd worden samen opgeslagen via `update_pickup_details`.
Ook een behouden tijd moet op het nieuwe doel bestaan en capaciteit hebben.
Het formulier bewaart het verschil tussen een ontbrekend tijdveld en expliciet
leegmaken. De klantserializers toetsen hetzelfde doel; een latere race geeft
HTTP 409. Mail volgt pas na commit en bevat de definitieve locatie en tijd.
De datum-mailkeuze blijft los van locatiemail: de toast noemt die locatiemail
ook wanneer de medewerker de datum-mail onderdrukt. Tests:
`orders/tests_forms_pickup_destination.py`.

Regelbewerkingen (backoffice, klant en toevoegen) vergrendelen en herlezen
dezelfde order vóór hun capaciteitscontrole. Zo kunnen een datumverplaatsing
en een aantalwijziging elkaar niet via tegengestelde order-/deegpotlocks
blokkeren. De bestaande status-, factuur- en klantgrenzen worden op de actuele
databaseversie getoetst. PostgreSQL-regressies:
`orders/tests_services_order_edit_concurrency_pg.py`.

De locatie moet open zijn op de gekozen afhaaldatum (`PickupLocation.open_days`, ISO-weekdagen). Die check zit in `OrderDetailEditForm.clean()` (cross-field, vóór elke mutatie), niet meer in de view. Daardoor wordt bij een gesloten-dag-combinatie niets opgeslagen en komt er één duidelijke melding op `pickup_date` - eerder sloeg de view de datum al op en faalde daarna de locatie-check, wat een halve opslag + verdwenen toast gaf.

UX in de afhaalkaart (`_pickup_card.html`):
- Elke locatie-`<option>` draagt `data-open-days`. De Alpine-methode `checkOpenDay()` toont **live** (bij datum- of locatie-wissel, en bij laden) een rode `form-error`-melding zodra de combinatie op een gesloten dag valt - nog vóór opslaan.
- De Opslaan-knop is `:disabled` zolang die waarschuwing staat (`.bo-btn:disabled` = grijs), en `onSubmit` blokkeert ook nog client-side. De form-validatie is de server-backstop (non-JS / race).
- Weekdag-bepaling client-side via een lokale `new Date(y, m-1, d)` (geen UTC-shift).

De klant-API houdt z'n eigen open_days-check in `order_edit_serializers.py` / `order_edit.py` (los van de backoffice-form).

Bekende beperking: het kale `<input type="date">` kan losse gesloten dagen niet onselecteerbaar maken; een rijkere beschikbaarheids-kalender (zoals de webshop-checkout) staat als los idee in de tracker.

Tests: `OrderDetailEditFormTest.test_closed_day_for_location_invalid` / `.test_open_day_for_location_valid`, `PickupDateChangeViewErrorTests.test_closed_day_does_not_half_save`.

## Hoe je het test

```
python manage.py test orders.tests_cutoff orders.tests_order_edit --keepdb -v0
```

Test-namen:
- `tests_cutoff.IsCutoffPassedTests` - pure-function-tests voor verschillende tijd/datum-combinaties + None-handling (zowel `cutoff_time=None` als `pickup_date=None`)
- `tests_order_edit.CanEditGuardrailTests` - 4 tests voor `can_edit()` en de raise-paden

## Capacity-check op edit-pad (sinds COMMIT_10)

Een naïeve aanroep van `_validate_capacity` (uit `order_create.py`) op het edit-pad zou een **dubbeltelling** veroorzaken: de eigen order zit al in `get_ordered_quantity` (status `processing` is countable). Een no-op-wijziging "5 broden naar 5 broden" zou dan onterecht falen op cap.

`orders/services/capacity.py::validate_capacity_delta(order, new_lines, new_pickup_date=None)` lost dit op:

- Telt eigen order-bijdrage uit `get_ordered_quantity` af voordat de cap-vergelijking gebeurt.
- Bij **datum-shift** (`new_pickup_date != order.pickup_date`): geen aftrek (eigen order zit nog niet op de nieuwe datum).
- Per `capacity_root` (parent voor variants).
- Skipt cap-check bij `cap is None` (onbeperkt).
- Geen pickup_date (delivery-orders): skip.

Aangeroepen in:
- `OrderEditService.update_order_lines` (vervangt alle lines)
- `OrderEditService.add_order_line` (voegt 1 lijn toe)
- `update_pickup_date` (datum-shift naar nieuwe dag)

Voorbeeld: order heeft 5 broden op zaterdag. Andere klanten: 10 broden. Cap=20. Klant wijzigt naar 7:
- `get_ordered_quantity` op zaterdag = 15 (5 eigen + 10 andere)
- `own_old` = 5 (eigen zat in totaal)
- `available` = 20 - (15 - 5) = 10 (cap minus de 10 van anderen)
- `requested` = 7 → 7 ≤ 10 → ok

Bij datum-shift naar zondag (eigen order nog op zaterdag):
- `get_ordered_quantity` op zondag = 18 (alleen anderen)
- `own_old` = 0 (gelijk niet, eigen zit op zaterdag)
- `available` = 20 - (18 - 0) = 2
- `requested` = 5 → 5 > 2 → faalt

**Wat niet groeit, wordt niet getoetst (sinds 19 dec 2026).** Een regel met
`requested <= own_old` op dezelfde dag claimt niets nieuws en geeft nooit een
capaciteitsfout, ook niet als de dag intussen vol is of de bakker de daglimiet op
0 heeft gezet. Aanleiding: de kerstkrans stond van 18 t/m 31 dec op 0, en elke
klant die er al een had kon daarna ook zijn brood niet meer ophogen (de krans
gaf "nog 0 beschikbaar (gevraagd: 1)"). Per root alleen op dezelfde dag (een
datumwissel is een nieuwe claim); per voorraadpot altijd, want de voorraad heeft
geen dag. Alleen voor een order in `COUNTABLE_STATUSES`: een mislukte betaling
houdt niets vast. De deegpot kende deze regel al (`_eigen_grammen_terug`).
Schuift een regel van een variant naar het hoofdproduct (rootsom gelijk) en heeft
het hoofdproduct een eigen voorraadmuur, dan is de root niet vrij: die muur
toetst alleen de engine per root.
Ophogen, een nieuwe regel en een datumwissel blijven gewoon begrensd. Tests per
ingang (delta-check, backoffice/wholesale, webshop, agent, kassa) in
`orders/tests_capacity_delta_niet_groeiend.py`.

## Payment-settings: min-bedrag voor online betalen (sinds COMMIT_12)

`payments.TenantPaymentSettings` is een 1-op-1 met `core.Tenant` met één veld: `min_online_payment_amount` (DecimalField, default `5.00`). Beheerd via de backoffice settings-tab `Bedrijf > Betalingen` (alleen owner-rol).

Auto-create via `payments/signals.py::create_payment_settings` (post_save op Tenant). Bestaande tenants zijn via data-backfill in migratie `0002_tenant_payment_settings` aangevuld.

**Helper** `payments.helpers.payment_threshold.requires_online_payment(amount, tenant) -> bool`:

```python
from payments.helpers.payment_threshold import requires_online_payment

if requires_online_payment(delta_amount, order.tenant):
    # boven grens: direct online betalen via Mollie (komt in COMMIT_13)
    ...
else:
    # onder grens: bij ophalen
    ...
```

Wordt vanaf COMMIT_13 gebruikt door de Mollie-bijbetaal-flow voor wijzigingen. Een aparte commit/plan kan 'm later in de checkout-flow trekken.

**UI**: backoffice tab `/settings/betalingen/` - één veld + opslaan-knop. `RoleRequiredMixin(ROLE_OWNER)` zorgt dat alleen tenant-eigenaar kan wijzigen.

## Shop edit-pagina (sinds COMMIT_14)

Klant-facing pagina op `/account/bestellingen/<id>/wijzig/` waar de klant per
order de vier states ziet en (vanaf COMMIT_15-17) daadwerkelijk kan muteren.

**View**: `shop/views/order_edit.py::shop_order_edit`. Login-required +
tenant-scoped via `Order.objects.for_tenant(request.tenant).filter(customer=
account.customer)`. **Geen 403** bij vreemde orders - altijd 404 om
user-enumeration te voorkomen (conform `shop_recurring_orders` patroon).

**Template**: `shop/templates/shop/account/order_edit.html`. Page-scoped
`<style>` block (zelfde patroon als `bestellingen.html`), K5 CSS-vars. Vier
conditional branches op basis van view-context:

- `has_pending` -> banner "Bezig met betaling" + read-only summary
- `non_editable_status` -> banner "al opgehaald of afgerond" + read-only summary
- `beyond_cutoff` -> banner "Wijzigen niet meer mogelijk" + read-only summary
- editable (default) -> velden + producten-lijst + Opslaan-knop (disabled in
  COMMIT_14, wordt enabled in COMMIT_15-17 per actie)

State-evaluatie zit in de view, niet in de template: 1 plek single-source-of-truth.

**Link in overzicht**: `shop/templates/shop/account/bestellingen.html` heeft
per regel een "Bekijken/wijzigen"-link naast "Bestel opnieuw". Altijd zichtbaar
zodat de klant onafhankelijk van zijn cutoff-state op de pagina komt en zelf
de juiste copy ziet.

### Hoe je het test

```
python manage.py test shop.tests_order_edit --keepdb -v0
```

8 tests in `shop/tests_order_edit.py`:
- `AccessAndPermissionTests` (3) - anoniem redirect, tenant-isolation, andere-klant-404
- `StateRenderTests` (4) - elke state-banner / copy
- `OverviewLinkTests` (1) - link op bestellingen-overzicht aanwezig

## Pickup-datum wijzigen (sinds COMMIT_15)

Klant kan op de shop edit-pagina de pickup-datum verschuiven. Endpoint:
`POST /api/orders/edit/<id>/pickup-date/` met body `{"pickup_date": "YYYY-MM-DD"}`.

### Pad

`shop/templates/shop/account/order_edit.html` -> Alpine `orderEdit()`
component (`static/js/webshop/order_edit.js`) -> `OrderEditViewSet`
(`orders/api/order_edit_views.py`) -> `PickupDateUpdateSerializer`
(`orders/api/order_edit_serializers.py`) -> service-laag
`update_pickup_date()` (`orders/services/order_edit.py`, bestaat sinds
COMMIT_9 met audit-log + capacity-delta + cutoff-fail-closed).

### Validaties (twee lagen, ADR-0002)

Serializer checkt: datum niet in verleden, status editable, geen pending
modification, cutoff niet verstreken op huidige datum, datum beschikbaar
voor locatie (`is_pickup_date_available`), capacity-delta vrij op nieuwe
datum. Service-laag voert `_ensure_editable` + `validate_capacity_delta`
nogmaals uit als fail-closed vangnet.

### Permission

`orders/permissions.py::IsOrderOwner` - alleen de klant op de order's
`CustomerAccount` mag muteren. Staff-acties lopen via backoffice, niet via
deze API. 404 bij andere tenant, 403/404 bij andere klant.

### Audit-log

`actor_type=ActorType.CUSTOMER`, `actor_user=request.user`. Entry leeft in
`core.AuditLog` met action `pickup_date_changed`.

### Tests

```
python manage.py test orders.tests_order_edit_api --keepdb -v0
```

11 tests in `orders/tests_order_edit_api.py`:
- `PickupDateSerializerTests` (3) - valide datum, datum in verleden, cutoff verstreken
- `PickupDateEndpointTests` (8) - auth, tenant-iso, customer-iso, status-block, pending-block, audit-write, response-format, capacity-overflow

## Guest account-prompt (sinds COMMIT_19)

Op `/bevestiging/<token>/` (confirmation) en `/bestelling/<token>/`
(order_status) ziet een **guest** klant een banner "Bewaar je bestelling -
maak een account aan". Ingelogde users zien het blok niet.

### Hergebruik via partial

`templates/webshop/_account_prompt.html` is een **partial** met het Alpine
`accountBlock()` component (form/success/exists state). Confirmation en
order_status doen beide `{% include "webshop/_account_prompt.html" %}`.

De partial werd geextract uit confirmation.html (waar het account-blok al
zat). Voorkomt duplicate-component drift tussen de twee pagina's.

### Cutoff-tekst dynamisch in copy

Partial leest `cutoff_text` context-var. Wanneer aanwezig, toont een extra
regel: "**Bonus:** je kunt deze bestelling ook nog wijzigen, [cutoff_text]".
Helper `notifications.context._helpers._get_cutoff_text(order, tenant)` bouwt
de tekst ("de dag voor je afhaaldag voor 18:00 uur" etc.) op basis van
`tenant.cutoff_time` + `tenant.order_cutoff_days`. Bij ontbrekende cutoff:
leeg, regel niet getoond.

### Account aanmaken loopt via de mailbox (sinds R1)

Vervangt de oude inline-flow (wachtwoord op de bevestigingspagina, 409 +
`login_url` bij een bestaand mailadres, direct ingelogd). `create_consumer_account_view`
maakt niets meer aan: hij mailt hoogstens een uitnodiging naar het e-mailadres
dat al aan de klant van de order hangt en antwoordt altijd hetzelfde (200,
geen enumeratie-orakel). Het account ontstaat pas op `/account/aanmaken/<token>/`
(`accounts.views.shop_auth.shop_account_setup`, token 24 uur geldig,
tenant-gebonden). De partial toont na de POST de "check je mailbox"-staat.
Reden: `docs/audit/REDTEAM_2026-08-19.md` R1 (wie het e-mailadres van een klant
kende kon inloggen op diens klantrecord). De `state='exists'`-tekst blijft
bestaan voor de pagina-render als de klant al een account heeft (`has_account`).

### Context-contract

Beide views (`confirmation`, `order_status`) leveren:
- `has_account` (bool) - Alpine-state default
- `account_email` (str) - in exists-tekst
- `create_account_url` (str) - POST endpoint
- `cutoff_text` (str) - optionele wijzig-uitleg

Order_status toont de partial **alleen** als `create_account_url` aanwezig
EN user niet ingelogd. Confirmation toont altijd (de partial-Alpine-state
handelt zelf de exists-flow).

### Tests

```
python manage.py test shop.tests_account_prompt --keepdb -v0
```

5 tests in `shop/tests_account_prompt.py`:
- ConfirmationPromptTests (3): guest ziet prompt, cutoff-tekst, 409+login_url bij bestaand mail
- OrderStatusPromptTests (2): guest ziet prompt, ingelogde user ziet hem niet

## Wijzigingsmail (sinds COMMIT_18)

Na een succesvolle regels- of locatie-wijziging via de shop API wordt een
bevestigingsmail "Wijziging verwerkt" naar de klant gestuurd. Standaard aan,
klant kan uitschakelen via een checkbox onder de Bevestig-knop.

### Renderer + template

- `notifications/email_queue/_renderers.py::render_order_modified`
- `templates/emails/order_modified.html` (extends base_email + components,
  hergebruikt `_order_card`, `_pickup_block` / `_delivery_block`,
  `_contact_block`)
- Context-builder: `notifications/context/order_lifecycle.py::build_order_modified_context`
  (overerft van `build_order_confirmation_context`, vervangt subject + intro_text)
- Registry-key: `order_modified` in `notifications/email_queue/tasks.py`

### ViewSet-integratie

- `OrderLineUpdateSerializer.send_confirmation_mail` (BooleanField, default True)
- `LocationUpdateSerializer.send_confirmation_mail` (idem)
- Helper `_enqueue_modified_mail(order, action=...)` in
  `orders/api/order_edit_views.py`. Idempotency-key:
  `f"order-modified:{order_id}:{action}:{seconde-timestamp}"`.
- **Fail-soft**: bij broker-connectie-fout (Celery down) wordt de save NIET
  teruggedraaid. Klant ziet 200, mail komt niet. Voorkomt dat een Redis-blip
  een geslaagde DB-mutatie als 500 oplevert.

### Datum-edit krijgt geen wijziging-mail

`update_pickup_date()` had al een eigen `pickup_date_changed` mail-flow uit een
eerder pad (`notifications.services.send_pickup_date_changed`). Die blijft
ongewijzigd om dubbele mails bij datum-edit te voorkomen.

### Bakker-trigger (sinds COMMIT_18b)

Bakker-wijzigingen via backoffice `/orders/<id>/` triggeren `send_order_modified`
(bestaande synchrone mail-flow) **alleen na expliciete "Opslaan"-klik**.

**JS-flow:**
- "+ Toevoegen" (product-modal): producten worden direct opgeslagen op DB,
  **geen mail**. UI markeert `hasUnsavedChanges = true` en toast vraagt
  bakker om Opslaan te klikken om de klant te informeren.
- "Opslaan" (qty/prijs-batch): bulkt alle wijzigingen, na succes 1 mail
  via `api_notify_order_modified` endpoint -> `send_order_modified()`.

Reden: bakker doet vaak meerdere acties (product toevoegen + qty wijzigen
+ prijs aanpassen) in 1 sessie. Per actie een mail = klant-spam. Door alle
acties pas bij "Opslaan" te bundelen krijgt klant 1 mail per logische
edit-sessie.

**Scope-keuze:** datum- en locatie-wijziging via `order_detail.py`-POST houden
hun bestaande mails (`pickup_date_changed` + `pickup_location_changed`) -
elke save = 1 mail, klant kan in theorie 2 mails krijgen bij combinatie
"wijzig datum + lines". Mocht dit klant-feedback krijgen, dan los samenvoegen
in latere refactor.

**Niet meer aanwezig (COMMIT_18b initieel was duplicaat):**
de `order_modified_by_staff` renderer/template + `_enqueue_modified_by_staff_mail`
helper zijn verwijderd. De bestaande `send_order_modified` flow doet
hetzelfde via een eenvoudiger pad.

### Tests

```
python manage.py test notifications.tests_order_modified --keepdb -v0
```

8 tests in `notifications/tests_order_modified.py`:
- `OrderModifiedRendererTests` (5) - subject/html/plain output, MailgunPermanent op missing data + tenant-mismatch + order-not-found, registry-registratie
- `OrderModifiedEnqueueTests` (3) - toggle aan/uit voor lines, toggle aan voor location

## Pickup-locatie wijzigen (sinds COMMIT_17)

Klant kan op de shop edit-pagina pickup-locatie wisselen via dropdown.
Endpoint: `POST /api/orders/edit/<id>/location/` met body
`{"pickup_location_id": N}`.

### Pad

`order_edit.html` -> Alpine `orderEdit().saveLocation()` -> `OrderEditViewSet.update_location`
-> `LocationUpdateSerializer` -> module-level `update_pickup_location()` in
`orders/services/order_edit.py` (analoog aan `update_pickup_date`).

### Validaties (twee lagen)

Serializer checkt: locatie bestaat + tenant-isolation
(`PickupLocation.objects.for_tenant(tenant)`), order editable, niet pending,
cutoff niet verstreken, **locatie open op huidige pickup-datum** via
`is_pickup_date_available(date, location, tenant)`, cap-delta OK. Service-laag
herhaalt tenant-check + open-days-check + cap als fail-closed vangnet.

**Geen automatische datum-aanpassing** bij locatie-conflict. Copy in error:
"Kies eerst een andere datum, dan kun je de locatie wijzigen". UX-keuze:
expliciet > magisch.

### UI

Dropdown alleen zichtbaar als tenant **> 1 actieve locatie** heeft. Bij 1 locatie:
geen Wijzig-knop (zinloos). Default `selectedLocationId = currentLocationId`,
Opslaan disabled tot keuze verandert.

### Tests

```
python manage.py test orders.tests_order_edit_api.LocationUpdateEndpointTests --keepdb -v0
```

7 tests in `orders/tests_order_edit_api.py::LocationUpdateEndpointTests`:
valid change, andere-tenant-locatie-400, locatie-dicht-400-met-copy, status-block,
pending-block, audit-write, andere-klant-404.

## Regels wijzigen (sinds COMMIT_16)

Klant kan op de shop edit-pagina regels muteren: qty aanpassen, regel verwijderen,
nieuwe regel toevoegen. Endpoint:
`POST /api/orders/edit/<id>/lines/` met body `{"lines": [{"product_id": N, "quantity": M}, ...]}`.

### Pad

`shop/templates/shop/account/order_edit.html` -> Alpine `orderEdit()` component
(in `static/js/webshop/order_edit.js`) -> `OrderEditViewSet.update_lines` ->
`OrderLineUpdateSerializer` -> Mollie-routing of direct via
`OrderEditService.update_order_lines_for_customer()` (nieuw in
`orders/services/order_edit.py`).

### Prijs-bescherming (ADR-0002)

`_LineInputSerializer` heeft alleen `product_id` + `quantity`. Onbekende
velden (unit_price, price, price_override) worden silently genegeerd. De
nieuwe service `update_order_lines_for_customer` heeft expliciet **geen**
`price` parameter in zijn signature - prijs wordt intern berekend via
`resolve_price(product, customer.price_category)`. Fail-closed test
verifieert dat de service-signature die parameters niet accepteert.

### Mollie-routing in viewset

Voor `order.payment_method == "mollie"`:
- `diff < 0` (verlaging): **400** met copy "Verlaging via wijzigen niet mogelijk - annuleer en bestel opnieuw". Klant moet annuleer-flow gebruiken (refund-pad).
- `diff > 0 && requires_online_payment(diff, tenant)`: pending-modification via
  `create_modification_payment()` (COMMIT_13). Response heeft `redirect_url`
  naar Mollie checkout. Lines blijven ongewijzigd tot webhook-paid promote.
- `diff > 0 && diff <= min`: direct effectief (geen Mollie nodig).

Voor `payment_method == "bitcoin"` (okt 2026, koude blik BakteamROOD golf A) geldt
hetzelfde, behalve een verschil op of boven de grens: bitcoin kent geen bijbetaling, dus
**400** "Deze bestelling is al online betaald. Wil je er meer bij bestellen, neem dan
contact op met de bakker." Daarvoor kon een bitcoin-bestelling onbeperkt omhoog, met het
verschil alleen op de pakbon. Bekend restpunt (Mollie en bitcoin, besluit van de productowner 23 okt):
de grens geldt per wijziging, dus kleine stapjes tellen niet op; het openstaande bedrag
staat op de pakbon en wordt aan de balie geïnd. Een opgetelde grens vraagt dat de open
betaallink vervalt bij een wijziging en dat deelbestellingen het gedekte bedrag meetellen;
dat is een eigen plan (vault).

Vangnet in de service (`orders/services/prepaid_edit.py`, aangeroepen vanuit
`update_order_lines_for_customer`): een online vooruitbetaalde bestelling (mollie of
bitcoin) gaat via het klantpad niet omlaag en niet omhoog op of boven de grens, behalve
in het afrondpad na een betaalde bijbetaling (`cutoff_exempt=True`). Bewijs:
`orders/tests_services_prepaid_edit.py` (mutatiegetoetst).

Voor de overige methodes (on-account, cod): altijd direct via service.

### Audit

Per delta een AuditLog-entry: `line_added`, `line_removed`,
`line_quantity_changed`. `actor_type=CUSTOMER`, `actor_user=request.user`.

### Frontend (Alpine)

Hetzelfde `orderEdit()` component dat datum doet (COMMIT_15) krijgt nu
extra state: `lines[]`, `catalog[]`, `addProductId`, `linesSaving`. Stepper
per regel (`incQty/decQty`), `removeLine(idx)`, `loadCatalog()` lazy fetch
van `/api/products/`, `addLineFromDropdown()` om uit catalog te kiezen.
`saveLines()` post de complete set; bij `redirect_url` in response:
window.location naar Mollie.

### Tests

```
python manage.py test orders.tests_order_edit_api --keepdb -v0
```

14 nieuwe tests in `OrderLinesSerializerTests` + `OrderLinesEndpointTests`:
prijs-tweak-bescherming, qty change/add/remove, cap-overflow,
Mollie-decrease-blocked, Mollie-increase-below-min direct,
Mollie-increase-above-min pending, pending-block, fail-closed service-signature.

## Mollie-bijbetaal-flow voor wijzigingen (sinds COMMIT_13)

Wanneer een wijziging een **diff > `min_online_payment_amount`** oplevert, mag de
mutatie niet direct doorgevoerd worden. Pas na betaling promoveert de pending
data naar werkelijke regels. Onder die grens wordt direct gemuteerd zonder Mollie.

De Mollie-betaling rekent **alleen het verschil** af (`amount=diff` wordt
expliciet aan `PaymentService.create_payment` meegegeven, met omschrijving
"Bijbetaling bestelling X"). Zonder die parameter zou `create_payment` op de
volledige `order.total` terugvallen en zou een klant die de order al betaald
heeft het oorspronkelijke bedrag nogmaals betalen.

### State op `Order`

Drie velden vormen samen het pending-modification-record:

- `pending_modification_data` (JSONField) - de voorgenomen nieuwe lines + `diff_amount` als string.
- `pending_payment_id` (CharField max=64, indexed) - Mollie-`tr_…`-id van de bijbetaal-payment.
- `pending_modification_expires_at` (DateTime) - `now() + 30 min`. Cleanup-cron rolt na deze tijd terug.

`Order.has_pending_modification` (property) returnt `True` zolang `pending_payment_id`
gevuld is. `OrderEditService.can_edit` voegt dit als derde guardrail toe naast
status-check en cutoff: klant kan geen tweede wijziging starten terwijl er een
betaling open staat.

### Service: `payments/services_modification.py`

- `create_modification_payment(order, new_lines, actor_user=None) -> (order, redirect_url_or_None)` - berekent diff, beslist Mollie of direct. Bij Mollie zet pending-velden en geeft checkout-URL terug.
- `promote_pending_modification(order)` - past pending data toe op `OrderLine`s, wist pending-velden, schrijft auditlog. Idempotent: tweede aanroep is no-op (pending al gewist).
- `rollback_pending_modification(order, *, reason)` - wist pending-velden, regels blijven ongewijzigd. Reason wordt gelogd ("failed", "expired", "timeout").
- `handle_webhook_for_pending_modification(order, mollie_status)` - dispatch helper: `paid` → promote, terminal-fail → rollback, intermediate-status → no-op.

### Webhook-integratie

`payments/services.py::process_webhook` dispatcht naar `handle_webhook_for_pending_modification`
**voordat** de gewone `OrderStatusService.transition` draait, mits
`order.pending_payment_id == mollie_payment_id`. Dat houdt de Order.status op
`processing` (klant ziet geen status-flip naar `pending → processing`) en isoleert
de modification-state-machine.

### Cleanup-cron

```
0 * * * * /app/scripts/run_cron_command.sh cleanup_expired_pending_modifications
```

`orders/management/commands/cleanup_expired_pending_modifications.py` rolt elk
uur alle orders met `pending_modification_expires_at < now()` terug via
`rollback_pending_modification(order, reason="timeout")`. Voorkomt dat een klant
die Mollie afsluit zonder te betalen voor altijd geblokkeerd zit voor nieuwe
wijzigingen.

### Backoffice-zichtbaarheid

In `templates/orders/order_detail.html` toont de page-header een badge
**"Wijziging in betaling"** wanneer `order.has_pending_modification`. De bakker
ziet zo dat er een open Mollie-flow loopt zonder zelf in de payment-tab te
hoeven kijken.

### Tests

```
python manage.py test payments.tests_modification_payment --keepdb -v0
```

9 tests in `payments/tests_modification_payment.py`:
- `CreateModificationPaymentTests` (3) - threshold-beslissing + dubbel-wijzigen-blokkade
- `WebhookPromotionTests` (4) - promote/rollback/idempotent paden
- `CleanupCommandTests` (1) - expired pending wordt teruggerold
- `CanEditBlocksPendingTests` (1) - guardrail-koppeling

## Wat je hier niet moet doen

- **Niet** een eigen cutoff-implementatie naast `is_cutoff_passed` zetten. DRY: één bron voor de bestel-grens, gebruikt door zowel checkout (`available_dates`) als edit (`OrderEditService`).
- **Niet** `NON_EDITABLE_STATUSES` uitbreiden zonder akkoord van de productowner - die set bepaalt mede de service-rule.
- **Niet** `OrderEditNotAllowed` vangen + stilzwijgend negeren in nieuwe callers. Een gefaalde edit moet door naar de UI als 400 of expliciete copy ("Wijzigen niet meer mogelijk - bel ons voor noodgevallen").
- **Niet** de `update_pickup_date`-functie verplaatsen naar een aparte module zonder de aanroep in `recurring_orders/services/generate.py` mee te updaten.
- **Niet** `validate_capacity_delta` vervangen door `_validate_capacity` (uit `order_create.py`) op het edit-pad. Die telt de eigen order dubbel mee. Een no-op-wijziging zou dan crashen op de cap-grens.
- **Niet** `core/models/tenant.py` uitbreiden met `min_online_payment_amount` of vergelijkbare velden. Per ADR/file-budget woont alle payment-config in `payments/models.py::TenantPaymentSettings`. Tenant.py blijft 464 regels.
- **Niet** rechtstreeks `tenant.payment_settings.min_online_payment_amount` lezen in nieuwe code zonder `requires_online_payment()`-helper te overwegen. De helper is de single-source-of-truth voor de drempel-logica.
- **Niet** een nieuwe pending-modification starten zonder `OrderEditService.can_edit` te checken. De guardrail blokkeert dubbel-wijzigen, omzeilen leidt tot inconsistente Order.lines vs `pending_modification_data`.
- **Niet** `promote_pending_modification` direct aanroepen op order-niveau buiten de webhook-dispatch om. Het pad loopt **altijd** via `handle_webhook_for_pending_modification` zodat status-checks en idempotentie centraal zitten.
- **Niet** Order.status muteren in de modification-flow. De modification-state-machine is **orthogonaal** aan de order-status-machine (`processing` blijft `processing`, niets flipt naar `pending`).
- **Niet** `pending_modification_expires_at` op meer dan 30 min zetten zonder UX-ontwerp ervoor. De grens balanceert "klant kan rustig betalen" tegen "bakker zit niet eindeloos vast aan oude pending". Wijzigen raakt zowel cleanup-cron als capacity-reservering.
- **Niet** een 403 teruggeven voor andermans orders op de shop edit-pagina. Patroon: altijd 404 om user-enumeration te voorkomen. Geldt voor alle nieuwe shop-views.
- **Niet** de state-evaluatie (`editable`, `has_pending`, `beyond_cutoff`, `non_editable_status`) in de template dupliceren. Single source = view-context. Templates checken alleen de doorgegeven booleans.
- **Niet** staff-acties via `OrderEditViewSet` (shop-API) routeren. Backoffice heeft eigen UI/services. `IsOrderOwner` is bewust customer-only zodat audit-log `actor_type=customer` correct blijft en staff-bedrog onmogelijk is via deze endpoint.
- **Niet** `update_pickup_date()` direct uit een view aanroepen zonder eerst de serializer te draaien. Serializer doet UX-validatie + 400-formatting; service is fail-closed maar geeft generieke 500-style errors.
- **Niet** een `price` / `unit_price` / `price_override` parameter toevoegen aan `OrderEditService.update_order_lines_for_customer`. De fail-closed test in `tests_order_edit_api.py` faalt dan, en de klant kan de prijs tweaken via DevTools-payload. Prijs leeft uitsluitend via `resolve_price()` in de service.
- **Niet** de bestaande `update_order_lines` (backoffice-pad, accepteert wel `price`) gebruiken voor de klant-API. Die was er eerder en blijft staan voor backoffice-flows; klant-pad gebruikt strikt de nieuwe `update_order_lines_for_customer`.
- **Niet** automatisch de datum aanpassen als de nieuwe locatie dicht is op de huidige pickup-datum. Klant ziet expliciete copy en kan zelf datum + locatie sequentieel wijzigen. Auto-magie hier creëert verwarring en cap-side-effects.
- **Niet** een per-locatie cutoff-tijd toevoegen aan `PickupLocation` zonder breder ADR. Cutoff blijft per tenant (zie `Tenant.cutoff_time`), uitgesteld besluit voor locatie-specifieke cap+cutoff.
- **Niet** de wijziging-mail toevoegen aan `update_pickup_date` action - die heeft al `pickup_date_changed` flow. Twee mails per datum-edit is verwarrend.
- **Niet** de fail-soft-catch in `_enqueue_modified_mail` weghalen of vervangen door een hard fail. Een geslaagde DB-mutatie mag niet 500 worden door een Redis-blip - klant ziet de wijziging op de pagina en mail is best-effort.
- **Niet** het account-blok dupliceren in confirmation.html of order_status.html. De single source is `_account_prompt.html` partial. Wijzigingen aan copy of state-machine altijd daar.
- **Niet** de partial includen op pagina's waar guest-flow niet bestaat (logged-in dashboards, admin-views). De Alpine init scrollt + reset state, wat in andere contexten ongewenst gedrag oplevert.

## Geldinvariant bij bijbetaling

`orders/services/customer_line_pricing.py` maakt een intern prijsplan met totale
bedragen inclusief btw. Dezelfde regelprijzen en btw worden door de klant-editservice
opgeslagen. Het Mollie-pad bewaart dit plan bij de pending wijziging, zodat een
cataloguswijziging tijdens betalen geen ander bedrag oplevert. Promotie vervangt de
volledige regelset en hergebruikt de bestaande capaciteits- en auditcontroles.
Tests: `payments.tests_modification_amounts` en `orders.tests_order_edit_lines_api`.

Bestaande B2C-regels behouden hun opgeslagen bedrag inclusief btw, inclusief
opties/teksttoeslag. Dit voorkomt dat bijvoorbeeld EUR 2,00 door de afgeronde
exclusieve unitprijs verandert in EUR 1,99. Nieuwe producten gebruiken de normale
catalogusberekening; btw-totalen lopen via `pricing.vat.compute_totals`.

De klant-editservice valideert het prijsplan tegen de aangevraagde product/aantal-
paren en controleert na opslag het totale bedrag. Bij een betaalde wijziging mag
het cutoffmoment inmiddels verstreken zijn; de capaciteitscontrole blijft gelden.
Getest: btwverschil, prijswijziging tijdens betalen, regel verwijderen, herhaalde
promotie en behouden incl-prijs bij een ongewijzigde regel met toeslag.


## Baliewijzigingen op orderdetail: codegrens

`OrderDetailEditForm`, de gezien-write vóór validatie, datum-invoerfouten en
HTTP-meldingen/redirects blijven in `orders/views/order_detail.py`.
`orders/services/order_detail_edit.py::apply_order_detail_changes` ontvangt
getypeerde Form-waarden en delegeert het volledige einddoel in één aanroep naar
`update_pickup_details`. De bestaande gezamenlijke atomic, lockvolgorde, audit en
mail-na-commit blijven daarmee behouden. Een late slotfout draait datum, locatie,
slot en audits terug en plant geen mail. `notify_customer=false` onderdrukt alleen
de datummail; de toast blijft een eventuele locatiemail benoemen. Dit volgt de
actuele featurebescherming uit `ea345e878`, die het oudere gedeeltelijke
wijzigingscontract van de refactorbasis heeft vervangen.

Regressies: `orders.tests_order_detail_contract` (ook PostgreSQL) en
`orders.tests_services_order_detail_edit`, naast de bestaande datum-/slottests.

## Kleine ophogingen tellen op (16 nov 2026)

De online-grens gold per wijziging: een klant kon een betaalde bestelling in stapjes onder de
grens blijven ophogen zonder te betalen. `orders/services/prepaid_edit.py` (`open_after_raise`)
rekent daarom met het hele onbetaalde deel: nieuw totaal min wat er binnen is. Komt dat op of
boven de grens, dan weigert de wijziging met de bestaande melding (contact met de bakker). Een
order die nog op zijn eerste betaling wacht houdt de regel per wijziging (open restpunt: het
bedrag van die eerste betaling ligt dan nog niet vast; het verschil is na betaling wel zichtbaar
als "bij te betalen"). Bij een kind van een betaalde gesplitste bestelling telt de dekking van
de moeder (`split_covered_amount`) mee als betaald.
Test: `orders/tests_services_prepaid_edit.py`, `StapsgewijsOphogenTests`.

## Ophogen terwijl de eerste betaling nog openstaat (audit 23 nov 2026, M-01)

Het open restpunt van 16 nov is dicht. Staat er nog een eerste Mollie-betaling open, dan ligt het
bedrag daarvan vast bij Mollie: `open_after_raise` telt dan alleen dat bedrag als gedekt, zodat
ophogingen samen tegen de online-grens tellen. De weigering gebruikt de bestaande tekst ("al online
betaald"), ook al is er dan nog niet betaald. Tweede slot in de webhook: `_activate_paid_order`
zet een order niet op `processing` als de betaling lager is dan het totaal en er nog een bedrag op
of boven de online-grens openstaat; de bakker krijgt de melding "betaling zonder actieve
bestelling". Een tekort onder de grens rekent de klant af bij het ophalen, zoals bij wijzigen.
Niet gedekt: de BTCPay-webhook vergelijkt het betaalde bedrag nog niet met het ordertotaal.
Tests: `orders/tests_services_prepaid_edit.py` (`OphogenBijOpenstaandeBetalingTests`),
`payments/tests_payment_landing.py`.

## Productregels en maximum bij wijzigen (audit 23 nov 2026, M-02, M-07)

Een product dat er bij een klantwijziging nieuw bij komt loopt langs
`ensure_customer_products_allowed` (`orders/services/product_rules.py`): geen alleen-kassa-product
en geen workshop zonder vooruitbetaling, net als in de checkout. Regels die er al stonden blijven
aan te passen. Een wijziging telt hooguit 100 regels (`MAX_LINES_PER_ORDER`).

## Bijbestelling na de factuur (sinds dec 2026)
Wijzigt een klant een bestelling waar al een factuur van is en komt er iets bij, dan maakt MadeFlow na de
wijziging automatisch een aanvullende factuur voor alleen dat verschil. Zie `aanvullende-factuur.md`.
