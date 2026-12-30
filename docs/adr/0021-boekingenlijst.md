# ADR-0021: De dagomzet staat eerst als regel in MadeFlow; versturen is een losse stap

- **Status**: Geaccepteerd (derde versie, 22 november 2026: versmald; aangescherpt na vijf lezingen: 7, 7, 7,5, 7,5 en 7,5 uit 10)
- **Datum**: 2026-11-22
- **Context**: Plan `docs/plans/PLAN_BOEKINGENLIJST.md`. Twee onafhankelijke lezingen gaven eerdere
  versies een 5 en een 6 uit 10: de richting klopte, het besluit was te breed. Deze versie beslist
  alleen het kleinste deel dat op 1 februari 2027 moet werken.

## Context

Wat naar een boekhoudpakket moet, staat nu nergens als geheel. De staat zit op het document zelf
(`DailyRevenue.accounting_sync_status`) en zegt in één veld zowel "moet verstuurd worden" als "is
verstuurd". Een dagomzet die vijf keer mislukt (`failed_permanent`) telt daarna als geboekt. Geen
controle legt "wat verstuurd had moeten worden" naast de bestellingen.

De eerste ijssalon gaat op 1 februari 2027 open met Exact Online. Er kan niet met de klant getest
worden. De koppeling moet dus bewijsbaar kloppen zonder proefperiode bij de klant.

Feiten uit de code waar dit besluit op leunt. Ze gelden op `feature-exact-koppeling`; op main
staat alleen een oude Exact-stekker en ontbreken de afspraak per pakket, `accounting_scope.py`,
`accounting_catch_up.py` en de status `out_of_scope`.

- Een dagomzet is één rij `DailyRevenue` per bakkerij, dag en locatie. Een correctie is een eigen
  rij (`is_correction`), met dezelfde omzetdag (`date`) en als boekdatum de dag van ontstaan
  (`booking_date`, ADR-0014). Elke rij heeft dus een eigen id.
- Zolang een dagomzet `pending` of `failed` is, wordt hij bij een wijziging herberekend of, zonder
  overgebleven bestellingen, verwijderd. Is hij `synced` of `failed_permanent`, dan komt er een
  correctie. Die keuze staat op drie plekken (`daily_revenue.py`, twee in
  `daily_revenue_correction.py`), die bij een andere status niet hetzelfde doen: annuleren
  herberekent, de andere twee slaan over.
- Alle verzendingen van een dagomzet lopen door één functie, `sync_daily_revenue`, met drie
  aanroepplekken: de nachtrun, de knop op Rapportage, en `accounting_catch_up` (aangeroepen door
  het herkanscommando van 22:00 en na het opslaan van de inrichting). Alle drie kiezen wat ze
  versturen op het oude statusveld (`pending`, en de eerste twee ook `failed`).
- Dagomzet wordt op zeven plekken gegenereerd, alle via `generate_daily_revenue` in
  `daily_revenue.py`.
- `out_of_scope` betekent daar twee dingen: boekdatum vóór de startdatum van de koppeling
  (`books_from`), en een rij waarin elk bedrag nul is.
- Drie schakelaars bepalen of er verstuurd wordt: `tenant.accounting_enabled` (MadeFlow),
  `config.is_active` (de bakkerij) en `sync_frequency`. Staat een van de eerste twee uit, dan
  stopt `sync_daily_revenue` meteen, ook voor de knop. Bij `sync_frequency` "uit" verstuurt de
  nachtrun niet, de knop wel, en nu ook het herkanscommando van 22:00 (dat toetst de frequentie
  niet).
- Een fooi is een vrije regel op 0% met de grootboekrubriek van de fooi-preset.
- De Exact-stekker boekt een memoriaal in een dagboek dat alleen van MadeFlow is, met als
  boekstuknummer het id van de dagomzet-rij. De code stuurt nu nog bedragen exclusief btw met een
  eigen btw-bedrag; de vorm met inclusief-codes is besloten en beproefd, nog niet gebouwd.
- Exact blokkeert een sleutel tijdelijk na herhaalde fouten op hetzelfde adres; de clientlaag
  herkanst daarom nooit op een weigering.

## Beslissing

### Wat dit besluit regelt, en wat niet

Wel: de dagomzet en de dagomzet-correctie. De regel wordt vastgelegd voor elke bakkerij met een
boekhoudkoppeling. Verstuurd vanaf de lijst wordt alleen naar een pakket dat daarvoor is
aangemeld; dat is eerst alleen Exact.

Niet, en dus ongewijzigd op het bestaande pad: facturen, creditfacturen en ontvangsten (voor
Exact gebouwd op `feature-exact-koppeling`); alles wat naar Moneybird en SnelStart gaat; wisselen
van pakket (de bestaande startdatum blijft, regel 3 legt alleen vast hoe zij zich tot de
ingangsdatum verhoudt); nachtelijk teruglezen uit het pakket; een
boeking die te laat komt voor een afgesloten periode. Zie "Later".

### Regel 1: de boekingsregel

Een boekingsregel bewaart wat de boeking bepaalt:

- soort (dagomzet of correctie), omzetdag, boekdatum, het id van de locatie (leeg bij geen
  locatie);
