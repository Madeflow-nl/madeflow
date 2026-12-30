# Feature: wachtwoord vergeten (medewerkers)

Een medewerker die zijn wachtwoord kwijt is vraagt zelf een nieuwe link aan, zonder de eigenaar. Dit document
groeit mee met de bouw: de link, de instelroute, het formulier, de aanvraagservice, de mail en het aanvraagscherm
en de link op het inlogscherm staan er (NL-3a, NL-3b, NL-3c, NL-4, NL-5a, NL-5b). "Wachtwoord vergeten?" onder
het inlogformulier van de backoffice (`templates/auth/login.html`) opent het aanvraagscherm; het inlogscherm van
de kassa heeft die link niet.
Voor webshopklanten bestaat een eigen route (`accounts/views/shop_auth.py`), die hier buiten valt.

## Twee soorten links

Beide komen uit op dezelfde instelroute en zien er hetzelfde uit (`.../wachtwoord-instellen/<uid>/<token>/`).

| Soort | Wie maakt hem | Geldig | Generator |
|---|---|---|---|
| Uitnodiging en "nieuwe link sturen" door de eigenaar | `staff_service.invite_staff`, `resend_password_link` | drie dagen (`PASSWORD_RESET_TIMEOUT`) | `default_token_generator` |
| Wachtwoord vergeten, door de medewerker zelf aangevraagd | de worker bij het renderen van de mail (NL-4) | één uur | `staff_forgot_token_generator` |

De soorten zijn niet uitwisselbaar: elke generator heeft een eigen vaste `key_salt`, dus de handtekening van de
ene klopt nooit voor de andere. De salt is geen geheim; de sleutel is `SECRET_KEY`. `PASSWORD_RESET_TIMEOUT`
blijft globaal drie dagen (ook de webshop leunt erop); het ene uur zit in de generator zelf.

Een link is eenmalig: in de handtekening zitten het wachtwoord en de laatste login van de gebruiker, dus na het
instellen van een wachtwoord is hij op. Het tijdstip vooraan in het token is mee ondertekend; wie het ophoogt om
een verlopen link te verjongen krijgt een ongeldige handtekening. De leeftijd wordt in UTC gerekend, zodat de
wissel tussen zomer- en wintertijd een link van één uur niet verlengt of direct laat verlopen.

## Waar de controle zit

`accounts/views/backoffice_crud.py::render_staff_password_set`, gedeeld door de backoffice
(`/account/wachtwoord-instellen/...`) en de kassa (`/wachtwoord-instellen/...`):

1. het token is een geldige uitnodiging of een geldig vergeten-token, anders 400 "Ongeldige of verlopen link.";
2. de gebruiker is een actieve medewerker van de bakkerij van het adres (`TenantStaff` en `User` actief), anders
   400 "Ongeldige link."; een adres zonder bakkerij is ook 400;
3. het nieuwe wachtwoord gaat door `validate_password()` (`ShopPasswordSetForm`).

De meldingen zeggen bewust niet welke soort link het was of waarom hij geweigerd is. De host per rol (Kassa en
Medewerker naar de kassa, Bakker en Eigenaar naar de backoffice) bepaalt `staff_service._staff_token_url`, voor
beide soorten gelijk; die neemt de generator en de geldigheid als parameter.

## De aanvraag

Buitendeur: `accounts/forms.py::StaffPasswordForgotForm` (`email` met dezelfde strenge e-mailregel als de webshop,
`turnstile_token` dat de view in NL-5a bij Cloudflare toetst). Daarachter
`core/services/staff_password_forgot.py::request_staff_password_link(tenant, email, request)`.

**Zoekregel.** Binnen de bakkerij van het adres (`TenantStaff.objects.for_tenant`), op het e-mailadres van de
gebruiker, zonder onderscheid in hoofdletters en zonder spaties eromheen, alleen actieve medewerkers met een
actieve gebruiker. Er moet precies één treffer zijn. Geen treffer, twee medewerkers met hetzelfde adres, een
medewerker van een andere bakkerij, een gedeactiveerde medewerker, geen bakkerij of een leeg adres: er gebeurt
niets. De mail gaat altijd naar het adres dat bij de medewerker is opgeslagen, nooit naar de invoer.

