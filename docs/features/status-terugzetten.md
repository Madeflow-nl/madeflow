# Status terugzetten (reverse naar In behandeling)

## Wat het doet
De bakker kan een order die op "Klaar voor afhaal" (`ready_pickup`) of "Klaar voor verzending" (`ready_shipping`) staat terugzetten naar "In behandeling" (`processing`). Edge case: een klant vraagt uitstel naar morgen, dan moet de order terug in productie. Terugzetten stuurt geen enkele mail en raakt geen factuur of dagomzet-correctie; het is puur een statuswijziging plus een audit-rij. De eindstatus "Afgerond" (`completed`) blijft expliciet terminaal en kan niet terug.

Het terugzetten gebeurt via de bestaande "Andere status…"-modal op de order-detailpagina (bewust géén aparte knop). Bij een `ready_*`-order staat "In behandeling" daar als keuze; klik je die, dan opent eerst een bevestigingsmodal ("Terugzetten naar In behandeling? De klant krijgt hiervan geen mail.") met een optioneel reden-veld, en pas op "Terugzetten" gaat de order terug. De vooruit-keuzes in diezelfde lijst blijven één klik; alleen het terugzetten krijgt de bevestiging. De revert loopt over de bestaande `orders:update_status`-route en mag nooit de demo email-capture-modal triggeren.

## Waarom het bestaat
Zonder deze edge zou de bakker een per ongeluk of te vroeg op "klaar" gezette order niet kunnen corrigeren zonder de order te annuleren en opnieuw aan te maken. De reverse is benigne: de order telt sowieso al mee in de productie (`PRODUCTION_STATUSES` bevat zowel `processing` als de `ready_*`-statussen), dus terugzetten verschuift niets in de productieplanning en stuurt geen klantcommunicatie de wereld in.

## Waar de code leeft
- `orders/services/order_status.py` → `TRANSITIONS` is de single source of truth. `ready_pickup` en `ready_shipping` hebben nu `processing` als toegestane volgende status, naast `completed` en `cancelled`. `OrderStatusService.transition()` valideert hiertegen.
- De side-effect-poorten in `_trigger_side_effects` blijven ongewijzigd: bevestigingsmail + auto-factuur zitten achter `old == "pending" and new == "processing"`, dus een reverse uit `ready_*` raakt ze niet. Geen side-effect vuurt op `new == processing` alleen.
- `orders/forms.py` → `OrderStatusUpdateForm` heeft een optioneel `revert_reason` (`CharField`, `max_length=500`).
- `orders/views/order_detail.py` → de `statuses`-context (de keuzes in de "Andere status…"-modal) is `TRANSITIONS[order.status]` min `cancelled`; voor een `ready_*`-order zit `processing` daar in (COMMIT_1-matrix-edge), bewust niet weggefilterd. De helper `is_status_revert(old_status, new_status)` in `orders/services/order_detail_context.py` voedt drie dingen: (1) de `can_revert`-context die de status-modal vertelt dat de "In behandeling"-keuze de bevestigingsmodal moet openen i.p.v. direct te submitten, (2) in `update_order_status` het meegeven van `revert_reason` als audit-reden plus de success-message "Order teruggezet naar In behandeling.", en (3) het overslaan van de demo email-capture-redirect (een revert stuurt geen mail). De oude status wordt vóór `transition()` vastgelegd omdat de service `order.status` in-memory muteert.
- `templates/orders/detail/_modal_revert_status.html` → de bevestigingsmodal (blauwdruk: `_modal_cancel_order.html`), ge-include in `order_detail.html`, gegate op `can_revert`. Opent via `$dispatch('revert-modal-open')`.
- `templates/orders/detail/_modal_status_change.html` → de "In behandeling"-keuze rendert bij `can_revert` als een knop die de status-modal sluit en `revert-modal-open` dispatcht (i.p.v. de directe submit-form). Alle andere keuzes blijven directe submits. Geen nieuwe CSS-classes.

## Hoe je het test
```
python manage.py test orders.tests_order_status orders.tests_forms orders.tests_order_status_views orders.tests_query_budget
```
Engine (`orders/tests_order_status.py`, klasse `RevertToProcessingTests`):
- `test_ready_pickup_to_processing_allowed` / `test_ready_shipping_to_processing_allowed` — reverse toegestaan.
- `test_completed_to_processing_still_blocked` — "Afgerond" blijft dicht.
- `test_revert_triggers_no_emails_or_invoice` — mockt `send_order_confirmation`, `send_order_cancelled` en `_auto_create_invoice` en asserteert dat ze NIET aangeroepen zijn; positief dat er een `OrderStatusLog`-rij (`ready_pickup -> processing`) bijkomt.
- `test_revert_allowed_with_locked_production_batch` — geen guard, ook niet bij een vergrendelde `ProductionBatch`.
- `test_revert_tenant_isolation` — reverse op tenant A raakt een order van tenant B niet.
- `test_status_track_unchanged_processing_stays_done` — read-side: "In behandeling" blijft "done" in de status-track, wordt geen klikbare reverse.

Interface:
- `orders/tests_forms.py`, `OrderStatusUpdateFormTest`: `test_valid_with_revert_reason` + `test_invalid_revert_reason_too_long` (501 tekens).
- `orders/tests_order_status_views.py`, `RevertStatusViewTests`: revert `ready_pickup -> processing` zet terug + geen mail + `revert_reason` als audit-reden; "teruggezet"-message; `pending -> processing` blijft forward (geen revert-message); demo-tenant geen `?demo_email`-redirect; `completed` geblokkeerd met nette foutmelding.
- Context: bij `ready_pickup`/`ready_shipping` staat `processing` in `statuses` én is `can_revert` True (keuze opent bevestiging); bij `pending` staat `processing` in `statuses` maar is `can_revert` False (forward, één klik).

## Wat het NIET doet
- `completed` / "Afgerond" terugzetten: blijft dicht (terminaal).
- `processing -> pending`: niet toegestaan; "Wacht op betaling" heropent de betaal-poort, een ander en riskanter geval.
- Undo van een al verstuurde mail, factuur of dagomzet-mutatie: niet nodig, want de reverse raakt die side-effects niet.
- De order naar een andere productiedag verschuiven: de reverse zet alleen de status terug; de productiedag hangt aan `order.production_date`, die de bakker via de bestaande afhaaldatum-actie aanpast.
- Reverse via de bulk-status-API: niet in scope; `bulk_status_api.py` biedt alleen forward-acties aan.
- Een nieuwe guard voor locked-batch of split-parent op de revert: bewust geen guard.
