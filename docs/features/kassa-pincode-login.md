# Kassa pincode-login + "onthoud mij op dit apparaat"

> Status: live (PLAN_KASSA_PINCODE_LOGIN); "Wie ben je?"-tegels erbij in PLAN_KEUZELIJSTEN K5b (nov 2026).

## Wat

Een kassa-medewerker krijgt snel weer toegang tot de kassa zonder elke keer het volledige wachtwoord te typen, in twee situaties:

- een **gedeelde balie-tablet** (meerdere medewerkers achter elkaar);
- een **eigen telefoon** (één medewerker, persoonlijk toestel).

Snelle her-toegang gaat via een persoonlijke **pincode** (6 cijfers, uniek per bakkerij), maar alleen op een apparaat dat één keer met het volledige wachtwoord **vertrouwd** is gemaakt ("onthoud mij op dit apparaat"). Daarbovenop: een **noodknop** om een vertrouwd apparaat op afstand in te trekken (tablet kwijt).

## Waarom

De balie is druk en vingerbediend; het volledige wachtwoord per handeling typen is te traag. Tegelijk moet het logboek kloppen: elke verkoop hoort bij de juiste medewerker (attributie via `request.user`). De pincode-unlock logt de herkende medewerker daarom echt in (Django `login()`), zodat de volgende kassahandeling op naam staat.

Veiligheid leunt bewust op drie lagen, niet op de sterkte van de pincode: (1) de beperkte cashier-rol, (2) device-trust (alleen op een vertrouwd toestel verschijnt het pincode-slot), en (3) de noodknop om een toestel in te trekken.

## Waar de code gaat leven

