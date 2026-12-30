# Editable houden van completed on_account orders vóór factuur

Bakker kan in de backoffice prijzen en regels (qty/prijs) corrigeren op een
`completed` on_account/wholesale-order zolang er nog geen factuur aan gekoppeld
is. Aanleiding: KRS-2026-0119 (BTW-afrondingsfout op uitgeleverde wholesale-
order, moest via shell-truc rechtgezet worden).

## Waar de code leeft

- `orders/services/order_edit.py`:
  - `NON_EDITABLE_STATUSES` (ongewijzigde set met uitgebreide docstring).
    Single source of truth voor drie consumers met opzettelijk strikte policy.
  - `OrderEditService.can_edit_lines` - versoepelde predicate, specifiek voor
    backoffice-line-edits. Staat completed on_account zonder factuur toe.
  - `OrderEditService._ensure_lines_editable` - fail-closed helper.
  - `OrderEditService.update_order_lines` en `.add_order_line` - aanroepers
    van `_ensure_lines_editable`.
  - `OrderEditService.update_order_lines_for_customer` - klant-pad. Blijft
    `_ensure_editable` (strikte oude policy) aanroepen en heeft een extra
    fail-closed defense `if actor_type == ActorType.CUSTOMER and
    order.status == "completed": raise`.
- `orders/services/order_edit.py:update_pickup_date` /
  `update_pickup_location` - **ongewijzigd**, blijven `_ensure_editable`
  gebruiken. Voorkomt dat een bakker per ongeluk een "afhaaldatum-verzet"-
  mail triggert op een al-opgehaalde order.

## Policy-matrix

| Status       | Payment       | Invoice gekoppeld | Line-edit (backoffice) | Datum/locatie | Klant-pad     |
|--------------|---------------|-------------------|------------------------|---------------|---------------|
| processing   | any           | n.v.t.            | mag                    | mag           | mag           |
| completed    | on_account    | nee               | **mag (nieuw)**        | mag niet      | mag niet      |
| completed    | on_account    | ja                | mag niet               | mag niet      | mag niet      |
| completed    | mollie/cod    | n.v.t.            | mag niet               | mag niet      | mag niet      |
| delivered    | any           | n.v.t.            | mag niet               | mag niet      | mag niet      |
| cancelled    | any           | n.v.t.            | mag niet               | mag niet      | mag niet      |
| refunded     | any           | n.v.t.            | mag niet               | mag niet      | mag niet      |

Klant-pad blijft strikt op completed (klant heeft na uitlevering geen
zelf-service-rechten meer). Defense-in-depth in de service voorkomt dat een
script of management-command die per ongeluk `update_order_lines_for_customer`
aanroept met `actor_type=CUSTOMER` toch zou slagen.

## Hoe testen

- Service-niveau: `orders/tests_order_edit_completed_window.py`
  `LineEditCompletedWindowTests` (14 tests): `can_edit_lines` voor alle
  status/payment/invoice-combinaties, `update_order_lines`/`add_order_line`
  happy + reject, regressie dat `can_edit`, `update_pickup_date` en
  `update_pickup_location` op completed blijven falen, plus klant-pad
  dubbele-defense-test.
- View-niveau (backoffice): `orders/tests_backoffice_lines_api.py`
  `BackofficeApiUpdateLinesCompletedOnAccountTests` (2 tests) - POST naar
  `orders:api_update_lines` happy-path zonder factuur + reject-path met
  gekoppelde factuur.
- Klant-pad regressie: `orders/tests_order_edit_lines_api.py`
  `CompletedOnAccountSerializerRegressionTests` (2 tests) -
  `OrderLineUpdateSerializer.is_valid()` blijft False op completed on_account
  zonder factuur EN met factuur (klant ziet geen versoepeling).

Draaien: `python manage.py test orders.tests_order_edit
orders.tests_order_edit_lines_api --keepdb -v 0`

## Audit-traceability

Bij elke `update_order_lines` of `add_order_line` op een order met
`status == "completed"` schrijft de service een extra `AuditLog`-entry
met `action="edit_after_completion"`, naast de bestaande line-events
(`line_added`, `line_quantity_changed`, `line_removed`).

Doel: BTW-controle en administratie kunnen onderscheiden of een edit
plaatsvond NA uitlevering. De marker-entry is een lichtgewicht extra,
geen vervanging voor de line-events.

Helper: `orders.services.audit.log_order_edited_after_completion(order,
actor_user, actor_type)`. Payload:
- `order_status_at_edit` - altijd `"completed"` (anders schrijft de
  service niets).
- `invoice_id_at_edit` - `None` in het normale gebruik (anders zou
  `can_edit_lines` de edit al hebben geblokkeerd).
- `payment_method` - meestal `"on_account"`, maar de marker draait op
  status, niet op betaalmethode.

NIET aangeroepen vanuit `update_order_lines_for_customer` (klant-pad
bereikt completed niet dankzij `_ensure_editable` + dubbele defense).
NIET in `update_pickup_date` / `update_pickup_location` (die loggen al
hun eigen events en mogen niet draaien op completed orders).

Tests: `orders/tests_order_edit_completed_window.py`
`PostCompletionAuditMarkerTests` - directe helper-aanroep + via
`update_order_lines` + regressie dat de marker NIET draait op
processing-orders.

## Wat niet doen

- Niet de `TRANSITIONS`-matrix in `orders/services/order_status.py` uitbreiden
  met `completed -> processing`. Dat zou valse status-historie genereren en
  automatische e-mail-side-effects triggeren.
- Niet `update_pickup_date` of `update_pickup_location` versoepelen op
  completed-orders. Risico: automatische "afhaaldatum-verzet"-mail naar
  klanten die hun bestelling al hebben.
- Niet de klant-pad-serializers in `orders/api/order_edit_serializers.py`
  versoepelen. Klant heeft na uitlevering geen edit-rechten.
- Niet `create_invoice_view` aanpassen. Factuur-creatie blijft
  `status == "completed"` als pre-conditie eisen; zodra de factuur er is gaat
  het slot weer dicht voor edits.
- Niet refactoren naar één can_edit met actor-parameter. Bewust uitgesteld
  tot er meer drivers zijn om te consolideren (`can_edit` + `can_edit_lines`
  blijven naast elkaar).

## Pre-existing scope-grens

`api_update_order_lines` (`orders/views/order_api.py:127`) parsed JSON
handmatig zonder Django Form of DRF Serializer. Dat is een pre-existing
afwijking van CLAUDE.md "Input: altijd via Form of Serializer", niet ontstaan
door deze fix. Bewust niet binnen deze hotfix gerepareerd; aparte modernisering
voor later.
