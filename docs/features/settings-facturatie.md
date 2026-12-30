# Feature: Facturatie instellingen

## Wat
Facturatie-tab in de backoffice instellingen. Configureert automatisch versturen van facturen, factuurdag, prefix, bankrekening, accounting-export format en betalingstermijn.

> De robuuste auto-verzend-flow zelf (per-klant + tenant + e-mail-eis, melding-per-run, "Niet verstuurd"-tab, klantkaart-signalen, timeouts) staat in **[facturen-auto-versturen.md](facturen-auto-versturen.md)**.

## Waar
- View: `core/views_settings_bedrijf.py::FacturatieSettingsView`
- Forms: `core/forms.py::FacturatieForm`
- Service: `accounts/services.py::get_invoice_frequency_summary()` (frequentie-overzicht voor template)
- Template: `templates/settings/_tab_facturatie.html`
- Tests: `core/tests_settings_facturatie.py`

## Hoe testen
```bash
python manage.py test core.tests_settings_facturatie
```

## Wat niet doen
- Accounting-sync logica zit in orders app, niet hier wijzigen
- invoice_payment_terms_days wordt opgeslagen op BrandKit (niet Tenant)
