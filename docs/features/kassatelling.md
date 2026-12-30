# Kassatelling (de la naast de kassa leggen)

## Wat het doet

Aan het eind van een telperiode haalt de bakker de kassalade leeg en telt per coupure hoeveel
briefjes en munten er liggen. Het scherm telt live mee, en zodra de laatste munt erin staat legt
MadeFlow die telling naast zijn eigen cijfer: hoeveel contant geld er in dat tijdvak aan de balie
binnenkwam. Het verschil is het antwoord waar het om gaat. Komt het boven de meldgrens, dan moet er
een reden bij, en die reden wordt samen met de cijfers vastgelegd.

Bereikbaar in twee schillen op dezelfde service: de kassa-iPad (staand bij de la) en de backoffice
(achteraf achter het bureau). Toegankelijk vanaf `TenantStaff.ROLE_CASHIER`: wie de la telt, mag ook
zien of het klopt.

## Waarom het bestaat

Het tellen kon al, in een los Electron-appje op de Mac. Wat dat appje niet kon is vergelijken: het
telde de la op en verder niets. MadeFlow weet daarnaast precies hoeveel contant geld er binnenkwam,
en pas als je die twee naast elkaar legt zie je of er iets weglekt. Over 14 tot 30 juni 2026 zat er
op productie een onverklaard gat van enkele honderden euro's tussen wat de la zei en wat het systeem zag. Dat
gat kon niemand zien. Vier tenants hebben sinds juni contant geld in de la, dus dit is geen
hobby van de eigen bakkerij.

## De vier rekenregels

```
verwacht_in_la   = startbedrag + systeem_kasgeld
verschil         = totaal_geteld - verwacht_in_la
restbedrag       = totaal_geteld - bankafdracht
startbedrag(n+1) = restbedrag(n)
```

`systeem_kasgeld` is het enige getal dat MadeFlow aanlevert (de som van de contante betalingen
min de contante teruggaven, zie hieronder); de coupures en de bankafdracht komen van de
gebruiker. De regels leven op precies een plek, `kassa/services/kastelling.py`. Het scherm
rekent alleen vooruit voor de ogen van de gebruiker; wat opgeslagen wordt, is wat de service
opnieuw uitrekent.

Alle zeven bedragen worden **bevroren** in `Kastelling`, en de meldgrens erbij. Orders kunnen later nog bewerkt, gesplitst
of geannuleerd worden, en dan zou een afgesloten telling met terugwerkende kracht van antwoord
veranderen. Het verschil dat iemand op een avond verklaarde, moet een week later nog hetzelfde
verschil zijn. Zelfde patroon als `sourcing.MassabalansArchief`.

De meldgrens gaat mee om dezelfde reden: wie een verschil beoordeelt, beoordeelt het tegen een
norm. Verzet de bakkerij die norm later in de instellingen, dan zou een afgesloten telling met
terugwerkende kracht van kleur verschieten. Rood of groen bij het terugkijken hangt dus aan
`telling.meldgrens`, nooit aan "is er een reden ingevuld": een reden mag ook onder de grens.

## Waarom de periode een tijdvak is en geen reeks kalenderdagen

De grens tussen twee tellingen is een **moment**, niet een datum: het `geteld_op` van de vorige
telling. Een telling meet alle contante betalingen met `paid_at` in
`(geteld_op vorige telling, geteld_op deze telling]`, en de teruggaven op hun eigen moment.

Twee redenen, allebei gemeten:

1. **De cron loopt achter.** `scripts/crontab` draait om 22:30 en
   `orders/management/commands/generate_daily_revenue.py` verwerkt dan `yesterday`. Een telling die
   `DailyRevenue`-rijen zou lezen, mist de laatste twee dagen en toont dus elke keer een vals
   kastekort. Daarom rekent de kastelling direct op de betalingen.
2. **Een late verkoop hoort bij de volgende telling.** Komt er na het tellen nog geld binnen, dan
   ligt `paid_at` na `geteld_op` en telt het mee in de volgende periode. Bij een knip op
   kalenderdag zou dat geld in de zojuist afgesloten periode vallen en als verschil opduiken.

