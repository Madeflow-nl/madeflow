"""Tests: de dagomzet volgt de werkelijke betaling, niet het bestellabel.

``order.payment_method`` legt vast wat de klant bij het bestellen koos en wordt
daarna niet meer bijgewerkt. Een "cod"-order (afrekenen bij afhalen) die alsnog
via een betaallink wordt voldaan, blijft dus "cod" heten terwijl het geld bij
Mollie binnenkomt. Omdat de boeking op die sleutel de tegenrekening kiest, landde
zulk Mollie-geld op het kasboek en kwam echt contant geld op de tussenrekening -
twee fouten die tegengesteld wijzen en elkaar deels maskeren.

Aangetroffen bij een bakkerij (7 sep 2026): 43 als "Contant / pin" gemarkeerde
orders bleken alle 43 via Mollie betaald.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.providers.moneybird import _debet_account_for_method
from payments.models import Payment
from payments.services_terminal import POS_METHOD
from products.models import Product

MAPPING = {"kas": "kas-id", "1300": "mollie-id", "bitcoin": "bitcoin-id"}


class DagomzetBetaalmethodeTests(MadeFlowTestCase):
    """De betaalde Payment is leidend voor de split, niet order.payment_method."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Centrum", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", is_active=True, vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _order(self, payment_method: str) -> Order:
        """Order op de dag dat het geld binnenkomt.

        De selectie in generate_daily_revenue loopt nog op ``order.payment_method``:
        die bepaalt de boekdag (mollie/bitcoin = besteldag, cod/contant/pin =
        voltooid-dag). Dat blijft zo - alleen de geldrekening volgt voortaan de
        werkelijke betaling.
        """
        dag = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        op_besteldag = payment_method in ("mollie", "bitcoin")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing" if op_besteldag else "completed",
            order_date=dag,
            completed_at=None if op_besteldag else dag,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method=payment_method,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _split(self) -> dict[str, Decimal]:
        results = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(len(results), 1)
        return {b["method"]: Decimal(b["amount"]) for b in results[0].payment_breakdown}

    def test_cod_order_betaald_via_mollie_telt_als_mollie(self) -> None:
        """De bug uit het kasonderzoek: cod-label, maar het geld kwam via Mollie."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("7.63"), status="paid", method="ideal")

        split = self._split()

        self.assertEqual(split.get("mollie"), Decimal("7.63"))
        self.assertNotIn("cod", split)

    def test_mollie_payment_zonder_method_telt_ook_als_mollie(self) -> None:
        """Mollie vult ``method`` pas bij de webhook; leeg mag niet op de kas landen."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("7.63"), status="paid", method="")

        self.assertEqual(self._split().get("mollie"), Decimal("7.63"))

    def test_contant_aan_de_balie_telt_als_contant(self) -> None:
        """Werkelijk contant geld hoort in de kas-sleutel, niet op de tussenrekening."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("7.63"), status="paid", method="contant")

        split = self._split()

        self.assertEqual(split.get("contant"), Decimal("7.63"))
        self.assertNotIn("mollie", split)

    def test_pinterminal_telt_als_mollie(self) -> None:
        """De pinterminal is Mollie: dat geld komt via de uitbetaling, niet in de la."""
        order = self._order("cod")
        Payment.objects.create(
            order=order, amount=Decimal("7.63"), status="paid", method=POS_METHOD
        )

        split = self._split()

        self.assertEqual(split.get("mollie"), Decimal("7.63"))
        self.assertNotIn("pin", split)

    def test_handmatige_pin_zonder_terminal_blijft_pin(self) -> None:
        """Pin die aan de balie handmatig is vastgelegd (geen terminal) houdt zijn sleutel."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("7.63"), status="paid", method="pin")

        self.assertEqual(self._split().get("pin"), Decimal("7.63"))

    def test_online_plus_pinterminal_blijft_geheel_mollie(self) -> None:
        """Aanbetaling online, rest op de terminal: allebei Mollie, niets op de kas."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("5.00"), status="paid", method="ideal")
        Payment.objects.create(
            order=order, amount=Decimal("2.63"), status="paid", method=POS_METHOD
        )

        split = self._split()

        self.assertEqual(split.get("mollie"), Decimal("7.63"))
        self.assertNotIn("pin", split)

    def test_zonder_betaalde_payment_blijft_het_orderveld_leidend(self) -> None:
        """Geen Payment vastgelegd: dan is het orderveld het enige dat we hebben."""
        self._order("cod")

        self.assertEqual(self._split().get("cod"), Decimal("7.63"))

    def test_openstaande_payment_telt_niet_mee(self) -> None:
        """Een aangemaakte maar onbetaalde Payment mag de sleutel niet omzetten."""
        order = self._order("cod")
        Payment.objects.create(
            order=order, amount=Decimal("7.63"), status="pending", method="ideal"
        )

        self.assertEqual(self._split().get("cod"), Decimal("7.63"))

    def test_online_aanbetaling_en_bijbetaling_aan_de_balie_verdeeld(self) -> None:
        """Sinds COMMIT_22a: elke betaling haar deel; eerder ging alles op de balie-sleutel."""
        order = self._order("cod")
        Payment.objects.create(order=order, amount=Decimal("3.00"), status="paid", method="ideal")
        Payment.objects.create(order=order, amount=Decimal("4.63"), status="paid", method="contant")

        self.assertEqual(self._split(), {"mollie": Decimal("3.00"), "contant": Decimal("4.63")})

    def test_split_blijft_sluiten_op_het_totaal(self) -> None:
        """Balansregel: de som van de split is exact total_incl_vat."""
        cod = self._order("cod")
        Payment.objects.create(order=cod, amount=Decimal("7.63"), status="paid", method="ideal")
        contant = self._order("cod")
        Payment.objects.create(
            order=contant, amount=Decimal("7.63"), status="paid", method="contant"
        )
        self._order("cod")  # zonder Payment: blijft op de cod-sleutel staan

        results = generate_daily_revenue(self.tenant, self.target_date)
        dr = results[0]
        som = sum(Decimal(b["amount"]) for b in dr.payment_breakdown)

        self.assertEqual(som, dr.total_incl_vat)


class DebetRekeningTests(MadeFlowTestCase):
    """De tegenrekening per split-sleutel (Moneybird)."""

    def test_balie_methoden_naar_de_kas(self) -> None:
        self.assertEqual(_debet_account_for_method("contant", MAPPING), "kas-id")
        self.assertEqual(_debet_account_for_method("pin", MAPPING), "kas-id")

    def test_bitcoin_naar_de_eigen_wallet(self) -> None:
        self.assertEqual(_debet_account_for_method("bitcoin", MAPPING), "bitcoin-id")

    def test_cod_gaat_niet_langer_naar_de_kas(self) -> None:
        """Blijft er toch 'cod' staan, dan is er geen balie-betaling vastgelegd."""
        self.assertEqual(_debet_account_for_method("cod", MAPPING), "mollie-id")

    def test_mollie_naar_de_tussenrekening(self) -> None:
        self.assertEqual(_debet_account_for_method("mollie", MAPPING), "mollie-id")

    def test_niet_gemapt_geeft_lege_string(self) -> None:
        """Caller faalt fail-closed op een lege tegenrekening."""
        self.assertEqual(_debet_account_for_method("contant", {}), "")
