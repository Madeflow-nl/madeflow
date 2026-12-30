# Mededelingen

## Wat het doet

De bakker maakt vanuit de backoffice korte, tijdgebonden mededelingen aan (bijvoorbeeld "we verbouwen tot 14 juli" of "nieuw bankrekeningnummer NL00 BANK ..."), kiest een start- en einddatum en vinkt per kanaal aan waar de tekst verschijnt. Mogelijke kanalen: banner op de webshop, bevestigingsmail (afhalen + bezorgen), wijzigingsmail, klaar-voor-afhalen-mail en factuurmail. Na de einddatum verdwijnen mededelingen automatisch zonder dat de bakker eraan hoeft te denken. Meerdere mededelingen mogen tegelijk actief zijn op hetzelfde kanaal en worden chronologisch gestapeld (oudste boven).

## Waarom het bestaat

Bakkers hebben regelmatig een tijdelijke boodschap voor klanten die niet in vakantiemodus past en die ze niet handmatig in elke mail willen typen. Zonder mededelingen-feature komt zo'n boodschap nergens of wordt het vakantiemodus-veld misbruikt. Met deze feature staat een incidentele melding op de juiste plek voor de juiste klant op het juiste moment, met einddatum-automatisme.

## Waar de code leeft

### Backend
- `announcements/models.py` → het `Announcement`-model met 14 velden (`tenant`, `title`, `body`, `start_date`, `end_date`, `is_active`, 5 boolean channel-vlaggen, `created_at`, `updated_at`, `created_by`). `clean()` valideert periode en kanaal-keuze; None-safe na tripwire COMMIT_2.
- `announcements/constants.py` → 5 `CHANNEL_*` string-constanten (`CHANNEL_WEBSITE_BANNER`, `CHANNEL_ORDER_CONFIRMATION`, `CHANNEL_ORDER_MODIFIED`, `CHANNEL_READY_FOR_PICKUP`, `CHANNEL_INVOICE`), `Channel` Literal-type voor mypy, `ALL_CHANNELS` lijst en `CHANNEL_TO_FIELD` mapping naar de boolean-veldnaam op het model.
- `announcements/forms.py` → `AnnouncementForm` (TenantModelForm voor create/edit) plus de mini-forms `ToggleAnnouncementForm` en `DeleteAnnouncementForm` (pk + tenant-kwarg, returnen het Announcement-object). Cross-field validatie (eind >= start, minimaal 1 kanaal).
- `announcements/services.py` → `active_announcements_for(tenant, channel, on_date=None) -> QuerySet[Announcement]`. Pure read-functie, tenant-scoped, sorteert op `created_at`.
- `announcements/migrations/0001_initial.py` → additieve migratie, alleen nieuwe tabel `announcements_announcement` + composite index.

### Backoffice (owner-only via SettingsRouterView)
- `announcements/views_settings.py` → `MededelingenSettingsView(SettingsTabView)`. `get_tab_context` returnt queryset op `-start_date` + `today`. `handle_post` dispatcht `action=toggle` en `action=delete`.
- `announcements/views.py` → `mededelingen_create_view` en `mededelingen_edit_view` (function-views, `@login_required + @role_required(ROLE_OWNER)`). Tenant-scoped via `get_object_or_404(filter(tenant=request.tenant))`.
- `announcements/urls.py` → `/mededelingen/nieuw/` en `/mededelingen/<int:pk>/bewerken/`. Geinclude'd in `bakery_backoffice/urls.py`.
- Tab-registratie: `core/views_settings.py` (`TAB_REGISTRY` entry) en `core/views_settings_base.py` (sidebar onder groep "Webshop").
- `templates/settings/_tab_mededelingen.html` → lijst-tabel met titel, kanalen-badges, periode, status-badge, toggle-knop, verwijder-knop met native `confirm()`. Empty-state met emoji + knop.
- `templates/mededelingen/form.html` → shared create/edit form-pagina met 3 cards (Inhoud, Periode, Kanalen), validatie-fout-weergave per veld.
- `templates/settings/settings.html` → 1 elif-branch voor de tab.

### Webshop banner (kanaal `website_banner`)
- `announcements/templatetags/announcements_tags.py:announcement_banner` → inclusion_tag met cache (`announcements:website:{tenant.id}`, TTL 60s).
- `templates/webshop/includes/_mededelingen_banner.html` → linker-accent-streep blok per actieve mededeling.
- `templates/webshop/base.html` → `{% load announcements_tags %}{% announcement_banner %}` direct na `_announcement_banner.html` (= brandkit-promo, ander feature). Let op: `_announcement_banner.html` is NIET deze app maar de brandkit-promo; verwar ze niet op bestandsnaam.