`periode_start` en `periode_eind` zijn puur het leesbare label boven het tijdvak ("1 juli t/m
7 juli 2026"), nooit de rekengrens. Eén definitie voor scherm en service: `periode_venster()` in
`kassa/services/kastelling.py`. De eerste dag ligt nooit na de laatste, want tel je twee keer op
dezelfde dag (tussentijdse bankafdracht, dienstwissel, eerste dag van de uitrol), dan zou het
label "8 juli t/m 7 juli" worden, tot in de PDF-bestandsnaam aan toe.

## Wat als kasgeld telt

**De betaling beslist, niet het bestellabel.** Kasgeld is de som van de betaalde
`Payment`-regels met methode `contant`, op hun betaalmoment (`paid_at`). Niet `pin`, `mollie`,
`bitcoin` of `on_account`: die komen nooit in de la.

Waarom niet op `order.payment_method`: dat veld legt vast wat de klant bij het **bestellen** koos
en wordt daarna nooit bijgewerkt. Gemeten op productie (Korenschoof, 1 juli t/m 7 september 2026,
commit `2ef65014e`): alle 43 als `cod` gemarkeerde orders waren via Mollie betaald, samen 1.259,25
euro. Op het orderveld rekenen boekt dat geld als contant terwijl het nooit in de la lag, en dat is
een spookverschil van dezelfde orde als het gat dat deze feature juist moet verklaren. De dagomzet
is om precies die reden al omgezet naar Payment-leidend (`_boekmethode` in
`orders/services/daily_revenue.py`); de kastelling volgt dezelfde weg.

Nog een keer nagemeten op productie op 8 september 2026, over 1 t/m 7 juli 2026: het orderveld en
de betalingen verschilden een paar orders en enkele tientallen euro's. Dat verschil
zijn twee orders die `cod` heten maar via de pinterminal betaald zijn.

Een betaling weet bovendien het **bedrag** dat werkelijk over de toonbank ging. Een
Mollie-vooruitbetaalde order met een contant bijbetaalde upsell levert een `Payment` van alleen dat
restant (`record_counter_delta_payment`); een gesplitste rekening levert er een per gast
(`record_counter_split_payment`). Op orderniveau zou zo'n order helemaal meetellen of helemaal
niet, en allebei is fout.

**Een order zonder geregistreerde betaling telt niet mee.** Is er contant aangenomen zonder het
vast te leggen, dan weet MadeFlow dat niet, en verschijnt dat als overschot in de la met een
verplichte reden. Dat is de feature die werkt, geen gat.

Split-kinderen hoeven niet meer apart uitgesloten te worden: een kind dat de betaalstatus van zijn
moeder erft heeft zelf geen `Payment`, dus dubbeltellen kan niet.

### Wat er uit de la gaat

Twee paden, allebei afgetrokken:

1. **De volledige balie-retour** (`kassa/services/retour.py`, `refund_methode="contant"`). Die
   schrijft geen `Refund`-record en zet ook `Order.refunded_at` niet: dat veld hoort bij het
   Mollie-pad (`payments/refund_service.py`). De audit-regel `kassa_retour` is dus de enige plek
   waar het moment en de methode staan; het bedrag komt van de order, want een teruggedraaide order
   is terminal.
2. **De contante teruggave bij het afhalen** (`kassa/services/afhaal_edit.py`,
   `record_pickup_cash_refund`): een vooruitbetaalde order waarvan iets afvalt. Die legt zichzelf
   vast als `Refund` zonder Mollie-id en met `metadata.method = "contant"`. De order houdt zijn
   oorspronkelijke betaalmethode, dus zonder deze post zou dat geld nergens vandaan lijken te komen.

Een Mollie-terugstorting raakt de la niet en telt in geen van beide gevallen mee.

## Waarom er geen locatie-filter is

`orders/services/daily_revenue.py` groepeert op `order.pickup_location_id`, en dat veld kan NULL
zijn. Op productie hing sinds juni ongeveer evenveel geld aan de winkellocatie als aan geen
enkele locatie. Een telling die per locatie zou rekenen, mist dus ongeveer de helft van het geld.
Nergens een locatie-filter, ook niet "voor de zekerheid".

## De ketting en twee mensen tegelijk

Elke telling hangt aan de vorige: `startbedrag(n+1) = restbedrag(n)`, en het `geteld_op` van de
vorige telling is de ondergrens van het nieuwe tijdvak. Twee mensen die tegelijk opslaan zouden
die ketting kunnen splitsen, en juist bij de **allereerste** telling is er geen rij om over te
struikelen: allebei zouden ze "geen voorganger" zien en de la twee keer tellen.

Daarom twee dingen samen. `vergrendel_ketting` neemt een `select_for_update` op de **tenant-rij**
(die bestaat altijd, anders dan een vorige telling) binnen dezelfde transactie als het
wegschrijven. En het scherm stuurt het vertrekpunt mee dat het bij het opbouwen kreeg; wijkt dat
binnen het slot af van de werkelijkheid, dan is er intussen iemand anders geweest en wordt de
telling geweigerd met de vraag het scherm te verversen. Bewezen in
`kassa/tests_services_kastelling_gelijktijdig.py`: vier threads tegelijk, precies een schakel.

## Wat de form wel en niet afvangt

Aan de buitendeur: een coupure-aantal is een heel getal en niet negatief ("2,5" geeft een nette
veldfout, geen verkeerd bedrag), een leeg coupure-veld telt als nul, en de bankafdracht is nooit
hoger dan wat er geteld in de la ligt, want je kunt geen geld wegbrengen dat er niet is. Het
startbedrag-veld en het beginmoment (datum plus tijd) bestaan alleen bij een allereerste telling;
daarna komen ze uit de ketting en kan het scherm ze niet overschrijven. Een beginmoment in de
toekomst of na het telmoment wordt geweigerd, aan de buitendeur en nog eens in de service.

Wat de form bewust **niet** kan: het systeembedrag live herrekenen als je het beginmoment verzet.
Het scherm rendert het bedrag voor het moment dat er op dat moment staat en zegt er ook bij vanaf
wanneer dat is; het definitieve bedrag komt van de service bij het vastleggen. Dat is bewust geen
fetch-endpoint (zie "Lagen en paden" in het plan).

De meldgrens-regel zit bewust niet in de form: die hangt van het systeembedrag af en dat kent
alleen de service.

## Meldgrens en reden

De meldgrens staat op `KassaSettings.kassatelling_meldgrens` (`kassa/models.py`), default 10,00
euro, te bewerken op het tabblad Kassa onder Instellingen. Hij staat naast `max_free_amount`
omdat het allebei euro-remmen op de kassa zijn, en niet op `BakerySettings` (dat is naam, adres
en telefoon) of op `Kastelling` zelf (het is een keuze van de bakkerij voor elke toekomstige
telling, geen keuze per telling). Een leeg veld valt terug op die default, niet op nul: nul zou
een heel andere instelling zijn dan niets invullen. De twee geldvelden op het tabblad (meldgrens en
`max_free_amount`) zijn sinds NL-14c `BedragField` (`core/forms.py`): ze tonen het bedrag met een
komma ("10,00") en nemen punt en komma aan, een punt met precies drie cijfers is een duizendtal
("1.250" is 1250), kapotte invoer ("12,34,56") wordt geweigerd met de fout bij het veld en de
getypte tekst blijft staan (`core/bedrag_invoer.py`). De kassa-app zelf leest de instellingen
ongewijzigd als `Decimal` uit `KassaSettings`. Blijft het verschil daar
onder, dan is het scherm groen en klaar. Komt het erboven (in beide richtingen: meer in de la is net
zo interessant als minder), dan verschijnt het reden-veld en is het verplicht. Aan de buitendeur
afgevangen door `KastellingForm`, en fail-closed nog een keer in de service.

## Waar de code leeft

- `kassa/models.py` → `Kastelling` (tenant-FK plus `TenantQuerySet`, uniek op `(tenant, geteld_op)`)
  en de constante `COUPURE_SLEUTELS`: de vijftien coupures als hele centen in een string-sleutel.
  Bewust geen kommagetallen, want het oude appje rekende in JavaScript-floats.
- `kassa/services/kastelling_selectie.py` → `kasgeld_betalingen` (wat er in de la ging) en
  `kasgeld_teruggaven` (wat er via het afhaal-pad uit ging). Tests in
  `kassa/tests_services_kastelling_selectie.py`.
- `kassa/services/kastelling.py` → `systeem_kasgeld(tenant, vanaf_moment, tot_moment)`: de
  balie-omzet over het tijdvak min de contante teruggaven, als twee vaste aggregaties. Verder de
  ketting en het opslaan met de vier rekenregels. `volgende_telling(tenant)` geeft het
  vertrekpunt van een nieuwe telling (`(None, None)` bij de allereerste);
  `vergrendel_ketting(tenant, geteld_op, verwacht_vanaf_moment)` grendelt de ketting en weigert
  een telling die niet meer op het actuele vertrekpunt aansluit. Tests in
  `kassa/tests_services_kastelling.py`, de gelijktijdigheid in
  `kassa/tests_services_kastelling_gelijktijdig.py` (alleen op Postgres).
  `sla_telling_op(...)` is het enige schrijfpad: het past de vier rekenregels toe, bevriest de
  uitkomst, herhaalt de twee vangnetten en schrijft `log_activity`, alles binnen een transactie
  met het slot. Tests in `kassa/tests_services_kastelling_opslag.py`.
- `kassa/services/kastelling_bedragen.py` → `coupures_naar_euro`: de ene optelling van coupures
  naar een bedrag, gedeeld door de form en de service.
- `kassa/pdfs/kastelling.py` → `genereer_kastelling_pdf`: het bewijsstuk als PDF, met alle
  vijftien coupures en hun regelbedrag. Kleuren uit de BrandKit van de tenant, vrije tekst door
  `para_text()`. Wordt nooit op media opgeslagen en is altijd opnieuw te maken uit het model.
- `kassa/models.py` → `KassaSettings.kassatelling_meldgrens`, met `KassaSettingsForm`
  (`kassa/forms.py`), `KassaSettingsView` (`kassa/views_settings.py`) en
  `templates/settings/_tab_kassa.html` eromheen.
- `kassa/forms_kastelling.py` → `KastellingForm`, de buitendeur: vijftien coupure-velden,
  bankafdracht, reden en (alleen bij een eerste telling) het startbedrag. Bedragen mogen met een
  komma (`DutchDecimalField`). `coupures_naar_euro` telt op in hele centen. Tests in
  `kassa/tests_forms_kastelling.py`.
- `kassa/views_kastelling.py` → de kassa-schil op `kassa.<tenant>`, met de gedeelde helpers
  `scherm_context` en `opslaan`. Template `kassa/templates/kassa/kastelling.html` (inline CSS in
  de `pin_login.css`-familie), rekenscript `static/js/kassa/kastelling.js`.
- `kassa/views_kastelling_backoffice.py` plus `kassa/urls_backoffice.py` (gemount in
  `bakery_backoffice/urls.py`) → dezelfde helpers in de backoffice-jas. Template
  `templates/kastelling/telscherm.html`, page-scoped CSS
  `static/css/backoffice/kastelling.css`, menu-item in het blok "Mijn dag" van
  `templates/base.html` (niet naast Rapportage: dat blok staat op `staff_level >= 20` en een
  kassamedewerker ziet het nooit).
- `kassa/services/kastelling.py` → `eerdere_tellingen(tenant)`: de lijst-queryset met
  `select_related` op de gebruiker, zodat een lijst met tellingen van verschillende medewerkers
  geen query per rij kost. Paginering via `KastellingLijstForm` (`kassa/forms_kastelling.py`),
  naar het patroon van `PayoutListForm`.

## Hoe je het test

```
python manage.py test kassa.tests_kastelling_model kassa.tests_services_kastelling_selectie \
    kassa.tests_services_kastelling kassa.tests_services_kastelling_bedragen \
    kassa.tests_services_kastelling_opslag kassa.tests_forms_kastelling \
    kassa.tests_kastelling_view kassa.tests_kastelling_backoffice
```

- `tests_kastelling_model` - de zeven bevroren Decimals, de coupure-sleutels, de telmoment-grendel
  en tenant-isolatie op het model.
- `tests_services_kastelling_selectie` - welke orders als kasgeld tellen; de belangrijkste is
  `test_al_geboekte_order_telt_gewoon_mee`.
- `tests_services_kastelling` - het systeembedrag, de ketting en de grendel.
- `tests_services_kastelling_opslag` - de vier rekenregels met de gemeten cijfers van Korenschoof
  (703,18 verwacht, -12,35 verschil, 140,83 restbedrag), de twee vangnetten en de audit-regel.
- `tests_forms_kastelling` - de buitendeur en de paginatie-form.
- `tests_kastelling_view` en `tests_kastelling_backoffice` - beide schillen: rolgating, opslaan,
  fail-closed pad, de lijst, de detailweergave en de PDF. Daar zit ook
  `test_beide_schillen_leggen_dezelfde_telling_vast`.

De gelijktijdigheidstest heeft een echte database nodig en skipt op SQLite:

```
docker compose -f docker-compose.dev.yml run --rm \
    -e DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test \
    -e DATABASE_URL=postgres://bakery:bakery@db:5432/bakery_backoffice \
    web sh -lc 'python manage.py test kassa.tests_services_kastelling_gelijktijdig'
```

## Waar je het vindt

| | Kassa-iPad | Backoffice |
|---|---|---|
| Tellen | `/kassatelling/` op `kassa.<tenant>`, via het profiel-menu | `/kassatelling/`, menu "Mijn dag" |
| Eerdere tellingen | `/kassatelling/eerdere/` | `/kassatelling/eerdere/` |
| Een telling | `/kassatelling/<id>/` | `/kassatelling/<id>/` |
| PDF | `/kassatelling/<id>/pdf/` | `/kassatelling/<id>/pdf/` |

## Wat je hier niet moet doen

- **Niet** op `order.payment_method` gaan rekenen, hoe verleidelijk ook. Dat veld is het
  bestellabel en is op productie gemeten onbetrouwbaar; zie hierboven. `orders/services/`
  `daily_revenue.py` blijft onaangeroerd: die vraagt "wat moet ik nog boeken", wij vragen "welk
  geld ging in de la".
- **Niet** de bedragen herberekenen bij het tonen van een opgeslagen telling. Lees ze uit het model.
- **Niet** een locatie-filter toevoegen, zie hierboven.
- **Niet** deze feature "dagafsluiting" noemen. `kassa/services/dagafsluiten.py` bestaat al en telt
  derving in stuks brood; die naam is bezet en heeft niets met geld te maken.
- **Niet** `pos.css`-classes gebruiken in de backoffice-schil: `templates/base.html` laadt die
  stylesheet niet, dus `.pos-total-row` en familie doen daar niets.
- **Niet** het `hidden`-attribuut vertrouwen op een element met een class die `display` zet
  (`.btn` staat op `inline-flex` en wint). Het script zet daarom `hidden` en `style.display`
  samen; in CSS is de tegenhanger een `[hidden]`-regel per component.
- **Niet** vrije tekst rechtstreeks in een ReportLab `Paragraph` zetten. Die leest een
  mini-XML-dialect: een reden als `afgerekend door <b>Jan` laat de PDF-generatie crashen, en
  `<img src="file://...">` laat ReportLab een lokaal bestand inlezen. Alles door `para_text()`
  (`orders/pdf/_escape.py`), zoals elk ander PDF-pad in de repo.
- **Niet** rood/groen afleiden uit `telling.reden`. Gebruik `boven_grens` uit `detail_context`,
  dat op de bevroren `telling.meldgrens` rekent.
- **Niet** de periode-dagen los uitrekenen in een view. Er is één `periode_venster()`.
- **Niet** het beginmoment optioneel maken "omdat het meestal nu is". Dan valt hij terug op het
  hele verleden, en dat is precies de bug die dit veld oplost.
- **Niet** `.date()` op een aware datetime gebruiken voor een kalenderdag. Dat geeft de UTC-dag,
  en wie na middernacht de la telt krijgt dan een label als "8 juli t/m 7 juli". Gebruik
  `_lokale_dag()` in de service en `timezone.localtime(...).date()` in de view.
- Let op: de meervelds-regels (bankafdracht niet hoger dan het getelde bedrag, reden verplicht boven
  de grens) staan bewust in twee lagen, form en service. Wijzig je er een, wijzig dan beide.

## Woordkeus: kassalade (1 dec 2026)

De teksten van de kassatelling zeggen "kassalade", niet "la" (keuze eigenaar, zie `docs/features/kaslades.md`). Bijvoorbeeld "Tel de kassalade", "Verwacht in de kassalade" en "Kassalade open". In het manifest en de vier catalogi is alleen de Nederlandse tekst veranderd.
