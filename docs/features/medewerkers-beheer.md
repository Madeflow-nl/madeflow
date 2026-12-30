# Feature: medewerkers-beheer

Het beheer van de mensen die in de backoffice van een bakkerij mogen werken: uitnodigen, rol bepalen, deactiveren en (na dit plan) een verlopen toegang herstellen. Te vinden onder **Instellingen > Bedrijf > Medewerkers** (`/settings/medewerkers/`), zichtbaar en bedienbaar voor eigenaren; lagere rollen krijgen 403 op de tab.

## Rol-ladder

Vier vaste rollen, met een numeriek niveau; een hogere rol kan alles van de lagere. Geen maatwerk-rollen.

| Rol | Niveau | Ziet/doet grofweg |
|---|---|---|
| Kassa | 10 | kassa/verkooppunt |
| Medewerker | 20 | orders, productie |
| Productie | 30 | + recepten, productie-instellingen |
| Eigenaar | 40 | alles, inclusief Instellingen en Facturen |

De rol Productie heette tot 3 dec 2026 "Bakker"; de sleutel in de database blijft `baker`. Bron: `core/models/tenant_staff.py` (`ROLE_CHOICES`, `ROLE_LEVELS`, `role_level`). Toegang wordt afgedwongen via `has_minimum_role`/`has_role`, niet via `is_staff`.

**Zie ook**: of een rol tweestapsverificatie verplicht is, regelt de eigenaar op de naastgelegen tab **Instellingen > Bedrijf > Beveiliging** (`docs/features/2fa-per-rol.md`).

## Acties

- **Uitnodigen** — e-mail + naam + rol; maakt (zo nodig) een `User` met onbruikbaar wachtwoord en een `TenantStaff`-record, en stuurt de passende mail (zie Uitnodigingsflow). Een al bestaand, gedeactiveerd record wordt **heractiveerd**: rol + `invited_at`/`invited_by` worden ververst en er gaat opnieuw een mail uit — de weer-toegang-variant als de persoon al een wachtwoord had, anders de uitnodig-variant.
- **Rol wijzigen** — past de rol aan. **Guard**: de laatste *actieve* eigenaar van een tenant kan niet worden gedegradeerd (anders kan niemand meer bij Instellingen/Facturen). Geweigerd met "Je kunt de laatste eigenaar niet degraderen. Wijs eerst een andere eigenaar aan." Zelfde bescherming als deactiveren.
- **Deactiveren** — zet `is_active=False` (verwijdert nooit), met dezelfde laatste-eigenaar-guard.
- **Toegang herstellen** (resend) — knop op elke *actieve* kaart (`resend_password_link` + `MedewerkerResendForm`) die een verse token-link mailt. Het label beweegt mee met `accepted_at`: leeg = "Uitnodiging opnieuw sturen" (nog nooit ingelogd), gezet = "Nieuwe wachtwoord-link sturen". De afzender/variant volgt dezelfde selector als uitnodigen (eigenaar=MadeFlow, medewerker=bakkerij). Lost het doodlopende pad op van een verlopen uitnodigingslink (72u) of vergeten wachtwoord — zonder hulp van MadeFlow via de server. Fail-closed: op een gedeactiveerde medewerker weigert zowel de form als de service (route = opnieuw uitnodigen). Edge cases: oudere, nog-niet-verlopen links blijven geldig naast de nieuwe (Django-token vervalt pas bij wachtwoord-wijziging of na 72u); dubbel klikken = twee geldige mails — beide acceptabel.

Beide guards staan in twee lagen (ADR-0002): de buitendeur (`MedewerkerRoleForm.clean()` / `MedewerkerDeactivateForm`, nette 400-melding) én de service als fail-closed vangnet. Elke `TenantStaff`-query is tenant-gescoped (ADR-0008): de eigenaar-telling kijkt alleen binnen de eigen tenant.

## Uitnodigingsflow

Elke staff-mail bevat een token-link naar `account/wachtwoord-instellen/<uidb64>/<token>/`; de link is geldig zolang `PASSWORD_RESET_TIMEOUT` (default 72u). Op die view stelt de persoon een wachtwoord in (`validate_password()` wordt aangeroepen) en wordt direct ingelogd.