**Neutraal antwoord.** De service geeft niets terug en raist niet, ook niet als het klaarzetten mislukt (dat
wordt gelogd als `staff_password_forgot_enqueue_failed`). De view kan dus niet anders dan in alle gevallen
hetzelfde antwoord tonen. Alleen bij een treffer komt er een regel in het activiteitenlog
(`staff_password_forgot_requested`, zonder actor, met het IP-adres van het verzoek).

**Wachtrij.** Bij een treffer gaat na de commit één taak de wachtrij in (`mail_type="staff_password_forgot"`,
`context_ids={"staff_id": ...}`, een sleutel die per aanvraag uniek is). Geen token, geen link en geen adres
buiten `recipient` in de taakargumenten: de worker zoekt de medewerker opnieuw op, toetst opnieuw of hij actief
is en maakt dan pas de link. De taal is die van de medewerker (`context_voor_queue(staff=...)`); staat
`MAIL_CONTEXT_EMISSION` uit, dan valt een niet-Nederlandse mail terug op Nederlands en gaat de aanvraag gewoon
door. Waarom de wachtrij en niet direct: zie `docs/features/email-queue.md`.

Elke aanroep van de service levert een mail op; het afremmen van herhaalde aanvragen doet de view.

## Het aanvraagscherm

Route `/account/wachtwoord-vergeten/` (`backoffice-password-forgot`, `bakery_backoffice/urls.py`), view
`accounts/views/backoffice_password_forgot.py`, template `templates/auth/password_forgot.html` op
`_auth_base.html`. Alleen op het adres van de backoffice; de kassa heeft deze route niet. Het beeld is door de
eigenaar goedgekeurd op 3 dec 2026 (`mockup_wachtwoord_vergeten.html`, schermen a, b, c, d en f; scherm e
vervalt, na het instellen gaat de medewerker direct naar binnen en vraagt tweestaps zoals altijd de code).

| Toestand | Wanneer | Status |
|---|---|---|
| Formulier | openen, of ongeldige invoer (fout bij het veld, `aria-invalid` en `aria-describedby`) | 200 |
| Verstuurd | elke geldige aanvraag, bekend adres of niet; het adres wordt niet teruggetoond | 200 |
| Te vaak geprobeerd | een van de twee remmen hieronder; het formulier is weg | 429 |
| Beveiligingscontrole mislukt | Turnstile weigert | 403 |

**Altijd hetzelfde antwoord.** Voor een bekend en een onbekend adres is het antwoord byte voor byte gelijk
(getoetst). De view maakt geen sessie en stuurt nergens heen; een `next` in het verzoek doet niets.

**Twee remmen** (`django_ratelimit`, zonder `block`, zodat het scherm zelf de uitleg toont):
- per IP-adres vijf POSTs per uur (`IP_RATE`), ook ongeldige;
- per ingevuld adres binnen de bakkerij drie aanvragen per uur (`ADRES_RATE`), ongeacht het IP-adres. Zo kan
  niemand één medewerker blijven mailen door van aansluiting te wisselen. De rem telt de invoer en niet of het
  adres bestaat: een onbekend adres loopt tegen precies dezelfde grens aan.

Na een rem wordt de service niet aangeroepen. Een link uit een eerdere mail blijft werken; dat staat op het scherm.

**Turnstile.** De view toetst het token met `api/turnstile.py::verify_turnstile`, zoals de webshop. Weigert
Cloudflare, of ontbreekt het token terwijl de sleutel is gezet, dan volgt 403 en wordt de service niet
aangeroepen. Zonder `TURNSTILE_SECRET_KEY` slaat `verify_turnstile` de toets over (lokaal en in tests); de
uitrol waarschuwt daar bij het opstarten voor (`settings/deploy.py`) en de twee remmen gelden dan nog steeds.

**Link verlopen.** `templates/auth/password_set.html` toont bij een link die niet (meer) werkt één uitleg,
"Deze link werkt niet meer. Een link werkt een uur en maar één keer.", met de knop "Nieuwe link aanvragen" naar
het aanvraagscherm. De oude zin "Neem contact op met de eigenaar van de bakkerij" is weg. De kassa-variant
(`kassa/templates/kassa/password_set.html`) is niet gewijzigd.

## De mail

