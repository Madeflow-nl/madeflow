# Automatische deegcap (de deegpot)

## Wat

Een bakker maakt geen losse producten, hij maakt **degen**. Uit een bak van 80 kg wit
basisdeeg komen desemboden, pistolets en tarwebroden; hoeveel er van elk kan, hangt af van
wat er die dag besteld wordt. Nu moet hij dat per product in stuks bijhouden en zelf
omrekenen: 40 broden hier, 60 pistolets daar, en bij drukte klopt de optelsom niet meer met
wat er aan deeg in de kuip past.

De automatische deegcap draait dat om. De bakker stelt per basisdeeg in **hoeveel kilo** hij
er maximaal van maakt en op welke dagen hij bakt. Het systeem verdeelt die kilo's over de
producten die eruit gemaakt worden, telt binnenkomende bestellingen af in grammen, en toont
in de webshop per product "Nog X beschikbaar" tot de kilo's op zijn. Eén knop (de kilo's) in
plaats van een plafond per product.

Achter een vlag per tenant: `Tenant.dough_pool_enabled` (`core/models/tenant.py`,
`BooleanField(default=False)`), zichtbaar in de Django admin in de eigen fieldset
"Automatische deegcap" naast de andere MadeFlow feature gates (`core/admin.py`). Zelfde
patroon als `accounting_enabled`, `forecasting_enabled` en `bitcoin_enabled`: aanzetten bij
afname, nooit door de tenant zelf. Fail-closed: staat de vlag uit, dan verandert er niets
en gedragen de bestaande plafond-lagen zich exact zoals nu.

Plan: `docs/plans/PLAN_DEEGCAP_AUTOMATISCH.md` (16 commits, specs in
`docs/commitplan/deegcap_automatisch/`).
Visueel anker: `docs/mockups/automatische-deegcap-recon.html` (met `_RENDER.png`), waarin de
dertien beslissingen hieronder zijn uitgetekend.

## Twee dingen die een bakker anders verrassen

Deze twee staan bewust vooraan, want het zijn de eerste twee telefoontjes.

**1. De kilo's zijn het dak, niet de bodem.** Zet de bakker daarnaast een plafond per product
(een vaste dagcap, een weekcap, een handmatige dag-instelling of een eenmalig datumbereik),
dan kan dat plafond het aantal alleen **verlagen**, nooit verhogen. Zegt de pot "nog 30
broden" en het product-plafond "40", dan blijft het 30. Andersom: zegt het plafond "20", dan
wordt het 20. Wil hij meer verkopen, dan is er precies één knop: de kilo's omhoog. Dat is
geen beperking van de software maar de bedoeling ervan; anders belooft de webshop deeg dat
er niet is.

**2. De teller kan tien minuten zakken en daarna weer stijgen.** Zodra een klant aan het
afrekenen is, houdt het systeem het benodigde deeg tien minuten vast (hetzelfde mechanisme
als bij de tijdsblokken, `orders/services/slot_hold.py`). Dat vastgehouden deeg gaat van de
**zichtbare** teller af, niet alleen van de controle bij het indienen. Bij drukte kan "Nog 12
beschikbaar" dus even "Nog 8" worden en na tien minuten weer 12, als die andere klant niet
afrekent. Dat is met opzet: het alternatief is dat een klant een getal ziet dat iemand
anders op dat moment al vasthoudt, en bij het afrekenen alsnog nee krijgt. Liever een getal
dat even beweegt dan een belofte die breekt.

## De dertien beslissingen

Deze liggen vast en zijn niet meer open. Ze staan hier in gewone taal; de technische
uitwerking per stap staat in het plan.

1. **Een opgeslagen pot, geen berekende.** De deegpot is een echt ding in het systeem: een
   naam, kilo's, en leden (de producten die eruit komen). Het systeem stelt die leden voor uit
   de basisdeeg-koppelingen in de recepten, maar de bakker kan ze aanpassen. Reden om hem op
   te slaan in plaats van elke keer uit de recepten te berekenen: maar een kwart van de
   producten heeft een recept, en zonder opgeslagen pot is er geen reparatieluik als de
   receptdata niet klopt.

2. **Het venster is een weekschema per bakdag.** Per bakdag legt de bakker vast welke
   afhaaldagen die dag bedient: "woensdag bak ik voor donderdag en vrijdag". Voor feestdagen
   is er een handmatige uitzondering per datum, die van het weekschema wint.

3. **De kilo's zijn het dak.** Zie hierboven. Een plafond per product kan er alleen strenger
   onder zitten, nooit ruimer.

4. **De teller staat er vanaf de eerste tot de laatste.** Geen drempel waaronder pas
   "bijna op" verschijnt: van 200 tot 1 staat het getal er. Zonder gekozen afhaaldag toont de
   webshop niets, precies zoals nu.

5. **Toonbankverkoop telt niet mee uit de pot, de extra-rij wel.** Wat er aan de toonbank
   over de bon gaat, trekt geen deeg af. Net als bij de bestaande plafonds: die zijn voor de
   webshop en de vooruitbestellingen, niet voor de losse verkoop.

   De "extra" die de bakker in de productiematrix invult (winkelvoorraad,
   `StockProduction`) telt sinds sep 2026 WEL mee als verbruik: dat deeg komt uit dezelfde
   pot en wordt er bovenop gebakken. Zonder die telling belooft de webshop broden waarvan het
   deeg al vergeven is (Korenschoof-weekend 5/6 sep: pot 95 kg, besteld 81,0 kg, extra 20,5 kg, en de
   teller bood nog 15 broden aan). De toonbank verkoopt fysiek uit die extra, dus hem ook
   meetellen zou dubbel zijn.

   Uitzondering: artikelen met een voorraad-muur (bakkerij-vlag `voorraad_actief` plus
   `Product.houd_voorraad`). Voor die artikelen is dezelfde `StockProduction`-rij geen extra
   bak maar de vulling van de voorraadpot, en die pot is al een eigen cap-laag. Zou de deegpot
   hem ook tellen, dan knijpt hij dicht op deeg dat de plank al begrenst. Dat geldt tot en met
   de varianten: de opt-in leeft op het hoofdproduct, terwijl de matrix elke variant als eigen
   rij toont en de voorraad per familie rekent.

   Sinds okt 2026 telt dezelfde extra ook in de dag-, week- en periodelimiet (schakelaar
   `Tenant.extra_telt_in_limiet`, standaard aan), met dezelfde uitsluiting uit dezelfde
   helper. Zie `docs/features/productie-quickview.md`.

