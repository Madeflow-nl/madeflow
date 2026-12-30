# 2FA per rol (secure by default)

Wie in de backoffice tweestapsverificatie (2FA) moet hebben, hangt sinds dit blok
af van een **tenant-brede hoofdschakelaar** plus een **per-rol-policy**, niet meer
van een slug-lijst in de settings. Een nieuwe (en bestaande non-demo) bakkerij is
vanaf het moment dat een rol wordt toegekend gewoon beveiligd, zonder extra setup.
De eigenaar bepaalt zelf of en voor welke rollen 2FA geldt; uitzetten kan, maar is
een bewuste, gelogde keuze.

Bouwt voort op het bestaande TOTP-systeem (`docs/features/totp-2fa.md`): enroll,
verify, herstelcodes, trusted-device en de enforcement-middleware blijven; alleen
**wie** in scope valt is herzien.

## Status / opbouw

Fase 1 (het 2FA-blok), gebouwd op `feature-2fa-rollen`:

- **C1 opslag** (`b6fa469a`): `Tenant.totp_active` (BooleanField, default True) +
  model `TenantStaffTotpPolicy(tenant, role, required)` + schema-migratie `0060` +
  data-migratie `0061` (alle non-demo tenants aan, demo overgeslagen, idempotent).
- **C2 enforcement** (`f25d8464`): `requires_totp()` leest master + policy i.p.v. de
  slug-lijst; `TOTP_ENFORCED_TENANT_SLUGS` uit `settings/base.py`.
- **C3 service + form** (`0a0f32f1`): `core/services/totp_policy_service.py`
  (`set_totp_master` + `set_role_policy`) + `BeveiligingForm`, fail-closed + audit.
- **C4 Beveiliging-tab** (`5b3431dc` + `d28339c4`): view + template + tab-registratie.
- **C5 vrijwillige opt-in** (`7febb163`): "2FA inschakelen" in de sidebar-footer.
- **C6 renewal-nudge** (`5d4b7b96` + `ca95a777`): `iat` in trust-token + banner.

Fase 2 (de per-rol capability-matrix, de ~10 capabilities × 4 rollen en het ombouwen
van de `has_minimum_role`-checks) is **bewust apart** en hier buiten scope.

## De opslaglaag

- **`Tenant.totp_active`** (`core/models/tenant.py`) — de hoofdschakelaar voor de hele
  tenant. Default `True` (secure by default). Uit = niemand in de tenant wordt
  verplicht, ook de eigenaar niet.
- **`TenantStaffTotpPolicy`** (`core/models/totp_policy.py`) — per `(tenant, role)` of
  2FA verplicht is. Alleen **baker** en **employee** worden als rij gebruikt: de
  eigenaar wordt in code afgedwongen zolang de master aan staat, cashier is n.v.t.
  (PIN op gedeelde kassa-host). Tenant-gescoopt (`for_tenant`), unique op
  `(tenant, role)`.
- **Data-migratie `0061`** zet alle bestaande **non-demo** tenants op `totp_active=True`
  met baker + employee verplicht. Demo-tenants worden overgeslagen (en sowieso door
  `requires_totp` uitgesloten).

## Enforce-volgorde

`accounts.services.totp_scope.requires_totp(request)` beslist, met expliciete vroege
returns en fail-safe op `False` (bij twijfel niemand buitensluiten):

1. anoniem / geen user → `False`
2. geen tenant → `False`
3. `user.is_superuser` → `True`, ook op een demo-bakkerij en ook als de bakkerij de
   hoofdschakelaar uitzet. De schakelaar is van de bakkerij; een superuser komt in `/admin/`
   en `/platform/` (BakteamROOD okt 2026, BTR-2026-0102: stond eerst ná de schakelaar).
   Sinds 5 dec 2026 vóór de demo-uitzondering: De productowner kijkt als superuser mee op de demo's,
   en het demo-schrijfslot (`core/demo_schrijven.py`) laat daarvoor op de backoffice-host
   alleen `/login/`, `/logout/`, `/account/2fa/{instellen,verifieren,herstelcode}/` en
   `/account/hercontrole/` door; al het andere blijft alleen-lezen, ook voor hem.
   Daarna: `is_demo` → `False` (gedeelde demo-identiteit en rondleidingsaccounts nooit)
