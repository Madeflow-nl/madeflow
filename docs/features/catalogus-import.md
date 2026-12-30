# Catalogus-import (leverancierscatalogus naar producten)

## Wat het doet

Een leverancierscatalogus als JSON wordt in één keer omgezet in producten met
varianten, prijzen, teksten en optioneel foto's, binnen één bakkerij. Eerste
gebruik: het koffie-assortiment van BOOT voor Korenschoof (19 koffies; thee later met
dezelfde code). Per koffie een hoofdproduct, met de varianten maling x gewicht
als knoppen in de webshop.

## Waarom het bestaat

Negentien koffies met elk tot acht varianten met de hand invoeren is honderden
velden overtikken, en elke prijswijziging van de leverancier opnieuw. De import
is herhaalbaar: dezelfde JSON nog eens draaien werkt bij in plaats van te
verdubbelen.

## Het contract

```json
{"categorie": "Koffie", "producten": [
  {"sku": "BOOT-COL", "naam": "Colombia", "kort": "...", "lang": "...",
   "ingredienten": "100% arabica koffiebonen", "btw": "laag",
   "fotos": ["https://..."],
   "varianten": [
     {"sku": "BOOT-COL-B250", "naam": "Bonen 250 g", "gewicht_g": 250,
      "prijs_incl": "11.00", "houd_voorraad": true},
     {"sku": "BOOT-COL-E1000", "naam": "Gemalen espressopotje 1 kg",
      "gewicht_g": 1000, "prijs_incl": "42.50", "levertijd_dagen": 7}]}]}
```

- Verplicht: `categorie`; per product `sku`, `naam`, `btw` (slug van een
  bestaande btw-categorie), `varianten`; per variant `sku`, `naam`, `prijs_incl`.
- `fotos`: optioneel, maximaal twee (hoofd- en tweede foto), alleen `https://`.
  Alleen gezet als het product nog geen foto heeft.
- `levertijd_dagen` wordt de eigen besteltijd van de variant
  (`min_order_cutoff_days`): de webshop toont hem als "Op bestelling".
- `houd_voorraad: true` zet de vlag NIET. Voorraad aanzetten vraagt een getelde
  beginstand (zie `docs/features/voorraad-ingekochte-artikelen.md`); de import
  meldt die varianten als "voorraad later tellen".

## Hoe je het draait

```
python manage.py import_catalogus --tenant korenschoof koffie.json          # dry-run, schrijft niets
python manage.py import_catalogus --tenant korenschoof koffie.json --apply  # echt
```

Standaard een dry-run: per SKU "NIEUW", "GEWIJZIGD" of "ONGEWIJZIGD", plus per
variant met `houd_voorraad` een regel "VOORRAAD LATER TELLEN". Zonder `--tenant`
stopt het (geen standaard-bakkerij). Een fout in de catalogus wordt een nette
melding "Import gestopt, niets opgeslagen: ...". Op prod is dit rood: eerst de
dry-run tonen, dan pas `--apply` met akkoord.

## Waar de code leeft

- Command `products/management/commands/import_catalogus.py`: leest het bestand,
  roept de service aan, drukt het rapport af. Geen eigen logica.

- Service `products/services/catalog_import.py`, publieke functie
  `importeer_catalogus(tenant, data, *, toepassen, actor=None) -> ImportRapport`.
- Prijzen via de service-deur `set_product_price` (incl. btw naar excl).
- De import zet `exclude_from_production` niet (sinds 17 nov 2026): fysieke
  artikelen staan op het productie-overzicht, zodat losse bestellingen met
  droogwaren per afhaaldag klaargezet worden. Een tweede import laat het vinkje
  dat de bakker zelf zette staan; digitale producten sluit het model zelf uit.
- Een prijsregel die de bakker op "niet actief" zette blijft uit; de import
  werkt alleen het bedrag bij. Toont de standaard-categorie prijzen excl. btw,
  dan rekent de import `prijs_incl` zelf om.
- Het hoofdproduct krijgt `alleen_via_varianten` en de prijs van de goedkoopste
  variant. Staat een bestaand hoofdproduct nog los in een vaste bestelling of
  extra, dan stopt de import (die afspraak zou anders onbestelbaar worden). Webshop-lijst,
  categorie-tabs en de kassa-kiezer tonen alleen producten met een eigen prijs;
  op de kaart is het de "vanaf"-prijs. Bestellen gaat altijd via een variant.
- Elke nieuw of gewijzigd product: `log_activity` (`catalogus_import_nieuw`,
  `catalogus_import_gewijzigd`), plus na een echte run een samenvatting
  (`catalogus_import_toegepast`, "3 nieuw, 1 gewijzigd"). De dry-run logt niets.

## Garanties

- **Idempotent op SKU, per bakkerij.** Bestaande SKU = bijwerken, nieuwe =
  aanmaken. Een SKU van een andere bakkerij wordt nooit geraakt.
- **Alles of niets.** Eén transactie; een fout halverwege laat nul producten
  achter.
- **Dry-run is hetzelfde pad.** `toepassen=False` doet alles en rolt dan terug,
  zodat het rapport exact is wat de echte run doet. Foto's haalt en controleert
  de dry-run wel, maar bewaart hij niet (een bestand in media rolt niet mee terug).
- **Geen weesbestanden.** Stopt een echte run halverwege, dan worden al bewaarde
  fotobestanden weer verwijderd.
- **Fail-closed.** Ontbrekend veld, onbekende btw, prijs niet hoger dan nul, een
  foto die niet op te halen, geen (leesbare) afbeelding, niet-https of groter dan 10 MB is: `ValueError` met
  een Nederlandse zin, niets geschreven.
- **Transparante foto's op wit.** De gewone beeldverwerking maakt RGB van een
  foto, en dan wordt transparant zwart. De import zet transparantie eerst op wit.

## Hoe je het test

```
python manage.py test products.tests.test_services_catalog_import \
  products.tests.test_import_catalogus_command
```

## Wat je hier niet moet doen

- **Niet** de voorraadvlag laten zetten door de import. Een vlag zonder telling
  staat op nul en verdwijnt stil uit de winkel.
- **Niet** een foto opnieuw downloaden als het product er al een heeft; een
  import is een herhaalbare handeling, geen fotorefresh.
