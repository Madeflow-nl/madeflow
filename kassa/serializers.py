"""Serializers voor de kassa-POS endpoints (ADR-0002: input via serializer).

De buitendeur-validatie voor het vastleggen van een contant/pin-betaling. De
business-rule (bedrag == ordertotaal, geldige methode) staat hier EN als
fail-closed vangnet in ``payments.counter_payment_service`` (ADR-0002 regel 2).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext
from rest_framework import serializers

from core.constants import COUNTER_PAYMENT_METHODS, ORDER_STATUS_COMPLETED
from core.email_fields import StrictEmailSerializerField
from customers.services import customer_with_email_exists
from kassa.models import (
    FLOOR_COLOR_VALUES,
    FLOOR_HEIGHT,
    FLOOR_MAX,
    FLOOR_MIN,
    FLOOR_SHAPE_VALUES,
    FLOOR_WIDTH,
    TABLE_SIZE_DEFAULT,
    TABLE_SIZE_MAX,
    TABLE_SIZE_MIN,
    FloorElement,
)
from kassa.serializers_korting import KassaKortingSerializer
from kassa.services.offline_kassa import OfflineVerkoopGeweigerd, controleer_offline_tijdstip
from kassa.services.pickup import ACTION_SETTLE_AND_PICKUP, PICKUP_ACTIONS
from orders.models import Order
from payments.models import MollieTerminal, Payment
from products.models import Product

if TYPE_CHECKING:
    from orders.models import Order as OrderType


class CounterPaymentSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor het vastleggen van een contant/pin-betaling aan de toonbank.

    ``order`` wordt tenant-scoped geresolved (single-field, ``validate_order``);
    de cross-field check ``amount == order.total`` staat in ``validate``.
    """

    order = serializers.IntegerField(min_value=1)
    method = serializers.ChoiceField(choices=list(COUNTER_PAYMENT_METHODS))
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))

    def validate_order(self, value: int) -> OrderType:
        """Resolve de order tenant-scoped; vervangt de pk door de instance."""
        request = self.context["request"]
        tenant = request.tenant
        try:
            order: OrderType = Order.objects.for_tenant(tenant).get(pk=value)
        except Order.DoesNotExist:
            raise serializers.ValidationError(gettext("Onbekende order.")) from None
        return order

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order = attrs["order"]  # Order-instance uit validate_order
        if attrs["amount"] != order.total:
            raise serializers.ValidationError(
                {"amount": gettext("Bedrag moet gelijk zijn aan het ordertotaal.")}
            )
        return attrs


class _KeuzeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén gekozen keuze met aantal (ADR-0025); de regels toetst de service."""

    keuze_id = serializers.IntegerField(min_value=1)
    aantal = serializers.IntegerField(min_value=1, max_value=99, default=1)


class _CheckoutLineSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén mandje-regel: OF een productregel (`product_id`) OF een vrije regel
    (`free_amount` + een tarief-bron). `product_id` mag een product- of variant-id
    zijn (de frontend stuurt de variant-id als product_id, net als order-create)."""

    product_id = serializers.IntegerField(min_value=1, required=False)
    quantity = serializers.IntegerField(min_value=1, required=False, default=1)
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, default=list
    )
    # Keuzes met aantal (ADR-0025); ontbreekt de sleutel, dan geldt `selected_option_ids`.
    keuzes = _KeuzeSerializer(many=True, required=False, max_length=50)
    # Vrije regel (los bedrag): bedrag is INCL (B2C-toonbank).
    free_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    preset_id = serializers.IntegerField(min_value=1, required=False)
    vat_category_id = serializers.IntegerField(min_value=1, required=False)
    description = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )
    # Persoonlijke tekst (tekst-op-product): spiegelt de webshop-velddefinitie
    # exact, zodat backoffice/kassa/webshop één gedrag delen.
    custom_text = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=None, max_length=500
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """XOR: productregel OF vrije regel; een vrije regel heeft een tarief-bron."""
        is_product = attrs.get("product_id") is not None
        is_free = attrs.get("free_amount") is not None
        if is_product == is_free:
            raise serializers.ValidationError(
                gettext("Een regel is OF een product OF een vrij bedrag, niet beide.")
            )
        if is_free and attrs.get("keuzes"):
            raise serializers.ValidationError(gettext("Een vrij bedrag heeft geen keuzes."))
        if is_free and attrs.get("preset_id") is None and attrs.get("vat_category_id") is None:
            raise serializers.ValidationError(
                gettext("Een vrije regel vereist een preset of een BTW-categorie.")
            )
        self._validate_custom_text(attrs)
        return attrs

    def _validate_custom_text(self, attrs: dict[str, Any]) -> None:
        """Normaliseer + valideer `custom_text` (alleen op productregels relevant).

        Lege/whitespace-tekst → None. Niet-lege tekst toetst tegen het
        tenant-scoped product: `allows_custom_text` en de effectieve cap (nette
        400). Bestaat het product niet binnen de tenant, dan laten we het lopen:
        de product-resolutie + het service-vangnet (`apply_custom_text`) zijn de
        fail-closed laag eronder.
        """
        text = (attrs.get("custom_text") or "").strip()
        if not text:
            attrs["custom_text"] = None
            return
        request = self.context.get("request")
        product_id = attrs.get("product_id")
        if request is not None and product_id is not None:
            product = Product.objects.for_tenant(request.tenant).filter(pk=product_id).first()
            if product is not None:
                if not product.allows_custom_text:
                    raise serializers.ValidationError(
                        {"custom_text": gettext("Dit product staat geen persoonlijke tekst toe.")}
                    )
                max_chars = product.effective_custom_text_max_chars()
                if len(text) > max_chars:
                    raise serializers.ValidationError(
                        {
                            "custom_text": gettext("Tekst is te lang. Maximum is %(max)s tekens.")
                            % {"max": max_chars}
                        }
                    )
        attrs["custom_text"] = text


