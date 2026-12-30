# Permanente sessie-intrekking

Een oude sessie mag na deactiveren en heractiveren niet terugkeren. Een verse
Django-login krijgt een snapshot van de actuele security-generatie. De globale
generatie staat in `accounts.UserSecurityState`, los van Django's bestaande
wachtwoordhashcontrole. Een ontbrekende, corrupte of oudere snapshot wordt vóór
OTP en alle applicatierechten geweigerd.

## Globale grens

- `accounts/security_signals.py`: alle bestaande Django-loginroutes en gewone
  `User.save()`-deactivaties gebruiken dezelfde grens. Een profiel- of last_login-save
  roteert niets als `is_active` niet wordt opgeslagen.
- `accounts/services/session_security.py`: gebruikersrij vergrendelen bij stempelen
  en intrekken. Een inactieve gebruiker krijgt geen later bruikbare login.
- Een echte login wisselt altijd de sessiesleutel en wist oude OTP-verificatie en
  kassa-apparaatbinding. Een gekopieerde oude sleutel kan zo niet meeliften op herlogin.
- `accounts/middleware_security.py` draait direct na AuthenticationMiddleware en
  vóór OTP. Globale intrekking wist de sessie en alle sync-/async-usercaches.
- Geen nieuwe loginroute. Geen stil bijwerken van oude snapshots tijdens gewone
  requests of bij een late sessiesave. Andere gebruikers behouden hun sessies.

## Uitrol en grenzen

Migratie `accounts.0018_user_security_state` voegt de security-state-tabel toe.
`accounts.0019_customeraccount_session_generation` en
`core.0090_tenantstaff_session_generation` voegen generatiekolommen toe aan bestaande
relaties. Geen RunPython of RunSQL; bestaande rijen krijgen de velddefault.
De nieuwe code vereist alle drie de migraties. De generatiekolommen hebben geen
database-default: oude workers mogen tijdens de omschakeling geen relaties aanmaken.
Stop daarom writes en workers tijdens migreren en herstart web en workers samen.
Bestaande sessies zonder snapshot moeten één keer opnieuw inloggen. Een oude app
terugplaatsen schakelt deze grens uit en kan geen relaties invoegen zolang de nieuwe
verplichte generatiekolommen blijven staan. Migraties terugdraaien verwijdert de
intrekkingshistorie. Gebruik bij voorkeur een herstelrelease; een rollback vergt een
getest plan voor schrijfcompatibiliteit en ongeldig maken van sessies/trust. De uitrol
is op feature en productie gecontroleerd, live sinds v2.133.3 (4805021ca).
Een rollback is niet uitgevoerd.
Het bewijs staat in docs/plans/archive/PLAN_SECURITY_XLSX_SESSIONS.md.
De generatie is geen credential en bevat geen wachtwoord of persoonsgegevens.

Bulk-update of rechtstreekse SQL op `User.is_active` omzeilt Django-signalen en is
geen ondersteund intrekkingspad. Applicatiedeactivaties gebruiken `save()`.
Inloglinks zijn afzonderlijke credentials en vallen buiten sessie-intrekking.
Persoonlijke apparaatcookies en reset/herstel bouwen op dezelfde generatiegrens voort.

## Verificatie

`accounts.tests_services_session_security`, `accounts.tests_session_deactivation`
en `accounts.tests_auth_backends`: echte oude cookies, beide backends, heractivatie,
late saves, stale User-objecten, gewone herlogin, legacydata en andere gebruikers.
Geen productieaccounts of echte mails voor deze tests gebruiken.

## Grens per bakkerij

De login legt alle actieve staff- en klantrelaties vast met hun rij-id en generatie.
Een nieuw of heractiveerd lidmaatschap geeft een oude sessie geen extra rechten.
Deactivatie roteert de generatie; bij staff doet iedere rolwijziging dat ook.
Een gewone save bewaart de actuele databasegeneratie, ook bij een verouderd modelobject.

