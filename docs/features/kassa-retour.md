# Kassa-retour

## Wat

Een afgeronde **directe kassa-verkoop** (toonbankverkoop) terugdraaien vanuit de kassa, met een verplichte reden en een audit-log. Onderdeel van Cluster B (#9). De retour wordt gestart vanuit de Geschiedenis-tab (Orders) op een kassa-verkoop-kaart.

## Waarom

Een medewerker slaat soms iets verkeerd aan of een klant brengt iets terug. Dat moet snel en gecontroleerd terug te draaien zijn, met een spoor van wie/wat/waarom (audit) en een nette boekhoud-correctie (dagomzet).

## Scope (bewust)

- **Alleen** `fulfilment_type="counter"` + status `completed`. Afgehaalde voorbestellingen zijn in de Geschiedenis wel terugvindbaar maar niet hier terug te draaien (credit van een gefactureerde order is een boekhoud-flow).
- **Niet na een factuur.** Heeft de verkoop een factuur (kassaknop "Factuur sturen"), dan weigeren service, serializer en knop de retour: de betaalde factuur bleef anders staan. Dat loopt via een creditfactuur in de backoffice. Zie `factuur-achteraf.md`.
- **Hele bon**, geen deel-retour (de codebase kent geen deel-refund).
- Terugbetaling: **contant** (alleen markeren) of, bij een QR/Mollie-verkoop, **Mollie-terugstort**. Pin = contant (terminal-retour is fase 2).
- Mag door `ROLE_CASHIER` (zoals verkopen), altijd met audit-log. Geen manager-gate (latere hardening).

## Waar leeft de code

- Input: `kassa/serializers.py::RetourSerializer` (order tenant-scoped + counter + completed; reden verplicht; Mollie alleen bij paid Mollie-payment).
- Service: `kassa/services/retour.py::process_retour` - fail-closed vangnet (ADR-0002 regel 2), in één transactie: optioneel `PaymentService.create_refund` (Mollie) -> `OrderStatusService.transition(order, "refunded", via="kassa")` (status + dagomzet-correctie + status-log) -> `orders/services/audit.py::log_kassa_retour`.
- View + url: `kassa/views.py::retour` + `kassa/urls.py` (`api/retour/`, `@role_required(ROLE_CASHIER)`).
- UI: retour-sheet in `templates/kassa/geschiedenis.html` + `static/js/kassa/geschiedenis.js` (COMMIT_4b).
- Audit: `core/models/audit_log.py::AuditLog`, action `kassa_retour`, `ActorType.STAFF`, field_changes `{bedrag, reden, refund_methode}`.

## Hoe testen

`python manage.py test kassa.tests_retour --keepdb`. Dekt: contant happy (refunded + audit-regel), al-terugbetaald geblokkeerd, lege reden (serializer EN service), niet-counter geweigerd, Mollie zonder paid payment geweigerd, view-permissie (cashier 200 / niet-cashier 403).

## Niet doen

- Geen deel-retour, geen retour van voorbestellingen, geen pin-terminal-retour.
- Niet de annuleer-route (`orders/views/cancel.py`) gebruiken - dat mikt op `cancelled`. Retour gaat via de status-machine naar `refunded`.
- Geen Mollie-terugstort zonder een paid Mollie-payment (fail-closed).

## In delen betaald, en contant terug op een andere betaalwijze

- Een verkoop die in delen betaald is kan alleen contant terug; via Mollie weigert.
- Contant terug op pin, QR of bitcoin maakt een correctierij met totaal nul die het bedrag
  van die betaalwijze naar de kas schuift (`orders/services/contant_teruggave.py`).
- De bon en het dagrapport noemen per betaalwijze haar eigen deel (`verdeling_gemengd`).
- Hetzelfde geldt voor het verschil dat bij afhalen contant teruggaat (`afhaal_edit.py`); de
  oudste betaling geeft als eerste toe, zoals in de dagomzet.

## Retour op een kopiebon (4 dec 2026)

Een verkoop met een factuur via de dagomzet (`Invoice.via_dagomzet`) mag gewoon retour. De
bestelling gaat op terugbetaald; de kopiebon krijgt een volledig creditdocument dat niet naar
het pakket gaat. Een echte factuur (op rekening) blijft geweigerd: die loopt via een
creditfactuur in de backoffice. Zie `docs/features/factuur-achteraf.md`.

## Retour van een verkoop met een cadeaubon

Was (een deel van) de verkoop met een cadeaubon betaald, dan gaat dat deel terug op de bon en
alleen de rest contant de la uit; de kastelling telt het bondeel niet mee. Zat er een verkochte
cadeaubon in de verkoop, dan vervalt die bon, tenzij er al iets van uitgegeven is: dan weigert de
retour. Zie `docs/features/kassa-cadeaubon.md` (Terugzetten).