class _ExtraBijOrderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Optioneel ``extra_bij_order_id``: de toonbankverkoop is een losse bon bij die
    afhaalorder (op naam van diens klant, tegen diens prijs).

    Buitendeur (ADR-0002): dezelfde selectie als de service
    (``orders.services.losse_bon.losse_bon_orders``); die herhaalt de check
    fail-closed en bepaalt klant en prijs. De payload levert nooit klant of prijs."""

    extra_bij_order_id = serializers.IntegerField(
        min_value=1, required=False, allow_null=True, default=None
    )
    # Eén korting per verkoop: handmatig (euro/procent) of een actiecode (PLAN_KASSA_ACTIECODES).
    korting = KassaKortingSerializer(required=False, allow_null=True, default=None)

    def validate_extra_bij_order_id(self, value: int | None) -> int | None:
        from orders.services.losse_bon import losse_bon_orders

        if value is None:
            return None
        tenant = self.context["request"].tenant
        if not losse_bon_orders(tenant).filter(pk=value).exists():
            raise serializers.ValidationError(gettext("Onbekende afhaal-order."))
        return value


class CheckoutSerializer(_ExtraBijOrderSerializer):
    """Validatie voor het afrekenen van een toonbankverkoop (COMMIT_4).

    Shape-validatie van de regels; de tenant-scoped product-resolutie gebeurt
    in `create_order` (raised ValueError -> 400 in de view), conform het
    picker_api-patroon. `idempotency_key` maakt dubbel-submit veilig.
    """

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    method = serializers.ChoiceField(choices=list(COUNTER_PAYMENT_METHODS))
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField()
    # Alleen bij een offline verkoop uit de wachtrij: wanneer er afgerekend is.
    offline_afgerekend_op = serializers.DateTimeField(required=False, default=None)

    def validate_offline_afgerekend_op(self, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        try:
            return controleer_offline_tijdstip(self.context["request"].tenant, value)
        except OfflineVerkoopGeweigerd as exc:
            raise serializers.ValidationError(str(exc)) from exc


class SaveHeldCartSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het opslaan van een mandje als kladje ("tafel opslaan").

    De held-cart bewaart de RIJKE mandje-snapshot (de frontend `orderLines`:
    naam, prijs, opties, plaatje), zodat terugladen het mandje direct weer toont
    zonder de catalogus te bevragen. De snapshot is display-only en niet de
    prijs-autoriteit: afrekenen converteert via `cartLinesPayload()` en herprijst
    server-side (`checkout_counter_sale`/`create_order`). Daarom valideren we hier
    alleen structureel: een niet-leeg label + minstens één regel die OF een
    productregel (`productId`) OF een vrije regel (`isFree`) is (XOR). De service
    (`kassa.services.held_cart.save_held_cart`) is de fail-closed tweede laag.
    """

    label = serializers.CharField(max_length=120, allow_blank=False, trim_whitespace=True)
    lines = serializers.ListField(child=serializers.DictField(), allow_empty=False)

    def validate_lines(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Elke regel is OF een productregel (`productId`) OF een vrije regel (`isFree`)."""
        for line in value:
            is_product = line.get("productId") is not None
            is_free = bool(line.get("isFree"))
            if is_product == is_free:  # beide of geen van beide
                raise serializers.ValidationError(
                    gettext("Elke regel moet OF een productregel OF een vrije regel zijn.")
                )
        return value


class HeldCartIdSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor acties op één kladje (weggooien/terugladen): alleen het id.

    De tenant-scope + bestaan-check zit in de service (fail-closed, ValueError ->
    404 in de view), conform het picker_api/order-ref-patroon.
    """

    held_cart_id = serializers.IntegerField(min_value=1)


class QrStartSerializer(_ExtraBijOrderSerializer):
    """Validatie voor het starten van een Online (QR) betaling (COMMIT_4b).

    Geen ``method``-veld: QR betekent impliciet een Mollie-betaling. De order
    wordt NIET hier op betaald gezet (dat doet de webhook, fail-closed)."""

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField()


class BitcoinStartSerializer(_ExtraBijOrderSerializer):
    """Validatie voor het starten van een bitcoin-toonbankbetaling (Lightning).

    Zelfde vorm als ``QrStartSerializer`` en net zo goed zonder ``method``-veld:
    de knop betekent impliciet bitcoin. De order wordt NIET hier op betaald gezet
    (dat doet de BTCPay-webhook, fail-closed)."""

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField()


class QrOrderRefSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie van een order-verwijzing (QR-status-poll GET en annuleren POST)."""

    order_id = serializers.IntegerField(min_value=1)


class PinReceiptSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het opvragen of herdrukken van de laatste pinbon (CCV_9a)."""

    kind = serializers.ChoiceField(
        choices=("customer", "merchant", "journal"), required=False, default="customer"
    )


class PinTerminalStartSerializer(_ExtraBijOrderSerializer):
    """Buitendeur voor het starten van een pinterminal-betaling (mollie-pinterminal COMMIT_7).

    Eigen pad naast de QR-flow (ADR-0002: niet mixen). Geen ``terminal``-veld: de
    terminal hangt aan het toestel (``KassaTrustedDevice.selected_terminal``,
    COMMIT_6) en wordt server-side geresolved, niet uit de payload vertrouwd. De
    order wordt NIET hier op betaald gezet (dat doet de webhook, fail-closed)."""

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField()


def _validate_pickup_order_id(serializer: serializers.Serializer, value: int) -> int:
    """Gedeelde buitendeur-check: bestaat de afhaal-order tenant-scoped?

    Resolvet niet naar een instance (de service herleest 'm onder lock); valideert
    alleen bestaan + tenant + fulfilment=pickup, zodat een ongeldig id een nette
    400 geeft i.p.v. een 409 uit de service-laag."""
    request = serializer.context["request"]
    tenant = request.tenant
    if not Order.objects.for_tenant(tenant).filter(pk=value, fulfilment_type="pickup").exists():
        raise serializers.ValidationError(gettext("Onbekende afhaal-order."))
    return value


class _DeelbedragSerializer(serializers.Serializer):  # type: ignore[misc]
    """Optioneel deelbedrag; weggelaten betekent alles wat openstaat."""

    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False
    )


