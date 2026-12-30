# Support-menu (WhatsApp + supportvraag-mail)

## Wat

De Support-knop onderin de backoffice-sidebar opent een klein popover-menu met twee kanalen:

- **WhatsApp** (nummer uit `PLATFORM_SUPPORT_PHONE`, wa.me-link) met voorgevulde tekst: wie, welke bakkerij, welke pagina.
- **Stel je vraag** (modal): de bakker typt zijn vraag in een klein venster; MadeFlow mailt de vraag naar `PLATFORM_SUPPORT_EMAIL` (reply-to = de bakker) en stuurt de bakker een bevestigingskopie (reply-to = support, "screenshot? beantwoord deze mail"). Werkt dus ook op computers zonder ingesteld mailprogramma.

De interne mail bevat een **plak-klaar context-snapshot** (`build_support_snapshot`): datum/tijd, bakkerij (slug + tenant_id + backoffice-URL), vraagsteller (e-mail, username, rol), pagina, app-versie, en de recente tenant-activiteit (ActivityLog + AuditLog, laatste 48u, max 20 regels, met compacte delta's). Doel: het hele blok direct in een AI-sessie kunnen plakken en debuggen zonder zoeken. De bevestigingskopie naar de bakker bevat dit blok bewust NIET.

Voorheen opende de knop direct WhatsApp. Keuze-mockup: `docs/mockups/support_knop_opties.html` (optie 1 gekozen, 2026-06-11); daarna is de mailto-variant vervangen door de modal + server-side mail.

## Waar de code leeft

- `core/templatetags/support_tags.py` - template-tag `whatsapp_support` bouwt `whatsapp_url` en levert de modal-context.
- `templates/includes/_whatsapp_support.html` - knop (een `<button>`) + popover + modal + inline JS (toggle, klik-buiten/Escape sluit, klik-log, fetch naar het endpoint).
- `static/css/components/_support_menu.css` - popover- en modal-styling; bevat ook de button-reset zodat de knop identiek oogt aan de oude `<a>`.
- `core/forms.py` `SupportQuestionForm` (buitendeur) + `core/services/support_service.py` `send_support_question` (service-vangnet, twee mails) + `core/views_settings.py` `submit_support_question` (POST `/api/support-question/`, login + rol CASHIER + ratelimit 10/h per user).
- Mailtemplates: `templates/emails/support_question_internal.html` + `support_question_confirmation.html` (beide op `base_email_madeflow.html`).
- Contactgegevens: settings `PLATFORM_SUPPORT_EMAIL` en `PLATFORM_SUPPORT_PHONE` (secrets), gelezen via `core/services/platform_contact.py`. Standaard leeg: zonder telefoon geen WhatsApp, zonder adres geen "Stel je vraag", zonder beide geen Support-knop. Een supportvraag zonder ingesteld adres faalt dicht (`support_vraag_geen_ontvanger` in de log, foutmelding in de modal).

## Gedrag en valkuilen

- **Klik-logging** (SupportClick, dedup 60s) vuurt bij de kanaal-keuze, niet bij het openen van het menu.
- **Demo-modus**: `static/js/demo-guide.js` onderschept kliks op `[data-testid="whatsapp-support"]` (capture-fase) en opent de demo-supportchat; de testid moet daarom op de hoofdknop blijven.
- **Mobiel (<= 900px)**: base.html sluit de drawer bij klik op `.sidebar-link`; de support-toggle is daarvan uitgezonderd (anders sluit de sidebar zodra je het menu opent), de twee `.support-menu-item`-links sluiten de drawer wel.
- De pulse-animatie voor nieuwe gebruikers (`mf_support_seen` in localStorage) dooft bij de eerste keer openen.

## Tests

`core/tests_support.py` - tag-context (beide URLs, quoting van speciale tekens in tenantnaam) + click-log endpoint.
