# Keuzelijsten

> Status: in aanbouw (`docs/plans/PLAN_KEUZELIJSTEN.md`, ADR-0025). Gebouwd: de modellen (COMMIT_01), bestaande opties in een lijst (COMMIT_02), centrale bron (COMMIT_03), bestelregel rekent met keuzes (COMMIT_04), lezers (COMMIT_05 e.v.).

Elke vraag bij een product is een **keuzelijst**: smaken, extra's, "zonder ...", "voor hoeveel
personen", ja of nee. Een nieuwe vraag van een klant is configuratie in de backoffice, geen code.

## De bouwstenen

| Ding | Model | Wat het is |
|---|---|---|
| Keuzelijst | `products.Keuzelijst` | Een lijst met een naam ("Smaken", "Personen") per zaak. De naam is het label in de kassa en in het rapport. |
| Keuze | `products.ProductOption` | Een keuze in een lijst: naam, meerprijs (per prijscategorie, zie `optieprijzen-per-categorie.md`), optioneel een **getal** (bijv. 2 bij "2 personen"). |
| Koppeling | `products.ProductKeuzelijst` | Hangt een lijst aan een product en zegt hoeveel keuzes er moeten. |

Een lijst wordt gedeeld tussen producten. "4 bollen" en "2 bollen" gebruiken dezelfde lijst
Smaken; alleen de koppeling verschilt.

## De koppeling

| Veld | Betekenis |
|---|---|
| `min` | Minimaal aantal keuzes (0 = mag leeg). |
| `max` | Maximaal aantal keuzes, minstens 1. `min` is nooit groter dan `max` (model en database). |
| `herhaling_mag` | Dezelfde keuze mag vaker (Pistache 2x). |
| `volgorde` | Volgorde van de lijsten bij het product. |
| `op_klantbon` | Uit: de keuzes staan alleen op de productiebon. |
| `niet_aan_balie` | Een balietoestel slaat deze lijst over. |

Voorbeelden: verplicht één uit twee (gevulde wafel: appel of kers) is `min 1, max 1`; ja/nee is
een lijst met één keuze en `min 0`; personen is een lijst met keuzes "1 persoon" t/m "6 personen"
met elk hun getal.

## Regels

- Lijst, koppeling en product horen bij dezelfde zaak; een koppeling met een lijst of product van
  een andere zaak wordt geweigerd (`ProductKeuzelijst.clean`).
- Geen voorwaarden tussen lijsten en geen lijsten in lijsten (ADR-0025 Regel 5).
- Bestaande opties gaan op in de keuzelijst: zelfde tabel, zelfde id's (ADR-0025 Regel 6).

## Centrale bron

`products/services/keuzes.py` is de enige plek die zegt welke keuzes een product heeft:

- `keuzes_voor(producten, categorie)`: per product de gekoppelde lijsten met hun actieve keuzes en
  meerprijs voor de prijscategorie. Een variant krijgt de lijsten van zijn hoofdproduct. Drie
  queries, hoeveel producten ook. Een keuze die voor de categorie uit staat, valt weg.
- `keuzes_op_ids(tenant, product, ids)`: de keuzes met die id's die via een koppeling bij het
  product horen; vervangt het oude zoeken via `ProductOption.product`.
- `valideer_keuzes(product, categorie, [(keuze_id, aantal)], balie=False)`: weigert met een
  `KeuzeFout` (leesbare tekst) bij een keuze die niet bij het product hoort of uit staat, aantal
  onder 1, herhaling waar dat niet mag, boven `max` of onder `min`. Een verplichte lijst met
  precies één keuze wordt vanzelf gekozen. Op een balietoestel gelden lijsten met
  `niet_aan_balie` niet.

De meerprijs komt altijd uit `pricing.services.resolve_option_adjustment`.

## Op de bestelregel

`OrderLine.selected_options` bewaart per keuze de oude velden (`id`, `name`, `price`, bij B2C
`price_incl`) plus `lijst_id`, `lijst`, `aantal` en `getal`: de naam en prijs van toen (ADR-0025
Regel 4). De meerprijs telt `aantal` keer mee in de regelprijs.

