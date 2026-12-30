# Winkelpot

Status: in aanbouw (plan `docs/plans/PLAN_WINKELPOT.md`). Dit document groeit per commit mee;
wat er nog niet is, staat onderaan.

## Wat het doet

Een bakker maakt op de bereidingsdag deeg voor meerdere verkoopdagen en bakt elke verkoopdag vers
af. De winkelpot houdt daar twee dingen van bij:

- **Bereid**: hoeveel deegstukken er per verkoopdag klaarliggen. Dat is de baklijst op het moment
  dat het deeg vastligt: besteld plus de extra die de bakker voor de winkel zet.
- **Gebakken**: wat er op de verkoopdag echt uit de oven kwam, geldig voor die ene dag. Tot de
  ovenwekker meldt, telt het plan.

Daaruit volgt per brood wat er nu ligt, wat gereserveerd is en wat vrij te koop is.

## Waarom het bestaat

Zonder dit moet de bakker elke bakochtend zelf uitrekenen of een late bestelling nog past in het
deeg dat er al staat, en weet niemand zonder te tellen wat er nog in de winkel ligt.

## Begrippen

| Begrip | Betekenis |
|---|---|
| Bereidingsdag | De dag waarop het deeg wordt gemaakt. |
| Verkoopdag | Een dag die uit dat deeg bakt, nul tot zes dagen na de bereidingsdag. |
| Vastlegmoment | Lokale tijd op de bereidingsdag (standaard 06:00) waarop het deeg vastligt. |
| Extra | Wat de bakker boven de bestellingen voor de winkel bakt (`StockProduction`). |
| Bodem | Wat een eerdere verkoopdag minstens voor de eigen winkel houdt. |
| Ligt er | Gebakken min wat is verkocht of afgehaald. |
| Gereserveerd | Brood voor bestellingen van vandaag die nog niet zijn opgehaald. |
| Vrij | Ligt er min gereserveerd. |

## De regels

1. Voor het vastlegmoment verandert er niets: een bestelling verhoogt de baklijst.
2. Na het vastlegmoment gaat een bestelling van de extra van haar eigen verkoopdag af; de baklijst
   blijft gelijk. Is de extra op, dan is die dag vol.
3. Een latere verkoopdag mag daarna uit de extra van een eerdere dag van dezelfde bereiding putten,
   tot de bodem van dat product. Zonder bodem wordt er niet geleend.
4. Een eerdere dag put nooit uit een latere.
5. Gebakken brood gaat niet mee naar de volgende dag; wat bij sluiting vrij over is, is derving.
6. Een bestelling die niet wordt opgehaald blijft apart voor die klant: geen derving, niet vrij.

Een interne bestelling voor een eigen verkooppunt (markt, tweede winkel) volgt dezelfde regels
als een klantbestelling: na het vastleggen gaat hij van de extra af. Hij wordt nooit geweigerd:
wat niet meer in het deeg past, meldt `maak_interne_bestelling` als `buiten_deeg` (de bakker bakt
het er zelf bij) en de webshop gaat naar nul, nooit eronder. Andersom put een late klant nooit uit
wat voor een verkooppunt besteld is, alleen uit de extra. Zie `docs/features/eigen-verkooppunten.md`.

Voorbeeld, deeg voor 50 broden, vastgelegd op vrijdag: zaterdag 30 (26 besteld, 4 extra), zondag
20 (14 besteld, 6 extra), bodem 2. Zes late bestellingen voor zondag: de extra van zondag is 0, de
baklijst blijft 20. Nog twee: die komen uit zaterdag, die bakt dan 28 en houdt 2 voor de winkel;
zondag bakt 22. Een negende wordt geweigerd.

## Waar de code leeft

- **Gegevens** in `production/models.py`: `BereidingsGroep` (bereidingsweekdag, vastlegtijd,
  actief), `BereidingsVerkoopdag` (een verkoopweekdag hoort per bakkerij bij hooguit een groep) en
  `WinkelBodem` (minimum per product). Alles is opt-in: zonder groep verandert er niets.
