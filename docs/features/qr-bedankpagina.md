# QR-bedankpagina (kassa #5)

## Wat

Na een geslaagde QR/iDEAL-betaling aan de kassa (toonbankverkoop of afhaal-QR) landt de
klant op een bedankpagina met een media-blok (bedank-filmpje of gif, fallback welkom-foto,
anders logo), een groen betaald-blok, het volledige bonnetje, bon-per-e-mail en optioneel
een review-knop. De pagina toont nooit klantgegevens.

## Waarom

Kassa-verbeteringen punt #5: de huidige `/betaald/`-landing is een kale statische kaart
zonder bedrag of bon. Dit is het gouden moment voor een bon per mail en een review.

## Webshop-bevestigingspagina (zelfde bedank-filmpje)

Hetzelfde geüploade `thanks_video` speelt ook **automatisch** af op de
webshop-bevestigingspagina (`/bevestiging/<token>/`), **~halve breedte gecentreerd, i.p.v. het
groene vinkje**; de confetti blíjft en valt eroverheen. Geen filmpje geüpload → het vinkje
(+confetti) blijft.

- `shop/views/status.py::confirmation` — haalt de media via `effective_thanks_media(tenant)`
  (COMMIT_2; gecachete brandkit → geen extra query) en geeft `thanks_video_url` /
  `thanks_image_url` / `thanks_poster_url` mee. **Webshop-semantiek**: alléén een echt geüpload
  `thanks_video` (mp4/webm/gif) vervangt het vinkje; de welkom-foto (die in de keten als
  terugval-image meekomt) doet dat hier NIET — `thanks_image_url` wordt geleegd als er geen
  `thanks_video` is. Dit verschilt bewust van de kassa-QR-pagina, die de welkom-foto wél als
  terugval toont.
- `templates/webshop/confirmation.html` — `<video>` (mp4/webm) of `<img>` (gif) i.p.v. het
  `status-icon success`-vinkje; de gedeelde autoplay-partial (COMMIT_1) wordt geïncludeerd; de
  `status-title` + bestelnummer blijven (a11y: betekenis niet alléén in de video).
