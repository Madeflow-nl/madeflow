# Actiecodes in de webshop

**Status:** live sinds v2.113.0 (14 okt 2026); deeplink, maximum en "Ook per post" sinds
v2.115.0 (15 okt 2026). Achter de tenant-vlag `promo_codes_enabled`, standaard uit; aan bij
Graanwinkel De Halm (WELKOMSTCODE) en Korenschoof (BROODJECADEAU, via de deeplink). Plannen:
`docs/plans/PLAN_ACTIECODES.md` en `docs/plans/archive/PLAN_CADEAU_DEEPLINK.md`. Mockup:
`docs/mockups/actiecode_checkout_voorstel.html`. Live zetten: runbook
`docs/runbooks/actiecode-aanmaken.md`.

## Wat het is

Een bakkerij maakt zelf een actiecode aan: "vanaf € X krijg je product Y cadeau, geldig t/m
datum Z". De klant vult de code in bij het afrekenen en ziet direct een gratis regel van
€ 0,00 in het mandje. Eén gedeelde code voor veel klanten, elk e-mailadres één keer.

Eerste actie: **GRAANBROEDERS5** bij Graanwinkel De Halm, vanaf € 50, 5 kg Tarwebloem
Graanbroeders (product 3368, normaal € 13,25), t/m 30 november 2026.

## Besluiten (13 okt 2026)

- **Gratis product eerst, korting later.** Een gratis regel van € 0 werkt al overal goed
  (factuur, btw, pakbon, voorraad, retour), net als bij "broodje als cadeautje". Korting in
  euro, procent of sats kwam in een eigen plan (17 nov 2026, zie "Korting" hieronder).
- **Drempel (1a):** de som incl. btw van de betaalde productregels, zonder verzendregel.
- **Verzendsoort (2a):** de gratis zak telt mee voor de verzendsoort. 5 kg past nooit door
  de brievenbus, dus het wordt een pakket. Voor het verzendbedrag telt de regel € 0.
- **De bakker beheert het zelf** in de backoffice: toevoegen, wijzigen, aan/uit, teller
  "Gebruikt: n x" (met een maximum: "Gebruikt: n van N", zie Deeplink).
- **Nieuwsbrief wacht (5a):** de oktober-nieuwsbrief van Graanwinkel De Halm gaat pas uit als
  de code live werkt.
- **Eigen app `promotions`** (niet in `gifts`): een cadeaurecht is persoonlijk, eenmalig,
  90 dagen en alleen afhalen; een actiecode is gedeeld en werkt ook per post.

## Datamodel

- `PromoCode`: tenant, `code` (hoofdletters en cijfers, 3-32 tekens, uniek per tenant),
  `reward_product` (van dezelfde tenant), `min_amount_incl`, `starts_at`/`ends_at`,
  `is_active` (standaard uit). Spaties en streepjes vallen bij opslaan weg en kleine letters
  worden hoofdletters; andere leestekens worden geweigerd.
- `PromoRedemption`: één verzilvering = één order + de gratis orderregel + het genormaliseerde
  e-mailadres. Uniek per (code, e-mailadres): de database is het vangnet voor "één keer per
  e-mailadres", ook bij twee bestellingen tegelijk. Die regel telt alleen verzilveringen
  zonder `released_at`. Bij de controle telt een `+tag` niet als ander adres (`naam+1@` is
  `naam@`, `promo_already_used`); het opgeslagen adres blijft zoals ingevuld en punten tellen
  wel (dat verschilt per provider). Twee tegelijk met zo'n alias vangt de rijlock op de code.
- Annuleren (elk pad via `OrderStatusService.transition`: klant past aan na Mollie, verloopjob,
  bakker) zet `released_at`: de code is weer vrij voor dat adres, de rij blijft als historie,
  "Gebruikt: n x" telt hem niet meer (`promo_released` in het activiteitenlog). Een mislukte
  betaling (`failed`) geeft niets vrij, want die kan nog alsnog betaald worden. Koude blik
  13 okt 2026 (vondst B).

## Quote (alleen lezen)

`promotions/services/quote.py`: `build_promo_quote` zegt voor een mandje-bedrag welke state
geldt, zonder iets te verbruiken. Volgorde: onbekend (ook: vlag uit, uitgezet, buiten het
venster) → op (cadeauproduct inactief/gearchiveerd, of niets meer vrij onder de voorraadmuur: dezelfde
`bulk_stock_layers` als de order) → onder drempel → toegepast. Twee queries (code met
product, prijs). Met een maximum (`max_uses`) komt er na "onbekend" één COUNT bij: bereikt =
state "op" met de tekst "Deze actie is op." (`PROMO_MAX_REACHED`; vrijgegeven verzilveringen
tellen niet). Bij elke bekende code geeft de quote `allows_post` mee. De quote kijkt bewust nooit naar e-mailadressen: anders kon iedereen met de
nieuwsbriefcode nagaan wie er met de code besteld heeft (koude blik 13 okt 2026, D). "Al
gebruikt" (state 6) meldt pas het plaatsen van de order. De productnaam volgt de factuur: "{naam} ({variant})".

## Verzilveren (in de ordertransactie)

`promotions/services/redemption.py`, aangeroepen vanuit `create_order` (kwarg `promo`):

- Vóór de capaciteitscheck beslist `promo_for_order` of het cadeau er echt bij komt: de
  mandregels worden geprijsd met dezelfde functie als de orderregels. Alleen boven de drempel
  telt het cadeau mee voor beschikbaarheid, capaciteit, voorraad en verzendsoort; onder de
  drempel strandt een order nooit op het cadeau (koude blik 13 okt, C). Een actiecode met een
  boeking wordt geweigerd ("Een actiecode kan niet bij een boeking.").
- Als cadeau kan geen boeking en geen hoofdproduct dat alleen via varianten te bestellen is
  (model en formulier, dezelfde regel als `create_order`).
- Boven de drempel telt het cadeau mee net als het cadeaubroodje. Een tekort op het cadeauproduct geeft de tekst van state 7, niet de
  generieke capaciteitsmelding (`promo_capacity_guard`).
- Na het schrijven van de betaalde regels: lock op de code (`select_for_update`), opnieuw
  geldigheid en e-mail toetsen, drempel uit de geschreven regels. Onder de drempel: geen
  regel en geen fout. Erboven: gratis regel via `price_gift_unit` (aantal 1, € 0, echt
  btw-tarief) + `PromoRedemption` + `log_activity("promo_redeemed")`.