- **Leeshelper** `production/services/bereiding.py`: `groep_voor(tenant, verkoopdatum)` geeft de
  bereiding (bereidingsdatum, verkoopdatums, vastlegmoment) of `None`.

- **Instellen** onder Instellingen > Productie > Bereidingsdagen (`production/views_settings.py`,
  `templates/settings/_tab_bereiding.html`): per bereidingsdag de verkoopdagen, het vastlegmoment
  en aan of uit, en per product de bodem. Formulieren in `production/forms.py`
  (`BereidingsGroepForm`, `WinkelBodemForm`); de service
  `production/services/bereiding_opslaan.py` herhaalt de regels als vangnet. Een verkoopdag kan
  maar bij een bereidingsdag horen, ook als die uit staat.

- **Vastleggen** in `production/services/bereide_stand.py`: `leg_vast` schrijft per product en
  verkoopdatum besteld plus winkel-extra als `BereidStand`, een keer per bereiding (marker
  `BereidingVastlegging`, groepsrij gelockt). Kassaverkoop telt niet als besteld. Alleen producten
  met een totaal boven nul krijgen een stand, en alleen als ze uit een actieve deegpot komen
  (`deegpot_producten`; een variant via zijn parent). Zoetwaren uit de vriezer en droogwaren uit
  de voorraad krijgen dus nooit een stand: met een stand stonden ze na het vastleggen op
  uitverkocht (Korenschoof, 25 nov 2026). Een product zonder stand valt buiten de bereide laag en blijft
  werken als voorheen. `vastgelegde_bereiding(tenant, verkoopdatum)` geeft de
  bereiding als het deeg vastligt en schrijft de standen alsnog als een geplande run is gemist.

- **Periodieke taak** `leg_bereiding_vast` (elk kwartier, `scripts/crontab`): roept
  `leg_openstaande_vast` aan, die elke bakkerij met een actieve groep naloopt, de bereiding van
  deze en vorige week bekijkt en overslaat wat nog niet vastligt of waarvan alle verkoopdagen
  voorbij zijn. Een tweede run verandert niets.

- **Schakelaar** `Tenant.bereiding_actief` (standaard uit, tabblad Bereidingsdagen): staat hij uit, dan
  geeft `groep_voor` niets terug zonder een query te doen. Zo betaalt een bakkerij zonder
  bereidingsdagen niets op het leespad van de webshop.

- **De bereide laag** `products/services/prepared_layer.py`: `verdeel` rekent per verkoopdag uit wat er
  vrij is (eigen extra, plus voor een latere dag wat eerdere dagen boven hun bodem over hebben) en
  wat elke dag daardoor bakt. `bereide_ruimte` haalt daarvoor standen, bestellingen en bodems op in
  een vast aantal queries. Besteld telt hier ook wacht-op-betaling mee en nooit kassaverkoop. Er is
  geen teller: annuleren of wijzigen geeft de ruimte vanzelf terug. De laag rekent op de bakdag
  (afhaaldag min `production_lead_days`).

- **In de engine** (`products/services/availability.py`): heeft een product op de bakdag een stand, dan
  zijn de bereide laag en de voorraad op de plank de enige lagen. Dag-, week- en bereiklimiet en de
  deegpot vallen weg, omdat die de winkel-extra als verbruik tellen en de dag zouden dichtzetten
  waar de extra juist voor late bestellingen is. Dat geldt voor tonen (`get_availability`,
  `get_bulk_availability`), reserveren (`check_and_reserve`, binnen de bestaande lock) en
  bewerken (`get_effective_available`).

