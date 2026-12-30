# Eigen verkooppunten

Plan: `docs/plans/archive/PLAN_EIGEN_VERKOOPPUNTEN.md`. Mockup: `docs/mockups/verkooppunten-klik.html`.

## Doel

Een bakkerij met eigen verkooppunten (markt, tweede winkel) bestelt per punt bij de eigen
bakkerij. Daar ontstaat nooit omzet, een factuur of een boeking uit. De bestelling telt wel mee
in productie en limieten, zodat de bakker weet wat hij moet bakken en de webshop niet meer
verkoopt dan er is.

## Begrippen

- **Eigen verkooppunt**: een `PickupLocation` met `is_eigen_verkooppunt=True`. Het vinkje staat
  bij de locatie in Instellingen > Locaties. Het staat los van afhalen: `bookable_on` en de
  webshop kijken er niet naar.
- **Niet verwarren met `Verkooppunt`** (`customers/models_verkooppunt.py`): dat is een externe
  zakelijke klant die ons brood doorverkoopt (winkelpagina's). In code daarom geen klasse of veld
  `Verkooppunt` voor eigen punten.
- **Interne bestelling**: een gewone `Order` met merkteken `created_via="intern"`
  (`OrderCreatedVia.INTERN`). `Order.is_intern` zegt of hij intern is;
  `Order.objects.zonder_intern()` laat de interne weg.
- **Systeemklant per punt**: `Order.customer` is verplicht, dus elk punt krijgt een verborgen
  systeemklant (`Customer.is_system=True`, `system_kind="intern"`, `eigen_verkooppunt=<punt>`).
  `systeemklant_voor_punt(punt)` maakt hem aan of geeft hem terug. De toonbankklant heeft
  `system_kind="counter"`; `get_or_create_counter_customer` zoekt alleen daarop, zodat een
  systeemklant per punt de toonbank niet breekt. Gewone klanten houden de standaard `counter`;
  het veld is alleen betekenisvol als `is_system` waar is, en geen formulier kan het zetten
  (`editable=False`).

## Regels

1. Een interne bestelling is nooit omzet: prijs 0 en `OrderNoRevenue` (vanaf VP-1b).
2. Hij telt in productie en limieten zoals een klantbestelling.
3. Een late klant put nooit uit een verkooppunt, alleen uit de winkel-extra.
4. Na het vastleggen van het deeg mag een interne bestelling nog, met de waarschuwing dat de
   bakker het er zelf bij bakt.
5. Een punt hoort bij één bakkerij: een systeemklant kan niet aan het punt van een andere
   bakkerij hangen (`Customer.clean`); per punt is er hooguit één (unieke constraint), en een
   interne systeemklant zonder punt kan niet (check-constraint).
6. Een locatie verwijderen die nog bestellingen heeft, deactiveert hem (bestaand gedrag); de
   bestellingen blijven. Zonder bestellingen gaat de systeemklant mee weg.

## De interne bestelling maken

`maak_interne_bestelling(tenant, punt, datum, regels, user)`
(`orders/services/interne_bestelling.py`) is de enige ingang:

- afhalen op het punt, systeemklant van het punt, `created_via="intern"`, betaalwijze `cod`
  (gaat direct naar in behandeling en kent geen betaaltermijn die 's nachts afloopt);
- alle regels prijs 0, totaal via `recalculate_totals`, en `OrderNoRevenue` met label
  "Eigen verkooppunt", in dezelfde transactie: lukt dat niet, dan geen bestelling;
- geen mail: `should_send_processing_emails` en `should_send_baker_email` kennen het merkteken;
- geen besteltermijn (de bakker beslist zelf);
- een limiet blokkeert nooit: botst de eerste poging (`CapacityError`), dan gaat hij door met
  `skip_capacity_check` en een regel `capacity_override_used` in het activity-log;
- het resultaat (`InterneBestelling`) noemt per product wat er niet paste: `buiten_deeg` als het
  deeg al vastlag (de bakker bakt het er zelf bij), anders `boven_limiet` (de webshop verkoopt
  dan niets meer). De webshop gaat nooit onder nul.

Weigert met `ValueError`: een punt van een andere bakkerij of een locatie zonder het vinkje.

### Via Nieuwe bestelling

Het formulier (`OrderCreateForm`) kent klanttype `intern` met het veld `eigen_verkooppunt`
(alleen actieve eigen punten van deze bakkerij; een ander punt is een formulierfout) en de dag in
`pickup_date`. Klant, betaalwijze, factuurwens en prijs uit de POST tellen dan niet. De view geeft
punt, dag en regels aan `maak_interne_bestelling`, stuurt naar de bestelling en meldt "Aangemaakt.
Staat in de productie van <dag>."; wat buiten het deeg of boven een limiet uitkwam volgt als
waarschuwing met het aantal. Nooit een betaalverzoek.
In het scherm (VP-2b) is het de derde Klant-knop **Eigen verkooppunt**, alleen als de bakkerij een
actief eigen punt heeft. Daaronder de keuze van het punt; bij Levering alleen de datum met "Gaat
mee met de laadlijst voor <punt>.". Dezelfde producttegels; rechts regels met −/+, "<n> stuks" en
"geen omzet", de knop "Interne bestelling aanmaken", geen totaal, betaalwijze of bevestigingsvinkje.
Bij punt + datum haalt het scherm `GET /orders/api/interne-voorstel/?punt=&datum=[&product=...]`
(`orders/views/interne_voorstel_api.py`) op: het voorstel vult lege regels ("Ingevuld zoals vorige
week, min wat over was. Leegmaken"); eigen invoer blijft staan. Hetzelfde antwoord geeft per product
`nog` (uit `get_bulk_availability`, met de bereid-laag), `deeg_vast` en `deegpot` voor de oranje
regel ("<n> meer dan er in het deeg past / je maximum; mag wel, de webshop verkoopt dan niets meer"
of "Het deeg ligt vast: <n> <product> moet je er zelf nog bij bakken."). Punt van een andere bakkerij,
gewone locatie of inactief punt: 404. Op de telefoon komt de rechterkolom bij een eigen verkooppunt
onder de tegels in beeld (`static/css/backoffice/pos-intern.css`).

### De bestelpagina

De bestelpagina (`orders:detail`, VP-2c) leest een interne bestelling als bestelling voor het punt:
kop "Interne bestelling voor <punt>", een eigen infokaart (`_overzicht_info_card_intern.html`:
Verkooppunt, Bakdag, "Gaat mee met de laadlijst voor <punt>.") zonder klant- en afhaalgegevens,
geen betaalkaart, geen prijzen bij de regels maar "<n> stuks · geen omzet". De status-track slaat
"Wacht op betaling" over en noemt de klaarstap "Klaar voor vertrek". Splitsen, factuur aanmaken en
automatisch herhalen staan er niet. "Bakdag wijzigen" verzet alleen de dag: het punt ligt vast
(een meegestuurde locatie telt niet) en er gaat geen mail. Regels bewerken (−/+, "+ Product")
houdt de prijs op 0: `intern_blijft_nul(order)` in `orders/services/interne_bestelling.py` zet na
de wijziging alles terug op nul, in dezelfde transactie.

## Na de markt en het voorstel voor volgende week

Wat er na de markt over is, legt de bakker per interne bestelling en product vast in
`InterneRetour` (`orders/models/interne_retour.py`; uniek op bestelling + product). Nul is een
echte waarde ("ingevuld, niets over"); geen regel betekent nog niet ingevuld. `kassa.Leftover`
(over in de winkel) blijft hier los van.

- `sla_retour_op(order, regels, tenant=, user=)` (`orders/services/interne_voorstel.py`): alleen
  voor een interne bestelling van die bakkerij; per product niet meer dan geleverd en niet
  negatief; alles of niets; nog eens opslaan overschrijft. Logt `interne_retour_opgeslagen`.
- `voorstel_voor(punt, datum)`: per product wat het punt precies een week eerder (zelfde
  weekdag) intern bestelde, min wat daarvan over was. Nooit negatief; producten op nul vallen
  weg; geannuleerde bestellingen tellen niet. Geen vorige week: leeg. Twee queries.

## Na de markt (VP-6b, dec 2026)

Het scherm "Wat was er over?" (`orders:interne_over`, `/orders/<id>/over/`) toont per product
"{n} mee" met een teller voor wat terugkwam. Invullen is nooit verplicht: er hangt niets aan
vast behalve de derving en het voorstel voor volgende week. Nog eens opslaan overschrijft.
Na opslaan staat er hoeveel derving het is en wat het voorstel voor dezelfde dag volgende week
wordt. Alleen interne bestellingen van de eigen bakkerij; anders 404. Rol: kassamedewerker of
hoger.

- Vinkje "Voorstel volgende week niet aanpassen" (productowner 17 dec 2026, "1b"): aangevinkt legt het
  alleen de derving vast. `InterneRetour.verkleint_voorstel` staat dan op `False` en
  `voorstel_voor` telt die regels niet mee (migratie `orders` 0136).
- Bereikbaar via Meer op de bestelpagina en via het dagpaneel: per eigen punt één regel met
  "Laadlijst" en "Wat was er over?", alleen als dat punt die dag iets heeft.
  `orders:interne_over_dag` (`?datum=&punt=`) gaat naar de eerste interne bestelling van dat
  punt op die afhaaldag; niets gevonden of een foute datum is 404.
- Heeft het punt die dag meer interne bestellingen, dan linkt het scherm naar de andere.

## Nergens geld of klantpost

Interne bestellingen worden uitgesloten op één manier per pad (merkteken `created_via="intern"`),
met een test per pad in `orders/tests_intern_uitgesloten.py`:

- facturen: `OrderQuerySet.billable` sluit ze al uit (`on_account`, `no_revenue`); de
  handmatige factuurknop (`create_invoice_view`) weigert; de auto-factuur slaat `is_intern` over;
- dagomzet: `orders_for_day` en `genereer_nakomers` (`orders/services/daily_revenue.py`). Dit
  is het belangrijkste pad: een voltooide cod-bestelling telt anders als toonbankomzet en gaat
  als dagomzet naar de boekhouding. De bevroren boekhoudbestanden hoefden niet te veranderen;
- wees-controle: `_check_orphan_order` (`orders/services/integrity.py`), dezelfde selectie als
  de dagomzet; anders stond elke afgeronde interne bestelling als "niet verantwoord";
- rapportage en export: `_base_orderline_qs` (`orders/views/reports_page.py`);
- mail: bevestiging en bakker-mail (merkteken), klaar-voor-afhalen en herinneringen (systeemklant
  zonder e-mail), reviewverzoek (`send_review_requests`);
- kassalijst "Afhalen" (`order_list_context.py`) en "niet opgehaald" (`overdue_cod_q`).
- splitsen: `_split_refusal` (`orders/services/order_split.py`) weigert een interne bestelling,
  ook via de API; deelbestellingen zouden anders klantgedrag krijgen (mail, prijs, omzet);
- vaste bestelling: `_validate_schedule_inputs` (`recurring_orders/services/create.py`) weigert
  een interne bestelling als sjabloon (`INTERN_NIET_HERHALEN`), ook via de API;
- regels wijzigen: elke regelwijziging via `OrderEditService` (bestelpagina, kassa, agent)
  herberekent via `herbereken_regels` (`orders/services/interne_bestelling.py`), dat een
  interne bestelling op prijs 0 houdt; `intern_blijft_nul` op de bestelpagina blijft als extra laag.

Afronden: `rond_interne_bestellingen_af` (commando, elke dag 03:05) zet
interne bestellingen van vóór vandaag via de gewone statusovergang op afgerond, zonder mail.
Elke installatie heeft een eigen crontab, dus de regel staat in alle vier: `scripts/crontab`,
`deploy/zelf/crontab`, `deploy/installaties/klanten.crontab` en `deploy/installaties/demo.crontab`
(zie `docs/reference/OPERATIONS.md`).

## Op de productielijst (VP-4, dec 2026)

De productielijst-pdf (`production/pdfs/productielijst_pdf.py`) krijgt per dag een kolom per
eigen verkooppunt tussen Los en Totaal; Besteld is dan alleen klanten. Alleen punten met een
interne bestelling in de periode krijgen een kolom (een lege kolom is op papier ruis), op naam
gesorteerd; de puntnaam als kop mag over twee regels en de kopletter krimpt tot elk woord past.
Met punten kiest het vel zelf zijn indeling: staand tot drie dagen als de koppen passen, anders
liggend, en desnoods minder dagen per blad, gelijk verdeeld (3+2+2, nooit één dag alleen).
Zonder punten blijft de vaste indeling: tot drie dagen staand, anders liggend met een week per
blad. Past "Besteld" dan niet in de getalkolom (een week liggend), dan blijft de week op één
blad met de kop "Best." en een smallere vakjeskolom (productowner 19 dec 2026, "5b"). Het afvinkvakje (zelfde afgeronde vakje als op de pakbon) staat per dag in een eigen smalle
kolom direct rechts van Totaal, met een dun lijntje ertussen en de kop Totaal erboven (productowner
17 dec 2026); niet meer in een kolom vóór de productnaam. Een dag zonder iets te bakken krijgt
geen vakje, de totaalrij ook niet.

## De laadlijst (VP-5, dec 2026)

Een interne bestelling krijgt geen pakbon maar een laadlijst: dezelfde pdf, met titel
"Laadlijst" en "Laadlijst nr", zonder prijzen en zonder adresblok: de puntnaam staat één keer
onder de titel, zoals in de mockup (productowner 17 dec 2026), en er staan geen klantgegevens op. De
vinkvakjes van de pakbon blijven. Klantbestellingen houden hun pakbon ongewijzigd.

- Op de bestelpagina heet de knop onder Meer "Laadlijst (PDF)".
- In het dagpaneel staat per eigen punt een knop "Laadlijst <punt>", alleen als dat punt die dag
  iets heeft. Die opent `orders:laadlijst_dag` (`?datum=&punt=`, datum = afhaaldag: de dag van
  het paneel plus de levertijd): alle niet-geannuleerde interne
  bestellingen van dat punt op die afhaaldag in één pdf; niets gevonden of een foute datum is 404.
- De pakbonnen-van-de-dag (batch) nemen een interne bestelling mee als laadlijst.

## Proef op test (19 dec 2026)

Een marktdag nagespeeld op de testbakkerij (be4a0ebea, alleen testdata). Het deeg ligt op de
klok vast (bereidingsdag vrijdag 06:00 voor zaterdag en zondag), daarom liep het "na
vastleggen"-deel op zondag 20 december en het "ervoor"-deel op zaterdag 9 januari.

1. **Punt aanzetten.** Locatie "Markt Teststad", type Markt, schakelaar Eigen verkooppunt aan.
   Daarna staat in Nieuwe bestelling de derde knop "Eigen verkooppunt".

   ![Schakelaar Eigen verkooppunt bij de locatie](img/vp_proef_1_locatie.png)
2. **Voor het vastleggen** (za 9 jan): geen eerdere week, dus geen voorstel en geen melding;
   ingevuld 6 + 10, "16 stuks, geen omzet", na aanmaken "Aangemaakt. Staat in de productie van
   zaterdag 9 januari."
3. **Na het vastleggen** (zo 20 dec): het deeg lag vast met 6 winkel-extra. Een interne
   bestelling van 8 kreeg de regel "Het deeg ligt vast: 2 … moet je er zelf nog bij bakken." en
   na aanmaken "2 meer dan er in het deeg past; bak die er zelf bij." De webshop ging naar 0.

   ![Interne bestelling na het vastleggen van het deeg](img/vp_proef_2_na_vastleggen.png)
4. **Late klantbestelling.** De bakker zette 3 winkel-extra (2 voor de markt, 1 los); een
   klantbestelling van 1 ging daar af: besteld 1, winkel 0, markt 8, totaal 9, webshop 0.
   De markt bleef 8.
5. **Dagpaneel.** Kolom Markt Teststad, "Besteld + winkel + Markt Teststad = totaal", per punt
   Laadlijst en Wat was er over?.

   ![Dagpaneel met de kolom van het punt](img/vp_proef_3_dagpaneel.png)
6. **Productielijst en laadlijst** van die dag:

   ![Productielijst met kolom per punt](img/vp_proef_4_productielijst.png)

   ![Laadlijst van het punt (kop met bedrijfsgegevens weggelaten)](img/vp_proef_5_laadlijst.png)
7. **Na de markt.** 2 en 1 over: derving 3 stuks, voorstel zo 27 dec 10 stuks. Nieuwe
   bestelling voor 27 dec opent met 6 + 4 en "Ingevuld zoals vorige week, min wat over was."

   ![Wat was er over? na opslaan](img/vp_proef_6_over.png)

   ![Voorstel voor volgende week](img/vp_proef_7_voorstel.png)
8. **Geld.** Interne bestelling afgerond (totaal 0,00); handmatig factuur maken geweigerd met
   "Een interne bestelling krijgt geen factuur."; geen factuur, niet in de dagomzet van 19 en 20
   dec, geen rapportageregel, geen mail (Communicatie: 0 berichten).

Gezien tijdens de proef, buiten deze feature: de bereide stand wordt alleen geschreven voor
producten met een bestelling of winkel-extra op het vastlegmoment; een product zonder stand
telt na het vastleggen nog gewoon uit zijn deegpot. En "Niet beschikbaar op" (weekdag van het
product) komt pas bij het aanmaken, terwijl het formulier de regel eerst toont.

## Besluiten de productowner

- 13 dec 2026, "1a 2a": interne bestelling = gewone Order met merkteken `intern`, prijs 0,
  `OrderNoRevenue`; het dagveld per weekdag wordt een eigen plan.
- 13 dec 2026, "1b": interne bestelling na vastleggen van het deeg mag, met waarschuwing.
- 13 dec 2026, "flawless / een dikke tien": smooth en kloppend zijn harde gates.
- 17 dec 2026, "1b": na de markt een vinkje "Voorstel volgende week niet aanpassen".

## Code

- `orders/models/location.py` - `PickupLocation.is_eigen_verkooppunt`.
- `orders/models/order.py` - `OrderCreatedVia.INTERN`, `Order.is_intern`.
- `orders/models/order_queryset.py` - `zonder_intern()`.
- `customers/models.py` - `Customer.system_kind`, `Customer.eigen_verkooppunt`, constraints.
- `customers/services/__init__.py` - `get_or_create_counter_customer`, `systeemklant_voor_punt`.
- `orders/services/interne_bestelling.py` - `maak_interne_bestelling`, `intern_blijft_nul`.
- `orders/models/interne_retour.py`, `orders/services/interne_voorstel.py` - over na de markt en
  het voorstel voor volgende week.
- `orders/forms_order_create.py`, `orders/views/order_create.py` (`_handle_intern`) - Nieuwe
  bestelling met klanttype `intern`.
- `orders/views/interne_voorstel_api.py`, `orders/serializers_interne_voorstel.py`,
  `templates/orders/order_create.html`, `static/js/order-create.js`,
  `static/css/backoffice/pos-intern.css` - de knop en het voorstel in het scherm.
- `orders/services/order_creation_flow.py` - geen mail bij intern.
- `orders/management/commands/rond_interne_bestellingen_af.py` - afronden na de afhaaldag.
- `production/pdfs/productielijst_pdf.py` - `_punten`, `_indeling`, kolom per punt.
- `orders/packing_slip_context.py` - `_als_laadlijst`; `orders/views/pdf_views.py` - `laadlijst_dag`.
- `orders/views/interne_over.py`, `orders/forms_interne_over.py`,
  `templates/orders/interne_over.html`, `static/css/backoffice/intern-over.css` - Wat was er over?
- `orders/services/order_split.py` (`_split_refusal`), `recurring_orders/services/create.py`
  (`INTERN_NIET_HERHALEN`), `orders/services/daily_revenue.py`, `orders/services/integrity.py`,
  `orders/views/reports_page.py` - de uitsluitingen; tests in `orders/tests_intern_uitgesloten.py`.
- `orders/services/status_track.py`, `orders/views/order_detail.py`,
  `templates/orders/detail/_overzicht_info_card_intern.html` - de bestelpagina.
- `production/services/_production.py` (`_besteld_en_intern`, `eigen_punten_namen`),
  `production/services/bestellers.py`, `templates/production/partials/_day_quickview.html`,
  `static/js/production-matrix-qv.js` - het dagpaneel (zie `productie-quickview.md`).
- `orders/forms.py` (`LocatieForm`), `orders/views_settings.py`,
  `templates/settings/_tab_locaties.html` - het vinkje.