Invoer per regel is `keuzes: [{keuze_id, aantal}]` (`orders/services/line_input.py`) of het oude
`selected_option_ids` (elk aantal 1):

| Invoer | Regels (min/max/herhaling) | Onbekende of uitgezette keuze |
|---|---|---|
| `keuzes` | afgedwongen, `KeuzeFout` met tekst | geweigerd |
| `keuzes`, offline afgerekend en nagestuurd | niet: een betaalde verkoop wordt nooit geweigerd | overgenomen zoals afgerekend |
| `selected_option_ids` (webshop, backoffice, herhaalorders) | niet, zoals vroeger | valt weg, zoals vroeger |

## Lezers

Niets zoekt keuzes nog op via `ProductOption.product`; alles gaat via de koppeling
(`keuzes_op_ids`, `horen_bij`). Over per gebied:

- Orders-services: regelschrijver en tekstsnapshot, snapshot bij orderwijziging, controle van de
  getoonde tekst (`orders/services/line_text_snapshot.py::_check_scope` via `horen_bij`).
- Backoffice-picker (`orders/services/picker_query.py`) en de productlijst van de kassa
  (`orders/views/pos_api.py`): `keuzes_voor` voor de hele pagina; de JSON-vorm `options` is gelijk
  gebleven, dus `product-picker.js` en `order-create.js` hoefden niet te veranderen.
- Webshop-catalogus (`api/views/webshop_catalog.py`, `ProductSerializer.get_options`): `keuzes_voor`
  eenmalig voor de hele lijst; de btw van een keuze komt van het getoonde product. De bestel-API
  controleert de zaak via de lijst. De webshop toont dezelfde platte optielijst als vroeger.
- Shop-services: boeklink (`shop/services/boeklink.py`) via `keuzes_op_ids`/`keuzes_voor`;
  herbestellen telt de meerprijs `aantal` keer. Agenda en vaste-bestelling-schermen lezen alleen
  de JSON en bleven ongewijzigd.