- per grootboekrubriek en btw-tarief: grondslag, btw en bedrag inclusief btw, zoals MadeFlow ze
  rekende (uit `ledger_vat_breakdown`; het tarief genormaliseerd op vier decimalen);
- per betaalwijze: het bedrag;
- het totaal inclusief btw.

Er staat niets in dat verandert zonder dat de boeking verandert: geen namen, geen aantal
bestellingen, geen omschrijving, geen status. De lijst van velden staat op één plek in code, heeft
een versienummer dat op de regel wordt bewaard, en is de enige bron voor de vingerafdruk. Een
bron houdt de versie van zijn eerste regel; een nieuwe versie geldt alleen voor nieuwe bronnen.
Een lege of onleesbare verdeling is een fout bij het vastleggen, geen regel met nullen.

De grootboekrubriek staat erin omdat niet alles omzet is: een fooi is een eigen rubriek op 0% en
hoort in het pakket op een eigen rekening (besluit eigenaar, 22 november 2026). De Exact-stekker
boekt per tarief op één omzetrekening met de inclusief-code van dat tarief. Er is één
uitzondering, en tot 1 februari 2027 alleen deze: het 0%-bedrag van de fooi-rubriek gaat naar de
fooi-rekening uit de inrichting.

- De inrichting bewaart zelf het paar "fooi-rubriek X gaat naar rekening Y". De stekker beslist
  alleen op dat paar, niet op de preset van dat moment: de rubriek op een bestelregel is bevroren
  en de preset kan later veranderen.
- Heeft de bakkerij een actieve fooi-preset (de preset die de kassa voor de fooi kiest), dan is
  het paar verplicht, ook als de 0%-rij van de inrichting is ingevuld, en moet de rubriek van die
  preset gelijk zijn aan X. Anders is de inrichting onvolledig en start er geen poging (regel 4,
  stap 1).
- Deelt de fooi-rubriek haar code met een productcategorie, dan is de inrichting onvolledig en
  start er geen poging: fooi en omzet zijn dan niet te scheiden.
- Een bedrag van de fooi-rubriek op een ander tarief dan 0% volgt de gewone rij van dat tarief.
- Of de fooi-regel een btw-code krijgt en welke, bepaalt de boekhouder van de klant; de
  inrichting vraagt het bij de fooi-rekening en "geen code" is een geldig antwoord.

De betaalwijze in de regel is de boekgroep die de dagomzet al maakt (`_boekmethode`): contant,
pin met de hand, bitcoin, en "mollie" voor alles wat via Mollie binnenkomt, ook de
Mollie-pinterminal. Een waarde buiten die lijst is een fout bij het vastleggen. Uitzondering
(besluit eigenaar 24 november 2026): "afrekenen bij afhalen" (`cod`) is een besteloptie en geen
betaalmiddel, maar staat in oudere dagrijen zonder betaalde betaling nog als betaalwijze; de regel
legt hem vast als "mollie", zoals de boeking in het pakket hem al boekt. Pin via CCV krijgt
een eigen boekgroep met een eigen tussenrekening; dat is al besloten in
`PLAN_CCV_PINTERMINAL.md` (COMMIT_5: de betaling houdt `method` "pointofsale" en is te herkennen
aan `pos_provider` "ccv"). Tot die commit er is, valt CCV-pin onder "mollie". Daarom gaat Exact
voor een bakkerij met een CCV-terminal pas aan nadat die commit erin zit, en vraagt de
Exact-inrichting dan een rekening voor de boekgroep CCV; zonder die rekening start er geen
poging.

De omzetdag en de boekdatum komen van het model (`date` en `effective_booking_date`), niet uit de
uitvoer voor het pakket: die bevat alleen de boekdatum.

Een regel is onveranderlijk: de queryset weigert wijzigen en verwijderen en de database weigert
een UPDATE of DELETE (`PinAttemptEvent` uit ADR-0020 weigert alleen een UPDATE; hier komt de DELETE erbij).

### Regel 2: sleutel, vervangen, intrekken, vastliggen

De sleutel is bakkerij, bron en volgnummer. De bron is het id van de dagomzet-rij, als gewoon
getal en niet als verwijzing die de database afdwingt: de rij kan verdwijnen, de regel blijft. De
geldende regel van een bron is die met het hoogste volgnummer.

- Zelfde vingerafdruk als de geldende regel: er gebeurt niets.
- Andere vingerafdruk en er is nog geen verzendpoging voor deze bron: een nieuwe regel met het
  volgende volgnummer.
- De dagomzet-rij bestaat niet meer en er is nog geen verzendpoging: een intrekregel (volgend
  volgnummer, gemarkeerd als ingetrokken, bedragen nul). Komt er later weer omzet op die dag, dan
  maakt de bestaande code een nieuwe dagomzet-rij; dat is een nieuwe bron.
- **Vanaf de eerste verzendpoging ligt de bron vast.** De regel wordt niet meer vervangen of
  ingetrokken, ook niet als de poging mislukte. Elke latere wijziging is een correctie, met een
  eigen dagomzet-rij en dus een eigen bron. Een andere vingerafdruk bij een bron die vastligt is
  een fout in MadeFlow: er komt geen nieuwe regel, het versturen gaat door met de regel die
  vastligt, en het gaat in de melding. De lijst leidt nooit zelf een correctie af.

