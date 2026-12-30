# TOTP-2FA (backoffice)

Tweestapsverificatie (TOTP) voor de backoffice-login, als tweede slot náást het
wachtwoord. Onderdeel van de P1 auth-hardening (audit-bevindingen A2 + #2).

## Status / opbouw
A2 splitst in drie commits:
- **A2-1 fundering** (COMMIT_06, `6bb3afe5`+`c1d3b67d`): `django-otp` + `otp_totp`-app +
  `TOTPDevice`-tabel. Inert — geen gedragswijziging.
- **A2-2 schermen** (COMMIT_07, dit document): enrollment (QR) + verify-pagina + logica.
  Nog **geen** afdwinging — de pagina's zijn direct via hun URL benaderbaar.
- **A2-3a herstelcodes** (COMMIT_08a, dit document): gehashte, eenmalige herstelcodes
  als telefoon-kwijt-vangnet.
- **A2-3b enforcement** (COMMIT_08b, dit document): `OTPMiddleware` +
  `TotpEnforcementMiddleware` dwingen in-scope staff naar 2FA.
- **A2b sessie + trusted-device** (COMMIT_09, dit document): sessieduur 14d expliciet +
  "vertrouw dit apparaat 30 dagen".

## Wat het doet (A2-2)
- **Inschrijven** — `/account/2fa/instellen/`: toont een server-gerenderde QR
  (segno, SVG data-URI) van de `TOTPDevice.config_url`. De gebruiker scant met een
  Authenticator-app (Google Authenticator, 1Password, …) en voert de 6-cijfercode in.
  Klopt de code → het device wordt `confirmed=True` en de sessie wordt als geverifieerd
  gemarkeerd (`django_otp.login`). `log_activity("totp_enrolled")`.
- **Verifiëren** — `/account/2fa/verifieren/`: één 6-cijferveld. Klopt de code tegen het
  bevestigde device → sessie geverifieerd.

## Herstelcodes (A2-3a)
- Bij geslaagde enrollment genereert `accounts.services.totp_recovery.generate_codes`
  **10 eenmalige codes** (vorm `a1b2c3d4-e5f6a7b8`, **64 bit** entropie). Ze worden **gehasht**
  opgeslagen (`make_password`, model `TotpRecoveryCode`) en **één keer** getoond
  (`templates/auth/totp_recovery_codes.html`, downloadbaar als `.txt` via een
  server-side data-URI — geen inline JS).
- Telefoon kwijt → `/account/2fa/herstelcode/` (`totp_recovery_login`): `consume_code`
  matcht fail-closed tegen de ongebruikte hashes, zet `used_at` (eenmalig) en markeert
  de sessie geverifieerd via het bevestigde device. `log_activity("totp_recovery_used")`.
  **`@ratelimit(key="user", 5/uur)`**: wie het wachtwoord al heeft kan de herstelcode (2e factor)
  anders brute-forcen; samen met 64-bit codes is dit pad geen 2FA-bypass meer.
- Een nieuwe enrollment vervangt de hele set (nooit twee geldige sets).

## Enforcement-gate (A2-3b)
- `OTPMiddleware` (ná `AuthenticationMiddleware`) zet `request.user.is_verified`.
  `accounts.middleware_totp.TotpEnforcementMiddleware` (ná tenant-routing + OTP) stuurt
  een in-scope, onverifieerde gebruiker naar enroll (geen device) of verify (wel device).
- **Scope** via `accounts.services.totp_scope.requires_totp` — bewust **niet**
  `has_minimum_role` (die bypasst demo): owner/baker/employee + superuser ja; cashier,
  demo-tenants en `/kassa/` nee.
- **Exempt-prefixes**: `/login/`, `/logout/`, `/account/2fa/`, `/kassa/`, `/admin/`,
  static/media, demo-login, webhooks (anders een redirect-lus).
- **Bestemming na verificatie** wordt in de sessie bewaard (`totp_next`), niet als
  URL-param — niet manipuleerbaar en geen `request.GET`-parsing; tóch nog door
  `url_has_allowed_host_and_scheme`.
- **Wie in scope valt** wordt sinds de rollen-2FA-feature bepaald door een
  tenant-brede hoofdschakelaar (`Tenant.totp_active`, default aan = secure by default)
  + een per-rol-policy (`TenantStaffTotpPolicy`), niet meer door een slug-lijst. De
  oude `TOTP_ENFORCED_TENANT_SLUGS` is vervallen. Volledige beschrijving (opslag,
  enforce-volgorde, Beveiliging-tab, opt-in, renewal-nudge, go-live):
  **`docs/features/2fa-per-rol.md`**.
- **Killswitch**: `TOTP_ENFORCEMENT_ENABLED` (default aan; in tests uit). Zet 'm op
  `False` om de gate volledig uit te zetten bij problemen.

## Sessie + trusted-device (A2b)
- `SESSION_COOKIE_AGE` expliciet op **14 dagen** (niet leunen op de Django-default).
- **"Vertrouw dit apparaat 30 dagen"** (vinkje op de verify-pagina): bij succes zet de view
  een **signed cookie** (`totp_trust`, `django.core.signing`, 30d, secure/httponly/samesite).
  `accounts.services.totp_trust.device_is_trusted` valideert hem fail-closed (signature +
  scope + uid + max-age). De gate slaat de verify-stap over zolang de cookie geldig is — alleen
  een nieuw/onbekend apparaat vraagt nog de code. Geen DB-model (geen revoke-lijst; evt. later).
  `log_activity("totp_device_trusted")`.
- **Django 5.2.15 en de signed-cookie-salt (CVE-2026-6873, upgrade 3 sep 2026)**: Django leidt de
  salt voor `request.get_signed_cookie()` sinds 5.2.15 ondubbelzinnig af (cookienaam en salt
  konden voorheen botsen). De trust-cookie loopt niet over dat pad: `totp_trust` gebruikt
  `signing.dumps`/`signing.loads` (default signing-salt, scope in de payload) en blijft dus
  ongewijzigd geldig.
  `SIGNED_COOKIE_LEGACY_SALT_FALLBACK` blijft bewust op de Django-default (`True`, oude cookies
  geaccepteerd tot Django 7.0) zodat een upgrade geen enkele bestaande cookie ongeldig maakt;
  op `False` zetten is latere hardening, geen onderdeel van de dependency-upgrade.

## Renewal-nudge (vooraankondiging, rollen-2FA C6)
- Het trust-token bevat sinds C6 een expliciete **`iat`** (issued-at, epoch) in de payload
  (`make_trust_token`). `device_is_trusted` leest `iat` niet, dus oudere iat-loze tokens blijven
  geldig (terugwaarts compatibel).
- `accounts.services.totp_trust.trust_seconds_remaining(request, user)` geeft de resterende
  vertrouwens-tijd (`TOTP_TRUST_MAX_AGE - (now - iat)`), of `None` bij geen/ongeldige cookie of een
  iat-loos token. Gebruikt `timezone.now()` (deterministisch testbaar, ADR-0009 `FrozenTimeMixin`).
- De context processor `core.context_processors.totp_renewal_nudge` toont een rustige header-banner
  wanneer een vertrouwd apparaat **binnen 7 dagen** verloopt: dagen, op de laatste dag uren; de toon
  groeit mee (calm → warm → today). **Niet** op de kassa-host (`urlconf == "kassa.urls"`), **niet** op
  de 2FA-pagina's zelf, en **niet** voor iat-loze tokens (timing onbekend → geen banner). "Nu
  vernieuwen" leidt naar de verify-flow (vinkje "vertrouw dit apparaat" → teller weer op 30 dagen).
  Wegklikken geldt voor de sessie (per tab, `sessionStorage`). UI-anker:
  `docs/mockups/2fa-renewal-nudge.html`.

## Lagen
- **Buitendeur**: `accounts.forms.TotpCodeForm` (6 cijfers, vorm-validatie).
- **Vangnet (fail-closed)**: `accounts.services.totp` — `get_or_create_enrollment_device`,
  `confirm_enrollment`, `verify_login_code`. Geen device / geen match → niets bevestigd.
- **Views**: `accounts.views.totp` (`totp_enroll`, `totp_verify`), `@login_required`,
  server-rendered.
- **Templates**: `templates/auth/_auth_base.html` (gedeelde auth-card + CSS, ook door
  `login.html` gebruikt — single-source), `totp_enroll.html`, `totp_verify.html`.

## Scope-grenzen (bewust nog niet, → COMMIT_08)
- Niemand wordt nog **gedwongen** TOTP in te stellen of te verifiëren (geen middleware/gate).
- Rolbereik (owner+baker+employee+superuser; cashier/demo uit) wordt in de gate afgedwongen.
- Herstelcodes (hashed, eenmalig), trusted-device (30d), `next`-redirect met
  `url_has_allowed_host_and_scheme`: alle in COMMIT_08.

## Enroll-/verify-hulp (UX)
- **Instellen legt direct uit** (NL-15, dec 2026): de reden in één zin en de drie stappen staan in beeld,
  zonder iets open te klappen. Het codeveld heeft geen voorbeeldcode meer. Uitklapbaar (`<details>`, geen JS)
  blijven alleen "Nog geen app?" (downloads) en "Lukt scannen niet?" (de **handmatige sleutel**,
  `format_secret_key`, base32 in groepjes).
- **Open je app direct**: een `otpauth://`-link (`provisioning_uri`) opent de Authenticator-app zonder scannen.
  Op smal scherm staat hij als knop bovenaan en de QR-code onderaan (je eigen scherm kun je niet scannen); vanaf
  760 breed is de kaart 700 breed en staat de QR-code naast de stappen, met de link eronder. De volgorde is
  alleen css in het stijlblok van `totp_enroll.html` (geen toestelherkenning); de link staat één keer in de
  pagina en nooit in een `data-`-attribuut.
- De melding bij een foute code op het instelscherm is vertaald (nl, en, de, fr).
- **Verify "Code werkt niet, of kwijt?"** — uitklap met klok/ververs-tips + herstelcode-link +
  "vraag de eigenaar om reset".

**Zes vakjes voor de code (instellen en inloggen).** `static/js/code-vakjes.js` zet het veld `code` op
`templates/auth/totp_enroll.html` en `templates/auth/totp_verify.html` om in zes vakjes: een cijfer typen springt naar het volgende vakje,
backspace gaat terug, plakken of een door de telefoon aangeboden code verdeelt zich over de vakjes. Het
echte veld blijft bestaan (zelfde `name`, verborgen) en krijgt de cijfers, dus formulier en controle zijn
ongewijzigd; zonder script blijft het gewone veld staan. Test: `tests-browser/unit/code-vakjes.spec.js`
en `accounts/tests_totp_views.py`. De opmaak van de vakjes staat in `templates/auth/_auth_base.html`.

## QR-label (issuer)
De enroll-QR gebruikt `build_provisioning_uri` met de **bakkerijnaam** als issuer
(`branding.services.get_app_title(tenant)`, fallback "MadeFlow"), zodat de Authenticator-app
"Bakkerij: gebruiker" toont i.p.v. een kale username. Een icoon kan niet via de QR
(app-afhankelijk; de otpauth-standaard heeft geen afbeeldingsveld).

## Hardening na review (security-fixes)
- **Enroll-bypass dicht (HOOG)**: de enroll-pagina toont de QR (= het secret) **alleen** aan een
  nog-niet-ingeschreven user. Wie al een bevestigd device heeft, wordt naar verify gestuurd —
  anders kon iemand met het wachtwoord op `/account/2fa/instellen/` het bestaande secret scannen
  en 2FA omzeilen. Re-enrollment (nieuwe telefoon) is daardoor bewust een **apart herstel-pad**,
  geen open deur. (`has_confirmed_device` + guard in `totp_enroll`.)
- **Herstelcode atomair**: `consume_code` verbruikt via een conditionele update
  (`filter(pk, used_at__isnull=True).update(...)`), dus twee gelijktijdige requests met dezelfde
  code laten er maar één winnen (geen check-then-act-race).
- **Trust-token tenant-bound**: de "vertrouw dit apparaat"-cookie bindt nu `uid` **én** `tid`
  (tenant), naast de host-cookie-isolatie.
- **Client-IP fail-closed (B5, #3)**: `accounts/axes_helpers.get_client_ip` (de IP-sleutel voor de
  brute-force-lockout) vertrouwt **alleen** `CF-Connecting-IP`. De origin is Cloudflare-only
  (firewall #10), dus die header is er altijd; de door-de-client-zetbare `X-Forwarded-For` wordt
  **niet** meer gelezen (was een dode, spoofbare fallback). Ontbreekt de CF-header, dan valt het op
  `REMOTE_ADDR` terug, zodat een aanvaller de axes-sleutel niet kan roteren.

## Vangnet: eigenaar reset medewerker-2FA
Telefoon én herstelcodes kwijt? De **eigenaar** wist de 2FA van een medewerker via
*Instellingen → Medewerkers* ("2FA resetten", met bevestiging). `accounts.services.totp.reset_totp`
verwijdert device + herstelcodes en logt `totp_reset_door_eigenaar`; de medewerker schrijft bij de
volgende login opnieuw in. Owner-gated (de tab is dat al), de mens is de poortwachter — **geen
e-mail-omweg** (zou 2FA terugbrengen tot e-mail-sterkte). Spiegelt de bestaande PIN-reset.

De TOTP-data hangt aan de globale `User`, niet aan één bakkerij. Daarom weigert de reset fail-closed
zodra de gebruiker nog een actieve of inactieve `TenantStaff`-relatie bij een andere tenant heeft.
De UI verwijst dan naar MadeFlow-support; devices en herstelcodes blijven onaangeroerd en er komt
geen succeslog. Dit voorkomt dat eigenaar A onbedoeld de 2FA-bescherming voor tenant B wist.
Een gekoppelde platform-superuser wordt om dezelfde reden altijd geweigerd: diens globale
beheerdersidentiteit valt nooit onder het resetrecht van een afzonderlijke tenant-eigenaar.

De Form controleert deze regel als nette buitendeur. `reset_totp()` bewaakt hem opnieuw en vereist
expliciet doelstaff, tenant en actor. De service accepteert alleen een bestaande doelstaff binnen
die tenant en een actieve ownerrelatie van de actor. De algemene superuser- en demo-bypasses van de
settings-router geven daardoor geen globale 2FA-reset. De mutatie loopt atomisch en vergrendelt de
globale user en betrokken staffrijen tijdens de laatste controle en verwijdering.

**Nog open** (de eenzame-eigenaar-edge): een eigenaar die zichzelf buitensluit kan dit niet — daarvoor
is een tweede eigenaar of MadeFlow-support nodig. Follow-up.

## Bewuste afweging & follow-ups
- **TOTP-secret versleuteld in de DB (sinds 15 dec 2026)**: `TOTPDevice.key` staat als
  `enc::<Fernet-token>` in de database (`FIELD_ENCRYPTION_KEY`); in Python blijft `device.key` de
  platte hex, dus `bin_key` en de codecontrole van django-otp werken ongewijzigd. Het veld wordt bij
  het opstarten omgewisseld (`accounts/otp_sleutel.py`, aangeroepen in `AccountsConfig.ready`); de
  kolom is breder (255) via `MIGRATION_MODULES = {"otp_totp": "accounts.otp_totp_migraties"}`, een
  kopie van de django-otp-migraties plus 0004 (breder) en 0005 (bestaande rijen versleutelen,
  omkeerbaar). **Bij een update van django-otp** de nieuwe migraties daar naast leggen. Beschermt
  dumps en back-ups, niet een inbraak in de app (de sleutel staat in dezelfde env). Tests:
  `accounts/tests/test_totp_sleutel_versleuteld.py`.
- **Trust-token overleeft een wachtwoord-reset (LAAG)**: het 30-daagse signed token wordt niet
  ongeldig na een wachtwoord-wijziging. Follow-up: per-user trust-epoch of password-hash in de
  token. Zie vault-item.

## Testen
`python manage.py test accounts.tests_totp_views` (form + service + views, incl. misbruik:
foute code → geen bevestiging/verificatie; enroll-bypass-guard). Geldige code in tests via
`django_otp.oath.totp` (±1-stap verify-tolerantie → geen window-flake).

## Kassa-host (audit 23 nov 2026, ISO-2)

De kassa-host was als geheel vrijgesteld van de TOTP-gate. Nu geldt de vrijstelling alleen voor een
sessie uit pincode-ontgrendeling op een vertrouwd apparaat; een wachtwoordlogin op de kassa-host
moet de tweede factor halen zodra de gebruiker een bevestigd apparaat heeft
(`kassa_password_session_needs_totp`, `accounts/services/totp_scope.py`). Zie
`docs/features/kassa-pincode-login.md`.
