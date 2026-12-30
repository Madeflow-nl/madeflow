# Demo auto-login (one-click demo-link)

## Wat het doet
Een prospect krijgt in een demo-uitnodiging een link waarmee hij met één klik in de backoffice van zijn demo-bakkerij komt, zonder wachtwoord. De link is 7 dagen geldig. Is de link verlopen, geknoeid of ongeldig, dan ziet de bezoeker een nette pagina "Deze demo-link is verlopen of ongeldig" met een mailto-knop om een nieuwe aan te vragen.

## Waarom het bestaat
Demo-uitnodigingen moeten drempelloos zijn (geen account-setup voor de prospect het product gezien heeft), maar een eeuwig geldige, ongecontroleerde login-link is een beveiligingsrisico. Deze feature houdt de drempel laag en sluit tegelijk misbruik uit: alleen een geldige, recente, expliciet als demo bedoelde link voor een actieve niet-superuser logt in.

## Waar de code leeft
- `accounts/views/tokens.py` → `demo_auto_login` (de verifier) + `DEMO_AUTO_LOGIN_MAX_AGE = 7 * 86400`. Guards: scope-claim `"demo"`, `is_active`, geen superuser, max_age 7 dagen, `@ratelimit(key="ip", rate="30/m", method="GET", block=True)`. `_demo_link_expired()` rendert de uniforme weiger-pagina (status 400).
- `templates/accounts/demo_link_expired.html` → standalone verlopen/ongeldig-pagina met mailto naar support@madeflow.nl.
- De 3 token-generatoren zetten `signing.dumps({"uid": ..., "scope": "demo"})`:
  - `platform_admin/views_onboard.py` (admin-onboarding URL)
  - `onboarding/services.py` (demo-uitnodigingsmail)
  - `onboarding/management/commands/send_demo_invite.py` (CLI dry-run)
- `accounts/tests_demo_auto_login.py` → `DemoAutoLoginTests`.

## Hoe je het test
```
python manage.py test accounts.tests_demo_auto_login
```

Test namen:
- `test_valid_demo_token_logs_in` - geldig demo-token logt in en redirect naar /.
- `test_token_without_scope_rejected` / `test_token_with_shop_scope_rejected` - verkeerde of ontbrekende scope wordt geweigerd.
- `test_inactive_user_rejected` / `test_superuser_rejected` - inactieve user en superuser worden geweigerd.
- `test_invalid_token_shows_expired_page` / `test_expired_token_shows_expired_page` - ongeldig/verlopen token toont de verlopen-pagina.

## Persoonlijke invite-tekst (warme leads)
De uitnodigingsmail (`emails/demo_invite.html`, verstuurd via `send_demo_invite` in `onboarding/services.py` en het gelijknamige command) heeft optionele override-velden zodat een warme lead een eigen aanhef krijgt zonder dat de standaard-invite verandert:
- `subject` — mail-onderwerp (standaard: "Je demo-webshop voor <tenant> staat klaar").
- `preheader` — de inbox-previewregel naast het onderwerp (standaard: "Je eigen demo staat klaar, met je eigen producten erin.").
- `intro_line` — de regel onder "Hoi <naam>,".
- `lead_paragraphs` — **lijst**; elk item wordt een eigen gestylede `<p>` (zo blijft de tekst in nette alinea's i.p.v. één blok). Op de CLI: `--lead-paragraph` meerdere keren opgeven (`action="append"`).
- `closing_line` — de afsluitregel (bv. een concrete belafspraak i.p.v. "ik bel je volgende week").

Blijft een veld leeg, dan valt het template terug op de standaardtekst (if/else met defaults). De admin-onboarding (`platform_admin/views_onboard.py`) gebruikt geen overrides en blijft dus ongewijzigd.

## Wat je hier niet moet doen
- **Niet** `shop_auto_login` samenvoegen met `demo_auto_login` of een gedeelde token-helper bouwen; de lichte duplicatie is bewust (Optie B), het werkende shop-pad blijft ongemoeid.
- **Niet** de scope-namen verwarren: shop-tokens dragen `scope:"shop"`, demo-tokens `scope:"demo"`. Een demo-verifier mag nooit een shop-token accepteren en omgekeerd.
- **Niet** een nieuwe demo-token-generator toevoegen zonder de `scope:"demo"`-claim; zonder scope wordt de link na deploy geweigerd (fail-closed).
- Let op: reeds verstuurde demo-links van vóór deze wijziging (uid-only, geen scope) worden geweigerd; dat is geaccepteerd, want de verlopen-pagina biedt de mailto-route naar een nieuwe link.
- Let op: de weiger-respons is bewust uniform (status 400, zelfde pagina) voor alle faal-redenen, zodat niet lekt welke check faalde.

## Token gebonden aan bakkerij en wachtwoord (audit 23 nov 2026, ISO-3)

Het token draagt nu de tenant (`tid`) en een vingerafdruk van de wachtwoord-hash (`pw`), gemaakt
en gecontroleerd in `accounts/services/demo_login.py`. Het werkt alleen op de host van die
bakkerij en vervalt zodra de gebruiker een (ander) wachtwoord instelt. Tokens van vóór deze
wijziging missen `tid` en worden geweigerd: een al verstuurde uitnodiging moet opnieuw. Voor een
echte bakkerij blijft de link wachtwoordloos tot de eigenaar zelf een wachtwoord kiest.