**Wie mag instellen** (`render_staff_password_set`, gedeeld door backoffice en kassa): alleen een actieve medewerker van de bakkerij van het adres. Een gedeactiveerde medewerker, een inactieve gebruiker, een medewerker van een andere bakkerij en een verzoek op een adres zonder bakkerij krijgen allemaal dezelfde 400 "Ongeldige link." en geen sessie; de melding zegt bewust niet waarom. Tests: `core/tests_password_set_gates.py` en `kassa/tests_password_set.py`.

**Afzender hangt aan de rol** (`_send_staff_mail` in `staff_service.py`):

- **Eigenaar** wordt door MadeFlow onboard → platform-mail namens het platformcontact (`tenant=None`), template `emails/staff_invitation.html`. Afzender, naam, foto en telefoon komen uit `PLATFORM_FROM_NAME`/`PLATFORM_FROM_EMAIL`, `PLATFORM_CONTACT_NAME`, `PLATFORM_CONTACT_PHOTO_URL` en `PLATFORM_SUPPORT_PHONE` (`core/services/platform_contact.py`); leeg = dat blok valt weg en de mail gaat via `DEFAULT_FROM_EMAIL`, zodat de eigenaar zijn link altijd krijgt.
- **Medewerker** (Kassa/Medewerker/Productie) wordt door de baas uitgenodigd → tenant-branded mail van de bakkerij zelf (`tenant=<tenant>`, afzender via `_get_from_email(tenant)` + tenant-mailgun-routing, zoals een bestelbevestiging), template `emails/staff_member_access.html` — zonder de productowner/MadeFlow/wizard-tekst.

De selector kiest daarnaast de uitnodig-variant ("kies een wachtwoord") of de weer-toegang-variant ("je kunt weer inloggen"); die laatste alleen bij heractivatie van iemand die al een bruikbaar wachtwoord had. `send_email` raise't niet bij mislukking maar returnt `False` (en maakt een failure-Alert); de view toont dan een waarschuwings-toast i.p.v. een succesmelding, zodat de UI niet "verstuurd" liegt.

## Waar de code leeft

- `core/services/staff_service.py` — `invite_staff`, `change_role`, `deactivate_staff`, `resend_password_link`; mail-selector `_send_staff_mail` + wrappers `_send_invitation_email` en `_send_owner_password_link_email` (eigenaar/MadeFlow) en `_send_member_access_email` (medewerker/bakkerij), gedeelde `_staff_token_url`.
- `core/forms.py` — `MedewerkerInviteForm`, `MedewerkerRoleForm` (met `clean()`-guard), `MedewerkerDeactivateForm`, `MedewerkerResendForm` (met `clean()`).
- `core/views_settings_medewerkers.py` — `MedewerkersSettingsView` (POST-dispatch op `action`; fouten/waarschuwingen via Django `messages`).
- `templates/settings/_tab_medewerkers.html` — de tab; mails: `templates/emails/staff_invitation.html` + `templates/emails/staff_password_link.html` (eigenaar/MadeFlow), `templates/emails/staff_member_access.html` (medewerker/bakkerij, erft `base_email.html`).
- `bakery_backoffice/urls.py` (`backoffice-password-set`) + `accounts/forms.py:119` — wachtwoord-instellen + validatie.

## Hoe testen

```bash
python manage.py test core.tests_staff_management
```

Dekt service (`InviteStaffTest`, `ChangeRoleTest`, `DeactivateStaffTest`), tenant-isolatie (`ChangeRoleTenantIsolationTest`), de buitendeur (`MedewerkerRoleFormTest`), de view (`StaffManagementViewTest`) en de mail/token (`StaffInvitationEmailTest`, `PasswordSetTokenTest`). De laatste-eigenaar-guard heeft tests op alle drie de lagen: `test_change_role_last_owner_raises` (service), `test_form_blocks_last_owner_demotion` (form), `test_post_change_role_last_owner_shows_error` (view).

## Niet doen

Rol-condities in templates altijd via de context-variabele `staff_level`, **nooit** `request.staff` direct: `request.staff` is bewust `None` voor superusers en demo-tenants, waardoor een rol-conditie daarop hen ten onrechte uitsluit. Dit was de superuser-sidebar-bug (hotfix 31169cb0 op main); zie de Tripwire in `docs/plans/PLAN_MEDEWERKERS_GATEN.md`.

## Deactiveren trekt kassa-apparaten in (audit 23 nov 2026, POS-2)

`deactivate_staff` trekt ook de vertrouwde kassa-apparaten in die de medewerker bij deze bakkerij
heeft aangemeld; anders hield een oud-medewerker zijn pincode-scherm.