Een afwijking maakt de request anoniem voor die bakkerij, inclusief alle rollen van
hetzelfde account. De sessie blijft bestaan voor andere bakkerijen. De controle geldt
ook voor gedeelde API-routes op een shophost. Platformbeheerders hebben een globale
bevoegdheid en worden alleen door de globale gebruikersgrens ingetrokken.

## Persoonlijke 2FA-trust en herstel

De v3-trustcookie bindt aan het bevestigde TOTP-device, de wachtwoordhash en de
globale en tenantgebonden generaties. De view gebruikt de bewezen sessiesnapshot;
een late response kan ingetrokken vertrouwen daardoor niet vernieuwen. Validatie
leest de actuele databasewaarden, ook als een caller een oud User-object heeft.
Oude trustcookies vragen eenmaal een nieuwe 2FA-code.

Een toegestane 2FA-reset trekt alle sessies van de doelgebruiker in dezelfde transactie
in. De enrollmentroute geeft een oude sessie geen nieuwe QR-code. Een geldige
herstelcode trekt eveneens alle sessies en persoonlijke trust in. Alleen de zojuist
bewezen recoverysessie krijgt onder dezelfde gebruikerslock een nieuwe sleutel,
snapshot en OTP-verificatie. Bestaande tenantrechten en kassabinding blijven daarbij
behouden. Een ongeldige of al gebruikte code verandert niets. Enrollment en verificatie
hercontroleren een lopende request onder dezelfde gebruikerslock als reset; een
verwijderd device kan daardoor niet door een late save terugkeren.

## Gedeelde kassatoestellen

PIN-login en wachtwoordlogin met "onthoud mij" bewaren een server-side binding aan
het kassatoestel. Intrekken, intrekken van alle toestellen of verwijderen beëindigt
bestaande gebonden sessies bij het volgende verzoek, ook op een andere host en
zonder devicecookie. Een late sessiesave maakt het toestel niet opnieuw geldig.

Een gewone wachtwoordlogin zonder "onthoud mij" krijgt geen toestelbinding.
Een echte nieuwe login wist een eerdere binding. Het toestel is eigendom van de
bakkerij; deactivatie van de oorspronkelijke aanmelder raakt sessies van andere
medewerkers op dat gedeelde toestel niet. 2FA-herstel behoudt de toestelbinding.

## Concurrentie

De PostgreSQL-proeven verifiëren beide volgordes van login en intrekken, late
sessiesaves, eenmalig gelijktijdig herstelcodegebruik en verificatie tegenover reset.
TenantStaff-save vergrendelt uitsluitend de eigen rij met expliciete lockscope;
modelordering mag geen impliciete User-lock toevoegen en de lockvolgorde omkeren.

## Bestaande regressies

Fixtures kennen rechten toe vóór login of loggen na een bedoelde rolwijziging opnieuw
in. Zo blijven negatieve roltests een ingelogde gebruiker toetsen. Een echte POST-login
na tenantintrekking krijgt een nieuwe cookie en herstelt alleen na credentialcontrole
weer toegang. Rapportcommandtests schrijven hun uitvoer uitsluitend naar tijdelijke mappen.

## Klantaccount op een vreemde host (16 nov 2026)

Een sessie is niet aan een host gebonden: wie bij bakkerij A is ingelogd, kan zijn cookie op de
webshop van bakkerij B zetten en is daar een ingelogde gebruiker zonder lidmaatschap. Daar hoort
hij een gast te zijn. `accounts.utils.get_customer_account` geeft daarom alleen een account terug
dat bij de bakkerij van het verzoek hoort (geen bakkerij op het verzoek: `None`).
`orders/services/webshop_checkout.py` heeft hetzelfde vangnet in
`resolve_checkout_price_context` en `_eigen_account`, zodat prijscategorie, kortingspercentage en
betaalwijzen nooit meereizen naar een andere bakkerij. Test: `api/tests/test_vreemd_klantaccount.py`.
