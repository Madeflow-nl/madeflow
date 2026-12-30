# Digitale download (gratis recept per mail)

**Status**: live v2.114.0 (15 okt 2026). Eerste gebruik: 12 receptbladen bij Graanwinkel De Halm (categorie
"Recepten"). Plan en commitplan gearchiveerd: `docs/plans/archive/PLAN_DIGITALE_DOWNLOADS.md`,
`docs/commitplan/archive/digitale_downloads/`.

**Aanzetten per product**: productformulier, kaart Instellingen, toggle "Digitaal product (pdf)" plus de pdf (max 7 MB). Aanzetten zet ook "Uitsluiten van productie" aan. Zonder pdf is het product niet te bestellen.

## Wat

Een bakker zet een pdf (recept, uitleg) als gratis product in de webshop. De klant legt het in het
mandje en bestelt; zo komen de klantgegevens binnen. Per recept krijgt de klant een eigen mail met
de pdf als bijlage.

## Waarom

Recepten weggeven via het mandje in plaats van via een losse link: de bakker weet wie ze heeft
(besluit van de productowner 6 okt 2026, bouwlijst J van de proefwinkel; uitgewerkt 14 okt 2026).

## Regels

- **Vlag en bestand**: `Product.is_digitaal` (default uit) en `Product.download_bestand` (pdf).
  Het bestand staat onder `tenants/<pk>/products/downloads/` met een volle 32-hex UUID als naam
  (`download_upload_path`), want `/media/` is zonder auth bereikbaar. De originele bestandsnaam
  komt niet in het pad en het pad gaat nooit naar de webshop.
- **Alleen gratis**: in deze fase heeft een digitaal product prijs 0.
- **Alleen recepten in het mandje**: geen bezorgen of ophalen, geen betalen; alleen je gegevens en
  de knop "Bestel gratis". De order krijgt `fulfilment_type="digital"`, geen factuur, geen
  bevestigingsmail, en staat meteen op afgerond met het label "Download".
  Ook bij "Eerst de dag vragen" (`webshop_dag_vooraf`) vraagt een recept geen dag: "In mandje"
  zet het er meteen in (`voordeur.js`) en "Afrekenen" gaat bij alleen recepten direct naar de
  checkout (`CartAvailability.alleenRecepten`, `date-picker.js`).
- **Gemengd mandje**: de bestelling loopt normaal (bezorgen/ophalen, betalen, factuur); het recept
  is een regel van 0 euro en telt niet mee voor verzendgewicht of brievenbus.
- **Een mail per recept**: per digitale orderregel een mail met die ene pdf als bijlage (Postmark
  max 10 MB per mail, upload max 7 MB). Alleen recepten: na het bestellen; gemengd: na betaling.
- **Idempotent**: `ReceptMail` legt elke verstuurde mail vast; per orderregel maar één mail van
  soort `bestelling` (database-constraint), ook als de betaal-webhook twee keer vuurt.
- **Max 1 per recept** in een mandje.
- **Daggrens tegen misbruik**: Turnstile plus max 10 gratis recept-bestellingen en "Mail opnieuw"
  samen per e-mailadres per dag, per tenant (telt `ReceptMail`).
- **Mail opnieuw**: een ingelogde klant kan bij Mijn bestellingen een recept opnieuw laten mailen.
- **Niet op**: productie, pakbon, MyParcel, kassa.

## Buiten scope

Betaalde downloads en e-books, een startdocument alleen tegen een e-mailadres, nieuwsbrief-opt-in
bij bestellen, digitale producten in de kassa, downloadlinks.

## Code

- Model: `products/models/product.py` (`is_digitaal`, `download_bestand`, `download_upload_path`),
  `orders/models/order.py` (`FULFILMENT_CHOICES` met `digital`), `orders/models/recept_mail.py`.
- Productformulier: `api/serializers/product_mgmt.py` (`is_digitaal`, `download_bestand`; weigert
  varianten), `core/validators.py` (`validate_download_pdf`: magic bytes `%PDF`, max 7 MB),
  `Product._normaliseer_digitaal` (vangnet: digitaal zet `exclude_from_production` op elk
  schrijfpad), `log_activity` `download_bestand_gewijzigd`. Niet in de kassa-picker
  (`orders/services/picker_query.py`).
