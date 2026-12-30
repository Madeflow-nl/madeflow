"""
Service for splitting orders into multiple child orders.
"""

from __future__ import annotations

import datetime as _dt
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext as _

from core.logging import get_logger
from orders.models import Order, OrderCreatedVia, OrderLine, SplitOperationLog
from orders.services.order_creation_flow import finalize_split_child_status
from orders.services.order_status import log_order_split

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = get_logger(__name__)

TWO_PLACES = Decimal("0.01")


def _json_safe(value: Any) -> Any:
    """Make values safe for JSONField logging (date/datetime -> ISO strings)."""
    if isinstance(value, _dt.datetime | _dt.date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_json_safe(v) for v in value]
    return value


def _coerce_pickup_date(value: str | _dt.date | _dt.datetime | None) -> _dt.date:
    """Coerce pickup date inputs (str/date/datetime) to a date."""
    if value is None or value == "":
        raise ValueError("pickup_date ontbreekt")
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    return _dt.datetime.strptime(str(value), "%Y-%m-%d").date()


def _inherited_child_payment(parent: Order) -> tuple[str, bool]:
    """Bepaal ``(payment_method, paid_via_split_parent)`` voor een split-kind.

    Het kind erft de betaalwerkelijkheid van de moeder (COMMIT_5). Een
    NIET-betaalde Mollie-moeder valt terug op ``not_paid``: een kind zonder
    eigen Payment zou met ``mollie`` de ``pending -> processing``-grendel
    (``order_status`` guard) blokkeren. Betaalde methodes passeren de grendel via
    de vlag; cod/on_account/not_paid via de bestaande witte lijst.

    ``parent.is_paid`` wordt hier één keer bepaald (geen N+1 over de kinderen).
    """
    is_paid = parent.is_paid
    if is_paid or parent.payment_method in ("cod", "on_account", "not_paid"):
        return parent.payment_method, is_paid
    return "not_paid", is_paid


def _distribute_parent_total(
    order: Order,
    child_orders: list[Order],
    child_grondslag: list[Decimal],
    parent_is_paid: bool,
) -> None:
    """Verdeel het parent-totaal exact over de children (partitie, rest op de laatste).

    De children zijn een PARTITIE van de parent: het (al per-tarief-correcte)
    parent-totaal wordt naar rato van de grondslag verdeeld, met rest-correctie op
    de laatste child, zodat ``sum(children) == parent`` EXACT geldt (geen verloren
    of dubbele cent; geen verse per-tarief-recalc per child).

    Bij een BETAALDE split legt elk kind tevens zijn gedekte bedrag vast
    (``split_covered_amount`` = dit kind-totaal); een latere ophoging daarboven is
    een balie-restbedrag (zie ``Order.outstanding_balance``).
    """
    parent_excl = sum(child_grondslag, Decimal("0.00"))
    assigned_total = Decimal("0.00")
    assigned_tax = Decimal("0.00")
    for idx, child in enumerate(child_orders):
        if idx == len(child_orders) - 1:
            child.total = order.total - assigned_total
            child.total_tax = (order.total_tax or Decimal("0.00")) - assigned_tax
        else:
            share = (child_grondslag[idx] / parent_excl) if parent_excl else Decimal("0")
            child.total = (order.total * share).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            child.total_tax = ((order.total_tax or Decimal("0.00")) * share).quantize(
                TWO_PLACES, rounding=ROUND_HALF_UP
            )
            assigned_total += child.total
            assigned_tax += child.total_tax
        update_fields = ["total", "total_tax", "updated_at"]
        if parent_is_paid:
            child.split_covered_amount = child.total
            update_fields.append("split_covered_amount")
        child.save(update_fields=update_fields)