- Dit gebeurt vóór de verzendregel, zodat de zak meetelt voor de verzendsoort (pakket).
- Het minimumbedrag van de bakkerij blijft gelden (anders dan bij een cadeau), behalve bij een
  bestelling met alleen het actiecode-cadeau (zie Deeplink).
- Een actiecode samen met een cadeaucode wordt geweigerd.
- Race: twee orders tegelijk met hetzelfde adres geven precies één verzilvering
  (PostgreSQL-test `promotions/tests_services_redemption_concurrency.py`).

## Na het bestellen: zelfde grendels als een cadeau

Een order met een actiecode valt onder het cadeaubeleid (`gifts/services/order_policy.py`,
`order_has_gift` en `gift_line_ids` kennen ook `PromoRedemption`): de klant wijzigt de regels
niet zelf, de bakkerij en de kassa laten de gratis regel staan (zelfde aantal, € 0, niet weg),
geen splitsen, geen vaste bestelling ervan, en "Bestel opnieuw" neemt het cadeau niet mee.
Koude blik 13 okt 2026 (vondst A); tests `promotions/tests_order_lock.py`. Koopt de klant het
cadeauproduct ook zelf, dan staan er twee regels van dat product; dat mag (bewust geen
`GIFT_NO_EXTRA` voor actiecodes: bij Graanwinkel De Halm is meel kopen het hele idee).

## Checkout-API

- `POST /api/orders/` kent het veld `promo_code` (optioneel, max 40 tekens invoer). De
  serializer normaliseert en weigert: een ongeldig formaat (tekst state 5), samen met een
  vaste bestelling ("Een actiecode kan niet bij een vaste bestelling.") of samen met een
  cadeaucode ("Je kunt een actiecode niet samen met een cadeaucode gebruiken."), als
  veldfout `promo_code`.
- `place_webshop_order` roept `prepare_webshop_promo` aan (dezelfde regels als vangnet, plus
  onbekend/al gebruikt/op) en geeft `promo=` door aan `create_order`. Een weigering is een
  400 met `{"error": "<tekst state 5, 6 of 7>"}`; er wordt dan geen order opgeslagen.
- "Al gebruikt" kijkt naar het e-mailadres van de checkout (`customer_email`, genormaliseerd).

## Quote-endpoint

`POST /api/promo/quote/` (publiek, `AllowAny`, geen sessie-ingang): body `code`, `lines`
(product-id, aantal, optioneel `selected_option_ids` en `has_custom_text`, max 100; leeg mag
voor de deeplink, subtotaal 0); een meegestuurd `email`
wordt genegeerd. Antwoord: `status`, `message`, `code`, `product_id`, `product`, `image`,
`normal_price`, `threshold`, `shortfall`, `allows_post` (`null` bij een onbekende code). Het subtotaal
rekent elke regel zoals het plaatsen, met opties en tekst-toeslag
(`promotions/services/quote_basket.py`: `_calculate_line_snapshot` met de basisprijs uit de
prefetch, één query per regel met opties), zodat procentkorting en drempel in quote en order
gelijk zijn (koude blik 17 nov, 2e ronde). De tekst zelf gaat niet mee. Ratelimit
30/min per IP (`key="ip"`, het echte IP achter Cloudflare/Caddy, zoals de andere
webshop-endpoints); bij overschrijding 403 (projectbreed gedrag van `block=True`).

## Verzendquote

`POST /api/verzendquote/` kent het optionele veld `gratis_lines` (hooguit 1 regel): de
cadeauzak telt mee voor de verzendsoort (aantal en gewicht), nooit voor het subtotaal of de
gratis-verzenddrempel. Zo toont de checkout hetzelfde als wat `create_order` rekent
(`post_verzendproduct` ziet de regel van € 0 ook alleen als gewicht).

## Checkout-frontend

- Veld "Actiecode" + "Toepassen" onder de mandregels in de samenvatting en in de mobiele
  lade (`templates/webshop/checkout/_promo.html`), alleen als `promo_field_visible`
  (vlag aan en een code die nu geldt; anders staat het veld niet in de HTML).
  Tot 1000 px is de samenvatting weg; dan staat het veld ook in blok 3 Betalen
  (`_pay_section.html`, scope `pay`), even breed als de knop eronder (15 okt 2026).
- Foto van de cadeauregel: `reward_image_url()`; een variant zonder eigen foto toont
  die van het hoofdproduct, net als de orderlijst.
- `static/js/webshop/checkout-promo-state.js`: gedeelde store `$store.promo`. Quote bij
  Toepassen (ook met Enter, zonder het formulier te versturen) en, zolang er een code
  staat, bij een mandjewijziging (debounce 400 ms). De cadeauregel komt alleen uit
  het serverantwoord. Tijdens een quote wacht de bestelknop.
- In de order gaat `promo_code` alleen mee bij "toegepast" of "onder drempel"; een
  onbekende code valt weg, "al gebruikt" en "op" blijven staan met hun melding.
- Bij "toegepast" stuurt de verzendquote de cadeauzak mee als `gratis_lines`.
- Render-check 13 okt 2026 (WebKit, 1200 en 390 px): states 2, 3, 4, 5 en de lade.

## Beheer (backoffice)

Instellingen → Webshop → **Actiecodes**, alleen zichtbaar en bereikbaar met de vlag aan en
alleen voor de eigenaar (zelfde rol als de andere instellingen). Per code: code, wat de klant
krijgt (actieve producten van de eigen bakkerij, ook varianten), vanaf-bedrag incl. btw,
geldig van/tot en met (hele kalenderdagen), aan/uit, maximaal aantal keer, "Ook per post", de
teller "Gebruikt: n x" (of "n van N") en de link om te delen (zie Deeplink).
Aanmaken, wijzigen, aan/uit en verwijderen loggen allemaal (`promo_code_*`). Verwijderen kan
alleen zolang de code niet gebruikt is; daarna alleen uitzetten. Regels in
`promotions/services/admin.py`, de view (`promotions/views_settings.py`) is alleen HTTP.