- Backoffice: `Order.is_digital`, `Order.fulfilment_date` (digital = besteldag) en
  `location_display` ("Download"); orderlijst-venster telt de besteldag
  (`order_query_service.py`); geen afhaalkaart, geen "Klaar voor afhaal" (quickview,
  bulk-actie, statusbalk met drie stappen); "Wijze: Download (per mail)".
- Klantkant: Mijn bestellingen toont "Recepten: per mail", "Besteld op" en de besteldag
  (`account_orders_overview.py`, `order_classification.effective_fulfilment_date`); klantstatus
  "Gemaild" (`shop/services/klant_status.py`); de orders-tab van de klant telt de besteldag
  (`customers/services/customer_detail.py`). Opnieuw versturen van een bevestiging kan niet bij
  alleen recepten: er is geen eerdere bevestiging (`notifications/services/resend.py` weigert).
- Verzending: `orders/services/verzendquote.py` slaat digitale regels over in `verzendquote`
  (soort, gewicht, drempel) en `post_verzendproduct` (de echte order).
- Checkout: `orders/services/digitaal.py` (`digitaal_mandfout`, `digitaal_daggrensfout`,
  `digitaal_checkoutfout`), buitendeur `OrderCreateSerializer._validate_digitaal` (zet ook de
  betaalwijze leeg), vangnet `_block_digitaal` in `place_webshop_order`; geen betaalwijze-toets
  voor digital (`_checkout_resolution`). `create_order`: digital zonder betaalwijze, `is_seen`
  aan; een recept kost altijd 0 (`order_line_pricing._price_product_line`, ook met ingevulde
  prijs). Dag- en capaciteitscheck slaan digital vanzelf over (geen fulfilment-datum).
- Afhandeling: `rond_digitaal_af` (`orders/services/digitaal.py`, aangeroepen in
  `place_webshop_order`): pending naar processing met `skip_auto_invoice` en zonder
  bevestigingsmail (ook `should_send_processing_emails` zegt nee voor digital), dan meteen
  completed. Idempotent.
- Recept-mail: `orders/services/recept_mail.py` (`verstuur_recept_mails`: per digitale regel een
  `ReceptMail` + queue-mail `recept_download`, idempotent, alleen na verwerken, niet bij demo,
  `log_activity` `recept_gemaild`); renderer `notifications/email_queue/_renderers_recept.py`
  (onderwerp "Je recept: <naam>", bijlage `<productnaam>.pdf`, fail-closed); template
  `templates/emails/recept_download.html`. Haakjes: `rond_digitaal_af` (alleen recepten) en de
  processing-side-effect in `OrderStatusService` (gemengd, betaald of direct).
- Pakbon en productie: `drop_digitale_regels` (`orders/packing_slip_context.py`); productie via
  `exclude_from_production` (gezet door `Product._normaliseer_digitaal`). Orderlijst: kolom
  locatie "Download", datum = besteldag (`orders/views/order_list_api.py`).
- Bevestiging: `templates/webshop/confirmation.html` (alleen recepten: "Je recepten zijn
  verstuurd naar", geen tijdlijn of agenda; gemengd: regel "Je recepten komen in aparte mails",
  vlag `heeft_recepten` uit `shop/views/status.py`). Bevestigingsmail gemengd: partial
  `templates/emails/components/_recepten_per_mail.html` (vlag uit `order_lifecycle.py`).
- Mail opnieuw: knop per recept op de kaart in Mijn bestellingen
  (`shop/templates/shop/account/_order_card.html`, regels via `zet_recepten_op_de_kaarten`, één
  query), POST `account/recept/<regel>/opnieuw/` (`accounts/views/shop_recept.py`, login,
  ratelimit 20/u), service `mail_recept_opnieuw` (eigen regel, tenant, actief recept met pdf,
  daggrens; `ReceptMail` soort `opnieuw`, `log_activity` `recept_opnieuw_gemaild`). Melding via de
  bestaande toast (nu met `aria-live`).