> **Gewijzigd 10 dec 2026 (productowner, keuze 1a en 2a uit het onderzoek naar pot 6 Kerststol-deeg):**
> het vak is een **volgorde, geen plafond**. Beslissing 6, 8 en 10 hieronder staan er als
> geschiedenis; voor de teller, de muur en het bewerk-pad geldt nu voor elke klant
> `beschikbaar = vrije pot`. Zie "Wat de klant ziet" verderop.

6. **De kilo's worden verdeeld, niet als één pot leeggetapt.** *(Tot 10 dec 2026.)* De pot loopt niet op volgorde
   van binnenkomst leeg; elk product krijgt vooraf een deel. Reden: alleen met een verdeling
   kloppen de getallen in de webshop náást elkaar. Bij een gedeelde pot zou "nog 40 broden"
   en "nog 60 pistolets" tegelijk waar zijn terwijl je ze niet allebei kunt kopen.

7. **Deeg wordt tijdens het afrekenen tien minuten vastgehouden.** Zie hierboven, punt 2.

8. **Zachte schotten: eigen deel eerst, dan lenen.** *(Tot 10 dec 2026; vervangen door "het
   vak is een volgorde".)* Elk product heeft zijn eigen deel en mag
   lenen van wat de anderen niet gebruiken, met de regel dat lenen pas mag als het eigen deel
   op is. Zo blijft de teller in de praktijk tot laat op de dag staan zonder dat er ergens een
   tijdstip in de code hoeft: het populaire product eet vanzelf op wat de rest laat liggen.
   "Op" betekent daarbij: er past geen heel stuk meer in. Een gram-rest kleiner dan het
   deeggewicht van een stuk telt als leeg vak, anders zou die sliver het lenen blokkeren en
   het product "uitverkocht" tonen terwijl de pot nog kilo's vrij heeft.
   Voor B2B-klanten (prijscategorie anders dan retail) is het vak een ONDERGRENS, geen
   plafond: zij mogen altijd tot de vrije bak bestellen (`vak_als_plafond_for` in
   `products/services/dough_layer.py`, doorgegeven door checkout, edit-pad en catalogus).
   De vakken beschermen de anonieme webshop-mix; de handvol bekende zaken (een herberg die
   twaalf broodjes wil) hoort niet op een historisch vak van zeven te stranden zolang er
   deeg is. De pot zelf blijft ook voor hen de harde muur.

9. **De verdeling komt uit het gemiddelde van de afgelopen weken.** Geen vraagvoorspeller
   nodig; dit werkt bij elke bakkerij, ook een nieuwe. Wie de vraagvoorspeller wél aan heeft
   staan, kan die er later bovenop krijgen. Een tenant-brede sluiting (vakantie, feestdag
   met `blocks_orders`) telt niet mee als nul-verkoopweek: die datum wordt overgeslagen en
   het venster schuift een week verder terug, tot maximaal zestien weken
   (`MAX_HISTORY_LOOKBACK_WEEKS`). Zo geeft een vakantie geen te krappe startvakken aan de
   kleine producten in de weken na heropening.

10. **De volle pot wordt altijd uitgedeeld, geen buffer.** De hele 80 kg gaat naar de leden,
    naar verhouding van het weekgemiddelde. Een product zonder historie krijgt daardoor een
    deel van nul, en mag precies daarom meteen lenen van wat de anderen niet gebruiken (zijn
    eigen deel is per definitie op). Zo is een nieuw product gewoon verkoopbaar zonder een
    tweede mechanisme naast de zachte schotten.

11. **Vastgehouden deeg gaat van de zichtbare teller af.** Zie hierboven, punt 2.

12. **In één keer opleveren.** Geen tussenversie zonder verdeling: een pot die wél aftelt maar
    de kilo's niet verdeelt, geeft getallen die naast elkaar niet kloppen (zie beslissing 6),
    en dat is erger dan nog even wachten.

13. **De pool-code leeft in `products/`.** Daar staan alle andere plafond-lagen en de
    beschikbaarheids-engine al.

## Het venster: welke bak bedient welke dag

De bakker legt per bakdag vast hoeveel kilo hij maakt en welke afhaaldagen daaruit bediend
worden. De webshop stelt de omgekeerde vraag: een klant kiest vrijdag, uit welke bak komt dat.
Afhaaldagen uit dezelfde bak **delen de kilo's**: wat er donderdag verkocht wordt, gaat af van
wat er vrijdag nog over is.

De dag-uitzondering hangt aan de **bakdag**, niet aan de afhaaldag. Kilo's zijn een eigenschap
van de bak, en een bak bedient meerdere afhaaldagen; een uitzondering per afhaaldag zou voor
dezelfde bak twee tegenstrijdige getallen kunnen opleveren (donderdag 40 kg, vrijdag 60 kg,
terwijl het één deeg is). Zet de bakker een uitzondering op woensdag, dan wordt die ene bak
kleiner en merken donderdag en vrijdag dat samen. Nul kilo betekent: die bak gaat niet door.

De bak onthoudt daarbij wat het weekschema zei (sep 2026), zodat een scherm kan tonen dat een
getal met de hand gezet is en wat het anders geweest zou zijn.

Is een pot niet ingericht, staat hij uit, of wordt een afhaaldag door geen enkele bakdag
bediend, dan is er **geen venster** en doet de pot gewoon niet mee. De bestaande plafond-lagen
blijven dan wat ze waren. Nul teruggeven zou een half ingerichte pot de hele webshop laten
dichtzetten.

Dit staat los van de voorlooptijd (`Tenant.production_lead_days`). Die verschuift de
productiedatum van een order en vertaalt in de productieplanning een bakdag terug naar een
ophaaldag; hij begrenst nergens welke datum een klant mag kiezen. Het weekschema van een pot
is een eigen afbeelding en laat de voorlooptijd met rust.

De service leeft in `products/services/dough_window.py`. De webshop-lijst vraagt de vensters
voor alle potten in een keer op, zodat het aantal databasevragen niet meegroeit met het aantal
producten op de pagina.

## Twee bakken voor dezelfde dag

Een bakker maakt vrijdag honderd kilo voor zaterdag en zondag, en zaterdag nog veertig kilo bij
voor de zondag. Dat mag: dezelfde afhaaldag mag door meerdere bakken gevoed worden, en die kilo's
tellen op.

Wat een dag ziet, volgt uit de bakdatum. Een bak ligt altijd op of vóór de dag die hij bedient,
dus:

- **zaterdag** ziet alleen de vrijdagbak (100 kg), want de bijbak van zaterdag bestaat op dat
  moment nog niet voor de zaterdagverkoop;
- **zondag** ziet beide bakken samen (140 kg).

**Welke bak draagt een order?** Dat is de vraag waar het om draait. Een zondagverkoop kan uit de
vrijdagbak of uit de zaterdagbijbak komen, en die keuze bepaalt wat er zaterdag nog kan. De
rekening wijst wat er al verkocht is daarom toe aan de bak met de **smalste dagenlijst** die die
dag bedient: dat is de bak die voor de minste andere dagen bruikbaar is en dus het minst in de weg
zit. Veertig kilo zondagverkoop gaat zo naar de zaterdagbijbak, en zaterdag houdt zijn volle
honderd kilo.

Omgekeerd geldt het wel: wat er op zaterdag verkocht wordt kan alleen uit de vrijdagbak komen, dus
dat gaat af van wat er zondag nog is.

Daarom moeten twee bakken die een afhaaldag delen **genest** zijn: de dagen van de bijbak zitten in
die van de bak waarop hij aanvult. Vrijdag voor za+zo met zaterdag voor zo: goed. Vrijdag voor
za+zo met zaterdag voor zo+maandag: geweigerd, want dan hangt de teller van de ene dag af van een
gok over de andere. Liever een nette melding dan een getal dat op een aanname rust.

Een tweede eis: bakken die met elkaar samenhangen moeten **binnen zeven dagen** passen. Een bak
ligt altijd op of voor de dag die hij bedient, dus elke bak schuift zijn afhaaldagen vooruit.
Bakt de bakker op zaterdag voor za/zo/ma en op maandag weer voor de zaterdag daarna, dan duwen die
twee elkaar elke ronde een week op en is er bij een afhaaldag geen bak meer te vinden. Zo'n schema
herhaalt zich ook niet netjes per week, dus het wordt bij het opslaan geweigerd. De rekening zelf
kijkt daarnaast nooit verder dan zes dagen van de gevraagde dag, zodat een pot waarin zulke data al
stond niet alsnog vastloopt.

Wordt een schema geweigerd, dan toont het inrichtscherm de reden zelf, in een blok onder de
weekschema-editor dat blijft staan tot de bakker het opnieuw probeert of het bewerken afbreekt.
Bewust geen toast: de weigering is een alinea van ruim tweehonderd tekens, en een toast verdwijnt
na vijf seconden en is op een iPad niet te pauzeren. De weigering komt als een fout op het veld
terug (`{"bake_schedule": [...]}`) en niet als een losse melding (`detail`); het scherm leest beide
vormen. De meldingen noemen dagnamen en geen weekdag-nummers, want dat is wat een bakker leest.

Een dag-uitzondering raakt alleen zijn eigen bak; maakt de bakker zaterdag minder bij, dan blijft
de vrijdagbak wat hij was.

Bij het **bewerken** van een order komt haar eigen deeg vrij, anders zou een wijziging van zes
naar zes zichzelf tegenkomen. Dat deeg komt terug in de bak die het droeg, niet in de pot als
geheel: staat de order nu op vrijdag en verhuist hij naar zaterdag, dan levert een vrijdagse bijbak
daar niets op. De pot rekent die aftrek daarom zelf uit, op de dag waar de order staat, in plaats
van de kilo's achteraf bij de vrije ruimte op te tellen.

Het venster staat bekend onder de **eerste** bakdag. De bewaarde verdeling hangt aan die sleutel,
en die verschuift dus niet als er later een bijbak bij komt.

## De verdeling: wie krijgt welk deel

De kilo's van een venster worden vooraf over de leden verdeeld, naar verhouding van wat er de
afgelopen **acht weken op dezelfde weekdagen** verkocht is, omgerekend naar deeggewicht.
Dezelfde weekdagen, want een product dat vooral op zaterdag gaat, hoort geen groot deel van de
donderdagbak te krijgen. Toonbankverkoop en geannuleerde bestellingen tellen niet mee.
Gesplitste bestellingen tellen een keer, in de historie en in het verbruik: de parent is
audit-spoor, alleen zijn kinderen trekken deeg (`docs/reference/ORDER_SPLIT_INVARIANTS.md`,
sep 2026).

De extra-rijen van die weken tellen sinds sep 2026 mee in de verdeelsleutel, met dezelfde
definitie van verbruik als beslissing 5. Zonder dat zou de winkelvoorraad het vak van een
product opeten voordat er een klant is geweest: het product bakt wel deeg op, maar krijgt er
geen deel voor toebedeeld.

De pot gaat er altijd helemaal uit. Verwacht de historie minder dan er in de pot zit, dan wordt
er naar boven geschaald; verwacht hij meer, naar beneden. Er is geen aparte buffer.

Het afrondingsrestant gaat naar het lid met de grootste weggevallen fractie, bij gelijke stand
naar het laagste product-id. Zo komt de som nooit boven de kilo's uit en gaat er ook geen gram
verloren, en geeft dezelfde pot altijd dezelfde verdeling.

De verdeling wordt een dag bewaard, want hij hangt op historie en verandert niet door
binnenkomende bestellingen; alleen het verbruik doet dat, en dat wordt apart geteld. Alles wat de
verdeling wel verandert zit in de bewaarsleutel, zodat de bakker het meteen ziet in plaats van een
dag later: de kilo's, de leden, hun deeggewicht (dus ook een gecorrigeerd stuksgewicht of een
gewijzigd verliespercentage), en welke afhaaldagen uit de bak komen. Alleen de historie zelf
veroudert stil, en die vangt de dagelijkse vervaltijd op.

