# Bestelprefix instellen

## Wat het doet
Bakkerijen kunnen hun bestelprefix (bijv. `TST`, `JOR`, `KK`) zelf wijzigen via de bedrijf-tab in de backoffice instellingen. De prefix wordt gebruikt als voorloop in `Order.order_number` (bijv. `TST-2026-0001`). Wijziging geldt alleen voor nieuwe bestellingen vanaf het moment van wijzigen; bestaande orders behouden hun huidige nummer.

## Waarom het bestaat
`order_prefix` bestaat al als veld op het `Tenant` model maar was read-only in de backoffice. Bakkerijen die hun merknaam veranderen of een bestaande prefix tegenkomen die botst met een andere administratie moesten MadeFlow support mailen. Dit blokkeerde de zelfservice.

## Waar de code leeft
- `core/models.py` → `Tenant.order_prefix` (bestaand veld, ongewijzigd).
- `core/forms.py` → `BedrijfForm.order_prefix`, `CharField(max_length=5)` met `RegexValidator(r"^[A-Z0-9]{2,5}$")` en help_text over "alleen nieuwe bestellingen".
- `core/views.py` → `SettingsView._handle_bedrijf` krijgt één extra assignment `tenant.order_prefix = d["order_prefix"]`. **Opzettelijk geen service-laag**: `_handle_bedrijf` is een legacy god-handler die in Tier 2.9 van `PLAN_REBUILD_UITVOERING.md` gesplitst wordt. Voor deze feature volgt `order_prefix` hetzelfde pad als de bestaande 8 velden om atomiciteit te bewaren. Dit wordt opgelost als Tier 2.9 het hele handler naar `core/services/` verplaatst.
- `templates/settings/_tab_bedrijf.html` → order_prefix form-group verhuisd uit de "Platform instellingen" card (die alleen nog domein bevat) naar de "Bedrijfsgegevens" card als 8e veld (na notification_email). Hint-tekst documenteert dat wijziging alleen nieuwe orders raakt.

## Hoe je het test
```
python manage.py test core.test_bedrijf_settings
```

Nieuwe integration-tests (`core/test_bedrijf_settings.py::OrderPrefixSettingsTest`):
- `test_get_bedrijf_shows_order_prefix_as_input` - GET toont het veld nu als editable input, niet als readonly span
- `test_post_updates_order_prefix` - happy path "TST" → "NEW"
- `test_post_lowercase_prefix_rejected` - "new" → error (alleen hoofdletters)
- `test_post_too_short_rejected` - "X" → error (min 2 tekens)
- `test_post_too_long_rejected` - "ABCDEF" → error (max 5 tekens)
- `test_post_special_chars_rejected` - "TS-1" → error (alleen A-Z0-9)
- `test_update_does_not_affect_existing_order_numbers` - bestaande order met oude prefix ongewijzigd
- `test_update_respects_tenant_isolation` - tenant A wijzigt zijn prefix, tenant B's prefix ongewijzigd (`TwoTenantTestCase`)

## Wat je hier niet moet doen
- **Niet** de onboarding-flow aanpassen. Project-memory noemt zowel onboarding als instellingen, maar dit is een aparte commit.
- **Niet** bestaande `order_number` waarden migreren of herberekenen. Die zijn immutable strings en horen ongewijzigd te blijven - anders raken verwijzingen in mails, facturen en Mollie betalingen vergiftigd.
- **Niet** `_handle_bedrijf` hele flow naar een service-laag refactoren. Dat is Tier 2.9 werk. Hier alleen het 9e veld toevoegen, rest laten staan.
- **Niet** een JavaScript `confirm()` dialog toevoegen bij wijziging. De hint-tekst onder het invoerveld is voldoende.
- **Niet** de unieke-check maken tegen andere tenants. `order_prefix` is per tenant en mag botsen tussen tenants (iedere tenant heeft een eigen nummer-reeks).
- Let op: de regex `^[A-Z0-9]{2,5}$` is conservatief gekozen om consistent te zijn met bestaande prefixes (`TST`, `JOR`, `KK`, `Korenschoof`). Als je hem wilt verruimen (lowercase, lengte), doe dat in een aparte commit met migratie-overweging.
