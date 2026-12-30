# Feature: e-mailvoorkeuren + afmelden + magic link (één Customer-token)

Een klant kan zich afmelden voor de ongevraagde mails (bakherinnering, bestelherinnering, review-verzoek) en beheert al zijn e-mailvoorkeuren zelf in zijn account; de productowner verwerkt een telefonische afmelding op de klantkaart. Alles draait op **één** token op de klant (`Customer.email_pref_token`); het oude account-token wordt niet doorontwikkeld. Wordt in losse commits opgebouwd; dit document beschrijft het datamodel (COMMIT_1) plus het ontwerp van de lagen die er nog op volgen.

## Wat

Drie additieve velden op `Customer` (`customers/models.py`):

- `baking_reminder_enabled = BooleanField(default=True)`: klant wil bakherinneringen ontvangen.
- `review_request_enabled = BooleanField(default=True)`: klant wil review-verzoeken ontvangen.
- `email_pref_token = UUIDField(default=uuid4, unique=True)`: één onraadbaar token voor alle mail-toestemming-flows (afmelden per mailsoort, en de opt-in-links in de consumer-welkomstmail).

Beide toggles staan default aan: bestaande en nieuwe klanten ontvangen deze mails tenzij ze zich afmelden.

## Waarom

Notion-tracker "Feature: afmeld-link in bakherinnering email (token-infra bestaat al)". Een licht geirriteerde webshop-klant wil in 1 klik vanaf een herinnerings-mail af, zonder wachtwoord. De toestemming-flows verspreid over twee tokens (`CustomerAccount.reminder_unsubscribe_token` + ad-hoc links) worden vervangen door één token op de klant, zodat afmelden, opt-in en magic-link-voorkeuren consistent werken en ook voor klanten zonder account (bak/review-toggles leven op `Customer`, niet op het account).

## Waar de code leeft

- **Datamodel (COMMIT_1, dit commit)**: de drie velden hierboven + migratie `customers/migrations/0014_email_preferences.py` (3-staps, additief: `AddField` token nullable -> `RunPython`-backfill per rij met `uuid4()` -> `AlterField` naar `null=False, default=uuid4`; nooit unique+default in één `AddField` op een gevulde tabel). Plus de **token-rotatie** in `Customer.save()`.
- **Guard + verstuur-wrappers (COMMIT_2)**: `notifications/services/preferences.py` met `customer_wants(email_type, customer)`; de twee commands en `resend.py` filteren via de guard.
- **Token-endpoints (COMMIT_3)**: afmeld-bevestigpagina per mailsoort (GET toont, POST muteert) + magic-link doel-whitelist + Sentry-URL-scrub.
- **Instellingen-pagina (COMMIT_4)**: e-mailvoorkeuren-blok op `/account/instellingen/` (serializer + service + UI).
- **Mail-footer + uitrol (COMMIT_5/6)**: `{% block email_footer %}` in `templates/emails/base_email.html` + partial `_footer_actions.html`; oude afmeldbare mails omgezet naar het nieuwe token.
- **Backoffice-klantkaart (COMMIT_7)**: mailvoorkeuren tonen én bewerken.

## Token-rotatie: waarom in `Customer.save()` en niet de service-laag

Het token roteert **alleen** wanneer het e-mailadres van de klant wijzigt (zodat al verzonden mails naar het oude adres niet bij de voorkeuren van het nieuwe adres kunnen). Het plan formuleerde deze hook in de service-laag, maar `Customer.save()` is de **enige plek die alle schrijfroutes dekt** (shop-profiel, backoffice, imports, shell). Een service-functie zou door imports of admin-bewerkingen omzeild worden. Daarom zit de rotatie als chokepoint in het model:

- `__init__` neemt een snapshot `_original_email` (guard via `get_deferred_fields()` zodat een deferred-load nooit een extra query triggert).
- `save()` roteert als de rij al bestaat (`self.pk`), het e-mailadres echt mee-opgeslagen wordt (`update_fields`-bewust) én het adres wijzigde. Bij een partiële save wordt `email_pref_token` aan `update_fields` toegevoegd zodat de rotatie persisteert.

Er is **geen** rotatie per afmelding (dat zou links in andere recente mails breken).

## Guard en verstuur-paden (COMMIT_2)

