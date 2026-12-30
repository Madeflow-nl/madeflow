"""Een regel die niet groeit, geeft nooit een capaciteitsfout (fix 19 dec 2026).

Aanleiding: de kerstkrans had een daglimiet van 0 voor de feestdagen (bewust, om
nieuwe bestellingen te stoppen). Elke klant die er al een had, kon daarna zijn
bestelling niet meer wijzigen, ook niet als hij alleen zijn brood ophoogde: de
delta-check eiste ``gevraagd <= beschikbaar`` ook voor de krans die gelijk bleef
(POST /api/orders/edit/<id>/lines -> 400). De regel nu: ``gevraagd <= eigen_oud``
op dezelfde dag claimt niets nieuws. Ophogen of een nieuwe regel blijft begrensd.

Per ingang een test: de delta-check zelf, backoffice (en wholesale, zelfde
service), webshop (serializer en klant-service), agent-voorstel en kassa
(afhaal-wijziging en upsell).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

from api.models import AgentScope
from api.services.agent_token import geef_uit
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.agent_wijziging import maak_voorstel
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from orders.services.order_edit import OrderEditService
from products.models import DailyCapacityOverride, Product, ProductPrice

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin
DAG = VANDAAG + timedelta(days=2)  # vrijdag: krans op 0 gezet
ANDERE_DAG = VANDAAG + timedelta(days=3)


class _KransBase(FrozenTimeMixin, MadeFlowTestCase):
    """Eigen order: 1 krans + 2 brood op DAG. Een andere klant heeft 2 kransen. Krans daglimiet 0."""

    status = "processing"

    def setUp(self) -> None:
        super().setUp()
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.krans = self._product("Kerstkrans", "KR1", daily_capacity=10)
        self.brood = self._product("Brood", "BR1", daily_capacity=20)
        self.zak = self._product("Broodzak", "BZ1")
        for dag in (DAG, ANDERE_DAG):
            DailyCapacityOverride.objects.create(
                product=self.krans, date=dag, capacity=0, tenant=self.tenant
            )
        self.order = self._order(self.customer, self.status)
        self.r_krans = self._regel(self.order, self.krans, 1)
        self.r_brood = self._regel(self.order, self.brood, 2)
        ander = Customer.objects.create(
            tenant=self.tenant,
            name="Ander",
            email="ander@example.com",
            price_category=self.price_category,
        )
        self._regel(self._order(ander, "processing"), self.krans, 2)

    def _product(self, naam: str, sku: str, **velden: object) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=sku,
            is_active=True,
            vat_category=self.vat_laag,
            **velden,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        return product

    def _order(self, klant: Customer, status: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status=status,
            order_date=timezone.now(),
            total=Decimal("15.00"),
            total_tax=Decimal("1.24"),
            production_date=DAG,
            fulfilment_type="pickup",
            pickup_date=DAG,
            pickup_location=self.locatie,
            payment_method="cod",
        )

    def _regel(self, order: Order, product: Product, aantal: int) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("4.59"),
            unit_price_incl=Decimal("5.00"),
            total_price=Decimal("4.59") * aantal,
            total_tax=Decimal("0.41") * aantal,
            tax_rate=Decimal("0.0900"),
        )


class DeltaCheckTests(_KransBase):
    """``validate_capacity_delta`` zelf."""

    def test_ander_product_ophogen_mag(self) -> None:
        validate_capacity_delta(self.order, [(self.krans.pk, 1), (self.brood.pk, 3)])

    def test_krans_gelijk_laten_mag(self) -> None:
        validate_capacity_delta(self.order, [(self.krans.pk, 1), (self.brood.pk, 2)])

    def test_krans_weghalen_mag(self) -> None:
        validate_capacity_delta(self.order, [(self.brood.pk, 2)])

    def test_krans_ophogen_faalt(self) -> None:
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(self.order, [(self.krans.pk, 2), (self.brood.pk, 2)])
        [probleem] = ctx.exception.problems
        self.assertEqual(probleem.product_id, self.krans.pk)
        self.assertEqual((probleem.requested, probleem.available), (2, 0))

    def test_ander_product_boven_zijn_limiet_faalt_nog_steeds(self) -> None:
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(self.order, [(self.krans.pk, 1), (self.brood.pk, 21)])
        self.assertEqual([p.product_id for p in ctx.exception.problems], [self.brood.pk])

    def test_naar_andere_dag_is_een_nieuwe_claim(self) -> None:
        """Bij een datumwissel geldt de uitzondering niet: op ANDERE_DAG staat de krans op 0."""
        with self.assertRaises(CapacityError):
            validate_capacity_delta(
                self.order, [(self.krans.pk, 1), (self.brood.pk, 2)], new_pickup_date=ANDERE_DAG
            )

    def test_mislukte_betaling_houdt_niets_vast(self) -> None:
        """Een order die niet meetelt in de bezetting krijgt geen vrijbrief."""
        Order.objects.filter(pk=self.order.pk).update(status="failed")
        self.order.refresh_from_db()
        with self.assertRaises(CapacityError):
            validate_capacity_delta(self.order, [(self.krans.pk, 1), (self.brood.pk, 2)])


class VoorraadHoofdproductTests(FrozenTimeMixin, MadeFlowTestCase):
    """Rootsom gelijk, maar van variant naar hoofdproduct met eigen voorraadmuur: wel toetsen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.hoofd = Product.objects.create(
            tenant=self.tenant,
            name="Krans",
            sku="KR-H",
            is_active=True,
            vat_category=self.vat_laag,
            houd_voorraad=True,
        )
        self.groot = Product.objects.create(
            tenant=self.tenant,
            name="Krans",
            sku="KR-G",
            is_active=True,
            vat_category=self.vat_laag,
            parent=self.hoofd,
            variant_name="groot",
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            production_date=DAG,
            fulfilment_type="pickup",
            pickup_date=DAG,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.groot,
            quantity=1,
            unit_price=Decimal("4.59"),
            total_price=Decimal("4.59"),
            total_tax=Decimal("0.41"),
        )

    def test_variant_gelijk_laten_mag(self) -> None:
        validate_capacity_delta(self.order, [(self.groot.pk, 1)])

    def test_naar_hoofdproduct_zonder_voorraad_faalt(self) -> None:
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(self.order, [(self.hoofd.pk, 1)])
        self.assertEqual([p.product_id for p in ctx.exception.problems], [self.hoofd.pk])