### Email injectie (4 mail-kanalen)
- `announcements/templatetags/announcements_tags.py:announcement_block_for` (HTML) en `announcement_block_text_for` (plain-text) → inclusion_tags. Tenant-resolutie probeert `context["tenant"]` eerst, valt terug op `context["order"].tenant` of `context["invoice"].tenant`. Geen cache (laag volume).
- `templates/emails/components/_announcement_block.html` (+ `.txt`) → linker-accent-streep partial, variant B uit MOCKUP_MEDEDELINGEN_MAIL.html.
- `templates/emails/base_email.html` → nieuw `{% block announcement_block %}{% endblock %}` tussen header-row en `{% block status_banner %}`.
- 5 doel-templates met `{% load announcements_tags %}` + block-override:
  - `order_confirmed_pickup.html` → kanaal `order_confirmation`
  - `order_confirmed_delivery.html` → kanaal `order_confirmation`
  - `order_modified.html` → kanaal `order_modified`
  - `ready_for_pickup.html` → kanaal `ready_for_pickup`
  - `invoice_email.html` + `invoice_email.txt` → kanaal `invoice`

`notifications/services.py` is NIET geraakt (blijft 503 regels per ADR-0001).

## Per afhaallocatie en met foto (nov 2026)

- **Locatie**: het veld `pickup_locations` (van de sluitingen) geldt nu ook voor de mails. Leeg = iedereen; gekozen locaties = alleen bestellingen op die locaties (`active_announcements_for_location` in `announcements/services.py`). Geen locatie op de bestelling (bezorging) en elke factuurmail (kan orders op meerdere locaties dekken) = alleen mededelingen zonder locaties. De websitebanner negeert de locatie; het overzicht toont de locaties altijd.
- **Foto**: `Announcement.image`, gezet via `announcements/services_image.py` (`apply_announcement_image`): EXIF rechtop, max 1200 px breed, JPEG (mailclients tonen geen WebP). Het formulier controleert formaat (jpeg/png/gif/webp) en doet een proefverwerking, zodat een kapotte foto een formulierfout geeft; opslaan is atomisch. Transparantie komt op wit. Een vervangen of weggehaalde foto blijft in de storage staan, want verstuurde mails verwijzen er nog naar. In de mail als absolute URL op het shopdomein, boven de tekst. Niet in de websitebanner of de plain-text-mail.
- Tests: `announcements/tests_services_location_image.py` (locatiefilter, fotoverwerking) en `announcements/tests_location_image_mail.py` (formulier, mailblok, view).

## Hoe je het test

```
python manage.py test announcements
```

Verwacht: 120 tests groen. Test-bestanden:

- `announcements/tests_models.py` → `clean()` (datum, kanaal-keuze, whitespace-strip), `is_currently_active()` boundary-cases, `__str__`.
- `announcements/tests_tenant_isolation.py` → queryset is tenant-scoped.
- `announcements/tests_forms.py` → `AnnouncementForm` valid + invalid scenarios, `ToggleAnnouncementForm` en `DeleteAnnouncementForm` met cross-tenant pk-checks.
- `announcements/tests_services.py` → `active_announcements_for` filtert op periode + actief + kanaal, sorteert op `created_at`, tenant-isolatie.
- `announcements/tests_views.py` → settings-tab list/toggle/delete, create/edit, permission (staff 403, anon redirect), cross-tenant pk niet-muteren.
- `announcements/tests_webshop_banner.py` → templatetag-render, ordering, cache (1 query miss / 0 hit), tenant-isolatie via cache-key.
- `announcements/tests_email_templatetag.py` → 8 tag-renders, XSS-escape, tenant-resolutie via order, 2 plain-text-tests, 5 wireup-smoke-tests voor de doel-mails + invoice.txt.

E2E op feature-server na deploy:
1. Backoffice → Instellingen → Mededelingen: maak / toggle / verwijder een mededeling.
2. Webshop home: refresh, zie de banner verschijnen (max 60s cache-delay bij wijziging).
3. Plaats een test-bestelling → check Mailgun-inbox voor de mededeling in de bevestigingsmail.
4. Zet status op "Klaar voor afhalen" → check de klaar-mail.
5. Genereer factuur → check de factuurmail (HTML + plain-text).

## Read-side check (uitgevoerd 2026-05-16, COMMIT_6)

Per locatie nagegaan of `Announcement`-data daar terecht WEL of NIET getoond wordt:

- **PDF-pakbon** (`branding/services_packbon.py`): NIET. Operationeel document voor de bakker, geen klant-communicatie. 0 grep-hits op `Announcement`.
- **Factuur-PDF** (`orders/pdf/invoice_reportlab.py`): NIET. Mededeling zit alleen in de factuur-MAIL via kanaal `invoice`. 0 grep-hits.
- **CSV-exports** (`orders/services/accounting_csv_export.py`): NIET. Geen klant-communicatie. 0 grep-hits.
- **API endpoints** (`api/`): NIET. Webshop-banner gebruikt templatetag-route, niet API. 0 grep-hits op `Announcement`.
- **Backoffice order-detail** (`orders/views/`): NIET. Observatie in tracker: zou nuttig kunnen zijn om de bakker te tonen welke mededeling de klant ziet, maar buiten huidige scope.
- **Productie / planning views** (`production/`): NIET. Geen klant-communicatie. 0 grep-hits.
- **`base_email.html`-extenders zonder `announcement_block`-vulling** (15 templates): block blijft default leeg, dus niets te zien. Bevat o.a. `auto_recurring_order_created.html`, `checkout_reminder.html`, `payment_reminder.html`, `order_cancelled.html`, `pickup_date_changed.html`, `credit_note_email.html`. Toekomstige uitbreiding mogelijk per nieuw kanaal, niet nu.

Consumers van `active_announcements_for`: alleen `announcements/templatetags/announcements_tags.py` (3 sites: webshop tag + HTML email tag + plain-text email tag). Geen onverwachte aanroepen elders.

## Bekende beperkingen

- Webshop-banner heeft 60s cache TTL: nieuwe mededelingen of wijzigingen worden binnen 60s zichtbaar (geen instant-update via signals).
- Plat tekst + emoji ondersteund, geen rich text / Markdown / HTML-tags. Auto-escape vangt XSS-pogingen.
- Plain-text mailvariant alleen voor `invoice_email.txt` (de andere 4 doel-mails hebben geen `.txt` variant in de codebase).
- Per-tenant tijdzone niet ondersteund: alle "actief vandaag"-checks gebruiken `timezone.localdate()` (= Europe/Amsterdam, platform-breed).
- Verlopen mededelingen blijven zichtbaar in de backoffice-tabel (gedimd, zonder toggle-knop) totdat de bakker ze handmatig verwijdert.
- Mededeling-body heeft max 2000 tekens, titel max 120 tekens.

## Wat je hier niet moet doen

- **Niet** `|safe` of `mark_safe` toepassen op `announcement.title` of `announcement.body`. Scope is plat tekst + emoji, Django auto-escape volstaat.
- **Niet** `sanitize_html()` in `Model.clean()` aanroepen. Niet nodig, en gaf in eerdere features ruisende edge-cases met apostrofs en accenten.
- **Niet** een nieuw kanaal toevoegen door alleen een boolean-veld op het model te zetten. Een kanaal vereist altijd: nieuwe constant in `constants.py`, entry in `CHANNEL_TO_FIELD`, mapping in `ALL_CHANNELS`, plus de read-side (template of templatetag) die het kanaal consumeert. Mis je een schakel, dan staat het veld stilzwijgend uit.
- **Niet** mededelingen renderen op pakbon-PDF, factuur-PDF of CSV-export. Klanten zien factuur-mededelingen alleen in de factuur-MAIL.
- **Niet** sluitingen als een los `ScheduledClosure`-model naast `Announcement` bouwen. Dit is bewust herzien (mei 2026): een sluiting *is* een blokkerende mededeling (`blocks_orders=True` + `pickup_locations`), niet twee gekoppelde modellen. Zie `docs/features/sluitingen-en-meldingen.md`. De oude `Tenant.vacation_*`-kolommen blijven additief staan maar worden niet meer gelezen (alleen het model + de datamigratie raken ze nog).
- **Niet** `Announcement` in de Django admin registreren. Het is tenant-data, niet platform-data.
- **Niet** `notifications/services.py` of `notifications/context/_brand.py` uitbreiden voor nieuwe mail-kanalen. De templatetag heeft een fallback (`order.tenant` / `invoice.tenant`) die zonder context-builder-aanpassingen werkt; vermijd groei van die files.
- Let op: `Model.clean()` is de fail-closed laag, `Form.clean()` is de UX-laag. Beide moeten dezelfde regels checken zodat een management-command of shell-import niet stilzwijgend een mededeling zonder kanaal opslaat. `Model.clean()` is None-safe (zie tripwire COMMIT_2): toekomstige cross-field datum-checks op andere models hebben dezelfde guard nodig omdat `ModelForm._post_clean()` instances met gedeeltelijke veld-bezetting voorbij kan sturen.
- Let op: naast onze `_mededelingen_banner.html` bestaat er ook een `_announcement_banner.html` voor de brandkit-promo-banner (1-message met dismiss-knop). Twee verschillende features; verwar de namen niet bij toekomstig werk.