- `static/webshop/css/pages/_status.css` — `.status-video` (webshop-stijl, ~55% gecentreerd,
  `@media print` verbergt 'm); de achtergrond voorkomt een zwart blok tijdens laden.
- `shop/tests_confirmation_video.py` — video/gif/geen-video + vinkje aan/uit + confetti-aanwezig
  + welkom-foto-alleen → vinkje + tenant-isolatie (geen video-lek).
- Backoffice-copy: `templates/settings/_tab_uitstraling.html` ("Bedankpagina's (webshop +
  kassa)"). Het model-`help_text` blijft ongewijzigd (geen migratie in deze commit).

> NB: de success-header is in een aparte commit (COMMIT_3b) verfraaid — CSS-only in `_status.css`:
> confetti **"Belicht papier"** (twee-tint per snipper + zachte schaduw + 3D-omklap, 20 snippers),
> een **ambachtelijk stempel-vinkje** (gekanteld, schaduw erachter, dikkere ronde check; de
> feestelijke pop alleen op de bevestiging — het vinkje-uiterlijk geldt óók op de
> order-tracking-success, die mutually-exclusive met warning/error is), en het filmpje kreeg
> **afgeronde hoeken + accent-rand** (`.status-video`). Reduced-motion verbergt de confetti + pop.
>
> NB2: COMMIT_3c trok de **hele status-icoon-set** in datzelfde stempel-design — de gedeelde vorm
> zit nu op de basis `.status-icon`, elke variant (success/warning/error + legacy failed) levert
> z'n kleur + lichte kanteling; geen pop bij warning/error. Geldt op alle webshop-status-pagina's
> (order-tracking, payment-failed/-abandoned, not-found). Tegelijk een **token-fix**: de webshop
> laadt `main.css` niet, dus `--green-light-bg`/`--red-light-bg` waren er ongedefinieerd
> (transparante bg) → nu de wél via `brandkit_css` geleverde `--color-success-light-bg` /
> `--color-error-light-bg` (subtiele 6-8% tenant-tint). `.k-paidbar`-achtige rest op `--red-light-bg`
> (regel ~557) blijft een los op-te-ruimen puntje.

## Waar leeft de code

Groeit per commit; dit is de stand na COMMIT_4.

### Bon-per-e-mail (COMMIT_4)

- `kassa/forms.py` - `ReceiptEmailForm(TenantForm)`: de buitendeur (ADR-0002
  laag 1). Dedicated tests in `kassa/tests_forms.py`.
- `kassa/services/thanks.py::mail_receipt(order, email)` - laag 2 (vangnet):
  BETAALD-GUARD (alleen bij een paid Payment; `send_receipt_email` zelf mailt
  altijd) + dedupe op `Order.receipt_email` (gevuld = al verstuurd, door de
  kassa-flow of een eerdere klik). LET OP: de async Mailgun-log
  (`EmailDeliveryLog`) is bewust NIET de dedupe-bron - die wordt pas door de
  webhook gevuld. Het veld wordt pas gezet na succesvol versturen.
- `kassa/views.py::qr_thanks` - GET+POST op de token-route; `@ratelimit`
  (ip, 5/m, POST); PRG zonder querystring (verzonden-staat volgt uit
  `Order.receipt_email`); invalid adres = re-render met inline fout.
- Template: mail-blok alleen bij state=paid; states leeg/fout/verstuurd.

### Read-side (COMMIT_3)

- `kassa/services/thanks.py` - `resolve_thanks_context(plain_token, tenant)`
  bepaalt de state (`paid` / `pending` / `pending_slow` / `failed` /
  `not_found`) en levert de volledige render-context (`ThanksContext`
  dataclass). Pending doet eenmalig een Mollie-check (patroon
  `payment_return`); de wachten-cap is een server-side tijdsdrempel
  (`PENDING_MAX_AGE`, 2 min) - geen user-input. Bon via
  `orders.services.receipt.build_receipt_context` (hergebruik, geen
  duplicaat); review-knop via `effective_review_url` (tripwire 1); media-keten
  thanks_video -> welcome_image -> logo, een gif schuift naar de img-tak.
- `kassa/views.py::qr_thanks` - dun: token-route -> service -> template
  (404-status bij not_found); tokenloze route -> kale fallback-kaart.
- `kassa/templates/kassa/qr_thanks.html` - alle states in een template
  (mockup panelen 2+3); video met `muted playsinline autoplay loop` + poster +
  `preload="auto"`; wachten ververst via `<meta http-equiv="refresh">`
  (Safari 14-veilig).
- **Autoplay-nudge** (`templates/partials/_video_autoplay.html`, gedeelde partial,
  onderaan de paid-body geïncludeerd): de HTML-attributen alleen zijn op iOS Safari
  niet genoeg - zeker na een redirect uit de bank-/Mollie-app verschijnt anders de
  poster + play-knop. De partial zet per `video[autoplay]` de property `muted=true`
  + `playsInline=true` en roept `.play()` aan; mislukt dat (bv. **iOS Low Power Mode**,
  die álle autoplay blokkeert - dat is de vloer, niet te fixen), dan slikt `.catch`
  de rejectie en blijft poster + tap-to-play staan: geen regressie, geen console-fout.
  Feature-detected en iOS 14 / Safari 14-veilig; geen bundle/Alpine. CSP-ok
  (`script-src 'unsafe-inline'`). Echte autoplay is alleen op een echt iOS-toestel te
  bewijzen, niet headless.
- **Grootte**: het filmpje (video-/img-tak) staat op `~halve breedte, gecentreerd`
  (`.k-media:not(.k-media--logo){max-width:55%;margin:0 auto}`); de logo-fallback
  houdt zijn eigen kleine maat.
- `kassa/tests_thanks.py` - 13 tests: states, media-keten, review-bronnen,
  afhaalregel, geen-PII-assertie, tenant-isolatie, `THANKS_QUERY_BUDGET` (12,
  gedocumenteerd plafond).

### Token-flow (COMMIT_2)

`Order.tracking_token` is een UUIDField met het plain token (de hash staat er
los naast); `Order.get_by_tracking_token(plain, tenant)` doet een directe,
tenant-scoped lookup. Beide QR-services (`kassa/services/checkout.py::
start_qr_sale` en `kassa/services/pickup.py::start_qr_for_pickup`) krijgen van
de view de redirect-BASIS (`/betaald/`) en maken die af tot
`/betaald/<token>/` vlak voor de Mollie-call. De idempotente herhaal-takken
hergebruiken de bestaande payment, waarvan de redirect-URL het token al bevat
(dubbelklik = zelfde URL). Route `betaald/<uuid:token>/` (`kassa/urls.py`)
wijst naar dezelfde `qr_thanks`-view; die negeert het token tot COMMIT_3. De
tokenloze `/betaald/` blijft bestaan als fallback voor in-flight QR's.

- `branding/models/brandkit.py` - `thanks_video` (FileField, upload naar
  `branding/thanks/`) en `review_url` (URLField). Migratie `branding/0030`.
- `branding/forms.py` - `UitstralingForm`: velden `thanks_video` (drie checks in
  `clean_thanks_video()`: extensie mp4/webm/gif, content-type video/* of image/gif,
  size-cap 10 MB), `clear_thanks_video` en `review_url`.
- `branding/services/brandkit.py` - `effective_review_url(tenant)`: de single source
  of truth voor de review-knop. Handmatig `BrandKit.review_url` wint; leeg veld valt
  terug op de Google Reviews-koppeling (`tenant.google_place_id` -> write-review-URL);
  anders geen knop. De settings-hint toont deze overlap; COMMIT_3 (read-side) MOET
  deze helper gebruiken, niet zelf de velden lezen.
- `branding/views_settings.py` - `UitstralingSettingsView.handle_post` bindt
  `request.FILES`, slaat beide velden op (clear-checkbox-patroon zoals hero/welkom-foto).
- `templates/settings/_tab_uitstraling.html` - card "Kassa bedankpagina" op de tab
  Uitstraling.
- Status: COMMIT_1 t/m 4 gebouwd en getest (2026-06-11); alle secties hierboven
  beschrijven de werkelijke code.

## Hoe testen

- `python manage.py test branding` - dedicated form-tests (valid + de drie
  video-checks + URL-validatie) in `branding/tests_forms.py`, view-gedrag in
  `branding/tests_integration.py`.
- Handmatig: Instellingen -> Uitstraling -> card "Kassa bedankpagina": mp4/webm/gif
  uploaden, reviewlink invullen, opslaan; verwijder-toggle wist het filmpje.

## Wat niet

- Geen webshop-knop op de bedankpagina (vooruitbestellen voor consumenten bestaat nog
  niet; bewuste keuze).
- Geen nieuwsbrief-opt-in bij de bon (geen nieuwsbrief-systeem; idee staat in de tracker).
- Geen video-transcoding of -compressie; we slaan op wat geüpload wordt (met size-cap).
