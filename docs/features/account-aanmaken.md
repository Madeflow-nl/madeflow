# Account aanmaken zonder bestelling (webshop)

Een klant kan zelf een webshop-account aanmaken zonder eerst te bestellen, via de knop
**"Maak een account aan"** op de login-pagina. Het account ontstaat pas nadat de klant een
link in de mail heeft geopend (email-verified signup), zodat de R1-regel overeind blijft:
een account ontstaat alleen na bewijs dat de aanvrager bij de mailbox kan
(`docs/audit/REDTEAM_2026-08-19.md` R1, `accounts/views/shop_auth.py` `shop_account_setup`).

Dit is een tweede, order-vrije ingang naast de bestaande uitnodiging uit de
bestelbevestigingsmail. Die order-route blijft ongewijzigd. Een derde ingang is de activatielink
van een vaste bestelling als gast (`/vaste-bestelling/activeren/<token>/`,
`shop/views/recurring_activation.py`): ook daar ontstaat het account pas na de klik in de mail, via
`create_consumer_account`, zonder rekeningrecht. Zie `docs/features/vaste-bestelling-als-gast.md`.

## Flow

Zes schermen, visueel anker `docs/mockups/account_aanmaken_knop_flow.html` (akkoord 4 sep 2026).

1. Klant staat op `/account/login/` en ziet onder de inlogknop "Maak een account aan".
2. Klant gaat naar `/account/aanmaken/` (`shop-signup`) en vult alleen een e-mailadres in.
3. `shop_signup_request` (`accounts/views/shop_signup.py`) valideert via `SignupRequestForm`,
   controleert Turnstile en roept `send_signup_link(tenant, email, request)`
   (`accounts/services/consumer_signup.py`).
4. De pagina toont altijd dezelfde bevestiging: "Kijk in je mailbox", met de noot
   "Geen mail, ook niet in je spam? Controleer of je adres goed getypt is en probeer het
   opnieuw." Wat er werkelijk verstuurd is, staat hieronder bij Gedrag per geval.
5. Klant klikt de link naar `/account/activeren/<token>/` (`shop-signup-activate`) en komt op
   "Vul hier je gegevens in": voornaam (verplicht), achternaam, telefoonnummer (beide
   optioneel) en een wachtwoord. Een uitklap legt uit wat er met de gegevens gebeurt.
6. `activate_signup` maakt het klantrecord (of vindt het bestaande), maakt User plus
   CustomerAccount en logt in. Waar de klant daarna heen gaat hangt af van
   `Tenant.welcome_screen_enabled`:
   * **aan**: naar `/account/welkom/` (`shop-welcome`), en de welkomstmail blijft achterwege.
   * **uit**: naar "Mijn bestellingen" met de welkom-parameters (`?welkom=1&dag=&dagnaam=`),
     en de bestaande welkomstmail gaat uit, net als bij de order-route. Zonder bestelling telt
     de voorgestelde herinnerdag vanaf vandaag; de welkom-modal verwacht alle drie de parameters.

Zonder welkomstscherm krijgt de klant twee mails: de activatiemail en daarna de welkomstmail.
Met welkomstscherm is het er één, want het scherm vertelt hetzelfde op het moment dat de klant
er toch al staat. De funnel-test legt beide gevallen vast.

## Woordkeuze

Alles wat de klant leest zegt "aanmaken", niet "activeren": de knop, de schermen en de mail.
De route heet technisch nog `/account/activeren/<token>/`, want die URL staat in verstuurde
mails en verandert niet mee.

## Het welkomstscherm

Aan achter `Tenant.welcome_screen_enabled` (default uit); anders 404, zoals de inloglink dat
ook doet. De bakker stelt zich voor met de foto uit `brandkit.welcome_image` (terugval
`about_image`) en legt in vier punten uit wat het account kan. De bestelherinnering staat
direct op het scherm: zeven dagknoppen die een gewone form-post doen naar dezelfde pagina,
gevalideerd door `WelcomeReminderForm`. Dat is bewust geen JavaScript, en bewust niet het
bestaande reminder-endpoint: dat verwacht JSON uit de browser.

