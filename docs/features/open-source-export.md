# Open-source-export

Maakt uit één commit het pakket dat openbaar mag: alleen de bestanden die in het
publicatieregister op "meeleveren" staan en inhoudelijk beoordeeld zijn. De interne repository
wordt nooit zelf gepubliceerd; de export is het enige dat naar buiten gaat.

## Hoe het werkt

- `audit_checks/open_source_scan.py` zoekt per bestand naar privé-termen, mailadressen,
  telefoonnummers, IBAN's, IP-adressen en sleutels, en zet schone eigen bestanden op beoordeeld.
- `audit_checks/publication_guard.py --release <commit>` is de releasegate: elk bestand buiten
  de vaste uitsluitingen moet beoordeeld zijn, met ingevuld bewijs voor privacy, rechten en
  configuratie. `adapt` en `pending` blokkeren.
- `audit_checks/open_source_export.py --commit <commit> --out <map>` schrijft het pakket,
  alleen als de releasegate groen is. Het leest Git-objecten, nooit de werkmap, neemt geen
  `.git` mee en schrijft `EXPORT_MANIFEST.json` met een sha256 per bestand.
- `--controleer <map>` legt een geschreven pakket naast zijn manifest.

Het register staat in `docs/audit/open-source-2026-11-05/selection.json`.

## Een export maken

Draai achter elkaar, met de volledige commit-id van de stand die je wilt uitbrengen:

```bash
python3 -m audit_checks.publication_guard --release <commit>
python3 -m audit_checks.open_source_export --commit <commit> --out /pad/buiten/de/repo/madeflow
python3 -m audit_checks.open_source_export --controleer /pad/buiten/de/repo/madeflow
```

De map mag nog niet bestaan en mag niet binnen de repository liggen.

## Controleren vóór publicatie

De releasegate bewijst dat elk bestand beoordeeld is, niet dat het pakket werkt of schoon is.
Doe daarom na elke export ook dit, in de exportmap zelf:

1. **Zoekronde op privé-termen** met gewone tekstzoek over de hele map. De scan zoekt op hele
   woorden en mist samengestelde vormen; deze ronde vangt die.
2. **Volledige testreeks**: eerst `python manage.py compilemessages`, dan
   `python manage.py test --settings=bakery_backoffice.settings.test`. Een test die een privaat
   bestand verwacht moet overslaan, niet falen.
3. **Echte installatie**: `make install`, `make bakkerij NAAM=... EMAIL=...` en `make demo`;
   webshop, backoffice en demo moeten openen.

## Wat je hier niet moet doen

- Geen bestand op "meeleveren" zetten zonder het gelezen of gescand te hebben; bij beelden en
  databestanden hoort herkomst erbij (wie heeft het gemaakt, welke licentie).
- De export niet met de hand aanvullen. Ontbreekt er iets, pas dan het register aan en
  exporteer opnieuw.
- Geen geschiedenis meenemen: publiceer de export als eerste commit van een nieuwe repository.

## Hoe je het test

`python manage.py test audit_checks tests.test_publication_review tests.test_publication_guard --settings=bakery_backoffice.settings.test`