Om dat waar te maken verandert de bestaande keuze "herberekenen of corrigeren". De drie plekken
vragen het voortaan aan één functie met drie uitkomsten:

| Uitkomst | Wanneer | Gevolg |
|---|---|---|
| vast | er bestaat een verzendpoging (eerst getoetst), of de status is `synced` of `failed_permanent` (zoals nu) | correctie |
| vrij | `pending`, `failed` of `out_of_scope` | herberekenen of samenvoegen; stond de rij op `out_of_scope`, dan gaat hij naar `pending` |
| onbekend | elke andere waarde (`skipped`, leeg) | wat die plek nu doet, ongewijzigd |

Voor een bakkerij zonder pogingen (Moneybird, SnelStart) verandert alleen dat een rij op
`out_of_scope` weer meedoet; die status bestaat op main nog niet. Een dag die eerst leeg was en
later een nakomer krijgt, wordt zo alsnog geboekt.

De functie opent zelf een transactie, neemt het slot op de dagomzet-rij (`select_for_update`),
leest de rij onder dat slot opnieuw, en de handeling die op de uitkomst volgt valt binnen dezelfde
transactie. Het starten van een poging neemt hetzelfde slot.

Slotvolgorde: een correctiepad dat de bestelling op slot zet (factuur maken, regels toevoegen,
korting, terugbetalen) doet dat eerst en neemt daarna de dagomzet; annuleren neemt geen slot op
de bestelling en begint bij de dagomzet; het genereren neemt eerst de dagomzet en schrijft
daarna alleen bestellingen die nog aan geen dagomzet hangen. Dat gaat bijna altijd langs elkaar
heen. Eén geval kan elkaar vasthouden: een factuur over meerdere bestellingen waarvan er een nog
aan geen dagomzet hangt, tegelijk met het genereren van die dag. De database breekt dan een van
beide af; dat is niet stil (de gebruiker krijgt een fout, of de keten zet geen stempel en wordt
om 23:20 gemeld) en raakt de boekhouding niet. Het versturen neemt alleen de dagomzet.
Onder het slot op de dagomzet leest de functie ook opnieuw of de bestelling er nog aan hangt, en
stopt als dat niet zo is; anders maken twee gelijktijdige annuleringen elk een min-correctie.
Neemt één transactie meer dagomzet-rijen op slot (factuur over meerdere dagen), dan in oplopende
volgorde van id.

`generate_daily_revenue` (de functie, waar alle aanroepers doorheen gaan) neemt een slot
per bakkerij, zodat twee runs niet tegelijk twee rijen voor dezelfde dag zonder locatie maken.

Het annuleerpad slikt nu elke fout in de correctie in. Breekt die transactie af, dan blijft een
geannuleerde bestelling aan de dagomzet hangen. Dat verandert hier niet; de natelling meldt het
(regel 6) en beheer herstelt het met de hand.

Het gevolg: een regel die mogelijk al in het pakket staat, kan niet meer veranderen. Het geval
"time-out na verzenden, daarna gewijzigd, daarna dubbel geboekt" bestaat hierdoor niet.

### Regel 3: wie de regel schrijft

Eén functie, `record_entry(dagomzet)`. Zij neemt altijd zelf het slot op de dagomzet-rij en leest
de rij en haar pogingen daaronder opnieuw, ook in het vangnet; zo kan een verouderde lezing nooit
het hoogste volgnummer worden. De database dwingt uniek af op bakkerij, bron en volgnummer. De
regel die vastligt is de regel waar de eerste poging aan hangt. Zij draait op twee vaste
momenten:

1. in `sync_daily_revenue`, vlak vóór het versturen, voor elk pakket. In de Moneybird-tak die
   een ontbrekende verdeling eerst aanvult (`fill_missing_ledger_vat_breakdown`) komt het daarna;
2. in de nachtketen, direct na `generate_daily_revenue` en de nakomers (het vangnet).

Per bakkerij staat de **ingangsdatum** van de lijst vast, als veld op de boekhoudinstelling. Een
dagomzet of correctie krijgt een regel als haar boekdatum op of na die datum ligt. Een rij waarin
elk bedrag nul is krijgt gewoon een regel, met nullen. Een ruil tussen tarieven is per saldo nul
maar niet leeg, en wordt geboekt. Vastleggen, vangnet en natelling lopen zodra er
een boekhoudinstelling met een ingangsdatum is, los van de drie schakelaars.

Voor een pakket dat vanaf de lijst verstuurt is de ingangsdatum altijd gelijk aan de startdatum
van de koppeling: het instellen van de startdatum zet beide, en wijzigen wordt geweigerd zodra er
een regel bestaat. Zo is er geen rij die wel binnen de koppeling valt maar geen regel krijgt, en
geen regel die nooit verstuurd mag worden. Voor een bestaande koppeling die alleen meeschrijft
zet beheer de ingangsdatum bij de livegang van de lijst.

Het vangnet loopt over alle rijen met een boekdatum vanaf de ingangsdatum, zonder bovengrens (een
correctie van vandaag heeft de boekdatum van vandaag), en ook omgekeerd: een geldende regel zonder verzendpoging waarvan de dagomzet-rij niet meer bestaat,
wordt ingetrokken. Een bron met een verzendpoging waarvan de rij niet meer bestaat is een fout en
gaat in de melding.