Het vierde punt, over een vaste bestelling met automatische incasso, verschijnt alleen als
`direct_debit_refusal_reason(tenant, customer)` niets teruggeeft. Staat er een poort dicht bij
de bakkerij, dan kan de klant dat vinkje bij het bestellen niet eens zetten en zou de tekst
een deur beloven die op slot zit.

De teksten stelt elke bakkerij zelf in (sinds 10 nov 2026), in Instellingen, tab Teksten,
kaart "De bakker". Die velden verschijnen alleen als het welkomstscherm aan staat:

| Veld (`BrandKit`) | Waar | Leeg |
|---|---|---|
| `bakker_naam` | "Mijn naam is (naam)." voor de introzin | Geen voorstelzin |
| `welkom_intro` | Introzin in de groet | "Ik leg je kort uit wat je kunt met je nieuwe account." |
| `welkom_bestel_uitleg` | Uitleg onder stap 1 | Standaardzin met de bestelgrens |
| `maandbericht_tekst` | Zin bij de maandbericht-keuze op het gegevensscherm | "Stuur me 1x per maand een bericht van de bakkerij." |

De kop van stap 1 komt uit `Tenant.order_cutoff_days`, in woorden: "Bestel twee dagen van
tevoren"; bij 0 "Bestel op tijd". De samenstelling staat in `accounts/services/welkom_teksten.py`;
de standaardzinnen staan als voorbeeld (placeholder) in het instelscherm. Zo bevat de code geen
tekst van een echte bakkerij meer.

## Het maandbericht

Op het gegevensscherm staat, ook achter `welcome_screen_enabled`, een toggle voor het
maandelijkse bericht over de bakkerij, met de zin uit `BrandKit.maandbericht_tekst`. Standaard aan. De keuze landt op
`Customer.monthly_update_enabled`, en `maandbericht` is een echte mailsoort in
`accounts/services/email_preferences.py`, zodat de afmeldknop onderaan de mail werkt. Let op:
de mail zelf bestaat nog niet, alleen de voorkeur.

## Routes

| Pad | Naam | View |
|---|---|---|
| `/account/aanmaken/` | `shop-signup` | `accounts.views.shop_signup.shop_signup_request` |
| `/account/activeren/<token>/` | `shop-signup-activate` | `accounts.views.shop_signup.shop_signup_activate` |

Beide staan in `shop/urls.py`, de aanvraagroute vóór de bestaande token-route
`account/aanmaken/<str:token>/` (`shop-account-setup`, de order-uitnodiging). Die blijft
onaangeroerd; `<str:token>` matcht geen lege segment, dus de twee botsen niet.

De aanvraagpagina bestaat voor elke webshop en staat los van de per-tenant schakelaar van
de inloglink (`Tenant.magic_link_enabled`).

## Token

- `signing.dumps({"scope": "signup", "email": <kleine letters>, "tenant": <tenant_id>}, salt="consumer-signup")`.
- Geldigheid 24 uur (`max_age`), zelfde venster als de order-uitnodiging.
- `load_signup_email(token, tenant)` faalt closed op een ongeldige handtekening, een
  verlopen token, een verkeerde scope en op een token van een andere tenant. Muteert nooit
  iets en geeft dan `None`.
- Het adres reist in kleine letters mee; de klant-lookup gebruikt `iexact`. "Jan@Mail.nl"
  en "jan@mail.nl" komen dus op hetzelfde klantrecord uit.
- Het token is stateless, dus binnen 24 uur herbruikbaar. Een tweede klik loopt alsnog vast
  op de bestaande-account-check: de klant ziet "Er bestaat al een account voor dit
  e-mailadres."

## Gedrag per geval

De pagina toont in alle gevallen exact dezelfde bevestiging. Alleen wat er in de mailbox
belandt verschilt:

| Situatie | Wat er gebeurt |
|---|---|
| Adres onbekend | Activatiemail met de link naar `/account/activeren/<token>/` |
| Adres heeft al een actief account in deze tenant | Wachtwoord-herstel-link naar datzelfde adres (`send_password_link`), geen tweede account |
| Adres is al een `User` bij een andere tenant | Ook een activatielink. `username` is globaal uniek, dus het account kan hier niet ontstaan: klikken loopt fail-closed vast met "Er bestaat al een account voor dit e-mailadres." en een weg naar inloggen |
| Adres bestaat als klantrecord zonder account | Activatiemail; bij activeren koppelt het account aan dat bestaande klantrecord |
| Adres leeg of ongeldig | Het formulier weigert het aan de voordeur, met "Controleer je e-mailadres en probeer het opnieuw." |