4. `tenant.totp_active` is `False` → `False` (hoofdschakelaar uit = niemand van de
   bakkerij); anders eigenaar → `True`
5. baker/employee: de per-rol-policy is een **opt-OUT**. Een ontbrekende rij = de veilige
   default → `True` (verplicht), zodat ook een nieuwe, nog niet via de tab geconfigureerde
   tenant secure by default is. Een rij met `required=False` zet de rol-plicht uit.
6. wie via de rol niet verplicht is (opted-out baker/employee, of cashier): tóch `True` als
   de gebruiker **zelf een bevestigd device heeft** — een vrijwillige opt-in (de sidebar-knop)
   wordt bij login ook echt gevraagd.

De killswitch `TOTP_ENFORCEMENT_ENABLED` (settings) staat hier los boven: uit = de hele
gate uit. De kassa-host (`urlconf == "kassa.urls"`) en de `EXEMPT_PREFIXES` blijven
ongemoeid in `accounts/middleware_totp.py`.

## De Beveiliging-tab (Instellingen > Bedrijf > Beveiliging)

Owner-only (via `SettingsRouterView`, `min_role_level: 40` voor de sidebar-zichtbaarheid).
`core/views_settings_beveiliging.py` bindt `BeveiligingForm` en roept de C3-service:

- **Hoofdschakelaar** "Tweestapsverificatie voor mijn team" (default aan) met
  risico-uitleg. Uitzetten vereist een expliciet bevestig-vinkje (`confirm_master_off`)
  — de buitendeur (nette 400); `set_totp_master` is de tweede laag (fail-closed:
  aan→uit zonder `confirm=True` wordt geweigerd) en logt het uitzetten als
  risk-acceptance (`log_activity("totp_master_disabled")`, wie + wanneer).
- **Per-rol-kaartjes** met "?"-modals (checkbox-hack overlay, geen layout-shift):
  Kassa = n.v.t., Medewerker/Productie = instelbare toggle, Eigenaar = vast verplicht
  zolang de master aan staat. `set_role_policy` weigert owner/cashier/onbekende rollen.

UI-anker: `docs/mockups/rollen-2fa-keuzes.html` (alleen het 2FA-gedeelte; de
capability-matrix erboven is fase 2).

## Vrijwillig inschakelen (uit = mag zelf)

Een gebruiker wiens rol geen 2FA verplicht, kan het vrijwillig instellen via de
enroll-flow (`totp-enroll`, `@login_required`, redirect zelf naar verify als je al bent
ingeschreven). De échte bescherming loopt via `requires_totp` (stap 6: heeft-device →
afgedwongen), dus wie zelf 2FA opzet wordt bij login ook echt gevraagd.

**UI-status (1 jul 2026)**: de vrijwillige ingang had een link in de sidebar-footer,
maar die is op verzoek **tijdelijk verborgen** (voelde misplaatst onder het account
linksonder). Hij hoort in een eigen account-scherm; tot dat er is, is er geen UI-
instappunt voor de vrijwillige opt-in (de enroll-route + enforcement blijven wel
bestaan). Follow-up in de vault.

## Superuser koppelt niet zelf (30 nov 2026)

