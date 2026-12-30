"""Keuzes in de productlijst van de kassa en de balie-instelling (PLAN_KEUZELIJSTEN COMMIT_25)."""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.keuzeblad import zet_balie
from orders.services.picker_query import get_picker_products_page
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption, ProductPrice
from products.services.keuzes import keuzelijsten_json, keuzes_voor


class KeuzebladDataTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(
            tenant=self.tenant, name="IJs 2 bollen", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.ijs, category=self.price_category, price=Decimal("4")
        )
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        ProductOption.objects.create(
            lijst=self.smaken, name="Pistache", price_adjustment=Decimal("1.00")
        )
        personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        ProductOption.objects.create(lijst=personen, name="2 personen", getal=2)
        ProductKeuzelijst.objects.create(
            tenant=self.tenant,
            product=self.ijs,
            lijst=self.smaken,
            min=2,
            max=2,
            herhaling_mag=True,
            niet_aan_balie=True,
        )
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=personen, volgorde=1
        )

    def test_productlijst_bevat_keuzelijsten(self) -> None:
        data = get_picker_products_page(self.tenant, "", 1, 50, None)
        [ijs] = [p for p in data["products"] if p["name"] == "IJs 2 bollen"]
        smaken, personen = ijs["keuzelijsten"]
        self.assertEqual(
            (
                smaken["naam"],
                smaken["min"],
                smaken["max"],
                smaken["herhaling"],
                smaken["niet_aan_balie"],
            ),
            ("Smaken", 2, 2, True, True),
        )
        self.assertEqual(smaken["keuzes"][0]["meerprijs_incl"], "1.09")
        self.assertEqual(personen["keuzes"][0]["getal"], 2)

    def test_lege_lijst_valt_weg(self) -> None:
        Keuzelijst.objects.filter(pk=self.smaken.pk).first().keuzes.update(is_active=False)  # type: ignore[union-attr]
        lijsten = keuzelijsten_json(keuzes_voor([self.ijs], None)[self.ijs.pk], Decimal("0.09"))
        self.assertEqual([lijst["naam"] for lijst in lijsten], ["Personen"])

    def test_balie_zetten_met_log_en_alleen_eigen_zaak(self) -> None:
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="x" * 64, label="Balie 1"
        )
        self.assertFalse(toestel.is_balie)
        zet_balie(tenant=self.tenant, actor=self.user, apparaat_id=toestel.pk, is_balie=True)
        toestel.refresh_from_db()
        self.assertTrue(toestel.is_balie)
        self.assertTrue(ActivityLog.objects.filter(action="toestel_balie_gewijzigd").exists())
        with self.assertRaises(KassaTrustedDevice.DoesNotExist):
            zet_balie(
                tenant=self.other_tenant, actor=self.user, apparaat_id=toestel.pk, is_balie=False
            )