- Webshop: catalogus toont een digitaal product met pdf ook zonder prijsrij, met prijs 0 en
  `is_digitaal` (`api/views/webshop_catalog.py`, `api/serializers/webshop_catalog.py`; de pdf
  gaat nooit mee). Kaart "Gratis" + "pdf om te printen", venster "Een pdf om te printen...",
  geen aantal; in het mandje maar één keer (plus uit), "Gratis, per mail"; balk "Gratis download"
  (`products-page.js`, `mand-verzending.js`, `_kaart.html`, `_detail_panel.html`,
  `_cart_sidebar.html`, `_sticky_bar.html`).
- Volgorde bij alleen recepten: eerst afgerond, dan de recept-mails; een mislukte queue wordt
  gelogd en blokkeert de bestelling niet (herstel via "Mail opnieuw").
- Checkout: `static/js/webshop/checkout-digitaal.js` (mixin op `checkout()` en de onderbalk):
  alleen recepten = `fulfilment_type` digital, geen stap bezorgen/afhalen, eigen gegevensblok
  (`templates/webshop/checkout/_gegevens_digitaal.html`), stap "2 Bestellen" met "Je hoeft niets
  te betalen", knop "Bestel gratis", geen betaalkeuze, geen adres in de payload. Gemengd: gewone
  checkout, recept als regel "Gratis, per mail".
- Bestel opnieuw: `shop/services/reorder.py` zet een recept gratis, één keer en met `is_digitaal`
  in het mandje (geen prijsrij nodig, zonder pdf valt het weg); de receptlink voor crawlers
  (`shop/views/homepage.py`, `product_detail`) vindt een recept met pdf ook zonder prijsrij.
- Minimumbedrag: geldt niet voor alleen recepten (`_enforce_minimum_order_amount` in
  `orders/services/order_create.py`); bij een gemengd mandje telt het gewoon.
- Vaste bestelling en splitsen: een recept kan niet in een vaste bestelling
  (`VASTE_BESTELLING_MELDING` in `digitaal_checkoutfout`, zelfde ophaling als de mandcheck); een levering van een vaste bestelling
  mailt geen recept, en een gesplitste order mailt alleen wat de oorspronkelijke order nog niet
  mailde (`verstuur_recept_mails`).
- Cadeau en actiecode: niet bij alleen recepten (`CADEAU_MELDING`); de codevelden zijn dan
  verborgen in de checkout (`_form.html`, `_sticky_bar.html`). Gemengd mag het wel.
- Pdf-grens: max 7 MB (`MAX_DOWNLOAD_BYTES` in `core/validators.py`), want Postmark telt de
  bijlage na base64; de renderer weigert een grotere pdf als dead-letter.
- Afhaalpunt-link: na de voorselectie (afhaalpunt of `?date=&location=`) zet `checkout.js` alleen
  recepten weer op digital; de onderbalk toont dan "Gratis download".
- Na de tweede koude blik: bij alleen recepten gaat een eerder toegepaste actiecode niet mee in
  de payload (`checkout.js`), en een gesplitste oorspronkelijke order mailt geen recept meer
  (`is_split_parent` in `verstuur_recept_mails`).
- Voorbeeld van het blad: bij het uploaden van de pdf maakt
  `products/services/download_voorbeeld.py` (`maak_download_voorbeeld`, met pypdfium2) een jpg
  van de bovenste helft van pagina 1, naast de pdf (`download-<uuid>-voorbeeld.jpg`, geen
  databaseveld). Mislukt het, dan heeft de mail geen voorbeeld; de upload gaat gewoon door.
  Een nieuwe pdf (of de pdf wissen) haalt de vorige pdf en zijn voorbeeld weg
  (`ruim_oude_download_op`, besluit van de productowner 15 okt 2026), behalve als een ander product hetzelfde
  bestand gebruikt. Gevolg: de downloadknop in eerder verstuurde mails werkt dan niet meer; de
  bijlage in die mails wel.
- Recept-mail (14 okt, op verzoek van de productowner; 15 okt gelijkgetrokken met de orderbevestiging):
  groene balk "Je recept staat klaar!", "Hoi <naam>," en kaarten met kopstrook. Kaart "Je recept"
  met productfoto, de naam (zonder ", recept"), de korte zin en een knop "Download het recept
  (pdf)" (directe link naar de onraadbare pdf-url op het winkeldomein), kaart "Zo ziet het blad eruit"
  met het voorbeeld, en de pdf nog steeds als bijlage (`_renderers_recept.py`, `templates/emails/recept_download.html`).