**Soort korting** (17 nov 2026). "Wat krijgt de klant" is een keuze: gratis product, korting in
euro, in procent of in sats (bij betalen met bitcoin). Alleen het veld van die soort staat aan
(Alpine schakelt mee; de andere velden zijn uit en worden niet verstuurd). `PromoCodeForm` eist
het eigen veld en leegt de rest, het model bewaakt hetzelfde (twee lagen). Zonder soort in de
POST blijft het een cadeaucode. De lijst toont "€ 2,10 korting", "5% korting" of "2100 sats
korting (bitcoin)" (`discount_label`); het log bevat soort en bedrag. Een sats-code opslaan
zonder bitcoin of BTCPay-koppeling mag, met een waarschuwing (`sats_warning`); inwisselen faalt
dan fail-closed; het formulier toont die waarschuwing ook bij het sats-veld. Een kortingscode
krijgt in de tab geen deeplink om te delen. Opent een klant toch `?code=KORTING`, dan legt de
link geen cadeau in het mandje: zie "Deeplink" (koude blik 17 nov, 2e ronde).
Backofficeteksten blijven NL, zoals de rest van deze tab.

## Read-side

De gratis regel is een gewone orderregel van € 0,00 (aantal 1, echt btw-tarief). Getoetst in
`promotions/tests_readside.py` en met een render-check (13 okt 2026) van factuur-PDF en pakbon:
factuur (regel staat erop, totaal ongewijzigd), pakbon (regel blijft, alleen verzendregels van
0 vallen weg), bevestigingsmail (regel € 0,00), dagomzet (telt niets extra), herroeping (0
terug voor het cadeau), retour "alles terug" (het cadeau hoeft niet terug).

**Actiekorting op documenten** (`promotions/services/readside.py`, COMMIT_10). De korting zit al
in de regeltotalen, dus lezers die regels optellen hebben geen eigen kortingslogica:

| Lezer | Leest | Uitkomst |
|---|---|---|
| Factuursnapshot (`invoice_service`) | `total_price`/`total_tax` | som regels = `order.total`, btw per tarief uit `pricing.vat` |
| Factuur-pdf | snapshot | per gekorte regel de notitie "Actiekorting CODE: - € x incl. btw" (`promo_code`/`promo_discount` in de snapshot, alleen weergave); ook op de verzamelfactuur (`promo_product_cell`, classic en flow) |
| Creditnota volledig/deels | snapshot `line_total` naar rato | nooit meer terug dan de gekorte regel; de creditregel draagt het gecrediteerde kortingsdeel (`credit_promo_fields`, naar rato via `share_of`, de laatste krijgt het restant) en toont dezelfde notitie |
| Retour "alles terug", dagomzet | regeltotalen | gelijk aan `order.total` |
| Pakbon, quickview, orderlijst | `display_total_incl_vat` | gekort regeltotaal |
| Bevestigingsmail | `promo_discount_summary` | regel "Waarvan actiekorting CODE (2100 sats)  - €1,87" onder de btw |
| Bevestigingspagina | `promo_discount_summary` | regel "Actiekorting CODE: - € 1,87" onder de producten |

Een vrijgegeven verzilvering (geannuleerde order) toont niets meer. Teksten: batch AK10T001.
De stukprijs blijft de catalogusprijs; de toelichting is bewust geen eigen (negatieve) regel, die
zou als tweede aftrek lezen. Let op: `render_invoice_pdf` gebruikt de classic-renderer
(`orders/pdf/invoice_reportlab.py`); de flow-renderer kreeg dezelfde notitie.

## Wat de klant ziet (states)

1. Geen actieve code bij de bakkerij: het veld staat er niet.
2. Leeg veld.
3. Toegepast en drempel gehaald: regel "{product}, cadeau € 0,00" met label Cadeau en
   doorgestreepte normale prijs; bevestiging "{CODE} toegepast: {product} cadeau".
4. Toegepast, onder de drempel (goud, niet rood): "Nog € {verschil} tot je gratis {product}.
   Vanaf € {drempel} krijg je hem cadeau." De regel verschijnt vanzelf zodra de drempel
   gehaald is.
5. Onbekend, verlopen of uitgezet: "Deze code kennen we niet of hij is verlopen." Eén tekst,
   geen onderscheid, zodat raden niets oplevert.
6. Al gebruikt met dit e-mailadres: "Deze code heb je al eens gebruikt." Alleen bij het
   plaatsen van de order (de bestelling wordt dan geweigerd, besluit van de productowner 13 okt, 1a).
7. Product op: "Helaas, het cadeau is op. De actie is voorbij."

Bij het plaatsen van de order: onder de drempel gaat de order door zonder cadeau; bij state
5, 6 of 7 weigert de checkout met die tekst en wordt niets opgeslagen.

De teksten hierboven zijn de NL-bron. De server meldt ze in de taal van het request
(batch 49T020, `docs/features/meertaligheid.md`); bedragen in de notatie van die taal, zonder
",00" bij hele euro's. Code en productnaam blijven letterlijk; statussen en HTTP-codes zijn in
elke taal gelijk.

## Deeplink: één link en het cadeau ligt klaar

Plan `docs/plans/PLAN_CADEAU_DEEPLINK.md` (15 okt 2026), mockup
`docs/plans/archive/cadeau_deeplink_mockups/`. De bakker deelt `https://<winkeldomein>/?code=X` (mail,
WhatsApp, nieuwsbrief). Wie erop klikt ziet een banner, het cadeau ligt al in het mandje en de
code is ingevuld. Geen aanmelding en geen bevestigmail vooraf (anders dan het cadeaubroodje).

Besluiten van de productowner (15 okt 2026):

- **Gewone actiecode (1a).** Een actiecode "vanaf € 0" met het broodje als cadeau; de link met
  kopieerknop staat bij de code in de backoffice. Geen apart soort "cadeaulink".
- **Alleen het cadeau mag (2a).** De klant bestelt met alleen het cadeau en rekent € 0 af.
- **Broodje eruit = niets verbruikt (3a).** Haalt de klant het cadeau uit het mandje, dan
  blijft de code in de banner met "Zet het broodje terug"; zonder cadeau gaat de code niet mee
  met de bestelling.
- **Maximaal aantal keer** per code (`max_uses`, leeg = onbeperkt). Telt verzilveringen zonder
  `released_at`. Bereikt: link en checkout melden "Deze actie is op."
- **Ook per post** per code (`allows_post`, standaard aan zodat bestaande codes blijven werken).
  Aan: het cadeau mag per post, de klant betaalt de verzending. Uit: alleen afhalen.
- **Minimumbedrag vrijgesteld** bij een bestelling met alleen het actiecode-cadeau (zelfde
  patroon als het cadeaubroodje).

