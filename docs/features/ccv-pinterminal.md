# CCV-pinterminal (Cloud Connection)

**Status**: blok A in aanbouw op `feature-ccv-koppeling`; CCV_1 t/m CCV_4 staan. De stekker, het landen en de
notificatie-ingang bestaan, maar een bakkerij kan nog geen CCV-terminal koppelen (schermen in blok B), de
boekhouding kent "ccv" nog niet (CCV_6), en de koppeling is alleen tegen de nagebootste CCV getest (de proef
tegen CCV's simulator is blok C).
**Plan**: `docs/plans/PLAN_CCV_PINTERMINAL.md`
**Commitplan**: `docs/commitplan/ccv_pinterminal/`
**Besluit**: `docs/adr/0020-pinterminal-aanbieder-neutraal.md`

## Wat

Een bakkerij met een CCV-terminal rekent in de kassa af met Pin, met hetzelfde kassagedrag als bij Mollie.
MadeFlow stuurt de terminal aan via CCV's Payment API in de cloud (methode `terminal`); er hangt geen kabel
of kastje tussen kassa en terminal.

## Waarom

De eerste klant met CCV-terminals wil vóór seizoen 2027 via de MadeFlow-kassa pinnen. CCV staat een
koppeling alleen toe na certificering; het plan bevat het dossier met testcases.

## Hoe het aansluit

CCV is de tweede stekker in de stekkerdoos (`payments/terminal_providers.py`). Alles wat over geld beslist
staat boven de naad en geldt voor elke aanbieder; zie de sectie "Pinpoging en stekkerdoos" in
`docs/features/mollie-pinterminal.md`. Per aanbieder blijven eigen: de ingang voor meldingen, het opruimen,
de instellingen en de boekhouding.

## Het neutrale kenmerk op de betaling

Mollie houdt zijn eigen kolom (`Payment.mollie_payment_id`). Elke volgende aanbieder gebruikt het paar
`Payment.pos_provider` (welke aanbieder) en `Payment.pos_reference` (zijn kenmerk van de betaling).

- Beide velden zijn leeg voor alles wat geen pin van zo'n aanbieder is. De default staat ook in de
  database zelf, zodat de vorige versie van de code op het nieuwe schema blijft draaien.
- Het paar is uniek zodra het kenmerk gevuld is, en een kenmerk zonder aanbieder weigert de database.
- `store_pos_submission` schrijft aanbieder en kenmerk in één schrijfactie; een stekker kan het niet
  vergeten.
- `provider_for_payment` kiest eerst op `pos_provider`. Een waarde zonder stekker is een configuratiefout
  (`ImproperlyConfigured`); er wordt nooit teruggevallen op Mollie. Pas daarna geldt het Mollie-kenmerk.

## Terminal en sleutel

Een terminal is een rij in `MollieTerminal` met `provider="ccv"` (het model houdt zijn naam, ADR-0020
regel 6). Het veld `mollie_terminal_id` draagt het terminal-id van de aanbieder; voor CCV komen daar
`management_system_id` en, alleen als de browser de terminal wakker moet maken, `ip` en `port` bij. Een
terminal-id is uniek per bakkerij en aanbieder: twee aanbieders mogen hetzelfde id uitgeven.

De sleutel staat in `TenantPaymentSettings.ccv_api_key`, versleuteld. Elke bakkerij gebruikt haar eigen
sleutel; er is geen sleutel van het platform en er wordt nooit op teruggevallen. Zonder sleutel geen CCV.

**De sleutel opslaan** (`payments/services_ccv_settings.py`, CCV_7a). De eigenaar voert de sleutel in; de
dienst toetst hem eerst bij CCV met een goedkope aanroep die niets aanmaakt (`CcvClient.verify_key`, de lijst
met betaalmethoden) en slaat hem pas daarna op, met het moment van controle
(`ccv_api_key_checked_at`). Weigert CCV de sleutel of is CCV niet bereikbaar, dan wordt er niets opgeslagen
en blijft een bestaande, werkende sleutel staan: een typefout legt nooit een werkende kassa stil.
Verwijderen kan alleen als er geen CCV-terminal meer gekoppeld is. Alleen een actieve eigenaar van de
bakkerij (of een platformbeheerder) mag dit, en de dienst weigert zelf ook, niet alleen de buitendeur.
Opslaan, vervangen en verwijderen staan in het activiteitenlog; de sleutel zelf staat in geen log, geen
antwoord en geen pagina. Ingangen: `core/views_settings_ccv.py`, formulier `CcvSleutelForm`.

**Slot: alleen een testsleutel** (koude blik 22 nov 2026). Een CCV-pin komt nog niet in dagomzet en
afsluiting (CCV_6c/6d), dus echt pinnen staat dicht. `key_is_allowed` in `payments/ccv_client.py` laat alleen
een sleutel door die met `t_` begint (CCV's voorvoegsel voor test; live is `l_`). Het slot zit op twee
plekken: opslaan weigert elke andere sleutel zonder CCV aan te roepen, en `client_for_tenant` geeft voor zo'n
sleutel geen client, ook als hij buiten de instellingen om in de database kwam. De instelling
`CCV_LIVE_KEYS_ALLOWED = True` haalt het slot eraf; dat gebeurt pas als CCV_6c en CCV_6d af zijn.

**Een terminal koppelen** (CCV_7b). CCV heeft geen aanroep om terminals op te vragen, dus de eigenaar vult
in wat hij van CCV kreeg: terminal-id, managementsysteem-id, een naam en de locatie, en alleen als de
browser de terminal wakker moet maken ook ip en poort (samen). Koppelen kan pas met een opgeslagen sleutel
en doet zelf geen aanroep naar CCV. Een terminal-id kan bij CCV één keer per bakkerij gekoppeld zijn. De
modus (test of live) volgt het voorvoegsel van de sleutel. Ontkoppelen wordt geweigerd zolang er een pin op
de terminal loopt; de bestaande Mollie-ingang ontkoppelt geen CCV-terminal, zodat die controle niet te
omzeilen is. Formulier `CcvTerminalKoppelForm`, dienst `link_ccv_terminal` en `unlink_ccv_terminal`.

Het koppelen en ontdekken van Mollie-terminals kijkt alleen naar rijen met `provider="mollie"` en raakt een
CCV-terminal met hetzelfde id niet. Een scherm om een CCV-terminal te koppelen bestaat nog niet (CCV_7), en
een terminal van een aanbieder zonder stekker weigert `provider_for_terminal` met `ImproperlyConfigured`.

## Betaalwijze van de bestelling

Een toonbankverkoop met pin krijgt de betaalwijze van de aanbieder van de terminal. Die staat op de stekker
zelf (`order_payment_method`): bij Mollie "mollie", omdat een pin daar via de Mollie-uitbetaling settelt; bij
CCV "ccv" (label "Pin (CCV)"), zodat het geld niet in de Mollie-boekhouding landt. De contracttest eist dat
de betaalwijze van elke stekker een bestaande keuze op de bestelling is. Een terminal zonder stekker krijgt
geen betaalwijze en dus geen bestelling.

Dit is alleen het veld en de keuze; wat de rest van het systeem ermee doet staat hieronder.

## Inventaris: wie neemt betaalwijze "mollie" aan

Geteld op 22 nov 2026 met een zoekactie op de waarde naast `payment_method`: 41 bestanden. Elke plek is
ingedeeld. `TERMINAL_PAYMENT_METHODS` in `core/constants.py` is de ene bron voor "betaalwijze van een
terminal-aanbieder met een eigen waarde" (nu alleen "ccv"); een test eist dat elke aanbieder behalve Mollie
erin staat.

| Groep | Bestanden | Wat er gebeurt |
|---|---|---|
| (a) webshop, betaalverzoek, vaste bestelling, inrichting: raakt een kassa-pin nooit | `api/views/webshop_dates.py`, `orders/services/webshop_checkout.py`, `orders/services/checkout_payment_validation.py`, `orders/services/open_order.py`, `orders/services/prepaid_edit.py`, `orders/api/order_edit_views.py`, `orders/services/retour_label.py`, `orders/services/order_create.py`, `orders/views/order_create.py`, `orders/views_settings.py`, `orders/management/commands/cancel_expired_orders.py`, `orders/management/commands/generate_invoice_golden.py`, `payments/views.py`, `pricing/services.py`, `production/services/reserveer_vandaag.py`, `shop/views/status.py`, `shop/views/invoice_pay.py`, `shop/views/agenda.py`, `shop/services/agenda.py`, de zeven bestanden in `recurring_orders/services/`, de drie in `onboarding/`, `core/services/_fictieve_demo_catalog.py`, de twee `scripts/repro_*` | ongewijzigd: deze paden maken of wijzigen een bestelling die de klant online betaalt of die de bakker in de backoffice aanmaakt; een CCV-bestelling ontstaat alleen via de kassa en is daarna afgerond |
| (a) met één aanpassing | `orders/forms.py` | het formulier "Nieuwe bestelling" bood elke betaalwijze behalve bitcoin aan; "ccv" is nu ook geweigerd, ook in een handgemaakte aanvraag (CCV_6a) |
| (b) leeskant | `orders/models/order_payment_properties.py`, `notifications/context/_helpers.py` | betaald-status en pakbon volgen al de betaling zelf (een betaalde terminalbetaling telt, ongeacht de betaalwijze), dus een betaalde CCV-pin leest als betaald; een CCV-bestelling zonder betaalde pin zegt op de pakbon nu "Nog niet betaald" in plaats van "Onbekend" (CCV_6a). De bonmail toont bij een betaalde CCV-pin geen betaalregel, net als bij contant en losse pin |
| (c) omzet en boekhouding | `core/constants.py` (omzetlijsten), `orders/services/daily_revenue.py`, `orders/services/order_status.py` (omzet inhalen bij late activatie) | nog niet aangepast: CCV_6c (boekgroep en tussenrekening) en CCV_6d (omzet aan). Tot dan valt een CCV-pin buiten de dagomzet |
| (d) kassa | `kassa/services/checkout.py`, `orders/services/counter_qr_payment.py` (QR-betaling, van Mollie zelf: ongewijzigd), `payments/terminal_provider_mollie.py` (de stekker), en buiten de zoekactie `kassa/services/tafelplan.py` en `kassa/services/pickup.py` | tafel volgt de betaling, afhaal houdt zijn betaalwijze (CCV_6b, zie hieronder) |

**Tafel en afhaal** (CCV_6b). Een tafel staat tot het afrekenen op "nog niet betaald" en kreeg daarna
altijd "mollie". Nu volgt hij de betaling: bitcoin blijft "bitcoin", een pin via een aanbieder met een eigen
kenmerk krijgt diens betaalwijze ("ccv"), en pin via Mollie en QR blijven "mollie". Een afhaalbestelling die
aan de balie op de terminal betaalt houdt zijn betaalwijze (bijvoorbeeld "cod"), bij CCV net als bij
Mollie: daar beslist de betaling, niet de bestelling, en hij leest als betaald.

**Koppelingscontrole** (`core/services/integration_health.py`). De controle keek naar de laatst gemeten
status van elke terminal; die bestaat alleen voor Mollie. Een bakkerij met alleen een CCV-terminal stond
daardoor op "stuk". Nu: CCV-terminal zonder CCV-sleutel is "stuk" met die reden; met sleutel
"niet-gemeten" (CCV heeft geen aanroep om terminals op te vragen, dus nooit groen zonder bewijs); een
bakkerij met Mollie-terminals wordt beoordeeld zoals voorheen. Nog steeds twee queries en geen aanroep naar
buiten.

**Mollie-kaart in de instellingen** toont alleen Mollie-terminals; een CCV-terminal krijgt zijn eigen blok
in CCV_7.

"ccv" is geen kassa-instrument dat de kassier handmatig kiest (`COUNTER_PAYMENT_METHODS`), geen keuze in de
backoffice (`BACKOFFICE_ORDER_PAYMENT_METHODS`) en geen webshopmethode (`VALID_PAYMENT_METHOD_CODES`); een
test bewaakt dat.

## De stekker

`payments/terminal_provider_ccv.py` (`CcvTerminalProvider`) is CCV's stekker in de stekkerdoos en haalt
dezelfde contracttest als Mollie. Hij vertaalt alleen; wat er met een uitspraak gebeurt staat boven de naad.

| CCV zegt | Uitspraak |
|---|---|
| `pending`, of een status die we niet kennen | open |
| `success` | betaald |
| `failed` | mislukt |
| `failed` met code `cancelled` | ingetrokken |
| `failed` met code `expired` | verlopen |
| `manualintervention` | mens moet kijken |

- **Sessie**: de client met de sleutel van de bakkerij; zonder sleutel `ImproperlyConfigured`, geen aanroep.
- **Versturen**: bedrag, terminalvelden, ons bestelnummer en onze idempotentiesleutel (venster 24 uur).
  Definitief of onzeker komt van de client; een bezette terminal is definitief en draagt `busy`.
- **Bezet navragen** kan CCV niet: `terminal_occupied` is altijd onwaar, "bezet" komt uit het antwoord op
  versturen.
- **Intrekken**: één poging, daarna opnieuw lezen. Alleen een gelezen status "ingetrokken" is bewijs
  (regel 5); dat CCV de intrekking toestaat zegt niets, want de terminal kan de betaling alsnog afmaken.
- **Verversen**: lezen en laten landen via `land_pos_verdict`; een leesfout verandert niets.
- Het notificatie-adres gaat mee in de opdracht; zie "Notificaties".

## Door de kassa getest

`kassa/tests_pin_ccv.py` laat een CCV-pin door de echte kassa-views lopen (`/api/pin/start/`,
`/api/pin/status/`, `/api/pin/cancel/`) met de echte stekker en client; alleen het transport is de
nagebootste CCV. De statuscheck is daar het enige kanaal.

| Wat | Bedrag | Dossiercase |
|---|---|---|
| gewone pin: betaald, bestelling afgerond met betaalwijze "ccv" | 20 | C1A |
| mislukt: niets geboekt, daarna kan er weer gepind worden | 5, 19 | C1E, Q1F |
| terminal bezet: nette melding, geen levende pin | 4 | |
| de kassa wacht tot de terminal klaar is, zonder eigen timer | 9 | R1A, R1B |
| de statuscheck vindt het geld zonder melding van CCV | 12, 13, 14 | |
| uitkomst onbekend: niet bevestigd, opzij, nooit betaald, kassa vrij | 8, 11 | |
| afbreken komt niet aan: opzij, de uitkomst landt alsnog | 15, 16 | F1B |
| afbreken komt aan: ingetrokken, niets geboekt | 17 | F1A |
| herhaald afbreken: één intrekpoging bij CCV | 17 | F1D |
| antwoord op starten kwijt: dezelfde sleutel herneemt dezelfde transactie | 20 | |
| CCV onbereikbaar bij de statuscheck: de pin blijft leven | 20 | Q1G |
| geen CCV-sleutel: geen aanroep, geen betaling | | |

Twee kleine aanpassingen boven de naad kwamen uit deze tests, beide voor elke aanbieder:
- Een stekker kan bij het versturen melden dat de terminal bezet is (`TerminalSubmitError.busy`); de kassier
  ziet dan de bestaande melding "nog bezig met de vorige betaling" in plaats van de algemene fout.
- Eén intrekpoging per pin: staat de poging al opzij, dan leest herhaald afbreken alleen nog de uitspraak en
  vraagt de aanbieder niet opnieuw om in te trekken (`stop_pos_payment`).

**"Opnieuw" na een start met onbekende uitkomst** (koude blik 22 nov 2026, voor elke aanbieder). Kwam het
antwoord op het starten niet aan, dan kan de betaling bij de aanbieder bestaan. De toonbank maakte bij
"Opnieuw" altijd een verse sleutel en dus een tweede bestelling; de eerste betaling was dan nergens meer
aan te koppelen en de klant kon dubbel betalen. Nu geldt: dezelfde sleutel is dezelfde poging.

- De start zegt het zelf: een foutantwoord van `/api/pin/start/` draagt `same_attempt`
  (`pos_attempt_unresolved` in `payments/services_terminal_intent.py`): waar als de poging met deze sleutel
  nog pending is en de aanbieder niet antwoordde (gereserveerd of onzeker).
- De kassa onthoudt het (`merkPinStartFout` in `static/js/kassa/pin_feedback.js`): bij `same_attempt`, en
  ook als er helemaal geen antwoord kwam, stuurt "Opnieuw" dezelfde sleutel (`pinSleutelVoorOpnieuw`). De
  server vindt dan dezelfde bestelling en herneemt dezelfde betaling bij de aanbieder.
- Na een bewezen afwijzing (bezette terminal, geweigerd) of een gewoon mislukte pin blijft het een verse
  sleutel, anders zou de kassier op een dode poging blijven hangen.
- Afhaal en tafel hebben dit niet nodig: daar is de bestelling dezelfde, en de server herneemt een
  onzekere poging op dezelfde bestelling al zelf.

## De kassa vindt een pin van elke aanbieder

De pinpaden van de kassa zochten een lopende pin op het Mollie-kenmerk. Ze gebruiken nu één filter,
`HAS_PROVIDER_REFERENCE_Q` (`payments/models.py`): een gevuld Mollie-kenmerk of een gevuld neutraal kenmerk.

| Plek | Soort | Wat er gebeurde |
|---|---|---|
| `kassa/views_pin_terminal.py` (`pin_status`) | neutraal | filter vervangen; een rij zonder kenmerk verdringt de lopende pin niet meer |
| `kassa/services/pin_sale.py` (annuleren, opzij zetten) | neutraal | filter vervangen |
| `kassa/services/tafel_betalen.py` (`cancel_pin_for_table`) | neutraal | filter vervangen; sloot een pin zonder Mollie-kenmerk eerst uit |
| `payments/services_terminal_intent.py` (zelfde sleutel opnieuw, onzekere poging zonder kenmerk) | neutraal | kent nu ook het neutrale kenmerk |
| `kassa/services/tafel_betalen.py` ("staat er nog een betaling open") | neutraal al | een pin telt mee via zijn intentie; ongewijzigd |
| `kassa/serializers.py`, `kassa/services/retour.py` (terugstorten via Mollie) | Mollie-eigen | ongewijzigd |
| `kassa/services/thanks.py`, `kassa/services/pickup.py` (QR-betaling) | Mollie-eigen | ongewijzigd |
| `payments/services_terminal.py` (open opdracht op de terminal, verlopen opdracht sluiten) | Mollie-eigen | ongewijzigd |

Het filter kost geen extra query; het querybudget en de vastgelegde Mollie-aanroepen zijn ongewijzigd.

## De kassa bij een niet bevestigde pin

De statuscheck (`qr_sale_state`) kent een vierde staat: `unconfirmed`. Die geldt als de laatste poging op
de bestelling een pin is waarvan de aanbieder de uitkomst zelf niet weet (`pos_needs_human_at`). Een nieuwe
poging daarna is weer leidend. De poging staat op dat moment aan de serverkant al opzij, dus de terminal en
de bestelling zijn vrij; de kassa annuleert niets, want het geld kan binnen zijn.

Wat de kassier ziet, met in alle drie de flows dezelfde tekst uit het plan:

- **Toonbank:** een eigen paneel met drie knoppen: opnieuw pinnen, contant, terug naar de verkoop. Het
  mandje blijft staan; de bestelling van de niet bevestigde pin blijft open tot de eigenaar hem afhandelt.
- **Afhaal:** de melding boven de gewone betaalknoppen van de bestelling. De kassa laat de poging los via
  het afhaal-eigen afbreekpunt, zodat een latere betaling de bestelling niet stil op afgehaald zet.
- **Tafel:** de melding in de voet van het tafelpaneel; de rekening blijft open.

Er is geen knop en geen aanroep waarmee de kassa zo'n pin op betaald zet: dat is van de eigenaar
(`payments/services_pin_unconfirmed.py`). Een test bewaakt dat de kassacode die dienst niet aanroept.

## De eigenaar handelt een niet bevestigde pin af

Onder Mijn dag staat voor de eigenaar "Pin niet bevestigd", met een teller in het menu
(`orders/views/pin_niet_bevestigd.py`, route `orders:pin_niet_bevestigd`). De lijst toont de eigen
betalingen, oudste eerst, met bestelling, bedrag, moment en terminal. Per betaling kiest hij "Het geld is
binnen" of "Afschrijven"; de bevestiging klapt onder de rij uit en pas die stap verstuurt iets. Het werk
doet de dienst (`confirm_unconfirmed_pin`, `write_off_unconfirmed_pin`), die rol, bakkerij en toestand zelf
nog een keer toetst. Dubbel versturen geeft een melding dat de betaling al is afgehandeld.

- Kassier, medewerker en bakker zien het menu-item niet en krijgen op de pagina een 403.
- De teller zit in de bestaande telling van de zijbalk (zelfde query, zestig seconden gecachet) en wordt na
  afhandelen meteen ververst.
- De lijst kost twee queries, ongeacht het aantal rijen (`unconfirmed_pin_rows`).
- De melding "Pinbetaling niet bevestigd" linkt naar deze lijst en is systeemgestuurd: hij is niet weg te
  klikken en sluit vanzelf zodra de betaling een uitkomst heeft of is afgehandeld.
- Systeemgestuurd wil zeggen: het soort melding staat in `SYSTEM_MANAGED_ALERT_TYPES`
  (`alerts/services.py`), dus ook "alles gelezen" laat hem staan.
- Formulier `orders/forms_pin_niet_bevestigd.py`, template `templates/orders/pin_niet_bevestigd.html`,
  menu-items in `templates/partials/_sidebar_pogingen.html`.

## Bonnen bewaren

Bij een einduitspraak (betaald, mislukt, ingetrokken, verlopen) bewaart de CCV-stekker wat CCV meegaf: de
klantbon, de winkelbon, de journaalbon, het e-journaal en de vier vlaggen (klantbon afdrukken, legitimatie
vragen, handtekening klant, handtekening winkel). Model `PinReceipt` (`payments/models_pin_receipt.py`),
dienst `payments/pin_receipts.py`.

- **Eén keer per betaling.** Eén insert die een bestaande bon met rust laat; er is geen lezing vooraf, dus
  de statuscheck kost er hooguit die ene query bij. Een antwoord zonder bontekst bewaart niets.
- **Alleen toevoegen.** Het model weigert wijzigen en verwijderen, en de database weigert elke UPDATE
  (trigger in migratie 0031), net als bij het pinlogboek. Bonnen verdwijnen alleen als de hele bakkerij
  wordt gewist.
- **Geld gaat voor de bon.** Mislukt het bewaren, dan landt de uitkomst gewoon; er komt een logregel zonder
  de tekst.
- **Privacy.** De bonnen bevatten een gemaskeerd kaartnummer. De tekst staat in geen log of foutmelding, en
  ook niet in de `repr` van `ReceiptData`.
- **Terugvinden.** Per betaling (`receipt_for_payment`) en de laatste per terminal
  (`latest_receipt_for_terminal`), altijd binnen de eigen bakkerij. Mollie heeft geen bonnen.

## De laatste pinbon in de kassa

De kassa vraagt de bon op van de laatste pin op de terminal van dit toestel
(`GET /api/pin/receipt/?kind=customer|merchant|journal`) en maakt een herdruk
(`POST /api/pin/receipt/reprint/`). Alleen een ingelogde kassier op een vertrouwd toestel van de eigen
bakkerij; views in `kassa/views_pin_receipt.py`, het werk in `payments/pin_receipts.py`.

- **De laatste pin, niet de laatste bon.** Heeft de laatste pin op deze terminal geen bon (afgebroken, of
  hij loopt nog), dan is het antwoord leeg. De kassa toont dan nooit de bon van de vorige klant.
- **Herdruk.** Dezelfde tekst met `DUPLICAAT` op regel 1. De bewaarde bon wijzigt niet. Elke herdruk komt
  in het activiteitenlog (`kassa_pinbon_herdruk`), zonder de tekst.
- **Na een geweigerde pin** is de klantbon op te vragen en te herdrukken; een winkelbon is er dan niet.
- De tekst komt ongewijzigd van de aanbieder; er is geen eigen bonopmaak.

## De pinbon op het scherm

Het verkoopscherm toont de bon in een venster met drie tabbladen (klantbon, winkelbon, journaalbon), in een
lettertype met vaste breedte en precies zoals de aanbieder hem aanlevert (`templates/kassa/_pinbon.html`,
`static/js/kassa/pinbon.js`, `static/css/kassa/pinbon.css`).

- **Direct na een pin op de terminal** opent het venster vanzelf als de aanbieder om een klantbon vraagt.
  Het heet dan "Pinbon" en is geen herdruk. Na "Pin zonder terminal" opent het niet: die verkoop heeft geen
  bon, en anders stond de bon van de vorige klant in beeld.
- **Later** vindt de kassier hem terug via de rustige link "Laatste pinbon" in het betaalpaneel. Dat is
  altijd een herdruk, met `DUPLICAAT` op regel 1.
- De link staat er alleen als de terminal van dit toestel van CCV is; het scherm krijgt daarvoor per
  terminal de aanbieder mee.
- Is er geen bon (afgebroken pin, nog nooit gepind), dan staat er één regel en loopt de verkoop gewoon door.
- De kassa kent nog geen bonprinter per toestel. De knop "Afdrukken" uit het anker komt er pas als dat
  begrip er is; tot dan staat de bon alleen op het scherm.

## Melding van de terminal en vragen voor de kassier

De statuscheck (`/api/pin/status/`) geeft drie velden extra mee; de bestaande velden en hun betekenis zijn
gelijk gebleven.

- `terminal_message` en `terminal_message_number`: de laatste melding van de terminal zolang de pin loopt
  (komt binnen via een notificatie, zie Notificaties). Platte tekst; de kassa toont hem als tekst, nooit
  als opmaak. Na de uitkomst leeg.
- `questions`: wat de kassier moet controleren, of leeg. Een vraag heeft een `key` (stabiel per betaling,
  zodat de kassa hem één keer toont) en drie vlaggen: `identification`, `customer_signature`,
  `merchant_signature`. De bon-API geeft dezelfde vragen mee, voor als dat ene antwoord verloren ging.

Bij Mollie zijn de velden leeg en kost het niets. Bij een aanbieder met bonnen kost het één lezing per
statuscheck: staat de bon er, dan is de uitkomst bekend en gaan de vragen mee.

**Aanname tot de simulatorproef (CCV_11):** de vlaggen komen mee met de uitkomst, niet terwijl de pin nog
loopt. Blijkt CCV ze eerder te sturen, dan moet de stekker ze tijdens het wachten doorgeven.

### In de kassa

`static/js/kassa/pin_feedback.js` is één hulpmodule voor de drie pinflows (toonbank, afhaal, tafel); elke
statuscheck gaat erdoorheen.

- **De melding** komt op de plek van "Wachten op de terminal..." in een vak "Op de pinautomaat". Alleen
  een hoger volgnummer vervangt hem, zodat een verlate oude melding de nieuwe niet overschrijft. Bij een
  nieuwe pin begint hij leeg. Zolang er geen melding is staat de oude regel er, dus bij Mollie verandert
  het scherm niet.
- **De popup** (legitimatie, handtekening of beide) verschijnt één keer per betaling, krijgt de focus en
  sluit alleen met de knop "Gezien, sluiten": geen tik op de achtergrond en geen Escape. De betaling loopt
  intussen door. De toonbank vraagt de vragen na de uitkomst ook bij de bon-API op.
- **Mislukt** krijgt aan de toonbank de kop "Niet betaald" boven de reden.

Uit de koude blik van 22 november 2026 hersteld: de kop "Niet betaald" staat alleen boven een echt
mislukte pin (niet boven "deze betaling is al voltooid", waar opnieuw pinnen dubbel betalen zou zijn); en
landt de uitkomst via een notificatie in plaats van de statuscheck, dan haalt de kassa de vragen één keer
bij de bon-API op (veld `receipts` in de statuscheck zegt dat deze pin bij een aanbieder met bonnen loopt).
De melding voor de eigenaar wordt gemaakt met het adres uit de urlconf van de backoffice, omdat hij meestal
op de kassa-host ontstaat.

Nog niet gebouwd, omdat er geen signaal voor is: de gele regel "de kaart zit nog in de pinautomaat" en de
reden van mislukken in gewone taal per oorzaak. Daarvoor moet de statuscheck de foutcode van de aanbieder
doorgeven en moet uit de simulatorproef blijken hoe CCV een kaart in de terminal meldt (CCV_11).

## Landen

`land_pos_verdict(payment, verdict, source=...)` in `payments/payment_landing.py` laat de uitspraak van een
aanbieder landen op de pinbetaling en haar bestelling. Het is het pad voor elke aanbieder op het neutrale
kenmerk; Mollie landt nog via `process_webhook`.

| Uitspraak | Wat er gebeurt |
|---|---|
| betaald | betaling op betaald met tijdstip, daarna `land_paid_on_order` (toonbankverkoop afgerond) |
| mislukt, ingetrokken, verlopen | betaling op die status, daarna `land_dead_on_order` |
| open, toegezegd | niets |
| mens moet kijken | de poging gaat opzij als "niet bevestigd"; zie hieronder |

Alleen een levende betaling (pending) verandert, met de rij op slot en de status geschreven via de deur van
het logboek (`mark_pin_attempt_paid`, `set_pin_attempt_status`). Betaald blijft betaald. Een opzijgezette
poging landt gewoon. Een dode betaling die later "betaald" krijgt wordt niet alsnog betaald maar gelogd als
`pos_verdict_ignored`: hetzelfde als het Mollie-pad nu doet, en een open punt in ADR-0020. De stap voor
terugkerende webshop-bestellingen uit `process_webhook` hoort niet bij een pin en zit hier niet in.

**Niet bevestigd.** Zegt de aanbieder dat hij de uitkomst zelf niet weet (bij CCV: `manualintervention`),
dan zet `mark_pin_attempt_needs_human` in één schrijfactie `Payment.pos_needs_human_at` en zet de poging
opzij. De status blijft pending: er is geen bewijs van betaald of dood, niets wordt als betaald geboekt, en
een late uitspraak landt alsnog (betaald rondt de bestelling af, mislukt maakt de poging dood). De bestelling
en de terminal zijn vrij voor een nieuwe pin. Een tweede melding verandert niets. In het logboek is het een
gewone overgang (op de terminal -> mens moet kijken), met daarna de vier eindtoestanden als toegestaan
vervolg. De kassier kan zo'n betaling niet op betaald zetten.

**Afhandelen door de eigenaar.** `payments/services_pin_unconfirmed.py` geeft de lijst
(`unconfirmed_pin_payments`, per bakkerij, oudste eerst) en twee acties: `confirm_unconfirmed_pin` (het geld
is binnen: betaald, de bestelling wordt afgerond) en `write_off_unconfirmed_pin` (er komt geen geld meer:
mislukt). Beide landen via `land_pos_verdict` met bron `owner` en een reden in het logboek, en schrijven het
activiteitenlog met de actor. De service zelf weigert iedereen die geen actieve eigenaar van deze bakkerij
is (kassier, bakker, medewerker, eigenaar van een andere bakkerij, niet ingelogd) en elke betaling die niet
(meer) niet bevestigd is. Een scherm is er nog niet (CCV_9), en de eigenaar krijgt nog geen melding (CCV_5).

**Gelijk aan Mollie.** `kassa/tests_pin_landen_gelijk.py` start voor toonbank, afhaal en tafel twee gelijke
pins via de echte kassadiensten, laat de ene landen via het Mollie-pad en de andere via `land_pos_verdict`,
en vergelijkt voor betaald, mislukt, ingetrokken en verlopen de eindstand: status van de bestelling,
betaalwijze, status en tijdstip van de betaling, tafel vrij of bezet, en de logboekregels. Eén verschil is
bewust en staat in de test: de toonbankverkoop draagt de betaalwijze van de aanbieder. De rood-proef (het
landen op de bestelling tijdelijk uitzetten) kleurt de test rood op alle drie de soorten.

## De client

`payments/ccv_client.py` is de enige plek die met CCV praat; `payments/ccv_wire.py` zegt wat een antwoord
betekent. De client beslist niets over geld en herhaalt nooit zelf.

- **Starten**: `POST /payment` met methode `terminal`, de terminalvelden in `details`, de sleutel van de
  bakkerij als Basic-auth en onze idempotentiesleutel in de kop `Idempotency-Reference` (CCV: hooguit 50
  tekens, 24 uur geldig). Met een notificatie-adres vraagt de client meldingen aan voor statuswijziging en
  terminalberichten.
- **Bedrag**: een getal met hooguit twee decimalen, zonder scheidingstekens. Nul, negatief, te groot of meer
  decimalen wordt geweigerd vóór er iets verstuurd is; afronden zou een ander bedrag afschrijven dan de
  kassa toont.
- **Lezen**: `GET /transaction/{referentie}` geeft status, faalcode, de bonnen (klant, winkel, journaal,
  e-journal) en de vlaggen voor legitimatie en handtekening. Een antwoord zonder status is geen uitspraak.
- **Intrekken**: `POST /cancel`. Toegestaan is nog geen bewijs dat de betaling dood is; daarna altijd lezen.
  Geweigerd heeft geen effect op de betaling.
- **Definitief of onzeker** (ADR-0020 regel 3), op één plek in `error_from_response`:

| Antwoord | Betekenis |
|---|---|
| 400, 401, 404 en andere 4xx | definitief: bewezen afgewezen |
| 408, 409, 425, 429 | onzeker: zegt alleen iets over het verkeer |
| 500 met `TERMINAL_ALREADY_IN_USE` | definitief, en de terminal is bezet |
| elke andere 5xx, geen antwoord, time-out (10 s) | onzeker: de opdracht kan de terminal bereikt hebben |
| 200 zonder referentie of zonder leesbare inhoud | onzeker |

De sleutel staat in geen foutmelding, logregel of weergave. De referentie wordt gecontroleerd voor hij in
een pad of parameter komt.

**Aannames tot de simulatorproef (CCV_11):**
- Het adres is het productie-adres van CCV, instelbaar met `CCV_API_BASE_URL`. De specificatie noemt
  daarnaast een testadres, de documentatie gebruikt het productie-adres met een testsleutel; welke van de
  twee bij onze TEST-sleutel hoort blijkt pas met die sleutel.
- Welke terminalvelden echt verplicht zijn is niet gedocumenteerd; we sturen terminal-id, protocol,
  omgeving en taal altijd, en managementsysteem-id, ip en poort alleen als ze gevuld zijn.
- Waar de bezet-melding in het foutantwoord staat is niet gedocumenteerd; we zoeken in het hele antwoord.
- Of en hoe intrekken bij een terminalbetaling werkt is niet gedocumenteerd.

## Opruimen en herstel

De kassa kan dicht zijn, de verbinding weg, een notificatie niet aangekomen. Dan haalt de opruimtaak
`check_pending_payments` (elke vijftien minuten) de uitkomst op. CCV heeft daar een eigen tak
(`payments/ccv_cleanup.py`, `refresh_pending_ccv_payments`); de tak van Mollie is ongewijzigd en een fout in
de ene houdt de andere niet tegen.

- Gekozen worden pins van CCV met een kenmerk, status pending, ouder dan de drempel van het commando;
  hooguit het maximum per ronde. Niet bevestigde betalingen komen achteraan, zodat ze een ronde nooit
  vullen ten koste van verse pins.
- Elke betaling wordt bij CCV gelezen met de sleutel van haar eigen bakkerij en landt via
  `land_pos_verdict` met bron `cleanup`.
- Een fout of geen antwoord verandert niets aan die betaling; de rest van de ronde loopt door. Deze tak
  verklaart nooit iets dood.
- Demo-bakkerijen en bakkerijen zonder CCV-sleutel worden overgeslagen, zonder foutregel per ronde.
- **Afgeschreven en toch betaald** (koude blik 22 nov 2026). Schreef de eigenaar een niet bevestigde pin
  af ("Niet binnen"), dan is de betaling dood en keek niemand er meer naar. De taak leest zulke pins nog
  zeven dagen na (`WRITTEN_OFF_WATCH`, `_watch_written_off`): alleen dode CCV-pins die niet bevestigd waren,
  nooit een bewezen mislukte. Zegt CCV "betaald", dan krijgt de eigenaar één keer de melding "Pinbetaling
  alsnog binnen"; de status blijft dood, er wordt niets stil op betaald gezet. Een notificatie
  `StatusChanged` op zo'n pin doet hetzelfde.

Dit dekt de dossiercases over onderbreking (Q1B, T1A) en een gesloten kassa (H2A): de poging staat op de
server, niet in de browser.

**Lang pending.** Zegt CCV na een kwartier nog steeds "pending", dan verklaren wij de pin niet zelf dood: hij
wordt niet bevestigd (opzij, status blijft pending, reden `pending_too_long` in het logboek). De terminal
geeft zelf op na 45 seconden zonder kaart of pincode en na 300 seconden bij een kaart die blijft zitten
(R1A, R1B, H1B); een kwartier is ruim voorbij elke gewone afloop. Korter dan een kwartier doet de taak
niets: de kassa heeft geen eigen korte timer. Komt het geld daarna alsnog, dan landt het gewoon.

**Wezen: niets lokaal doodmaken wat bij CCV nog leeft.** Wordt een bestelling anders afgehandeld terwijl er
nog een pin loopt (contant afgerekend, tafel geannuleerd, bestelling geannuleerd, verlaten bestelling
opgeruimd), dan sloot `cancel_orphan_pos_payments` die pin lokaal af. Bij Mollie klopt dat: een opdracht is
daar niet in te trekken en verloopt vanzelf. Bij CCV kan de klant op de terminal nog betalen. Daarom zegt
elke stekker nu zelf of een weespin lokaal dicht mag (`orphan_may_close_locally`, geëist door de
contracttest): Mollie ja, CCV nee. Een CCV-weespin gaat opzij en blijft pending; de statuscheck, een
notificatie of de opruimtaak laat de echte uitkomst landen. Er wordt op dat moment niet bij CCV ingetrokken,
omdat deze opruiming binnen een databasetransactie loopt en daar geen aanroep naar buiten hoort.

| Pad | Wat er met een CCV-pin gebeurt |
|---|---|
| bestelling geannuleerd (`OrderCancelService`), tafel geannuleerd, afhaal anders afgerekend | pin opzij, blijft leven |
| opruimtaak: pin op een geannuleerde of mislukte bestelling | pin opzij; de CCV-tak leest hem daarna uit |
| verlaten toonbankbestelling (`opschonen_verlaten_pin_orders`) | gevonden ongeacht de betaalwijze; bestelling geannuleerd, pin opzij. Een bestelling met een lopende, niet bevestigde pin slaat de taak over: die sluit alleen de eigenaar af |
| bestelling zonder betaling (pin gestart zonder sleutel) | opgeruimd |
| onzekere poging zonder kenmerk | venster van CCV (24 uur): daarbinnen opzij bij een volgende klant, daarna afgewezen |

Betaalt de klant daarna toch, dan blijft het niet stil: op een geannuleerde bestelling volgt de bestaande
melding "betaling ontvangen zonder actieve bestelling", en op een bestelling die al langs een andere weg
voldaan was de melding "mogelijk dubbel betaald".

Een onzekere poging zonder kenmerk volgt nog het oude gedrag en gaat lokaal dicht: zonder kenmerk staat de
aanbieder niet op de betaling. Dat is een bekende rest; de aanbieder bij het reserveren vastleggen lost het op.

Dossiercases in `kassa/tests_pin_ccv_herstel.py`: Q1G (terminal antwoordt niet, daarna kan er gewoon gepind
worden), H1B (kaart blijft zitten, na 300 seconden haalt de statuscheck de uitkomst op) en H2A (kassa dicht
tijdens de betaling: de poging staat er nog en er start geen tweede).

**Meldingen voor de eigenaar** (`payments/pin_alerts.py`, via het bestaande meldingskanaal):
- *Pinbetaling niet bevestigd*: zodra een pin niet bevestigd wordt, langs welke weg ook (statuscheck,
  notificatie, opruimtaak). Eén open melding per betaling; hij sluit vanzelf als de betaling alsnog een
  uitkomst krijgt of de eigenaar hem afhandelt.
- *Pinbetaling alsnog binnen*: de aanbieder meldt "betaald" op een betaling die hier al mislukt, ingetrokken
  of verlopen was. Het geld is binnen en de bestelling staat niet als betaald; er wordt niets geboekt, maar
  het blijft niet stil. Eén melding per betaling.
- *Mogelijk dubbel betaald*: een pin wordt betaald terwijl de andere betalingen van de bestelling het totaal
  al dekten.

Beide noemen bedrag en bestelnummer en linken naar de bestelling; geen kaart- of bongegevens. Een melding
die niet geschreven kan worden houdt het landen nooit tegen. De teksten zijn Nederlands, zoals de oudere
meldingen; per werktaal renderen (`event_code`) is werkvoorraad voor het vertaalwerk. De melding "niet
bevestigd" is voorlopig wegklikbaar, omdat het scherm om af te handelen er nog niet is (CCV_9).

## Notificaties

CCV meldt een statuswijziging en de berichten van de terminal met een notificatie. Die telt alleen als hij
aantoonbaar van CCV komt.

**Handtekening** (`payments/ccv_notifications.py`, `verify_notification`): ECDSA P-256 met SHA-256 over de
kale inhoud, gecontroleerd met de publieke sleutel die de kop `JWKkeyId` aanwijst. De sleutelset komt van
CCV (`CcvClient.get_notification_keys`, `GET /notifications/jwk`) en blijft een dag in de cache. Bij een
onbekend sleutel-id wordt de set één keer opnieuw opgehaald (sleutelwissel) en daarna vijf minuten niet,
zodat een stroom foute notificaties geen stroom aanroepen naar CCV wordt. Elke twijfel is "niet geldig":
ontbrekende kop, lege inhoud, onleesbare handtekening, een sleutel die geen EC P-256 is, of een sleutelset
die niet op te halen is. De functie gooit nooit een uitzondering en beslist niets over geld.

Aanname tot CCV_11: de vorm van de handtekening in de kop `Signature`. Daarom leest de controle twee vormen
(R en S aaneen, en DER), elk in gewone en url-veilige base64.

**Verwerken** (`handle_notification`): er wordt nooit gehandeld op wat de notificatie beweert.
- `StatusChanged`: de transactie wordt zelf bij CCV gelezen en die uitspraak landt via `land_pos_verdict`
  (bron `webhook`). Zegt de notificatie "gelukt" terwijl CCV nog "pending" zegt, dan verandert er niets.
- `TerminalMessageUpdate`: de tekst voor de kassier komt in `Payment.pos_terminal_message`, met het
  volgnummer in `pos_terminal_message_number`. Alleen een hoger nummer overschrijft, in één voorwaardelijke
  schrijfactie, zodat twee meldingen tegelijk het hoogste nummer laten staan. De tekst is invoer van buiten:
  stuurtekens gaan eruit, de lengte is begrensd op 255 tekens, en hij hoort als platte tekst getoond te
  worden (CCV_10).
- Een betaling die al betaald of dood is verandert niet en kost geen aanroep naar CCV. Een onbekend type of
  ontbrekende velden: er gebeurt niets.
- Is CCV bij het lezen onbereikbaar, dan verandert er niets en volgt een `CcvError`, zodat de ingang CCV kan
  laten weten dat het later opnieuw moet.

De betaling wordt gezocht op aanbieder "ccv" plus referentie (`find_notification_payment`), nooit op de
referentie alleen.

**De ingang** (`payments/views_ccv_notification.py`, route `/api/payments/ccv/notification/` op de
kassa-host): alleen HTTP. De volgorde is vast: inhoud ontleden, de betaling en haar bakkerij vinden, de
handtekening controleren met de sleutel van die bakkerij, en dan pas `handle_notification`. Geen sessie en
geen login; het bewijs is de handtekening, en er staat een snelheidsgrens op. Die grens (120 per
minuut) telt per bakkerij en afzender: CCV levert voor alle bakkerijen af vanaf dezelfde adressen, dus
met alleen het IP als sleutel zou een drukke zaak de notificaties van een andere laten weigeren.

| Wat er binnenkomt | Antwoord | Gevolg |
|---|---|---|
| geldige statuswijziging of terminalmelding | 200 | verwerkt |
| foute of ontbrekende handtekening, gewijzigde inhoud | 200 | niets, logregel `ccv_notification_bad_signature` |
| onbekende referentie, kapotte of lege inhoud | 200 | niets; hetzelfde antwoord, er lekt niet of de referentie bestaat |
| afgeleverd op de kassa van een andere bakkerij | 200 | niets, logregel `ccv_notification_wrong_host` |
| bakkerij zonder CCV-sleutel | 200 | niets |
| CCV onbereikbaar bij het zelf lezen van de status | 503 | niets; CCV herhaalt de notificatie |
| GET | 405 | |

**Het adres in de pinopdracht.** De stekker geeft bij het versturen het notificatie-adres mee op dezelfde
host als de webhook van de kassa (`notification_url_for`), en vraagt daarmee meldingen aan voor
statuswijziging en terminalberichten. Alleen bij https, want CCV levert alleen daar af; zonder adres is de
statuscheck het enige kanaal. De statuscheck blijft hoe dan ook het vangnet: komt een notificatie niet aan,
dan vindt de kassa de uitkomst zelf.

## De nagebootste CCV

Zonder TEST-sleutel bouwen we tegen `payments/ccv_fake.py`: een CCV die we zelf uit de openbare specificatie
en documentatie hebben nagebouwd. `FakeCcv` past als transport in de echte `CcvClient`, de test bestuurt de
klok, en productiecode importeert hem nooit (een test bewaakt dat). **Het is een aanname** tot de
simulatorproef (CCV_11) hem naast CCV's eigen simulator legt.

De bedragen van CCV's simulator, in hele euro's:

| Bedrag | Wat er gebeurt |
|---|---|
| 4 | starten faalt met "terminal bezet" (HTTP 500); de transactie bestaat als mislukt, code `rejected` |
| 5 | mislukt, code `processing_error` |
| 8 | uitkomst onbekend (`manualintervention`) |
| 9 / 10 / 11 | na tien seconden gelukt / mislukt / onbekend |
| 12 | gelukt, maar CCV meldt het niet; alleen de statuscheck ziet het |
| 13 / 14 | gelukt, zichtbaar na één / meerdere statuschecks |
| 15 / 16 | reageert niet op afbreken; na tien seconden gelukt / mislukt |
| 17 | na tien seconden gelukt, of mislukt (`cancelled`) als er is afgebroken |
| 18 | starten faalt met een invoerfout (HTTP 400); de transactie bestaat als mislukt |
| 19 | mislukt met een `terminalError` |
| elk ander bedrag | gelukt |

Daarnaast gedocumenteerd en nagebootst: dezelfde idempotentiesleutel geeft 24 uur lang dezelfde transactie
terug, en dezelfde sleutel met een ander bedrag is een invoerfout.

**Door ons ingevuld, te toetsen in CCV_11:**
- Starten geeft altijd `pending` terug; een directe uitkomst wordt bij de eerste statuscheck zichtbaar.
- Intrekken wordt geweigerd, behalve bij 15 en 16 (toegestaan zonder effect) en 17 (toegestaan, de betaling
  mislukt erdoor). De documentatie noemt intrekken bij een terminalbetaling niet.
- Een gelukte betaling draagt klantbon, winkelbon, journaalbon en e-journal. Een geweigerde draagt een
  klantbon die niet vanzelf wordt afgedrukt (dossiercase L1B), een afgebroken betaling geen klantbon (U1D),
  een onbekende uitkomst geen enkele bon.
- De bonteksten zijn zelfgemaakt en lijken bewust niet op een echte bon.
- De vertraagde mislukking (10, 16) krijgt code `processing_error`; de documentatie noemt geen code.

**Notificaties in de nabootsing.** Vraagt de client meldingen aan, dan legt `FakeCcv` ze klaar in
`pending_notifications()`: een terminalmelding bij het starten en bij de uitkomst (met oplopend
`messageOrderNumber`), en een statuswijziging met `newStatus` en `failureCode` in hoofdletters. Bedrag 12
meldt niets. Elke notificatie is ondertekend (ECDSA P-256 met SHA-256) met een sleutelpaar dat de nabootsing
bij elke start zelf maakt; de publieke sleutel staat in de nagebootste sleutelset (`/notifications/jwk`) en
de kop `JWKkeyId` wijst hem aan. Een gewijzigde inhoud of een andere sleutel valideert niet. De ingang die
notificaties ontvangt en controleert komt in CCV_4.

Ook ingevuld, te toetsen in CCV_11: de vorm van de handtekening in de kop `Signature` (base64 van R en S
aaneen, 64 bytes), dat de sleutelset zonder sleutel op te vragen is, welke terminalmeldingen er komen en
hun tekst, en dat een mislukte start (4, 18) niets meldt.

## De simulatorproef

De nabootsing is een aanname tot ze naast de echte simulator heeft gelegen. Dat doet
`manage.py ccv_simulator_proef --tenant <slug>` (CCV_11), zodra er een TEST-sleutel is.

- Per simulatorbedrag (de hele tabel plus één gewoon bedrag, of `--bedragen 5,9`) draait
  `payments/ccv_simulator_proef.py` dezelfde reeks tegen de echte CCV en tegen een verse nabootsing:
  starten, dezelfde sleutel nog een keer, bij 15, 16 en 17 een poging tot afbreken, en de status lezen tot er
  een uitkomst is (elke twee seconden, hooguit `--max-seconden`, standaard 90).
- Vergeleken worden: de uitkomst van het starten, eindstatus en foutcode, of de uitkomst vertraagd kwam, of
  hij uitbleef, wat afbreken deed, of dezelfde sleutel dezelfde transactie gaf, welke bonnen er zijn, de
  vlag voor de klantbon en of er een terminalfout bij zat. Duur en aantal statuschecks worden wel
  vastgelegd maar tellen niet als verschil.
- De uitvoer zegt per bedrag "gelijk" of "VERSCHIL" met het veld en beide waarden; `--uit pad.json` schrijft
  het hele rapport weg. Elk verschil gaat terug in de nabootsing en de stekker.
- Veilig: alleen met een testsleutel (`t_`), ook als `CCV_LIVE_KEYS_ALLOWED` aan staat; de sleutel is die
  van de genoemde bakkerij en komt in geen uitvoer of rapport; er wordt niets in de database geschreven.
- De terminal is `--terminal-id` (met `--management-system-id`), of anders de ene CCV-terminal van de
  bakkerij.

Niet gedekt door de proef, wel te bekijken in CCV_11: notificaties en hun handtekening (die komen binnen op
de ingang en vragen een bereikbaar https-adres), en de tekst van de bonnen.

## SoftPOS: Tap to Pay op de handheld (PLAN_KASSA_HANDHELD C17, 15 dec 2026)

De productowner, 15 dec 2026: "dat gaat straks via ccv en niet via pinvandaag". De klant tikt zijn kaart tegen de
handheld zelf (Sunmi L2s); de CCV SoftPOS-app op dat toestel doet de betaling. De bron is de documentatie
van CCV (vault `product/betalingen/tap-to-pay-via-ccv-softpos-kan-vanuit-een-webkassa-onderzoek-documentatie-23-nov.md`).
**Niet getest tegen CCV**: er is nog geen testsleutel, alleen tegen de nabootsing.

- **Terminal.** Een SoftPOS-installatie is een gewone CCV-rij in `MollieTerminal` met `softpos=True`
  (migratie `payments/0033`). Het terminal-ID is dat van de installatie op één toestel. Het toestel kiest hem
  als `selected_terminal`, net als een vaste terminal. De installatie zelf (`POST
  /softpos/terminal/{id}/install` en de deeplink `ccvsoftpos://installation`) is nog niet gebouwd; dat is een
  aparte stap.
- **Starten.** `CcvTerminalProvider.submit` ziet `softpos` en roept `CcvClient.start_softpos_payment` aan:
  `method: "softpos"` met alleen `details.terminalId`. Zonder `methodTransactionId` in het antwoord geeft dat
  een onzekere fout, want de betaling kan bestaan terwijl de app niet te openen is.
- **Deeplink.** `payments/services_ccv_softpos.py` maakt
  `ccvsoftpos://transaction?methodTransactionId=...&callback=...`. De callback is de terugkeerpagina
  `/softpos/terug/?order=<id>` op de host van de kassa. De link blijft 15 minuten in de cache op de
  betaling, zodat `pin_start` hem in hetzelfde verzoek aan de kassa meegeeft. De demo-app van de dev kit
  draait via `CCV_SOFTPOS_SCHEME=ccvsoftpos-demo`.
- **Uitkomst.** Alleen uit `GET /transaction` (`read`), net als bij een vaste terminal. Het `status=` in
  de terugkeer is een signaal en nooit bewijs.
- **Slot.** `CCV_SOFTPOS_ALLOWED` staat standaard uit. Dan weigert de stekker definitief en gaat er niets
  naar CCV, en de kassa toont geen knop. Open pas na de testgate: CCV-testsleutel, goedgekeurd toestel en
  ontwikkelaarsopties uit (tripwire in PLAN_KASSA_HANDHELD: de smooth-meting gebruikt draadloos debuggen).
- **Nabootsing.** `FakeCcv` neemt `method: softpos` aan en geeft `methodTransactionId` `NEPMTX-<referentie>`
  terug, bij het starten en bij het lezen. Dat laatste is een aanname.
- Tests: `payments/tests_services_ccv_softpos.py`.

## Waar de code leeft

| Onderdeel | Plek |
|---|---|
| Neutraal kenmerk | `payments/models.py` (`Payment.pos_provider`, `Payment.pos_reference`) |
| Stekker kiezen | `payments/terminal_providers.py` (`provider_for_payment`, `reference_of`) |
| Kenmerk vastleggen | `payments/services_terminal_intent.py` (`store_pos_submission`) |
| Terminal van CCV | `payments/models.py` (`MollieTerminal.provider`, `management_system_id`, `ip`, `port`) |
| Sleutel per bakkerij | `payments/models.py` (`TenantPaymentSettings.ccv_api_key`), `payments/services_ccv_settings.py`, `core/views_settings_ccv.py` |
| Stekker | `payments/terminal_provider_ccv.py` (`CcvTerminalProvider`, `ccv_verdict`) |
| Landen | `payments/payment_landing.py` (`land_pos_verdict`), `payments/pin_attempt_log.py` (`mark_pin_attempt_paid`) |
| Notificaties: handtekening en verwerken | `payments/ccv_notifications.py` (`verify_notification`, `handle_notification`) |
| Opruimtaak | `payments/ccv_cleanup.py`, aangeroepen door `check_pending_payments` |
| Meldingen voor de eigenaar | `payments/pin_alerts.py` |
| Notificatie-ingang | `payments/views_ccv_notification.py`, route in `kassa/urls.py` |
| Niet bevestigd afhandelen | `payments/services_pin_unconfirmed.py` |
| Client | `payments/ccv_client.py` (`CcvClient`, `client_for_tenant`) |
| Antwoord, transactie, fout | `payments/ccv_wire.py` (`CcvTransaction`, `CcvError`, `error_from_response`) |
| Nagebootste CCV (alleen tests) | `payments/ccv_fake.py` (`FakeCcv`, `SIMULATOR`) |
| Betaalwijze per aanbieder | `payments/terminal_providers.py` (`order_payment_method_for`), `kassa/services/pin_sale.py` |

## Testen

`manage.py test payments.tests_pos_neutral_reference` dekt de velden, de regels in de database, de
resolver met twee aanbieders en het vastleggen. `payments.tests_ccv_terminal_model` dekt de CCV-terminal, de
uniek-regel per aanbieder, de versleutelde sleutel en dat de Mollie-paden een CCV-terminal met rust laten.
`payments.tests_pos_order_payment_method` en `kassa.tests_pin_betaalwijze` dekken de betaalwijze.
`payments.tests_ccv_wire` en `payments.tests_ccv_client` dekken de client, zonder netwerk.
`payments.tests_ccv_fake` draait elk simulatorbedrag door de echte client.
`payments.tests_land_pos_verdict` dekt het landen per uitspraak.
`payments.tests_pin_needs_human` dekt de toestand "niet bevestigd".
`payments.tests_services_pin_unconfirmed` dekt het afhandelen en wie dat mag.
`payments.tests_terminal_provider_ccv` draait de contracttest en de stekker tegen de nagebootste CCV.
`kassa.tests_pin_neutraal_filter` dekt het vinden van een pin op het neutrale kenmerk.
`kassa.tests_pin_ccv` draait een CCV-pin door de echte kassa-views tegen de nagebootste CCV.
`payments.tests_ccv_notification_signature` dekt de handtekening en de sleutelset.
`payments.tests_ccv_notification_handling` dekt het verwerken van een notificatie.
`payments.tests_ccv_notification_view` dekt de ingang door de echte view, met de negatieve gevallen.
`payments.tests_check_pending_ccv` dekt de opruimtaak.
`payments.tests_ccv_simulator_proef` en `payments.tests_ccv_simulator_proef_commando` dekken de
simulatorproef: de waarneming per bedrag, het vergelijken en het veilig starten van het commando.
`payments.tests_pin_owner_alert` dekt de meldingen en de drempel van een kwartier.
`kassa.tests_pin_ccv_herstel` dekt weespins, verlaten bestellingen en de dossiercases over onderbreking.
`orders.tests_ccv_payment_properties` dekt de leeskant van een CCV-bestelling.
`kassa.tests_tafel_afhaal_betaalwijze_ccv` en `core.tests_integration_health_ccv` dekken tafel, afhaal,
koppelingscontrole en de Mollie-kaart.

## Publicatieveiligheid

Geen echte sleutels, terminalnummers of serienummers in git; tests gebruiken verzonnen kenmerken. Tekst uit
CCV's documentatie of specificatie staat niet in de repo: alleen veldnamen en een samenvatting in eigen
woorden, met de bron als URL (`https://api.psp.ccv.eu/api/v1/openapi`, `https://developer.myccv.eu`).

## Buiten scope

Terugbetalen via de terminal, terminals automatisch ontdekken en gesplitst betalen; zie het plan.
