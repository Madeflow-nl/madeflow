# Kassa-tafelplan (de zaal)

**Status**: live sinds v2.76.0 (het tekenen van de zaal en het bedienen aan
tafel). Op branch `feature-zaal-v4` in bouw: versie v4, "het paneel wordt de
tafel". Anker: `docs/mockups/kassa_zaal_v4_paneel_wordt_tafel_2026-09-06.html`
(akkoord van de productowner 6 sep 2026), plan `docs/plans/PLAN_KASSA_ZAAL_PANEEL_WORDT_TAFEL.md`.
Deze doc beschrijft het v4-model; secties die pas met v4 komen staan met
"(v4)" erbij.

## Wat

De eigenaar tekent de zaal: tafels krijgen een naam en een plek op een vlak. De
bediening ziet de open tafels altijd rechts in beeld, tikt er een aan om de
rekening te bewerken (bijbestellen, corrigeren, splitsen, fooi, bon, verhuizen)
en rekent aan het eind af. Daarna staat de tafel weer vrij. Een
toonbankbestelling zet je met **Tafel opslaan** op een echte tafel.

Op de vloer bestaat "tafel" nog maar in één betekenis: de kolom, de kaart en de
knop "Tafel opslaan" wijzen naar dezelfde tafels.

## Waarom een tafel geen mandje is

Dit is de regel waar het hele ontwerp op hangt.

Een **mandje** is wat de klant aan de balie nu aan het bestellen is. Het leeft in
de browser (localStorage), het is van dat ene apparaat, en het is pas een
bestelling zodra er afgerekend wordt.

Een **tafel** is een eigen ding op de server: aan een bezette tafel hangt een
echte `Order`. Je opent hem en bewerkt hem; je laadt hem nooit in het mandje.

Daarom geldt: **een tafel openen raakt het toonbankmandje niet aan.** Staat er een
mandje klaar en opent iemand een tafel, dan blijft dat mandje precies waar het is
en zegt een toast "Terras 3 geopend. Mandje bewaard: 3 regels EUR 12,40". Sluiten
geeft het mandje terug. Elke flow die het toonbankmandje wist of vervangt bij
tafelwerk is een bug, geen keuze.

De oude knop **Tafel opslaan** deed het anders: die parkeerde het mandje als los
kladje (`HeldCart`), en terugladen verwijderde dat kladje (delete-on-resume).
Tussendoor bestond de tafel niet en telde er niets mee in de omzet. Dat model is
in v4 verlaten: "Tafel opslaan" zet het mandje nu op een echte tafel. Het kladje
gaat uit de UI; het model en de endpoints blijven nog een release staan
(`docs/features/kassa-tafel-opslaan.md`).

## Waar de code leeft

| Laag | Bestand | Verantwoordelijk voor |
|---|---|---|
| Model | `kassa/models.py:Table` | Naam, plek, vorm, stoelen, `current_order` |
| Model | `kassa/models.py:FloorElement` | Muren, deuren, ramen, toonbank, vitrine, planten |
| Service | `kassa/services/tafelplan.py` | Tafels: plan opslaan, openen, bijbestellen, afrekenen, `regels_kort` |
| Service | `kassa/services/tafel_samenvoegen.py` | Twee tafels samenvoegen (v4) |
| Service | `kassa/services/tafel_standaardrij.py` | `ensure_default_tables`: zes tafels voor een bakkerij zonder zaal, via `api/tables/standaardrij/` (v4) |
| Service | `kassa/services/tafel_betalen.py` | QR en Bitcoin op een tafel-order (v4) |
| Service | `kassa/services/floorplan.py` | Bouwlaag: de zaal zelf opslaan en lezen |
| Buitendeur | `kassa/serializers.py` | `FloorPlanSerializer`, `FloorElementsSerializer`, `TableOpenSerializer`, `TableLinesSerializer`, `TableSettleSerializer`, `TableMoveSerializer`, en (v4) `TableMergeSerializer`, `TableQrStartSerializer`, `TableBitcoinStartSerializer` |
| Views | `kassa/views_tafelplan.py` | `/api/tables/...` en `/api/floor/...` |
| Rekenkant | `static/js/kassa/zaal_bouw.js` | Meetlint, vastklikken, vormen, de bouwlaag als svg |
| Besturing | `static/js/kassa/zaal.js` | Gereedschap, slepen, opslaan, bedienen |
| Rekening | `static/js/kassa/zaal_rekening.js` | Regels, splitsen, fooi, bon, verhuizen |
| Kolom en paneel | `static/js/kassa/tafel_paneel.js` | De kolom "Open tafels", het tafelpaneel, de 30 s-timer (v4) |
| Balierekening | `kassa/services/balierekening.py`, `kassa/views_balie.py`, `kassa/serializers_balie.py` | Gesplitste toonbankverkoop, teruggeven |
| Betalen | `static/js/kassa/tafel_betalen.js` | Betaalkeuze en wachtschermen aan tafel (v4) |
| Stijl | `static/css/kassa/zaal.css` | De strakke plattegrond en de editor |
| Stijl | `static/css/kassa/tafel_paneel.css` | Kolom, tegels en het tafelpaneel (v4) |
| Scherm | `templates/kassa/_zaal.html` | De Zaal-tab: kaart plus kolom |
| Scherm | `templates/kassa/_open_tafels.html` | De kolom "Open tafels" (v4) |
| Scherm | `templates/kassa/_tafelpaneel.html` | Het tafelpaneel in de accentkleur (v4) |

