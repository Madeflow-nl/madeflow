# Tracking token altijd aanwezig op orders

## Wat het doet
Elke order krijgt automatisch een tracking token bij aanmaken, ongeacht hoe de order is aangemaakt (webshop checkout, order split, kassa, admin, shell). Klanten die een review-mail ontvangen hebben altijd een werkende rating-link.

## Waarom het bestaat
Review-mails voor orders zonder tracking token bevatten lege rating-links. Klanten klikken op niets. Ontdekt op 2026-04-12: 0 ratings van 1431 verstuurde review-mails voor Korenschoof. Na onderzoek bleken split-children en kassa-orders geen token te krijgen omdat `set_tracking_token()` alleen in het checkout-pad werd aangeroepen.

Drie bronnen van tokenloze orders:
1. **Split children** (`orders/services/order_split.py`) - 3 orders (KRS-2026-0028/0029/0030)
2. **Kassa/handmatige orders** - 4 orders (KRS-2026-0072 t/m 0075), geen idempotency_key, geen status logs
3. **WooCommerce import** - 1425 oude WOO-orders (niet meer relevant, krijgen geen nieuwe review-mails)

## Waar de code leeft
- `orders/models/order.py` - `Order.save()` genereert token als die ontbreekt (de fix)
- `orders/services/order_split.py` - split-pad dat eerder geen token zette
- `orders/services/order_create_persist.py` - opslag in het checkout-pad, heeft al `set_tracking_token()` (redundant na fix, mag blijven staan)
- `orders/services/order_status.py` - `_send_payment_failed_email`: bij webhook-context is `shop.urls` niet geladen (TenantRoutingMiddleware kiest urlconf per host). Reverse van `shop-payment-retry` gebruikt expliciet `urlconf="shop.urls"` met fallback bij `NoReverseMatch`, zodat de email-trigger niet faalt nu tracking_token altijd gevuld is.
- `notifications/management/commands/send_review_requests.py` - stuurt review-mails, checkt niet op token
- `orders/tests_order_model.py` - tests voor token-generatie in save()

## Hoe je het test
```
python manage.py test orders.tests_order_model
```

Test namen:
- `test_save_generates_tracking_token` - nieuw aangemaakte order krijgt automatisch een token
- `test_save_preserves_existing_token` - bestaande token wordt niet overschreven bij save
- `test_split_child_gets_tracking_token` - split child heeft eigen token na execute_split

## Wat je hier niet moet doen
- **Niet** de `set_tracking_token()` call verwijderen uit `order_create_persist.py` - die is redundant maar onschuldig (save is idempotent), en verwijderen is een onnodige drive-by change
- **Niet** de `tracking_token_hash` logica weghalen - die wordt niet actief gebruikt maar is onderdeel van het token-systeem
- **Niet** bestaande tokenloze orders backfillen via migratie - de 1425 WOO-orders krijgen toch geen nieuwe review-mails, en de 7 Korenschoof-orders zijn al afgehandeld. Nieuwe orders zijn gedekt door de save() fix
- Let op: `tracking_token` is een UUIDField met `unique=True` - de generatie in save() moet uuid4 gebruiken (geen collision risico in de praktijk, maar bewust van de constraint)