`notifications/services/preferences.py` bevat de guard `customer_wants(email_type, customer) -> bool` plus de drie verhuisde wrappers (`send_baking_reminder`, `send_review_google`, `send_review_rating`). Elke wrapper checkt de guard als eerste stap en weigert fail-closed (return False, geen mail) als de klant de betreffende toggle uit heeft. `customer_wants` kent alleen de afmeldbare types; onbekende (transactionele) types geven altijd `True`.

Twee lagen (ADR-0002):

- **Laag 1 (efficiency)**: de commands `send_baking_reminders` en `send_review_requests` filteren hun queryset extra op `customer__baking_reminder_enabled=True` resp. `customer__review_request_enabled=True`, zodat afgemelde klanten niet eens geïtereerd worden.
- **Laag 2 (fail-closed vangnet)**: de guard in de wrapper dekt callers die laag 1 overslaan - met name `resend.py` (de mail-tab-resend van `review_rating` resolvet de send-functie nu uit `preferences`, dus een resend naar een afgemelde klant verstuurt niets) en de Django shell.

De drie wrappers zijn weg uit `notifications/services/__init__.py` (dat netto krimpt); er is bewust **geen** re-export/compat-laag - alle call-sites (2 commands, `resend.py`, 2 bestaande testbestanden) importeren expliciet uit de nieuwe module.

De **demo-preview** (`api/views/demo.py`) roept de context-builders + `send_email` direct aan en raakt deze wrappers niet, dus die houdt bewust **geen** guard (een tenant kan in de demo elk mailtype voorbekijken).

## Afmeldpagina + magic-link-doel + Sentry-scrub (COMMIT_3)

**Publieke afmeldpagina** op het Customer-token, route `account/mail/afmelden/<token>/<soort>/` (`shop-mail-unsubscribe`), view `accounts/views/email_preferences.py::mail_unsubscribe` (`@ratelimit 30/m` per IP):

- **GET** rendert alleen de bevestigpagina (`shop/templates/shop/account/mail_afmelden.html`) - een mail-scanner die de link prefetcht mag NIET afmelden.
- **POST** voert de afmelding uit via de `UnsubscribeConfirmForm` (buitendeur) + de service `accounts/services/email_preferences.py::unsubscribe` (fail-closed vangnet).
- **Soorten** (`SOORT_LABELS`, één bron voor Form-choices én copy): `bak` → `baking_reminder_enabled=False`, `review` → `review_request_enabled=False`, `bestelherinnering` → `account.reminder_days=[]` (vereist een account; zonder account een neutrale pagina, geen crash).
- **Neutrale pagina** voor élke faalreden (ongeldig/onbekend token, verkeerde tenant, onbekende soort) - identieke 400-pagina zodat niet lekt welke tokens bestaan. Lookup is tenant-scoped (`Customer.objects.get(email_pref_token=..., tenant=request.tenant)`), patroon van `demo_auto_login` + `Order.get_by_tracking_token`.

**Magic-link-doel**: `shop_auto_login` (`accounts/views/tokens.py`) accepteert optioneel `?doel=` via de `MagicLinkDoelForm`-whitelist: `instellingen` → `shop-settings`, al het andere (leeg/onbekend/vrije URL) → `shop-products`. Alleen interne route-aliassen, dus geen open-redirect (daarom is `url_has_allowed_host_and_scheme` hier niet nodig). Het doel loopt via een Form omdat de `check_no_raw_post_get`-hook rauwe `request.GET.get` weert.

**Sentry-scrub**: `core/sentry_filter.py` maskeert het token in URLs onder `_TOKEN_URL_PREFIXES` (`/account/auto-login/`, `/account/mail/afmelden/`, `/account/herinnering/`) tot `.../prefix/[token]` + dropt de query, zodat een geldig login/afmeld-token niet naar Sentry lekt. Generiek lijstje: volgende magic-link-features zijn automatisch geborgd.

## E-mailvoorkeuren-blok op de instellingen-pagina (COMMIT_4)

`/account/instellingen/` krijgt het blok "E-mailvoorkeuren": de weekdag-grid voor de bestelherinnering + twee toggles (bakherinnering, review-verzoek) + één opslaan-knop. Alle drie de voorkeuren gaan in één POST naar het **DRF-endpoint** `account/instellingen/email-voorkeuren/` (`shop-email-preferences`), view `accounts/views/email_preferences.py::email_preferences_update`:

- **`@api_view(["POST"])` + `@permission_classes([IsAuthenticated])`** (eerste DRF-view in accounts; `REST_FRAMEWORK={}` -> default SessionAuthentication, dus de sessie-klant is authenticated). Scope't expliciet op het eigen account binnen `request.tenant` (anders 403).
- **Buitendeur** = `accounts/serializers.py::EmailVoorkeurenSerializer`: `reminder_days` (ints 0-6 via `validate_reminder_days`, lege lijst = bestelherinnering uit), twee verplichte booleans, en `validate()` weigert onbekende velden (DRF negeert die standaard).
- **Service** = `accounts/services/email_preferences.py::update_email_preferences`: schrijft `reminder_days` op CustomerAccount en de toggles op Customer met `update_fields=["baking_reminder_enabled","review_request_enabled"]` (zónder `email`, dus de token-rotatie in `Customer.save()` blijft ongemoeid - de bewuste tripwire). Herhaalt de dagen-validatie fail-closed.
- **UI** (`instellingen.html` + `static/js/account-bestellingen.js`): de Alpine-`reminderSettings` is uitgebreid met de twee toggle-states en `savePreferences()` (één POST). Inline statusmelding "Opgeslagen" (3s) of bij fout "Opslaan is niet gelukt, probeer het opnieuw". De vier bestaande banner-reminder-endpoints blijven ongewijzigd; alleen de instellingen-pagina stapt over op het nieuwe endpoint (`/account/herinnering/update/` blijft bestaan).

**Hoe testen (COMMIT_4)**: `accounts/tests_serializers.py` (serializer: dagen 0-6/type/onbekend veld/lege lijst/verplichte toggles), `accounts/tests_services_email_preferences.py` (`UpdateEmailPreferencesServiceTests`, incl. token-roteert-niet), `accounts/tests_email_preferences.py` (`EmailPreferencesEndpointTests`: anoniem 403, happy path, 400 op ongeldige dagen/onbekend veld, ingelogd-zonder-account 403; `EmailPreferencesTenantIsolationTests`: account op andere tenant-host 403).

## Footer-acties-block + token-omzetting (COMMIT_5)

`templates/emails/base_email.html` heeft een additief `{% block email_footer_actions %}` (boven de bestaande hardcoded footer) met als default `{% include "emails/components/_footer_actions.html" %}`. De partial rendert e-mail-veilig (geneste tabellen + inline styles) de v3-knopjes: "Afmelden" alleen bij `afmeld_url`, "E-mailvoorkeuren" alleen bij `voorkeuren_url`, leeg blok zonder beide.

De links komen uit `notifications/context/_footer.py::build_footer_context(customer, tenant, *, afmeld_soort)`:
- `afmeld_url` → de publieke afmeldpagina op het Customer-token (COMMIT_3), per `EMAIL_TYPE_TO_SOORT`-mapping.
- `voorkeuren_url` → magic-link (`make_shop_auto_login_token` + `?doel=instellingen`), alleen bij een **actief** account. Max 1 extra query (account-lookup op het al geladen customer-object).

`build_email_context` kreeg een keyword-only `email_type=""` en roept de helper aan; de drie afmeldbare context-builders (`build_baking_reminder_context`, `build_review_google_context`, `build_review_rating_context`) passeren hun type. `build_order_reminder_context` roept de helper direct aan (soort=`bestelherinnering`) en bouwt **niet meer** de oude unsubscribe-URL; `order_reminder.html` erft nu het footer-block.

**Stand**: de vier afmeldbare mails (bakherinnering, 2x review, bestelherinnering) draaien op het **nieuwe** token. De deprecated `shop_unsubscribe` + `reminder_activate_view` blijven als achterdeur (alleen een deprecated-comment).

**Uitgesteld naar COMMIT_6** (bewust): (1) de welkomstmail-opt-in (gebruikt nog het oude token via `reminder_activate_view`; vergt een nieuw opt-in-endpoint); (2) het leeg-overschrijven van het footer-block voor de "geen footer"-mails (baker-mails, account_welcome, staff_invitation) + de feature-server-E2E (ADR-0005).

## Footer-indeling per mail (enige bron — akkoord van de productowner 2026-06-11)

Welke mail welke knoppen in de footer krijgt:

| Categorie | Knoppen | Mails |
|---|---|---|
| Afmelden + voorkeuren | "Afmelden" + "E-mailvoorkeuren" | `baking_reminder`, `review_request_google`, `review_request_rating`, `order_reminder` (omgezet naar nieuw token) |
| Alleen voorkeuren | "E-mailvoorkeuren" (magic link) | `order_confirmed_pickup/delivery`, `order_confirmation_on_account`, `ready_for_pickup`, `order_shipped`, `consumer_welcome`, `payment_received_on_account`, `payment_failed`, `checkout_reminder`, `payment_reminder`, `order_cancelled`, `order_modified`, `pickup_date_changed`, `pickup_location_changed`, `auto_recurring_order_created` |
| Geen footer | — | `staff_invitation` (+ overige `base_email_madeflow`-mails), `invoice_reminder` + `invoice_email` + `credit_note_email` (zakelijk, leeg-override), `account_welcome` (wachtwoord-set-link, leeg-override), alle `baker_*`/MadeFlow-interne mails (eigen context, geen footer) |

> **consumer_welcome opt-in-links**: de weekdag-activatielinks in de welkomstmail lopen nog via `reminder_activate_view` op het **oude** token (deprecated achterdeur). Omzetten naar het Customer-token is een follow-up (vergt een nieuw opt-in-endpoint), tracker-item f488.

## Matrix-verificatie (COMMIT_6)

De volledige matrix is geverifieerd in `notifications/tests_footer.py`:
- `TransactionalFooterMatrixTests` - transactionele klantmails tonen de voorkeuren-knop (bij actief account) en NOOIT een afmeld-knop.
- `GeenFooterOverrideTests` - `invoice_reminder`/`invoice_email`/`credit_note_email`/`account_welcome` tonen geen footer-knop, ook al heeft de context een `voorkeuren_url` (leeg-override werkt).
- `NoAccountFooterTests` - klant zonder account krijgt geen footer-knoppen (geen dode magic-link).

De 4 uitzonderingen overriden `{% block email_footer_actions %}{% endblock %}` leeg; de overige base_email-mails erven het default-block. `base_email_madeflow`-mails hebben het block niet.

## Feature-server E2E-draaiboek (ADR-0005, mail-content) - ROOD-stap, door de productowner

Na merge van de reeks + `make deploy-test` (feature-worktree):
1. Verstuur op de feature-server een echte **bakherinnering** + **orderbevestiging** naar een testadres (bv. via het normale order-pad of een management-command).
2. Controleer in een echte mail-client:
   - bakherinnering toont **beide** knopjes ("Afmelden" + "E-mailvoorkeuren"); orderbevestiging toont **alleen** "E-mailvoorkeuren".
   - klik "Afmelden" -> bevestigpagina -> POST -> klant `baking_reminder_enabled=False` (check op de klantkaart/DB).
   - klik "E-mailvoorkeuren" -> magic-link logt in en landt op `/account/instellingen/`.
   - **DKIM/SPF-alignment** intact (mail niet in spam, geen "via"-waarschuwing) - `apply_tenant_mailgun_routing` is ongewijzigd maar meeverifiëren.
3. Plak het log/screenshot-artifact hieronder.

**E2E-artifact**: _(nog uit te voeren door de productowner na deploy-test)_

## Backoffice klantkaart (COMMIT_7)

Op de klantkaart-tab Instellingen staat een eigen card "E-mailvoorkeuren" (`templates/customers/_partials/_email_voorkeuren.html`, geïncludeerd in `_tab_instellingen.html`) - **niet** in de account-gated facturatie-card, want de toggles leven op `Customer` en moeten ook zonder webshop-account werken:
- Twee autosave-toggles (bakherinnering, review-verzoek) in één form (beide checkboxes via het HTML `form`-attribuut, zodat een toggle alle twee de waarden meestuurt); `.js-autosave-toggle` → `form.requestSubmit()`.
- Read-only bestelherinneringsdagen-rij (day-pills uit `customer_account.reminder_days`, of "geen account"); dagen-bewerken blijft via het bestaande override-modal.
- POST naar `customers:update_mail_preferences` (`customers/views/account.py`), `@login_required + @role_required(ROLE_OWNER) + @require_POST`, tenant-scoped `Customer.objects.for_tenant` (404 cross-tenant), `CustomerMailPreferencesForm` (buitendeur) → service `set_customer_mail_toggles` (update_fields zonder email → geen token-rotatie) → PRG-redirect naar de Instellingen-tab.