Regels, elk in twee lagen (serializer + `promotions/services/`): alleen een actiecode-cadeau
mag zonder regels en zonder betaalwijze (€ 0); maximum bereikt = geweigerd (onder de lock op de
code); post bij een code zonder "Ook per post" = geweigerd.

Banner-states (UI-anker, mockup akkoord 15 okt):

- geldig: "Je hebt een broodje cadeau gekregen" + "Het ligt al in je mandje. Kies een
  ophaaldag en bestel voor € 0. Code X is ingevuld.";
- broodje eruit: "Je cadeaubroodje ligt niet in je mandje" + "De code blijft bewaard. Zonder
  broodje gebruik je hem niet, dus je kunt hem later nog gebruiken." + "Zet het broodje terug";
- voorbij, uit of onbekend: "Deze actie is voorbij. Je kunt gewoon verder winkelen." + "Sluiten";
- op: "Deze actie is op. Je kunt gewoon verder winkelen." + "Sluiten";
- al gebruikt met dit e-mailadres: de bestaande melding bij het plaatsen (state 6);
- cadeau op voor die dag: de bestaande melding (state 7).

Ingang (`promotions/services/link.py`): `/?code=X`, `/assortiment/?code=X` en
`/bestellen/start/?code=X` lezen de code via `PromoLinkForm` (genormaliseerd; ongeldige tekens,
te kort of te lang = geen code, geen fout) en bewaren hem in de sessie (`promo_link`, met de
tenant erbij) vóór elke doorstuur. Zo overleeft hij "Eerst de dag vragen" (Tripwire 15 okt) en
de voordeur `/` op het winkeldomein, die met een code naar het assortiment gaat in plaats van
naar de website. Het assortiment geeft de code één keer af via
`json_script` (`promo-link-code`) en wist hem dan uit de sessie; daarna houdt de browser hem
vast. Vlag uit = geen code. De server doet bij het openen geen quote.

Assortiment (`static/js/webshop/promo-link.js`, store `promoLink`): leest de code uit
`json_script`, haalt `?code=` uit de adresbalk en bewaart code, "eruit" en "gesloten" in
sessionStorage (`promo_link`) van dit tabblad. Eén quote per pagina met een lege mand. Alleen
"toegepast" legt het cadeau als vaste regel in zijbalk en lade (`_promo_cart_line.html`, vorm
van het cadeaubroodje; mand en telling tellen hem mee); banner `_promo_link_notice.html`. Titel
is "Je hebt een cadeau gekregen", "eruit" zegt "cadeau" in plaats van "broodje" (een actie
kan ook meel geven). Een code met een drempel toont "Code X is ingevuld"
met de quotetekst, zonder cadeau in het mandje. Een kortingscode (`kind` euro, procent of sats
in de quote, ook bij "op") is nooit een cadeau: geen mandregel en geen "Bestel gratis"; de
banner (state `klaar`) zegt "Code X is ingevuld", met alleen de drempel- of bitcoinzin van de
server. De checkout zet de code in het codeveld zonder de link-quote (lege mand, geen
betaalmethode) en quote opnieuw met de echte mand. Offline of ratelimit: niets tonen, code
bewaard. JS-tests `tests-browser/unit/promo-link.spec.js`; render-check 15 okt (390/1280).

Checkout (`static/js/webshop/checkout-promo-cadeau.js`, mixin op `checkout()` en
`mobileCartDrawer()`): met het cadeau in het mandje zet de checkout de code in het gewone
actiecodeveld (`$store.promo`) met de quote van de link, zodat samenvatting, lade en
verzendquote de cadeauregel tonen en `promo_code` meegaat. Alleen het cadeau: geen
terugsturen naar de winkel, en bij afhalen geen betaalkeuze, "Je hoeft niets te betalen" en
de knop "Bestel gratis" (`promoGiftFree`). Bezorgen/post staat alleen open met "Ook per post"
(`promoLinkPost`); dan gewone betaalstap voor de verzending. Code weghalen in het veld = cadeau
eruit; met een lege mand terug naar het assortiment (`/assortiment/?browse=1`, waar de banner
staat). Een code met een drempel komt ook ingevuld in het codeveld; het gewone codeveld rekent
dan met de producten. Ligt het cadeau van een code zonder "Ook per post" in het mandje, dan
valt de keuze bezorgen weg, ook met eigen producten (`promoPickupOnly`). Weigeringen onder
`promo_code` tonen als "Actiecode: ..." (koude blik 15 okt). Na een geplaatste bestelling wist de checkout
de link-code uit het tabblad. Tests `tests-browser/unit/checkout-promo-cadeau.spec.js`; E2E
lokaal 15 okt: bestelling € 0, processing, betaalwijze leeg, cadeauregel € 0.

Backoffice: bij elke actiecode staat "Link om te delen" (`https://<winkeldomein>/?code=CODE`,
domein uit `tenant.get_shop_domain()`, dus `bestellen.<domein>` bij module-hosting en anders het
staging-domein) met "Kopieer link" (`navigator.clipboard`, zonder klembord wordt de link
geselecteerd). Render-check 15 okt.

Dagkeuze (besluit van de productowner 15 okt, 1a): het cadeau in het mandje telt mee als product voor de
kalender (`cart-availability.js`, `promoGift`), in de datumbalk, de checkout en de
landingspagina. De landingspagina krijgt daarvoor de code al (`json_script`, banner, en
opnieuw dagen ophalen zodra de quote binnen is). Zo zijn alleen dagen kiesbaar waarop het
cadeau gebakken wordt en nog vrij is. Bannertitel: "Je hebt een cadeau gekregen" (productowner 15 okt).

Regels van de code zelf (`promo_rule_errors`, buitendeur én `prepare_webshop_promo`): bezorgen
of post met een code zonder "Ook per post" geeft "Deze actie geldt alleen bij afhalen."
(`PROMO_PICKUP_ONLY`, ook onder de drempel); maximum bereikt geeft "Deze actie is op.". Het
diepe vangnet zit in `redeem_promo_into_order`, onder de rijlock op de code: post-regel en
maximum opnieuw (alleen als het cadeau er echt bij komt), zodat de laatste plek naar precies
één order gaat (PostgreSQL-test in `promotions/tests_services_redemption_concurrency.py`). Een
geannuleerde order geeft zijn plek vrij. Met "Ook per post" en alleen het cadeau betaalt de
klant alleen de verzending, met de gewone betaalstap.