class PickupSettleSerializer(_DeelbedragSerializer):
    """Validatie voor het afrekenen/afhalen van een bestaande afhaal-order (COMMIT_6).

    ``action`` bepaalt de flow; ``method`` is alleen verplicht bij
    ``settle_and_pickup`` (cross-field in ``validate``). De business-rule staat
    ook fail-closed in ``kassa.services.pickup`` (ADR-0002 regel 2)."""

    order_id = serializers.IntegerField(min_value=1)
    action = serializers.ChoiceField(choices=list(PICKUP_ACTIONS))
    method = serializers.ChoiceField(
        choices=list(COUNTER_PAYMENT_METHODS), required=False, allow_blank=True, default=""
    )
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    # Het op het scherm getoonde totaal; de service controleert dit ONDER lock
    # tegen het actuele ordertotaal, zodat de kassa nooit stil een ander bedrag
    # afrekent dan de medewerker zag (bv. backoffice wijzigt de order intussen).
    expected_total = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True, default=None
    )

    def validate_order_id(self, value: int) -> int:
        """Buitendeur-laag (ADR-0002): order tenant-scoped + afhaal -> 400 i.p.v. 409.

        De service (`settle_pickup`) blijft fail-closed als vangnet."""
        return _validate_pickup_order_id(self, value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["action"] != ACTION_SETTLE_AND_PICKUP:
            return attrs
        if not attrs.get("method"):
            raise serializers.ValidationError(
                {"method": gettext("Kies een betaalmethode (contant of pin).")}
            )
        # Buitendeur-grendel (COMMIT_7b, ADR-0002 regel 2): een al-betaald split-kind
        # zonder restbedrag mag niet afgerekend worden (alleen afgeven). Nette 400;
        # `settle_pickup` blijft fail-closed als vangnet.
        tenant = self.context["request"].tenant
        order = (
            Order.objects.for_tenant(tenant)
            .filter(pk=attrs["order_id"], fulfilment_type="pickup")
            .first()
        )
        if order is not None and order.paid_via_split_parent and order.outstanding_balance <= 0:
            raise serializers.ValidationError(
                gettext("Al betaald via de samengestelde bestelling; alleen afgeven.")
            )
        return attrs


class PickupBitcoinStartSerializer(_DeelbedragSerializer):
    """Validatie voor het starten van een afhaal-betaling met bitcoin (Lightning).

    Zelfde vorm als ``PickupQrStartSerializer``, inclusief de
    display-vs-charged-controle: het bedrag op het scherm moet nog kloppen met de
    order. De order wordt NIET hier op betaald/afgehaald gezet (dat doet de
    BTCPay-webhook via de marker, fail-closed)."""

    order_id = serializers.IntegerField(min_value=1)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    expected_total = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True, default=None
    )

    def validate_order_id(self, value: int) -> int:
        """Buitendeur-laag (ADR-0002): order tenant-scoped + afhaal -> 400 i.p.v. 409."""
        return _validate_pickup_order_id(self, value)