- Herhaalorders: sjabloonregels (`_optie_snapshot`) en de generator lopen via de resolver van de
  orderregel en dus via de centrale bron. De generator stuurt alleen id's mee: een `aantal` boven 1
  op een sjabloonregel wordt bij het genereren 1 (webshop en backoffice maken zo'n regel niet).
  De wijzigmail zoekt keuzenamen op via de zaak van de lijst; overzicht, bevestiging en de
  consistentiecontrole lezen alleen de JSON of de resolver.
- Prijzen, actiecodes en cadeaus rekenen via dezelfde resolver; de btw van een keuze is die van
  het bestelde product (een gedeelde keuze heeft geen eigen product). `ProductOption.price_adjustment_incl`
  geeft bij een gedeelde keuze het bedrag zonder btw; geen enkel prijspad leest die nog.
- Vertaling: import en taalgereedheid vinden keuzes via de zaak van de lijst; de vertaling van een
  keuze krijgt de zaak van haar lijst (`ProductOptionTranslation.source_tenant_id`).
- Copy-tenant (`docs/features/copy-tenant-content.md`) neemt lijsten, koppelingen en keuzes mee,
  geen bestellingen.
- Pakbon: een keuze die vaker gekozen is, staat er als "Pistache 2x" (`orders.utils.keuze_tekst`).
  Demo-data en de rondleiding maken opties met een product; die komen in de lijst "Opties".
- Kassa-API (`kassa/serializers.py`): per regel `keuzes: [{keuze_id, aantal}]` (aantal 1 t/m 99,
  niet bij een vrij bedrag). Afrekenen en de kortingsquote rekenen ermee; een geweigerde keuze geeft
  400 met de tekst uit `valideer_keuzes`. Een extra artikel op een afhaalorder (upsell) neemt
  keuzes mee, ook een keuze die vaker gekozen is (sinds COMMIT_28).
- Kassabon en mandje: de productiebon toont "Pistache 2x"; `cart.js` en `tafel_paneel.js` sturen
  `keuzes` als een regel die heeft (uit het keuzeblad), anders het oude `selected_option_ids`.

Lezers-poort (COMMIT_16): buiten de centrale bron zoekt alleen nog het oude optiebeheer in het
productformulier (`api/views/product_options.py`, de lijst "Opties" van één product) en de
terugval in `ProductOption.save` opties op via het product. Het optiebeheer gaat op in de kaart
Keuzes (COMMIT_19).

## Beheer (API)

Rol bakker of hoger; alles binnen de zaak van het verzoek, anders 404. Regels in
`products/services/keuzes_beheer.py`, elke wijziging in het activiteitenlog.

| Route | Wat |
|---|---|
| `GET/POST /api/keuzelijsten/` | lijsten met keuzes en de producten waar ze aan hangen; nieuwe lijst |
| `PATCH/DELETE /api/keuzelijsten/<id>/` | hernoemen; verwijderen kan alleen als de lijst nergens aan hangt |
| `POST /api/keuzelijsten/<id>/keuzes/`, `PATCH/DELETE .../keuzes/<id>/` | keuze met naam, meerprijs excl. btw, getal, aan/uit, volgorde |
| `GET/PUT .../keuzes/<id>/category-prices/` | meerprijs per prijscategorie (zelfde matrix als de oude opties) |
| `GET/POST /api/products/manage/<id>/keuzelijsten/`, `PATCH/DELETE .../<koppeling>/` | lijst aan een hoofdproduct hangen met min, max, herhaling, klantbon, niet aan de balie |

## Backoffice

- **Producten, tab Keuzelijsten** (`templates/backoffice/products/_keuzelijsten_tab.html`,
  `static/js/keuzelijsten.js`): alle lijsten met hun keuzes en de producten waar ze aan hangen.
  Naam aanpassen met een klik, keuze toevoegen met Enter, een keuze openen voor naam, meerprijs,
  getal en aan/uit. Een lijst die aan een product hangt, kan niet weg.
- **Productformulier, kaart Keuzelijsten** (`form/_keuzes_card.html`, `static/js/product-keuzes.js`),
  onder de optiekaart in het blok Prijzen: gedeelde lijsten koppelen met minimaal, maximaal,
  herhaling, op de klantbon en niet aan de balie. De eigen lijst "Opties" van het product blijft
  in de optiekaart (met de meerprijs per prijscategorie); de API meldt die als `eigen`.

## Kassa: data en balie

- De productlijst van de kassa (`orders/services/picker_query.py`) geeft per product
  `keuzelijsten`: lijst, naam, min, max, herhaling, niet_aan_balie en de keuzes met getal en
  meerprijs incl. btw (`products.services.keuzes.keuzelijsten_json`). Geen extra request per tik;
  offline komen ze uit dezelfde geladen lijst.
- Elk toestel heeft de instelling **balie** (`KassaTrustedDevice.is_balie`, standaard uit: een toestel
  vraagt alles). Aan te zetten bij Instellingen, Bonprinters, Schermen (`kassa/services/keuzeblad.py::zet_balie`,
  met log). De kassa krijgt hem als `data-balie` op de shell.

## Kassa: keuzeblad (gedrag)

`static/js/kassa/keuzeblad.js` (`window.kassaKeuzeblad`), ontwerp de Ventoso-demo:

- alles verplichte al gekozen bij het openen (geen lijsten, of alleen optionele, of een verplichte
  lijst met één keuze zoals "1 persoon"): het product gaat meteen op de bon;
- min = max = 1: één tik kiest en gaat door; herhaling: elke tik telt op (Pistache 2x) tot het
  maximum; zonder herhaling is een tik aan/uit; maximum bereikt: verdere tikken doen niets;
- "nog N" zolang het minimum niet gehaald is; alle lijsten vol: het blad sluit vanzelf;
- op een balietoestel vallen lijsten met "niet aan de balie" weg;
- een bestaande regel opent het blad met zijn keuzes aan (`start(product, klaar, keuzes)`).

Op het scherm (`templates/kassa/_keuzeblad.html`, `static/css/kassa/keuzeblad.css`): breed midden
in beeld, smal vol scherm; een tab per lijst, slots bij bollen (min = max met herhaling, tik op een
gevuld slot haalt hem weg), tegels met het getal groot bij lijsten met getallen (personen),
anders chips; Escape en het kruisje sluiten. Een tik op een product met keuzelijsten in de picker
opent het blad (`window.keuzebladStart`), behalve bij varianten of een persoonlijke tekst. Een tik
op een mandjeregel met keuzelijsten opent het blad met Opslaan (`window.keuzebladBewerk`).

Het mandje (`cart.js`) bewaart `keuzes` per regel; dezelfde set keuzes telt op bij een bestaande
regel, een andere set wordt een eigen regel.

## Kassa: tafel

- Bijbestellen aan een lopende tafel en een extra artikel op een afhaalorder nemen `keuzes` met
  aantal mee (`OrderEditService.add_order_line(keuzes=...)`, met de keuzeregels).
- Keuzes van een tafelregel wijzigen: `POST /api/tables/line-keuzes/` (`kassa/services/tafel_keuzes.py`).
  De nieuwe regel komt erbij en de oude gaat eraf, in één transactie; weigert de server de
  keuzes, dan blijft de oude regel staan. Niet als de regel al naar de keuken of bar is.
- Tafelpaneel: de tafelbon (`table_receipt`) geeft per regel `keuzelijsten`, `keuzes`, `keuze_tekst`
  en `bewerkbaar` mee (`keuzedata_per_regel`, vijf queries). Een tik op zo'n regel opent het keuzeblad
  (`window.keuzebladTafel`); opslaan gaat via `/api/tables/line-keuzes/`. Al naar de keuken: melding.

## Bonnen

- **Productiebon** (bar/keuken, `kassa/services/printopdracht.py::_bonregel`): alle keuzes
  ingesprongen onder de regel, met "2x" als een keuze vaker gekozen is. Een keuze waarvan de naam
  met "Zonder" begint ("Zonder slagroom"), staat in negatief als ZONDER SLAGROOM.
- **Klantbon** (bonprinter en mail-bon, `orders/services/receipt.py`): de keuzes uit lijsten met
  `op_klantbon` aan, met hun meerprijs incl. btw maal het aantal. Een lijst met `op_klantbon` uit
  staat alleen op de productiebon. Een oude regel zonder lijst komt gewoon op de bon.

## Rapport per keuzelijst

`orders/services/rapport_keuzelijst.py::rapport_keuzelijst(tenant, lijst_id, van, tot)` en de API
`GET /orders/rapportage/api/keuzelijst/?lijst=<id>&period=week&offset=0` (rol eigenaar):

- per keuze hoe vaak gekozen (aantal van de keuze maal het aantal van de regel);
- de som van de getallen (bij "Personen": het aantal gasten);
- de omzet incl. btw van de bestellingen waarin de lijst beantwoord is, elke bestelling één keer;
- omzet per eenheid = die omzet gedeeld door de som (bij "Personen": omzet per gast).

Alleen omzet-statussen, geen gesplitste ouderbestelling, periode hoogstens 400 dagen, vaste drie
queries. Leest de momentopname op de regel: naam en getal van toen.

Scherm: Rapportage, tab Keuzelijsten (`templates/orders/_reports_keuzelijst.html`): lijst kiezen,
periode zoals de andere tabs; onderaan de omzet per eenheid. Export CSV werkt ook voor deze tab
(`tab=keuzelijst&lijst=<id>`). De locatie-, betaal- en kanaalfilters gelden hier (nog) niet.

## Uitstraling per zaak

Instellingen, tab Kassa, kaart Uitstraling (`KassaSettings.kleurset`, `logo_tonen`, `tegels`; opslaan
via `kassa/services/uitstraling.zet_uitstraling`, gelogd als `kassa_uitstraling_gewijzigd`).
- **Kleurset**: een vaste set (huisstijl, korenbruin, kers, pistache, zee), nooit een vrije kleur.
  Huisstijl laat de kleuren van de BrandKit staan.
- **Logo**: het bestaande logo van de zaak aan of uit.
- **Tegels**: met foto of alleen tekst; zonder foto altijd een teksttegel.
- `uitstraling_voor(instellingen)` leest fail-safe: een onbekende waarde wordt de standaard.
- Kassascherm: `<body>` krijgt `k-set-<naam>` (behalve huisstijl) en `k-tegels-tekst`; het logo valt
  weg als het uit staat. Tokens en de bonstrook van het mandje staan in `static/css/kassa/uitstraling.css`.

## Sjabloon naar een andere zaak

Platformbeheer kopieert een lijst met keuzes en meerprijzen naar een andere zaak:
`python manage.py kopieer_keuzelijst --van <slug> --lijst <naam> --naar <slug>`
(`products/services/keuzes_sjabloon.py`). Geen koppelingen, geen bestellingen. Een meerprijs per
prijscategorie gaat mee als de doelzaak een categorie met dezelfde naam heeft. Bestaat de naam al,
dan heet de kopie "<naam> (kopie)". Een bakker kan dit niet zelf.

## Bestaande opties

De migratie `products/migrations/0091_opties_naar_lijst.py` geeft elk product met opties een eigen
lijst "Opties" met koppeling `min 0`, `max` = aantal opties, geen herhaling. Daarna is `lijst`
verplicht en `product` optioneel: een keuze in een gedeelde lijst heeft geen product. Het veld
`product` blijft voor de lijst "Opties"; weghalen volgt in een later opruimplan.

Wie nog een optie maakt met alleen een product (optie-API, demo-data, copy-tenant), krijgt die in
de lijst "Opties" van dat product; bestaat die nog niet, dan ontstaat hij met koppeling. `max`
groeit mee met het aantal opties, zodat elke combinatie kiesbaar blijft zoals vroeger
(`ProductOption.save`, `products/models/keuzelijst.py::koppel_aan_optielijst`).

## Kleur per keuze (29 nov 2026)

Een keuze kan een kleur hebben (`ProductOption.kleur`, `#RRGGBB` of leeg; migratie
`products/0093_keuze_kleur`). De kassa toont die als stip voor de smaak op de tegel in het
keuzeblad en op de bon; zonder kleur staat er geen stip. De kleur gaat mee in
`keuzelijsten_json` (veld `kleur`). Instellen kan in de backoffice: tab Keuzelijsten, keuze
openen, "Kleur in de kassa" (of "Geen kleur"); de keuze-API neemt `kleur` mee en weigert alles
behalve `#RRGGBB` of leeg.
Besloten 29 nov (plan, besloten 3 en 6).

## Keuzeblad zoals de demo (29 nov 2026)

Een lijst met getallen (Personen) is een eigen eerste stap: "voor hoeveel personen?" met grote tegels. Is daarna
alles verplichte gekozen (aan de balie vallen de smaken weg), dan staat het product meteen op de bon. Daarna:
bonregel bovenin, tabs per lijst, bolvakjes "bol 1..N" met de gekozen smaak en een kruisje, smaaktegels met
kleurstip en teller, voettekst "2 pers. · nog 1". Na de laatste verplichte keuze staat het product op de bon (geen
sprong naar Extra's). Een tik op een volle lijst zegt hoe je wisselt. Kruisje of tik ernaast bewaart als het blad
compleet is; Annuleer gooit weg (`static/js/kassa/keuzeblad.js`, `templates/kassa/_keuzeblad.html`).
Het label op de kassategel (`kassa_tegels.js`): een verplichte lijst met meer keuzes geeft de lijstnaam, met één
keuze "Kies", alleen een lijst met getallen "Pers."; een lijst met maar één keuze kiest vanzelf en geeft geen label.