- **De baklijst volgt** (`production/services/_production.py`, een aansluitpunt in
  `get_production_context`): voor een dag waarvan het deeg vastligt toont elk product met een stand
  het vastgelegde totaal, met lenen verrekend (`bereide_dagtotalen`). "Besteld" is dan zonder
  kassaverkoop en "Winkel" is totaal min besteld. Productiematrix, quickview, productielijst en het
  ovenmanifest lezen allemaal deze context en tonen dus hetzelfde getal. Het limietenvenster
  (`get_capacity_breakdown`) kent de bereide stand sinds dec 2026 ook: het getal bovenin is dan dat
  van de webshop, met de melding "Het deeg ligt vast sinds ...", en de lagen staan gedimd met de
  uitleg dat ze nu niet tellen. De velden blijven bewerkbaar, met een melding over wat een wijziging
  voor die dag wel en niet doet (zie `docs/features/voorraadlimiet-per-periode.md`).

- **De extra aanpassen na het vastleggen** (`production/services/extra_opslaan.py`): de oude
  waarde is dan wat de baklijst toont (totaal min besteld), en de vastgelegde stand schuift mee met
  het verschil (`winkel_na_vastleggen`, `zet_winkel_na_vastleggen`). Een product zonder stand
  krijgt er een van besteld plus de extra. De rijen waarop een bestelling wacht worden eerst
  gegrendeld (`grendel_voor_schrijven`, zelfde rij als `check_and_reserve`). De matrix stuurt
  alleen nog de vakken die veranderd zijn (`static/js/production-matrix-qv.js`), zodat een
  verouderd afgeleid getal nooit als nieuwe wens wordt opgeslagen.

- **Winkelstand** `production/services/winkelstand.py`: `winkelstand(tenant, dag)` geeft per brood met
  een plan voor die dag gebakken, verkocht (kassa en afgehaald, status `completed`), gereserveerd
  (`processing` en de klaar-statussen), en daaruit ligt er en vrij. Gebakken is voorlopig het plan:
  het vastgelegde totaal als het deeg vastligt, anders besteld (zonder kassaverkoop) plus extra.
  Een negatieve stand komt door als negatief getal. Vast aantal queries.

- **De winkel** `orders/services/winkel_open.py`: een bakkerij wijst hooguit een afhaallocatie aan als
  winkel (`PickupLocation.is_winkel`, afgedwongen met een constraint; `zet_winkellocatie` vervangt
  de vorige). `winkel_status(tenant)` leest uit de openingstijden van die locatie of de winkel nu
  open is en tot hoe laat, in de lokale tijd. Zonder aangewezen winkel is het antwoord altijd
  dicht. De bakker kiest de winkel op het tabblad Bereidingsdagen (`WinkellocatieForm`).

- **Gegevens voor het scherm**: `GET /api/v1/winkelstand/` (`api/views/winkelstand.py`, elke ingelogde
  medewerker, ook de kassa; alleen lezen). `production/services/winkelscherm.py` bundelt de stand
  per brood van vandaag, of de winkel open is, en per bereiding die vastligt de verdeling over haar
  verkoopdagen (totaal, besteld, extra, bodem). Optioneel `?dag=` binnen zeven dagen van vandaag.

- **Het scherm** `/production/winkelvoorraad/` (menu: Winkelvoorraad, elke medewerker; alleen als
  `Tenant.winkelvoorraad_aan` aan staat, anders geen menu-item en 404 op pagina, correctie en
  `/api/v1/winkelstand/`; migratie 0122 zette het aan voor slug `hlw`, aanzetten voor een andere
  bakkerij in het beheer, blok Winkelvoorraad):
  `production/views_winkel.py` bakt de eerste stand in de pagina, daarna ververst
  `static/js/backoffice/winkelvoorraad.js` hem elke halve minuut en zodra het tabblad weer in beeld
  komt. Per brood ligt, gereserveerd en vrij; een tekort staat rood met een melding eronder; onder
  de stand per bereiding die vastligt de verkoopdagen met besteld, extra en wat de dag bakt.
  Opmaak in `static/css/backoffice/winkelvoorraad.css` (prefix `.wv-`, alleen tokens).
  Render-check op 500 en 1280 px gedaan (14 nov 2026) met verzonnen broden.

