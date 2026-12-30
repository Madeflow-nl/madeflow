# Zelf installeren

Een bakkerij installeert de open versie zelf, zonder MadeFlow-infrastructuur en zonder
provideraccounts. Plan: `docs/plans/PLAN_ZELF_INSTALLEREN.md`.

## Platformdomein

`MADEFLOW_DOMAIN` (standaard `madeflow.nl`) bepaalt de adressen van een bakkerij zonder eigen
domein: `{slug}.<domein>` (webshop), `{slug}-backoffice.<domein>` en `{slug}-kassa.<domein>`
(`core/hostnames.py`). Dezelfde waarde voedt in `deploy.py` de host-wildcard en de CSRF-wildcard
`https://*.<domein>`, en de standaard OAuth-terugkeeradressen (`https://<domein>/oauth/callback/...`).
Lokaal werkt `MADEFLOW_DOMAIN=localhost`: `*.localhost` wijst in Chrome en Firefox naar de eigen
computer.

## Mail zonder provider

Zonder Postmark- of Mailgunsleutel gaat mail naar de console. Zet `EMAIL_SMTP_HOST` (en eventueel
`EMAIL_SMTP_PORT`, standaard 1025), dan gaat mail via SMTP naar een lokale mailopvang zoals
Mailpit (`bakery_backoffice/settings/mail_config.py`). Een providersleutel wint altijd, dus een
omgeving met Postmark merkt hier niets van. De per-tenant providerkeuze
(`notifications/services/provider.py`) laat een niet-providerbackend ongemoeid.

Tests: `tests/test_mail_config.py`, `tests/test_settings_tenant_defaults.py`.

## De stack

`docker-compose.yml` is de open stack: database, redis, web (`entrypoint.prod.sh` migreert bij
elke start), worker (queues `celery` en `mail`), cron, caddy (poort 8080) en Mailpit (webscherm
op `127.0.0.1:8025`). Data staat in named volumes en blijft bij een herstart. De MadeFlow-stack
(`docker-compose.prod.yml`, `Caddyfile`, `scripts/crontab`) blijft daarnaast ongewijzigd bestaan.

- `deploy/zelf/Caddyfile`: adressen uit `CADDY_SITES`. Standaard `http://` (alle hosts, voor op
  de eigen computer); met domeinnamen haalt Caddy zelf een certificaat. Geen access-log, omdat
  links uit mails tokens dragen.
- `deploy/zelf/crontab`: de MadeFlow-crontab min de beheertaken (private apps, offsite-backup en
  versheidscontrole, platformdigest, publieke demo). `entrypoint.cron.sh` laadt het bestand uit
  `CRONTAB_FILE` (standaard `scripts/crontab`) en geeft `EMAIL_SMTP_HOST/PORT`,
  `MADEFLOW_DOMAIN` en `MADEFLOW_PRIVATE_APPS` door aan de cron.

Tests: `tests/test_zelf_installeren.py` (geen drift met de MadeFlow-crontab, elk commando uit een
open app, geen MadeFlow-hosts of -namen), `tests/test_cron_env_whitelist.py`.

## Zonder private apps

Met `MADEFLOW_PRIVATE_APPS=false`, of als de mappen ontbreken zoals in de open versie, verwijzen
settings nergens naar een private module: de onboarding-middleware en de contextprocessors van
`demo_tour` en `platform_admin` worden alleen toegevoegd als de app geladen is. Gevonden bij de
eerste proefinstallatie (12 nov): web startte niet op `No module named 'onboarding'`.
Test: `tests/test_settings_tenant_defaults.py` (`PrivateAppsUitTests`).

## Installeren en gebruiken

`make install` maakt eenmalig `.env` (`scripts/zelf/install.sh`: willekeurige `SECRET_KEY`,
`FIELD_ENCRYPTION_KEY` en databasewachtwoord; `MADEFLOW_DOMAIN=localhost`, `SECURE_COOKIES=0`,
`MADEFLOW_PRIVATE_APPS=false`, mail naar Mailpit) en start de stack. Een bestaande `.env` blijft
altijd staan. `make bakkerij NAAM=... EMAIL=...` draait `create_tenant` met een gegenereerd
wachtwoord, herstart web (de routetabel staat vijf minuten in het geheugen) en toont de adressen.
De eigenaar stelt bij de eerste login 2FA in (verplicht in de backoffice; de kassa werkt met een
pincode op een vertrouwd toestel en vraagt geen 2FA, dus kies ook daarvoor een sterk wachtwoord). Facturen vragen eerst KvK-, btw- en
IBAN-nummer onder Instellingen, Bedrijf.

