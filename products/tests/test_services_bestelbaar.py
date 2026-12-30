"""Tests voor ``products/services/bestelbaar.py``.

Een hoofdproduct is niet los te bestellen zodra een van zijn actieve varianten
voorraad bijhoudt; gewone varianten (Desem half/heel) veranderen niets.
"""

from __future__ import annotations

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.bestelbaar import (
    los_in_vaste_bestelling,
    staat_los_in_afspraak,
    weiger_hoofdproduct_met_varianten,
)


class WeigerHoofdproductTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(tenant=self.tenant, name="Colombia", sku="COL")
        self.kilo = Product.objects.create(
            tenant=self.tenant,
            name="Colombia",
            sku="COL-1K",
            parent=self.koffie,
            is_active=True,
            houd_voorraad=True,
        )
        self.brood = Product.objects.create(tenant=self.tenant, name="Desem", sku="DES")

    def test_hoofdproduct_met_voorraad_variant_geweigerd(self) -> None:
        with self.assertRaisesMessage(
            ValueError,
            "Kies een variant van 'Colombia'; het hoofdproduct zelf is niet te bestellen.",
        ):
            weiger_hoofdproduct_met_varianten(self.tenant, [self.brood.pk, self.koffie.pk])

    def test_hoofdproduct_met_gewone_varianten_blijft_bestelbaar(self) -> None:
        # Een variant toevoegen mag vaste bestellingen met het hoofdproduct niet stilleggen.
        Product.objects.create(tenant=self.tenant, name="Desem", sku="DES-H", parent=self.brood)
        weiger_hoofdproduct_met_varianten(self.tenant, [self.brood.pk])

    def test_variant_en_los_product_mogen(self) -> None:
        weiger_hoofdproduct_met_varianten(self.tenant, [self.kilo.pk, self.brood.pk])

    def test_alleen_gearchiveerde_voorraad_variant_mag(self) -> None:
        self.kilo.is_archived = True
        self.kilo.save(update_fields=["is_archived"])
        weiger_hoofdproduct_met_varianten(self.tenant, [self.koffie.pk])

    def test_product_van_een_andere_bakkerij_lekt_geen_naam(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim", sku="X")
        Product.objects.create(
            tenant=self.other_tenant, name="Geheim", sku="X-1", parent=vreemd, houd_voorraad=True
        )
        weiger_hoofdproduct_met_varianten(self.tenant, [vreemd.pk])

    def test_een_query_ongeacht_het_aantal(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            weiger_hoofdproduct_met_varianten(self.tenant, [self.brood.pk, self.kilo.pk])
        self.assertEqual(len(ctx), 1)
        with CaptureQueriesContext(connection) as ctx:
            weiger_hoofdproduct_met_varianten(self.tenant, [])
        self.assertEqual(len(ctx), 0)


class LosInVasteBestellingTests(TwoTenantTestCase):
    """Voordeur-helper: staat het hoofdproduct van een variant nog los in een afspraak?"""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(tenant=self.tenant, name="Desem", sku="DES")
        self.half = Product.objects.create(
            tenant=self.tenant, name="Desem", sku="DES-H", parent=self.brood
        )

    def _vaste_bestelling(
        self, product: Product, *, actief: bool = True, te_bevestigen: bool = False
    ) -> None:
        from datetime import date

        from recurring_orders.models import OrderSchedule, ScheduleTemplate, ScheduleTemplateLine

        template = ScheduleTemplate.objects.create(
            tenant=self.tenant, customer=self.customer, fulfilment_type="delivery"
        )
        ScheduleTemplateLine.objects.create(template=template, product=product, quantity=2)
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=template,
            frequency="weekly",
            is_active=actief,
            awaiting_confirmation=te_bevestigen,
            start_date=date(2026, 5, 6),
            next_run_date=date(2026, 5, 13),
        )

    def test_geen_afspraak_geen_bezwaar(self) -> None:
        self.assertIsNone(los_in_vaste_bestelling(self.half))

    def test_hoofdproduct_zelf_heeft_nooit_bezwaar(self) -> None:
        self._vaste_bestelling(self.brood)
        self.assertIsNone(los_in_vaste_bestelling(self.brood))

    def test_hoofdproduct_los_in_actieve_afspraak_geeft_de_melding(self) -> None:
        self._vaste_bestelling(self.brood)
        melding = los_in_vaste_bestelling(self.half)
        assert melding is not None
        self.assertIn("'Desem' staat nog los in een vaste bestelling", melding)

    def test_staat_los_in_afspraak_telt_ook_te_bevestigen_afspraken(self) -> None:
        self.assertFalse(staat_los_in_afspraak(self.tenant, self.brood.pk))
        self._vaste_bestelling(self.brood, actief=False, te_bevestigen=True)
        self.assertTrue(staat_los_in_afspraak(self.tenant, self.brood.pk))
        self.assertFalse(staat_los_in_afspraak(self.other_tenant, self.brood.pk))

    def test_gestopte_afspraak_telt_niet(self) -> None:
        self._vaste_bestelling(self.brood, actief=False)
        self.assertIsNone(los_in_vaste_bestelling(self.half))


class AlleenViaVariantenTests(TwoTenantTestCase):
    """De expliciete vlag: ook zonder voorraad-variant niet los te bestellen."""

    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Colombia", sku="COL", alleen_via_varianten=True
        )
        self.potje = Product.objects.create(
            tenant=self.tenant, name="Colombia", sku="COL-E", parent=self.koffie
        )

    def test_vlag_met_actieve_variant_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValueError, "Kies een variant van 'Colombia'"):
            weiger_hoofdproduct_met_varianten(self.tenant, [self.koffie.pk])

    def test_vlag_zonder_actieve_variant_mag(self) -> None:
        self.potje.is_active = False
        self.potje.save(update_fields=["is_active"])
        weiger_hoofdproduct_met_varianten(self.tenant, [self.koffie.pk])