- **Tellen vanuit het scherm**: tik op een rij, vul in hoeveel er echt liggen. `WinkelTellingForm` is
  de buitendeur, `corrigeer_winkelstand` (`production/services/winkelstand.py`) het vangnet: het
  verschil met de server-berekende stand wordt een `StockCorrection` op die dag (omlaag is derving
  en landt via `derving_per_product` in het bestaande dervingbeeld, omhoog is bijgemaakt) en telt
  vanaf dan mee in "ligt er". Een volgende telling rekent vanaf de vorige. Geweigerd: een product
  van een andere bakkerij, een brood dat vandaag niet op de baklijst staat, een negatieve telling
  en een artikel met een doorlopende voorraad (dat corrigeert in zijn eigen pot).

- **Koppeling met de ovenwekker** (ADR-0017): het weekmanifest heeft een versie 2 met per
  productregel het product-id (`?schema_version=2`, `production/services/oven_screen.py`); versie 1
  blijft de standaard. Een afgeronde bak wordt een `GemeldeBak` via `meld_bak`
  (`production/services/gemelde_bak.py`): uniek op bak-id per bakkerij (opnieuw sturen telt niet
  dubbel en overschrijft niets), product van de eigen bakkerij, aantal 1 tot 2000, tijdstip van nu
  tot twee dagen terug. `gebakken_per_product(tenant, dag)` telt ze op per bakdag: de
  lokale datum van afronden, en vanaf 18:00 de dag erna (zelfde grens als de wekker voor "vannacht").
  De wekker meldt op `POST /api/v1/oven-screen/bakes/` (`api/views/oven_screen_bake.py`) met exact
  `product_id`, `quantity`, `completed_at` (UTC, hele seconden) en `bake_id`. Antwoord `201
  recorded`, of `200 already_recorded` bij een herhaling; elke ongeldige invoer een kale `400`.
  Zelfde credential en permission als de weekroute; de eigen IP-rem (60 per minuut) telt elke
  poging, ook met een foute credential.
  Zodra er voor een brood een bak is gemeld, rekent `winkelstand` met de som van de meldingen in
  plaats van het plan, per brood apart. Het scherm toont onder de naam "moest 36, werd 37" (rood
  als het minder werd) of "wacht op de wekker"; een brood dat gebakken is zonder plan staat er ook
  bij. De melding "Nog niets gebakken gemeld" verdwijnt bij de eerste bak van de dag.

- **Maak-artikelen met een doorlopende voorraad in de stand** (19 nov 2026): een artikel met een
  voorraad-recept (`houd_voorraad`, uitgang verkoop, zoals kokosmakronen) wordt niet per dag
  gebakken, dus het plan zegt niets over wat er ligt. `winkelstand` rekent zo'n artikel terug uit
  zijn pot (`bulk_voorraad_delen`, horizon vandaag, openstaand op de teldag telt als niet vrij):
  vrij is de pot-stand na de bestellingen van vandaag, min lopende online vastleggingen. Het staat
  in de stand zodra de pot iets vrij heeft, ook zonder bestelling van vandaag, en komt zo in het
  venster "Vandaag nog te koop" en in reserveer direct. Een bestelling voor een latere dag telt
  hier niet mee. Ingekochte artikelen met voorraad (product-opt-in: mes, koffie) blijven buiten de
  stand. Tellen gaat nog steeds in de eigen pot -- `test_services_winkelstand_voorraad.py`.

- **Automatische dagafsluiting** `kassa/services/dagafsluiting_auto.py` (taak `sluit_winkeldag`, elk
  half uur): een uur na sluitingstijd van de winkel wordt per brood het vrije restant een
  `Leftover`, zodat het in het bestaande dervingbeeld staat. Staat er voor dat product en die dag
  al een `Leftover` (handmatige dagafsluiting of een eerdere run), dan blijft die staan. Brood dat
  voor een bestelling klaarligt, een negatieve stand en een artikel met een doorlopende voorraad
  worden overgeslagen; zonder winkellocatie, op een dag dat de winkel dicht is of met de
  schakelaar uit gebeurt er niets. Wat is afgeboekt gaat van "ligt er" af (`WinkelRegel.afgeboekt`),
  dus na de afsluiting staat het vrije aantal op nul.

