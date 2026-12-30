# Bakplan-volumes

`manage.py bakplan_volumes --tenant-slug <slug> --categorie brood --dagen 14` print één regel
`PLAN[["2026-12-01", 42], ...]`: de broodaantallen per productiedag van vandaag tot en met
`dagen - 1` dagen vooruit. De energie-server (`~/electra/bakplan_sync.py`) leest die elk uur
voor het bakplan van de ovens.

## Waarom een eigen command

Tot 30 nov 2026 haalde de energie-server dit op via een SSH-sleutel met een volledige
Django-shell als forced command. Die sleutel kon elke Python-code op canary draaien. Nu is de
forced command dit command: de sleutel kan alleen deze telling lezen
(`docs/plans/archive/PLAN_BEHEERTOEGANG_DICHTZETTEN.md`).

## Wat telt

Zelfde definitie als de productielijst: orderregels met een status uit
`PRODUCTION_OVERVIEW_STATUSES` (`core/constants.py`), geen split-ouders, geen verzendkosten
(`is_shipping_fee`) of uitgesloten producten (`exclude_from_production`), plus
`StockProduction`. Alleen producten in de gevraagde categorie; bij een variant telt de categorie
van de ouder. Alles gescoped op de bakkerij uit `--tenant-slug`.

## Waar

- Service: `production/services/bakplan_volumes.py` (`bakplan_volumes`).
- Command: `production/management/commands/bakplan_volumes.py`; op PostgreSQL in een read-only
  transactie.
- Tests: `production/tests/test_services_bakplan_volumes.py`.

## Op de server

Sinds 30 nov 2026 staat in `authorized_keys` op canary voor de sleutel `electra-bakplan-sync`:
`restrict,command="docker exec -i bakery-platform-web-1 python manage.py bakplan_volumes --tenant-slug hlw --categorie brood --dagen 14"`.
Wat de aanroeper meestuurt, telt niet mee. `~/electra/bakplan_sync.py` roept dit command aan in
plaats van de shell (oud bestand als `.bak-20261130`). Vóór de omzetting gaven de oude
shell-route en dit command op canary dezelfde aantallen per dag.