## De zaal inrichten

De editor heeft twee standen. In **bouwen** trek je een muur van punt naar punt:
hij klikt vast op een halve meter, blijft recht, en de lengte in meters loopt
mee onder je vinger. Een deur of raam valt altijd op de dichtstbijzijnde muur en
nooit los op de vloer. In **inrichten** zet je toonbank, vitrine, planten en
tafels neer, en versleep je wat er al staat. Wat je op dat moment niet bewerkt
zakt naar achter, zodat je niet per ongeluk een tafel oppakt terwijl je bouwt.

Deuren en ramen worden niet uit de muur geknipt in de data: ze liggen erop en de
tekenlaag maakt ter plekke het gat. Zo blijft een muur één ding, ook als de deur
later verschuift.

Wat je gaat neerzetten zie je vooraf in zijn **echte vorm en maat**: een
toonbank als langwerpig blok, een plant als klein rondje, een tafel in zijn
eigen grootte, en een deur of raam liggend op de muur die eronder gevonden is.
Staat er geen muur, dan is er geen voorbeeld, en dat is meteen het antwoord.

Een tafel heeft een **breedte en een diepte los van elkaar** (`size_x` en
`size_y`, in vloer-eenheden, elk tussen 70 en 260 oftewel 56 tot 208 cm). Zijn
ze gelijk, dan is de tafel rond of vierkant; verschillen ze, dan wordt het
vanzelf een ovaal of een langwerpige tafel. De vorm (rond of hoekig) blijft een
aparte keuze.

Verstellen gaat met de greep rechtsonder op de gekozen tafel: slepen rekt hem
vanuit het midden uit, en bij loslaten klikt de maat vast op tien eenheden
(8 cm). Het kaartje leest de maat af in centimeters. De service vult de
standaardmaat in als een caller de buitendeur oversloeg.

## Onderdelen bijwerken

In de bewerkmodus staat bovenaan het palet een knop **Aanwijzen**. Zolang die
aanstaat, tikt u onderdelen aan in plaats van nieuwe te plaatsen. Een aangetikt
onderdeel kun je verslepen (het beginpunt klikt bij loslaten op het raster),
een kwartslag draaien, een kleur geven of verwijderen. Bij een deur of raam
draait de knop niet het onderdeel maar de kant waar hij opendraait.

Dunne onderdelen zoals een muur of deur hebben een onzichtbare, ruimere
trefzone; anders is een streep van een paar pixels met een vinger niet te raken.

De kleuren komen uit een vaste lijst (`FLOOR_COLORS` in `kassa/models.py`), niet
uit een vrije kleurkiezer: een zaal die iemand zelf inricht blijft zo bij het
huis passen. De service weigert een kleur die er niet in staat.

Twee dingen die de tekenlaag afdwingen:

- De vloer houdt altijd zijn verhouding. Anders worden ronde tafels ovaal en
  klopt de plek van een muur niet meer met die van een tafel.
- De bouwlaag wordt als svg-**tekst** opgebouwd (`zaal_bouw.js`). Alpine kan geen
  `x-for` binnen een `<svg>`: de gekloonde knopen belanden in de html-namespace
  en tekenen niet. Labels van de gebruiker worden daarbij geescaped.

## Eén meetlint voor de hele zaal

De vloer is 1000 bij 900 eenheden en 125 eenheden zijn een meter, dus 8,00 bij
7,20 meter (`kassa/models.py`). Tafels en bouwelementen rekenen allebei in die
eenheden, niet in pixels. Daardoor klopt hetzelfde plan op een iPad, een
telefoon en een groot scherm, passen muren en tafels op elkaar, en kan de editor
een muurlengte in meters tonen zonder gok. Vastklikken gebeurt op een halve
meter; fijner is met een vinger niet te doen.

## De zaal is per bakkerij in te stellen

De vloer is standaard 8,00 bij 7,20 meter, maar in de bewerkmodus stel je hem in
met de knoppen onderaan: breedte en diepte apart, per halve meter, tussen 3 en
24 meter, met een knop om hem vierkant te maken. De maat staat op
`KassaSettings` (`floor_width`, `floor_height`) en geldt per bakkerij.

De zaal kan ook **rond** zijn: dan is de vloer een ovaal binnen dezelfde breedte
en diepte, en even breed als diep geeft een cirkel. Het raster en alles wat
buiten de rand valt wordt afgesneden, dus de rand leest als de wand. Muren blijf
je recht tekenen; gebogen muursegmenten bestaan niet. Wat je opslaat wordt
geknipt op de rechthoek om de ovaal heen, niet op de ovaal zelf: dat scheelt
rekenwerk en die hoeken zijn op het scherm toch niet bereikbaar.

Het meetlint verandert daarbij niet: bestaande muren en tafels houden hun plek
in meters, de vloer loopt alleen verder door. Verkleinen laat staan wat buiten
de nieuwe zaal valt, dus je kunt het terugdraaien door weer te vergroten. Wat je
opslaat wordt wel geknipt op de ingestelde zaal, zodat er nooit iets buiten de
vloer in de database komt.

## De ring om een bezette tafel