- **De openbare stand** `GET /api/winkel/vandaag/` (`api/views/vandaag_te_koop.py`, geen inlog,
  60 verzoeken per minuut per IP, CORS alleen voor het eigen hoofddomein). De inhoud komt uit
  `production/services/vandaag_te_koop.py`: per brood naam, kleine foto en vrij aantal, plus
  sluitingstijd, WhatsApp- en telefoonnummer (`BrandKit.whatsapp_number`,
  `Tenant.company_phone`), het adres van de bestelsite en de eerstvolgende besteldag. Zichtbaar
  alleen als `Tenant.vandaag_te_koop_publiek` aan staat (standaard uit, tabblad
  Bereidingsdagen), de winkel nu open is en er iets vrij ligt; anders is het antwoord alleen
  `{"zichtbaar": false}`. Gereserveerde aantallen, omzet en klantgegevens gaan nooit mee. Het
  antwoord wordt 30 seconden per bakkerij bewaard.

- **Het venster op de bestelsite**: `static/js/webshop/vandaag-te-koop.js` leest de openbare stand en
  bouwt een zwevende knop "Vandaag nog te koop" (boven de WhatsApp-knop en boven de mandjebalk) en
  een venster met fototegels, drie naast elkaar, het aantal als vakje op de foto ("nog 1" of
  "nog 2" in de knopkleur), een WhatsApp- en een belknop en de link naar bestellen. Het venster
  opent vanzelf één keer per bezoek (`sessionStorage`: doorklikken en verversen openen het niet
  opnieuw, een nieuw bezoek wel; besluit 15 nov 2026, eerder één keer per dag) en daarna alleen op
  een tik; het ligt boven de plakkende kop, datumbalk en categoriebalk van de site; het
  sluit met Escape, het kruisje of een tik ernaast en ververst elke minuut zolang het open staat.
  Geen stand, een fout of een stand ouder dan een kwartier: er verschijnt niets. Alles wordt met
  `textContent` opgebouwd, dus een productnaam telt nooit als opmaak. Opmaak in
  `static/webshop/css/components/_vandaag-te-koop.css` (alleen tokens). Zes browser-unittests in
  `tests-browser/unit/vandaag-te-koop.spec.js`.
  Het montagepunt met de teksten staat in `templates/webshop/includes/_vandaag_te_koop.html` en
  wordt geladen door beide basis-sjablonen (`webshop/base.html`, niet op de afrekenpagina, en
  `webshop/thema/base.html`), alleen als `Tenant.vandaag_te_koop_publiek` aan staat. De tien
  teksten staan in vier talen in het vertaalregister (batch `WP19T001`).

Reserveren en betalen vanuit het venster: zie `reserveer-direct.md`.

## Nog niet gebouwd

De firmware van de ovenwekker die de bak doorstuurt (repo `wekker`) en het venster op het
hoofddomein van de bakkerij (eigen site, buiten deze repo).

## Dagen komen uit de deegpotten

Een bakkerij met deegpotten (`Tenant.dough_pool_enabled` en minstens een actieve pot met een
weekschema) vult de bereidingsdagen niet nog een keer in. `production/services/bereiding_uit_deegpot.py`
leest uit `DoughPool.bake_schedule` op welke dag deeg wordt gemaakt en voor welke afhaaldagen, en
`volg_deegpotten` maakt de bereidingsgroepen daaraan gelijk. Dat gebeurt bij het aanzetten van de
schakelaar, bij het opslaan van een vastlegmoment en in elke ronde van `leg_bereiding_vast` (elk
kwartier), zodat een gewijzigde deegpot binnen een kwartier doorwerkt.

Het tabblad toont dan per bakdag alleen het tijdstip waarop het deeg vastligt (standaard 06:00); de
dagen zelf zijn daar niet te wijzigen. Bedienen twee bakdagen dezelfde afhaaldag (een bijbak), dan
hoort die dag bij de bak met de meeste afhaaldagen. Een bakkerij zonder deegpotten houdt het
formulier waarin ze de dagen zelf kiest.