class BackofficeTests(_KransBase):
    """Backoffice en wholesale: ``OrderEditService.update_order_lines`` / ``add_order_line``."""

    def _zet(self, krans: int, brood: int) -> None:
        OrderEditService().update_order_lines(
            self.order,
            [
                {"line_id": self.r_krans.pk, "quantity": krans, "price": Decimal("5.00")},
                {"line_id": self.r_brood.pk, "quantity": brood, "price": Decimal("5.00")},
            ],
        )

    def test_brood_ophogen_mag(self) -> None:
        self._zet(krans=1, brood=4)
        self.r_brood.refresh_from_db()
        self.assertEqual(self.r_brood.quantity, 4)

    def test_krans_ophogen_faalt(self) -> None:
        with self.assertRaises(CapacityError):
            self._zet(krans=2, brood=2)

    def test_wholesale_klant_brood_ophogen_mag(self) -> None:
        """Wholesale = prijsgroep niet 'retail' (``vak_als_plafond_for``)."""
        self.price_category.slug = "wholesale"
        self.price_category.save(update_fields=["slug"])
        self._zet(krans=1, brood=4)
        with self.assertRaises(CapacityError):
            self._zet(krans=2, brood=4)

    def test_nieuw_product_erbij_mag(self) -> None:
        OrderEditService().add_order_line(self.order, self.zak.pk, 1)
        self.assertTrue(self.order.lines.filter(product=self.zak).exists())

    def test_krans_erbij_als_nieuwe_regel_faalt(self) -> None:
        with self.assertRaises(CapacityError):
            OrderEditService().add_order_line(self.order, self.krans.pk, 1)


