"""OrderLine: regel-item van een Order met BTW-snapshots."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.validators import MinValueValidator
from django.db import models

from orders.models.language_snapshot import (
    SNAPSHOT_LEGACY_NL,
    SNAPSHOT_LITERAL,
    SNAPSHOT_RECORDED,
    SNAPSHOT_STATUS_CHOICES,
    validate_literal_snapshot,
    validate_text_snapshot,
)


class OrderLine(models.Model):
    """Represents a line item in an order."""

    order = models.ForeignKey("orders.Order", on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="order_lines",
        null=True,
        blank=True,
        help_text=(
            "NULL voor een vrije regel (los bedrag zonder catalogusproduct); "
            "dan dragen line_description + ledger_category het label en de grootboek. "
            "FK blijft PROTECT: een product met regels blijft beschermd."
        ),
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], help_text="Quantity ordered"
    )
    # Prices stored here are exclusive of tax; VAT is stored separately in total_tax.
    unit_price = models.DecimalField(
        max_digits=14,
        decimal_places=6,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Price per unit for this line item (excl. tax). 6 decimalen voor "
            "BTW round-trip precisie, zie ADR-0006."
        ),
    )
    unit_price_incl = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Snapshot van incl-stukprijs van het product op moment van bestellen "
            "(2 decimalen, display). NULL voor historische regels en voor B2B "
            "(display_incl_vat=False); property valt dan terug op berekening. "
            "Zie ADR-0006 Regel 2."
        ),
    )
    total_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Total for this line (quantity × unit_price, excl. tax)",
    )
    total_tax = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        null=True,
        blank=True,
        help_text="Totaal BTW-bedrag voor deze orderregel",
    )
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="BTW-tarief als decimaal op moment van bestellen (bijv. 0.2100 voor 21%). Snapshot.",
    )
    selected_options = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            'Snapshot: [{"name": "Gesneden", "price": "0.50", "price_incl": "0.55"}]. '
            "price = excl, price_incl = incl voor de display_incl_vat=True context "
            "op moment van bestellen. price_incl ontbreekt voor pre-COMMIT_6 regels; "
            "lezers gebruiken get_option_price_incl-helper met fallback. Zie ADR-0006."
        ),
    )

    # --- Actiekorting (docs/features/actiecodes.md, Korting) ---
    promo_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Bevroren kortingsdeel (incl. btw) van een actiecode in deze regel. Zit al in "
            "total_price/total_tax; unit_price blijft de catalogusprijs. Alleen voor weergave."
        ),
    )

    # --- Custom text snapshot (tekst-op-product) ---
    custom_text = models.CharField(
        max_length=500,
        null=True,
        blank=True,
        help_text=(
            "Persoonlijke tekst van de klant (bijv. 'Gefeliciteerd Sarah'). "
            "Geldt voor alle stuks in deze regel. Leeg = geen tekst, geen fee."
        ),
    )
    custom_text_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Snapshot van Product.custom_text_fee (excl) op creatie-moment. "
            "Per stuk. 0 als custom_text leeg is."
        ),
    )
    custom_text_fee_incl = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=(
            "Snapshot van incl-tekst-fee per stuk (display, 2 decimalen). "
            "NULL voor historische regels en B2B. Zie ADR-0006 Regel 2."
        ),
    )

    # --- Productiebon (ADR-0024, bonprinters) ---
    productie_verstuurd_aantal = models.PositiveIntegerField(
        default=0,
        help_text=(
            "Hoeveel stuks van deze regel al op de bar- of keukenbon stonden. Bijbestellen van "
            "hetzelfde product verhoogt de regel; alleen het verschil gaat naar de printer."
        ),
    )

    # --- Vrije regel (los bedrag zonder catalogusproduct) ---
    line_description = models.CharField(
        max_length=200,
        null=True,
        blank=True,
        help_text=(
            "Vrij label voor een product-loze regel (bv. 'Statiegeld', 'Diversen 9%'). "
            "Apart van custom_text (= tekst-op-product). NULL voor een gewone productregel."
        ),
    )
    ledger_category = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text=(
            "Grootboek-code als snapshot voor een vrije regel, zodat de omzet op de "
            "juiste grootboekrekening boekt en de snapshot het wijzigen/verwijderen van "
            "de bronpreset overleeft (cf. tax_rate). NULL = default-fallback ('0000'). "
            "max_length matcht de bron Category.ledger_category (verliesvrije snapshot)."
        ),
    )

    # --- Getoonde tekst als historisch bewijs (COMMIT_47, orders/models/language_snapshot.py) ---
    text_snapshot = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Snapshot van de getoonde product-, variant- en optietekst met taal, bronhash en "
            "vertaalversie. Leeg bij legacy_nl; nooit achteraf uit actuele content gevuld."
        ),
    )
    text_snapshot_status = models.CharField(
        max_length=12,
        choices=SNAPSHOT_STATUS_CHOICES,
        default=SNAPSHOT_LEGACY_NL,
        help_text=(
            "legacy_nl = geen bewijs (oude regel, Nederlands); recorded = vastgelegd; "
            "literal = vrije regel, letterlijk ingevoerd."
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "orders"
        ordering = ["order", "id"]
        indexes = [
            models.Index(fields=["order"]),
            models.Index(fields=["product"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    text_snapshot_status__in=[
                        SNAPSHOT_LEGACY_NL,
                        SNAPSHOT_RECORDED,
                        SNAPSHOT_LITERAL,
                    ]
                ),
                name="orderline_text_snapshot_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(promo_discount__gte=0), name="orderline_promo_discount_gte_0"
            ),
        ]

    def __str__(self) -> str:
        label = self.product.name if self.product else (self.line_description or "vrij bedrag")
        return f"{self.order} - {label} x{self.quantity}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """
        Ensure total_price is populated before saving.

        IMPORTANT:
        - If total_price is already set, we **do not**
          recalculate it from unit_price × quantity, to avoid rounding
          differences and data corruption.
        - We only derive total_price when it is missing.
        """
        if self.total_price is None and self.unit_price and self.quantity:
            self.total_price = self.unit_price * self.quantity
        if self.text_snapshot_status == SNAPSHOT_RECORDED:
            # Vastgelegd bewijs moet in het contract passen; anders liever geen regel.
            validate_text_snapshot(self.text_snapshot)
        elif self.text_snapshot_status == SNAPSHOT_LITERAL:
            validate_literal_snapshot(self.text_snapshot, self.product_id is not None)
        super().save(*args, **kwargs)

    # --- Convenience properties for VAT-inclusive display ---

    @property
    def line_total_excl_vat(self) -> Decimal:
        """Line total excluding VAT."""
        return self.total_price or Decimal("0.00")

    @property
    def line_total_incl_vat(self) -> Decimal:
        """Line total including VAT (fallbacks safely if tax is missing)."""
        tax = self.total_tax or Decimal("0.00")
        return (self.total_price or Decimal("0.00")) + tax

    @property
    def unit_price_incl_vat(self) -> Decimal:
        """Unit price including VAT.

        Bij voorkeur snapshot uit `unit_price_incl` kolom (ADR-0006 Regel 2:
        keihard wat klant zag op bestelmoment). Fallback: forward-calculated
        uit `unit_price * (1 + tax_rate)` voor historische regels zonder
        snapshot (pre-COMMIT_6 orders).
        """
        if self.unit_price_incl is not None:
            return self.unit_price_incl
        if not self.unit_price:
            return Decimal("0.00")
        rate = self.tax_rate or Decimal("0.00")
        return (self.unit_price * (1 + rate)).quantize(Decimal("0.01"))

    @property
    def custom_text_fee_incl_vat(self) -> Decimal:
        """Custom-text-fee per stuk incl BTW.

        Bij voorkeur snapshot uit `custom_text_fee_incl` kolom. Fallback:
        forward-calculated uit `custom_text_fee * (1 + tax_rate)` met
        ROUND_HALF_UP (ADR-0006 canon) voor historische regels.
        """
        from pricing.utils import quantize_for_display

        if self.custom_text_fee_incl is not None:
            return self.custom_text_fee_incl
        if not self.custom_text_fee:
            return Decimal("0.00")
        rate = self.tax_rate or Decimal("0.00")
        return quantize_for_display(self.custom_text_fee * (1 + rate))

    @property
    def display_total_incl_vat(self) -> Decimal:
        """Line total for display: unit_price_incl × qty min de bevroren actiekorting.

        Consistent met de getoonde stukprijs; de actiekorting zit in het regeltotaal, niet in
        de stukprijs (docs/features/actiecodes.md, Korting).
        """
        return self.unit_price_incl_vat * self.quantity - (self.promo_discount or Decimal("0"))

    # Convenience properties for order-level VAT (defined on Order via reverse relation)
