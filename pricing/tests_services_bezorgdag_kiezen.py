"""Tests voor de cascade "dag kiezen bij bezorgen" en de post-velden.

Cascade: account override -> prijscategorie -> tenant. ``None`` betekent "volg
de volgende laag"; ``False`` is een geldige keuze. Default True = huidig gedrag.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order
from pricing.services import get_effective_bezorgdag_kiezen


class BezorgdagKiezenCascadeTests(MadeFlowTestCase):
    """Cascade-volgorde van get_effective_bezorgdag_kiezen."""

    def _account(self, override: bool | None) -> CustomerAccount:
        return CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            bezorgdag_kiezen_override=override,
        )

    def _zet_tenant(self, waarde: bool) -> None:
        self.tenant.bezorgdag_kiezen = waarde
        self.tenant.save(update_fields=["bezorgdag_kiezen"])

    def _zet_categorie(self, waarde: bool | None) -> None:
        self.price_category.bezorgdag_kiezen = waarde
        self.price_category.save(update_fields=["bezorgdag_kiezen"])

    def test_default_is_true(self) -> None:
        """Zonder iets ingesteld kiest de klant een dag (huidig gedrag)."""
        account = self._account(None)
        self.assertTrue(
            get_effective_bezorgdag_kiezen(
                self.tenant, price_category=self.price_category, account=account
            )
        )

    def test_tenant_false_met_lege_lagen(self) -> None:
        self._zet_tenant(False)
        account = self._account(None)
        self.assertFalse(
            get_effective_bezorgdag_kiezen(
                self.tenant, price_category=self.price_category, account=account
            )
        )

    def test_categorie_true_wint_van_tenant_false(self) -> None:
        """Horeca-geval: webshop zonder dag, horeca-categorie kiest wel een dag."""
        self._zet_tenant(False)
        self._zet_categorie(True)
        self.assertTrue(
            get_effective_bezorgdag_kiezen(self.tenant, price_category=self.price_category)
        )

    def test_account_false_wint_van_categorie_true(self) -> None:
        self._zet_categorie(True)
        account = self._account(False)
        self.assertFalse(
            get_effective_bezorgdag_kiezen(
                self.tenant, price_category=self.price_category, account=account
            )
        )

    def test_account_none_volgt_categorie(self) -> None:
        self._zet_tenant(True)
        self._zet_categorie(False)
        account = self._account(None)
        self.assertFalse(
            get_effective_bezorgdag_kiezen(
                self.tenant, price_category=self.price_category, account=account
            )
        )

    def test_categorie_none_volgt_tenant(self) -> None:
        self._zet_tenant(False)
        self._zet_categorie(None)
        self.assertFalse(
            get_effective_bezorgdag_kiezen(self.tenant, price_category=self.price_category)
        )

    def test_zonder_categorie_en_account_tenant_waarde(self) -> None:
        self._zet_tenant(False)
        self.assertFalse(get_effective_bezorgdag_kiezen(self.tenant))
        self._zet_tenant(True)
        self.assertTrue(get_effective_bezorgdag_kiezen(self.tenant))

    def test_geen_queries_met_geladen_objecten(self) -> None:
        """Pure functie: leest alleen wat hij krijgt, dus geen tenant-lek mogelijk."""
        account = self._account(False)
        with self.assertNumQueries(0):
            get_effective_bezorgdag_kiezen(
                self.tenant, price_category=self.price_category, account=account
            )


class PostVeldenDefaultsTests(MadeFlowTestCase):
    """Nieuwe velden geven het huidige gedrag en weigeren ongeldige waarden."""

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_nieuwe_order_heeft_lege_post_velden(self) -> None:
        order = self._order()
        order.refresh_from_db()
        self.assertEqual(order.shipping_method, "")
        self.assertIsNone(order.shipping_street)
        self.assertIsNone(order.shipping_house_number)
        self.assertIsNone(order.shipping_house_number_suffix)

    def test_tenant_verzenddagen_default_ma_tot_vr(self) -> None:
        self.assertEqual(Tenant.load().verzenddagen, [1, 2, 3, 4, 5])
        self.assertTrue(Tenant.load().bezorgdag_kiezen)

    def test_verzenddagen_ongeldig_geweigerd(self) -> None:
        for waarde in ([0], [8], ["ma"], [1, 1]):
            with self.subTest(waarde=waarde):
                self.tenant.verzenddagen = waarde
                with self.assertRaises(ValidationError) as ctx:
                    self.tenant.full_clean()
                self.assertIn("verzenddagen", ctx.exception.message_dict)

    def test_shipping_method_onbekend_geweigerd(self) -> None:
        order = self._order()
        order.shipping_method = "drone"
        with self.assertRaises(ValidationError) as ctx:
            order.full_clean()
        self.assertIn("shipping_method", ctx.exception.message_dict)
