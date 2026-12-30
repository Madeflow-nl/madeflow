# Magic-link login (webshop)

Klanten kunnen náást een wachtwoord inloggen via een **inloglink** in de mail:
e-mailadres invullen → link in de mail → klikken → ingelogd. De wachtwoord-login
blijft gewoon bestaan; magic-link is een extra route.

## Flow

1. Klant gaat naar `/account/inloglink/` (`shop-magic-link`), vult e-mailadres in.
2. `shop_magic_link_request` (`accounts/views/shop_auth.py`) valideert via
   `MagicLinkRequestForm` en roept `send_magic_link(tenant, email)`
   (`accounts/services/magic_link.py`).
3. Is er een **actief** `CustomerAccount` met dat e-mailadres binnen de tenant, dan
   gaat er een mail uit (`notifications/magic_link_login.html`) met een link
   `/{shop}/account/inloglink/<token>/`. Anders: stil niets.
4. Klant klikt de link → `magic_login` (`accounts/views/tokens.py`) valideert het
   token en logt in, redirect naar `shop-products`.

## Token

- Eigen, **kort-levend** token: `make_magic_login_token` →
  `signing.dumps({"uid": ..., "scope": "magic"})`, `MAGIC_LOGIN_MAX_AGE = 15 min`.
- Bewust los van het 48u-bestelherinnering-token (`make_shop_auto_login_token`,
  scope `"shop"`). Dat token + zijn `shop_auto_login`-view blijven ongewijzigd.
- Het is een *stateless signed token*: binnen het venster van 15 minuten herbruikbaar
  (niet single-use). Korter venster = kleiner misbruik-raam. Single-use is een
  mogelijke vervolgstap (nonce per account, vervalt na de eerste klik).

## Per-tenant toggle

- Veld `Tenant.magic_link_enabled` (`core/models/tenant.py`), `default=True`.
- Migratie `core/migrations/0057_tenant_magic_link_enabled.py`: voegt het veld toe en
  zet via `RunPython` **bestaande** tenants op `False` (hun login verandert niet zonder
  bewuste keuze). **Nieuwe** tenants na de migratie volgen de default `True`.
- Staat de toggle uit, dan geeft `/account/inloglink/` een 404 (de route bestaat niet
  voor die webshop) en hoort de knop niet op de login-pagina te staan.

## Geen account-enumeratie

- De aanvraag-view geeft **altijd** dezelfde "check je mail"-respons, of het
  e-mailadres nu bestaat of niet.
- De sent-pagina (`magic_link.html`) vertelt iedereen identiek wat te doen als er
  géén mail komt ("dan is je adres niet (meer) bekend, je kunt gewoon bestellen") -
  dit lost de "wachten op niks"-UX op zonder een mail te sturen (geen spam) en zonder
  per-adres te verschillen (geen enumeratie-lek). Bewust GEEN "maak een account"-mail
  naar onbekende adressen (spam-/enumeratie-risico): daar is sinds september 2026 een
  eigen, bewuste route voor, met Turnstile en een eigen ratelimit, zie
  `docs/features/account-aanmaken.md`. De sent-pagina wijst er nu naartoe
  ("Nog geen account? Maak er een aan."); de inloglink zelf blijft stil.
- De service stuurt alleen een mail bij een bekend actief account; bij onbekend/inactief
  gebeurt er niets (geen exception, geen zichtbaar verschil).
- Ratelimit `5/h` per IP op de POST.

## Mail / deliverability

- De mail loopt via `notifications.services.send_email`, dat `apply_tenant_mailgun_routing`
  toepast (DKIM/SPF per tenant). Geen aparte mailroute, dus de routing-regel is gedekt.

## Mail-ontwerp (`notifications/magic_link_login.html`)

- Warme, uitnodigende toon: kop "Hoi {voornaam}," + regel "Wat fijn dat je er weer bent!",
  daarna de actietekst en knop **"Inloggen en bestellen"**. De "niet aangevraagd"-regel
  staat rustig onder de CTA (`extra_content`-block).
- Opmaak spiegelt de datum/locatie-pagina (`order_landing`): klein vierkant **sfeerfoto**
  (68px) naast de begroeting, via een e-mail-veilige tabel. Foto = `brandkit.welcome_image`
  (fallback `about_image`), absolute https-URL via `_absolute_brand_image_url`; valt weg als
  de tenant er geen heeft.
- Footer-reden overschreven (`email_footer_reason`-block in `base_email.html`) naar
  "inloglink aangevraagd" i.p.v. de standaard "bestelling geplaatst".

## Tests

- `accounts/tests_services_magic_link.py`: bekend actief → mail met geldig 15-min-token;
  onbekend/inactief/andere-tenant → geen mail; migratie zet bestaande tenants uit, nieuwe aan.
- `accounts/tests_magic_link_view.py`: bekend/onbekend zelfde respons (anti-enumeratie);
  toggle uit → 404; geldige link logt in; ongeldig/inactief → geen sessie.

## Webshop-UI (10b)

- `shop/account/login.html`: onder "Wachtwoord vergeten?" staat de knop "Maak een account
  aan" naar `shop-signup`, gescheiden door een dunne lijn. Die knop staat er in beide
  standen van de schakelaar. Als `magic_link_enabled` is de inloglink primair
  (e-mail + "Stuur me een inloglink"), met wachtwoord onder een `<details>`-uitklap
  ("Liever met wachtwoord?"). Toggle uit = klassiek wachtwoord-scherm, ongewijzigd.
  De view `shop_login` geeft `magic_link_enabled` mee aan alle render-paden.
- Sent-state (`magic_link.html`) gebruikt het groene "geslaagd"-vinkje
  (`.status-icon.success` uit `_status.css`) + kop "Kijk in je mailbox".
- Visueel afgestemd via mockup `docs/mockups/magic_link_login.html` (WebKit-render,
  goedgekeurd). Live render tegen de feature-tenant = deploy-gate (ADR-0005).

## Nog open

- Single-use token (nonce per account, vervalt na eerste klik) als vervolg op het
  kort-levende 15-min-token.
