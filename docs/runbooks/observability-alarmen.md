# Runbook: observability-alarmen

## Wanneer

Gebruik dit als er een observability-signaal binnenkomt en je je afvraagt "wat nu?".
Per alarmtype vijf regels: wat het betekent, je eerste check, waar je kijkt, wanneer je
escaleert en wanneer je het mag negeren. Triage-lijst, geen verhalen. Achtergrond per
signaal staat in `docs/features/observability.md` (de contract-tabel verwijst hierheen).

Grondregel uit het contract: alles wat kan wachten gaat naar de **dagelijkse digest**;
alleen "klanten kunnen nu niet bestellen" mag direct piepen.

## Sentry-error-piek (browser of server)

- **Wat het betekent**: Een fout treft echte gebruikers; bij een piek raakt het er veel tegelijk.
- **Eerste check**: Open het event in Sentry; kijk naar `release`, `tenant`-tag en (browser) de Session Replay.
- **Waar kijken**: Sentry-issue (titel + culprit), de `tenant`-tag om te zien welke bakker, de pagina-URL uit het event.
- **Wanneer escaleren**: Een nieuwe fout vlak na een deploy die de bestel-/afrekenflow raakt → rol de release terug (een intern runbook (niet in de open-source-uitgave)).
- **Wanneer negeren**: Bekende ruis (bot, extensie, eenmalige netwerkfout) zonder gebruikersimpact; resolve/ignore in Sentry.

## Intraday-hartslag (bestelvolume-afwijking)

- **Wat het betekent**: Een live-tenant zit ver onder zijn normale bestelvolume voor dit dagdeel - mogelijk kan niemand bestellen.
- **Eerste check**: Werkt de bestelknop/checkout van die tenant? Doe zelf een testbestelling op zijn webshop.
- **Waar kijken**: De alarm-mail (11:00/17:00) of de "Hartslag"-sectie in de ochtend-digest; kruis met de Sentry-fouten van diezelfde tenant.
- **Wanneer escaleren**: Checkout faalt of geeft errors → behandel als "klanten kunnen niet bestellen", direct oppakken.
- **Wanneer negeren**: Sluitingsdag/vakantie/feestdag (de check houdt rekening met `blocked_dates`, maar een incidentele rustige dag kan), of een net-gestarte tenant zonder baseline.

## Dode-man (bewaking zelf stil of kapot)

- **Wat het betekent**: PostHog 24u stil = de browser-pipeline is mogelijk kapot (bv. CSP-regressie); Sentry "faalde" = de error-API/token is dood, je ziet echte fouten dan ook niet.
- **Eerste check**: Bij PostHog-stil: laad de webshop en kijk of er nieuwe `/csp-report/`-meldingen komen. Bij Sentry-faalde: check `SENTRY_API_TOKEN`/`ORG`/`PROJECT` in de `.env`.
- **Waar kijken**: De "Bewaking"-sectie onderaan de dagelijkse digest (regel per bron met de detail-tekst).
- **Wanneer escaleren**: PostHog-stil terwijl er wél verkeer is (Caddy access-log toont pageviews) → de SDK/CSP is stuk, fix de CSP/partial en deploy.
- **Wanneer negeren**: "uit" (geen key gezet, bewust) is geen alarm; en op een dag met aantoonbaar nul webshop-verkeer is PostHog-stil verwacht.

## CSP-rapporten (`/csp-report/`)

- **Wat het betekent**: De browser blokkeerde een resource die de Content-Security-Policy niet toestaat - vaak na een SDK-/asset-wijziging.
- **Eerste check**: Welke directive + geblokkeerde URI staat in het rapport? Hoort die host bij een recente observability-wijziging (Sentry/PostHog)?
- **Waar kijken**: De `/csp-report/`-endpoint-logs; vergelijk met `CSP_HEADER` in `bakery_backoffice/settings/deploy.py`.
- **Wanneer escaleren**: Een eigen, noodzakelijke host wordt geblokkeerd (bv. de ingest-host ontbreekt in `connect-src`) → CSP corrigeren en deployen.
- **Wanneer negeren**: Ruis van browser-extensies of third-party content die wij niet laden; geen actie.

## Backup / cron-uitval (verwijzing)

- **Wat het betekent**: Een nachtelijke cron (backup, dagomzet, retentie, hartslag-check) draaide niet of faalde.
- **Eerste check**: `/app/logs/cron.log` op de server; een command met non-zero exit logt daar.
- **Waar kijken**: De backup-bewaking (`BACKUP_MONITOR_ENABLED`) en de cron-regels in `scripts/crontab`.
- **Wanneer escaleren**: Backups ontbreken > 24u, of de dagomzet-sync faalt herhaald → dit is het waakzaamheid-/backup-plan, apart oppakken.
- **Wanneer negeren**: Een eenmalige transient fout die de volgende run vanzelf inhaalt (bv. de 17:00-hartslag-retry na een 11:00-mailfout).
