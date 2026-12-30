# Website-agenda

> **Schakelaar:** dit onderdeel staat standaard uit. Zet `website_agenda_enabled` aan op de bakkerij; zie [optionele-onderdelen.md](optionele-onderdelen.md).

## Wat

Een settings-tab **Agenda (website)** (`/settings/agenda/`, alleen owners, achter de gewone
backoffice-login en 2FA) waar een tenant activiteiten beheert: titel, ondertitel, datum, tijd,
prijs, organisator, samenvatting, volledige tekst, foto/poster en een actie-knop (label + link).
Een publieke, tenant-gescoopte JSON-feed op `/api/website/agenda/` (shop- én backoffice-host)
levert de gepubliceerde items aan de externe website van de tenant.

**Niet te verwarren met** `agenda-productbeschikbaarheid.md` (de datumkiezer in de checkout) en
`announcements` (tijdelijke mededeling op de webshop, zonder datum/prijs/foto/knop).

## Waarom

korenschoof.example is een statische site in eigen beheer (de eigen website-repo). Agenda-items wisselen
vaak en moeten door de medewerkers zelf bijgehouden kunnen worden zonder deploy en zonder
tweede inlogsysteem. MadeFlow heeft al de login, 2FA en tenant-scheiding; de site leest de feed.

## Waar de code leeft

App `website_agenda/`:
- Model: `AgendaItem` (`models.py`), tenant-FK + `TenantQuerySet`, `ImageField` met
  `validate_uploaded_image` en `process_showcase_image` (max 800px, EXIF weg) bij upload.
- Forms: `AgendaItemForm` (create/update; `action_url` alleen `https://`, `/`, `mailto:`, `tel:`),
  `AgendaItemActionForm` (id-only voor delete/toggle).
- Settings-tab: `WebsiteAgendaSettingsView` (`views_settings.py`), acties
  `create|update|delete|toggle`; geregistreerd in `core/views_settings.py` (`TAB_REGISTRY`) en
  `core/views_settings_base.py` (sidebar, groep Webshop).
- Templates: `templates/settings/_tab_agenda.html`, `_agenda_fields.html`, `_agenda_item.html`.
- Feed: `agenda_feed` (`views_api.py`), `@require_GET` + ratelimit 60/min per IP, route
  `website/agenda/` in `api/urls.py`. `Cache-Control: public, max-age=300`. CORS-header alleen
  voor `https://<tenant.domain>` en `https://www.<tenant.domain>` (eerste CORS-precedent in de
  codebase; bewust per view, geen package).
- Audit: `log_activity` bij create/update/delete (`website_agenda_*`).
- Tests: `tests_forms.py`, `tests_views.py` (tab, isolatie, feed, CORS, HTML-escaping).

## Feed-formaat

```json
{"gegenereerd": "...", "tenant": "korenschoof",
 "komend": [ {"id": "item-3", "titel": "...", "subtitel": "...", "datum": "2026-09-20",
              "tijd": "14:00 – 16:00", "prijs_tekst": "Gratis", "organisator": "...",
              "afbeelding_url": "https://bestellen.korenschoof.example/media/tenants/1/agenda/x.jpg",
              "samenvatting": "...", "beschrijving": "<p>...</p>",
              "actie": {"type": "link|mail", "url": "...", "label": "..."} | null,
              "verleden": false, "bijgewerkt": "..."} ],
 "alles": [ ... ]}
```

`beschrijving` is altijd veilige HTML: platte tekst, HTML-escaped, lege regel = alinea.

## Consument

de eigen website haalt de feed server-side op (forms-service, cache 5 min) en rendert de agenda;
`/agenda.json` en `/agenda.ics` op korenschoof.example zijn afgeleiden van deze feed.
