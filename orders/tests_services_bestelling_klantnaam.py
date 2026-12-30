"""Klantnaam op een bestelling aanpassen (docs/features/bestelling-klantnaam.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Invoice, Order
from orders.services.bestelling_klantnaam import (
    KlantnaamOngeldig,
    neem_klantnaam_over,
    wijzig_bestelling_klantnaam,
)
from orders.services.order_zoeken import filter_op_zoekterm

_TELLER = iter(range(3361, 9999))


def _order(tenant: Any, customer: Customer, **velden: Any) -> Order:
    data: dict[str, Any] = {
        "tenant": tenant,
        "customer": customer,
        "status": "processing",
        "order_date": timezone.now(),
        "pickup_date": timezone.localdate(),
        "total": Decimal("10.00"),
        "order_number": f"KRS-2026-{next(_TELLER)}",
        "billing_name": "Cees Zandbergen",
    }
    data.update(velden)
    return Order.objects.create(**data)


def _factuur(tenant: Any) -> Invoice:
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number="KRS-F-2026-0101",
        invoice_date=date(2026, 12, 17),
        due_date=date(2026, 12, 31),
        total_excl_vat=Decimal("10.00"),
        total_vat=Decimal("0.00"),
        total_incl_vat=Decimal("10.00"),
        recipient_snapshot={"person": "Cees Zandbergen"},
    )


class WijzigBestellingKlantnaamTests(MadeFlowTestCase):
    def test_naam_wordt_aangepast_en_gelogd(self) -> None:
        order = _order(self.tenant, self.customer)
        uitkomst = wijzig_bestelling_klantnaam(
            order=order, naam="  Kees Zandbergen ", actor=self.user
        )
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Kees Zandbergen")
        self.assertEqual(uitkomst.oud, "Cees Zandbergen")
        self.assertIsNone(uitkomst.factuurnummer)
        log = ActivityLog.objects.get(action="order_klantnaam_gewijzigd", target_id=order.pk)
        self.assertEqual(log.changes["billing_name"]["new"], "Kees Zandbergen")

    def test_bestelling_is_daarna_vindbaar_op_de_nieuwe_naam(self) -> None:
        self.customer.name = "Cees Zandbergen"
        self.customer.save(update_fields=["name"])
        order = _order(self.tenant, self.customer)
        wijzig_bestelling_klantnaam(order=order, naam="Kees Zandbergen", actor=self.user)
        gevonden = filter_op_zoekterm(Order.objects.for_tenant(self.tenant), "Kees")
        self.assertIn(order.pk, [o.pk for o in gevonden])

    def test_factuur_houdt_de_oude_naam(self) -> None:
        factuur = _factuur(self.tenant)
        order = _order(self.tenant, self.customer, invoice=factuur)
        uitkomst = wijzig_bestelling_klantnaam(order=order, naam="Kees Zandbergen", actor=self.user)
        factuur.refresh_from_db()
        self.assertEqual(factuur.recipient_snapshot, {"person": "Cees Zandbergen"})
        self.assertEqual(uitkomst.factuurnummer, "KRS-F-2026-0101")

    def test_lege_naam_wordt_geweigerd(self) -> None:
        order = _order(self.tenant, self.customer)
        with self.assertRaises(KlantnaamOngeldig):
            wijzig_bestelling_klantnaam(order=order, naam="   ", actor=self.user)
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Cees Zandbergen")

    def test_zelfde_naam_logt_niets(self) -> None:
        order = _order(self.tenant, self.customer)
        wijzig_bestelling_klantnaam(order=order, naam="Cees Zandbergen", actor=self.user)
        self.assertFalse(ActivityLog.objects.filter(action="order_klantnaam_gewijzigd").exists())


class NeemKlantnaamOverTests(TwoTenantTestCase):
    def test_bestellingen_met_de_oude_naam_gaan_mee(self) -> None:
        met_oude_naam = _order(self.tenant, self.customer, billing_name="Cees Zandbergen ")
        cadeau = _order(self.tenant, self.customer, billing_name="Oma Zandbergen")
        self.customer.name = "Kees Zandbergen"
        self.customer.save(update_fields=["name"])
        aantal = neem_klantnaam_over(
            customer=self.customer, oude_naam="Cees Zandbergen", actor=self.user
        )
        self.assertEqual(aantal, 1)
        met_oude_naam.refresh_from_db()
        cadeau.refresh_from_db()
        self.assertEqual(met_oude_naam.billing_name, "Kees Zandbergen")
        self.assertEqual(cadeau.billing_name, "Oma Zandbergen")
        self.assertTrue(ActivityLog.objects.filter(action="klantnaam_naar_bestellingen").exists())

    def test_andere_klant_met_dezelfde_naam_blijft_staan(self) -> None:
        andere = Customer.objects.create(tenant=self.tenant, name="Cees Zandbergen", email="c@x.nl")
        van_andere = _order(self.tenant, andere)
        self.customer.name = "Kees Zandbergen"
        self.customer.save(update_fields=["name"])
        neem_klantnaam_over(customer=self.customer, oude_naam="Cees Zandbergen", actor=self.user)
        van_andere.refresh_from_db()
        self.assertEqual(van_andere.billing_name, "Cees Zandbergen")

    def test_andere_bakkerij_blijft_staan(self) -> None:
        elders = _order(self.other_tenant, self.other_customer, order_number="AND-1")
        self.customer.name = "Kees Zandbergen"
        self.customer.save(update_fields=["name"])
        neem_klantnaam_over(customer=self.customer, oude_naam="Cees Zandbergen", actor=self.user)
        elders.refresh_from_db()
        self.assertEqual(elders.billing_name, "Cees Zandbergen")

    def test_ongewijzigde_naam_doet_niets(self) -> None:
        _order(self.tenant, self.customer, billing_name="Test Klant")
        aantal = neem_klantnaam_over(
            customer=self.customer, oude_naam="Test Klant", actor=self.user
        )
        self.assertEqual(aantal, 0)

    def test_factuur_blijft_bevroren(self) -> None:
        factuur = _factuur(self.tenant)
        _order(self.tenant, self.customer, invoice=factuur)
        self.customer.name = "Kees Zandbergen"
        self.customer.save(update_fields=["name"])
        neem_klantnaam_over(customer=self.customer, oude_naam="Cees Zandbergen", actor=self.user)
        factuur.refresh_from_db()
        self.assertEqual(factuur.recipient_snapshot, {"person": "Cees Zandbergen"})