**Eén bakkerij per installatie.** `make bakkerij` maakt de bakkerij van deze installatie. Een
tweede aanroep met een andere naam stopt met de melding dat de installatie al een bakkerij
heeft en maakt niets aan; dezelfde naam opnieuw verandert niets. Heb je twee bakkerijen, zet
dan twee installaties op, elk met eigen database, sleutels en back-up. De regel zit in
`create_tenant` en hangt aan de instelling `MEERDERE_BAKKERIJEN`
(`bakery_backoffice/settings/base.py`), die zonder beheerconsole uit staat. De tenant
`default` uit de eerste migratie telt alleen mee als hij in gebruik is (medewerkers,
bestellingen, klanten of producten). Verkeerde naam gekozen en nog niets ingericht? De naam
bepaalt de adressen en is niet te wijzigen: gooi de database weg met
`docker compose down -v` (alle gegevens zijn dan weg) en draai opnieuw `make install` en
`make bakkerij`. Tests: `core/tests_create_tenant.py`
(`CreateTenantEenBakkerijTest`).

## Je eerste bestelling

Een nieuwe bakkerij heeft nog geen product en nog geen betaalwijze die zonder betaalaccount
werkt. Zo plaats je een eerste proefbestelling:

1. Log in op de backoffice en stel 2FA in met een authenticator-app.
2. Maak onder Producten een product aan en vul bij Prijzen een prijs in.
3. Zet onder Instellingen, Bestelproces, "Betaalwijzes per klantgroep" de optie
   **Afrekenen bij afhalen** aan. Zonder Mollie-sleutel weigert de webshop online betalen met
   "Online betalen is voor deze winkel nog niet ingesteld".
4. Bestel in de webshop. De bevestigingsmail verschijnt in de testmailbox op
   `http://localhost:8025`.

Online betalen werkt zodra de Mollie-sleutel van je eigen account op de bakkerij staat. Daar is
in een eigen installatie nog geen scherm voor; zet hem vanaf de opdrachtregel (begin met een
testsleutel van Mollie, die begint met `test_`):

```bash
docker compose exec web python manage.py shell -c "from core.models import Tenant; t = Tenant.objects.get(slug='bakkerij-x'); t.mollie_api_key = 'test_...'; t.save(update_fields=['mollie_api_key'])"
```

De sleutel wordt versleuteld opgeslagen met `FIELD_ENCRYPTION_KEY`.

## Alleen met bitcoin afrekenen

Dat kan, met je eigen BTCPay Server. Bewezen op een eigen installatie op 16 nov 2026: bestelling
in de webshop, factuur op de BTCPay-store, betaald gemarkeerd, bestelling in behandeling en
bevestigingsmail in de testmailbox.

1. Zet de schakelaar `bitcoin_enabled` aan (zie [optionele-onderdelen.md](optionele-onderdelen.md)).
2. Maak op je BTCPay Server een store met EUR als valuta en een betaalmethode (wallet of
   Lightning), en een API-sleutel die alleen voor die store facturen mag aanmaken en bekijken.
3. Vul onder Instellingen, Betalingen de kaart "Bitcoin (BTCPay)" in. De server moet via HTTPS
   op een openbaar adres bereikbaar zijn; de sleutel wordt bij het opslaan gecontroleerd.
4. Vink onder Instellingen, Bestelproces bij de klantgroep alleen **Bitcoin** aan.

Een webhook van BTCPay naar `/api/payments/btcpay-webhook/` verwerkt een betaling direct. Kan je
BTCPay Server je installatie niet bereiken (bijvoorbeeld op je eigen computer), dan haalt de
cron de status elk half uur op met `reconcile_btcpay_invoices`.

Let op: is de BTCPay Server onbereikbaar, dan verdwijnt bitcoin uit de webshop en valt die terug
op online betalen. Zonder Mollie-sleutel kan een klant dan niet afrekenen. Laat daarom
"Afrekenen bij afhalen" ernaast aan staan als je geen Mollie gebruikt. Alles over de koppeling:
[bitcoin-betaalmethode.md](bitcoin-betaalmethode.md).
De demo (`make demo`) verstuurt bewust geen mail.