class PickupQrStartSerializer(_DeelbedragSerializer):
    """Validatie voor het starten van een afhaal-QR-betaling (COMMIT_6).

    Geen ``method``: QR betekent impliciet Mollie. De order wordt NIET hier op
    betaald/afgehaald gezet (dat doet de webhook, fail-closed)."""

    order_id = serializers.IntegerField(min_value=1)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    # Zie PickupSettleSerializer.expected_total - de QR rekent het ordertotaal af,
    # dus dezelfde display-vs-charged-controle.
    expected_total = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True, default=None
    )

    def validate_order_id(self, value: int) -> int:
        """Buitendeur-laag (ADR-0002): order tenant-scoped + afhaal -> 400 i.p.v. 409."""
        return _validate_pickup_order_id(self, value)


class PickupPinStartSerializer(_DeelbedragSerializer):
    """Validatie voor het starten van een afhaal-pinbetaling op de terminal.

    Het pin-zusje van :class:`PickupQrStartSerializer`: zelfde velden, plus een
    ``idempotency_key`` zodat een dubbelklik dezelfde POS-betaling hergebruikt
    i.p.v. een tweede terminal-transactie te starten. De order wordt NIET hier
    betaald gezet (dat doet de webhook, fail-closed)."""

    order_id = serializers.IntegerField(min_value=1)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    expected_total = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True, default=None
    )
    idempotency_key = serializers.UUIDField()

    def validate_order_id(self, value: int) -> int:
        """Buitendeur-laag (ADR-0002): order tenant-scoped + afhaal -> 400 i.p.v. 409."""
        return _validate_pickup_order_id(self, value)


class PlaceOrderSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor modus "Nieuwe bestelling" (order voor later, COMMIT_4c).

    Cross-field (buitendeur): datum verplicht bij pickup, datum+adres bij
    delivery, klantvelden bij een nieuwe klant. De tenant-scoped resolutie van
    klant/locatie/producten gebeurt in de service / `create_order`.
    """

    customer_type = serializers.ChoiceField(choices=["existing", "new", "anonymous"])
    existing_customer = serializers.IntegerField(
        min_value=1, required=False, allow_null=True, default=None
    )
    new_customer_name = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=255
    )
    new_customer_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    new_customer_phone = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=50
    )

    fulfilment_type = serializers.ChoiceField(choices=["pickup", "delivery"])
    pickup_date = serializers.DateField(required=False, allow_null=True, default=None)
    pickup_location = serializers.IntegerField(
        min_value=1, required=False, allow_null=True, default=None
    )
    pickup_time_start = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=5
    )
    delivery_date = serializers.DateField(required=False, allow_null=True, default=None)
    address_1 = serializers.CharField(required=False, allow_blank=True, default="", max_length=255)
    postcode = serializers.CharField(required=False, allow_blank=True, default="", max_length=20)
    city = serializers.CharField(required=False, allow_blank=True, default="", max_length=100)
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=1000)

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    # "later" = betaalt bij afhalen (order.payment_method "cod").
    payment = serializers.ChoiceField(choices=["contant", "pin", "later"])
    idempotency_key = serializers.UUIDField()
    korting = KassaKortingSerializer(required=False, allow_null=True, default=None)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        ctype = attrs["customer_type"]
        if ctype == "existing" and not attrs.get("existing_customer"):
            raise serializers.ValidationError(
                {"existing_customer": gettext("Selecteer een klant.")}
            )
        if ctype == "new" and not (
            attrs.get("new_customer_name") and attrs.get("new_customer_email")
        ):
            raise serializers.ValidationError(
                {
                    "new_customer_name": gettext(
                        "Naam en e-mail zijn verplicht voor een nieuwe klant."
                    )
                }
            )
        if ctype == "new":
            email = (attrs.get("new_customer_email") or "").strip()
            tenant = self.context["request"].tenant
            if email and customer_with_email_exists(tenant, email):
                msg = gettext("Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant.")
                raise serializers.ValidationError({"new_customer_email": msg})

        ftype = attrs["fulfilment_type"]
        if ftype == "pickup":
            if not attrs.get("pickup_date"):
                raise serializers.ValidationError({"pickup_date": gettext("Kies een afhaaldatum.")})
            if not attrs.get("pickup_location"):
                raise serializers.ValidationError(
                    {"pickup_location": gettext("Kies een afhaallocatie.")}
                )
            self._validate_pickup_slot(attrs)
        elif ftype == "delivery":
            if not attrs.get("delivery_date"):
                raise serializers.ValidationError(
                    {"delivery_date": gettext("Kies een bezorgdatum.")}
                )
            if not (attrs.get("address_1") and attrs.get("postcode") and attrs.get("city")):
                raise serializers.ValidationError(
                    {"address_1": gettext("Vul straat, postcode en plaats in voor bezorgen.")}
                )
        return attrs

    def _validate_pickup_slot(self, attrs: dict[str, Any]) -> None:
        """Bij tijdsblokken-aan moet ``pickup_time_start`` een beschikbaar slot zijn.

        Buitendeur-laag (ADR-0002); dezelfde check staat fail-closed in
        ``place_order_for_later``. ``list_slots_for`` geeft ``[]`` als de feature
        op tenant- of locatie-niveau uitstaat -> dan geen slot-eis (vrij veld weg).
        """
        from orders.models import PickupLocation
        from orders.services.slot_availability import list_slots_for

        tenant = self.context["request"].tenant
        location = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=attrs["pickup_location"]).first()
        )
        if location is None:
            return  # locatie-resolutie + foutmelding gebeurt in de service
        slots = list_slots_for(tenant, location, attrs["pickup_date"])
        if not slots:
            return  # tijdsblokken uit -> geen tijdslot vereist
        chosen = (attrs.get("pickup_time_start") or "").strip()
        available = {s["start"].strftime("%H:%M") for s in slots if not s["is_full"]}
        if chosen not in available:
            raise serializers.ValidationError(
                {"pickup_time_start": gettext("Kies een beschikbaar tijdslot.")}
            )


class UpsellLinesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor kassa-upsell: extra artikelen op een bestaande afhaal-order.

    Buitendeur (ADR-0002): de order moet een tenant-scoped afhaal-order zijn
    die nog extra artikelen kan ontvangen (status/factuur/split). Dezelfde
    regels staan fail-closed in ``kassa.services.upsell`` (regel 2)."""

    order_id = serializers.IntegerField(min_value=1)
    idempotency_key = serializers.UUIDField()
    lines = _CheckoutLineSerializer(many=True, allow_empty=False)

    def validate_order_id(self, value: int) -> int:
        """Twee-staps melding: onbekend (tenant/pickup) vs niet meer upsellbaar."""
        from kassa.services.upsell import UPSELL_BLOCKED_STATUSES

        tenant = self.context["request"].tenant
        scoped = Order.objects.for_tenant(tenant).filter(pk=value, fulfilment_type="pickup")
        if not scoped.exists():
            raise serializers.ValidationError(gettext("Onbekende afhaal-order."))
        upsellable = (
            scoped.exclude(status__in=UPSELL_BLOCKED_STATUSES)
            .filter(invoice__isnull=True, is_split_parent=False)
            .exists()
        )
        if not upsellable:
            raise serializers.ValidationError(
                gettext("Deze order kan geen extra artikelen meer ontvangen.")
            )
        return value

    def validate_lines(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from kassa.services.upsell import MAX_UPSELL_LINES

        if len(value) > MAX_UPSELL_LINES:
            raise serializers.ValidationError(
                gettext("Maximaal %(max)s regels per keer.") % {"max": MAX_UPSELL_LINES}
            )
        return value


class _PickupLineEditSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén te BEHOUDEN regel: een bestaande order-regel (`line_id`) met het
    nieuwe aantal. GEEN price-veld (de balie wijzigt aantallen/verwijdert, niet
    de prijs; de stored regelprijs blijft leidend - fail-closed)."""

    line_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)


class PickupEditLinesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur (ADR-0002) voor de cashier-regel-wijziging op een afhaal-order.

    `lines` = de te BEHOUDEN regels (`{line_id, quantity}`); regels die NIET in
    de lijst staan worden verwijderd (de mandje-replace-semantiek van
    ``OrderEditService.update_order_lines``). `allow_empty=False` borgt het
    lege-order-blok aan de buitendeur (minstens 1 regel; annuleren is een aparte
    actie). Dezelfde regels staan fail-closed in ``kassa.services.afhaal_edit``.

    Cutoff-vrij: dit is het balie-pad (``can_edit_lines``), niet de
    klant-cutoff - een vandaag-afhalen-order is hier dus bewerkbaar.
    """

    order_id = serializers.IntegerField(min_value=1)
    lines = _PickupLineEditSerializer(many=True, allow_empty=False)

    def validate_order_id(self, value: int) -> int:
        """Twee-staps melding: onbekend (tenant/pickup) vs niet (meer) bewerkbaar."""
        from orders.services.order_edit import OrderEditService

        tenant = self.context["request"].tenant
        order = Order.objects.for_tenant(tenant).filter(pk=value, fulfilment_type="pickup").first()
        if order is None:
            raise serializers.ValidationError(gettext("Onbekende afhaal-order."))
        if order.invoice_id is not None:
            from orders.services.order_edit import INVOICED_LINES_LOCKED

            raise serializers.ValidationError(gettext(INVOICED_LINES_LOCKED))
        if not OrderEditService.can_edit_lines(order):
            raise serializers.ValidationError(gettext("Deze order kan niet meer gewijzigd worden."))
        return value


class PickupRefundSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de contant-terug aan de balie (COMMIT_4).

    Bevestigt het terug te geven bedrag bij een verlaagde, vooruitbetaalde order.
    Cross-field (fail-closed): het client-bedrag MOET gelijk zijn aan het
    server-berekende ``Order.refund_due`` - we vertrouwen nooit een client-bedrag.
    Dezelfde regels staan fail-closed in
    ``kassa.services.afhaal_edit.record_pickup_cash_refund``.
    """

    order_id = serializers.IntegerField(min_value=1)
    expected_refund = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01")
    )
    idempotency_key = serializers.UUIDField()

    def validate_order_id(self, value: int) -> int:
        """Buitendeur (ADR-0002): order tenant-scoped + afhaal -> 400 i.p.v. 409."""
        return _validate_pickup_order_id(self, value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        tenant = self.context["request"].tenant
        order = (
            Order.objects.for_tenant(tenant)
            .filter(pk=attrs["order_id"], fulfilment_type="pickup")
            .first()
        )
        if order is None:
            raise serializers.ValidationError(gettext("Onbekende afhaal-order."))
        if attrs["expected_refund"] != order.refund_due:
            raise serializers.ValidationError(
                {
                    "expected_refund": gettext(
                        "Bedrag wijkt af van het server-saldo; herlaad de order."
                    )
                }
            )
        return attrs


class RetourSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor een kassa-retour (COMMIT_4): alleen directe kassa-verkopen
    (counter + completed). Reden verplicht; Mollie-terugstort alleen bij een paid
    Mollie-payment. Dezelfde regels staan fail-closed in ``kassa.services.retour``."""

    order_id = serializers.IntegerField(min_value=1)
    reden = serializers.CharField(max_length=500)
    refund_methode = serializers.ChoiceField(choices=["contant", "mollie"])

    def validate_order_id(self, value: int) -> int:
        """Buitendeur (ADR-0002): order tenant-scoped + counter + completed."""
        tenant = self.context["request"].tenant
        if not (
            Order.objects.for_tenant(tenant)
            .filter(pk=value, fulfilment_type="counter", status=ORDER_STATUS_COMPLETED)
            .exists()
        ):
            raise serializers.ValidationError(gettext("Geen terugdraaibare kassa-verkoop."))
        if (
            Order.objects.for_tenant(tenant)
            .filter(pk=value, invoice__isnull=False, invoice__via_dagomzet=False)
            .exists()
        ):
            from kassa.services.retour import GEFACTUREERD_GEEN_RETOUR

            raise serializers.ValidationError(gettext(GEFACTUREERD_GEEN_RETOUR))
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["refund_methode"] == "mollie":
            tenant = self.context["request"].tenant
            has_mollie = (
                Payment.objects.filter(
                    order__tenant=tenant,
                    order_id=attrs["order_id"],
                    status="paid",
                    method="mollie",
                )
                .exclude(mollie_payment_id="")
                .exists()
            )
            if not has_mollie:
                raise serializers.ValidationError(
                    {"refund_methode": gettext("Geen Mollie-betaling om terug te storten.")}
                )
        return attrs


class DeviceTerminalSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het kiezen van de pinterminal die dít iPad aanstuurt (COMMIT_6).

    ``terminal`` is de pk van een al gekoppelde ``MollieTerminal``; tenant-scoped
    geresolved (``validate_terminal``), zodat een terminal van een andere tenant
    een nette 400 geeft i.p.v. cross-tenant-lek. ``terminal: null`` wist de keuze.
    """

    terminal = serializers.IntegerField(min_value=1, allow_null=True)

    def validate_terminal(self, value: int | None) -> MollieTerminal | None:
        """Resolve de terminal tenant-scoped; ``None`` = keuze wissen."""
        if value is None:
            return None
        tenant = self.context["request"].tenant
        try:
            terminal: MollieTerminal = MollieTerminal.objects.for_tenant(tenant).get(pk=value)
        except MollieTerminal.DoesNotExist:
            raise serializers.ValidationError(gettext("Onbekende terminal.")) from None
        return terminal


class _FloorPlanTableSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén tafel op de getekende plattegrond.

    `id` ontbreekt bij een nieuwe tafel. De positie is het middelpunt in
    vloer-eenheden, hetzelfde meetlint als de muren, zodat tafels en bouwlaag op
    elkaar passen op elk scherm.
    """

    id = serializers.IntegerField(min_value=1, required=False)
    naam = serializers.CharField(max_length=40)
    pos_x = serializers.IntegerField(min_value=0, max_value=FLOOR_WIDTH)
    pos_y = serializers.IntegerField(min_value=0, max_value=FLOOR_HEIGHT)
    shape = serializers.ChoiceField(choices=["rond", "vierkant"], default="rond")
    seats = serializers.IntegerField(min_value=1, max_value=20, default=2)
    size_x = serializers.IntegerField(
        min_value=TABLE_SIZE_MIN, max_value=TABLE_SIZE_MAX, default=TABLE_SIZE_DEFAULT
    )
    size_y = serializers.IntegerField(
        min_value=TABLE_SIZE_MIN, max_value=TABLE_SIZE_MAX, default=TABLE_SIZE_DEFAULT
    )
    color = serializers.ChoiceField(
        choices=list(FLOOR_COLOR_VALUES), required=False, allow_blank=True, default=""
    )
    # Ruimte (PLAN_KASSA_ZOALS_DE_DEMO, besloten 4): vrije tekst, leeg is geen ruimte.
    ruimte = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")

    def validate_naam(self, value: str) -> str:
        """Een tafel zonder naam is onbruikbaar voor de bediening."""
        naam = value.strip()
        if not naam:
            raise serializers.ValidationError(gettext("Geef de tafel een naam."))
        return naam


class FloorPlanSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het opslaan van de hele zaal (tafelplan-prototype).

    De lijst is het VOLLEDIGE plan: wat er niet in staat, wordt verwijderd. Een
    lege lijst is toegestaan (alle tafels weg), maar de service weigert het
    verwijderen van een bezette tafel.
    """

    tafels = _FloorPlanTableSerializer(many=True, allow_empty=True)

    def validate_tafels(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Twee tafels met dezelfde naam maken het plan onleesbaar."""
        namen = [rij["naam"].lower() for rij in value]
        if len(namen) != len(set(namen)):
            raise serializers.ValidationError(gettext("Twee tafels met dezelfde naam."))
        return value


class TableOpenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het openen van een tafel met de eerste regels."""

    table_id = serializers.IntegerField(min_value=1)
    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    idempotency_key = serializers.UUIDField()


class TableLinesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor bijbestellen op een lopende tafel."""

    table_id = serializers.IntegerField(min_value=1)
    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    idempotency_key = serializers.UUIDField()


class TableReleaseSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het vrijgeven van een vastgelopen tafel."""

    table_id = serializers.IntegerField(min_value=1)


class TableCancelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het annuleren van een open tafel: een reden is verplicht."""

    table_id = serializers.IntegerField(min_value=1)
    # De bestelling die de eigenaar in het venster zag: is de tafel intussen
    # afgerekend en opnieuw geopend, dan weigert de service in plaats van de
    # bestelling van de nieuwe gasten te annuleren.
    order_id = serializers.IntegerField(min_value=1)
    # Het bedrag dat in het venster stond: is er intussen bijbesteld (zelfde
    # order_id, ander bedrag), dan weigert de service ook.
    bedrag = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    reden = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_reden(self, value: str) -> str:
        """Alleen spaties telt niet als reden."""
        if not value.strip():
            raise serializers.ValidationError(gettext("Vul een reden in."))
        return value.strip()


class TablePinStartSerializer(_DeelbedragSerializer):
    """Buitendeur voor het starten van een pinterminal-betaling op een tafel."""

    table_id = serializers.IntegerField(min_value=1)
    idempotency_key = serializers.UUIDField()


class _TableLineEditSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een regel die op de tafel blijft, met het nieuwe aantal."""

    line_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)


class TableEditLinesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het corrigeren van de regels van een lopende tafel.

    De lijst bevat de regels die BLIJVEN; wat er niet in staat gaat eraf. Leeg is
    niet toegestaan: een tafel zonder regels reken je af of geef je vrij.
    """

    table_id = serializers.IntegerField(min_value=1)
    lines = _TableLineEditSerializer(many=True, allow_empty=False)


class TableLineKeuzesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor andere keuzes op een tafelregel (ADR-0025); de regels toetst de service."""

    table_id = serializers.IntegerField(min_value=1)
    line_id = serializers.IntegerField(min_value=1)
    keuzes = _KeuzeSerializer(many=True, max_length=50)
    idempotency_key = serializers.UUIDField()


class TableMoveSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het verhuizen van een gezelschap naar een andere tafel."""

    van_id = serializers.IntegerField(min_value=1)
    naar_id = serializers.IntegerField(min_value=1)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Naar dezelfde tafel verhuizen is geen verhuizing."""
        if attrs["van_id"] == attrs["naar_id"]:
            raise serializers.ValidationError(gettext("Dat is dezelfde tafel."))
        return attrs


class TableMergeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het samenvoegen van twee rekeningen tot een.

    Zelfde vorm als verhuizen: ``van_id`` schuift bij ``naar_id`` aan. De echte
    grenzen (vrije tafel, deelbetaling, bestelling die niet meer open staat)
    liggen in de service, want die heeft de tafels onder een lock; hier alleen
    wat aan de vorm van het verzoek te zien is.
    """

    van_id = serializers.IntegerField(min_value=1)
    naar_id = serializers.IntegerField(min_value=1)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Een tafel met zichzelf samenvoegen is geen samenvoeging."""
        if attrs["van_id"] == attrs["naar_id"]:
            raise serializers.ValidationError(gettext("Dat is dezelfde tafel."))
        return attrs


class TableQrStartSerializer(_DeelbedragSerializer):
    """Buitendeur voor een QR-betaling aan tafel."""

    table_id = serializers.IntegerField(min_value=1)


class TableBitcoinStartSerializer(_DeelbedragSerializer):
    """Buitendeur voor een Lightning-betaling aan tafel."""

    table_id = serializers.IntegerField(min_value=1)


class TablePaymentCancelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het afbreken van een QR- of Bitcoin-betaling aan tafel."""

    table_id = serializers.IntegerField(min_value=1)


class TableSplitPaySerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor een deelbetaling: een gast betaalt zijn stuk."""

    table_id = serializers.IntegerField(min_value=1)
    method = serializers.ChoiceField(choices=list(COUNTER_PAYMENT_METHODS))
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))


class TableTipSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor een fooi op de rekening van een tafel."""

    table_id = serializers.IntegerField(min_value=1)
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
    idempotency_key = serializers.UUIDField()


class TableReceiptSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de bon van een tafel: tonen of mailen."""

    table_id = serializers.IntegerField(min_value=1)
    email = StrictEmailSerializerField(required=False, allow_blank=True, default="")


class TableSettleSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het afrekenen van een tafel (hele bedrag, geen splitsen)."""

    table_id = serializers.IntegerField(min_value=1)
    method = serializers.ChoiceField(choices=list(COUNTER_PAYMENT_METHODS))


class _FloorElementSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén bouwelement: een muur, deur, raam of stuk inrichting.

    Twee punten beschrijven alles: bij een lijn het begin en het eind, bij een
    blok de linkerbovenhoek en de rechteronderhoek. De grenzen van de vloer
    komen uit het model, zodat de buitendeur en de tekenlaag hetzelfde meetlint
    gebruiken.
    """

    id = serializers.IntegerField(min_value=1, required=False)
    kind = serializers.ChoiceField(choices=[k for k, _ in FloorElement.KIND_CHOICES])
    x1 = serializers.IntegerField(min_value=0, max_value=FLOOR_WIDTH)
    y1 = serializers.IntegerField(min_value=0, max_value=FLOOR_HEIGHT)
    x2 = serializers.IntegerField(min_value=0, max_value=FLOOR_WIDTH)
    y2 = serializers.IntegerField(min_value=0, max_value=FLOOR_HEIGHT)
    label = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    color = serializers.ChoiceField(
        choices=list(FLOOR_COLOR_VALUES), required=False, allow_blank=True, default=""
    )
    flip = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Een muur, deur of raam zonder lengte is een vergissing, geen element."""
        if attrs["kind"] in FloorElement.KIND_LIJN:
            if (attrs["x1"], attrs["y1"]) == (attrs["x2"], attrs["y2"]):
                raise serializers.ValidationError(gettext("Een muur zonder lengte kan niet."))
        return attrs


class FloorSizeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de afmeting van de zaal, in vloer-eenheden.

    De grenzen komen uit het model, zodat de buitendeur en het fail-closed
    vangnet in de service dezelfde maten hanteren.
    """

    breedte = serializers.IntegerField(min_value=FLOOR_MIN, max_value=FLOOR_MAX)
    diepte = serializers.IntegerField(min_value=FLOOR_MIN, max_value=FLOOR_MAX)
    vorm = serializers.ChoiceField(
        choices=list(FLOOR_SHAPE_VALUES), required=False, default="rechthoek"
    )


class FloorElementsSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het opslaan van de hele bouwlaag.

    De lijst is de VOLLEDIGE zaal: wat er niet in staat wordt verwijderd. Een
    lege lijst is toegestaan (kale vloer); tafels blijven altijd ongemoeid.
    """

    elementen = _FloorElementSerializer(many=True, allow_empty=True)
