# Taalbestanden bouwen en controleren

Status: test voor deploy. Dit runbook verleent geen deploy- of tenantvrijgave.

De image installeert GNU gettext. Na COPY compileert `python -m scripts.i18n_build`
de acht eigen `.po`-bestanden en bouwt vier JS-assets, vóór `USER appuser`.
De builder leest geen base/deploy-configuratie of `.env`, gebruikt geen database en
draait zonder netwerk. Host-.mo-bestanden komen niet in Git of de Docker-buildcontext.

De output in `/opt/madeflow-generated-static/i18n/` blijft in de runtime-image.
Web, mailworker en cron lezen dezelfde bestanden. Er wordt bij runtime-start niets
gecompileerd. De bestaande web-entrypoint voert collectstatic uit; Django's
ManifestStaticFilesStorage levert de hashes. Bestaande static-mounts blijven gelden.
Een volledige mail/PDF-render kan daarnaast het gedeelde staticmanifest nodig hebben.

## Lokaal

Met de projectomgeving en gettext geactiveerd, vanuit de checkout:

```sh
python -m scripts.i18n_build --output /private/tmp/meertaligheid-static
MADEFLOW_LANGUAGE_ASSET_DIR=/private/tmp/meertaligheid-static python manage.py runserver
```

`MADEFLOW_LANGUAGE_ASSET_DIR` kiest expliciet een lokale static-inputmap.
Releaseconfiguratie weigert te starten als een van de vier assets ontbreekt, leeg
of onleesbaar is. Er is geen uitzondering voor workers of managementcommands.
De builder gebruikt een eigen minimale configuratie en wordt hierdoor niet geblokkeerd.

## Imageproef vóór deploy

```sh
docker build -t madeflow-meertaligheid:local .
docker run --rm --network none madeflow-meertaligheid:local python -m scripts.check_language_image
```

De proef draait als appuser, controleert leesbaarheid van acht `.mo`-bestanden en
vier JS-assets, een Franse Django-loader en vier gehashte staticpaden. Hij draait
zonder web-entrypoint, geheimen of database en schrijft alleen tijdelijke collectstatic-output.
CI voert dezelfde proef uit. De Franse loaderproef bewijst geen Franse applicatieteksten.

Gerichte bronproeven: `tests.test_language_build`, `core.tests_language_assets` en
`tests.test_i18n_extract`. Feature-server-E2E, menselijke taalreview en gezamenlijke
EN/DE/FR-vrijgave blijven afzonderlijke stappen.
