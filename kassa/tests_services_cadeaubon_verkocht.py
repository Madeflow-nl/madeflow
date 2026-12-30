"""Na een bonverkoop: de code voor het kassascherm, alleen voor de eigen kassamedewerker."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.services.cadeaubon import verkochte_bonnen
from vouchers.services.issuance import vouchers_for_order
from vouchers.tests_hulp import maak_bonproduct, maak_product, verkoop, zet_bonnen_aan


@override_settings(ALLOWED_HOSTS=["*"])
class VerkochteBonTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        zet_bonnen_aan(self.tenant)
        bon = maak_bonproduct(self.tenant, self.price_category, "25.00")
        coupe = maak_product(self.tenant, self.price_category, self.vat_laag)
        self.order = verkoop(self.tenant, [{"product_id": bon.pk, "quantity": 2}]).order
        self.gewoon = verkoop(self.tenant, [{"product_id": coupe.pk, "quantity": 1}]).order
        self.codes = [b.code for b in vouchers_for_order(self.order)]
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client = Client()
        self.client.login(username="kassa1", password="pw")

    def _get(self, order_id: object, client: Client | None = None) -> object:
        return (client or self.client).get(
            f"/api/cadeaubon/verkocht/?order_id={order_id}", HTTP_HOST=self.kassa_host
        )

    def test_verkochte_bonnen_met_code_bedrag_en_geldigheid(self) -> None:
        bonnen = verkochte_bonnen(tenant=self.tenant, order_id=self.order.pk)
        self.assertEqual([b["code"] for b in bonnen], self.codes)
        self.assertEqual(bonnen[0]["bedrag"], "25.00")
        self.assertIsNone(bonnen[0]["geldig_tot"])
        self.assertEqual(len(self.codes[0]), 14)

    def test_verkoop_zonder_bon_geeft_een_lege_lijst(self) -> None:
        self.assertEqual(verkochte_bonnen(tenant=self.tenant, order_id=self.gewoon.pk), [])

    def test_bestelling_van_een_andere_bakkerij_geeft_niets(self) -> None:
        zet_bonnen_aan(self.other_tenant)
        self.assertEqual(verkochte_bonnen(tenant=self.other_tenant, order_id=self.order.pk), [])

    def test_endpoint_geeft_de_codes_aan_de_kassamedewerker(self) -> None:
        resp = self._get(self.order.pk)
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        self.assertEqual([b["code"] for b in resp.json()["bonnen"]], self.codes)  # type: ignore[attr-defined]

    def test_endpoint_weigert_zonder_login_en_een_kapot_ordernummer(self) -> None:
        self.assertEqual(self._get(self.order.pk, Client()).status_code, 302)  # type: ignore[attr-defined]
        self.assertEqual(self._get("abc").status_code, 400)  # type: ignore[attr-defined]

    def test_code_tonen_wordt_gelogd_met_alleen_de_laatste_vier_tekens(self) -> None:
        from core.models import ActivityLog

        verkochte_bonnen(tenant=self.tenant, order_id=self.order.pk, actor=self.user)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="gift_voucher_code_shown").get()
        self.assertEqual(log.actor, self.user)
        self.assertNotIn(self.codes[0], str(log.changes))
        self.assertIn(self.codes[0][-4:], str(log.changes))

    def test_oude_verkoop_en_webshopbestelling_geven_geen_code_aan_de_kassa(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from orders.models import Order

        Order.objects.filter(pk=self.order.pk).update(
            order_date=timezone.now() - timedelta(hours=25)
        )
        self.assertEqual(verkochte_bonnen(tenant=self.tenant, order_id=self.order.pk), [])
        Order.objects.filter(pk=self.order.pk).update(
            order_date=timezone.now(), fulfilment_type="pickup"
        )
        self.assertEqual(verkochte_bonnen(tenant=self.tenant, order_id=self.order.pk), [])
        self.assertEqual(self._get(self.order.pk).json()["bonnen"], [])  # type: ignore[attr-defined]

    def test_kassaverkoop_met_bon_is_alleen_een_eigen_recente_kassaverkoop(self) -> None:
        from kassa.services.cadeaubon import kassaverkoop_met_bon

        self.assertEqual(
            kassaverkoop_met_bon(tenant=self.tenant, order_id=self.order.pk), self.order
        )
        zet_bonnen_aan(self.other_tenant)
        self.assertIsNone(kassaverkoop_met_bon(tenant=self.other_tenant, order_id=self.order.pk))
        self.tenant.gift_vouchers_enabled = False
        self.assertIsNone(kassaverkoop_met_bon(tenant=self.tenant, order_id=self.order.pk))
