"""Tests voor printen vanuit de kassa-paden (PLAN_BONPRINTERS C4b, ADR-0024)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest import mock
from uuid import uuid4

from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings, ProductieSoort, Table
from kassa.models_bonprinter import BonPrinter, PrintJob, PrintRoute
from kassa.services.checkout import checkout_counter_sale
from kassa.services.kassaprint import medewerker_naam, na_afrekenen, na_bestellen
from kassa.services.tafelplan import add_lines_to_table, open_table, settle_table
from orders.services.order_creation_flow import finalize_counter_order_after_payment
from products.models import Product, ProductPrice

LA_PULS = b"\x1bp\x00\x19\xfa"


class KassaPrintTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.balie = BonPrinter.objects.create(
            tenant=self.tenant, naam="Balie", heeft_kassalade=True
        )
        bar = ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=bar, printer=self.balie)
        PrintRoute.objects.create(tenant=self.tenant, productie_soort=None, printer=self.balie)
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Cappuccino",
            is_active=True,
            vat_category=self.vat_laag,
            productie_soort=bar,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.tafel = Table.objects.create(tenant=self.tenant, naam="Tafel 3")
        self.user.first_name = "Anna"
        self.user.save()

    def _lines(self, qty: int) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": qty}]

    def _jobs(self) -> list[PrintJob]:
        return list(PrintJob.objects.for_tenant(self.tenant).order_by("id"))

    def test_tafel_openen_en_bijbestellen_printen_alleen_nieuwe_regels(self) -> None:
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(2)
        )
        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=self._lines(3),
            idempotency_key=uuid4(),
        )
        eerste, tweede = (bytes(j.inhoud) for j in self._jobs())
        self.assertIn(b"Tafel 3", eerste)
        self.assertIn(b"Anna", eerste)
        self.assertIn(b"2x Cappuccino", eerste)
        self.assertIn(b"3x Cappuccino", tweede)
        self.assertNotIn(b"2x Cappuccino", tweede)

    def test_tafel_contant_afrekenen_met_altijd_geeft_klantbon_met_la(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"klantbon_printen": "altijd"}
        )
        open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(1)
        )
        settle_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, method="contant")
        klantbon = self._jobs()[-1]
        self.assertEqual(klantbon.soort, "Klantbon")
        self.assertIn(LA_PULS, bytes(klantbon.inhoud))
        self.assertEqual(len(self._jobs()), 2)  # productiebon bij openen, niet nog eens

    def test_balie_contant_opent_de_la_en_print_de_barbon(self) -> None:
        checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            method="contant",
            idempotency_key=uuid4(),
            actor=self.user,
        )
        self.assertEqual([j.soort for j in self._jobs()], ["Bar", "La"])

    def test_balie_pin_opent_de_la_niet(self) -> None:
        checkout_counter_sale(
            tenant=self.tenant, lines=self._lines(1), method="pin", idempotency_key=uuid4()
        )
        self.assertEqual([j.soort for j in self._jobs()], ["Bar"])

    def test_printfout_breekt_de_verkoop_niet(self) -> None:
        with mock.patch(
            "kassa.services.printopdracht.productiebonnen", side_effect=RuntimeError("kapot")
        ):
            order = open_table(
                tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(1)
            )
        self.assertIsNotNone(order.pk)
        self.assertEqual(self._jobs(), [])
        with mock.patch("kassa.services.printopdracht.productiebonnen", side_effect=RuntimeError):
            self.assertIsNone(na_bestellen(tenant=self.tenant, order=order, kop="Tafel 3"))

    def test_webhook_na_betaling_print_zonder_toestel(self) -> None:
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(1)
        )
        with mock.patch("kassa.services.kassaprint.na_afrekenen") as printen:
            order.status = "processing"
            finalize_counter_order_after_payment(order)
        printen.assert_called_once_with(tenant=order.tenant, order=order, contant=False)

    def test_na_afrekenen_zonder_printer_geeft_een_uitkomst_met_melding(self) -> None:
        PrintRoute.objects.for_tenant(self.tenant).delete()
        BonPrinter.objects.for_tenant(self.tenant).update(heeft_kassalade=False)
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(1)
        )
        uit = na_afrekenen(tenant=self.tenant, order=order, contant=True)
        assert uit is not None
        self.assertEqual(uit.zonder_printer, ["Bar", "La"])

    def test_zaak_zonder_printers_doet_niets(self) -> None:
        BonPrinter.objects.for_tenant(self.tenant).update(actief=False)
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=self.tafel.pk, lines=self._lines(1)
        )
        with mock.patch("kassa.services.printopdracht.na_afrekenen") as printen:
            self.assertIsNone(na_afrekenen(tenant=self.tenant, order=order, contant=True))
        printen.assert_not_called()

    def test_medewerker_naam(self) -> None:
        self.assertEqual(medewerker_naam(self.user), "Anna")
        self.assertEqual(medewerker_naam(None), "")
