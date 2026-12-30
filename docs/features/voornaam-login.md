# Feature: voornaam tonen + instellen + inloggen met voornaam (+ logo-fix pin-scherm)

Eén samenhangende feature die de medewerker zichtbaar maakt op de kassa en de login vereenvoudigt. Voortkomend uit de kassa-pincode-follow-up. Opgesplitst in 7 commits (`docs/commitplan/voornaam_login/`); plan: `docs/plans/PLAN_VOORNAAM_LOGIN.md`. Keuzes uit /checkplan: **1b** (Profiel-pagina alleen op de kassa-host, backoffice toont alleen weergave), **2b** (alleen voornaam op het Profiel, geen pincode-wijzigen), **3a** (voornaam-login op beide login-schermen via één backend).

## Wat

- **Voornaam-weergave**: een medewerker ziet rechtsboven zijn eigen voornaam in een net vakje (kassa-topbar) en in de backoffice-sidebar. Fallback: volledige naam → username/e-mail bij lege voornaam.
- **Voornaam instellen**: een eigen Profiel-pagina op de kassa-host waar de medewerker zijn voornaam zet. Uniek per bakkerij (een collega kan niet dezelfde voornaam kiezen).
- **Inloggen met voornaam**: naast het e-mailadres kan de medewerker inloggen met alleen zijn voornaam + wachtwoord, op zowel het kassa- als het backoffice-login-scherm.
- **Logo-fix (COMMIT_1, deze)**: het bakkerij-logo toont herkenbaar (`contain`) op het pincode- en login-scherm i.p.v. vierkant gekropt. De accent-initiaal blijft de bewuste fallback als er geen logo is.

## Waarom

De voornaam bestaat al op het Django-`User`-veld (`first_name`, gezet bij uitnodigen, `core/services/staff_service.py:84`) maar werd nergens getoond en kon niet om in te loggen — de medewerker zag/typte zijn e-mailadres. Aan de balie wil je snel je eigen naam herkennen en niet een lang e-mailadres typen. De logo-bug viel op bij de kassa-pincode-login: een breed logo werd in het 52×52 accent-vierkant gekropt.

## Waar de code leeft

God-file-vermijding: `core/forms.py` (405 regels, >400) en `core/views.py` (god-file) mogen niet groeien. Nieuwe auth/account-code landt daarom in de **`accounts/`-app**; host-specifieke UI in de **kassa-app**.

- **Logo-fix (COMMIT_1)**: `static/css/kassa/pin_login.css` (nieuwe class `.k-pin-logo-img`, spiegelt `.k-brand-logo-img` uit `cluster_b.css:213`) + `kassa/templates/kassa/pin_unlock.html` + `kassa/templates/kassa/pin_set.html` (de `<img>` gebruikt de nieuwe class, de `<span>`-initiaal houdt `.k-pin-logo`). `login.html` kropt niet (`.login-logo` heeft alleen `max-height`/`max-width`) → ongewijzigd.
- **Weergave (COMMIT_2)**: `kassa/templates/kassa/shell.html` (`.k-cashier`-vakje) + `kassa/templates/kassa/_shell_styles.html`/CSS + `templates/base.html` (sidebar, `.sidebar-user-name`). 0 extra queries — leunt op `request.user`.
- **Gedeelde laag (COMMIT_3)**: `accounts/forms.py` (`VoornaamForm(TenantForm)`, single-field `first_name`, `clean_first_name` = trim + max 150 + uniek-per-tenant via de resolver, exclude self via meegegeven `user`) + `accounts/services/profiel.py`:
  - `find_active_staff_by_voornaam(tenant, voornaam) -> TenantStaff | None` — strikt tenant-gescoped (`for_tenant`), `is_active=True`, `user__first_name__iexact` getrimd; geeft None bij 0 én bij ≥2 matches (ambigue voornaam resolvet nooit op een willekeurige persoon). Gedeelde bron voor de uniciteit-check én de login-backend (COMMIT_5).
  - `set_voornaam(user, tenant, voornaam)` — fail-closed vangnet (ADR-0002 laag 2): raise `VoornaamAlInGebruik` als een andere actieve medewerker de naam heeft, anders `first_name` opslaan (`update_fields`) + `log_activity(action="voornaam_gewijzigd")`.
  - Uniciteit zit dus op **form + service**, NIET als DB-constraint (gedeeld `User`-veld); pre-existing dubbele voornamen worden getolereerd (geen retro-constraint), login blijft veilig (ambigu → None).