Dit is een bewuste afwijking van de inloglink. `docs/features/magic-link-login.md` sluit een
"maak een account"-mail naar onbekende adressen uit voor die route; deze route is er juist
voor, met Turnstile en de ratelimit als rem, en zonder zichtbaar verschil tussen bekend en
onbekend.

## Naamregel

- Voornaam is verplicht op de activeerpagina. Leeg geeft de foutregel "Vul je voornaam in."
- Achternaam is optioneel.
- De klantnaam wordt "Voornaam Achternaam", of alleen de voornaam als de achternaam leeg is.
- `User.first_name` en `User.last_name` worden allebei gezet. De bestaande
  `create_consumer_account` zet alleen `first_name` uit de klantnaam; de signup-service vult
  `last_name` daarna aan.

## Koppeling aan een bestaand klantrecord

`activate_signup` zoekt het klantrecord tenant-gescoopt op e-mailadres via
`get_or_create_customer_by_email` (`customers/services/customer_lookup.py`), dezelfde helper
die de webshop-checkout gebruikt. Gevolgen:

- Bestellingen die de klant eerder als gast plaatste, of die de bakker voor hem invoerde,
  zijn na activeren zichtbaar onder "Mijn bestellingen".
- De ingevulde naam gaat alleen op het klantrecord als dat record nog geen naam heeft. Een
  naam die de bakker zelf invoerde wordt niet overschreven.
- Het e-mailadres op het record wordt wel op de schrijfwijze uit het token gezet (kleine
  letters). Dat moet: `create_consumer_account` bouwt de gebruikersnaam uit `customer.email`,
  en inloggen, wachtwoord-vergeten en de inloglink matchen alle drie exact op `username`.
  Stond er `Jan@Mail.nl` op het record, dan kreeg de klant zonder deze normalisatie een
  account waar hij na die ene sessie niet meer in kon, en waar geen van beide herstelroutes
  hem nog vond. De order-route (`shop_account_setup`) heeft dat gat nog wel; die is hier
  bewust niet aangeraakt.
- De race op twee gelijktijdige aanvragen wordt opgevangen door de constraint
  `unique_customer_email_per_tenant` (`customers/models.py`), met een re-lookup als vangnet.

### Wat de activeerpagina weigert

`activate_signup` is het fail-closed vangnet achter het formulier (ADR-0002 regel 2) en
weigert met een `ValueError`, zonder iets aan te maken:

| Geval | Wat de klant ziet |
|---|---|
| Leeg e-mailadres in het token | "Ongeldige of verlopen link." |
| Lege voornaam | "Vul je voornaam in." |
| Adres is al een `User` (ook bij een andere tenant) | "Er bestaat al een account voor dit e-mailadres." |
| Klantrecord heeft hier al een account (tweede klik op dezelfde link) | "Er bestaat al een account voor dit e-mailadres." |

## Beveiliging

- **Anti-enumeratie**: de aanvraag-view antwoordt altijd hetzelfde, ongeacht of het adres
  bekend is. `send_signup_link` raist nooit en zegt niets over de uitkomst naar buiten.
  Vastgelegd in de tests, niet alleen in de code.
- **Geen timing-orakel**: elke tak verstuurt precies één mail, ook de tak waarin het adres
  elders op het platform al een `User` is. Zou die tak stil terugkeren, dan was hij meetbaar
  sneller dan de twee die een synchrone `send_email` doen, en dat verschil is op een
  ongeauthenticeerd endpoint een orakel: platform-breed, niet eens per tenant. De prijs is
  een activatielink die bij het klikken fail-closed vastloopt; dat is beter dan een klant die
  op "kijk in je mailbox" blijft wachten op post die nooit komt.
- **Turnstile** op de aanvraagpagina, zelfde patroon als de login: veld `turnstile_token` op
  het formulier, `verify_turnstile()` in de view, include `includes/_turnstile.html` in de
  template. Niet geconfigureerd (lokaal, test) betekent doorlaten, net als bij de login.