def _split_refusal(order: Order) -> str | None:
    """Status- en cadeauvangnet vóór iedere split-validatie."""
    if order.is_intern:
        # Fail-closed: deelbestellingen van een interne bestelling zouden klantgedrag
        # krijgen (mail, prijs, omzet). De knop is al weg; dit dekt de API en elke aanroeper.
        return _(
            "Een interne bestelling voor een eigen verkooppunt kan niet worden gesplitst. "
            "Pas de aantallen aan in de bestelling zelf."
        )
    # Alleen orders in bewerkbare status mogen gesplitst worden.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    if order.status not in {"pending", "processing"}:
        return _(
            "Kan alleen orders met status 'pending' of 'processing' splitsen (huidig: %(status)s)."
        ) % {"status": order.status}
    # Een cadeau- of actiecode-order splitsen zou de gratis eenheid kunnen dupliceren (vangnet).
    from gifts.services.order_policy import order_has_gift
    from promotions.services.policy import order_has_promo_discount

    if order_has_gift(order) or order_has_promo_discount(order):
        return _("Een bestelling met een cadeau kan (nog) niet worden gesplitst.")
    if (order.payment_method or "") in ("not_paid", "") and (
        order.betaald_via_betaalverzoek or order.payment_link_url
    ):
        # Betaald (of te betalen) via een betaallink op een not_paid-order: de omzet hoort
        # bij de afronddag van déze order. Een splitmoeder wordt nooit afgerond en de
        # kinderen erven de betaling, dus de omzet zou nergens landen (koude blik H2).
        return _(
            "Deze bestelling heeft een betaalverzoek en kan niet worden gesplitst. "
            "Pas de bestelling aan in plaats van te splitsen."
        )
    return None