De service leeft in `products/services/dough_allocation.py`.

Sinds 10 dec 2026 begrenst deze verdeling niets meer (zie hieronder). De service staat er nog,
maar de laag roept hem niet meer aan; opruimen is een apart wachtrij-item.

## Wat de klant ziet: de vrije pot (sinds 10 dec 2026)

Elk product uit een pot toont wat er nog vrij is in de bakken die zijn afhaaldag bedienen, voor
elke klant (retail, gast en B2B gelijk):

    beschikbaar = max(0, kilo's van de dag - verbruik - vastgehouden deeg van anderen)

Het eigen vak uit de verdeling is alleen nog een **volgorde** en geen plafond: één bestelling mag
meteen lenen uit het vrije deeg.

**Waarom (onderzoek 10 dec 2026, pot 6 Kerststol-deeg bij Korenschoof).** Onder de oude "zachte
schotten" was het restvak het plafond zolang er nog een stuk in paste. Wie 40 Kerststol medium
in één keer wilde, kreeg "nog 10"; wie eerst 10 en daarna 28 bestelde, of een bestelling van 10
naar 38 wijzigde, kreeg alles. De webshop-teller en de muur (`check_and_reserve`) rekenden met
het vak, het bewerk-pad (`validate_capacity_delta`, via `pool_shortages`) zonder. Nu rekenen
teller, muur en wijzigen alle drie met hetzelfde getal. Voor een seizoenspot als Kerststol, waar
de 8-weekshistorie niets over de vraag zegt, is daarmee ook de verdeling uit beeld: er is geen
aparte schakelaar "zonder vakken" nodig, want elke pot rekent nu alleen op de pot.

**De prijs.** De getallen van de leden samen kunnen boven de pot uitkomen ("nog 68 medium" en
"nog 44 groot" uit dezelfde 37,5 kg). Wie het laatst afrekent, krijgt dan bij de muur "nog X";
de muur grendelt op de pot en houdt het fysieke maximum. De zichtbare sprong van vroeger ("nog
1", dan ineens "nog 5") is weg.

Tests: `products/tests/test_services_dough_vak_volgorde.py` (het Kerststol-scenario: teller,
muur en wijzigen op hetzelfde getal) en `products/tests/test_services_dough_layer.py`.

De laag leeft in `products/services/dough_layer.py` en komt als extra laag `pool` binnen in de
bestaande beschikbaarheids-engine; de strengste laag wint, zoals altijd.

## Afwijking van bestaand gedrag: de voorrangsregel

Dit is een bewuste wijziging aan getest gedrag en hoort expliciet benoemd.

De beschikbaarheids-engine doet nu een **harde stop** zodra er voor een dag een handmatige
dag-instelling bestaat (`products/services/availability.py`, `_layers_for_root`): die
instelling wint, en de week- en periode-lagen vallen weg. Voor de deegpot kan dat niet, want
beslissing 3 zegt dat de kilo's altijd het dak zijn. Een bakker die één losse dag bijstelt,
zou anders zonder het te weten de hele pot uitschakelen en meer verkopen dan er deeg is.

Daarom is de regel nu: **dag-instelling plus pot**, in plaats van dag-instelling alleen. De
strengste van de twee wint, zoals bij alle andere lagen. Zegt de dag-instelling 30 en past er
nog maar 10 aan deeg in, dan is het 10; zegt de dag-instelling 5 terwijl de pot 40 toelaat, dan
is het 5.

Week en periode blijven wel gewoon vallen bij een dag-instelling; daar verandert niets aan. De
pot is de enige uitzondering, en alleen wanneer de vlag aan staat en het product echt in een pot
zit. Er staan tests op die falen zodra iemand deze uitzondering weghaalt.

## Het deeggewicht per product

Het deeggewicht per stuk is wat de rekenmotor voor één stuk afweegt
(`bereken(recept, Bestelling(product, 1, hele_batches=False))`, R8b1): `stuksgewicht /
((1 - productieverlies/100) x (1 - bakverlies/100))` (verlies is een percentage van het deeg,
besluit productowner 10 dec 2026; tot dan stuksgewicht x (1 + p) x (1 + b)), met de verliespercentages van het recept van
het product, en voor een variant zonder eigen recept die van zijn ouder (`recept_van`, zoals de
motor; tot R8b1 kreeg zo'n variant de bakkerij-standaard). Dat getal is identiek bij elk aantal:
tien broden kosten exact tien keer zoveel deeg als een. Een brood van 800 gram bij 2 procent
productieverlies en 12 procent bakverlies kost dus 927,64 gram deeg (was 913,92). De pot roept de motor zelf
niet aan (de webshop-lijst moet in een vast aantal query's blijven); een test borgt dat het getal
op 0,01 g gelijk is aan `bereken`.

De verliespercentages volgen de bestaande cascade: eerst wat op het recept staat, anders de
standaard van de bakkerij. Driekwart van de producten heeft helemaal geen recept en gebruikt
dus gewoon de bakkerij-standaard.

De service leeft in `products/services/dough_weight.py`.

## Producten zonder stuksgewicht

Een product zonder stuksgewicht kan niet gewogen worden. Zo'n product valt **zichtbaar**
buiten de pot met een melding in de backoffice, of de bakker vult een handmatig deeggewicht
in op het lidmaatschap; dat handmatige getal wint altijd van de berekening en is meteen het
reparatieluik voor een stuksgewicht dat niet klopt. Wat het nooit doet: stilletjes als 0 gram
meetellen, want dan verkoopt de webshop er oneindig veel van. Hetzelfde geldt voor een
negatief verliespercentage: deeg kan niet aangroeien, dus dat is invoer-rot en geen getal om
mee te rekenen.

Om dezelfde reden rekent de pot met het **totale** deeggewicht per stuk en niet met het
aandeel basisdeeg uit de receptenboom: bij sommige receptvormen geeft de rekenmotor daar 0
gram terug. De recept-koppeling wordt alleen gebruikt om leden vóór te stellen, nooit om te
rekenen.

## Twee klanten tegelijk: de grendel en de groep

Een gedeelde pot maakt twee dingen stuk die bij een gewoon plafond vanzelf goed gingen.

**De grendel zat op het verkeerde slot.** Bij het afrekenen wordt de rij van het product op slot
gezet, zodat twee klanten die tegelijk hetzelfde brood bestellen op elkaar wachten en niet
allebei dezelfde laatste stuks krijgen. Bij een pot zit de voorraad niet in het product maar in
de bak: twee klanten met een verschillend brood uit dezelfde bak zetten dan verschillende sloten
om, lezen allebei dezelfde vrije kilo's en gaan er samen overheen. Daarom valt de grendel bij
een product dat in een pot zit op de **pot**, en niet meer op het product. Alle broden uit die
ene bak wachten zo op elkaar; andere bakken en losse producten merken er niets van, want een
slot op alles tegelijk zou de hele webshop serialiseren.

**Producten zonder eigen plafond werden overgeslagen.** De check heeft een snelpad: een product
zonder dag-, week- of periodeplafond heeft geen limiet, dus die hoeft niet nagerekend te worden.
Een pool-lid heeft precies dat profiel, en zijn plafond hangt aan de bak. Zonder aanpassing glipt
juist het product waar deze feature over gaat ongecontroleerd langs de muur. Het snelpad telt een
actief lidmaatschap nu mee als een aanwezig plafond.

**Elk apart passend is niet hetzelfde als samen passend.** De check kijkt per product. Drie
broden van een kilo uit een bak van tien passen dus elk moeiteloos (elk ziet de hele vrije bak),
terwijl vier plus vier plus vier twaalf kilo is. Daarom worden producten uit dezelfde pot bij het
afrekenen **als groep** getoetst: alles wat er in de bestelling uit die bak komt, bij elkaar
opgeteld tegen wat er nog in de bak zit. Dat gebeurt binnen dezelfde transactie als de
per-product-controle, zodat de grendel tot het einde blijft staan.

De melding noemt in dat geval de **bak** en niet een van de producten: "Wit basisdeeg - niet
genoeg deeg voor deze combinatie (nog 10.0 kg, gevraagd: 12.0 kg)". Zou er een product staan, dan
gaat de bakker zoeken naar een plafond dat er niet is; de knop die hij moet omzetten zijn de
kilo's van de bak. Bij een bestelling met maar één product uit een pot blijft de gewone melding
staan, want dan is de per-product-controle al minstens zo streng.

**Het bewerk-scherm toetst dezelfde pot**, en houdt de grendel op de bak vast tot de hele
bewerking getoetst is; anders lezen twee gelijktijdige bewerkingen dezelfde vrije kilo's. Een order aanpassen in de backoffice loopt niet langs
het afrekenpad, dus daar staat de groepstoets apart. Met een verschil: bij het bewerken telt de
pot al vanaf een lid, want de order geeft zelf deeg terug en dat van andere regels uit dezelfde
bak komt ook vrij. Vervangt een bakker vijf pistolets door vier extra broden, dan hoort dat te
mogen; een per-product-aftrek kent alleen zijn eigen regels en zou hem tegenhouden. Daarom precies
een toets per pot: het product zelf slaat de potlaag dan over.

**Toch doorzetten bij een pot-tekort.** Weigert het bewerk-scherm op de pot, dan krijgt de eigenaar
dezelfde "Toch doorzetten"-vraag als bij een product-plafond. De regel-API's (`lines/add` en
`lines/update`) zetten daarvoor bij elke cap-weigering `capacity: true` plus `capacity_problems` in
de 400-JSON; de pagina opent de vraag op die vlag en niet op woorden in de foutzin. Bij een
pot-tekort toont de vraag de zin met de bak en de kilo's, zonder stuks-aantallen. Wie de vraag niet
heeft (geen eigenaar), ziet de foutzin als melding. Let op: een product zonder deeg toevoegen
(bijvoorbeeld broodzakken) toetst de hele bestelling opnieuw, dus ook dan kan een al overboekte pot
weigeren. Aanleiding: 19 nov 2026, een regel zonder deeg die zonder uitweg werd geweigerd.

Een bakkerij zonder pot merkt van dit alles niets: staat de vlag uit, dan loopt het afrekenen
langs precies hetzelfde pad als voorheen, zonder extra transactie en zonder extra query.

## Deeg vasthouden tijdens het afrekenen

Een klant die op "afrekenen" klikt en zijn gegevens invult, mag in die minuten niet ingehaald
worden door iemand die de laatste kilo's uit de bak koopt. Zodra hij begint met afrekenen wordt
zijn deeg **tien minuten vastgehouden**. Haakt hij af, dan valt het vanzelf vrij; er is geen
administratie die opgeruimd moet worden. Precies hetzelfde mechanisme als bij de tijdsblokken,
met dezelfde tien minuten.

Het claimen gebeurt vanuit het afrekenscherm, via een eigen endpoint naast dat van de
tijdsblokken: zodra de klant daar zijn afhaaldag kiest stuurt de winkel zijn mandje mee, en de
server rekent zelf uit hoeveel deeg dat per bak is. Bewust de server: een meegestuurd gewicht zou
een klant zijn eigen verbruik laag laten houden. Elke paar minuten wordt de claim ververst zolang
hij in de checkout staat, en zodra de bestelling rond is valt hij vrij, want vanaf dat moment telt
de bestelling zelf mee in het verbruik. Mislukt het claimen, dan blokkeert dat niets: de hold is
zacht, de harde muur staat bij het indienen.

De hold hangt aan een identiteit in de sessie-gegevens, niet aan de sessie-sleutel. Reden: logt een
klant midden in het afrekenen in, dan vernieuwt de sleutel en zou zijn eigen claim van een minuut
eerder niet meer als "van hemzelf" tellen; zijn teller stond dan tien minuten te laag door zijn
eigen mandje. De gegevens overleven die wissel wel. De tellers (catalogus `/api/products/?date=` en
`cart_capacity` op de datumcheck) geven sinds 10 okt 2026 dezelfde identiteit door
(`eigen_holder` in `api/views/webshop_dates.py`, alleen-lezend via `bestaande_holder_id`); daarvoor
gaven ze de sessie-sleutel door, en die kent de hold niet, zodat je eigen claim je eigen teller toch
drukte. Zie `docs/features/uitverkocht-duidelijk.md`.

**Een hold is advies, geen feit.** Hij telt mee in de teller, maar niet in de muur bij het
indienen; daar telt alleen wat er echt besteld is. Zelfde onderscheid als bij de tijdsblokken, en
met een reden: het claim-endpoint is publiek, dus zou een hold de muur dichtzetten, dan kon iemand
die niets koopt de verkoop stilleggen. Er wordt bovendien nooit meer vastgehouden dan er in de bak
zit.

**Hooguit een kwart per vasthouder, de helft per IP (BakteamROOD okt 2026, B7, besluit van de productowner
2a).** Zonder grens kon één mandje met veel stuks de hele pot vasthouden, en zakte de teller
voor iedereen naar nul tot de hold verliep. Nu houdt een vasthouder hooguit `HOLDER_SHARE`
(25%) van wat de afhaaldag uit de pot kan krijgen vast, en alle vasthouders vanaf hetzelfde IP
(`get_client_ip`, dus `CF-Connecting-IP`; IPv6 per /64) samen hooguit `IP_SHARE` (50%): elk anoniem verzoek is
een nieuwe vasthouder, dus de grens per vasthouder alleen helpt niet. De IP-teller staat in de
cache naast de holds en telt alleen holds die nog leven; je eigen hold telt bij verversen niet
tegen jezelf. Het is een zachte grens: de bestelling zelf toetst de muur nog steeds bij het
indienen, dus een klant met een groot mandje kan gewoon bestellen.

Wat een ander vasthoudt, gaat **van de zichtbare teller af** (beslissing 11). Zonder dat ziet een
klant een getal dat op dat moment al van iemand anders is, en krijgt hij bij het afrekenen alsnog
nee: erger dan een teller die even lager staat. De prijs is dat het getal bij drukte kan zakken
en tien minuten later weer stijgen. Zijn eigen vastgehouden deeg telt nooit tegen hem, anders zou
hij zijn eigen bestelling blokkeren.

Het vastgehouden deeg hangt aan de **afhaaldag**, niet aan een product: alle broden voor dezelfde
dag zien dezelfde tien minuten. Bewust de afhaaldag en niet de bak: welke bak dat deeg levert
bepaalt de toewijzing, en die kan per dag anders uitpakken zodra een groep uit meerdere bakken
bestaat. Zo telt een hold mee als verbruik op zijn eigen dag en wijst dezelfde rekening als bij een
echte bestelling hem aan de juiste bak toe; onder de bak zou een zondag-mandje de zaterdagteller
laten zakken. In de backoffice-cijfers komt het niet voor; die gaan over de planning, niet over wie
er op dit moment staat af te rekenen.

## Wie zette de kilo's om: het logboek

De kilo's zijn de knop die de verkoop open- en dichtzet. Gaat er een dag iets mis, dan moet te
achterhalen zijn wie hem wanneer heeft omgezet en wat de vorige stand was. Elke wijziging aan een
pot schrijft daarom een regel in het logboek: het aanmaken, het bijstellen van de kilo's of het
weekschema, het uitzetten, het verwijderen, de ledenlijst, en de uitzondering op een losse
bakdag. Steeds met de oude en de nieuwe waarde erbij, net als bij de bestaande dag-instellingen.

Alle invoer loopt langs een serializer die het weekschema weigert als het niet klopt (een bakdag
zonder kilo's, twee bakdagen die dezelfde afhaaldag bedienen, een negatief getal). Daarachter
staat hetzelfde vangnet nog een keer in het schrijfpad zelf, want een management-commando of een
shell-sessie loopt niet langs de buitendeur; liever een uitzondering dan een pot die stilletjes
de verkeerde kilo's belooft. Datzelfde geldt voor het bron-recept (alleen een recept van deze
bakkerij) en voor twee regels die naar hetzelfde product wijzen: dat laatste kan, doordat twee
varianten dezelfde capacity-root delen, en dan is niet te zeggen welk handmatig gewicht wint.

Een handmatig deeggewicht komt binnen op het product dat de bakker aanwees, maar het lidmaatschap
hangt aan de capacity-root. Die vertaling gebeurt in het schrijfpad; zonder dat verdwijnt het
gewicht stil zodra iemand een variant aanwijst.

## De leden hoeven niet met de hand

Het systeem weet al welke producten hetzelfde basisdeeg delen: dat staat in de recepten
(dezelfde koppeling waarop het bereidingsoverzicht zijn families bouwt). Bij een pot met een
basisdeeg-recept stelt de backoffice die producten voor. Het blijft een **voorstel**: er wordt
niets geschreven, de bakker vinkt aan. Dat is bewust, want de receptdata dekt maar een deel van
de producten en klopt niet overal. Een pot zonder recept-koppeling geeft gewoon geen voorstel en
de leden worden met de hand gekozen.

Producten die al in een andere pot zitten vallen uit het voorstel: een product hoort bij hoogstens
een pot, anders telt zijn deeg dubbel.

## Het scherm van de bakker

De potten staan in de instellingen onder Productie, als tab **Deegpotten**. Die tab bestaat
alleen voor een bakkerij die de functie aan heeft staan: hij verschijnt niet in de zijbalk en de
URL stuurt terug naar het begin. Anders belooft het menu iets wat er niet is.

Inrichten gebeurt op datzelfde scherm. "Weekschema aanpassen" klapt zeven dagrijen open: vink de
dagen aan waarop je dit deeg maakt, vul de kilo's in en kies met de dag-knopjes welke afhaaldagen
uit die bak komen. Een afhaaldag hoort bij een bak, dus hij mag maar een keer gekozen worden; het
scherm zegt dat voordat het opslaat. "Producten kiezen" toont alles wat te koop is, met wat er al
in zit en wat het recept voorstelt bovenaan; producten die al in een andere pot zitten staan er
niet bij. Een lid dat tijdelijk op inactief staat blijft er wel bij staan, gemarkeerd: het scherm
stuurt de hele ledenlijst terug, dus wie er niet in staat valt uit de pot en zou daarna zonder
deegplafond verkopen.

Daartussen staat **"Welk deeg is dit"**: een keuzelijst met de basisdegen die deze bakkerij al in
zijn recepten heeft. Er bestaat geen vlag "dit recept is een basisdeeg"; een recept WORDT een deeg
doordat andere recepten ernaar wijzen (`recipes/services/recipe_basisdeeg.py`), en dat is dezelfde
bron waarop het bereidingsoverzicht zijn families bouwt. Kiest de bakker daar zijn deeg, dan weet
het systeem meteen welke producten eruit komen. Heeft hij nergens een basisdeeg gekoppeld, dan is
de lijst leeg en verschijnt het veld niet; dan kiest hij de producten met de hand.

Een veld dat niet meegestuurd wordt, wordt niet gewist: het scherm stuurt bij "weekschema opslaan"
alleen naam, schema en de actief-vlag mee, en zonder dat onderscheid verdween de recept-koppeling
bij elke opslag.

Per pot toont het scherm de week in een oogopslag (welke dag bakt, hoeveel kilo, en welke
afhaaldagen daaruit bediend worden) en de producten met hun deeggewicht per stuk. Een product
zonder deeggewicht wordt **getoond met de melding dat het niet gewogen kan worden**, niet stil
weggelaten: zou het verdwijnen, dan denkt de bakker dat het uit de pot komt terwijl het in
werkelijkheid onbeperkt doorverkoopt.

## De teller in de webshop

De badge rechtsboven op de productfoto verandert niet; alleen de bron van het getal. Waar hij
vroeger een plafond per product afdroeg, telt hij nu het deel van de bak dat dit product nog kan
maken. Een klant die drie broden uit dezelfde bak naast elkaar ziet staan, ziet drie getallen die
elk kloppen voor dat brood; samen beloven ze niet meer dan er in de bak zit zolang er niet geleend
wordt (beslissing 14).

Zonder gekozen dag staat er niets, precies zoals voorheen: de webshop weet dan niet uit welke bak
de bestelling zou komen.

**De teller telt het eigen mandje mee.** Dat is nieuw en het geldt voor elk product met een
plafond, ook zonder deegpot: het getal is wat er voor DEZE klant nog over is, niet wat er in de
winkel ligt. Legt hij zes broden in zijn mandje, dan staat er "nog 4"; is alles wat er nog was van
hem, dan staat er "Alles in je mandje". Is de bak leeg geraakt aan een ander product uit
diezelfde bak, dan staat er "Niet meer beschikbaar": dat is iets anders dan alles zelf hebben.

Bij een gedeelde bak gaat dat een stap verder: zes broden verlagen ook de teller van de pistolet,
want die komen uit hetzelfde deeg. Zonder dat belooft de winkel iets wat het eigen mandje van die
klant al heeft opgemaakt, en loopt hij pas bij het afrekenen tegen de muur; de plus-knop en de
aantal-stapper remmen op datzelfde getal, dus in de praktijk komt hij daar niet meer. De winkel
rekent dat zelf uit met het pot-id, het deeggewicht per stuk en de vrije ruimte die in de
productlijst meekomen.

**Het query-budget is de harde eis.** De productlijst is een publiek endpoint; een berekening per
product zou daar een N+1 opleveren die met elke pagina meeschaalt. Potten, leden, verdeling en
vastgehouden deeg worden daarom in een vast aantal queries voor de hele lijst opgehaald: het
aantal hangt af van het aantal potten (typisch een of twee), niet van het aantal producten. Er
staat een test op die vier producten in dezelfde pot even duur laat zijn als twee.

## Waarom staat dit product op dit getal

De limieten-modal toont alle plafonds van een product op een dag, met de bindende laag
gemarkeerd. De pot staat daar nu als eigen rij bij: **Deegpot**, met wat er nog bij kan. Zonder die
rij ziet een bakker een product op zes staan zonder ergens een limiet te vinden, en gaat hij
zoeken naar iets wat er niet is.

De rij is **bewerkbaar** sinds 4 sep 2026. Dat draait de eerdere keuze terug dat de kilo's maar op
een plek gezet worden ("een knop, een plek", jul 2026): de matrix is waar de bakker staat als hij
het nodig heeft, en hem daar wegsturen naar het deegpotten-scherm kost hem zijn plek in de
planning. Hij typt de kilo's van die bak, slaat op, en ziet de teller meteen meebewegen. De link
"weekschema" blijft staan voor het schema zelf.

Een veld **per bak**, niet per dag: de uitzondering hangt aan de bakdag, dus twee bakken voor
dezelfde afhaaldag krijgen elk hun eigen getal. Leeg opslaan zet het weekschema terug, 0 betekent
dat er die bak geen deeg uit deze pot komt. Naast de naam staat waar het getal vandaan komt
("weekschema" of "uitzondering, weekschema 95,0"), en eronder wat er in de bak zit: besteld, extra,
en of er nog ruimte is of hoeveel er boven de pot uit gebakken wordt.

De rij is bewerkbaar vanuit **elke opener** van de modal: de matrix, de productlijst, de quick view
en de cap-weigering bij bestellen. Dat is bewust; de modal is een gedeeld component en een rij die
zich per opener anders gedraagt is een bug in de dop. De uitleg onder de uitkomst blijft: "Dit komt
uit de kilo's deeg in je pot."

De **opener in de matrix** is een knop "pot" naast het extra-vak, alleen zichtbaar als de
deegpot-vlag aan staat. Hij hangt aan de tenant-vlag en niet aan het product: de matrix weet zonder
extra query niet welk product in een pot zit, en een product zonder pot krijgt gewoon de modal
zonder pot-rij. De knop heeft dezelfde maat als de bestaande "!"-knop (22px hoog) en dus niet de
44px uit de tap-target-richtlijn; dat is een bewuste afwijking, want een grotere knop maakt elke
matrixrij hoger en de matrix is een dicht planningsscherm.

**De payload achter die rij** (sep 2026) draagt alles om de rij te laten spreken: welke pot, welke
bak of bakken met datum en kilo's, of die kilo's uit het weekschema komen of met de hand gezet
zijn (met het weekschema-getal ernaast), en wat erin zit, gesplitst in besteld, extra en vrij.
Kilo's met drie decimalen, zoals `set_day_kilos` ze leest. Het detail komt uit dezelfde berekening
als de teller (`pool_layer_with_detail`) en kost geen extra query; vastgehouden deeg telt in de
vrije ruimte mee maar nooit als besteld. Het verbruik is dat van de HELE pot in dat venster, niet
van het product waarvan de modal open staat: de kilo's zijn van de bak.

Ook hier geldt de uitzondering op de voorrangsregel: heeft de bakker voor die dag een handmatige
instelling gezet, dan verdringt die week en periode maar niet de pot. De strengste van de twee
wint, en de modal wijst de juiste aan.

## Waar de code leeft

- `core/models/tenant.py` - `dough_pool_enabled`, de feature gate.
- `core/admin.py` - fieldset "Automatische deegcap".
- `products/` - de pool-modellen, de services en de pool-laag in de engine (vanaf COMMIT_2).
- `products/services/availability.py` - de grendel op de pot en het snelpad (`check_and_reserve`).
- `products/services/dough_stock.py` - de extra-rij uit de matrix als verbruik, met de
  vertaling matrix-dag naar afhaaldag.
- `products/services/dough_breakdown.py` - het pot-detail voor de limieten-modal: bakken,
  kilo's, bron, verbruik in kilo's en de kilo's per stuk van het geopende product.
- `products/services/dough_hold.py` - deeg tien minuten vasthouden tijdens het afrekenen, en de
  vertaling van een mandje naar grammen per bak.
- `api/views/webshop_dough_hold.py` - het publieke endpoint dat de checkout aanroept.
- `products/services/dough_pool_admin.py` - het schrijfpad met het logboek en het vangnet.
- `api/serializers/dough_pool.py` - de buitendeur voor pot-beheer.
- `api/views/dough_pool.py` - de endpoints; alleen HTTP, de logica zit in de services.
- `core/views_settings_deegpotten.py` en `templates/settings/_tab_deegpotten.html` - het scherm.
- `products/services/dough_pool_suggest.py` - het leden-voorstel uit de basisdeeg-koppelingen.
- `orders/services/dough_pool_grouping.py` - de groepstoets per pot, bij afrekenen en bewerken.
- `orders/services/capacity.py` - het bewerk-pad, met dezelfde groepstoets.
- `orders/services/capacity_error.py` - de weigering die de bak noemt in plaats van een product.

## Status

COMMIT_1 tot en met COMMIT_15 van zestien zijn af: de vlag, de modellen, de zeven services, de
pool-laag in de engine, de voorrangsregel, de race-veiligheid, het vasthouden, het schrijfpad
met logboek, de endpoints, het scherm, de webshop-teller en de
limieten-modal. Het claimen
zelf vanuit het afrekenscherm komt met de webshop-commit; de teller trekt het al af. Zolang de vlag bij elke tenant
uit staat, verandert er niets aan het bestaande gedrag.