Er komt geen aanroep op de plekken waar een dagomzet ontstaat of verandert. Een vergeten aanroep
is de fout die dit besluit moet voorkomen.

Vastleggen gebeurt in een eigen savepoint. Bij een pakket dat niet vanaf de lijst verstuurt,
wordt een fout bij het vastleggen gelogd en gaat het versturen door. Bij een pakket dat vanaf de
lijst verstuurt, geldt: faalt het vastleggen, dan start er geen poging, ook als er al een eerdere
regel is.

### Regel 4: versturen vanaf de lijst

Een tweede tabel houdt de verzendpogingen bij. Zij is alleen-toevoegen: elke stap is een nieuwe
rij met regel, pakket, staat, kenmerk van het pakket, reden, wie of wat (nachtrun, knop, beheer)
en het moment. De staat van een regel is haar laatste rij.

| Staat | Betekenis |
|---|---|
| gestart | de poging is begonnen; de afloop is nog niet vastgelegd |
| aangekomen | staat in het pakket, met kenmerk |
| geweigerd | het pakket antwoordde en nam de boeking niet aan |
| mislukt | de boeking is aantoonbaar niet verstuurd: het opzoeken faalde, de token, het onderhoudsvenster of de limiet hield hem tegen |
| onbekend | het boeken is begonnen en er kwam geen inhoudelijk antwoord: time-out, verbroken verbinding, een fout van de server zonder tekst |

Elke afloop verwijst naar haar eigen rij "gestart". "Aangekomen" is een eindstand: een latere rij
van een oudere, trage poging verandert de staat niet meer. De rij "gestart" bewaart de
administratie en het dagboek waar de poging heen gaat.

Een weigering heeft een gecodeerde reden; "andere inhoud" (stap 3 hieronder) is er een. Er wordt
nooit op de vrije tekst van een reden beslist.

De clientlaag gooit nu alles wat geen antwoord geeft op één hoop; zij moet "niet verstuurd" en
"verstuurd zonder antwoord" apart doorgeven. Bij twijfel is het "onbekend".

Een poging start nooit als de bron al een poging heeft naar een andere administratie of een
ander dagboek dan nu is ingesteld. Dat geldt altijd en wordt in stap 1 getoetst: opzoeken op een
nieuwe plek zou een boeking op de oude niet vinden. Zo'n regel staat in de melding tot beheer
hem verklaart: "staat in de nieuwe administratie, kenmerk X", of "staat daar niet, opnieuw
versturen".

Daarnaast wordt het wisselen zelf geweigerd zodra er voor de bakkerij een poging bestaat: op de
drie plekken waar het kan (een administratie kiezen, het binden bij koppelen, en het dagboek op
de inrichtkaart). Wat al is aangekomen zou anders in de nieuwe administratie ontbreken zonder dat
iets het meldt. Ontkoppelen mag altijd; opnieuw koppelen aan dezelfde administratie ook. Moet het
toch naar een andere (verkeerde gekozen bij het koppelen), dan doet beheer het met een commando.

De ingangsdatum wordt door ontkoppelen, opnieuw koppelen of een andere administratie nooit
gewist; de bestaande code wist daarbij wel de startdatum. Bij opnieuw koppelen wordt de
startdatum weer gelijk aan de ingangsdatum gezet.

Een pakket dat vanaf de lijst verstuurt, doet dat binnen `sync_daily_revenue`. De oude verzendtak
staat voor een aangemeld pakket uit; er lopen dus geen twee verzendpaden naast elkaar. De code van
de oude tak blijft tot na de livegang staan: tot de eerste echte boeking is de aanmelding
intrekken de terugval. Wat verstuurd wordt,
komt altijd uit de regel en nooit uit de dagomzet-rij van dat moment. Eén poging gaat zo:

1. In één transactie: slot op de dagomzet-rij en `record_entry`. Dan wordt de boeking uit de
   regel en de inrichting opgebouwd en gecontroleerd (rekening per betaalwijze, btw-code per
   tarief, rekening voor de fooi, de boeking sluit). Lukt dat niet, of is de inrichting
   onvolledig, dan start er geen poging: de bron blijft vrij en de regel staat in de melding als
   "nog niet verstuurd" met de reden. Een regel met alleen nullen wordt niet verstuurd en niet
   gemeld. Bestaat er een "gestart" zonder eigen afloop van minder dan vijftien minuten oud, dan
   loopt er al een poging en stopt deze. Anders: rij "gestart".
2. Buiten de transactie: de stekker zoekt de boeking op. Bij Exact is dat het boekstuknummer (de
   bron) in het dagboek van MadeFlow. Dat nummer bevat geen volgnummer; dat hoeft niet, want na
   de eerste poging verandert de regel niet meer. De opzoeking moet "niets gevonden" kunnen
   onderscheiden van "geen leesrecht"; bij twijfel is de afloop "mislukt".
3. Gevonden: vergelijk de boekdatum, per btw-code het bedrag inclusief btw en per betaalrekening
   het bedrag met de regel. Gelijk: "aangekomen" met het gevonden kenmerk. Ongelijk: "geweigerd"
   met de reden "andere inhoud"; die wordt niet vanzelf herkanst en staat in de melding.
