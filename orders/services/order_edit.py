"""
Service for editing orders.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import get_language, gettext, gettext_noop

from accounts.utils import account_for_customer
from core.logging import get_logger
from core.models.audit_log import ActorType
from orders.models import Order, OrderLine, PickupLocation
from orders.services.aanvullende_factuur import plan_aanvulling
from orders.services.audit import (
    log_order_line_added,
    log_order_line_quantity_changed,
    log_order_line_removed,
)
from orders.services.capacity import validate_capacity_delta
from orders.services.cutoff import is_cutoff_passed
from orders.services.interne_bestelling import herbereken_regels
from orders.services.order_edit_snapshot import snapshot_voor_nieuwe_regel
from orders.services.order_line_pricing import stukprijs_incl_bij_bewerken
from orders.services.order_pickup_edit import update_pickup_date as update_pickup_date
from orders.services.order_pickup_edit import update_pickup_location as update_pickup_location
from orders.services.order_slot_edit import update_pickup_slot as update_pickup_slot
from orders.services.pakket_herrekening import (
    herreken_na_wijziging,
    mag_herrekenen,
    productregels_snapshot,
)
from orders.services.prepaid_edit import ensure_plan_allowed
from pricing.services import get_effective_cutoff, resolve_price_for_account
from pricing.utils import CENTS
from products.models import PriceCategory, Product
from vouchers.services.sale_guard import check_new_line
from vouchers.services.single_purpose import ensure_single_bon_kept

if TYPE_CHECKING:
    from core.models import Tenant

# Orders in deze statussen mogen niet bewerkt worden door de algemene
# `OrderEditService.can_edit`-poort.
#
# Gebruikt door drie consumers met opzettelijk DEZELFDE strikte policy:
#   1. `OrderEditService.can_edit` -> `update_pickup_date`,
#      `update_pickup_location`, `update_order_lines_for_customer` (klant-pad).
#   2. De DRF-serializers in `orders/api/order_edit_serializers.py` voor het
#      klant-pad (PickupDateUpdateSerializer, OrderLineUpdateSerializer,
#      LocationUpdateSerializer).
#
# Voor BACKOFFICE-line-edits geldt een versoepelde policy via
# `OrderEditService.can_edit_lines`: completed on_account-orders zonder factuur
# zijn bewerkbaar (order 2026-0119), en niet-terminale orders (processing/pending)
# zijn bewerkbaar OOK na de bestel-cutoff (cutoff is een klant-self-service-rem;
# de balie beslist zelf). `delivered`, `cancelled`, `refunded` en een lopende
# Mollie-bijbetaling blijven OOK daar hard geblokkeerd.
NON_EDITABLE_STATUSES = {"delivered", "completed", "cancelled", "refunded"}

# Eén melding voor kassa en backoffice: een gefactureerde bestelling ligt vast. De msgid
# staat hier; de klant krijgt hem vertaald bij het weigeren (51T012).
INVOICED_LINES_LOCKED = gettext_noop(
    "Deze bestelling is al gefactureerd; de artikelen liggen vast. Verkoop extra's los."
)

logger = get_logger(__name__)

#: Korte datum in een klantmelding per taal; NL blijft "20-11-2026" (51T012).
_KORTE_DATUM = {"en": "%d/%m/%Y", "de": "%d.%m.%Y", "fr": "%d/%m/%Y"}


def _korte_datum(dag: date) -> str:
    return dag.strftime(_KORTE_DATUM.get((get_language() or "nl")[:2], "%d-%m-%Y"))


class OrderEditNotAllowed(ValueError):
    """Raised wanneer een edit-pad wordt geblokkeerd door `OrderEditService.can_edit`.

    Subclass van ValueError voor backward-compat met bestaande
    `except ValueError`-handlers in `orders/views/order_api.py`.
    """


def _serialize_order_line(line: OrderLine) -> dict[str, Any]:
    """Serialiseer een orderregel voor de edit-API-respons (None-veilig voor vrije regels)."""
    return {
        "id": line.id,
        "product_id": line.product.id if line.product else None,
        "product_name": line.product.name if line.product else (line.line_description or ""),
        "quantity": line.quantity,
        "unit_price": str(line.unit_price),
        "line_total": str(line.line_total_incl_vat),
        "total_price_excl": str(line.total_price),
        "total_tax": str(line.total_tax or Decimal("0.00")),
        "promo_discount": str(line.promo_discount),  # actiekorting: orderdetail volgt de server
    }


def _capacity_line_tuples(order: Order) -> list[tuple[int, int]]:
    """(product_id, quantity)-tuples van een order voor de capaciteits-delta-check.

    Vrije regels (product=None) tellen niet mee: ze verbruiken geen
    product-capaciteit. Filtert meteen het None-type weg voor de checker.
    """
    return [
        (line.product_id, line.quantity)
        for line in order.lines.all()
        if line.product_id is not None
    ]


class OrderEditService:
    """Service for editing orders."""

    @staticmethod
    def _lock_order(order: Order, tenant: Tenant) -> None:
        """Lees de actuele order onder een rijlock vóór regel- of capaciteitslocks.

        De caller houdt zijn transactie open tot alle wijzigingen zijn opgeslagen.
        Het doorgegeven object blijft bruikbaar, maar verouderde velden vervallen.
        """
        if order.tenant_id != tenant.pk:
            raise OrderEditNotAllowed(gettext("Bestelling hoort niet bij deze bakkerij."))
        if Order.objects.for_tenant(tenant).select_for_update().filter(pk=order.pk).first() is None:
            raise OrderEditNotAllowed(gettext("Bestelling bestaat niet meer."))
        order.refresh_from_db()

    @classmethod
    def can_edit(
        cls, order: Order, now: datetime | None = None, *, cutoff_exempt: bool = False
    ) -> bool:
        """Return True als de order op dit moment bewerkt mag worden.

        Drie guardrails:
        1. `NON_EDITABLE_STATUSES`-set (delivered/completed/cancelled/refunded).
        2. Cutoff via `is_cutoff_passed(pickup_date, now, tenant)`. Tenant zonder
           `cutoff_time` heeft geen tijd-grens; alleen status telt dan.
        3. Pending modification (COMMIT_13): klant of bakker mag geen tweede
           wijziging starten zolang een Mollie-bijbetaling open staat.
        4. Split parent: de moeder van een gesplitste bestelling is audit-spoor,
           de kinderen zijn de echte bestellingen.

        `cutoff_exempt=True` slaat guardrail 2 over (balie-pad): de balie mag
        afhaalgegevens verzetten ook na de bestel-cutoff, net zoals
        `can_edit_lines` regel-edits cutoff-vrij toestaat. De status- en
        pending-modification-blokkades blijven ook dan gelden. Default False
        (fail-closed: klant-self-service blijft cutoff-gebonden).

        `now` is optioneel; default `timezone.localtime()`. Pickup_date kan None
        zijn voor delivery-orders - dan slaan we de cutoff-check over.
        """
        if order.status in NON_EDITABLE_STATUSES:
            return False
        if cls._is_split_parent(order):
            return False
        if order.has_pending_modification:
            return False
        if cutoff_exempt:
            # Balie-pad: cutoff is een klant-self-service-rem, niet voor de balie.
            return True
        if order.pickup_date is None:
            return True
        if now is None:
            now = timezone.localtime()
        cutoff = get_effective_cutoff(order.tenant)
        return not is_cutoff_passed(
            order.pickup_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days
        )

    @staticmethod
    def _is_split_parent(order: Order) -> bool:
        """Of dit de moeder van een gesplitste bestelling is; die bewerkt niemand.

        Twee redenen. De parent is dood voor business logic
        (``docs/reference/ORDER_SPLIT_INVARIANTS.md``): zijn regels staan er nog
        als spoor, de kinderen dragen de werkelijkheid. En het rekent scheef: de
        plafond-tellingen laten de parent weg, terwijl het edit-pad zijn regels
        wel als eigen bijdrage teruggeeft. Netto zou dat ruimte boven de dag-,
        week-, periode- en deegpot-limiet vrijspelen die er niet is.
        """
        return bool(getattr(order, "is_split_parent", False))

    @classmethod
    def _ensure_editable(cls, order: Order, action: str, *, cutoff_exempt: bool = False) -> None:
        """Raise OrderEditNotAllowed als can_edit False is. Bevat actie-context.

        `cutoff_exempt` gaat door naar `can_edit` voor het balie-pad (cutoff-vrij).
        """
        if not cls.can_edit(order, cutoff_exempt=cutoff_exempt):
            raise OrderEditNotAllowed(
                f"Order {order.pk} mag niet bewerkt worden voor actie '{action}' "
                f"(status={order.status}, pickup_date={order.pickup_date})."
            )

    @classmethod
    def can_edit_lines(cls, order: Order, now: datetime | None = None) -> bool:
        """Predicate voor LINE-EDIT door backoffice. Versoepelde policy.

        Verschilt op twee punten van `can_edit`:
          1. `completed` is bewerkbaar bij payment_method == 'on_account' EN
             invoice_id is None (order 2026-0119, BTW-correctie-venster).
          2. Niet-terminale orders (processing/pending) zijn bewerkbaar OOK na
             de bestel-cutoff. De cutoff is een rem op klant-self-service (zie
             `can_edit`); baliepersoneel beslist zelf om aan de balie nog iets
             toe te voegen. Herstelt het gedrag van vóór de cutoff-guardrail.

        Hard geblokkeerd blijft: `delivered`, `cancelled`, `refunded`, een
        lopende Mollie-bijbetaling (`has_pending_modification`), de moeder van
        een gesplitste bestelling en een gefactureerde bestelling (factuur en
        boekhouding zouden anders afwijken; extra's worden aan de kassa een losse
        bon, docs/features/kassa-upsell-gefactureerd.md). `now` wordt geaccepteerd voor symmetrie met
        `can_edit` maar is hier cutoff-exempt.

        Gebruikt door `update_order_lines` en `add_order_line`. NIET door
        `update_pickup_date` / `update_pickup_location` /
        `update_order_lines_for_customer` (die blijven `can_edit` gebruiken).
        """
        if order.status in {"delivered", "cancelled", "refunded"}:
            return False
        if order.invoice_id is not None:
            return False
        # Vangnet naast de grendel in de backoffice-view (orders/views/order_api.py):
        # dezelfde regel, twee lagen, zodat een nieuw aanroeppad hem niet mist.
        if cls._is_split_parent(order):
            return False
        if order.status == "completed":
            if order.payment_method != "on_account":
                return False
            if order.has_pending_modification:
                return False
            return True
        # Balie-pad is cutoff-exempt (zie docstring punt 2); alleen een lopende
        # Mollie-bijbetaling blokkeert nog (in-flight state).
        if order.has_pending_modification:
            return False
        return True

    @classmethod
    def _ensure_lines_editable(cls, order: Order, action: str) -> None:
        """Raise OrderEditNotAllowed als can_edit_lines False is."""
        if order.invoice_id is not None:
            raise OrderEditNotAllowed(gettext(INVOICED_LINES_LOCKED))
        if not cls.can_edit_lines(order):
            raise OrderEditNotAllowed(
                f"Order {order.pk} mag niet bewerkt worden voor actie '{action}' "
                f"(status={order.status}, invoice_id={order.invoice_id}, "
                f"payment_method={order.payment_method})."
            )

    @transaction.atomic
    def update_order_lines(
        self,
        order: Order,
        updates: list[dict[str, Any]],
        request_id: str | None = None,
        actor_user: Any = None,
        actor_type: str = ActorType.SYSTEM,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        Update order lines with new quantities and prices.

        This method replaces ALL order lines with the provided updates.
        Any existing lines not in the updates list will be deleted.

        Args:
            order: Order instance
            updates: List of dicts with keys: line_id, quantity, price
            request_id: Optional request ID for idempotency

        Returns:
            Dict with success status and updated order lines
        """
        self._lock_order(order, order.tenant)
        self._ensure_lines_editable(order, action="update_order_lines")
        from gifts.services.order_policy import ensure_gift_lines_kept

        ensure_gift_lines_kept(order, updates)  # cadeauregel blijft: zelfde aantal, EUR 0 (spec 27)
        from promotions.services.policy import (
            freeze_rescaled_discount,
            keeps_frozen_discount,
            settle_line_discount,
            sync_redemption_discount,
        )

        # Marker-entry voor BTW/administratie als deze edit op een al-completed
        # order plaatsvindt (order 2026-0119, can_edit_lines-venster).
        if order.status == "completed":
            from orders.services.audit import log_order_edited_after_completion

            log_order_edited_after_completion(order, actor_user=actor_user, actor_type=actor_type)
        # Validate updates
        update_line_ids = set()
        for update in updates:
            line_id = update.get("line_id")
            quantity = update.get("quantity")
            price = update.get("price")
            if not line_id:
                raise ValueError("line_id is required for each update")
            if quantity is None or quantity < 1:
                raise ValueError("quantity must be >= 1")
            if price is None or price < 0:
                raise ValueError("price must be >= 0")
            update_line_ids.add(line_id)

        # Capacity-delta-check: bouw new_lines via line_id → product_id mapping
        # uit huidige DB-state, daarna delta-validatie (own contributie afgetrokken).
        # R8.8: backoffice mag overschrijden via force=True (bewuste keuze
        # na confirm-modal).
        if not force:
            line_to_product = dict(
                OrderLine.objects.filter(order=order, id__in=update_line_ids).values_list(
                    "id", "product_id"
                )
            )
            new_lines: list[tuple[int, int]] = [
                (line_to_product[u["line_id"]], int(u["quantity"]))
                for u in updates
                if u["line_id"] in line_to_product
            ]
            validate_capacity_delta(order, new_lines)

        voor = productregels_snapshot(order)  # pakketten alleen herrekenen als producten wijzigen
        # Audit: snapshot oude qty per line_id zodat we delta kunnen loggen
        old_qty_by_line: dict[int, int] = dict(
            OrderLine.objects.filter(order=order).values_list("id", "quantity")
        )

        # Delete lines not in updates (lines that were removed) + audit
        deleted_lines = list(
            OrderLine.objects.filter(order=order)
            .exclude(id__in=update_line_ids)
            .values("id", "product_id", "quantity")
        )
        for removed in deleted_lines:
            log_order_line_removed(
                order, removed_line_data=dict(removed), actor_user=actor_user, actor_type=actor_type
            )
        OrderLine.objects.filter(order=order).exclude(id__in=update_line_ids).delete()

        # Update or keep existing lines
        updated_lines = []
        for update in updates:
            line_id = update["line_id"]
            quantity = int(update["quantity"])
            price = Decimal(str(update["price"]))

            try:
                line = OrderLine.objects.get(id=line_id, order=order)
            except OrderLine.DoesNotExist as err:
                raise ValueError(f"OrderLine {line_id} not found for this order") from err
            # Actiekorting: ongewijzigd blijft bevroren; ander aantal tegen dezelfde prijs houdt
            # de korting per stuk (besluit 12); echt herprijzen laat zijn deel vervallen.
            if keeps_frozen_discount(line, quantity, price):
                updated_lines.append(_serialize_order_line(line))
                continue
            promo_share = settle_line_discount(order, line, quantity, price, actor_user)

            # Price coming from UI is "incl. BTW" (unit_price_incl_vat)
            # We need to convert to excl. tax for storage
            price_incl_vat = price
            total_incl_vat = stukprijs_incl_bij_bewerken(line, price_incl_vat) * quantity

            # BTW canoniek uit de incl-prijs halen met het tarief van de regel
            # (geen ratio-schaling die uiteenloopt). Het order-totaal komt
            # daarna per tarief uit recalculate_totals (zie pricing.vat).
            rate = line.tax_rate
            if rate is not None and rate > 0:
                new_total_tax = (total_incl_vat * rate / (1 + rate)).quantize(
                    CENTS, rounding=ROUND_HALF_UP
                )
                new_total_excl = total_incl_vat - new_total_tax
            else:
                # Geen (geldig) tarief: incl == excl, geen btw.
                new_total_excl = total_incl_vat
                new_total_tax = None

            old_qty = old_qty_by_line.get(line.id, line.quantity)
            line.quantity = quantity
            line.unit_price = new_total_excl / quantity if quantity > 0 else Decimal("0.00")
            line.total_price = new_total_excl
            if new_total_tax is not None:
                line.total_tax = new_total_tax
            # Incl-snapshot bijwerken: UI stuurt incl-prijs voor B2C (ADR-0006).
            # Voor B2B/onbekend valt dit terug op None en gebruikt property fallback.
            if line.unit_price_incl is not None or price_incl_vat:
                line.unit_price_incl = price_incl_vat.quantize(Decimal("0.01"))
            freeze_rescaled_discount(line, promo_share)
            line.save()

            if old_qty != quantity:
                log_order_line_quantity_changed(
                    order, line, old_qty, quantity, actor_user=actor_user, actor_type=actor_type
                )

            updated_lines.append(_serialize_order_line(line))

        sync_redemption_discount(order)  # verzilvering volgt de resterende regelkortingen
        herbereken_regels(order)
        ensure_single_bon_kept(order)
        herreken_na_wijziging(order, actor_user=actor_user, actor_type=actor_type, voor=voor)

        return {
            "success": True,
            "lines": updated_lines,
            "order_total": str(order.total_incl_vat),
            "total_excl_vat": str(order.total_excl_vat),
            "vat_amount": str(order.vat_amount),
        }

    @transaction.atomic
    def update_order_lines_for_customer(
        self,
        order: Order,
        new_lines: list[tuple[int, int]],
        actor_user: Any = None,
        actor_type: str = ActorType.CUSTOMER,
        price_plan: dict[str, Any] | None = None,
        cutoff_exempt: bool = False,
    ) -> dict[str, Any]:
        """Klant-pad: vervang volledige set order-regels.

        Input is `[(product_id, quantity)]`. Prijs wordt INTERN berekend via
        `resolve_price(product, customer.price_category)`. Geen prijs-parameter
        (fail-closed tegen DevTools-tweak via API).

        Regels in `new_lines` die niet bestaan: toegevoegd (audit: line_added).
        Bestaande regels niet in `new_lines`: verwijderd (audit: line_removed).
        Bestaande regels met andere qty: bijgewerkt (audit: line_quantity_changed).
        """
        self._lock_order(order, order.tenant)
        self._ensure_editable(
            order, action="update_order_lines_for_customer", cutoff_exempt=cutoff_exempt
        )
        # Dubbele fail-closed defense: ook als `_ensure_editable` ooit verzwakt wordt voor het
        # klant-pad, bewerkt een klant NOOIT een completed-order (geen zelf-service na uitlevering).
        if actor_type == ActorType.CUSTOMER and order.status == "completed":
            raise OrderEditNotAllowed(
                f"Klanten mogen geen completed orders bewerken (order {order.pk})."
            )
        # Een cadeauorder wijzigt de klant niet zelf en een cadeauproduct komt er
        # niet bij (spec 27); ook de promote van een wijzigingsbetaling komt hier langs.
        from gifts.services.order_policy import ensure_customer_lines_allowed

        ensure_customer_lines_allowed(order, new_lines)
        # Alleen NIEUWE producten: een bestaande (oude) regel mag de klant nog
        # wel aanpassen of weghalen.
        from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

        bestaand = set(order.lines.values_list("product_id", flat=True))
        weiger_hoofdproduct_met_varianten(
            order.tenant, (pid for pid, _qty in new_lines if pid not in bestaand)
        )
        # Vangnet (B3): dezelfde productregels als de checkout, ook als een caller
        # de serializer overslaat.
        from orders.services.product_rules import ensure_customer_edit_allowed

        ensure_customer_edit_allowed(order, new_lines, cutoff_exempt=cutoff_exempt)
        validate_capacity_delta(order, new_lines)

        from orders.services.customer_line_pricing import price_customer_lines

        plan = price_plan if price_plan is not None else price_customer_lines(order, new_lines)
        ensure_plan_allowed(order, plan, new_lines, cutoff_exempt=cutoff_exempt)
        priced = {row["product_id"]: row for row in plan["lines"]}
        new_qty_by_product: dict[int, int] = dict(new_lines)
        current_by_product = {line.product_id: line for line in order.lines.all()}

        # 1. Verwijder regels die niet in de nieuwe lijst staan
        for product_id, line in current_by_product.items():
            if product_id not in new_qty_by_product:
                removed_data = {
                    "id": line.id,
                    "product_id": product_id,
                    "quantity": line.quantity,
                    "unit_price": str(line.unit_price),
                }
                log_order_line_removed(
                    order,
                    removed_line_data=removed_data,
                    actor_user=actor_user,
                    actor_type=actor_type,
                )
                line.delete()

        # 2. Toevoegen of qty-update
        for product_id, qty in new_lines:
            existing = current_by_product.get(product_id)
            fields = dict(priced[product_id])
            fields.pop("product_id")
            for name in ("unit_price", "unit_price_incl", "total_price", "total_tax", "tax_rate"):
                if fields[name] is not None:
                    fields[name] = Decimal(fields[name])
            if existing is None:
                # Het interne prijsplan bevat uitsluitend tenant-gevalideerde producten.
                product = Product.objects.for_tenant(order.tenant).get(pk=product_id)
                fields.update(
                    snapshot_voor_nieuwe_regel(order, product, fields.get("selected_options"))
                )
                added = OrderLine.objects.create(order=order, product=product, **fields)
                check_new_line(added)  # vangnet cadeaubon
                log_order_line_added(order, added, actor_user=actor_user, actor_type=actor_type)
            else:
                old_qty = existing.quantity
                if old_qty != qty:
                    for name, value in fields.items():
                        setattr(existing, name, value)
                    existing.save(update_fields=[*fields, "updated_at"])
                    log_order_line_quantity_changed(
                        order,
                        existing,
                        old_qty,
                        qty,
                        actor_user=actor_user,
                        actor_type=actor_type,
                    )

        order.recalculate_totals()
        ensure_single_bon_kept(order)
        if order.total != Decimal(plan["total"]):
            raise ValueError("Het ordertotaal wijkt af van het afgesproken prijsplan.")
        # Onbetaald staan de pakketten al in het plan (normaliseer_klantregels); nooit na
        # het plan nog een bedrag wijzigen. Betaald: alleen de waarschuwing in het logboek.
        if not mag_herrekenen(order):
            herreken_na_wijziging(order, actor_user=actor_user, actor_type=actor_type)
        plan_aanvulling(order)  # bijbestelling na de factuur: eigen aanvullende factuur
        return {"success": True, "order_total": str(order.total_incl_vat)}

    @transaction.atomic
    def add_order_line(
        self,
        order: Order,
        product_id: int,
        quantity: int,
        price_override: Decimal | None = None,
        request_id: str | None = None,
        actor_user: Any = None,
        actor_type: str = ActorType.SYSTEM,
        force: bool = False,
        selected_option_ids: list[int] | None = None,
        custom_text: str | None = None,
        keuzes: list[tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        """
        Add a new order line with category-aware pricing, VAT and options.

        Uses order.customer.price_category to determine the correct price
        via resolve_price() (supports variant fallback + derived pricing).
        Calculates VAT from product.vat_category.rate.

        Args:
            order: Order instance
            product_id: Product ID
            quantity: Quantity to add (>= 1)
            price_override: Optional price override (uses category price if not provided)
            request_id: Optional request ID for idempotency
            selected_option_ids / keuzes: zoals ``create_order`` (``_resolve_selected_options``).
            custom_text: Optionele persoonlijke tekst; zelfde regel en toeslag als
                ``create_order`` (``apply_custom_text``). Samenvoegen gebeurt alleen
                met een regel met dezelfde tekst (ook "geen tekst"), zodat extra
                stuks nooit stil een tekst van een andere regel overnemen.

        Returns:
            Dict with success status and new order line

        Raises:
            ValueError: if order is in non-editable status, product not found,
                option not available for the price category, etc.
        """
        self._lock_order(order, order.tenant)
        self._ensure_lines_editable(order, action="add_order_line")
        # Marker-entry voor BTW/administratie als deze edit op een al-completed
        # order plaatsvindt (order 2026-0119, can_edit_lines-venster).
        if order.status == "completed":
            from orders.services.audit import log_order_edited_after_completion

            log_order_edited_after_completion(order, actor_user=actor_user, actor_type=actor_type)

        if quantity < 1:
            raise ValueError("quantity must be >= 1")

        # Capacity-delta-check: huidige lines + nieuwe regel.
        # R8.4: backoffice mag overschrijden via force=True (bewuste keuze
        # na confirm-dialog). Default blokkeert capacity-check zoals voorheen.
        if not force:
            new_lines = _capacity_line_tuples(order)
            new_lines.append((product_id, quantity))
            validate_capacity_delta(order, new_lines)

        try:
            tenant = order.tenant
            product = (
                Product.objects.for_tenant(tenant).select_related("vat_category").get(id=product_id)
            )
        except Product.DoesNotExist as err:
            raise ValueError(f"Product {product_id} not found") from err

        # Na de tenant-gescoopte lookup: anders lekt de melding de productnaam
        # van een andere bakkerij.
        from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

        weiger_hoofdproduct_met_varianten(tenant, [product.pk])

        # Determine price category (needed for display_incl_vat)
        category = getattr(order.customer, "price_category", None)
        if category is None:
            category = PriceCategory.objects.for_tenant(tenant).filter(is_default=True).first()

        # Persoonlijke klantkorting via de veilige accessor (customer kan None
        # zijn; account kan ontbreken -> None = vol tarief). Ook nodig voor de
        # optie-resolutie (discount_includes_options).
        account = account_for_customer(order.customer) if order.customer else None

        # Determine price via customer's price category
        if price_override is not None:
            unit_price_excl = Decimal(str(price_override))
        else:
            resolved = resolve_price_for_account(product, category, account) if category else None
            if resolved is None:
                # Zonder prijs zou dit EUR 0 worden: nooit voor het cadeauproduct (spec 27).
                from gifts.services.order_policy import ensure_unpriced_product_is_no_gift

                ensure_unpriced_product_is_no_gift(order, product.pk)
            unit_price_excl = resolved if resolved is not None else Decimal("0.00")

        # Opties: zelfde bron als create_order (snapshot + toeslag per categorie,
        # fail-closed bij optie-uit-voor-categorie). unit_price wordt incl opties;
        # de incl-snapshot blijft de kale productprijs (ADR-0006-conventie).
        from orders.services.order_edit_snapshot import opties_voor_regel

        options_snapshot, options_total = opties_voor_regel(
            product, selected_option_ids, keuzes, category, account
        )
        base_price_excl = unit_price_excl
        unit_price_excl += options_total
        from orders.services.custom_text_pricing import tekst_filter, tekst_voor_regel, zet_tekst

        # CustomTextPricingError is een ValueError: zelfde foutpad als opties.
        tekst, tekst_toeslag = tekst_voor_regel(product, custom_text, account)
        unit_price_excl += tekst_toeslag

        # Calculate VAT
        vat_rate = Decimal("0.00")
        if product.vat_category:
            vat_rate = product.vat_category.rate
        display_incl = category.display_incl_vat if category else True
        from orders.services.order_create import _calculate_line_prices

        _, total_price_excl, total_tax = _calculate_line_prices(
            price=unit_price_excl,
            quantity=quantity,
            vat_rate=vat_rate,
            display_incl_vat=display_incl,
        )

        # Incl-snapshot (ADR-0006 Regel 2): voor B2C vastleggen wat klant zag.
        # De snapshot is de KALE productprijs; opties dragen hun eigen price_incl
        # in de optie-snapshot (zelfde conventie als create_order).
        unit_price_incl_snap: Decimal | None = None
        options_snapshot_with_incl = options_snapshot
        if display_incl:
            from pricing.utils import price_excl_to_incl

            unit_price_incl_snap = price_excl_to_incl(base_price_excl, vat_rate)
            options_snapshot_with_incl = [
                {
                    **opt,
                    "price_incl": str(price_excl_to_incl(Decimal(str(opt["price"])), vat_rate)),
                }
                for opt in options_snapshot
            ]

        # R8.3: dedup-merge - als er al een line is met dezelfde product_id,
        # zelfde unit_price (om price-overrides niet stilletjes te overschrijven)
        # EN dezelfde optie-snapshot ("gesneden" en "ongesneden" nooit mengen),
        # verhoog dan de quantity ipv een tweede regel toe te voegen.
        # De cadeauregel doet nooit mee: een ophoging zou een tweede gratis stuk zijn.
        existing = (
            order.lines.filter(
                product_id=product_id,
                unit_price=unit_price_excl,
                selected_options=options_snapshot_with_incl,
                gift_grant__isnull=True,
                promo_discount=0,  # gekorte regel niet ophogen: zijn korting is bevroren
            )
            .filter(tekst_filter(tekst))
            .first()
        )
        if existing:
            existing.quantity = existing.quantity + quantity
            # Herbereken totalen op de nieuwe quantity
            _, merged_total_excl, merged_total_tax = _calculate_line_prices(
                price=unit_price_excl,
                quantity=existing.quantity,
                vat_rate=vat_rate,
                display_incl_vat=display_incl,
            )
            existing.total_price = merged_total_excl
            existing.total_tax = merged_total_tax
            existing.save(update_fields=["quantity", "total_price", "total_tax"])
            line = existing
        else:
            line = OrderLine(
                order=order,
                product=product,
                quantity=quantity,
                unit_price=unit_price_excl,
                unit_price_incl=unit_price_incl_snap,
                total_price=total_price_excl,
                total_tax=total_tax,
                tax_rate=vat_rate,
                selected_options=options_snapshot_with_incl,
                **snapshot_voor_nieuwe_regel(order, product, options_snapshot_with_incl),
            )
            zet_tekst(line, product, tekst, vat_rate=vat_rate, incl=display_incl, account=account)
            line.save()
            check_new_line(line)  # vangnet cadeaubon

        # Recalculate order totals
        herbereken_regels(order, line)

        log_order_line_added(order, line, actor_user=actor_user, actor_type=actor_type)
        if not product.is_shipping_fee:
            herreken_na_wijziging(order, actor_user=actor_user, actor_type=actor_type)

        return {
            "success": True,
            "line": _serialize_order_line(line),
            "order_total": str(order.total_incl_vat),
            "total_excl_vat": str(order.total_excl_vat),
            "vat_amount": str(order.vat_amount),
        }

    def add_free_order_line(
        self,
        order: Order,
        *,
        free_amount: Decimal,
        preset_id: int | None = None,
        vat_category_id: int | None = None,
        description: str = "",
        quantity: int = 1,
        actor_user: Any = None,
        actor_type: str = ActorType.SYSTEM,
        amount_cap: Decimal | None = None,
    ) -> dict[str, Any]:
        """Voeg een vrije regel (los bedrag, geen product) toe aan een bestaande order.

        Spiegelt ``add_order_line`` voor de editable-guard + de result-dict, maar
        prijs/BTW/tarief lopen via de gedeelde fail-closed ``create_free_line``-service
        (tarief server-side uit preset/VatCategory; ``incl_vat`` volgt de prijscategorie
        van de order; ``amount_cap`` alleen voor de kassa). Geen capaciteits-check - een
        vrije regel verbruikt geen product-capaciteit.
        """
        from orders.services.free_line import create_free_line
        from orders.services.order_create import OrderLineInput

        self._ensure_lines_editable(order, action="add_free_order_line")
        if order.status == "completed":
            from orders.services.audit import log_order_edited_after_completion

            log_order_edited_after_completion(order, actor_user=actor_user, actor_type=actor_type)

        category = getattr(order.customer, "price_category", None)
        if category is None:
            category = (
                PriceCategory.objects.for_tenant(order.tenant).filter(is_default=True).first()
            )
        display_incl = category.display_incl_vat if category else True

        line = create_free_line(
            order,
            OrderLineInput(
                free_amount=free_amount,
                incl_vat=display_incl,
                quantity=quantity,
                preset_id=preset_id,
                vat_category_id=vat_category_id,
                description=description,
                amount_cap=amount_cap,
            ),
            actor=actor_user,
        )
        herbereken_regels(order, line)
        log_order_line_added(order, line, actor_user=actor_user, actor_type=actor_type)

        return {
            "success": True,
            "line": _serialize_order_line(line),
            "order_total": str(order.total_incl_vat),
            "total_excl_vat": str(order.total_excl_vat),
            "vat_amount": str(order.vat_amount),
        }


def _apply_pickup_location(
    order: Order,
    new_location: PickupLocation,
    tenant: Tenant,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
    *,
    target_date: date | None,
    cutoff_exempt: bool = False,
    force_capacity: bool = False,
) -> bool:
    """Wijzig pickup_location. Tenant-isolatie + open-days-check op huidige datum.
    `force_capacity`: zie `_apply_pickup_date` (deze stap toetst al op de nieuwe datum).

    Raises:
        OrderEditNotAllowed: order niet bewerkbaar (status/cutoff/pending) of
            locatie hoort niet bij dezelfde tenant.

    Returns True als de locatie daadwerkelijk is veranderd.
    """
    OrderEditService._ensure_editable(
        order, action="update_pickup_location", cutoff_exempt=cutoff_exempt
    )
    if actor_type == ActorType.CUSTOMER:
        from orders.services.klant_deadline import ensure_klant_deadline

        ensure_klant_deadline(order)

    if new_location.tenant_id != order.tenant_id or not new_location.is_active:
        raise OrderEditNotAllowed(gettext("Locatie hoort niet bij deze bakkerij."))

    old_loc = order.pickup_location
    if old_loc is not None and old_loc.id == new_location.id:
        return False

    # Open-days-check op huidige pickup_date via shared helper.
    # Skip de check bij delivery-orders (pickup_date None).
    if target_date is not None:
        from orders.services.available_dates import is_pickup_date_available

        cutoff = get_effective_cutoff(tenant)
        if cutoff_exempt:
            from announcements.services import blocked_dates_for

            available = new_location.is_open_on(
                target_date
            ) and target_date not in blocked_dates_for(
                tenant, new_location, start=target_date, end=target_date
            )
        else:
            available = is_pickup_date_available(
                target_date, new_location, tenant, cutoff.cutoff_time, cutoff.order_cutoff_days
            )
        if not available:
            raise OrderEditNotAllowed(
                gettext(
                    "Deze locatie is niet open op de gekozen pickup-datum. "
                    "Kies eerst een andere datum, dan kun je de locatie wijzigen."
                )
            )

    # Cap-delta-check: zelfde datum + zelfde producten, dus zou geen issue mogen
    # geven, maar voor de defense-in-depth wel checken.
    if not force_capacity:
        current_lines = _capacity_line_tuples(order)
        validate_capacity_delta(order, current_lines, new_pickup_date=target_date)

    order.pickup_location = new_location
    order.save(update_fields=["pickup_location", "updated_at"])

    from orders.services.audit import log_pickup_location_changed

    log_pickup_location_changed(
        order, old_loc, new_location, actor_user=actor_user, actor_type=actor_type
    )

    return True


def _apply_pickup_date(
    order: Order,
    new_date: date,
    tenant: Tenant,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
    *,
    cutoff_exempt: bool = False,
    force_capacity: bool = False,
) -> bool:
    """
    Wijzig de fulfilment-datum en herbereken production_date.
    `force_capacity=True`: de bakker zette door ondanks de capaciteitsmelding; de
    product- en deegpottoets vervalt, sluiting en dubbele levering blijven hard.

    Voor pickup/counter-orders is dat `pickup_date`, voor bezorg-orders
    `delivery_date` (zelfde formule als het create-pad:
    fulfilment-datum - production_lead_days). De naam blijft
    `update_pickup_date` voor caller-stabiliteit; alle checks (gesloten dag,
    capaciteit, cutoff) draaien op de meegegeven nieuwe datum.
    Reset baking_reminder_sent_at zodat een nieuwe reminder gestuurd wordt.
    Stuurt datum-gewijzigd email naar klant (met atomic guard).

    `cutoff_exempt=True` (balie-pad) laat een datum-wijziging toe ook na de
    bestel-cutoff; de klant-API laat dit op False staan zodat de cutoff-rem voor
    self-service blijft gelden. Status- en pending-modification-blokkades gelden
    in beide gevallen.

    `send_customer_mail=False` slaat de datum-gewijzigd-mail over (de balie koos
    in de bevestig-modal voor 'niet mailen', bv. omdat de klant telefonisch al
    op de hoogte is). De wijziging zelf, de audit-log en production_date-
    herberekening gebeuren altijd. Default True (bestaand gedrag).

    Raises:
        OrderEditNotAllowed: als de order niet bewerkt mag worden (status,
            lopende Mollie-bijbetaling, of - tenzij cutoff_exempt - de cutoff).

    Returns True als de datum daadwerkelijk gewijzigd is.
    """
    OrderEditService._ensure_editable(
        order, action="update_pickup_date", cutoff_exempt=cutoff_exempt
    )
    if actor_type == ActorType.CUSTOMER:
        # Fail-closed vangnet achter de API-deur: zelfde deadline als overal.
        from orders.services.klant_deadline import ensure_klant_deadline

        ensure_klant_deadline(order)

    is_delivery = order.fulfilment_type == "delivery"
    old_date = order.delivery_date if is_delivery else order.pickup_date
    if old_date == new_date:
        return False

    # Fail-closed vangnet (ADR-0002 Regel 2): de nieuwe datum mag geen gesloten
    # dag zijn (feestdag/sluiting via een blokkerende Announcement). Single
    # source of truth is `blocked_dates_for`; de buitendeur (de DRF-serializer
    # voor het klant-pad en `OrderDetailEditForm` voor de balie) controleert dit
    # ook voor een nette UX-fout. Bewust LOS van de cutoff-check: de balie is
    # cutoff-exempt maar een sluiting blijft hard, ook voor de balie. `location`
    # mag None zijn (delivery) - dan matcht `blocked_dates_for` de tenant-brede
    # sluitingen, die de hele bakkerij dichtzetten.
    from announcements.services import blocked_dates_for

    blocked = blocked_dates_for(tenant, order.pickup_location, start=new_date, end=new_date)
    if new_date in blocked:
        raise OrderEditNotAllowed(
            gettext("De bakkerij is gesloten op %(datum)s (%(reden)s). Kies een andere datum.")
            % {"datum": _korte_datum(new_date), "reden": blocked[new_date]}
        )

    # Fail-closed vangnet: een herhaalbestelling mag niet op een dag landen waar
    # al een andere bestelling van dezelfde vaste bestelling ligt. De buitendeur
    # (serializer en `OrderDetailEditForm`) weigert dit ook met dezelfde zin.
    from recurring_orders.services.order_link import (
        andere_levering_op,
        dubbele_levering_melding,
    )

    ander = andere_levering_op(order, new_date)
    if ander is not None:
        raise OrderEditNotAllowed(dubbele_levering_melding(ander, new_date))

    # Capacity-delta-check op nieuwe datum (eigen order zit nog niet daar,
    # dus own_old=0 op de nieuwe datum - logica zit in validate_capacity_delta).
    if not force_capacity:
        current_lines = _capacity_line_tuples(order)
        validate_capacity_delta(order, current_lines, new_pickup_date=new_date)

    # Zelfde production_date-formule als het create-pad
    # (_determine_production_date): fulfilment-datum - lead_days.
    date_field = "delivery_date" if is_delivery else "pickup_date"
    setattr(order, date_field, new_date)
    order.production_date = new_date - timedelta(days=tenant.production_lead_days)

    order.baking_reminder_sent_at = None
    order.pickup_date_changed_sent_at = None
    order.save(
        update_fields=[
            date_field,
            "production_date",
            "baking_reminder_sent_at",
            "pickup_date_changed_sent_at",
        ]
    )

    # Audit-log na succesvolle save
    from orders.services.audit import log_pickup_date_changed

    log_pickup_date_changed(
        order,
        old_date,
        new_date,
        forced=force_capacity,
        actor_user=actor_user,
        actor_type=actor_type,
    )

    return True