- **Ratelimit**: `5/h` per IP op de POST van de aanvraag (zelfde als de inloglink en
  wachtwoord-vergeten), `30/m` per IP op de activeerpagina, op alle methodes. Dat laatste
  volgt `shop_password_set` (`accounts/views/shop_auth.py`), de andere token-pagina waar een
  sessie ontstaat.
- **Registry**: `shop-signup-activate` staat als `kind: token` met gate `ratelimit` in
  `tests/auth_entrypoints.json`, met reden. Dat is verplicht voor elke route waar een sessie
  ontstaat (`tests/test_auth_entrypoints.py`). De aanvraagroute start geen sessie.
- **2FA-exempt is niet nodig**: `requires_totp` geeft False voor anoniem en voor elke
  ingelogde gebruiker zonder staff-rol (`accounts/services/totp_scope.py`); een klant heeft
  geen rol. De order-uitnodiging staat om dezelfde reden niet in `EXEMPT_PREFIXES`.
- **Wachtwoord**: `SignupActivateForm` erft `ShopPasswordSetForm` en dus `validate_password()`.
- **Wat het account wel en niet meebrengt.** Kopen op rekening staat altijd uit:
  `allows_on_account` is default False op `CustomerAccount` en deze route zet hem niet.
  De prijscategorie ligt genuanceerder: een nieuw klantrecord krijgt de standaard
  (retail), maar koppelt het account aan een bestaand klantrecord, dan geldt de
  prijscategorie die de bakker daar zelf op zette. Een zakelijke klant die de mailbox
  van zijn eigen klantrecord heeft, kan zichzelf dus een webshop-account met zijn eigen
  afgesproken prijzen geven. Dat is geen aanvalspad (het bewijs van mailbox-toegang
  hoort bij dat record), maar het is wel iets om te weten voordat de per-tenant
  aan/uit-schakelaar definitief wordt afgeschreven: die is nu weggelaten omdat het
  account geen nieuwe rechten schept, en dat klopt alleen voor de kopen-op-rekening-kant.

## Mail

- De activatiemail loopt via `notifications.services.send_email` en dus door
  `apply_tenant_mailgun_routing` (DKIM/SPF per tenant). Geen aparte mailroute.
- Template `templates/notifications/account_welcome.html`, dezelfde als de order-uitnodiging,
  met een eigen context-bouwer die ook werkt zonder klantrecord (naam dan leeg).
- Woordkeuze in alle klant-teksten van deze route is "activeren". De klant activeert zijn
  account; hij maakt geen half account af.

## Waar de code zit

| Onderdeel | Plek |
|---|---|
| Token maken en laden | `accounts/services/consumer_signup.py`: `make_signup_token`, `load_signup_email` |
| Activatielink versturen | `accounts/services/consumer_signup.py`: `send_signup_link` |
| Account activeren | `accounts/services/consumer_signup.py`: `activate_signup` |
| Klant vinden of maken | `customers/services/customer_lookup.py`: `get_or_create_customer_by_email` |
| Mail-context | `notifications/context/account.py`: `build_signup_activation_context` |
| Mailtemplate | `templates/notifications/account_welcome.html`, tak `is_signup` |
| Formulieren | `accounts/forms.py`: `SignupRequestForm`, `SignupActivateForm` |
| Aanvraagpagina | `shop/templates/shop/account/signup.html` (formulier plus "Kijk in je mailbox") |
| Activeerpagina | `shop/templates/shop/account/password_reset_confirm.html`, blok achter `signup_names` |
| Views | `accounts/views/shop_signup.py`: `shop_signup_request`, `shop_signup_activate`, `shop_welcome` |
| Welkomstscherm | `shop/templates/shop/account/welkom.html`, achter `Tenant.welcome_screen_enabled` |
| Dagknop-formulier | `accounts/forms.py`: `WelcomeReminderForm` |
| Redirect na activeren | `accounts/services/consumer_signup.py`: `signup_welcome_redirect_url` |
| Routes | `shop/urls.py`, direct vóór `account/aanmaken/<str:token>/` |
| Registry | `tests/auth_entrypoints.json`, entry `shop-signup-activate` |