`table_state` geeft `stil_minuten` mee: hoelang er niets meer aan de tafel
gebeurd is, gemeten vanaf de laatste wijziging van de bestelling. De kassa tekent
daar een ring mee die voller loopt naarmate de tafel langer stilstaat, groen bij
net besteld en accent zodra het lang stil is. Een uur stilte is een volle ring.

## Een lopende tafel is nog geen omzet

`open_table` maakt de order met `payment_method="not_paid"`. Die methode staat
niet in `REVENUE_PAYMENT_METHODS` (`core/constants.py`), dus een tafel die de
hele avond openstaat telt nooit mee in de dagomzet of de boekhouding. Pas bij
`settle_table` wordt de echte methode (contant of pin) gezet en gaat de order
naar `completed`; dan pas landt de omzet.

Gevolg dat je moet weten: een openstaande tafel is wel een gewone bestelling en
verschijnt dus in de backoffice-orderlijst. Zichtbaar en herstelbaar; of dat zo
moet blijven is een aparte keuze.

## Bijbestellen hergebruikt de kassa-upsell

`add_lines_to_table` roept `add_upsell_lines` aan met `fulfilment_types=("counter",)`.
Die service kende alleen afhaal-orders; de toegestane soort is nu een parameter
in plaats van een vaste `"pickup"`-controle. Alles eromheen blijft gelden:
idempotentie op de sleutel, het kassa-plafond voor een vrij bedrag, de rij-lock
en de dagomzet-reparatie.

## Wat een misklik kost, en wat we daartegen doen

Aan een tafel hangt geld, dus het scherm is hier bewust trager dan de rest van
de kassa:

- **Een tik boekt niet meteen.** Tik je een tafel aan met een gevuld mandje, dan
  verschijnt eerst een bevestiging ("3 regel(s) naar Tafel 3"). Pas daarna gaat
  het naar de server.
- **Een tweede tik telt niet mee.** Zolang een boeking loopt staat er een slot op
  (`zaalBezig`), en dezelfde poging houdt dezelfde idempotentie-sleutel: komt hij
  twee keer aan, dan boekt de server hem één keer.
- **Eén handler per stand.** In bewerken luistert de tafel op `pointerdown` (voor
  slepen), in bedienen op `click`. Stonden ze allebei aan, dan vuurde één tik
  twee handelingen; dat verdubbelde een bijbestelling.
- **De sheet toont verse cijfers.** Bij het openen wordt de zaal opnieuw
  opgehaald, en zolang je bedient ververst hij elke halve minuut. Anders leest de
  kassier een bedrag van een paar minuten geleden.

## Een tafel die vastloopt

Wordt de bestelling buiten de kassa om afgerond, geannuleerd of terugbetaald,
dan is hij niet meer af te rekenen. `table_state` geeft daarom `afrekenbaar`
mee: is die onwaar, dan gaan Contant en Pin op slot en verschijnt **Tafel
vrijgeven** (`release_table`). Vrijgeven mag alleen als de bestelling niet meer
open staat; een lopende tafel moet je afrekenen, anders verdwijnt er geld uit
beeld.

## Val bij het afrekenen

`record_counter_payment` werkt zijn eigen gelockte kopie van de order bij. De
service haalt de order daarna opnieuw op voordat hij naar `completed` gaat;
zonder die verversing geeft `settle_table` een order terug die nog `not_paid`
zegt terwijl de database allang contant of pin heeft.

## Corrigeren en verhuizen

Een verkeerd aangeslagen regel haal je van de tafel of zet je op een ander
aantal (`edit_table_lines`, dezelfde regel-engine als de balie voor
afhaal-orders, inclusief dagomzet-correctie). Aan een lopende tafel is nog niets
betaald, dus verlagen kan zonder terugbetaling. Een tafel helemaal leegmaken
weigert: dan reken je hem af of geef je hem vrij.

Is er al gesplitst betaald, dan is dat bedrag de ondergrens: lager zou geld
terug moeten en dat pad bestaat hier niet. De correctie weigert dan aan de
voordeur in plaats van een tafel achter te laten die noch af te rekenen noch vrij
te geven is. Afrekenen op een rekening waar niets meer op openstaat sluit de
tafel gewoon af zonder een tweede betaling te boeken: dat is de uitweg als de
webhook de tafel ooit niet vrijgaf.

