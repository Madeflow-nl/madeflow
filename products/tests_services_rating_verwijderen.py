"""verwijder_beoordeling: de beoordeling gaat weg, het spoor blijft op de bestelling.

De fail-closed check in de service is een vangnet achter het form (ADR-0002, twee lagen):
ook als een aanroeper ooit de verkeerde klant meegeeft, mag er niets van iemand anders
verdwijnen.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Order
from products.models import Product, ProductRating
from products.services.rating_verwijderen import verwijder_beoordeling


class VerwijderBeoordelingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Zondagsbrood", sku="Z1", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="KRS-2026-1928",
            order_date=timezone.now(),
            total=Decimal("9.50"),
            fulfilment_type="pickup",
        )
        self.rating = ProductRating.objects.create(
            product=self.brood,
            order=self.order,
            customer=self.customer,
            stars=1,
            feedback="Ha ha verkeerd ingevuld ik ben wel blij.",
        )

    def _verwijder(self, **overschrijf: object) -> str:
        argumenten: dict[str, object] = {
            "rating": self.rating,
            "tenant": self.tenant,
            "customer": self.customer,
            "actor": self.user,
        }
        argumenten.update(overschrijf)
        return verwijder_beoordeling(**argumenten)  # type: ignore[arg-type]

    def test_de_beoordeling_gaat_weg_en_de_productnaam_komt_terug(self) -> None:
        self.assertEqual(self._verwijder(), "Zondagsbrood")
        self.assertFalse(ProductRating.objects.filter(pk=self.rating.pk).exists())

    def test_het_spoor_hangt_aan_de_bestelling_met_de_bakker_erbij(self) -> None:
        self._verwijder()
        log = ActivityLog.objects.get(action="beoordeling_verwijderd")
        self.assertEqual(log.target_type, "order")
        self.assertEqual(log.target_id, self.order.pk)
        self.assertEqual(log.target_label, "KRS-2026-1928")
        self.assertEqual(log.actor_id, self.user.pk)
        self.assertEqual(log.tenant_id, self.tenant.pk)
        self.assertEqual(log.changes, {"sterren": 1, "product": "Zondagsbrood", "had_tekst": True})

    def test_beoordeling_zonder_tekst_zegt_dat_ook(self) -> None:
        ProductRating.objects.filter(pk=self.rating.pk).update(feedback="")
        self.rating.refresh_from_db()
        self._verwijder()
        log = ActivityLog.objects.get(action="beoordeling_verwijderd")
        self.assertFalse(log.changes["had_tekst"])

    def test_verkeerde_klant_mag_niets_verwijderen(self) -> None:
        with self.assertRaises(ValueError):
            self._verwijder(customer=self.other_customer, tenant=self.other_tenant)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())
        self.assertFalse(ActivityLog.objects.filter(action="beoordeling_verwijderd").exists())

    def test_klant_van_een_andere_bakkerij_mag_niets_verwijderen(self) -> None:
        # Geconstrueerd: de juiste klant, maar de tenant van iemand anders.
        with self.assertRaises(ValueError):
            self._verwijder(tenant=self.other_tenant)
        self.assertTrue(ProductRating.objects.filter(pk=self.rating.pk).exists())
