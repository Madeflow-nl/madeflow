"""Beheerservice voor keuzelijsten (PLAN_KEUZELIJSTEN COMMIT_17)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Keuzelijst, Product, ProductKeuzelijst
from products.services.keuzes_beheer import (
    bewaar_keuze,
    bewaar_koppeling,
    bewaar_lijst,
    ontkoppel,
    verwijder_keuze,
    verwijder_lijst,
)


class KeuzesBeheerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs")

    def _lijst(self) -> Keuzelijst:
        return bewaar_lijst(tenant=self.tenant, actor=self.user, naam=" Smaken ")

    def test_hele_ronde_met_log(self) -> None:
        lijst = self._lijst()
        self.assertEqual(lijst.naam, "Smaken")
        keuze = bewaar_keuze(
            tenant=self.tenant,
            actor=self.user,
            lijst=lijst,
            velden={"name": "Pistache", "price_adjustment": Decimal("0.5")},
        )
        koppeling = bewaar_koppeling(
            tenant=self.tenant, actor=self.user, product=self.ijs, lijst=lijst, velden={"max": 4}
        )
        verwijder_keuze(tenant=self.tenant, actor=self.user, keuze=keuze)
        ontkoppel(tenant=self.tenant, actor=self.user, koppeling=koppeling)
        verwijder_lijst(tenant=self.tenant, actor=self.user, lijst=lijst)
        acties = list(
            ActivityLog.objects.filter(tenant=self.tenant).values_list("action", flat=True)
        )
        for actie in (
            "keuzelijst_aangemaakt",
            "keuze_aangemaakt",
            "keuzelijst_gekoppeld",
            "keuze_verwijderd",
            "keuzelijst_ontkoppeld",
            "keuzelijst_verwijderd",
        ):
            self.assertIn(actie, acties)

    def test_lege_naam_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            bewaar_lijst(tenant=self.tenant, actor=self.user, naam="  ")

    def test_andere_zaak_geweigerd(self) -> None:
        vreemd = Keuzelijst.objects.create(tenant=self.other_tenant, naam="X")
        with self.assertRaises(ValidationError):
            bewaar_koppeling(
                tenant=self.tenant, actor=self.user, product=self.ijs, lijst=vreemd, velden={}
            )
        with self.assertRaises(ValidationError):
            bewaar_keuze(tenant=self.tenant, actor=self.user, lijst=vreemd, velden={"name": "Y"})

    def test_dubbel_koppelen_en_variant_geweigerd(self) -> None:
        lijst = self._lijst()
        bewaar_koppeling(
            tenant=self.tenant, actor=self.user, product=self.ijs, lijst=lijst, velden={}
        )
        with self.assertRaises(ValidationError):
            bewaar_koppeling(
                tenant=self.tenant, actor=self.user, product=self.ijs, lijst=lijst, velden={}
            )
        variant = Product.objects.create(tenant=self.tenant, name="IJs groot", parent=self.ijs)
        with self.assertRaises(ValidationError):
            bewaar_koppeling(
                tenant=self.tenant, actor=self.user, product=variant, lijst=lijst, velden={}
            )

    def test_min_boven_max_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            bewaar_koppeling(
                tenant=self.tenant,
                actor=self.user,
                product=self.ijs,
                lijst=self._lijst(),
                velden={"min": 3, "max": 2},
            )
        self.assertFalse(ProductKeuzelijst.objects.for_tenant(self.tenant).exists())