4. Niet gevonden: boeken. Antwoord met kenmerk: "aangekomen". Weigering: nog één keer opzoeken
   (stap 3), anders "geweigerd" met de tekst van het pakket. Geen antwoord: "onbekend". Niet
   kunnen versturen: "mislukt". Het onderscheid staat in de tabel hierboven.
5. De afloop wordt een nieuwe rij, in één transactie met het bijwerken van de oude velden. Een
   "gestart" zonder afloop en ouder dan vijftien minuten geldt als "onbekend".

Omdat elke poging met opzoeken begint, is "onbekend" geen apart pad: de volgende poging vindt de
boeking of boekt hem alsnog. Als tweede slot weigert Exact zelf een tweede boeking met hetzelfde
nummer in hetzelfde dagboek.

- **Wat er herkanst wordt, kiest de lijst.** Voor een pakket dat vanaf de lijst verstuurt kiezen
  de nachtrun, de knop en `accounting_catch_up` niet meer op het oude statusveld maar vragen ze
  de lijst: de geldende, niet ingetrokken regels die niet zijn aangekomen. De aanroeper zegt
  erbij of weigeringen meedoen.
- **De nachtketen van 22:30** herkanst, zonder maximum: regels zonder poging, en regels waarvan
  de laatste afloop "mislukt" of "onbekend" is. Geen weigeringen. Het herkanscommando van 22:00
  verstuurt voor zo'n pakket geen dagomzet meer; anders zijn er twee nachtelijke verzenders.
- **De knop en het opslaan van de inrichting** draaien het vangnet voor die bakkerij vóór ze
  versturen (de knop genereert eerst, zoals nu), zodat een net gemaakte rij een regel heeft, en
  herkansen ook weigeringen. Een weigering staat
  elke nacht in de melding tot iemand de oorzaak heeft weggenomen.
- **Rem.** Staan er in de pogingentabel voor deze administratie drie weigeringen door het pakket
  in het laatste uur (ook een weigering van het opzoeken; "andere inhoud" telt niet mee), dan start er geen poging, vanzelf of met de hand; na dat uur kan het weer. Zo blijft de
  sleutel onder de foutenlimiet van Exact (tien per uur), hoe vaak er ook op de knop wordt
  gedrukt. Weigert het pakket de toegang zelf (niet ingelogd, geen recht), dan stopt de run voor
  die administratie meteen.
- **Nooit opgeven.** Een regel telt nooit als geboekt zolang hij niet is aangekomen. Dit pad
  roept `mark_sync_failed` niet aan en zet dus nooit `failed_permanent`, ook niet bij een
  onverwachte fout.
- **Volgorde.** Geen. Een correctie is in het pakket een eigen boeking en wacht niet op haar
  dagomzet.
- **Met de hand verklaren.** Beheer kan een regel verklaren: "met de hand geboekt, kenmerk X"
  wordt een rij "aangekomen" met de naam van wie het deed. Dat is de uitweg voor een regel die
  nooit aankomt, bijvoorbeeld omdat de periode in het pakket is afgesloten.

De schakelaars doen voor een pakket dat vanaf de lijst verstuurt dit; de facturen van dat pakket
blijven de schakelaars volgen zoals nu.

| Schakelaar | Vastleggen en natelling | Nachtketen verstuurt | Knop verstuurt | In de melding |
|---|---|---|---|---|
| alles aan; `sync_frequency` per factuur, dagelijks, wekelijks of maandelijks | ja | ja, elke nacht | ja | wat niet is aangekomen |
| `sync_frequency` uit ("alleen handmatig") | ja | nee | ja | één regel: versturen staat op handmatig, N regels wachten |
| `is_active` of `accounting_enabled` uit (de noodstop) | ja, via het vangnet | nee | nee | één regel: de koppeling staat uit, N regels wachten |

De noodstop is dus de bestaande schakelaar van de koppeling. Het oude verzendpad neemt het niet
over.

De oude velden op de dagomzet blijven bestaan; andere schermen en controles lezen ze. Het
versturen vanaf de lijst zet ze zo:

| Staat van de regel | `accounting_sync_status` | `accounting_external_id` |
|---|---|---|
| geen regel: boekdatum vóór de ingangsdatum (zoals nu, niet gemeld) | `out_of_scope` | leeg |
| elk bedrag in de regel is nul (niet verstuurd, niet gemeld, telt niet als wachtend) | `out_of_scope` | leeg |
| geen poging, of gestart | `pending` | leeg |
| mislukt, geweigerd, onbekend | `failed` | leeg |
| aangekomen (ook met de hand verklaard) | `synced` | het kenmerk |

De bakkerij ziet bij `failed` de bestaande melding in de bel; dat blijft zo.

### Regel 5: btw

Exact rekent de btw (besluit 22 november 2026, proef geslaagd): de stekker stuurt per tarief het
bedrag inclusief btw met een inclusief-code, zonder eigen btw-bedrag. De regel bewaart wat
MadeFlow per bon rekende. Het verschil tussen beide (per bon afronden tegenover over het
dagtotaal) wordt in de proefmaand geteld en met de boekhouder afgestemd. Wat het pakket rekende
wordt nu niet per poging bewaard; dat komt met het teruglezen.