- `kassa/models.py` - `KassaSettings` (per-tenant kassa-instellingen: `auto_lock_after_minutes`, `lock_after_each_sale`) + `KassaTrustedDevice` (per-tenant vertrouwd apparaat: alleen de SHA-256 hash van het device-token, `revoked_at` voor de noodknop, plus de **per-apparaat** pincode-lockout `failed_unlock_attempts` / `unlock_locked_until`).
- `kassa/signals.py` - auto-create van `KassaSettings` bij een nieuwe tenant (patroon `payments/signals.py`), geregistreerd in `kassa/apps.py::ready()`.
- `kassa/services/device_trust.py` - `enroll_device` / `is_trusted` / `get_active_device` / `revoke_device` / `revoke_all` / `set_device_cookie` + `REMEMBER_ME_SECONDS` (90 dagen, woont hier zodat zetten en verlengen niet uit elkaar lopen); hasht het token (geen ruw token in de DB), fail-closed (leeg/onbekend/ingetrokken -> niet vertrouwd), `log_activity` op vertrouwen + intrekken. `DEVICE_TOKEN_COOKIE` = naam van de HttpOnly/Secure-cookie met het ruwe token.
- `core/models/tenant_staff.py` - `pin_hash` + `login_type` (bestaand haakje) + `failed_pin_attempts` / `pin_locked_until` (toegevoegd in COMMIT_3; **ongebruikt** sinds de lockout per apparaat gaat - zie hieronder - additief, blijven staan voor een eventueel per-persoon-slot later).
- `kassa/forms.py` `PinSetForm` (instellen: 6 cijfers, pin==herhaling, uniek-per-tenant) + `PinUnlockForm` (ontgrendelen: alleen 6-cijfer-formaat). `kassa/services/pin_auth.py` `set_pin` + `pin_collision` (COMMIT_3) en `verify_pin` (COMMIT_4: device-gate -> lockout -> staff-resolutie, fail-closed; geeft de `User` terug). `log_activity` "kassa_pin_set" + "kassa_pin_device_locked".
- `kassa/views_pin.py` (kassa auth-views): `pin_unlock` (pre-auth lock-scherm: GET rendert, POST verwerkt + her-rendert met fout/vergrendeld) + `KassaLoginView` (volledige login met onthoud-mij), aparte module zodat `kassa/views.py` niet groeit. Routes `pin/unlock/` + `login/` in `kassa/urls.py`. Pin-unlock-succes: `login(request, user)` (echte sessie-switch voor de attributie) + redirect naar de kassa-landing. Geen vertrouwd apparaat -> geen pin-scherm, alleen de volledige login (fail-closed).
- `kassa/templates/kassa/pin_unlock.html` (ontgrendelen) + `kassa/templates/kassa/pin_set.html` (instellen) + `static/css/kassa/pin_login.css` (apart bestand, pos.css niet laten groeien; geregistreerd in de class-gate) + `static/js/kassa/pinpad.js` (plain ES5, Safari 14, progressive enhancement): de pincode-schermen met 6 vakjes + numeriek toetsenblok (64px tap-targets). Het toetsenblok loopt door meerdere verborgen velden: ontgrendelen heeft er één (auto-submit bij 6), instellen twee (stap 1 `pin` -> stap 2 `pin_herhaling` -> opslaan; wissen op een leeg vakje gaat terug). Zonder JS: zichtbare invoervelden + verstuurknop. `pin_set`-view = `@login_required` + cashier-gated (de medewerker zet z'n eigen pincode); botsing/mismatch -> her-render met de melding. States ontgrendelen: leeg / onjuist (nog N pogingen) / vergrendeld. States instellen: invoer / herhaal / botsing.
- `kassa/forms.py` `RememberMeAuthenticationForm` (AuthenticationForm + `remember_me`) + `kassa/templates/kassa/login.html` (eigen kassa-login, gebaseerd op `auth/login.html` + onthoud-mij-vinkje). Aangevinkt -> `set_expiry(90 dagen)` + `enroll_device` (token in een Secure/HttpOnly `DEVICE_TOKEN_COOKIE`); niet aangevinkt -> `set_expiry(0)` (weg bij browser-close). De gedeelde backoffice-login (`templates/auth/login.html`) blijft ongemoeid. Redirect via `LoginView` (valideert `next` met `url_has_allowed_host_and_scheme`).
- **On-ramp na de eerste login** (`KassaLoginView._needs_pin_setup`): is "onthoud mij" aangevinkt (apparaat nu vertrouwd) én heeft de medewerker nog geen pincode, dan stuurt de login direct door naar `/pin/set/` i.p.v. de kassa-landing (mockup scherm 2 "direct na de eerste login"). Geldt voor **iedereen met een TenantStaff voor de bakkerij, ook de eigenaar** (eenmansbakkerij = zelf de kassa); een platform-superuser zonder staff valt vanzelf af. Heeft de medewerker al een pincode, of zonder onthoud-mij -> gewoon de kassa-landing.
- **Pincode als voordeur** (`KassaLoginView.get`): op een **vertrouwd apparaat** stuurt `/login/` een niet-ingelogde bezoeker direct door naar het pin-ontgrendelscherm (`/pin/unlock/`) - dus ook ná uitloggen (LogoutView -> `/login/` -> pin-scherm). De "Inloggen met wachtwoord"-link op het pin-scherm gaat naar `/login/?wachtwoord=1` en slaat die redirect over (terugval). Op een onvertrouwd/ingetrokken apparaat: gewoon de volledige login. Zo is de pincode de dagelijkse flow; er is bewust **geen aparte "pincode instellen"-knop** in de kassa nodig (de on-ramp zet 'm, de eigenaar reset 'm op de medewerkers-tab).

**Lockout-besluit (COMMIT_4): de pincode-lockout-teller leeft op het APPARAAT, niet op de medewerker.** Op een gedeelde balie-tablet hoort een foute pincode bij niemand (de code bepaalt juist wie je bent), dus 5 foute pogingen op een toestel blokkeren pin-login daar 15 minuten -> terugval naar wachtwoord. Dit volgt de mockup (algemene "nog X pogingen", geen naam). De per-medewerker-velden uit COMMIT_3 blijven ongebruikt tot er ooit een per-persoon-slot komt.

- `static/js/kassa/autolock.js` (COMMIT_7) - auto-vergrendelen, gestuurd door `KassaSettings` via body-data-attributen (`kassa_landing` geeft ze door). (a) Inactiviteit: een client-side timer (reset op klik/toets/touch/mousemove) stuurt na `auto_lock_after_minutes` naar `/pin/unlock/`; uit als 0/null. (b) Na elke verkoop: een `MutationObserver` op de gedeelde `.k-paid`-succes-vinkjes (verkoop/bestelling/afhaal) stuurt na ~1,5s naar `/pin/unlock/` als `lock_after_each_sale` aan staat. **"Vergrendelen" = de UI naar het pin-scherm; de sessie blijft (geen volledige uitlog)** - een zachte lock, de afreken-logica wordt niet aangeraakt (alleen het bestaande vinkje wordt gelezen).
- `kassa/views_settings.py` `KassaSettingsView` + `kassa/forms.py` `KassaSettingsForm` + `templates/settings/_tab_kassa.html` (COMMIT_8a) - de backoffice-instellingen-tab "Kassa" (auto-lock-tijd Uit/5/10/15 + "na elke verkoop vergrendelen"-toggle). Eigenaar-gated via de settings-router (`ROLE_OWNER`); geregistreerd in `TAB_REGISTRY` + `SETTINGS_SIDEBAR`. `log_activity` "kassa_settings_updated" op opslaan. Hergebruikt bestaande backoffice-componenten (geen nieuwe CSS).
- **Apparaat-beheer + pin-reset (COMMIT_8b) - de noodknop.** In de Kassa-tab: een "Vertrouwde apparaten"-card (lijst van actieve `KassaTrustedDevice`s + per apparaat een **Intrekken**-knop). `kassa/forms.py` `RevokeDeviceForm` (tenant-gescoped) + `KassaSettingsView._handle_revoke` (action-dispatch) hergebruiken `device_trust.revoke_device`; een ingetrokken apparaat laat een pin-unlock daarna falen. Op de medewerkers-tab: een "Pincode resetten"-knop per medewerker met een pincode (`MedewerkerPinResetForm` in `core/forms.py` + `pin_auth.reset_pin`, aangehaakt in `core/views_settings_medewerkers.py`). Alles eigenaar-gated (settings-router) + tenant-gescoped; `log_activity` "kassa_device_revoked" + "kassa_pin_reset".

### Alleen actieve medewerkers, en een rem per bakkerij (BakteamROOD okt 2026)

De `User` is globaal over bakkerijen, dus "ingelogd" zegt niets over wie er aan de balie staat. Drie regels sinds BTR-2026-0003:

- **Kassa-login alleen voor een actieve medewerker van deze bakkerij** (`RememberMeAuthenticationForm.confirm_login_allowed`). Een webshopklant, een medewerker van een andere bakkerij of een platform-superuser zonder medewerkersrol hier krijgt "Dit account hoort niet bij de kassa van deze bakkerij". Superuser bewust ook niet: de kassa vraagt geen 2FA, dus anders kwam een wachtwoord alleen al in elke kassa (besluit 22 okt 2026).
- **Vertrouwd apparaat alleen voor een actieve medewerker** (`may_enroll` in `device_trust.py`; `enroll_device` weigert anders met `PermissionDenied` als vangnet).
- Staat de rem per bakkerij aan, dan toont het pincodescherm het slot ("Te veel pogingen"), niet "Onjuiste pincode".
- **Pincode alleen voor actieve medewerkers** (`_resolve_staff_by_pin` filtert `is_active` op TenantStaff en User), en een **rem per bakkerij** bovenop die per apparaat: 20 foute pincodes in 15 minuten over alle apparaten samen zet pin-login voor de hele bakkerij op slot tot het venster voorbij is (cache-teller, `TENANT_PIN_FAIL_THRESHOLD`; `log_activity` "kassa_pin_tenant_locked"). Zonder die rem begon wie steeds een nieuw apparaat liet vertrouwen elke keer weer bij nul.

### De cookie schuift mee met gebruik (sliding expiry)

De device-cookie werd alleen gezet bij het aanvinken van "onthoud mij" en nooit verlengd. Een balie-iPad verloor daardoor precies 90 dagen na die ene login zijn vertrouwde status, midden in een werkdag: geen pincode-unlock meer, en geen gekoppelde pinterminal ([[mollie-pinterminal]]), waarna het afhaalscherm pin handmatig wegboekte. Dat gebeurde bij Korenschoof op 17 sep 2026 (cookie gezet 17 juni 11:05, verlopen 15 sep 11:05, order KRS-2026-1687).

Elk bezoek aan de kassa-landing (`kassa_landing`, `kassa/views.py`) zet de cookie nu opnieuw met de volle `REMEMBER_ME_SECONDS` via `set_device_cookie`. Wie het toestel gebruikt houdt het vertrouwd; wie het 90 dagen laat liggen niet. Alleen voor een toestel dat op dat moment al geldig is: een onbekend of ingetrokken token krijgt niets terug, dus de noodknop blijft definitief.

### De sessie schuift mee met gebruik, en een verlopen sessie is zichtbaar

De sessie zelf verliep 14 dagen na de laatste pin-invoer, ook als de kassa elke dag gebruikt werd: Django schuift de einddatum alleen op als de sessie wijzigt, en een kassa die dagenlang open staat wijzigt hem nooit. Het scherm merkte dat niet. Elk verzoek kreeg de inlogpagina terug in plaats van JSON, dus de productlijst bleef leeg en afrekenen gaf "Netwerkfout". Dat gebeurde bij Korenschoof op 21 nov 2026 (pin op 7 nov 09:52, verlopen 21 nov 09:52, kassa tot 13:25 onbruikbaar; vijf contante verkopen bleven in de offline-wachtrij hangen).

Twee lagen:

- `kassa/services/sessie.py` `ververs_kassa_sessie` (via `kassa/middleware_sessie.py`): bij echt gebruik (kassascherm laden of een schrijvend verzoek) krijgt de sessie hooguit één keer per dag opnieuw zijn eigen looptijd. Achtergrond-polls tellen niet mee, dus een kassa waar niemand iets doet verloopt nog steeds. Een sessie zonder "onthoud mij" blijft ongemoeid.
- `static/js/kassa/sessie.js` (eerste script in de shell): kijkt naar elk antwoord van de eigen server; een doorverwijzing naar `/login/` of `/pin/` stuurt de kassa naar `/pin/unlock/`. Ook de `redirect: 'manual'` van de offline-wachtrij telt. Mandje en wachtrij staan in localStorage en overleven dat.
- Eerste tik na verlopen sessie: `sessie.js` vraagt bij een tik op het scherm (hooguit eens per 3 seconden) en bij terugkeer naar het tabblad `GET /api/sessie/` (`kassa/views.py` `sessie_check`, 204 als ingelogd, verlengt niet). Verlopen = doorverwijzing = meteen het pin-scherm, niet pas bij afrekenen. Zonder verbinding gebeurt er niets, offline afrekenen blijft werken.

## Wie ben je? (PLAN_KEUZELIJSTEN K5b)

Op een vertrouwd toestel met minstens twee medewerkers met pincode toont `/pin/unlock/` eerst
tegels met de namen (`pin_auth.wie_tegels`). Wie zijn tegel tikt (`?wie=<id>`, gelezen via
`WieForm`), krijgt het bestaande pinpad met een verborgen `staff_id`; `verify_pin(..., staff_id=)`
controleert de pincode dan alleen bij die medewerker. Een pincode van een collega bij de verkeerde
naam, of een `staff_id` van een andere zaak, telt als foute poging (lockout per toestel en rem per
bakkerij blijven). Zonder `staff_id` werkt de pincode zoals voorheen. Bij één medewerker met pincode
zijn er geen tegels. Een onvertrouwd toestel gaat naar `/login/` en ziet geen namen. Dubbele
voornamen krijgen de eerste letter van de achternaam. Tests: `kassa/tests_wie_ben_je.py`,
`kassa/tests_services_wie_ben_je.py`.

## Hoe testen

- `python manage.py test kassa.tests_services_sessie --keepdb -v0` - de sessie schuift op bij kassascherm laden en bij een schrijvend verzoek, niet bij een poll, niet binnen een dag opnieuw, niet buiten de kassa-host en niet voor een browser-close-sessie; door de hele keten krijgt een bijna verlopen sessie een nieuwe einddatum.
- `npx playwright test -c playwright.unit.config.js tests-browser/unit/kassa-sessie.spec.js` - een doorverwijzing naar de login (gevolgd of handmatig) stuurt naar het pin-scherm; een gewoon antwoord, een andere doorverwijzing en een andere server niet.

- `python manage.py test kassa.tests_settings --keepdb -v0` - KassaSettings wordt auto-aangemaakt per tenant, defaults kloppen (auto-lock uit, niet vergrendelen na verkoop), OneToOne is uniek per tenant, negatieve auto-lock-tijd wordt geweigerd.
- `python manage.py test kassa.tests_device_cookie_refresh --keepdb -v0` - een kassa-bezoek met een geldig token zet de cookie opnieuw (zelfde max-age en vlaggen als bij het enrollen); een onbekend token, een ingetrokken toestel en een bezoek zonder cookie krijgen niets terug.
- `python manage.py test kassa.tests_services_device_trust --keepdb -v0` - enroll + is_trusted (happy), ingetrokken toestel -> niet vertrouwd, leeg/onbekend token -> niet vertrouwd, het ruwe token komt niet in de DB (alleen de hash), en tenant-isolatie (token van bakkerij A werkt niet op B; `revoke_all` raakt B niet).
- `python manage.py test kassa.tests_forms_pin kassa.tests_services_pin --keepdb -v0` - PinSetForm/PinUnlockForm (formaat, herhaling-mismatch, botsing) en de services set_pin (hash + raw niet in DB, lockout-reset, botsing) en verify_pin (device-gate, lockout na 5 + verlopen-cooldown, succes-reset, tenant-isolatie).
- `python manage.py test kassa.tests_pin_unlock --keepdb -v0` - HTTP end-to-end op het kassa-subdomein: GET toont het slot op een vertrouwd apparaat (302 -> `/login/` zonder); juiste pin logt in + redirect "/"; foute pin / ongeldig formaat her-renderen met de fout (200, geen login); na 5 fout toont het vergrendeld-scherm. Render-check (3 states, telefoon + desktop) + smaak-akkoord gedaan in COMMIT_6a.
- `python manage.py test kassa.tests_pin_set --keepdb -v0` - instellen end-to-end: GET toont het twee-staps-scherm; geldige pin wordt opgeslagen + redirect "/"; botsing/mismatch her-renderen met de melding (geen save); anoniem geweerd. Render-check (3 states) + smaak-akkoord gedaan in COMMIT_6b.
- `python manage.py test kassa.tests_remember_me kassa.tests_forms_remember_me --keepdb -v0` - onthoud-mij: aangevinkt -> ~90d sessie + `KassaTrustedDevice` + Secure/HttpOnly-cookie (token-hash in DB, niet het ruwe token); zonder vinkje -> geen enroll + browser-close-sessie; de kassa-login gebruikt zijn eigen template (`kassa/login.html`).
- `python manage.py test kassa.tests_autolock --keepdb -v0` (COMMIT_7) - de twee `KassaSettings`-waarden komen als body-data-attributen in de shell (10/aan; 0/null = uit); "vergrendelen" behoudt de sessie (pin-scherm openen logt niet uit).
- `python manage.py test kassa.tests_forms_kassa_settings kassa.tests_settings_view --keepdb -v0` (COMMIT_8) - instellingen-form (auto-lock-keuze + toggle, negatief geweigerd) + de tab (eigenaar slaat op + `log_activity`, cashier geweigerd geen change) + apparaat intrekken (eigenaar -> unlock faalt daarna + log; cashier geweigerd).
- `python manage.py test core.tests_forms_pin_reset core.tests_pin_reset_view --keepdb -v0` (COMMIT_8) - pin-reset-form tenant-gescoped + de eigenaar reset een medewerker-pincode (+ log), cashier geweigerd.
- `python manage.py test kassa.tests_attributie --keepdb -v0` (COMMIT_9) - **attributie-bewijs**: medewerker A ontgrendelt + doet een retour (actor = A); B ontgrendelt op dezelfde tablet + doet een retour (actor = B, niet A). Bewijst de echte sessie-switch end-to-end.

## Observability (log_activity-dekking)

Elke betekenisvolle actie krijgt `log_activity` (voedt het support-snapshot): `kassa_pin_set` (pin instellen/wijzigen), `kassa_pin_reset` (eigenaar wist een pin), `kassa_device_trusted` (apparaat vertrouwd via onthoud-mij), `kassa_device_revoked` (apparaat ingetrokken = noodknop), `kassa_pin_device_locked` (toestel op slot na 5 fout), `kassa_pin_tenant_locked` (bakkerij op slot na 20 fout over alle toestellen), `kassa_settings_updated` (vergrendel-instelling gewijzigd). Afgedwongen door de `activity-log-coverage`-hook.

## Fail-closed-paden (alles dichtgetimmerd)

- Onbekend / niet-(meer-)vertrouwd apparaat -> geen pin-scherm, alleen volledige login (`get_active_device` -> None).
- Lockout (5 fout op het toestel) -> pin geweigerd, terugval naar wachtwoord, 15 min cooldown.
- Botsende of niet-bestaande pin -> nette fout, geen save (Form-buitendeur + `set_pin`/`pin_collision`-vangnet).
- Ingetrokken apparaat -> pin-unlock faalt daarna (de noodknop werkt, getest).
- Rol/tenant: instellingen + apparaat-beheer + pin-reset zijn eigenaar-gated (settings-router) én tenant-gescoped (vreemd object-id -> nette fout, geen change).

## Wat NIET

- **Geen biometrie** (FaceID/TouchID) - mogelijke latere laag.
- **Geen offline ontgrendelen.** Zonder verbinding kan de PIN niet ingevoerd worden. Een kassa die al ontgrendeld is rekent wel offline af: [kassa-offline-afrekenen.md](kassa-offline-afrekenen.md).
- **Geen pincode op een onbekend/niet-vertrouwd apparaat** - daar verschijnt alleen de volledige login. Pincode-only zonder device-trust is bewust uitgesloten (fail-closed).
- **Geen per-user device-trust** - trust is per bakkerij (een vertrouwd toestel laat elke geldige pincode werken).

## Voorwaarde voor go-live

Pincode en remember-me werken alleen over **https** (Secure-cookies). De Caddy http->https-vangnet (`1ad4db2b`) moet op prod staan voordat deze feature live gaat.

## Aanscherpingen na de audit van 23 nov 2026

- **Pincode instellen is begrensd (POS-1).** De melding "al in gebruik" verraadt of een pincode van
  een collega is. Elke ingediende kandidaat telt daarom mee: 5 per medewerker en 20 per bakkerij
  per uur (`register_pin_set_attempt`, `kassa/services/pin_auth.py`); daarboven 429 en een
  `kassa_pin_set_limited` in het activiteitenlog. Let op: geweigerde pogingen tellen door op de
  bakkerij-teller, dus één medewerker kan het instellen een uur blokkeren voor iedereen.
- **Wachtwoordlogin vraagt de tweede factor (ISO-2).** Alleen een sessie uit pincode-ontgrendeling
  op een vertrouwd apparaat (`KASSA_PIN_SESSION_KEY`) slaat de TOTP-stap over. Een wachtwoordlogin
  op de kassa-host gaat langs `/account/2fa/verifieren/` als de gebruiker een bevestigd
  2FA-apparaat heeft; "onthoud mij" vertrouwt het apparaat pas daarna (`/apparaat/vertrouwen/`).
  Wie geen 2FA-apparaat heeft krijgt geen tweede stap: inschrijven kan alleen op de backoffice.
  Bij uitrol: een lopende pincode-sessie van vóór de uitrol mist de sessievlag en krijgt eenmalig
  de 2FA-stap of moet opnieuw ontgrendelen.
- **Apparaten vervallen bij deactiveren (POS-2).** `deactivate_staff` trekt de vertrouwde
  kassa-apparaten in die de medewerker bij deze bakkerij heeft aangemeld.
- **Inlogrem (AUTH-01).** De kassa-login heeft naast axes een IP-rem van 30 pogingen per uur.

## Wie ben je in de vorm van de demo (29 nov 2026)

Het scherm "Wie ben je?" volgt de Ventoso-demo (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_14): de kop in
Fraunces, tegels zonder kaart eromheen, per medewerker de eerste letter in een rondje (serif), de
naam en de rol (`TenantStaff.role`, vertaald in de template). `wie_tegels` geeft daarvoor `rol` mee,
zonder extra query. Het pinpad zelf werkt zoals voorheen.
