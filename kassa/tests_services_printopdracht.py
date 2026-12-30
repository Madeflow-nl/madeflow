"""Tests voor het maken van printopdrachten (PLAN_BONPRINTERS C4, ADR-0024)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import KassaSettings, KassaTrustedDevice, ProductieSoort
from kassa.models_bonprinter import BonPrinter, PrintJob, PrintRoute
from kassa.services.printopdracht import (
    KLANTBON,
    LA,
    klantbon,
    la_openen,
    na_afrekenen,
    productiebonnen,
)
from orders.models import Order, OrderLine
from products.models import Product

LA_PULS = b"\x1bp\x00\x19\xfa"


class PrintopdrachtTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.balie = BonPrinter.objects.create(
            tenant=self.tenant, naam="Balie", heeft_kassalade=True
        )
        self.keuken = BonPrinter.objects.create(tenant=self.tenant, naam="Keuken")
        self.bar = ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")
        self.coupes = ProductieSoort.objects.create(tenant=self.tenant, naam="Keuken/coupes")
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=self.bar, printer=self.balie)
        PrintRoute.objects.create(
            tenant=self.tenant, productie_soort=self.coupes, printer=self.keuken
        )
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.balie)
        self.cappuccino = self._product("Cappuccino", self.bar)
        self.coupe = self._product("Coupe Ventoso", self.coupes, gang=2)
        self.koekje = self._product("Koekje", None)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            fulfilment_type="counter",
            payment_method="cash",
            total=Decimal("0.00"),
        )
        self.scherm = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h", label="Balie 1"
        )

    def _instelling(self, **velden: object) -> None:
        KassaSettings.objects.update_or_create(tenant=self.tenant, defaults=velden)

    def _product(self, naam: str, soort: ProductieSoort | None, gang: int = 1) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            vat_category=self.vat_laag,
            productie_soort=soort,
            gang=gang,
        )

    def _regel(self, product: Product, aantal: int = 1, **extra: object) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("3.00"),
            unit_price_incl=Decimal("3.00"),
            total_price=Decimal("3.00") * aantal,
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.09"),
            **extra,
        )

    def test_productiebon_per_soort_naar_de_juiste_printer(self) -> None:
        self._regel(self.cappuccino, 2, selected_options=[{"name": "havermelk"}])
        self._regel(self.coupe)
        self._regel(self.koekje)
        uit = productiebonnen(tenant=self.tenant, order=self.order, kop="Tafel 3")
        per_printer = {j.printer.naam: bytes(j.inhoud) for j in uit.jobs}
        self.assertEqual(set(per_printer), {"Balie", "Keuken"})
        self.assertIn(b"2x Cappuccino", per_printer["Balie"])
        self.assertIn(b"+ havermelk", per_printer["Balie"])
        self.assertIn(b"1x Coupe Ventoso", per_printer["Keuken"])
        self.assertNotIn(b"Koekje", per_printer["Balie"] + per_printer["Keuken"])
        self.assertEqual(uit.zonder_printer, [])

    def test_bijbestellen_stuurt_alleen_nieuwe_regels(self) -> None:
        self._regel(self.cappuccino)
        productiebonnen(tenant=self.tenant, order=self.order)
        self._regel(self.cappuccino, 3)
        uit = productiebonnen(tenant=self.tenant, order=self.order)
        self.assertEqual(len(uit.jobs), 1)
        self.assertIn(b"3x Cappuccino", bytes(uit.jobs[0].inhoud))
        self.assertNotIn(b"1x Cappuccino", bytes(uit.jobs[0].inhoud))
        self.assertEqual(productiebonnen(tenant=self.tenant, order=self.order).jobs, [])
        self.assertEqual(PrintJob.objects.for_tenant(self.tenant).count(), 2)

    def test_hoger_aantal_op_dezelfde_regel_stuurt_alleen_het_verschil(self) -> None:
        regel = self._regel(self.cappuccino, 2)
        productiebonnen(tenant=self.tenant, order=self.order)
        OrderLine.objects.filter(pk=regel.pk).update(quantity=5)
        uit = productiebonnen(tenant=self.tenant, order=self.order)
        self.assertIn(b"3x Cappuccino", bytes(uit.jobs[0].inhoud))
        regel.refresh_from_db()
        self.assertEqual(regel.productie_verstuurd_aantal, 5)

    def test_soort_zonder_printer_wordt_gemeld_en_blijft_onverstuurd(self) -> None:
        PrintRoute.objects.for_tenant(self.tenant).filter(productie_soort=self.coupes).delete()
        regel = self._regel(self.coupe)
        uit = productiebonnen(tenant=self.tenant, order=self.order)
        self.assertEqual(uit.jobs, [])
        self.assertEqual(uit.zonder_printer, ["Keuken/coupes"])
        regel.refresh_from_db()
        self.assertEqual(regel.productie_verstuurd_aantal, 0)

    def test_scherm_met_vaste_printer_stuurt_alles_daarheen(self) -> None:
        self.scherm.alles_naar_printer = self.keuken
        self.scherm.save()
        self._regel(self.cappuccino)
        uit = productiebonnen(tenant=self.tenant, order=self.order, apparaat=self.scherm)
        self.assertEqual([j.printer for j in uit.jobs], [self.keuken])

    def test_klantbon_is_idempotent_op_sleutel(self) -> None:
        self._regel(self.koekje)
        eerste = klantbon(tenant=self.tenant, order=self.order, sleutel="druk-1")
        tweede = klantbon(tenant=self.tenant, order=self.order, sleutel="druk-1")
        self.assertEqual([j.pk for j in eerste.jobs], [j.pk for j in tweede.jobs])
        self.assertEqual(eerste.jobs[0].soort, KLANTBON)
        self.assertIn(b"1x Koekje", bytes(eerste.jobs[0].inhoud))
        klantbon(tenant=self.tenant, order=self.order, sleutel="druk-2")
        self.assertEqual(PrintJob.objects.for_tenant(self.tenant).count(), 2)

    def test_afrekenen_contant_met_vragen_geeft_alleen_de_la(self) -> None:
        self._regel(self.koekje)
        uit = na_afrekenen(tenant=self.tenant, order=self.order, contant=True)
        self.assertEqual([(j.soort, bytes(j.inhoud)) for j in uit.jobs], [(LA, LA_PULS)])

    def test_afrekenen_contant_met_altijd_geeft_klantbon_met_la(self) -> None:
        self._instelling(klantbon_printen="altijd")
        self._regel(self.koekje)
        uit = na_afrekenen(tenant=self.tenant, order=self.order, contant=True)
        self.assertEqual([j.soort for j in uit.jobs], [KLANTBON])
        self.assertIn(LA_PULS, bytes(uit.jobs[0].inhoud))

    def test_afrekenen_met_pin_opent_de_la_niet(self) -> None:
        self._instelling(klantbon_printen="altijd")
        self._regel(self.koekje)
        uit = na_afrekenen(tenant=self.tenant, order=self.order, contant=False)
        self.assertNotIn(b"\x1bp", bytes(uit.jobs[0].inhoud))

    def test_la_bij_contant_uit(self) -> None:
        self._instelling(la_bij_contant=False)
        self._regel(self.koekje)
        self.assertEqual(na_afrekenen(tenant=self.tenant, order=self.order, contant=True).jobs, [])

    def test_afrekenen_maakt_ook_de_productiebonnen(self) -> None:
        self._regel(self.coupe)
        uit = na_afrekenen(tenant=self.tenant, order=self.order, contant=False)
        self.assertEqual([j.soort for j in uit.jobs], ["Keuken/coupes"])

    def test_la_open_knop_logt_en_zonder_la_wordt_gemeld(self) -> None:
        uit = la_openen(tenant=self.tenant, actor=self.user, sleutel="knop-1", apparaat=self.scherm)
        self.assertEqual(bytes(uit.jobs[0].inhoud), LA_PULS)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassalade_geopend").exists()
        )
        BonPrinter.objects.for_tenant(self.tenant).update(heeft_kassalade=False)
        self.assertEqual(
            la_openen(tenant=self.tenant, actor=self.user, sleutel="knop-2").zonder_printer, [LA]
        )

    def test_andere_bakkerij_krijgt_niets(self) -> None:
        vreemd = BonPrinter.objects.create(
            tenant=self.other_tenant, naam="Vreemd", heeft_kassalade=True
        )
        PrintRoute.objects.create(tenant=self.other_tenant, productie_soort=None, printer=vreemd)
        PrintRoute.objects.for_tenant(self.tenant).delete()
        BonPrinter.objects.for_tenant(self.tenant).update(heeft_kassalade=False)
        self._regel(self.cappuccino)
        uit = na_afrekenen(tenant=self.tenant, order=self.order, contant=True)
        self.assertEqual(uit.jobs, [])
        self.assertEqual(PrintJob.objects.filter(printer=vreemd).count(), 0)