class OrderSplitService:
    """Service for splitting orders into multiple child orders."""

    def validate_split_allocation(
        self,
        order: Order,
        child_count: int,
        allocations: dict[int, dict[str, int]],
        child_pickup_dates: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Validate split allocation. Returns ``{valid, errors, line_errors}``."""
        errors = []

        refusal = _split_refusal(order)
        if refusal is not None:
            return {"valid": False, "errors": [refusal], "line_errors": {}}

        # Validate child_count
        if child_count < 2 or child_count > 4:
            errors.append(_("Aantal nieuwe bestellingen moet tussen 2 en 4 zijn"))

        # Get all order lines
        order_lines = list(order.lines.all())
        if not order_lines:
            errors.append(_("Order heeft geen orderregels om te splitsen"))
            return {"valid": False, "errors": errors, "line_errors": {}}

        # Validate pickup dates format + niet-in-verleden (fail-closed vangnet
        # naast de SplitPreview/ExecuteSerializer-check, ADR-0002 regel 2).
        today = _dt.date.today()
        if child_pickup_dates:
            for child_idx_str, date_str in child_pickup_dates.items():
                if date_str:
                    try:
                        if not isinstance(date_str, str):
                            date_str = date_str.isoformat()
                            date_str = date_str.split("T")[0]
                        parsed = _coerce_pickup_date(date_str)
                    except ValueError:
                        errors.append(
                            _("Ongeldige datum voor child %(nr)s: %(datum)s")
                            % {"nr": child_idx_str, "datum": date_str}
                        )
                        continue
                    if parsed < today:
                        errors.append(
                            _("Pickup-datum voor child %(nr)s ligt in het verleden (%(datum)s).")
                            % {"nr": child_idx_str, "datum": parsed.isoformat()}
                        )

        # Validate each line - return structured errors
        line_errors = {}
        for line in order_lines:
            line_id = line.id
            line_allocations = allocations.get(line_id, {})

            line_specific_errors = []

            # Check that all child indices are valid (1-based from frontend)
            for child_idx_str, qty in line_allocations.items():
                try:
                    child_idx = int(child_idx_str) - 1  # Convert to 0-based
                    if child_idx < 0 or child_idx >= child_count:
                        line_specific_errors.append(
                            _("Ongeldige child index %(nr)s (moet tussen 1 en %(max)s zijn)")
                            % {"nr": child_idx_str, "max": child_count}
                        )
                except (ValueError, TypeError):
                    line_specific_errors.append(
                        _("Ongeldige child index: %(nr)s") % {"nr": child_idx_str}
                    )

                try:
                    qty_int = int(qty)
                    if qty_int < 0:
                        line_specific_errors.append(_("Hoeveelheid kan niet negatief zijn"))
                except (ValueError, TypeError):
                    line_specific_errors.append(_("Hoeveelheid moet een geheel getal zijn"))

            # Check that total allocated doesn't exceed available quantity
            total_allocated = sum(line_allocations.values())
            if total_allocated > line.quantity:
                line_specific_errors.append(
                    _(
                        "Totaal toegewezen (%(totaal)s) overschrijdt beschikbare hoeveelheid (%(max)s)"
                    )
                    % {"totaal": total_allocated, "max": line.quantity}
                )

            if line_specific_errors:
                line_errors[str(line_id)] = "; ".join(line_specific_errors)

        # Check that at least one line has allocation
        has_any_allocation = any(allocations.get(line.id, {}) for line in order_lines)
        if not has_any_allocation:
            errors.append(
                _("Minstens één orderregel moet worden toegewezen aan een nieuwe bestelling")
            )

        return {
            "valid": len(errors) == 0 and len(line_errors) == 0,
            "errors": errors,
            "line_errors": line_errors,
        }

    def execute_split(
        self,
        order: Order,
        child_count: int,
        allocations: dict[int, dict[str, int]],
        child_pickup_dates: dict[str, str | None] | None = None,
        actor: User | None = None,
    ) -> dict[str, Any]:
        """Execute the order split. Returns ``{split_ok, children, operation_id}``."""
        # Validate first
        validation = self.validate_split_allocation(
            order, child_count, allocations, child_pickup_dates
        )
        if not validation["valid"]:
            all_errors = validation.get("errors", [])
            line_errors = validation.get("line_errors", {})

            if line_errors:
                return {
                    "split_ok": False,
                    "errors": all_errors,
                    "line_errors": line_errors,
                }
            else:
                return {"split_ok": False, "errors": all_errors}

        # Check if order already has a split_parent (can't split a child)
        if order.split_parent:
            return {
                "split_ok": False,
                "errors": [_("Kan geen child order splitsen")],
            }

        # Check if order is already split_parent
        if order.is_split_parent:
            return {"split_ok": False, "errors": [_("Order is al gesplitst")]}

        # Create log record at start
        log_entry = SplitOperationLog.objects.create(
            parent_order=order,
            actor=actor,
            status="STARTED",
            request_payload_json=_json_safe(
                {
                    "child_count": child_count,
                    "allocations": allocations,
                    "child_pickup_dates": child_pickup_dates,
                }
            ),
        )
        operation_id = str(log_entry.operation_id)

        try:
            # Get order lines
            order_lines = list(order.lines.all())

            # Validate and parse pickup dates (REQUIRED for all children)
            pickup_dates_by_index = {}
            if not child_pickup_dates:
                return {
                    "split_ok": False,
                    "errors": ["child_pickup_dates is verplicht voor alle nieuwe bestellingen"],
                    "operation_id": operation_id,
                }

            # Validate that all children have pickup dates
            for child_idx in range(child_count):
                child_key = str(child_idx + 1)  # 1-based key from frontend
                if child_key not in child_pickup_dates:
                    return {
                        "split_ok": False,
                        "errors": [
                            f"Pickup date voor nieuwe bestelling #{child_idx + 1} ontbreekt"
                        ],
                        "operation_id": operation_id,
                    }

                date_str = child_pickup_dates[child_key]
                if not date_str:
                    return {
                        "split_ok": False,
                        "errors": [
                            f"Pickup date voor nieuwe bestelling #{child_idx + 1} is verplicht"
                        ],
                        "operation_id": operation_id,
                    }

                try:
                    pickup_dates_by_index[child_idx] = _coerce_pickup_date(date_str)
                except ValueError:
                    return {
                        "split_ok": False,
                        "errors": [
                            f"Ongeldige datum voor nieuwe bestelling #{child_idx + 1}: {date_str} (verwacht YYYY-MM-DD)"
                        ],
                        "operation_id": operation_id,
                    }

            # Create child orders in database
            try:
                child_orders = self._create_child_orders_in_db(
                    order, child_count, order_lines, allocations, pickup_dates_by_index
                )
                log_entry.status = "COMPLETED"
                log_entry.save(update_fields=["status"])

                # Audit-marker in de order-statushistorie (eigen try/except:
                # een gefaalde audit-regel mag de geslaagde split niet terugdraaien).
                try:
                    log_order_split(order, child_orders, actor)
                except Exception:
                    logger.exception("split_status_log_failed", order_id=order.id)
            except Exception as e:
                logger.error(
                    f"Error creating child orders for order {order.id}: {str(e)}", exc_info=True
                )
                log_entry.set_error(e)
                log_entry.save()
                return {
                    "split_ok": False,
                    "errors": [_("Fout bij splitsen: %(fout)s") % {"fout": str(e)}],
                    "operation_id": operation_id,
                }

            # Mail-side-effects buiten de _create_child_orders_in_db atomic-tx:
            # SMTP-failure mag de aanmaak niet rollbacken; per-child status in
            # mail_status (key = order_number, gevuld door Order.save()).
            mail_status: dict[str, str] = {}
            for child in child_orders:
                assert child.order_number, "split-child mist order_number na create"
                result = finalize_split_child_status(child)
                mail_status[child.order_number] = result["status"]

            response_child_pickup_dates = {}
            for child_idx in range(child_count):
                child_key = str(child_idx + 1)
                if child_key in child_pickup_dates:
                    response_child_pickup_dates[child_key] = child_pickup_dates[child_key]

            response_summary = {
                "child_count": len(child_orders),
                "children": [{"id": child.id} for child in child_orders],
                "mail_status": mail_status,
            }
            log_entry.response_summary_json = response_summary
            log_entry.save(update_fields=["response_summary_json"])

            return {
                "split_ok": True,
                "children": [
                    {
                        "id": child.id,
                        "url": f"/orders/{child.id}/",
                        "display_number": f"#{child.order_number}",
                    }
                    for child in child_orders
                ],
                "operation_id": operation_id,
                "child_pickup_dates": response_child_pickup_dates,
                "mail_status": mail_status,
            }
        except Exception as e:
            logger.error(
                f"Unexpected error in execute_split for order {order.id}: {str(e)}", exc_info=True
            )
            log_entry.set_error(e)
            log_entry.save()
            return {
                "split_ok": False,
                "errors": [_("Onverwachte fout: %(fout)s") % {"fout": str(e)}],
                "operation_id": operation_id,
            }

    @transaction.atomic
    def _create_child_orders_in_db(
        self,
        order: Order,
        child_count: int,
        order_lines: list[OrderLine],
        allocations: dict[int, dict[str, int]],
        pickup_dates_by_index: dict[int, Any],
    ) -> list[Order]:
        """Create child orders in DB (within transaction). Returns child list.

        Children worden aangemaakt met ``status='pending'`` en erven de
        betaalwerkelijkheid van de moeder (COMMIT_5): ``payment_method`` = die
        van de parent en ``paid_via_split_parent`` = ``parent.is_paid``.
        Uitzondering: een NIET-betaalde Mollie-moeder valt terug op ``not_paid``
        - een kind zonder eigen Payment zou met ``mollie`` de
        ``pending -> processing``-grendel (order_status guard) blokkeren.
        Betaalde methodes passeren de grendel via de vlag; cod/on_account/
        not_paid via de bestaande witte lijst. Een aparte
        ``finalize_split_child_status``-loop in :pymeth:`execute_split` zet de
        transitie ``pending -> processing`` zodat het bestaande side-effect-pad
        de bevestigingsmail per child verstuurt zonder een factuur per child aan
        te maken (zie ADR-0002).
        """
        child_orders: list[Order] = []
        child_grondslag: list[Decimal] = []  # Σ excl per child, voor de totaal-verdeling
        # Al aan eerdere kinderen toegewezen bedrag en btw per OUDERREGEL (niet per product:
        # twee regels van hetzelfde product, bv. gesneden en ongesneden, blijven gescheiden).
        toegewezen: dict[int, tuple[Decimal, Decimal]] = {}

        # Kinderen erven de betaalwerkelijkheid van de moeder (zie helper).
        inherited_payment_method, parent_is_paid = _inherited_child_payment(order)

        for child_idx in range(child_count):
            # Alle indices zijn gevalideerd in execute_split, dus directe access is veilig.
            child_pickup_date = pickup_dates_by_index[child_idx]
            # Zonder production_date verdwijnen children uit productie-overzichten.
            lead_days = order.tenant.production_lead_days
            child_production_date = child_pickup_date - _dt.timedelta(days=lead_days)

            child_order = Order.objects.create(
                tenant=order.tenant,
                customer=order.customer,
                pickup_date=child_pickup_date,
                production_date=child_production_date,
                pickup_location=order.pickup_location,
                # Tijdsblokken (PLAN_TIJDSLOTS_AFHAAL, Stappen J / COMMIT_10): een
                # child erft NIET de afhaaltijd van de parent. Zo telt de groep maar
                # één keer mee in de capaciteit (parent houdt de tijd; children staan
                # op None en vallen buiten count_slot_usage). De bakker kan een child
                # later alsnog een eigen blok geven via de edit-flow (COMMIT_8); dan
                # telt dat child bewust wel mee.
                pickup_time_start=None,
                # Historische kopie (COMMIT_52): het kind houdt de taal van de oorspronkelijke order.
                language=order.language,
                status="pending",
                payment_method=inherited_payment_method,
                paid_via_split_parent=parent_is_paid,
                created_via=OrderCreatedVia.STAFF_BACKOFFICE,
                order_date=order.order_date,
                total=Decimal("0.00"),
                total_tax=Decimal("0.00"),
                notes="",
                split_parent=order,
                billing_company=order.billing_company,
                billing_name=order.billing_name,
                billing_email=order.billing_email,
                billing_phone=order.billing_phone,
                billing_address_1=order.billing_address_1,
                billing_address_2=order.billing_address_2,
                billing_postcode=order.billing_postcode,
                billing_city=order.billing_city,
                billing_country=order.billing_country,
                shipping_company=order.shipping_company,
                shipping_name=order.shipping_name,
                shipping_address_1=order.shipping_address_1,
                shipping_address_2=order.shipping_address_2,
                shipping_postcode=order.shipping_postcode,
                shipping_city=order.shipping_city,
                shipping_country=order.shipping_country,
            )

            # Create order lines for this child.
            # Bedragen worden afgerond naar 2 decimalen. De laatste child
            # krijgt een rounding correction zodat sum(children) == parent.
            is_last_child = child_idx == child_count - 1
            child_excl = Decimal("0.00")

            for line in order_lines:
                line_allocations = allocations.get(line.id, {})
                qty = line_allocations.get(str(child_idx + 1), 0)

                if qty > 0:
                    if line.quantity > 0 and not is_last_child:
                        ratio = Decimal(str(qty)) / Decimal(str(line.quantity))
                        line_total = (line.total_price * ratio).quantize(
                            TWO_PLACES, rounding=ROUND_HALF_UP
                        )
                        line_tax = ((line.total_tax or Decimal("0.00")) * ratio).quantize(
                            TWO_PLACES, rounding=ROUND_HALF_UP
                        )
                    elif line.quantity > 0 and is_last_child:
                        # Rounding correction: laatste child = parent - sum(eerder toegewezen)
                        already_total, already_tax = toegewezen.get(
                            line.id, (Decimal("0.00"), Decimal("0.00"))
                        )
                        line_total = line.total_price - already_total
                        line_tax = (line.total_tax or Decimal("0.00")) - already_tax
                    else:
                        line_total = Decimal("0.00")
                        line_tax = Decimal("0.00")

                    unit_price = (
                        (line_total / qty).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
                        if qty > 0
                        else Decimal("0.00")
                    )

                    OrderLine.objects.create(
                        order=child_order,
                        product=line.product,
                        quantity=qty,
                        unit_price=unit_price,
                        # Incl-snapshot meenemen zodat de child dezelfde btw-stand
                        # (B2C/B2B) detecteert als de parent (pricing.vat).
                        unit_price_incl=line.unit_price_incl,
                        total_price=line_total,
                        total_tax=line_tax,
                        tax_rate=line.tax_rate,
                        # Getoonde namen exact overnemen, nooit hervertalen; legacy blijft legacy.
                        text_snapshot=line.text_snapshot,
                        text_snapshot_status=line.text_snapshot_status,
                    )
                    child_excl += line_total
                    eerder_total, eerder_tax = toegewezen.get(
                        line.id, (Decimal("0.00"), Decimal("0.00"))
                    )
                    toegewezen[line.id] = (eerder_total + line_total, eerder_tax + line_tax)

            child_grondslag.append(child_excl)
            child_orders.append(child_order)

        _distribute_parent_total(order, child_orders, child_grondslag, parent_is_paid)

        order.is_split_parent = True
        order.save(update_fields=["is_split_parent", "updated_at"])

        return child_orders