Een boeking telt in Exact pas mee in de btw nadat hij daar is verwerkt. Dat doet de boekhouder
van de klant; het staat in de inrichtlijst en in de aftekening. Het teruglezen (staat de boeking
er, is hij verwerkt, wat rekende Exact) is het eerste werk na 1 februari en moet er zijn vóór de
eerste btw-aangifte van de klant. Tot dan dekt het dagelijks met de hand meekijken dit af.

### Regel 6: de nachtketen, de natelling en de melding

Eén keten, in deze volgorde, per bakkerij: dagomzet genereren, nakomers, vangnet (regel 3),
versturen, natelling, melding. De keten legt per bakkerij vast wanneer hij voor het laatst is
afgemaakt. De bestaande controle van 23:20 (`check_boeking_thuis`, een eigen cron-regel, vijftig
minuten na de keten) meldt het aan beheer als die stempel op dat moment ouder is dan drie uur.
Een regel in uren en niet "dezelfde dag": de crontab vraagt lokale tijd, maar of de cron op
productie dat volgt is niet vastgesteld, en op UTC valt de controle in de winter na middernacht.
Drie uur werkt in beide gevallen. De stempel wordt pas gezet nadat de melding is verstuurd of
leeg bleek, zodat ook een mislukte mail om 23:20 boven komt.

**Natelling.** Per omzetdag en per btw-tarief, voor omzetdagen vanaf de ingangsdatum tot en met
gisteren:

- lijst: de som van het bedrag inclusief btw van de geldende, niet ingetrokken regels met die
  omzetdag, dagomzet en correcties samen;
- bestellingen: de som over alle bestellingen die nu aan een dagomzet-rij met die omzetdag
  hangen, voor zover de boekdatum van die rij op of na de ingangsdatum ligt. Dus niet "voor zover
  die rij een regel heeft": een rij zonder regel moet juist als verschil naar boven komen. Per
  bestelling en per tarief: bij prijzen inclusief btw de som van regelprijs plus regel-btw; bij
  prijzen exclusief btw de som van de regelprijzen plus die som maal het tarief, half-omhoog
  afgerond op centen.

De telling uit de bestellingen is apart geschreven en gebruikt de optelcode van de dagomzet
niet. Wel dezelfde bepaling van het tarief van een bestelregel (`order_vat`) en van de vraag of
de bakkerij prijzen inclusief of exclusief btw voert: dat is invoer, geen rekenwerk. Er wordt op
het bedrag inclusief btw geteld en niet op de btw apart. Bij prijzen exclusief btw kan een
correctie op toegevoegde regels één cent schelen (afronden van een deel tegenover het geheel);
dat is een verklaard verschil en geen alarm.

Daarnaast telt de natelling wat aan een dagomzet-rij hangt maar er niet hoort: een bestelling
die geannuleerd of terugbetaald is, of een factuur heeft. Zo'n bestelling zou aan beide kanten
meetellen en geen verschil geven, terwijl de omzet te hoog staat. Dat elke bestelling ergens
hangt, bewaakt de bestaande thuis-controle.

De natelling draait als melding alleen als slot van de keten. Overdag met de hand gedraaid kan
zij nakomers van de laatste zeven dagen als verschil tonen; dat is dan geen alarm.

**Eén melding per nacht aan MadeFlow-beheer**, als mail aan het beheeradres van het platform,
alleen als er iets in staat: regels die niet zijn aangekomen of nog niet verstuurd (met staat en
reden), een dagomzet-rij vanaf de ingangsdatum die na het vangnet nog geen regel heeft, een
gewijzigde bron die vastligt, een verdwenen bron met een poging, een poging naar een
administratie of dagboek dat niet meer is ingesteld, elk verschil uit de natelling en elke bestelling die ergens
hangt waar hij niet hoort. Niet-aangekomen regels worden
alleen gemeld voor een pakket dat vanaf de lijst verstuurt.

### Regel 7: in gebruik nemen, en wat bewijs is

1. De lijst schrijft mee voor elke bakkerij met een koppeling; vangnet en natelling draaien. Dit
   mag naar productie zodra het af is: het verstuurt niets.
2. Exact verstuurt dagomzet en correcties vanaf de lijst.

Eerst te bewijzen, vóór de onderdelen die erop leunen worden gebouwd:

- De natelling geeft op een kopie van productie zonder persoonsgegevens (dagomzet-rijen naast
  bestelregels) geen verschil, of elk verschil is verklaard. Alleen over rijen met de huidige
  rekenwijze (`incl_grondslag_betaald`); oudere rijen sluiten per ontwerp niet op de regels. Pas
  dan wordt zij een nachtelijke melding.
- Tegen de Exact-testadministratie: een tweede boeking met hetzelfde nummer in hetzelfde dagboek
  wordt geweigerd; een opgezochte boeking geeft de boekdatum en per regel de btw-code en de
  bedragen terug waarmee stap 3 kan vergelijken; een negatieve boeking met een inclusief-code
  (correctie), een ruil tussen tarieven zonder betaalregel en een 0%-regel zonder btw-code worden
  aangenomen en sluiten.

Exact gaat pas live voor een echte administratie na:

- **Nagespeelde maand.** Een maand bestellingen die een ijssalon nadoet (pin en contant aan de
  balie en via de CCV-terminal, een tafel deels contant en deels via de terminal, tafels met fooi, een annulering vóór en na het boeken, een terugbetaling, een nakomer,
  een ruil tussen tarieven, een dag zonder omzet, een dag die eerst nul was en later omzet
  krijgt) gaat vanaf de lijst naar de testadministratie, per run in een vers dagboek.
