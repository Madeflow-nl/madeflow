"""Tests: afronden in de backoffice vraagt bij een niet-betaalde bestelling een afrekenkeuze."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderNoRevenue
from orders.services import order_settlement as settlement


class OrderSettlementViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def _order(self, payment_method: str = "not_paid", **extra: Any) -> Order:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "ready_pickup",
            "order_date": timezone.now(),
            "total": Decimal("12.50"),
            "payment_method": payment_method,
        }
        return Order.objects.create(**(fields | extra))

    def _complete(self, order: Order, **data: str) -> Any:
        url = reverse("orders:update_status", kwargs={"order_id": order.pk})
        return self.client.post(url, {"new_status": "completed", **data})

    def _detail(self, order: Order, query: str = "") -> Any:
        return self.client.get(reverse("orders:detail", kwargs={"order_id": order.pk}) + query)

    def test_afronden_zonder_keuze_opent_het_keuzevenster(self) -> None:
        order = self._order()
        response = self._complete(order)
        self.assertRedirects(
            response, f"/orders/{order.pk}/?afrekenen=1", fetch_redirect_response=False
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_contant_legt_vast_en_rondt_af(self) -> None:
        order = self._order()
        response = self._complete(order, settlement_choice="contant")
        self.assertRedirects(response, f"/orders/{order.pk}/", fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "contant"))
        self.assertEqual(order.payments.get().amount, Decimal("12.50"))

    def test_geen_omzet_met_reden_rondt_af_zonder_betaling(self) -> None:
        order = self._order()
        reden = settlement.reasons_for(self.tenant).get(name="Gift")
        self._complete(order, settlement_choice="no_revenue", settlement_reason=str(reden.pk))
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.payments.exists())
        self.assertEqual(OrderNoRevenue.objects.get(order=order).reason_label, "Gift")

    def test_geen_omzet_zonder_reden_rondt_niet_af(self) -> None:
        order = self._order()
        response = self._complete(order, settlement_choice="no_revenue")
        self.assertRedirects(
            response, f"/orders/{order.pk}/?afrekenen=1", fetch_redirect_response=False
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")
        self.assertFalse(OrderNoRevenue.objects.exists())

    def test_afrekenen_bij_afhalen_vraagt_de_keuze_en_rondt_dan_af(self) -> None:
        order = self._order("cod")
        response = self._complete(order)
        self.assertRedirects(
            response, f"/orders/{order.pk}/?afrekenen=1", fetch_redirect_response=False
        )
        self._complete(order, settlement_choice="pin")
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "pin"))

    def test_aan_de_balie_betaald_rondt_af_zonder_vraag(self) -> None:
        order = self._order("contant")
        self._complete(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_detail_toont_het_venster_alleen_als_het_nodig_is(self) -> None:
        nodig = self._detail(self._order(), "?afrekenen=1")
        self.assertContains(nodig, "Hoe is deze bestelling afgerekend?")
        self.assertContains(nodig, "Vrijwilligersvergoeding")
        self.assertTrue(nodig.context["settlement_open"])
        dicht = self._detail(self._order())
        self.assertFalse(dicht.context["settlement_open"])
        self.assertContains(self._detail(self._order("cod"), "?afrekenen=1"), "afgerekend?")
        self.assertNotContains(self._detail(self._order("contant"), "?afrekenen=1"), "afgerekend?")

    def test_betaalkaart_toont_geen_omzet_met_reden_en_toelichting(self) -> None:
        order = self._order()
        OrderNoRevenue.objects.create(
            tenant=self.tenant, order=order, reason_label="Gift", note="Voor de voedselbank"
        )
        response = self._detail(order)
        self.assertContains(response, "Geen omzet")
        self.assertContains(response, "Voor de voedselbank")
        self.assertNotContains(response, "Hoe is deze bestelling afgerekend?")

    def test_bestelling_van_andere_bakkerij_is_niet_bereikbaar(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere")
        order = self._order(tenant=andere)
        self.assertEqual(self._complete(order, settlement_choice="contant").status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_al_afgerond_krijgt_achteraf_een_reden(self) -> None:
        order = self._order(status="completed", completed_at=timezone.now())
        self.assertContains(self._detail(order), "Afrekening kiezen")
        reden = settlement.reasons_for(self.tenant).get(name="Gift")
        response = self._complete(
            order, settlement_choice="no_revenue", settlement_reason=str(reden.pk)
        )
        self.assertRedirects(response, f"/orders/{order.pk}/", fetch_redirect_response=False)
        self.assertEqual(OrderNoRevenue.objects.get(order=order).reason_label, "Gift")
        self.assertNotContains(self._detail(order), "Afrekening kiezen")

    def test_al_afgerond_zonder_keuze_opent_het_venster(self) -> None:
        order = self._order(status="completed", completed_at=timezone.now())
        response = self._complete(order)
        self.assertRedirects(
            response, f"/orders/{order.pk}/?afrekenen=1", fetch_redirect_response=False
        )
        self.assertFalse(OrderNoRevenue.objects.filter(order=order).exists())

    def test_al_afgerond_en_betaald_blijft_een_gewone_melding(self) -> None:
        order = self._order("mollie", status="completed", completed_at=timezone.now())
        response = self._complete(order, settlement_choice="contant")
        self.assertRedirects(response, f"/orders/{order.pk}/", fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertEqual(order.payment_method, "mollie")


class BulkSettlementTests(OrderSettlementViewTests):
    """De bulkactie "Voltooien" en de afrekening per rij vanuit de bestellijst."""

    def _json(self, name: str, data: dict[str, Any]) -> Any:
        import json

        return self.client.post(
            reverse(name), data=json.dumps(data), content_type="application/json"
        )

    def test_voltooien_rondt_af_wat_kan_en_geeft_de_rest_terug(self) -> None:
        betaald = self._order("contant")
        open_ = self._order("not_paid", billing_name="A. Jansen")
        data = self._json(
            "orders:bulk_status_api", {"order_ids": [betaald.pk, open_.pk], "action": "voltooien"}
        ).json()
        self.assertEqual((data["updated"], data["errors"]), (1, []))
        (rij,) = data["needs_settlement"]
        self.assertEqual(
            (rij["id"], rij["customer"], rij["total"]), (open_.pk, "A. Jansen", "12.50")
        )
        self.assertTrue(rij["url"].endswith(f"/orders/{open_.pk}/?afrekenen=1"))
        waarden = [optie["value"] for optie in data["settlement_options"]]
        self.assertEqual(waarden[:3], ["contant", "pin", "on_account"])
        self.assertEqual(len(waarden), 8)
        open_.refresh_from_db()
        self.assertEqual(open_.status, "ready_pickup")

    def test_keuzelijst_toont_de_klantnaam_ook_zonder_factuurnaam(self) -> None:
        # De productowner 20 dec 2026: zonder naam stond het bedrag los in het balkje.
        order = self._order("cod", billing_name="", billing_company="")
        data = self._json(
            "orders:bulk_status_api", {"order_ids": [order.pk], "action": "voltooien"}
        ).json()
        (rij,) = data["needs_settlement"]
        self.assertEqual(rij["customer"], self.customer.name)

    def test_afrekenen_bij_afhalen_komt_in_de_keuzelijst(self) -> None:
        order = self._order("cod")
        data = self._json(
            "orders:bulk_status_api", {"order_ids": [order.pk], "action": "voltooien"}
        ).json()
        self.assertEqual(data["updated"], 0)
        self.assertEqual([rij["id"] for rij in data["needs_settlement"]], [order.pk])

    def test_zonder_open_bestellingen_geen_keuzelijst(self) -> None:
        data = self._json(
            "orders:bulk_status_api",
            {"order_ids": [self._order("contant").pk], "action": "voltooien"},
        ).json()
        self.assertEqual((data["needs_settlement"], data["settlement_options"]), ([], []))

    def test_rij_afrekenen_met_betaalwijze_rondt_af(self) -> None:
        order = self._order()
        response = self._json("orders:settle_api", {"order_id": order.pk, "choice": "pin"})
        self.assertEqual(response.json(), {"ok": True, "order_id": order.pk})
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "pin"))

    def test_rij_afrekenen_met_reden_rondt_af_zonder_omzet(self) -> None:
        order = self._order()
        reden = settlement.reasons_for(self.tenant).get(name="Oninbaar")
        self._json("orders:settle_api", {"order_id": order.pk, "choice": f"reason:{reden.pk}"})
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(OrderNoRevenue.objects.get(order=order).reason_label, "Oninbaar")

    def test_ongeldige_keuze_of_kale_geen_omzet_wordt_geweigerd(self) -> None:
        order = self._order()
        for keuze in ("", "weet-niet", "no_revenue", "reason:999999", "reason:x"):
            with self.subTest(keuze=keuze):
                response = self._json("orders:settle_api", {"order_id": order.pk, "choice": keuze})
                self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_al_afgerekend_en_kapotte_invoer_geven_een_nette_fout(self) -> None:
        order = self._order("contant")
        response = self._json("orders:settle_api", {"order_id": order.pk, "choice": "contant"})
        self.assertEqual(response.status_code, 400)
        kapot = self.client.post(
            reverse("orders:settle_api"), data="geen json", content_type="application/json"
        )
        self.assertEqual(kapot.status_code, 400)

    def test_rij_van_andere_bakkerij_is_niet_bereikbaar(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Derde Bakkerij", slug="derde")
        order = self._order(tenant=andere)
        response = self._json("orders:settle_api", {"order_id": order.pk, "choice": "contant"})
        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_bestellijst_bevat_het_paneel(self) -> None:
        response = self.client.get(reverse("orders:list"))
        self.assertContains(response, "settle-panel")
        self.assertContains(response, "Deze bestellingen hebben nog een afrekening nodig.")
