"""Categorieën vooraan per toestel (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner 30 nov 2026)."""

from __future__ import annotations

from unittest import mock

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.toestel_categorieen import snelle_categorieen_voor, zet_snelle_categorieen
from products.models import ProductCategory


class ToestelCategorieenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for naam in ("Koffie", "Dranken", "Zoetwaren", "Brood", "Gebak", "IJs"):
            ProductCategory.objects.create(tenant=self.tenant, name=naam, slug=naam.lower())
        ProductCategory.objects.create(tenant=self.other_tenant, name="Vreemd", slug="vreemd")
        self.bar = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h", label="Bar"
        )

    def _zet(self, slugs: list[str]) -> list[str]:
        zet_snelle_categorieen(
            tenant=self.tenant, actor=self.user, apparaat_id=self.bar.pk, slugs=slugs
        )
        self.bar.refresh_from_db()
        return list(self.bar.snelle_categorieen)

    def test_volgorde_bewaard_zonder_dubbele_of_vreemde_en_hooguit_vijf(self) -> None:
        gekozen = ["dranken", "koffie", "dranken", "vreemd", "brood", "gebak", "ijs", "zoetwaren"]
        self.assertEqual(self._zet(gekozen), ["dranken", "koffie", "brood", "gebak", "ijs"])
        self.assertTrue(ActivityLog.objects.filter(action="toestel_categorieen_gewijzigd").exists())

    def test_eigen_keuze_anders_best_verkocht(self) -> None:
        with mock.patch(
            "kassa.services.toestel_categorieen.top_selling_category_slugs",
            return_value=["brood"],
        ):
            self.assertEqual(snelle_categorieen_voor(self.tenant, self.bar), ["brood"])
            self.assertEqual(snelle_categorieen_voor(self.tenant, None), ["brood"])
            self._zet(["koffie", "dranken"])
            self.assertEqual(snelle_categorieen_voor(self.tenant, self.bar), ["koffie", "dranken"])
            ProductCategory.objects.filter(slug="koffie").update(is_active=False)
            self.assertEqual(snelle_categorieen_voor(self.tenant, self.bar), ["dranken"])

    def test_zonder_kassaverkopen_de_eerste_vijf_categorieen(self) -> None:
        ProductCategory.objects.filter(tenant=self.tenant).update(display_order=10)
        ProductCategory.objects.filter(tenant=self.tenant, slug="ijs").update(display_order=0)
        with mock.patch(
            "kassa.services.toestel_categorieen.top_selling_category_slugs", return_value=[]
        ):
            slugs = snelle_categorieen_voor(self.tenant, None)
        self.assertEqual(len(slugs), 5)
        self.assertEqual(slugs[0], "ijs")