Mailtype `staff_password_forgot`, renderer `notifications/email_queue/_renderers_staff.py::render_staff_password_forgot`,
template `templates/emails/staff_password_forgot.html` (opbouw van de bestaande mail "Kies een wachtwoord":
huisstijl van de bakkerij, één knop, onderaan waarom je de mail krijgt, geen afmeldknop). Tekst en onderwerp
zijn door de eigenaar bevestigd op 3 dec 2026 (`docs/commitplan/backoffice_nalooplijst/mockup_wachtwoord_vergeten.html`,
blok 3): Nederlands en Engels zoals getekend, Duits in de du-vorm, Frans in de vous-vorm.

**Wat de worker opnieuw toetst.** De renderer zoekt de medewerker binnen de bakkerij van de taak en toetst
opnieuw of `TenantStaff` en `User` actief zijn. Een medewerker van een andere bakkerij, een onbekende pk of
iemand die tussen de aanvraag en het verzenden is gedeactiveerd: `MailPermanent`, dus geen mail en geen nieuwe
poging. Pas daarna wordt de link gemaakt (`_staff_token_url` met het vergeten-token, één uur, host per rol).

**Aanhef.** "Hoi <voornaam>,"; zonder voornaam de volle naam, en anders het e-mailadres. Nooit een lege aanhef.

**Taal.** De taal van de medewerker (`TenantStaff.language_preference`), vastgelegd bij de aanvraag; de taal
van het scherm waarop de aanvraag is gedaan telt niet. Zolang `MAIL_CONTEXT_EMISSION` uit staat draagt de
wachtrij geen taal: de aanvraag gaat dan gewoon door en de mail is Nederlands, ook voor een medewerker met een
andere taal (getoetst in `notifications/tests_language_staff_password_forgot.py`).

In het mailoverzicht heet het type "Wachtwoord vergeten (medewerker)" (`email_type_labels.py`).

## Hoe testen

```bash
python manage.py test core.tests_services_staff_forgot_token core.tests_password_set_gates kassa.tests_password_set
python manage.py test accounts.tests_forms_staff_password_forgot core.tests_services_staff_password_forgot
python manage.py test notifications.tests_renderer_staff_password_forgot notifications.tests_language_staff_password_forgot notifications.tests_renderer_tenant_guards
python manage.py test accounts.tests_views_staff_password_forgot accounts.tests_language_staff_password_forgot accounts.tests_language_wachtwoord_instellen
```

`accounts/tests_views_staff_password_forgot.py` toetst het scherm: gelijk antwoord, de bakkerij van het adres,
fout bij het veld, Turnstile, de twee remmen (met `RATELIMIT_ENABLE=True`), geen sessie, geen route op de kassa
en de hele keten tot en met de tweestaps-controle. Met de hand: open `/account/wachtwoord-vergeten/` op de
backoffice, vraag een link aan voor een adres dat bij niemand hoort en kijk of het scherm "Kijk in je mail."
toont. Lokaal staat de ratelimit uit (`settings/dev.py`).

De twee `notifications`-modules toetsen de mail: inhoud, link per rol die de instelroute aanneemt, geen mail voor
een andere bakkerij of een gedeactiveerde medewerker, en de vier talen. Ze roepen de renderer aan; er gaat geen
mail uit.

`core/tests_services_staff_forgot_token.py` toetst het token (één uur, niet uitwisselbaar, eenmalig, gemanipuleerd
tijdstip, host per rol); de andere twee toetsen de route op beide adressen.
`accounts/tests_forms_staff_password_forgot.py` en `core/tests_services_staff_password_forgot.py` toetsen het
formulier en de aanvraag (zoekregel, andere bakkerij, alleen ID's in de taak, niets binnen het verzoek).

## Getest op de testomgeving

Nog niet gedaan. De proef van begin tot eind op de testomgeving moet nog gebeuren, na een uitrol door de
eigenaar: met het testaccount een link aanvragen, de mail ontvangen, de link openen, een wachtwoord instellen en
inloggen met tweestaps; daarna dezelfde link nogmaals openen (geweigerd) en een onbekend adres aanvragen (zelfde
scherm, geen mail). Het resultaat komt hier als log-plak, zonder adres, token of link. Geen aanvraag voor een
adres van een echte medewerker.
