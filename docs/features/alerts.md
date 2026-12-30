# Alerts (backoffice-meldingen)

## Wat het doet
De bakker ziet in de backoffice een melding-badge met openstaande signalen die aandacht vragen, bijvoorbeeld "recept gewijzigd" of "boekhoud-sync mislukt". De badge toont het aantal ongelezen meldingen; een lijst toont de meldingen met de nieuwste bovenaan. Een melding wordt gemarkeerd als gelezen wanneer de bakker de bijbehorende actie afhandelt.

## Waarom het bestaat
Sommige gebeurtenissen mogen niet stil verdwijnen (een definitief mislukte boekhoud-sync herstelt niet vanzelf). De bakker heeft één plek nodig waar dat soort signalen zichtbaar blijft tot het is opgelost, zonder dat hij overal in het systeem hoeft te zoeken.

## Waar de code leeft
- `alerts/models.py` → `Alert`-model. `created_at` is `auto_now_add`; `Meta.ordering = ["-created_at"]`.
- `alerts/services.py` → `AlertService`: `create`, `unread_list`, `unread_count`, `mark_related_read`, `create_or_update_sync_alert`.
- `alerts/views.py` → `unread_alerts` (JSON-API voor de badge/lijst).
- `alerts/urls.py` → `/api/alerts/unread/`.
- `alerts/tests/test_api.py` → API- en volgorde-tests.

## Betaling zonder actieve bestelling
`payment_without_order_activation` (`AlertService.create_payment_without_activation_alert`) meldt dat er geld binnenkwam op een bestelling die de betaal-webhook niet naar `processing` mocht zetten, bijvoorbeeld omdat die al geannuleerd was. Voorheen bleef dat geval stil in de logs staan terwijl er wel betaald was (prod: KRS-2026-0478). De melding noemt ordernummer, bedrag en huidige status en linkt naar de order.

Gaat **niet** af als de order al leeft (`ORDER_STATUSES_ALREADY_ACTIVE` in `payments/services.py`: `processing`, `ready_pickup`, `ready_shipping`, `completed`). Dan slaat de webhook de transitie over en logt alleen `order_already_active_on_payment`. Aanleiding: een kassatafel staat vanaf het openen op `processing` (`not_paid`), dus elke tafel die met pin werd afgerekend gaf een valse melding (prod: KRS-2026-2196, 2203). Gaat wel af bij `cancelled`, `refunded`, en `pending`/`failed` waar de activering faalt.

Bewust **wegklikbaar** (staat niet in `SYSTEM_MANAGED_ALERT_TYPES`): alleen de bakker kan besluiten of de klant alsnog geleverd krijgt of zijn geld terug, dus er is geen teller die de melding automatisch sluit. Dedup op `(tenant, type, related_object_id, is_read=False)`, zodat een herhaalde webhook geen stapel maakt.

## Koppeling met het boekhoudpakket werkt niet meer (3 dec 2026)
`accounting_connection_broken` (`orders/services/accounting_connection_notice.py`) geldt voor SnelStart, Exact en Moneybird. De titel zegt wat er is en wat te doen ("SnelStart werkt niet meer: koppel opnieuw"), de tekst de reden en dat de bakker niet eerst moet ontkoppelen. Rood in de bel, met de tekst zichtbaar; de link gaat naar Instellingen > Boekhouding.

- **Aan**: SnelStart weigert de koppelsleutel (400 of 401) of meldt dat de koppeling daar is verwijderd; Moneybird weigert de refresh-token (400 of 401); bij Exact is de login verlopen of geweigerd. Alleen bij een actieve koppeling. Een storing of limiet zet niets aan.
- **Uit**: het eerstvolgende token, opnieuw koppelen of ontkoppelen. Bij Exact voor elke zaak aan dezelfde tokenketen. Niet wegklikbaar; eén per storing. Geen mail.
- **Pogingen**: een geweigerde sleutel of login (`AccountingConnectionError`) telt niet als poging van een factuur, dagomzet of betaalregistratie (`counts_as_attempt`). Zo komt een wachtend record tijdens een dode koppeling niet na vijf nachten op `failed_permanent`, en gaat het na het koppelen met de gewone herkansing mee. Andere fouten, ook een storing bij het pakket, tellen wel.
- MadeFlow merkt het pas bij de eerstvolgende aanroep naar het pakket, meestal de nachtrun.
- Tests: `orders/tests_services_accounting_connection_notice.py`.

## Volgorde-garantie
`AlertService.unread_list` ordent expliciet op `("-created_at", "-id")`. De `-id`-tiebreaker maakt de volgorde deterministisch bij gelijke `created_at` (twee meldingen in dezelfde tick krijgen dezelfde `auto_now_add`-timestamp; zonder tiebreaker is de rij-volgorde dan ongedefinieerd in Postgres). De getoonde "nieuwste eerst"-volgorde wiebelt zo niet. De `Meta.ordering` op het model blijft ongewijzigd; alleen de service-query draagt de tiebreaker.

## Hoe je het test
```
python manage.py test alerts
```
Test namen:
- `test_unread_newest_first` - meldingen komen nieuwste-eerst terug; forceert een gelijke `created_at` zodat alleen de `-id`-tiebreaker de volgorde bepaalt.
- `test_unread_returns_json_list` - de API geeft een JSON-lijst met de verwachte velden.
- `test_login_required` - de API vereist een ingelogde gebruiker.

## Wat je hier niet moet doen
- **Niet** de `Meta.ordering` op `Alert` wijzigen voor de tiebreaker; die hoort op de service-query (`unread_list`).
- **Niet** de tenant-scoping (`filter(tenant=...)`) uit de queries halen; meldingen zijn per tenant.