De order-route (`accounts/services/consumer_invite.py`, `shop_account_setup`) blijft de
tweelingroute vanaf de bestelbevestiging en is niet gewijzigd. De gedeelde mailtemplate kreeg
een eigen `is_signup`-tak plus een `cta_text` uit de context; zonder die context-waarden
rendert hij precies zoals eerst.

## Hoe te testen

| Bestand | Wat het bewaakt |
|---|---|
| `customers/tests_services_customer_lookup.py` | Klant-helper: vindt op hoofdletters, maakt bij onbekend, vangt de race op de constraint |
| `accounts/tests_services_consumer_signup.py` | Token-rondrit, verlopen en geknoeid token, tenant-mismatch geeft None, neutrale respons in alle drie de gevallen, koppeling aan een bestaand klantrecord met bestelhistorie, tweede klik faalt, hoofdletter-adres door de hele keten |
| `accounts/tests_forms.py` | `SignupRequestForm` en `SignupActivateForm`: geldig, ontbrekend, ongeldig adres, voornaam leeg, achternaam leeg is geldig, wachtwoorden ongelijk, zwak wachtwoord |
| `accounts/tests_signup_views.py` | Routes wijzen naar de juiste views, de order-uitnodiging houdt haar eigen token-route, geknoeid of vreemd token geeft 400 zonder iets aan te maken |
| `accounts/tests_services_welkom_teksten.py` | Welkomstteksten: neutrale standaard zonder naam, naam plus eigen zinnen, dagen in woorden, bestellen op de dag zelf, maandberichtzin; het scherm zonder invulling toont geen bakkerijnamen (`tests_signup_views.py`) |
| `branding/tests_bakker_portret.py` | Ook: de drie welkomstvelden in tab Teksten, alleen zichtbaar met het welkomstscherm aan, opslaan en maximale lengte |
| `accounts/tests_consumer_signup_funnel.py` | Volledige funnel: aanvraag, activatiemail, link, naam plus wachtwoord, ingelogd, bestaande bestelling zichtbaar; bekend en onbekend adres geven byte-voor-byte dezelfde pagina; token van bakkerij A geeft op B de foutpagina |
| `notifications/tests_account_cta.py` | De activatiemail spreekt over activeren en de bestaande welkomstmail houdt haar eigen knoptekst |

Draaien: `python manage.py test accounts customers shop notifications`.

Misbruikscenario's die moeten falen: een token van bakkerij A op de webshop van bakkerij B,
een token ouder dan 24 uur, een token met een aangepast e-mailadres, een tweede activatie met
hetzelfde token, en een aanvraag die aan de respons kan aflezen of een adres bekend is.

## E2E op de feature-server

Nog niet gedaan. De DoD eist hem omdat deze route mail-content raakt (ADR-0005). Vier
scenario's, alle vier op een telefoon-breed scherm:

| # | Scenario | Verwacht |
|---|---|---|
| A | Onbekend adres | Sent-pagina; mail "Activeer je account bij ..."; link; voornaam plus wachtwoord; ingelogd op "Mijn bestellingen" met welkom-modal; daarna de welkomstmail (twee mails totaal) |
| B | Adres met een bestaand account | Exact dezelfde sent-pagina; de mail is een wachtwoord-herstel-link, geen activatielink |
| C | Eén teken in het token gewijzigd | Foutpagina "Ongeldige of verlopen link." met de knop "Opnieuw een link aanvragen" |
| D | Tweede klik op de gebruikte link | "Er bestaat al een account voor dit e-mailadres." |

Vul hierna in: datum, hash in de container, tijd tussen klik en mail, en de
activity-log-regels (`account_activatielink_aangevraagd` en
`consumer_account_created`). Geen e-mailadressen van derden in de plak.

## Wat het niet doet

- Geen per-tenant aan/uit-schakelaar. Komt pas als een bakker erom vraagt.
- Geen aanmeldknop in de webshop-header. De header houdt "Inloggen"; de login-pagina is de
  ingang.
- Geen directe account-link in de bevestigingsmail en geen hint in de checkout. Aparte items.
- Geen nieuwsbrief-opt-in of marketing-consent bij aanmelden. Daar bestaat nog geen systeem voor.
- Een adres dat al een `User` is bij een andere bakkerij op het platform blijft onmogelijk;
  `username` is globaal uniek en dat verandert dit plan niet.