- **Saldi.** Het script van de nagespeelde maand rekent vooraf uit wat er op elke betaalrekening,
  elke omzetrekening en de fooi-rekening moet komen, los van de regels. Daarna staat elke
  rekening op dat saldo én op het saldo dat uit de regels volgt (een regel die zelf de verkeerde
  betaalwijze of rubriek draagt valt anders niet op), is het btw-overzicht per tarief gelijk aan de regels op het getelde
  afrondingsverschil na, en boekt een tweede run niets.
- **Storingen.** Getest: geen antwoord na verzenden, uitval tussen verzenden en het vastleggen
  van de afloop, twee runs tegelijk, een trage poging die na een geslaagde nog een afloop
  schrijft, een verlopen token, een annulering tijdens het versturen, vier weigeringen binnen
  een uur, een poging tot wisselen van dagboek of administratie nadat er een poging is.
- **De bewaking zelf.** Getest dat een uitgezette aanroep van `record_entry` door het vangnet
  wordt hersteld, en dat een rij waarvoor het vastleggen blijft falen, een gewijzigde bron die
  vastligt en een overgeslagen keten (zomer- en wintertijd) worden gemeld.
- **Aftekening.** De boekhouder van de klant tekent de inrichting af en de eerste afgesloten
  week; de eerste vier weken wordt elke werkdag met de hand meegekeken.

## Later

In deze volgorde, elk met een eigen besluit of een aanvulling op dit ADR:

1. Nachtelijk teruglezen uit Exact, en bewaren wat het pakket rekende; vóór de eerste
   btw-aangifte van de klant.
2. Facturen en creditfacturen op de lijst (bevroren na aanmaak; boekbaar zodra betaald of
   verstuurd, een creditfactuur meteen).
3. Ontvangsten, de startdatum en wisselen van pakket, late verzending.
4. Moneybird: pogingen op de lijst, vier weken meedraaien zonder onverklaard verschil, dan per
   soort omschakelen; daarna vervallen de oude statusvelden.

## Gevolgen

- Voor de dagomzet is altijd te zien wat verstuurd had moeten worden, los van of het gelukt is.
- Bij een pakket dat vanaf de lijst verstuurt telt een dagomzet die mislukt niet meer als geboekt;
  hij wordt elke nacht gemeld. Voor Moneybird en SnelStart blijft `failed_permanent` zoals het is.
- Bij zo'n pakket gaat de dagomzet elke nacht, ook als de bakkerij "wekelijks" of "maandelijks"
  heeft gekozen; die keuze geldt daar alleen nog voor facturen. Het scherm zegt dat erbij.
- Twee waarheden naast elkaar: de lijst en de oude velden. Voor een pakket dat vanaf de lijst
  verstuurt volgen de oude velden de staat van de regel (tabel bij regel 4), niet de laatste
  afloop: een trage "onbekend" na "aangekomen" zet niets terug. Daarnaast zetten alleen de
  functie "ligt vast" en het bestaande terugzetten na een gewijzigde startdatum een rij van
  `out_of_scope` naar `pending`.
- Stap 1 zet de oude velden elke keer opnieuw uit de staat van de regel, zodat het bestaande
  terugzetten na het opslaan van de inrichting een nulrij niet op `pending` laat staan.
- De gedeelde code verandert op drie plekken voor alle pakketten: de keuze "herberekenen of
  corrigeren" loopt via één functie met een eigen transactie, het genereren krijgt een slot per
  bakkerij, en `sync_daily_revenue` legt eerst een regel vast. Voor Moneybird en SnelStart blijft
  de uitkomst gelijk; bestaande tests bewaken dat.
- De afspraak per pakket (`push_daily_revenue(config, export)`) krijgt voor een pakket dat vanaf
  de lijst verstuurt twee vragen: opzoeken, en boeken uit een regel.
- Omdat Exact de btw rekent, geeft een verkeerde btw-code stil verkeerde btw in een boeking die
  sluit. De toets van de btw-code op percentage, verkoop en inclusief hoort daarom bij dit werk
  en niet ernaast.
- De token van Exact verloopt na dertig dagen zonder aanroep, en de ijssalon is tot 1 februari
  dicht. De nachtketen doet daarom voor een gekoppeld Exact elke nacht één lichte aanroep.
- De dagomzet is in de beheeromgeving van Django met de hand te wijzigen. Dat wordt niet
  dichtgezet; een wijziging aan een bron die vastligt komt in de melding.
- Facturen bij Exact gaan de eerste tijd buiten de lijst om, met de zwaktes van het bestaande pad.
- Het dagboek in Exact is alleen van MadeFlow. Boekt iemand er met de hand in, dan kan een nummer
  bezet zijn; dat komt als "geweigerd" in de melding.
- De lijst bevat geen persoonsgegevens.
- De lijst wordt gevuld vanaf de livegang; historie wordt alleen op een kopie nagespeeld.

## Niet gekozen

- **De hele boekhoudstroom in één keer** (facturen, ontvangsten, Moneybird). Twee versies van dit
  besluit probeerden dat en waren niet bouwbaar binnen de tijd.