Alleen het cadeau (`promotions/services/checkout.py`): een bestelling zonder eigen regels mag
met een code die bestaat en vanaf € 0 geldt (`promo_only_errors`; anders "Voeg minstens één
product toe." of state 5). Bij afhalen is er geen betaalwijze: een meegestuurde betaalwijze valt
weg (`free_promo_only_data`), de checkout lost alleen prijscategorie en locatie op, en binnen de
ordertransactie gaat de order van € 0 direct naar processing met bevestigingsmail
(`settle_free_promo_only`, anders 409 en terugrollen). `create_order` stelt de lege-mandcheck
uit tot na `promo_for_order`: zonder verzilverd cadeau blijft de mand leeg en weigert hij
(fail-closed); gaat de drempel omhoog tussen voorcontrole en lock, dan weigert
`redeem_promo_into_order` een order zonder regels. Alleen het cadeau kan alleen bij afhalen of
bezorgen, nooit als recept per mail of toonbankverkoop (koude blik 15 okt). Het minimumbedrag
geldt niet bij alleen het cadeau; met eigen regels wel.

Beheer: het formulier heeft "Maximaal aantal keer" (leeg = onbeperkt, minstens 1; ook een
check-constraint in de database) en "Ook per post (de klant betaalt de verzending)", standaard
aan bij een nieuwe code. De lijst toont "Gebruikt: n van N" (of "Gebruikt: nx" zonder maximum,
label uit `PromoRow.used_label`, zodat djlint de tekst niet over regels breekt) en "Alleen
afhalen" als post uit staat. Beide velden komen mee in `changes` van
`promo_code_created`/`promo_code_updated`.

## Korting (euro, procent, sats bij bitcoin)

Plan: `docs/plans/PLAN_ACTIECODE_KORTING.md` (17 nov 2026). Eerste gebruik: `NODERUNNERS` bij
Bakkerij Korenschoof, 2100 sats korting bij betalen met bitcoin.

**Soorten** (`PromoCode.kind`, besluit 1): `product` (cadeau, bestaand en standaard), `eur`
(vast bedrag incl. btw, `discount_amount`), `pct` (percentage van de producten,
`discount_percentage`, meer dan 0 en hooguit 100), `sats` (vast aantal sats,
`discount_sats`). Elke soort vult precies zijn eigen veld; `reward_product` is alleen bij
`product` gevuld. Het model (`clean`) en de database (CheckConstraint
`promo_code_kind_fields`) bewaken dat allebei.

**Besluiten** (plan, 17 nov 2026):
1. Soort korting instelbaar per code.
2. Sats alleen bij betalen met bitcoin.
3. Euro en procent gelden voor elke betaalmethode.
4. Korting alleen over productregels, nooit over verzending (of de kleine-bestellingtoeslag), en
   nooit meer dan het productbedrag.
5. Uitsmeren en bevriezen per regel: geen negatieve regel, geen orderkorting. Zo rekenen
   dagomzet, factuursnapshot, creditnota, herroeping, retour, split en rapporten zonder eigen
   kortingslogica goed.
6. Verdeling naar rato over de productregels via `pricing.vat.allocate_pro_rata`; btw per
   regel daarna afgeleid. Afronden alleen in `pricing/`.
7. Eén keer per e-mailadres (dezelfde `PromoRedemption`-grendel).
8. Een order met actiekorting is niet door de klant te wijzigen (zoals bij een cadeau);
   backoffice-wijzigen laat de bevroren korting op ongewijzigde regels staan.
9. Een sats-order betaalt alleen met bitcoin: opnieuw betalen biedt alleen bitcoin, de kassa
   weigert contant en pin.
10. Koers via het BTCPay rates-endpoint van de eigen store, per tenant 60 s gecachet. Geen koers
    = geen sats-korting (fail-closed, geen reservekoers).
11. Een retour onder de drempel laat de korting staan.
12. Een ander aantal op een gekorte regel (balie of backoffice) houdt de korting per stuk, naar
    rato van het nieuwe aantal; alleen een andere stukprijs (echt herprijzen) laat het
    kortingsdeel vervallen (productowner, 17 nov "1a").

**Bevriezen in het regeltotaal.** De korting gaat in `total_price`/`total_tax` van de
productregels; `unit_price`/`unit_price_incl` blijven de catalogusprijs. `OrderLine.save()` leidt
`total_price` alleen af als hij leeg is, dus het gekorte regeltotaal blijft staan. Het deel van de
korting per regel staat in `OrderLine.promo_discount` (incl. btw, alleen weergave);
`display_total_incl_vat` is stukprijs x aantal min `promo_discount`, zodat pakbon, quickview,
orderlijst en kassa hetzelfde regeltotaal tonen. Geen deling door het aantal: € 1,87 over drie
broden kan zonder restcent en zonder gesplitste regel.

**Rekenen en verdelen** (`promotions/services/discount.py`). `discount_eur(promo, subtotaal,
koers)` geeft de korting in euro incl. btw: vast bedrag, `percentage_of` of `sats_to_eur`
(afronden alleen in `pricing/vat.py`, ROUND_HALF_UP), en nooit meer dan het productbedrag.
Sats zonder koers geeft de melding "Bitcoin-korting is nu niet beschikbaar, probeer het
later." `apply_discount_to_lines(order, bedrag)` lockt de regels en verdeelt naar rato van
het incl-regelbedrag over de kortbare regels (`is_discountable`: geen verzendproduct of
toeslag, geen regel van € 0). Incl-stand: nieuw incl = oud min deel, btw via
`vat_from_incl`, grondslag is de rest; het order-totaal daalt dan exact met de korting.
Excl-stand (zakelijk): de grondslag daalt met het excl-deel en de btw volgt via
`vat_on_excl` (hooguit een cent verschil per regel). De gewichten zijn in beide standen het
incl-regelbedrag, omdat de korting zelf een incl-bedrag is. De aanroeper doet daarna
`recalculate_totals`.

**Quote** (`promotions/services/quote_discount.py`). `build_promo_quote` takt na "onbekend" en
"maximum bereikt" af naar `build_discount_quote(tenant, promo, subtotaal, betaalmethode)`;
voorraad en cadeauprijs vallen weg, dus euro en procent kosten geen extra query. Volgorde:
onder drempel (`onder_drempel`, "Nog € x tot je korting met CODE. Die geldt vanaf € y.") →
sats zonder bitcoin (`andere_betaalmethode`, "Geldt bij betalen met bitcoin.", bedrag 0) →
sats zonder koers (`koers_onbekend`, bedrag 0) → `toegepast` ("CODE toegepast: € 1,87
korting", bij sats met "(2100 sats)"). `PromoQuote` krijgt `kind`, `discount_incl`,
`discount_sats` en `applies`. De quote-API (`POST /api/promo/quote/`) neemt optioneel
`payment_method` (een bekende methode, anders 400 zonder koersaanroep) en geeft `kind`,
`discount`, `discount_sats` en `applies` terug; bestaande velden blijven gelijk. De koers
wordt alleen gevraagd bij sats met bitcoin (60 s gecachet). Teksten: batch AK04T001.

**Plaatsen** (`promotions/services/redemption_discount.py`). `prepare_promo_redemption` slaat
bij een korting de cadeaustappen over en geeft een `PromoRedemptionInput` zonder product met
`kind`. Een sats-code zonder bitcoin telt niet mee: `None`, geen fout, onder en boven de
drempel, en `promo_rule_errors` slaat dan ook maximum en "alleen afhalen" over (koude blik
17 nov: de order mag er nooit op stranden). De webshop
(`prepare_webshop_promo`) geeft de gekozen betaalmethode mee; een kortingscode zonder
producten (alleen de code) wordt geweigerd ("Voeg minstens één product toe."). In `populate_order_lines` komt de
kortingsstap **na** de minimumcontrole (besluit van COMMIT_05): gratis-verzenddrempel en
minimumbedrag rekenen op het mandbedrag vóór korting, zoals de klant het in het mandje zag;
cadeaucodes blijven vóór de verzendregel. `redeem_discount_into_order` lockt de code, toetst
opnieuw (al gebruikt, maximum, "Ook per post", drempel), toetst sats op
`order.payment_method` (een handgemaakte POST met sats zonder bitcoin krijgt geen korting) en
haalt de koers op: het bedrag bij
het plaatsen is leidend. Daarna `apply_discount_to_lines`, de verzilvering met
`discount_incl`, `discount_sats`, `btc_eur_rate` en `log_activity("promo_redeemed")` met die
bedragen; de aanroeper telt de totalen opnieuw. Onder de drempel: geen korting, geen fout.
Annuleren geeft de code vrij zoals bij een cadeau (`release_promo_for_cancelled_order`).

**Verzilvering.** `PromoRedemption.order_line` is leeg bij een korting; `discount_incl` (0 bij
een cadeau), en bij sats `discount_sats` en `btc_eur_rate`, bevriezen wat er bij het plaatsen
gerekend is. De koers staat op 8 decimalen (`pricing.vat.btc_eur_rate`, ROUND_HALF_UP), al in
`eur_rate` en nog eens bij het verzilveren, zodat een lange kruiskoers van BTCPay past en
rekenen en bewaren dezelfde waarde gebruiken. Alleen de unique (code, e-mail) meldt "al
gebruikt"; een andere validatiefout blijft een fout (koude blik 17 nov). Borg: geen afronding
in de actiekortingmodules buiten `pricing/` (`pricing/tests_vat_borging.py`).

**Fail-closed.** Sats met bitcoin maar zonder koers: code geweigerd met melding, geen order.
Sats zonder bitcoin: geen korting, wel een order (de korting wordt nooit gegeven zonder bitcoin).

**Betalen na het plaatsen** (`promotions/services/policy.py`). `order_requires_bitcoin(order)`
is waar zolang de order een niet-vrijgegeven verzilvering met `discount_sats` (en korting > 0)
heeft, nog niet voldaan is (`pending` of `failed`) en er geen geslaagde bitcoinbetaling is (één
query, tenant-gescoped). Voorbij `pending` komt een order alleen via de activeringsguard:
betaald, of EUR 0 (`settle_zero_amount_order`). Een sats-order van EUR 0 is dus voldaan
zonder bitcoinbetaling, en een restbedrag na een upsell mag dan contant, pin of QR (koude blik
17 nov). Dan biedt "opnieuw betalen"
(`shop/views/status.py`, `_retry_methods`) alleen bitcoin, zonder de Mollie-terugval; een POST
met iDEAL of zonder methode krijgt een 400. Staat bitcoin dicht (gate), dan toont de pagina
"Betalen met bitcoin kan nu even niet" in plaats van een iDEAL-knop (batch AK06T001). De zin
"Je bestelling heeft een bitcoin-korting" staat er alleen bij een echte sats-korting
(`bitcoin_korting` uit `_retry_context`); een prijscategorie zonder Mollie krijgt alleen de
bitcoinknop (koude blik 17 nov). Aan de
kassa weigeren `record_counter_payment`, `record_counter_delta_payment` en
`record_counter_split_payment` contant en pin onder de orderlock; de bitcoin-kassaroute
(`start_bitcoin_for_pickup`) blijft open. Centrale grendel `refuse_non_bitcoin_payment`
(`SatsOrderBitcoinOnly`) staat vóór elk record in `PaymentService.create_payment` (elke
Mollie-betaling), `create_pos_payment` (elke terminalbetaling), de order-betaallink en vroeg
in `start_qr_for_pickup` en `start_pin_for_pickup` (koude blik 17 nov: de afhaal-QR en -pin
liepen er langs). Een nieuw niet-bitcoin-betaalpad hoort via een van die punten te lopen.
Is de bitcoinbetaling binnen, dan mag een restbedrag
na een upsell gewoon contant of met pin. `order_has_promo_discount(order)` (korting in de
regels, elke soort) is de grendel voor wijzigen en splitsen: naast `order_has_gift` in
`ensure_customer_lines_editable`, `OrderLineUpdateSerializer` en `_split_refusal`, zodat de
grendel niet stil openvalt als `order_has_gift` ooit alleen cadeaus telt (koude blik 17 nov,
2e ronde).

**Checkout** (`static/js/webshop/checkout-promo-state.js`, `templates/webshop/checkout/_promo.html`).
De quote krijgt de gekozen betaalmethode mee (`payment_method`, alleen als die er is). De store
leest `kind`, `discount`, `discount_sats` en `applies`: `discountAmount` is het serverbedrag,
en alleen als de server `applies` zegt; het totaal in samenvatting en lade (`totalAmount`,
`displayTotal`) is het mandbedrag min dat bedrag, de browser rekent zelf niets uit. In elk
actiecodeblok staat dan de regel "Actiekorting CODE" met "- € x,xx", bij sats met "(2100 sats,
bij betalen met bitcoin)" (batch AK08T001). Sats met een andere betaalmethode
(`andere_betaalmethode`): de code blijft staan (`held`), de regel is grijs zonder bedrag, de
melding "Geldt bij betalen met bitcoin." staat eronder en de code gaat niet mee in de order.
Ook onder de drempel gaat een sats-code alleen mee bij bitcoin (`payloadFields`).
Een wissel van betaalmethode vraagt bij een sats-code precies één nieuwe quote (volgnummer
tegen late antwoorden); bij euro, procent of een cadeau niet. Koers onbekend is een melding;
de code blijft staan maar gaat niet mee. JS-unit: `tests-browser/unit/checkout-promo-korting.spec.js`.

**Wijzigen en splitsen.** De klant kan een order met actiekorting niet zelf wijzigen en hij is
niet te splitsen: `order_has_gift` telt elke `PromoRedemption`, dus dezelfde grendel en uitleg
als bij een cadeau. In de backoffice (en de kassa-afhaalwijziging) stuurt de editor elke regel
mee met de catalogusprijs; een gekorte regel met hetzelfde aantal en dezelfde stukprijs blijft
bevroren (`keeps_frozen_discount`). Een ander aantal tegen dezelfde stukprijs houdt de korting
per stuk (besluit 12): `rescaled_line_discount` rekent het nieuwe deel met
`pricing.vat.rescale_line_discount` (gekort regeltotaal = bruto min oud deel x nieuw/oud,
half-up op centen; de korting is het verschil) en `freeze_rescaled_discount` zet totaal en btw.
Voorbeeld: 2 broden a € 5,45 met € 1,87 korting = € 9,03; een derde aan de balie maakt € 13,55
(€ 4,52 bijbetalen), één eraf maakt € 4,52 (€ 4,51 terug). Krijgt hij een andere stukprijs,
dan vervalt zijn kortingsdeel
(`drop_line_discount`: `promo_discount = 0`, log `promo_line_discount_dropped`), zonder
herverdeling over andere regels. Daarna zet `sync_redemption_discount` de `discount_incl` van
de verzilvering op de som van de resterende regelkortingen (ook als een gekorte regel weg is);
`promo_discount_summary` leest het bedrag uit de regels, en `order_requires_bitcoin` is onwaar
zodra er geen korting meer over is (koude blik 17 nov). Een product toevoegen dat al op een gekorte regel staat geeft
een nieuwe regel, geen samenvoeging.

**Backoffice-orderdetail** (`static/js/order-detail-korting.js`, koude blik 17 nov). De
regeldata krijgt `totalIncl` (`line_total_incl_vat`) en `promoDiscount`. Een gekorte regel met
hetzelfde aantal en dezelfde stukprijs als op de server toont zijn bevroren regeltotaal en
"Actiekorting -€0,94 (in het regeltotaal)"; Subtotaal, BTW en Totaal tellen die bevroren
bedragen op. Een ander aantal rekent het voorbeeld met de korting per stuk (zelfde formule als
de server); een andere stukprijs rekent weer aantal x stukprijs. Na opslaan volgen regel en
korting het serverantwoord (`promo_discount` in de regels van de edit-API). JS-unit: `tests-browser/unit/order-detail-korting.spec.js`.

## Kassa: codes en handmatige korting (PLAN_KASSA_ACTIECODES)

Status: live sinds v2.160.0 (20 nov 2026, op prod met v2.161.0); proef op de feature-server 19 en
20 nov. Besluiten
Productowner, 19 nov 2026. Mockup: `docs/mockups/kassa_actiecode_korting_2026-11-19.html`.

- **Twee tegels** naast "Diversen" in de kassa-productkiezer: **Code** (actiecode of waardebon
  intikken) en **Korting** (handmatig, euro of procent). Op Verkoop, Bestelling en Afhalen; niet
  in de backoffice-picker.
- **Zelfde regels als de webshop** voor een code: geldigheid, `max_uses`, drempel, `allows_post`,
  sats alleen bij bitcoin. Alle vier de soorten (`product`, `eur`, `pct`, `sats`). Verzilveren
  gebruikt dezelfde `PromoRedemption`, dus een waardebon is daarna ook in de webshop op.
- **E-mail optioneel aan de balie**: zonder e-mail telt alleen `max_uses`; met e-mail ook "één keer
  per e-mailadres". De webshop blijft altijd een e-mailadres vragen.
- **Handmatige korting**: euro of procent over de productregels (Diversen-regels tellen mee),
  nooit meer dan het productbedrag, verdeeld en bevroren per regel in `promo_discount` (zelfde
  rekenweg als besluit 4-6 hierboven). Vastgelegd in `ManualDiscount` (soort, waarde, bedrag, wie)
  en gelogd. Iedereen met kassatoegang (cashier en hoger) mag hem geven.
- **Eén korting per order**: een code of een handmatige korting, nooit allebei.
- **Afhalen**: alleen op een afhaal-order die nog niet betaald is en nog geen actiekorting heeft.
- **Offline**: handmatige korting werkt ook offline (de kassa rekent voor, de server rekent bij het
  boeken opnieuw); een code niet, want alleen de server weet of hij nog geldig is (fail-closed).
- **Server rekent**: de kassa stuurt alleen soort + getal of de code, nooit een kortingsbedrag.

**Gebouwd** (per commit bijgewerkt):
- Verzilveren zonder e-mail: `prepare_promo_redemption(..., email_optional=True)`; de unieke
  sleutel (code, e-mail) geldt alleen bij een gevuld adres, `promo_already_used` is onwaar
  zonder adres. Zonder vlag weigert een leeg adres (`ValueError`), de webshop blijft zo.
- Handmatige korting: `kassa/services/kassa_korting.py` (`check_handmatige_korting`,
  `handmatig_bedrag`, `apply_handmatige_korting`, `order_heeft_korting`) en het model
  `orders.ManualDiscount` (soort, waarde, `amount_incl`, `given_by`; CheckConstraints op soort,
  waarde > 0 en procent <= 100). Log `manual_discount`. Teksten aan de kassa zijn NL (de kassa
  gebruikt geen gettext). `ManualDiscount` staat in de telling van de tenant-scoping-gate;
  elke query erop (en op `PromoRedemption` bij de weergave) filtert op `tenant_id=order.tenant_id`.
- Code-tak: `prepare_kassa_korting(tenant, korting, payment_method=..., offline=...)` geeft een
  `KortingVoorOrder` (een `PromoRedemptionInput` voor `create_order(promo=...)`, of de
  handmatige korting); `apply_kassa_korting` past binnen dezelfde transactie de handmatige tak
  toe. Een code offline of leeg weigert; weigeringen van promotions komen met dezelfde tekst
  terug als `KortingError`. Code en handmatig samen kan niet: de kassa stuurt één `KassaKorting`.
- Verkooppaden: optioneel veld `korting` op `_ExtraBijOrderSerializer`
  (`kassa/serializers_korting.py::KassaKortingSerializer`, geen bedrag-veld) voor contant/pin
  (`checkout_counter_sale`, ook de offline-wachtrij), QR (`start_qr_sale`), pinterminal
  (`start_pin_sale`) en bitcoin (`start_bitcoin_sale`). QR en bitcoin lopen via
  `orders/services/counter_order.py::create_counter_order(promo=..., na_aanmaken=...)`, zodat de
  korting in dezelfde transactie als de order valt. Een pinterminal kan geen € 0,00: dan weigert
  de verkoop ("Reken af met contant"); QR en bitcoin ronden € 0,00 al af zonder betaaldienst.
- Bestelling-tab: `place_order_for_later(..., korting=...)`; een code bij een bekende klant
  telt "één keer per e-mailadres" op het adres van die klant als de kassa geen adres meestuurt.
- Code vooraf toetsen: `POST /api/korting/quote/` (kassa, rol cashier;
  `kassa/views_korting.py`, `kassa/services/kassa_korting_quote.py`). Zelfde statussen en teksten
  als de webshop-quote; Diversen-regels tellen mee in het mandbedrag; met e-mailadres ook de
  status `al_gebruikt`. Readonly, verbruikt niets.
- Afhalen: `POST /api/pickup/korting/` (`kassa/services/afhaal_korting.py`). Alleen op een
  afhaal-order zonder betaling (ook geen lopende) en zonder korting, onder een rijlock, met de
  dagomzet-correctie in dezelfde transactie. Een eur- of pct-code wordt verzilverd via
  `redeem_discount_into_order`; een cadeau- of sats-code kan niet op een afhaal-order. Daarna
  rekent de balie af met het nieuwe `expected_total`; een oud scherm wordt geweigerd.
- Kassa-UI (Verkoop): `static/js/kassa/korting.js` (mixin in `kassaVerkoop`), partials
  `templates/kassa/_korting_tegels.html` en `_korting_rijen.html` (in de gedeelde picker, alleen
  waar de ouder `kortingTegels` heeft), `_korting_modal.html` (modal "Korting geven" en blad
  "Actiecode of waardebon") en `_korting_regel.html` (groene mandregel met kruisje), stijl in
  `static/css/kassa/korting.css`. De kassa rekent voor in centen met half-naar-boven (zoals
  `pricing.vat.percentage_of`); `orderTotal` en `subtotalExcl` tellen de korting mee. Een
  verkoop met een code gaat nooit de offline-wachtrij in; de tegel Code is offline grijs.
  JS-unit: `tests-browser/unit/kassa-korting.spec.js`.
- Kassa-UI (Bestelling en Afhalen): Bestelling krijgt dezelfde mixin, tegels, modal en
  mandregel (opslag per scherm: `<cartStorageKey>_korting`). Afhalen: knoppen "Code" en
  "Korting € of %" onder "+ Extra artikelen" op een onbetaalde order;
  `static/js/kassa/afhaal_korting.js` hergebruikt de modal en past direct toe via
  `/api/pickup/korting/` (respons leidend, zoals edit-lines). De orderlijst levert
  `heeft_korting` (uit de vooraf geladen regels), zodat de knoppen daarna grijs blijven. De
  extra-artikelen-kiezer op Afhalen toont geen korting-tegels (`kortingTegels: false`).
- Read-side: `orders/services/korting_weergave.py::korting_op_order` (label "Korting 10%",
  "Korting" of "Actiekorting CODE", bedrag uit de regels) voor de kassabon
  (`receipt_email.html`: "Waarvan ... - € x"). De orderlijst levert `korting_bedrag` (uit de
  vooraf geladen regels) voor Geschiedenis. Dagomzet, kassatelling, factuursnapshot en retour
  rekenen vanzelf het gekorte bedrag (regeltotalen zijn al gekort). Webshop-mails en factuur
  tonen bij een handmatige korting alleen de gekorte regels, nog geen eigen label (dat vraagt
  een tekstbatch in vier talen; zie Tripwire T1 in het plan).
- Koude blik (19 nov 2026), hersteld:
  - Een mislukte toonbankbetaling (`failed`, alleen `fulfilment_type="counter"`) geeft de
    actiecode vrij (`order_status.py`); de kassa maakt bij een nieuwe poging een nieuwe order.
    QR en bitcoin toetsen de code niet opnieuw bij een herhaalde start met dezelfde key.
  - De kassa-quote rekent met de prijscategorie van het mandje en, bij Bestelling, met klant
    en account (`price_category`, `customer_id`), zoals de server bij het afrekenen.
  - `promotions.services.policy.order_has_promo_discount` telt ook `ManualDiscount`: een
    order met kassakorting is net zo min door de klant te wijzigen of te splitsen.
  - Afhalen: een code die geen korting geeft (onder de drempel) weigert met een melding en
    verbruikt niets; een gefactureerde order weigert ook aan de serverkant.
  - Sats-code aan de kassa: de quote vraagt met betaalmethode bitcoin; het mandje telt de
    korting alleen als de kassier bitcoin kiest.

## Buiten scope

- Persoonlijke of eenmalige codes per klant (dat doet de gifts-app).
- Codes bij een vaste bestelling, op zaal/tafel-orders en op een al betaalde afhaal-order.
- Een waardebon in delen besteden (restwaarde).
- Meerdere codes in één bestelling, of een cadeau en een actiecode samen.
- De gratis zak terugvorderen als de klant na een retour onder de drempel zakt.

## Geen korting naast een cadeaubon

Een bestelling waarin een cadeaubon verkocht wordt (regel met grootboekcode `tegoedbon`, bij een
bakkerij met cadeaubonnen aan) krijgt geen korting, ook geen actiecode: de bon is geld en moet
precies waard zijn wat ervoor betaald is. De kassa meldt dat de bon apart afgerekend moet worden.
Vangnet in `vouchers/services/sale_guard.py`, aangeroepen vanuit
`kassa/services/kassa_korting.py` en `promotions/services/redemption_discount.py`. Een actiecode
kan ook nooit dezelfde code hebben als een bon. Zie `docs/features/kassa-cadeaubon.md`.
