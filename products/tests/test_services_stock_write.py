"""Tests voor de schrijfkant van de voorraad: opt-in en ijkpunt in een handeling.

"Op voorraad: 5" invullen zet de vlag EN het ijkpunt. Zou alleen de vlag aangaan,
dan staat het artikel meteen op nul en verdwijnt het stil uit de winkel. De
idempotentie is even belangrijk: elke keer opslaan mag geen vers ijkpunt boeken,
want dat schuift het telvenster op.
"""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from production.models import StockCorrection
from products.models import Product
from products.services.stock_write import (
    huidig_voorraad_totaal,
    is_hoofdproduct_met_varianten,
    zet_voorraad_stand,
)

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class _VoorraadSchrijfBase(FrozenTimeMixin, MadeFlowTestCase):
    """Bakkerij met voorraad aan; een broodmes zonder recept."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = Product.objects.create(
            tenant=self.tenant, name="Broodmes", sku="MES-001", vat_category=self.vat_laag
        )


class VoorraadStandServiceTests(_VoorraadSchrijfBase):
    """De service: opt-in en ijkpunt in een handeling, idempotent."""

    def test_zet_de_vlag_en_het_ijkpunt_samen(self) -> None:
        correctie = zet_voorraad_stand(
            tenant=self.tenant, product=self.mes, stand=5, actor=self.user
        )
        self.mes.refresh_from_db()
        self.assertTrue(self.mes.houd_voorraad)
        self.assertIsNotNone(correctie)
        self.assertEqual(huidig_voorraad_totaal(self.mes, self.tenant), 5)

    def test_zonder_wijziging_geen_nieuw_ijkpunt(self) -> None:
        # Zonder deze grendel zou elke keer opslaan het telvenster opschuiven en
        # de verkoop van vandaag uit de telling laten vallen.
        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        opnieuw = zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.assertIsNone(opnieuw)
        self.assertEqual(StockCorrection.objects.filter(product=self.mes).count(), 1)

    def test_nieuwe_telling_verlegt_het_ijkpunt(self) -> None:
        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=2, actor=self.user)
        self.assertEqual(huidig_voorraad_totaal(self.mes, self.tenant), 2)

    def test_opt_in_landt_in_het_activity_log(self) -> None:
        from core.models import ActivityLog

        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="voorraad_opt_in_aangezet", target_id=self.mes.pk
            ).exists()
        )

    def test_bakkerij_vlag_uit_nult_de_voorraad_niet(self) -> None:
        # De grendel hing aan stock_layer, die None geeft zodra de bakkerij-vlag
        # uit staat. Elke opslag van het productformulier boekte dan een tweede
        # correctie naar 0 en zette dat verschil als derving weg; na de vlag weer
        # aanzetten stond het artikel op 0.
        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        self.tenant.voorraad_actief = False
        self.tenant.save(update_fields=["voorraad_actief"])

        opnieuw = zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.assertIsNone(opnieuw)
        self.assertEqual(StockCorrection.objects.filter(product=self.mes).count(), 1)

        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.assertEqual(huidig_voorraad_totaal(self.mes, self.tenant), 5)

    def test_de_vlag_en_het_ijkpunt_gaan_op_de_variant_zelf(self) -> None:
        # Sinds 28 sep 2026: elke variant is zijn eigen pot (tot dan ging de
        # vlag altijd naar de capacity-root).
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Broodmes groot",
            sku="MES-002",
            vat_category=self.vat_laag,
            parent=self.mes,
        )
        zet_voorraad_stand(tenant=self.tenant, product=variant, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        variant.refresh_from_db()
        self.assertTrue(variant.houd_voorraad)
        self.assertFalse(self.mes.houd_voorraad)
        self.assertEqual(StockCorrection.objects.get().product, variant)
        self.assertEqual(huidig_voorraad_totaal(variant, self.tenant), 5)

    def test_hoofdproduct_met_varianten_geweigerd_ook_zonder_serializer(self) -> None:
        Product.objects.create(
            tenant=self.tenant,
            name="Broodmes groot",
            sku="MES-002",
            vat_category=self.vat_laag,
            parent=self.mes,
        )
        with self.assertRaises(ValidationError):
            zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        self.assertFalse(self.mes.houd_voorraad)
        self.assertFalse(StockCorrection.objects.exists())

    def test_hoofdproduct_met_alleen_gearchiveerde_varianten_mag_wel(self) -> None:
        Product.objects.create(
            tenant=self.tenant,
            name="Broodmes oud",
            sku="MES-003",
            vat_category=self.vat_laag,
            parent=self.mes,
            is_archived=True,
        )
        self.assertFalse(is_hoofdproduct_met_varianten(self.mes))
        zet_voorraad_stand(tenant=self.tenant, product=self.mes, stand=5, actor=self.user)
        self.mes.refresh_from_db()
        self.assertTrue(self.mes.houd_voorraad)