- **Een sleutel op omzetdag en locatie met het volgnummer in de referentie van het pakket.**
  Vraagt opzoeken op een kale referentie vóór elk vervangen en een aparte regel voor intrekken en
  terugkomen. Vastliggen vanaf de eerste poging maakt dat overbodig.
- **Na vijf mislukte pogingen opgeven.** Dat liet een niet-geboekte dag als geboekt tellen.
- **Een ingekochte tussenlaag (Chift, Codat).** Vervangt alleen de stekkers; de fouten zaten ervoor.
- **Signalen op de modellen.** Past niet bij het project en verbergt waar een boeking ontstaat.
- **Eerst Exact afmaken op de oude opzet.** Blijft de terugvaloptie als de lijst op 6 december
  2026 niet in productie staat.

## Aanvulling (26 november 2026): teruglezen uit Exact (Later, punt 1)

Een aangekomen boeking kan in Exact daarna nog wijzigen of verdwijnen: een memoriaal is te
verwijderen zolang hij open staat, en na heropenen ook als hij verwerkt was. Exact controleert
het btw-bedrag niet en rekent bij een inclusief-code zelf. Wat het pakket rekende werd nergens
bewaard (regel 5). Deze aanvulling regelt het teruglezen; het versturen blijft zoals het is.

**Wat er gelezen wordt.** Elke nacht, in de keten na het versturen en vóór de melding, per
gekoppelde administratie:

1. `sync/Financial/TransactionLines` vanaf een bewaard tijdstempel: elke boekingsregel van de
   administratie die sindsdien is aangemaakt of gewijzigd. Exact filtert alleen op tijdstempel,
   dus MadeFlow kiest zelf de boekingen die bij een aangekomen poging horen (kenmerk is het
   `EntryID`).
2. `sync/Deleted` vanaf een eigen bewaard tijdstempel: de id's van verwijderde regels (soort 1).
3. Voor elke eigen boeking die in 1 voorkomt: de boeking zelf (status) en haar regels (bedrag
   inclusief, btw van Exact, id per regel). Twee aanroepen per gewijzigde boeking.

Het tijdstempel wordt per bakkerij en administratie bewaard en pas verzet nadat alles tot dat
punt is vastgelegd. De eerste keer begint het bij 1: een nieuwe administratie loopt zo één keer
haar hele historie door, daarna alleen wat nieuw is. Er is een plafond op het aantal pagina's per
nacht; wat overblijft komt de volgende nacht.

**Wat er bewaard wordt.** Een terugleesrij per boekingsregel, alleen-toevoegen zoals de lijst,
en alleen als er iets veranderd is: kenmerk, status in Exact (open, verwerkt of verdwenen), per
rekening en btw-code het bedrag inclusief, per btw-code de btw die Exact rekende, de id's van de
regels, en of het gelijk is aan de regel. Het tijdstempel staat in een eigen rij per bakkerij en
administratie; dat is de enige rij die wijzigt.

**Wat een bevinding is**, in de nachtelijke melding van regel 6:

- andere inhoud dan de regel (bedragen of boekdatum);
- verdwenen: een regel-id uit 2 hoort bij een eigen boeking, en opzoeken op nummer, dagboek en
  boekjaar geeft aantoonbaar niets (met de proef-aanroep met bekende uitkomst). Een lege lijst
  alleen is nooit "verdwenen";
- gelezen kon niet (limiet, onderhoud, geen toegang): "niet teruggelezen" met reden, nooit "klopt".

Het aantal boekingen dat in Exact nog open staat volgt uit de bewaarde status en wordt apart
geteld; open is geen fout.

**Wat het niet doet.** Niets herstellen of opnieuw boeken: teruglezen meldt. De oude
nachtcontrole `accounting_drift` blijft voor Moneybird; Exact gaat daar niet doorheen.

Proef tegen de testadministratie (26 november 2026, alleen lezen): `docs/features/exact-koppeling.md`.

## Aanvulling (26 november 2026): wisselen van pakket met een lopende lijst (COMMIT_6)

Trace van 26 nov: een Moneybird-bakkerij heeft de lijst aan (regels zonder poging; de dagen
staan via het oude pad in Moneybird). Koppelt ze Exact, dan zette `restore_books_from` de
startdatum op de ingangsdatum van de lijst en koos de nachtrun die dagen opnieuw uit de lijst:
dubbel in twee pakketten. Een andere startdatum kiezen kon niet ("ligt vast").

Besluit (eigenaar, 26 nov):

1. **Vangnet in het verzendpad.** Een dagomzet die al in een ander pakket staat gaat nooit de
   deur door, via geen enkele ingang, en krijgt geen andere status. Dit staat vóór het vastleggen
   van de regel, zodat ook "buiten de koppeling" de status "geboekt" niet overschrijft.
2. **Herstel alleen bij hetzelfde pakket.** Bij opnieuw koppelen wordt de startdatum alleen gelijk
   aan de ingangsdatum als er vanaf die datum niets in een ander pakket staat.
3. **De lijst schuift mee bij een wissel.** Staat de periode van de lijst al deels in een ander
   pakket, dan mag de startdatum later liggen (1e van een maand, niet over het andere pakket heen)
   en schuift de ingangsdatum mee. Regels van daarvóór horen bij het oude pakket of worden bij
   ontkoppelen "zelf boeken" (COMMIT_6d).