- **Kassa Profiel-pagina (COMMIT_4)**: `kassa/views_profiel.py` (`@login_required(login_url="/login/")` + `@role_required(ROLE_CASHIER)` = elke ingelogde medewerker van de host-tenant; HTTP-only: form binden → `set_voornaam` → PRG-redirect met succes-melding via `messages`) + `kassa/urls.py` `path("profiel/", …, name="profiel")` (reverse zónder namespace: `{% url 'profiel' %}`) + `kassa/templates/kassa/profiel.html` (standalone account-kaart uit de `pin_login.css`-familie + token-only inline `<style>` voor de form-layout; voornaam-veld + Opslaan, e-mail read-only, Uitloggen). Topbar-vakje (`shell.html`) wordt een `<a>` naar `/profiel/`; de losse uitlog-knop verdwijnt uit de topbar; `.k-cashier` krijgt link-styling in `_shell_styles.html`. Styleguide-demo (`templates/backoffice/styleguide/kassa.html`) bijgewerkt (T1-parity, dummy-href — de echte `profiel`-route bestaat alleen op de kassa-host-urlconf).
- **Voornaam-login (COMMIT_5)**: `accounts/auth_backends.py` (`VoornaamBackend(BaseBackend)`, tenant-gescoopt op `request.tenant` via de gedeelde resolver, faalt **altijd met `None`** — nooit raisen — zodat het `user_login_failed`-signaal blijft vuren en axes de poging telt) + registratie **ná `ModelBackend`** in `AUTHENTICATION_BACKENDS` (`settings/base.py`); een exacte username/e-mail-match wint dus, en de backend draait alleen als ModelBackend `None` geeft (0 extra query op de happy e-mail-login). Labels "Naam of e-mail" + placeholder "Je naam of e-mail" in `templates/auth/login.html` + `kassa/templates/kassa/login.html`.
  - **Axes-nuance (geverifieerd)**: `@axes_dispatch` zit alleen op de **webshop**-login (`accounts/views/shop_auth.py`); de backoffice/kassa staff-login **trackt** mislukkingen via het signaal (`AXES_USERNAME_CALLABLE=get_username` logt de getikte voornaam) maar django-axes **blokkeert** ze daar niet (geen AxesBackend/Middleware/decorator — W003 bewust). De voornaam-route erft exact ditzelfde gedrag als de e-mail-route; COMMIT_5 verandert de enforcement-situatie niet (zie Tripwire in het plan).
- **Onboarding-routing (COMMIT_6)**: een nieuw uitgenodigde medewerker authenticeert vanaf het begin op de juiste host. De sessie is **host-only** (`SESSION_COOKIE_DOMAIN` bewust niet gezet, `settings/csrf.py`) — backoffice- en kassa-subdomein delen géén sessie, dus een stille cross-host redirect ná een backoffice-login zou de medewerker op het kassa-slot zetten. Daarom kiest de invite/set-wachtwoord-link de host op **rol**:

  | Rol | Niveau | Set-wachtwoord-host | Pad |
  |---|---|---|---|
  | cashier | 10 | **kassa** (`kassa_url_for_tenant`) | `/wachtwoord-instellen/<uid>/<token>/` |
  | employee | 20 | **kassa** | `/wachtwoord-instellen/<uid>/<token>/` |
  | baker | 30 | backoffice (ongewijzigd) | `/account/wachtwoord-instellen/<uid>/<token>/` |
  | owner | 40 | backoffice (ongewijzigd) | `/account/wachtwoord-instellen/<uid>/<token>/` |

  - **6a (host-keuze)**: `core/services/host_urls.py` `kassa_url_for_tenant(tenant)` (verified custom → `kassa.{domain}`, anders staging `{slug}-kassa.{MADEFLOW_DOMAIN}`; spiegelt `core/middleware.py`) + de rol-host-keuze in `core/services/staff_service.py` `_staff_token_url` (token + uid identiek, alleen host + pad). De token werkt cross-host (`default_token_generator` + zelfde `SECRET_KEY`).
  - **6b (set-wachtwoord op de kassa)**: de security-kern is geëxtraheerd naar `accounts/views/backoffice_crud.py` `render_staff_password_set(request, uidb64, token, *, template, success_url)` (token-verificatie + tenant-staf-isolatie fail-closed → 400 + `ShopPasswordSetForm` met `validate_password` + `login(ModelBackend)`); `backoffice_password_set` delegeert ernaar, de kassa-view `kassa/views_pin.py` `password_set` ook (host-specifiek alleen `template="kassa/password_set.html"` + `success_url=` kassa-landing). Route `kassa/urls.py` `path("wachtwoord-instellen/<uidb64>/<token>/", …, name="password_set")` (reverse zónder namespace). Template `kassa/templates/kassa/password_set.html` spiegelt `kassa/login.html` (zelfde auth-kaart). Geen `log_activity` (consistent met de backoffice-variant).

