# Veilige domeinkoppeling

Custom webshop-, backoffice- en kassahosts worden alleen gerouteerd na verificatie.
Staginghosts blijven beschikbaar. Dubbelzinnige hosts worden geweigerd; een niet-lege
Tenant.domain is bovendien hoofdletterongevoelig uniek in de database.

De open onboarding mag uitsluitend door een eigenaar gewijzigd worden. Form en
`onboarding/domain_service.py` controleren bestaande en afgeleide hostnamen; bij
wijziging van domein of hostingmodus vervalt eerdere verificatie. De service
invalideert router- en CSRF-hostcaches na commit. Een router met een warme cache
controleert bij ieder verzoek ook de actuele verificatie van de geselecteerde tenant.

Code: `core/hostnames.py`, `core/middleware.py`, `core/services/host_trust.py`,
`onboarding/domain_service.py`, `onboarding/forms.py`, `onboarding/views/`.
Tests: `core.tests_domain_routing_security`, `onboarding.tests.test_domain_service`.

Uitrol vereist vooraf controle van bestaande custom-domeinen: actieve hosts moeten
terecht geverifieerd zijn en dubbele domeinen moeten eerst expliciet opgelost worden.
De migratie verifieert of herverdeelt bestaande domeinen niet automatisch.

Onboarding wijst POST-verzoeken van medewerkers en afgeronde wizards af (403).
De service controleert rechten opnieuw en houdt identieke expliciete en afgeleide
backoffice-hosts geldig. Test: `onboarding.tests.test_domain_service` (6 scenario's).

## Wisselen na de onboarding: bestelmodule of volledige website

`onboarding.domain_service.wissel_hosting_mode()` zet een webshop na de onboarding om tussen
bestelmodule (`bestellen.{domein}` is de webshop) en volledige website (`{domein}` zelf is de
webshop). `set_onboarding_domain()` weigert na de onboarding, dus daarvoor bestaat deze aparte
deur. Regels, in de service zelf:

- alleen de eigenaar of een superuser;
- alleen `full` of `module`, en alleen met een eigen domein;
- geweigerd zolang `winkel_dicht` aan staat: bij een volledige website heeft de gate geen doel om
  naar door te sturen (`shop/services/winkel_voorbeeld.py::gate_doel`) en zou elke bezoeker de
  dicht-pagina zien;
- dezelfde conflictcontrole als de onboarding (`validate_domain_choice`);
- het domein en `domain_verified` blijven staan; auditregel `hosting_mode_gewisseld` met oud en
  nieuw; daarna de routing- en host-caches leeg, maar alleen in het proces dat de wissel doet.
  Vanuit het commando betekent dat: de webworkers houden hun cache tot 300 seconden (herstart
  web of wacht, zie de runbook).

Uitvoeren gaat via `python manage.py wissel_hosting --tenant <slug> --modus full|module --als
<gebruiker> [--droogloop]` (runbook een intern runbook). DNS en
Cloudflare-regels horen daar niet bij; die staan in de runbook. Tests:
`onboarding/tests/test_services_hosting_wissel.py`.