De effectieve waarde op de kaart == wat de mail-guard leest (dezelfde `Customer`-velden, geen aparte cache).

## Nieuwsbriefkeuze zonder klantaccount (v2.92.0)

Naast de Customer-velden hierboven bestaat sinds de cadeaucampagne
(`docs/features/broodje-als-cadeautje.md`) een losse nieuwsbriefkeuze per tenant en
mailbox, zonder Customer of account:

- `customers.NewsletterConsent`: status `pending`, `confirmed` of `unsubscribed`, met bron,
  tekstversie en tijdstippen. `NewsletterConsentEvent` legt elke keuze apart vast en kan niet
  overschreven worden. Alles via `customers/services/newsletter_consent.py`.
- Een bestaande `Customer.monthly_update_enabled` telt niet als toestemming; alleen een
  bewuste bevestiging met gecontroleerde mailboxcontext.
- Afmelden zonder account: `customers/services/newsletter_links.py` maakt een ondertekende
  link (met `max_age`) naar `/account/mail/afmelden/nieuwsbrief/<token>/`. GET toont alleen,
  de expliciete POST (CSRF + serializer) meldt af. Voor een cadeaumail bestaat een eigen
  afmeldscope, zonder dat er vooraf een consent-rij nodig is.
- Een afmelding bij de provider (Postmark-webhook, via `BroadcastDelivery`) gebruikt dezelfde
  statusmachine. Andere klantvoorkeuren en een lopend cadeau blijven intact.

## Bakherinnering uit per bakkerij en per product (v2.117.0)

Naast de klantvoorkeur kan de bakkerij de bakherinnering zelf uitzetten:

- `Tenant.baking_reminder_enabled` (default aan): uit = geen enkele bakherinnering voor deze
  bakkerij. Schakelaar op Instellingen, Bestelproces, Extra opties; een wijziging komt in het
  activiteitenlog.
- `Product.baking_reminder_enabled` (default aan): uit bij een workshop. Een order met zo'n
  product en verder niets om te bakken krijgt geen herinnering. Een vrije regel (zonder
  product) telt als bakken; een order zonder uitgezet product houdt altijd zijn herinnering.
- Laag 1: `send_baking_reminders` slaat een uitgezette bakkerij over en filtert de queryset.
  Laag 2: `order_wants_baking_reminder` in `send_baking_reminder`, zodat ook een resend of
  shell-aanroep fail-closed geweigerd wordt.

## Hoe testen

- **Backoffice (COMMIT_7)**: `customers/tests_forms.py` (`CustomerMailPreferencesFormTests`), `accounts/tests_services_email_preferences.py` (`SetCustomerMailTogglesServiceTests`), `customers/tests_facturatie.py` (`CustomerMailPreferencesViewTests`: render incl. zonder account, POST, effectieve waarde == guard, rol-onder-owner 403; `CustomerMailPreferencesIsolationTests`: cross-tenant 404).
- **Datamodel (COMMIT_1)**: `customers/tests_email_preferences.py` (`EmailPreferenceFieldTests`) — defaults staan aan en token is gevuld bij een nieuwe Customer; token roteert bij wijziging van `email` en blijft gelijk bij andere veld-wijzigingen (ook bij een partiële `save(update_fields=...)`); twee klanten hebben verschillende tokens; misbruik: twee klanten op hetzelfde token weigert (IntegrityError), token expliciet op `None` zetten weigert (IntegrityError, niet-null-constraint). Draaien: `python manage.py test customers --keepdb`.
- Migratie lokaal verifiëren op testdata: `python manage.py migrate customers`; daarna `count == distinct count` op `email_pref_token`.

## Wat NIET

- `CustomerAccount.reminder_unsubscribe_token` NIET aanraken: blijft als stille achterdeur voor links in al verzonden mails. Een deprecated-comment komt pas in COMMIT_5 als de mails omschakelen.
- Geen guard-logica, endpoints of UI in COMMIT_1 (COMMIT_2 en verder).
- De **demo-preview** (`api/views/demo.py`) omzeilt de services bewust en krijgt **geen** guard — zodat een tenant in de demo alle mailtypes kan voorbekijken. Dit is een bewuste uitzondering.
- Geen token-rotatie per afmelding; alleen bij e-mailadres-wijziging.