Een superuser zonder bevestigd apparaat krijgt op `account/2fa/instellen/` geen QR maar een
uitlegpagina (403, `templates/auth/totp_superuser_geblokkeerd.html`) en een logregel
`beveiliging_superuser_koppelen_geweigerd`. Regel: `accounts.services.totp.mag_zelf_koppelen`,
aangeroepen in `totp_enroll` vóór er een inschrijf-apparaat (met secret) ontstaat. Reden: wie
het wachtwoord van zo'n account had, koppelde anders zijn eigen telefoon. Werkwijze voor een
nieuwe beheerder: gewoon account, eerst 2FA koppelen, dan promoveren met
`manage.py maak_superuser`. Een via `createsuperuser` gemaakt account loopt hier vast (veilig
falen). Eigenaren en medewerkers koppelen ongewijzigd zelf. Tests:
`accounts/tests/test_services_totp_superuser.py`.

Promoveren: `manage.py maak_superuser <gebruikersnaam>` (`accounts/services/superuser.py`,
`promoveer_tot_superuser`) zet `is_superuser` en `is_staff` alleen bij een actief account met
een bevestigd apparaat; anders `CommandError` met de reden. Logregel
`beveiliging_superuser_gepromoveerd`. Tests: `accounts/tests/test_services_superuser.py`.

## Renewal-nudge (vooraankondiging)

Zie `docs/features/totp-2fa.md` ("Renewal-nudge"): het trust-token bevat een `iat`,
`trust_seconds_remaining` berekent de resterende vertrouwens-tijd, en de context
processor `totp_renewal_nudge` toont een rustige header-banner als het vertrouwde
apparaat binnen 7 dagen verloopt (dagen, op de laatste dag uren). Zo voelt 2FA in de
praktijk als één keer per ~30 dagen, op een zelfgekozen moment.

## Vertrouwd apparaat hangt aan het TOTP-device (BakteamROOD okt 2026, B5)

Het trust-cookie (`accounts/services/totp_trust.py`) bevat naast user, tenant en `iat` ook
`did`: de pk van het bevestigde TOTP-device. `device_is_trusted` eist dat dat device nog
bestaat en bevestigd is. Een 2FA-reset (`reset_totp` in `accounts/services/totp.py` verwijdert de devices) trekt
daarmee elk vertrouwd apparaat in, ook een gestolen cookie; opnieuw instellen geeft een nieuw
device, dus het oude cookie blijft ongeldig. Het token is getekend met een eigen salt
(`accounts.totp_trust.v2`). **Bij de release:** cookies van daarvoor gelden niet meer, iedereen
met 2FA voert één keer opnieuw een code in (besluit van de productowner, checkplan 1a). Geen migratie.

## Go-live nota (belangrijk)

De seed-migratie zet bestaande non-demo staff op 2FA-plicht: bij de **eerstvolgende
login** worden owner/baker/employee naar 2FA-enrollment geleid. Dat is een
rollout-moment, geen stille deploy. Vóór prod:

1. **Korte aankondiging vooraf** naar bestaande tenants.
2. **Recovery-codes + eigenaar-reset** moeten werken (bestaan al, zie
   `docs/features/totp-2fa.md`).
3. Deploy markeren als **"test op feature-server + render-check enforce-pad vóór
   prod"**: bevestig op de feature-server dat de enforce-redirect klopt, dat een
   trusted device de gate overslaat, dat master-uit niemand verplicht, en dat er
   **niets op de kassa-host** rendert.

## Hoe testen

```bash
python manage.py test \
  core.tests_totp_policy \
  accounts.tests_services_totp_scope \
  core.tests_services_totp_policy \
  core.tests_forms_beveiliging \
  core.tests_settings_beveiliging \
  accounts.tests_totp_self_service \
  accounts.tests_services_totp_renewal_nudge \
  accounts.tests_totp_enforcement
```

Dekt: model-defaults + scoping + seed (demo overgeslagen, idempotent), de
enforce-volgorde per tak, de fail-closed service + buitendeur, de Beveiliging-tab
(owner laadt / lagere rol 403 / POST zet policy + logt / master-uit confirm), de
vrijwillige opt-in, en de renewal-nudge-toestanden (FrozenTimeMixin, ADR-0009).