## Hoe testen

- **Logo-fix (COMMIT_1)**: render-check pin-unlock + login met een tenant die een logo heeft + de fallback-initiaal (tenant zonder logo). Geen Django-test (puur CSS/template).
- **Weergave (COMMIT_2)**: gerenderde topbar/sidebar toont voornaam bij gezette `first_name`, fallback bij lege.
- **Gedeelde laag (COMMIT_3)**: form-test `accounts/tests_forms.py::VoornaamFormTests` + `VoornaamFormIsolationTests`; service-test `accounts/tests_services_profiel.py` (`SetVoornaamServiceTests`, `FindActiveStaffByVoornaamTests`, `VoornaamTenantIsolationTests`) — aparte coverage-hooks. Dekt: opslaan + trim, leeg/alleen-spaties/te-lang afgewezen, dubbel-in-tenant afgewezen (form 400 + service `VoornaamAlInGebruik` zonder save), eigen-naam-mag (exclude self), resolver 0/1/≥2 → None, inactieve staf telt niet, zelfde voornaam mag in een andere tenant (isolatie).
- **Kassa Profiel-pagina (COMMIT_4)**: `kassa/tests_profiel.py::ProfielViewTests` (HTTP-laag): GET toont de huidige voornaam, POST geldig → opgeslagen + redirect `/profiel/`, dubbel-in-tenant → 200 + fout zonder save, leeg → 200 zonder save, anoniem → redirect `/login/`, staf van tenant A op kassa-host B → 403 (host-tenant-scoping).
- **Voornaam-login (COMMIT_5)**: `accounts/tests_auth_backends.py` (`VoornaamBackendTests` + `VoornaamBackendIsolationTests`): voornaam + juist wachtwoord (happy, case-insensitief), e-mail/username blijft werken (ModelBackend-pad), fout wachtwoord → `None` + `user_login_failed` vuurt (axes telt), onbekend/leeg/geen-tenant/inactieve user → `None` zonder exception, voornaam tenant A faalt op host tenant B (isolatie via `TwoTenantTestCase`), `user.backend` = `VoornaamBackend` na de stack-login.
- **Onboarding-routing (COMMIT_6)**: `core/tests_services_host_urls.py` (`kassa_url_for_tenant`: verified/staging/onverified) + `core/tests_staff_management.py::test_staff_token_url_host_per_role` (cashier/employee → kassa, baker/owner → backoffice) + `kassa/tests_password_set.py::KassaPasswordSetViewTests` (geldig token → form + opslaan + login + redirect kassa, ongeldig/verlopen → 400, zwak wachtwoord → 200 zonder save, token tenant A op kassa-host B → 400 isolatie). De backoffice-set-wachtwoord-tests (`accounts/tests/test_auth.py`, `core/tests_staff_management.py`) blijven groen na de gedeelde-kern-extractie.
- Suite: `python manage.py test accounts kassa`.

## Wat NIET

- Geen datamodel-wijziging: voornaam = bestaand `User.first_name`-veld. Uniciteit zit op **form+service-niveau**, NIET als DB-constraint (gedeeld `User`-veld).
- Geen Profiel-pagina op de backoffice-host (keuze 1b — backoffice toont alleen weergave).
- Geen pincode-wijzigen op het Profiel (keuze 2b — blijft bij de eigenaar-reset op de medewerkers-tab).
- Geen webshop-klant-login (`accounts/views/shop_auth.py` = ander spoor), geen e-mail/username/achternaam-login — alleen voornaam.
- Tenant-isolatie strikt op de host-tenant (`request.tenant`); een voornaam mag nooit cross-tenant resolven.
- Logo-fix raakt `core/context_processors.py` niet: `brandkit_logo` is daar al auth-onafhankelijk gevuld (`:142`, hangt van `request.tenant` + `is_brandkit_enabled()`).
# Deactivatie van bestaande sessies

De voornaam-backend herstelt uitsluitend actieve gebruikers, net als Django's
ModelBackend. Een bestaande sessie verliest na User-deactivatie ook toegang tot
gewone Django-views; een nog actieve TenantStaff-koppeling verandert dit niet.
Dit handhaaft deactivatie, maar verwijdert niet permanent alle sessierecords.
Na reactivering kan een nog bestaande sessie weer geldig zijn. Klantaccount-
en personeelskoppeling-deactivatie houden hun afzonderlijke scope.