## Links naar webshop, backoffice en kassa

Uitgaande links (mails, het menu, betaal- en afmeldlinks, de cadeau-formulieren) lopen via
`core.services.host_urls.host_url`: protocol uit `PUBLIC_URL_SCHEME` (standaard `https`) en poort
uit `PUBLIC_URL_PORT` (standaard leeg). `install.sh` zet voor de proefinstallatie `http` en de
poort van Caddy (`HTTP_PORT`, 8080; demo 8090). Prod en servers met eigen domein houden de
standaard. Externe adressen (eigen website van een bakkerij, platformdomein, private apps) blijven
`https://`. Tests: `core/tests_host_url.py`, `tests/test_cron_env_whitelist.py`.

## Op een server

Zet in `.env` `MADEFLOW_DOMAIN` op je eigen domein (adressen `<slug>.<domein>`,
`<slug>-backoffice.<domein>`), `ALLOWED_HOSTS=.<domein>`, `SECURE_COOKIES=1`, en start met
`CADDY_SITES="<slug>.<domein>, <slug>-backoffice.<domein>, <slug>-kassa.<domein>"`,
`HTTP_PORT=80`, `HTTPS_PORT=443` en `LISTEN_PREFIX=` (leeg; zonder die regel luistert de
installatie alleen op de eigen computer en is de winkel van buiten onbereikbaar), en maak `PUBLIC_URL_SCHEME` en `PUBLIC_URL_PORT` leeg (links
in mails en menu worden dan `https://` zonder poort). Caddy haalt dan zelf certificaten.
Staat er nog een proxy vóór Caddy (Cloudflare, een tunnel, een load balancer), pas dan in
`deploy/zelf/Caddyfile` de regel `header_up CF-Connecting-IP` aan naar het adres dat die proxy
doorgeeft; anders delen alle bezoekers één adres en blokkeert de inlogrem iedereen tegelijk. Voor echte mail een
Postmark-token (`POSTMARK_SERVER_TOKEN`) in plaats van `EMAIL_SMTP_HOST`.

## Backup

`make backup` schrijft een `pg_dump` naar `backups/` (rechten 0600; staat in `.gitignore` en
`.dockerignore`). Terugzetten in een lege database:
`docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB"' < backups/<dump>.sql`.
Bewaar ook `.env`: zonder `FIELD_ENCRYPTION_KEY` zijn opgeslagen sleutels onleesbaar.

## Demo

`make demo` (`scripts/zelf/demo.sh`) draait dezelfde compose als los project `bakkerij-demo` met
eigen volumes, `.env.demo` (dev-settings, `DEBUG=1`, mail naar de console) en poort 8090. Zo komt
voorbeelddata nooit in de database van de echte bakkerij (besluit van de productowner 12 nov, 2a), en voldoet de
omgeving aan de voorwaarden van `seed_fictieve_demo` (`docs/features/fictieve-demo.md`).
`maak_demo_tenant` maakt de kale demo-tenant met eigenaar; een bestaande niet-demo-tenant met
dezelfde slug wordt geweigerd. Opnieuw draaien verandert niets; `make demo-weg` gooit alles weg.
Tests: `core/tests_maak_demo_tenant.py`, `tests/test_settings_tenant_defaults.py`
(`DevSettingsDatabaseTests`: `dev.py` volgt een gezette `DATABASE_URL`, anders SQLite zoals altijd).

## Bekende beperkingen (proefinstallatie 12 nov)

- Een migratie maakt een tenant `default`. `make bakkerij` zet hem daarna uit zolang hij leeg is
  (`manage.py zet_lege_standaardtenant_uit`; met medewerkers, klanten, producten of bestellingen blijft hij aan).
- Factuurnummers krijgen een prefix uit de naam plus F (Bakkerij De Proef: `BAKF`), los van
  de bestelnummers (`BAK`). Aan te passen per bakkerij (`Tenant.invoice_prefix`).
- Het MadeFlow-beeldmerk staat in de webshopfooter naast "Powered by MadeFlow". Ontbreekt het
  bestand, dan toont de footer alleen de tekst (`shop/templatetags/footer_merken.py`, test
  `shop/tests_footer_madeflow_logo.py`).