class WebshopTests(_KransBase):
    """Klant-edit: de serializer van POST /api/orders/edit/<id>/lines en de klant-service."""

    def _serializer(self, krans: int, brood: int) -> OrderLineUpdateSerializer:
        regels = [{"product_id": self.brood.pk, "quantity": brood}]
        if krans:
            regels.append({"product_id": self.krans.pk, "quantity": krans})
        return OrderLineUpdateSerializer(
            data={"lines": regels}, context={"order": self.order, "tenant": self.tenant}
        )

    def test_serializer_brood_ophogen_geldig(self) -> None:
        serializer = self._serializer(krans=1, brood=3)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_krans_ophogen_ongeldig(self) -> None:
        serializer = self._serializer(krans=2, brood=2)
        self.assertFalse(serializer.is_valid())
        self.assertIn("Kerstkrans", str(serializer.errors["lines"]))

    def test_klant_service_brood_ophogen_mag(self) -> None:
        OrderEditService().update_order_lines_for_customer(
            self.order, [(self.krans.pk, 1), (self.brood.pk, 3)]
        )
        self.assertEqual(self.order.lines.get(product=self.brood).quantity, 3)

    def test_klant_service_krans_ophogen_faalt(self) -> None:
        with self.assertRaises(CapacityError):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.krans.pk, 2), (self.brood.pk, 2)]
            )


class AgentTests(_KransBase):
    """Agent-ingang: ``maak_voorstel`` meldt het tekort zoals de bakker hem ziet."""

    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        scopes = [AgentScope.BESTELLINGEN_LEZEN.value, AgentScope.BESTELLINGEN_REGELS.value]
        self.token = geef_uit(
            tenant=self.tenant, door=self.user, label="Claude", scopes=scopes, dagen=30
        ).token

    def _voorstel(self, regel: OrderLine, aantal: int) -> dict[str, object]:
        return maak_voorstel(
            tenant=self.tenant,
            token=self.token,
            bestelnummer=str(self.order.order_number),
            regel_id=regel.pk,
            aantal=aantal,
        )

    def test_brood_ophogen_past(self) -> None:
        self.assertEqual(self._voorstel(self.r_brood, 3)["capaciteit"], "past")

    def test_krans_ophogen_is_tekort(self) -> None:
        self.assertEqual(self._voorstel(self.r_krans, 2)["capaciteit"], "tekort")


class KassaTests(_KransBase):
    """Kassa: afhaal-wijziging en upsell op een order voor een latere dag."""

    def test_afhaal_brood_verlagen_mag(self) -> None:
        from kassa.services.afhaal_edit import update_pickup_order_lines

        update_pickup_order_lines(
            tenant=self.tenant,
            order_id=self.order.pk,
            lines=[
                {"line_id": self.r_krans.pk, "quantity": 1},
                {"line_id": self.r_brood.pk, "quantity": 1},
            ],
            actor=self.user,
        )
        self.assertEqual(self.order.lines.get(product=self.brood).quantity, 1)

    def test_upsell_brood_erbij_mag_krans_erbij_niet(self) -> None:
        from kassa.services.upsell import add_upsell_lines

        add_upsell_lines(
            tenant=self.tenant,
            order_id=self.order.pk,
            lines=[{"product_id": self.brood.pk, "quantity": 1}],
            idempotency_key=uuid4(),
        )
        with self.assertRaises(CapacityError):
            add_upsell_lines(
                tenant=self.tenant,
                order_id=self.order.pk,
                lines=[{"product_id": self.krans.pk, "quantity": 1}],
                idempotency_key=uuid4(),
            )