Een gezelschap dat verkast gaat met `move_table` naar een vrije tafel; de
bestelling blijft dezelfde, alleen de plek verandert. De doeltafel moet vrij
zijn: twee gezelschappen op een tafel is samenvoegen, en dat is een eigen
handeling met eigen gevolgen voor de rekening (`merge_tables`, zie "Verhuizen en
samenvoegen"). Beide tafels worden in vaste volgorde vergrendeld, zodat twee
kassa's die elkaars tafels verhuizen niet op elkaar gaan wachten.

## Pin loopt over de terminal

Heeft de bakkerij een gekoppelde pinterminal, dan heet de knop **Pin op
terminal** en start hij een echte Point of Sale-betaling voor het hele
tafelbedrag, net als bij een afhaal-order. Het scherm wacht tot de betaling
binnen is; de webhook rondt de bestelling af en geeft de tafel vrij
(`finish_table_after_payment`, aangehaakt in de counter-afronding). Dat werkt
ook als de tablet intussen is weggeklikt.

De webhook zet daarbij de betaalmethode om van `not_paid` naar `mollie`. Dat is
geen formaliteit: de dagomzet selecteert op betaalmethode en kent `not_paid`
niet, dus zonder die stap valt een tafel die over de terminal betaalt buiten de
omzet en de boekhouding. `mollie` en niet `pin`, want een POS-betaling settelt
via de Mollie-payout; dezelfde keuze als bij een afhaal-order.

Handmatig "pin" boeken weigert dan (`TableError`). Dat is de les uit juni 2026:
op een tenant met terminal pinde de klant op het apparaat terwijl de kassa er
nog eens bovenop boekte, met dubbele omzet tot gevolg. Zonder terminal blijft de
handmatige boeking gewoon werken.

## Een lopende tafel is geen bakwerk

Zolang een tafel loopt staat `Order.at_open_table` aan. De bakkerslijst en het
productie-overzicht laten die bestellingen weg: ze zijn nog niet af en worden
pas bij het afrekenen echte omzet. Met "toon alle statussen" zijn ze wel te
vinden. Afrekenen, vrijgeven en de webhook-afronding zetten de vlag uit.

## Rekening splitsen

Een gast betaalt zijn deel met `split_pay_table`: elk bedrag tussen een cent en
het openstaand saldo. De tafel blijft staan zolang er iets openstaat; de
betaling die het saldo op nul brengt rondt de bestelling af en geeft de tafel
vrij, net als een gewone afrekening.

Drie dingen zitten er bewust in:

- **Het bedrag op de tafel is wat er nog moet komen.** Na een deelbetaling toont
  de plattegrond het openstaand saldo, niet het ordertotaal, en de sheet zegt
  erbij hoeveel er al binnen is. Anders rekent de bediening het volle bedrag nog
  een keer af: `settle_table` en de pinterminal boeken allebei het openstaande
  saldo, niet `order.total`.
- **Een betaling via de webhook (pin, QR, bitcoin) sluit de tafel alleen als er
  niets meer openstaat.** `finalize_counter_order_after_payment` leest het saldo
  vers met de order op slot (`_wacht_op_restbedrag`); half betaald blijft open.
- **De betaalmethode gaat pas bij het laatste deel op de bestelling.**
  `Order.is_paid` is methode-leidend, dus zou de bestelling anders al als betaald
  lezen terwijl er nog geld moet komen.
- **Gemengd betalen mag.** De dagomzet verdeelt per betaling
  (`_verdeel_over_betalingen`), dus elk deel boekt op zijn eigen methode. Pin, QR
  en bitcoin aan tafel nemen een optioneel `amount`; een lopende code met een
  ander bedrag moet eerst afgebroken worden. De poll zegt `part_paid` als het deel
  binnen is en er nog een rest openstaat.
- **Het scherm.** De tegel Splitsen opent een venster met cijferblok
  (`templates/kassa/_splitsen_venster.html`, `static/js/kassa/splitsen.js`). Na een
  deel staat het paneel weer op de betaalkeuze met wat er nog te betalen is. Wat
  betaald is staat per betaling als groene strook onder de kop
  (`kassa/services/betaalde_delen.py`, `static/css/kassa/splitsen.css`).

### Splitsen aan de toonbank: de balierekening

Een toonbankverkoop kent geen "half betaald". Bij het eerste deel wordt het mandje
daarom een tijdelijke tafel (`Table.is_balie`, naam "Balie 14:32",
`kassa/services/balierekening.py`). Daarna gelden alle betaalwegen en grendels van
een tafel. De rekening staat in "Open tafels" en bij het dagafsluiten, nooit op de
plattegrond. Een vrije balierekening wordt opgeruimd zodra de volgende opent.

Maakt de klant het niet af, dan geeft **Geld teruggeven** alles wat betaald is
contant terug uit de kassalade van dat toestel en vervalt de verkoop. Retourpinnen
doet de kassa niet (keuze eigenaar 3 dec 2026). De kastelling telt de teruggave mee.
Was het deel pin, QR of bitcoin, dan boekt MadeFlow de verschuiving van die
tussenrekening naar de kas (`orders/services/contant_teruggave.py`).

Een deelbetaling legt de kassalade van het toestel vast, en het laatste deel print de
bonnen net als gewoon afrekenen (`kassa/services/tafel_voldaan.py`).

### Splitsen bij afhalen

Op het afhaalscherm staat dezelfde tegel Splitsen. Contant, pin, QR en bitcoin nemen een
deel (`amount` op de vier afhaal-API's); de bestelling blijft klaarstaan met wat nog te
betalen is en pas het laatste deel zet hem op afgehaald. Een webhook voor een deel wist de
marker zonder af te ronden (`finalize_kassa_pickup_after_payment`). Afbreken mag zolang er
nog iets openstaat, ook als er al een deel binnen is.
De afhaallijst stuurt per bestelling `betalingen` mee (`order_list_payload.py`), voor de
groene stroken; scherm: `static/js/kassa/afhaal_splitsen.js`.

Staat de bestelling al in een dagomzet (online vooruitbetaald), dan verschuift elke
bijbetaling aan de balie haar deel van de tussenrekening naar de juiste betaalwijze
(`orders/services/bijbetaling_boeking.py`); dat gold ook al voor een gewone bijbetaling na
extra artikelen.

## Fooi

Een fooi gaat als vrije regel op de rekening, met een eigen preset zodat het
boekhoudkundig klopt: 0 procent btw en een eigen grootboekrekening. Zonder zo'n
preset weigert de service, want dan zou de fooi stil als gewone omzet landen. De
naam alleen telt niet: een preset die "Fooi" heet maar 9 procent draagt weigert
ook, want fooi is geen omzet.

Het bedrag op de betaling verhogen was de snelste weg maar de verkeerde: de
dagomzet rekent uit de regels, dus een fooi die alleen op de betaling zit is
onzichtbaar in de omzet en leest bovendien als terug te geven geld.

## De bon en het overzicht

`table_receipt` geeft de regels en het totaal van een lopende tafel terug, en
mailt de bon als er een adres bij zit; het hergebruikt de kanaal-onafhankelijke
bon-service van de toonbank. `open_tables_overview` geeft alles wat nog
openstaat met bedrag en wachttijd, gesorteerd op wie het langst wacht: voor de
eigenaar en voor het afsluiten van de dag.

Het dagafsluiten toont die lijst als waarschuwing bovenaan: "Er staan nog 2
tafels open", met naam, bedrag en hoe lang ze stil zijn. Het is de laatste plek
waar iemand naar de dag kijkt, dus ook de laatste kans om te zien dat er nog
geld op het terras staat. Het blokkeert niets, want een tafel kan legitiem
doorlopen; het zegt alleen wat er is.

## De kolom "Open tafels" (v4)

Rechts op de Kassa-tab staat een derde kolom met een tegel per open tafel: naam,
bedrag, hoe lang stil, en de eerste vier regels ("2x Cappuccino", daarna "+3
meer"). Langst stil bovenaan, en vanaf 45 minuten stil krijgt de tegel een oranje
linkerrand. De hele tegel is tikbaar en minstens 72 px hoog.

Is er niets open, dan staat er "Geen open tafels" met de uitleg dat bestellen op
de Kassa-tab gebeurt en dan Tafel opslaan. Ging het laden mis, dan staat er "De
tafels konden niet geladen worden" met een knop om het opnieuw te proberen; een
skelet zie je alleen bij de allereerste laadbeurt, niet bij elke verversing.

De kolom en de kaart lezen dezelfde payload (`tables_list`) en delen dezelfde
timer van 30 seconden. Die timer liep vroeger alleen zolang de zaal openstond;
nu loopt hij zolang de kassa openstaat, zodat een tafel aan de bar oranje wordt
zonder dat iemand hoeft te tikken. `tables_list` haalt de regels met een
`prefetch_related` op en levert per tafel een `regels_kort`, dus het blijven twee
queries, ook bij twintig tafels.

## Het tafelpaneel (v4)

Tik een tafel aan en het afrekenpaneel rechts (waar normaal het mandje staat)
**wordt die tafel**: achtergrond in de accentkleur, kop met de naam, personen,
hoe lang stil en wat er eventueel al betaald is. Vanaf een meter afstand zie je
aan de kleur dat je in een tafel zit en aan de kop welke. De kaart verspringt
niet meer; de oude afreken-sheet onder de plattegrond is weg.

In het paneel:

- **Regels** staan op witte rijen met een stepper en een kruisje
  (`edit_table_lines`). Wat op nul komt gaat van de tafel af; een tafel helemaal
  leegmaken weigert, met de melding dat je hem dan afrekent of vrijgeeft.
- **Bijbestellen is aanslaan.** Een product aantikken terwijl een tafel open
  staat gaat naar `add_lines_to_table` met een verse idempotentie-sleutel, niet
  naar het mandje. Twee tikken en de gast heeft zijn extra koffie.
- **Afrekenen {naam}** opent dezelfde betaalkeuze als de toonbank.
- Kleine knoppen **Verhuizen**, **Splitsen**, **Fooi** en **Bon** openen de
  bestaande rekening-standen, nu in het paneel in plaats van in een sheet.
- **Sluiten** zet de tafel weg en het toonbankmandje staat er weer.

Elke server-actie zet het paneel kort op "bezig" (knoppen uit) en ververst daarna
uit het antwoord, nooit uit een lokale aanname. Bij zeven of meer regels scrolt
het paneel intern; totaal en Afrekenen blijven onderin staan.

Standen die het paneel kent: toonbank (het gewone mandje), tafel open, tafel na
een deelbetaling ("al betaald EUR 20,00", het grote getal is wat er nog moet
komen), tafel niet meer afrekenbaar ("Deze bestelling staat niet meer open" plus
"Tafel vrijgeven"), en bezig.

## Tafel opslaan zet op een echte tafel (v4)

De knop **Tafel opslaan** blijft, en gaat doen wat de naam zegt. De modal toont
de echte tafels: vrije tafels licht, bezette in accent met hun bedrag en "erbij
zetten". Kiezen roept `/api/tables/open/` of `/api/tables/add/` aan, leegt het
mandje en toast "Op Terras 3 gezet". De losse kladjes, de lijst met opgeslagen
tafels en de top-tab "Tafels" met zijn telbadge verdwijnen.

Heeft een bakkerij nog geen zaal getekend, dan is dat geen doodlopende weg: het
openen van de keuze roept `api/tables/standaardrij/` aan, en die maakt een rij
**Tafel 1 tot en met 6** op een lege vloer (zes, net zoveel als de oude
kladje-chips). Idempotent en zonder migratie.

Een POST en niet de lijst-GET, met opzet. Die GET pollt elke 30 seconden, en data
aanmaken op een poll zou de eigenaar die zijn zaal leegmaakt om hem opnieuw te
tekenen stil overrulen: de serializer staat een lege lijst juist expliciet toe als
"alle tafels weg". Nu ontstaat de rij alleen als iemand er echt om vraagt.

## Verhuizen en samenvoegen (v4)

Beide gaan op de kaart, in de Zaal-tab. **Verhuizen** zet de kaart in een stand
met een banner: vrije tafels lichten op als doel, de herkomst leest "vertrekt".
Tik een vrije tafel en `move_table` verplaatst het gezelschap; de bestelling
blijft dezelfde.

Tik in die stand een **bezette** tafel en je krijgt een bevestigingsstrook onder
de kaart met beide bedragen en de waarschuwing dat het niet terug te draaien is.
Bevestigen roept `/api/tables/merge/` aan (`merge_tables`): de regels van A gaan
naar B tegen de prijs
die er al op stond (niet herprijzen), A wordt geannuleerd via
`OrderStatusService` met reden "Samengevoegd met B", A komt vrij en B loopt door.
Beide tafels worden in vaste volgorde vergrendeld, zodat twee kassa's niet op
elkaar gaan wachten.

De gast hoort niets van die annulering: samenvoegen is een handeling van de
bediening, dus de annuleermail wordt onderdrukt. Een dagomzet-correctie is er
ook niet, want aan een lopende tafel hangt een `not_paid`-bestelling en die
staat in geen enkele dagomzet.

Samenvoegen **weigert** als een van beide tafels vrij is, als het dezelfde tafel
is, als een van beide bestellingen niet meer afrekenbaar is, als er op een van
beide al een deelbetaling staat, of als er op een van beide nog een betaling
loopt. Uit elkaar halen bestaat niet.

Die twee laatste zijn fail-closed en met opzet. Een reeds betaald deel zou bij de
verkeerde bestelling landen, want de dagomzet verdeelt per bestelling en niet per
betaling. En een betaling die nog loopt wordt door de annulering van de
bronbestelling niet opgeruimd: die zou blijven leven op een order die daarna op
nul staat, zodat de gast hem alsnog kan betalen terwijl de doeltafel het volle
bedrag nog open heeft.

## Betalen aan tafel is gelijk aan de toonbank (v4)

Aan tafel staan dezelfde betaalwijzen als aan de balie: **Pin** groot, **Contant**
en **QR** als paar, en **Bitcoin** waar die aanstaat. Staan cadeaubonnen aan, dan
staat ook de tegel **Cadeaubon** erbij; het bondeel blijft op de rekening staan tot de tafel
sluit en gaat terug op de bon als de klant het niet afmaakt (`docs/features/kassa-cadeaubon.md`). Heeft de bakkerij een
terminal, dan gaat pin over die terminal ("Pin op terminal", zie hieronder).

QR en Bitcoin lopen via `kassa/services/tafel_betalen.py` (`start_qr_for_table`,
`cancel_qr_for_table`, `start_bitcoin_for_table`, `cancel_bitcoin_for_table`) op
de endpoints `api/tables/qr/start/`, `qr/cancel/`, `bitcoin/start/` en
`bitcoin/cancel/`. Ze rekenen over het openstaande saldo, niet over `order.total`, zodat een tafel waarop al gesplitst is klopt. De
order blijft `not_paid` en de tafel bezet tot de webhook binnen is; die rondt af
via `finish_table_after_payment`. Breekt de gast de QR of Bitcoin af, dan blijft
de tafel gewoon bezet, net als bij een afgebroken terminal-pin.

Op het scherm staat het QR- of Lightning-wachtscherm in het paneel zelf: de code
op wit (een code op een donkere ondergrond scant slecht), het openstaande bedrag
groot, en de zin die telt: de tafel blijft staan tot het geld binnen is. Het
scherm pollt de bestaande statusroute op `order_id` en geeft de tafel pas op als
de server betaald zegt.

Die statusroute (`qr_sale_state`) heeft een eigen tak voor tafels: op een tafel
telt elke dode laatste betaling als mislukt, ongeacht de weg. Dat moet, want een
tafel kan zichzelf niet op `failed` zetten: `open_table` maakt de order op
`processing`, en van daaruit bestaat die overgang niet. Bovendien krijgt een
Mollie-betaling zijn `method` pas als hij betaald is, dus een verlopen QR heeft
een lege methode en is aan niets anders te herkennen.

De rekening **bevriest** zodra er een betaling loopt: bijbestellen, corrigeren,
splitsen, een fooi erop zetten en afrekenen weigeren alle vijf. De webhook rondt een tafel namelijk af
zodra het openstaande saldo op nul staat. De bevriezing zorgt dat het bedrag op
het apparaat blijft kloppen met wat er op de rekening staat.

Een tafel betaalt met een ding tegelijk, in alle richtingen: loopt er een pin,
een QR of een Lightning-betaling, dan weigert elke andere weg met de melding dat
die eerste eerst afgebroken moet worden. Dat is een server-grendel, niet alleen
een knop die uitgaat: het scherm kent die staat per tablet, en een refresh of een
tweede tablet zou eromheen lopen. Twee live betaalwegen op hetzelfde openstaande
saldo betekent dat de gast twee keer kan betalen voordat de eerste webhook binnen
is. Om dezelfde reden bevriest de hele rekening zolang er geld onderweg is:
bijbestellen, corrigeren, splitsen, fooi en afrekenen weigeren alle vijf, en
samenvoegen ook (de annulering van de bronbestelling ruimt betalingen niet op).

De wegen worden geclassificeerd, niet aan een veld herkend: een pinbetaling
draagt ook een `mollie_payment_id`, want hij loopt via Mollie Point of Sale.
Afbreken zet de betaling op `cancelled` met twee l'en, de spelling van ons model;
Mollie schrijft `canceled` met een l, en met die spelling valt de betaling buiten
de webhook-idempotentie en loopt een late betaling alsnog door. Bij het
afronden zet `finish_table_after_payment` de betaalmethode: `bitcoin` als er via
Lightning betaald is, anders `mollie` (pin over de terminal en QR settelen allebei
via de Mollie-payout).

**Afbreken laat de rekening staan.** Alle drie de betaalwegen hebben aan tafel een
eigen afbreek-route: `api/tables/qr/cancel/`, `bitcoin/cancel/` en `pin/cancel/`.
Die laatste is er met opzet en gaat bewust niet via `/api/pin/cancel/`, want dat
endpoint zet de hele **order** op `cancelled`. Aan een tafel is die order de
rekening, dus dat zou alles wat het gezelschap gegeten heeft uit de omzet gooien
en een tafel achterlaten die niet meer af te rekenen is, precies op het moment
dat de kassier afbreekt omdat de terminal hapert. Het afhaal-pad werkt om
dezelfde reden om dat endpoint heen.

Bij pin gaat de betaling niet op `cancelled` maar opzij (`pos_set_aside_at`): een
POS-opdracht is bij Mollie niet in te trekken, en een eindstatus zou een bedrag
dat tegen de verwachting in toch binnenkomt stil laten negeren. Opzij gezet telt
hij niet meer als lopende betaling, zodat contant of QR daarna gewoon kan.

Vóór dat opzij zetten leest het afbreken eerst de echte status bij Mollie: is de
kaart al belast, dan weigert het en moet de tafel gewoon afgerekend worden.
Anders kan de kassier afbreken, contant aannemen, en komt de pinbetaling daarna
alsnog binnen op een tafel die net is afgesloten. Die lezing is best-effort: is
Mollie of het netwerk onbereikbaar, dan gaat de poging gewoon opzij, want een
kassier met een hangende terminal moet altijd verder kunnen. Het afhaal-pad slaat
de lezing helemaal over, en dat kan daar ook: die order blijft staan.

Wat telt als "lopende betaling" is trouwens smaller dan alleen `pending`. Een
betaling zonder verwijzing bij de provider is een wees: `create_payment` en
`create_invoice` maken de `Payment` vóór de call, dus een mislukte call laat er
een achter waarop nooit geld kan binnenkomen. Telde die mee, dan zat de tafel
permanent klem.

Eén ding mag daar nooit gebeuren: de afhaal-marker `kassa_settle_on_payment` op
een tafel-order zetten. De webhook geeft dat afhaal-pad voorrang en zou de tafel
dan als "afgehaald" afsluiten: tafel blijft bezet, methode blijft `not_paid`, en
de verkoop valt buiten de dagomzet. De tafel-services zetten die marker daarom
niet en testen dat expliciet.

## Een vergeten tafel blijft staan

Een open tafel die na sluitingstijd blijft hangen wordt niet 's nachts opgeruimd.
Dat is een keuze: aan die tafel hangt geld, en een script hoort niet te beslissen
wat daarmee gebeurt. Het dagafsluiten waarschuwt met naam, bedrag en hoe lang de
tafel stil is; de eigenaar rekent hem af of geeft hem vrij. Bij het oude kladje
gebeurde dat opruimen wel, en dat is precies een van de redenen dat het kladje
het verkeerde model was.

## Op de telefoon (v4)

iPad-landschap is het ontwerp; de telefoon krijgt dezelfde functies in een andere
vorm. De kolom wordt een zijwaarts scrollende **pil-rij** boven het assortiment,
met de actieve tafel in de paneelkleur; de producten per tafel passen daar niet
op en staan in het paneel. Het tafelpaneel is het bestaande uitklap-sheet, nu in
accent, met een knop **Bijbestellen** die het sheet dichtklapt (de tafel blijft
actief en de onderbalk toont "Bar 1 EUR 19,08" in plaats van het mandje). De
Zaal-tab stapelt: kaart boven, pil-rij eronder. Tikdoelen minstens 44 px,
paneelknoppen 48 px.

## Keuzes op een tafelregel (ADR-0025)

Bijbestellen neemt keuzes met aantal mee. Een tik op een tafelregel met keuzelijsten opent het
keuzeblad; opslaan vervangt de regel (`POST /api/tables/line-keuzes/`), behalve als hij al naar de
keuken of bar is. Zie [[keuzelijsten]].

## Wie mag wat

Bedienen is cashier-werk, de zaal tekenen is eigenaarswerk. De server gate't dat
al op `/api/tables/plan/` en `/api/floor/save/`; sinds v4 verbergt het scherm de
knop "Zaal bewerken" ook voor een cashier, zodat niemand op een knop tikt die
alleen een 403 oplevert.

## Grenzen

- **Geen live-sync.** Twee kassa's zien elkaars wijziging pas na verversen (30
  seconden). De server is wel de waarheid: een tafel openen die al bezet is,
  weigert, en een actie op een inmiddels veranderde tafel geeft een nette melding
  en ververst.
- **Geen papieren bon**: de bon is op het scherm en per mail, printen niet.
- **Samenvoegen is niet terug te draaien.**

## Handmatig nagelopen (20 augustus 2026)

Lokaal op de demo-tenant, hele keten in de browser: drie tafels tekenen, er een
verslepen, plan opslaan, mandje van EUR 21,81 op Tafel 1 zetten, bijbestellen
naar EUR 26,72, contant afrekenen. Resultaat in de database: order `completed`,
`payment_method` contant, saldo 0, tafel weer vrij, en vier regels in het
activiteitenlog (`tafelplan_opgeslagen`, `tafel_geopend`, `tafel_bijbesteld`,
`tafel_afgerekend`).

## Handmatig nagelopen

### Lokaal, 6 september 2026 (dev-server, Playwright)

Per stap gemeten op 1180x820 (iPad-landschap) en 390x844 (telefoon):

- Kolom "Open tafels" met 0, 4 en 7 tafels; grid 392 / 360 / 300 px, kolomkop en
  Mandje-kop allebei 56 px, lijst scrolt intern met de voet in beeld.
- Tafel openen met een gevuld mandje: mandje blijft 1 regel, aanslaan gaat naar
  de tafel (EUR 119,93 naar EUR 139,01), stepper +1 (naar EUR 158,09), sluiten
  geeft het mandje terug.
- Zaal-tab: de vloer meet 719 bij 600 px, met en zonder open tafel identiek.
- Verhuizen naar een vrije tafel; samenvoegen met bevestiging (EUR 119,93 plus
  EUR 19,08 wordt EUR 139,01 op Bar 1); samenvoegen na een deelbetaling van
  EUR 5,00 geweigerd, beide bedragen ongewijzigd.
- "Tafel opslaan": EUR 6,00 op een vrije tafel (die gaat open), EUR 12,00 op een
  bezette tafel (Bar 1 van EUR 19,08 naar EUR 31,08).
- Betaalkeuze en QR-wachtscherm in het paneel; Sluiten disabled zolang de
  betaling loopt.
- Telefoon: pil-rij boven het assortiment, accent-sheet met Bijbestellen, geen
  horizontale paginascroll.

Geen JS-fouten in de console bij welke stap dan ook.

### Feature-server, nog te doen

De vaste scene met twee apparaten (tafel openen op de een, bijbestellen op de
ander, splitsen, verhuizen, samenvoegen, afrekenen contant, over de terminal en
met QR, dagafsluiten) plus de iPad-check door de productowner. Vereist een deploy naar de
feature-server; COMMIT_10 stap 2 van het commitplan.

## Ruimte per tafel (29 nov 2026)

Een tafel kan in een ruimte staan (`Table.ruimte`, vrije tekst tot 40 tekens, leeg is geen ruimte;
migratie `kassa/0026_tafel_ruimte`). De eigenaar vult hem in de zaal-editor in, in het kaartje van
de gekozen tafel ("Ruimte", bijv. Salon of Terras); een nieuwe tafel krijgt de laatst ingevulde
ruimte mee. Opslaan loopt via het bestaande `/api/tables/plan/` (serializer-veld `ruimte`), de
plattegrond-payload (`table_state`) geeft hem terug. De zaal toont per ruimte een knop
(PLAN_KASSA_ZOALS_DE_DEMO COMMIT_16); zonder ruimtes blijft het één vlak. Het opslaan van één
tafel staat sinds deze stap in `kassa/services/tafel_opslaan.py` (uit `tafelplan.py`).

## Zaal en open tafel zoals de demo (29 nov 2026)

- **Zaal** (`static/js/kassa/zaal_ruimtes.js`, `zaal_demo.css`): ruimtes als knoppen ("Salon 1-8 · 2 bezet");
  een tafel zonder ruimte staat in elke ruimte. Tafels met schaduw en een stoeltje boven en onder (decoratie),
  bezet in de accentkleur, lang stil met de waarschuwingsrand; een vrije tafel toont "vrij". De tijdsring is weg.
  Alle ruimtes delen nog één vloer: de eigenaar tekent ze op aparte plekken.
- **Zaal bewerken**: dezelfde vorm (kop in serif, segment Bouwen/Inrichten, palet als kaart, kaartje met velden
  in een bak); werking en maten ongewijzigd.
- **Open tafel**: de rekening is dezelfde bonstrook als het mandje. Regels die al naar keuken of bar zijn
  (`table_receipt` geeft `verzonden`) staan grijs met de stempel "In keuken" (zonder tijd: het tijdstip wordt niet
  per regel bewaard), daarna "NIEUW". De kop toont "Tafel n" en "ruimte · N min stil".
- **Tafelbalk en paneel**: werking gelijk; nummers op een rustige tegel, lang stil in de waarschuwingskleur,
  kaarten met een accentstreep links.
