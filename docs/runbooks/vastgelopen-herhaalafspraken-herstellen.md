# Vastgelopen herhaalafspraken herstellen

## Wanneer

Een herhaalafspraak heeft een afhaaldatum die al voorbij is en genereert geen orders meer. Signalen: een klant meldt dat zijn vaste bestelling niet meer komt, of de cron-log toont herhaaldelijk `closure_skipped>0` voor dezelfde tenant zonder dat `closure_shifted` meebeweegt.

Sinds de closure-shift-fix schuift de cron zelf door bij een sluiting, en weigert `generate_due_order` een afhaaldatum in het verleden. Dit runbook is er voor de afspraken die vóór die fix vast kwamen te zitten, en als vangnet bij elke andere oorzaak van achterstand (cron down, container uit, handmatige data-ingreep).

## Vereisten

- [ ] SSH-toegang naar de juiste host. Prod = `deploy@prod-server`, pad `/srv/bakery-platform`. Feature = `deploy@feature-server`, pad `/srv/bakery-feature`. Bevestig de host hardop voor je iets intikt.
- [ ] Je weet om welke tenant het gaat (slug), of je draait bewust over alle tenants.

## Stappen

### Stap 1: kijken (dit wijzigt niets)

Droogloop is de default: zonder `--apply` schrijft het commando niets weg.

```
ssh deploy@prod-server 'docker exec bakery-platform-web-1 python manage.py unstick_recurring_schedules'
```

Beperken tot één tenant:

```
ssh deploy@prod-server 'docker exec bakery-platform-web-1 python manage.py unstick_recurring_schedules --tenant=korenschoof'
```

De uitvoer toont per vastzitter het schedule-id, de klant, de oude datum en de voorgestelde nieuwe datum:

```
[korenschoof] 2 vastzitter(s):
  #7 Sanne Voorbeeld: 2026-07-30 -> 2026-08-20
  #2 Lars Esdoorn: 2026-08-01 -> 2026-08-22
Droogloop: er is niets gewijzigd. Gebruik --apply om te schrijven.
```

Staat er `Geen vastzitters gevonden.`, dan ben je klaar.

### Stap 2: lezen wat er voorgesteld wordt

Loop de regels langs. Klopt de voorgestelde datum met wat de klant verwacht? Zo niet, verzet die ene afspraak met de hand via de backoffice in plaats van dit commando; de bakker weet wat de klant afsprak, het commando niet.

### Stap 3: schrijven

```
ssh deploy@prod-server 'docker exec bakery-platform-web-1 python manage.py unstick_recurring_schedules --tenant=korenschoof --apply'
```

Elke regel eindigt op `VERZET` (gelukt) of `GEWEIGERD (<reden>)`. Een weigering stopt de rest niet.

Het schrijven loopt door `update_next_run_date`, dus met dezelfde controles als de backoffice: de locatie moet open zijn op die weekdag, de dagcap moet passen, en elke wijziging landt in `AuditLog` (`next_run_date_changed`). Dat is bewust anders dan het cron-pad: daar zou een volle dag de afspraak opnieuw laten vastlopen, hier is het informatie voor een mens.

### Stap 4: controleren

```
ssh deploy@prod-server 'docker exec bakery-platform-web-1 python manage.py unstick_recurring_schedules --tenant=korenschoof'
```

Verwacht: `Geen vastzitters gevonden.` Daarna pakt de eerstvolgende cron-run de afspraken gewoon op; controleer dat in de cron-log:

```
ssh deploy@prod-server 'docker exec bakery-platform-cron-1 sh -c "grep GENERATE_RECURRING_ORDERS /app/logs/cron.log | tail -3"'
```

## Als het misgaat

- **`GEWEIGERD (Voor product ... is op ... nog N beschikbaar)`**: de doeldag zit vol. Verhoog de cap voor die dag of verzet de afspraak met de hand naar een andere dag.
- **`GEWEIGERD (Locatie ... is gesloten op deze dag)`**: de openingsdagen van de locatie sluiten die weekdag uit. Pas de openingsdagen aan of kies een andere dag.
- **`GEEN DATUM (...)`**: de frequentie-configuratie van de afspraak deugt niet. Bekijk het schedule in de backoffice; dit commando raakt hem niet aan.

## Wat je hier niet doet

- Dit commando **niet** in de cron of het entrypoint hangen. Het hoort handwerk te blijven: bij het schrijven verschuift een datum die een klant verwacht.
- **Niet** `--apply` draaien zonder eerst de droogloop gelezen te hebben.
