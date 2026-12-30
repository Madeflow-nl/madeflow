"""Tests voor de deploy-smoke van herhaalbestellingen: kiest een bruikbare bronorder."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from gifts.models import GiftCampaign, GiftGrant
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class SmokeRecurringOrdersTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = timezone.localdate()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _pickup_order(self, pickup_date: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            fulfilment_type="pickup",
            pickup_date=pickup_date,
            pickup_location=self.location,
            total=Decimal("5.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
        )
        return order

    def _run(self) -> str:
        out = StringIO()
        call_command("smoke_recurring_orders", "--tenant", self.tenant.slug, stdout=out)
        return out.getvalue()

    def test_kiest_bronorder_met_afhaaldatum_voor_morgen(self) -> None:
        self._pickup_order(self.vandaag + timedelta(days=1))  # startdatum morgen valt hierop stuk
        self._pickup_order(self.vandaag - timedelta(days=1))

        output = self._run()

        self.assertIn("[OK ] create-happy", output)
        self.assertIn("ALL PASS", output)

    def test_slaat_kassa_over_en_kiest_bevoegde_medewerker(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        medewerker = User.objects.create_user(username="smoke-medewerker")
        TenantStaff.objects.create(
            tenant=self.tenant, user=medewerker, role=TenantStaff.ROLE_EMPLOYEE
        )
        self._pickup_order(self.vandaag - timedelta(days=1))

        self.assertIn("ALL PASS", self._run())

    def test_alleen_kassa_is_geen_geldige_personeelssetup(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self._pickup_order(self.vandaag - timedelta(days=1))

        output = self._run()

        self.assertIn("[FAIL] setup: Geen bevoegde medewerker", output)
        self.assertNotIn("create-happy", output)

    def test_inactieve_gebruiker_is_geen_geldige_personeelssetup(self) -> None:
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self._pickup_order(self.vandaag - timedelta(days=1))

        self.assertIn("[FAIL] setup: Geen bevoegde medewerker", self._run())

    def test_demo_uitzondering_blijft_gelden_voor_kassa(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self._pickup_order(self.vandaag - timedelta(days=1))

        self.assertIn("ALL PASS", self._run())

    def test_alleen_toekomstige_orders_slaat_over_geen_valse_400(self) -> None:
        self._pickup_order(self.vandaag + timedelta(days=1))

        output = self._run()

        self.assertIn(
            "[SKIP] setup: overgeslagen: geen afhaalbestelling van vandaag of eerder", output
        )
        self.assertNotIn("create-happy", output)
        self.assertIn("FAIL: bij geen enkele tenant iets getest", output)

    def test_tenant_zonder_afhaalbestellingen_wordt_overgeslagen(self) -> None:
        """Alleen post (geen afhaalbestellingen): SKIP, en zonder andere tenants geen PASS."""
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            fulfilment_type="delivery",
            delivery_date=self.vandaag,
            total=Decimal("5.00"),
        )

        output = self._run()

        self.assertIn("[SKIP] setup: overgeslagen: geen afhaalbestellingen", output)
        self.assertNotIn("[FAIL] setup", output)
        self.assertIn("FAIL: bij geen enkele tenant iets getest", output)

    def test_alleen_een_boeking_wordt_overgeslagen(self) -> None:
        """Een workshopboeking (afhalen, zondag) kun je niet herhalen: SKIP, geen FAIL."""
        order = self._pickup_order(self.vandaag + timedelta(days=4))
        Product.objects.filter(pk=self.product.pk).update(is_boeking=True)

        output = self._run()

        self.assertIn("[SKIP] setup: overgeslagen:", output)
        self.assertNotIn("create-happy", output)
        self.assertTrue(order.pk)

    def test_slaat_cadeaubestelling_over_als_bronorder(self) -> None:
        """Van een cadeaubestelling mag geen vaste bestelling (GIFT_NO_SCHEDULE): geen happy path."""
        self._pickup_order(self.vandaag - timedelta(days=2))
        cadeau = self._pickup_order(self.vandaag - timedelta(days=1))  # nieuwste, maar met cadeau
        campagne = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=self.product,
            slug="smoke-cadeau",
            name="Cadeau",
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        GiftGrant.objects.create(
            tenant=self.tenant,
            campaign=campagne,
            product=self.product,
            email="cadeau@example.com",
            issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=90),
            order=cadeau,
        )

        output = self._run()

        self.assertIn("[OK ] create-happy", output)
        self.assertIn("ALL PASS", output)

    def test_dichte_dag_morgen_kiest_de_eerste_dag_die_kan(self) -> None:
        """Feature-server 5 okt: morgen dicht gaf een valse FAIL; nu het voorstel van de modal."""
        from datetime import timedelta

        morgen = self.vandaag + timedelta(days=1)
        self.location.open_days = [d for d in range(1, 8) if d != morgen.isoweekday()]
        self.location.save(update_fields=["open_days"])
        self._pickup_order(self.vandaag - timedelta(days=2))

        output = self._run()

        self.assertIn("[OK ] create-happy", output)
        self.assertIn("ALL PASS", output)

    def test_slaat_interne_verkooppuntbestelling_over_als_bronorder(self) -> None:
        """Feature-server 20 dec: een interne VP-bestelling herhaal je niet; geen valse FAIL."""
        self._pickup_order(self.vandaag - timedelta(days=2))
        intern = self._pickup_order(self.vandaag - timedelta(days=1))  # nieuwste, maar intern
        Order.objects.filter(pk=intern.pk).update(created_via="intern")

        output = self._run()

        self.assertIn("[OK ] create-happy", output)
        self.assertIn("ALL PASS", output)
