"""Mislukte bestelpoging vastleggen met botfilter (orders/services/bestelpoging_log.py)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.http import HttpRequest
from django.test import RequestFactory

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.services.bestelpoging_log import (
    ACTIE_BOT,
    ACTIE_GEWEIGERD,
    MAX_REGELS,
    REDEN_BOTCONTROLE,
    REDEN_OVERIG,
    log_afgekeurde_invoer,
    log_bestelpoging,
    reden_voor_fout,
)
from orders.services.capacity_error import CapacityError
from products.models import PriceCategory, Product, ProductPrice

BROWSER_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
SHOP_HOST = "testserver"


class BestelpogingLogTests(TwoTenantTestCase):
    """Bekende klant altijd; echte gast als gast; bot alleen als kale teller."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "wout@boer.example"
        self.customer.save(update_fields=["email"])
        self.factory = RequestFactory()

    def _request(
        self,
        *,
        user: User | None = None,
        origin: str | None = f"https://{SHOP_HOST}",
        user_agent: str = BROWSER_UA,
    ) -> HttpRequest:
        extra: dict[str, str] = {"HTTP_USER_AGENT": user_agent}
        if origin is not None:
            extra["HTTP_ORIGIN"] = origin
        request = self.factory.post("/api/orders/", **extra)  # type: ignore[arg-type]
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = user or AnonymousUser()
        return request

    def _data(self, email: str = "gast@example.nl") -> dict[str, Any]:
        return {
            "customer_name": "Anna",
            "customer_email": email,
            "customer_phone": "0612345678",
            "fulfilment_type": "pickup",
            "pickup_date": date(2026, 10, 10),
            "lines": [{"product_id": 7, "quantity": 2}, {"product_id": 9, "quantity": 1}],
        }

    def _account_user(self) -> User:
        user = User.objects.create_user(username="sil-account", password="x")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        return user

    def _enige(self) -> ActivityLog:
        logs: list[ActivityLog] = list(ActivityLog.objects.all())
        self.assertEqual(len(logs), 1)
        return logs[0]

    def test_bekende_klant_via_account_wordt_op_de_klant_vastgelegd(self) -> None:
        user = self._account_user()
        log_bestelpoging(
            self._request(user=user),
            reden=REDEN_BOTCONTROLE,
            data=self._data(email="ander@adres.example"),
            melding="De beveiligingscontrole lukte niet.",
        )
        log = self._enige()
        self.assertEqual(log.action, ACTIE_GEWEIGERD)
        self.assertEqual((log.target_type, log.target_id), ("customer", self.customer.pk))
        self.assertEqual(log.tenant_id, self.tenant.pk)
        self.assertEqual(log.actor_id, user.pk)
        self.assertEqual(log.changes["reden"], REDEN_BOTCONTROLE)
        self.assertEqual(log.changes["melding"], "De beveiligingscontrole lukte niet.")
        self.assertEqual(log.changes["datum"], "2026-10-10")
        self.assertEqual(log.changes["fulfilment"], "pickup")
        self.assertEqual(
            log.changes["regels"],
            [{"product_id": 7, "aantal": 2}, {"product_id": 9, "aantal": 1}],
        )
        self.assertIsNone(log.ip_address)
        self.assertNotIn("user_agent", log.changes)

    def test_bekende_klant_via_email_binnen_de_tenant(self) -> None:
        log_bestelpoging(
            self._request(), reden=REDEN_BOTCONTROLE, data=self._data(email="WOUT@boer.example")
        )
        log = self._enige()
        self.assertEqual((log.target_type, log.target_id), ("customer", self.customer.pk))
        self.assertEqual(log.changes["email"], "WOUT@boer.example")

    def test_zelfde_email_bij_andere_tenant_koppelt_niet(self) -> None:
        Customer.objects.filter(pk=self.customer.pk).update(email="iemand@anders.example")
        self.other_customer.email = "wout@boer.example"
        self.other_customer.save(update_fields=["email"])
        log_bestelpoging(
            self._request(), reden=REDEN_BOTCONTROLE, data=self._data("wout@boer.example")
        )
        log = self._enige()
        self.assertEqual(log.target_type, "bestelpoging")
        self.assertIsNone(log.target_id)
        self.assertEqual(log.tenant_id, self.tenant.pk)

    def test_onbekende_gast_van_de_webshop_pagina_wordt_als_poging_vastgelegd(self) -> None:
        log_bestelpoging(self._request(), reden=REDEN_BOTCONTROLE, data=self._data())
        log = self._enige()
        self.assertEqual(log.action, ACTIE_GEWEIGERD)
        self.assertEqual(log.target_type, "bestelpoging")
        self.assertIsNone(log.target_id)
        self.assertIsNone(log.actor_id)
        self.assertEqual(log.changes["email"], "gast@example.nl")
        self.assertEqual(log.changes["telefoon"], "0612345678")
        self.assertEqual(log.target_label, "Anna")  # naam, nooit het mailadres

    def test_demo_bewaart_geen_gegevens_van_de_bezoeker(self) -> None:
        """Demo: de volgende bezoeker leest de backoffice, dus alleen de kale teller."""
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        log_bestelpoging(self._request(), reden=REDEN_BOTCONTROLE, data=self._data())
        log = self._enige()
        self.assertEqual(log.action, ACTIE_BOT)
        self.assertEqual(log.changes, {"reden": REDEN_BOTCONTROLE})
        self.assertEqual(log.target_label, "")

    def test_referer_van_de_eigen_shop_telt_als_webshop_pagina(self) -> None:
        request = self._request(origin=None)
        request.META["HTTP_REFERER"] = f"https://{SHOP_HOST}/checkout/"
        log_bestelpoging(request, reden=REDEN_BOTCONTROLE, data=self._data())
        self.assertEqual(self._enige().action, ACTIE_GEWEIGERD)

    def test_bot_zonder_herkomst_wordt_alleen_geteld(self) -> None:
        log_bestelpoging(self._request(origin=None), reden=REDEN_BOTCONTROLE, data=self._data())
        log = self._enige()
        self.assertEqual(log.action, ACTIE_BOT)
        self.assertEqual(log.changes, {"reden": REDEN_BOTCONTROLE})

    def test_herkomst_van_een_andere_host_is_een_bot(self) -> None:
        log_bestelpoging(
            self._request(origin="https://evil.example"), reden=REDEN_BOTCONTROLE, data=self._data()
        )
        self.assertEqual(self._enige().action, ACTIE_BOT)

    def test_bekende_bot_user_agent_wordt_alleen_geteld(self) -> None:
        log_bestelpoging(
            self._request(user_agent="python-requests/2.31"),
            reden=REDEN_BOTCONTROLE,
            data=self._data(),
        )
        log = self._enige()
        self.assertEqual(log.action, ACTIE_BOT)
        self.assertNotIn("email", log.changes)

    def test_lege_user_agent_wordt_alleen_geteld(self) -> None:
        log_bestelpoging(self._request(user_agent=""), reden=REDEN_BOTCONTROLE, data=self._data())
        self.assertEqual(self._enige().action, ACTIE_BOT)

    def test_afgekeurde_invoer_van_een_gast_wordt_alleen_geteld(self) -> None:
        log_bestelpoging(self._request(), reden="validatie", data=None)
        self.assertEqual(self._enige().action, ACTIE_BOT)

    def test_bekende_klant_zonder_herkomst_en_met_bot_ua_valt_nooit_weg(self) -> None:
        user = self._account_user()
        log_bestelpoging(
            self._request(user=user, origin=None, user_agent="curl/8.0"),
            reden="validatie",
            data=None,
        )
        log = self._enige()
        self.assertEqual(log.action, ACTIE_GEWEIGERD)
        self.assertEqual(log.target_id, self.customer.pk)
        self.assertEqual(log.changes, {"reden": "validatie", "melding": ""})

    def test_account_van_andere_tenant_telt_niet_als_bekende_klant(self) -> None:
        user = User.objects.create_user(username="ander-account", password="x")
        CustomerAccount.objects.create(
            user=user, customer=self.other_customer, tenant=self.other_tenant, is_active=True
        )
        log_bestelpoging(self._request(user=user, origin=None), reden="validatie", data=None)
        log = self._enige()
        self.assertEqual(log.action, ACTIE_BOT)
        self.assertEqual(log.tenant_id, self.tenant.pk)

    def test_groot_mandje_wordt_begrensd_maar_telt_alles(self) -> None:
        data = self._data()
        data["lines"] = [{"product_id": i, "quantity": 2} for i in range(500)]
        log_bestelpoging(self._request(), reden=REDEN_BOTCONTROLE, data=data, melding="x" * 5000)
        changes = self._enige().changes
        self.assertEqual(len(changes["regels"]), MAX_REGELS)
        self.assertEqual(changes["aantal_producten"], 1000)
        self.assertEqual(len(changes["melding"]), 300)

    def test_afgekeurde_invoer_herkent_bekende_klant_op_email(self) -> None:
        log_afgekeurde_invoer(
            self._request(origin=None),
            errors={"pickup_time_start": ["Dit tijdsblok is vol."]},
            initial_data={"customer_email": "WOUT@boer.example", "lines": "rommel"},
        )
        log = self._enige()
        self.assertEqual((log.action, log.target_id), (ACTIE_GEWEIGERD, self.customer.pk))
        self.assertEqual(
            log.changes,
            {
                "reden": "validatie",
                "melding": "Dit tijdsblok is vol.",
                "email": "WOUT@boer.example",
            },
        )

    def test_adresvraag_bij_verzenden_is_geen_weigering(self) -> None:
        log_afgekeurde_invoer(
            self._request(),
            errors={"shipping_address_1": "Klopt dit: Dorpsstraat 12 3?", "adres_voorstel": {}},
            initial_data={"customer_email": "wout@boer.example"},
        )
        self.assertFalse(ActivityLog.objects.exists())

    def test_afgekeurde_invoer_van_onbekende_of_ongeldige_afzender_telt_alleen(self) -> None:
        for initial in ({"customer_email": "gast@x.nl"}, {"customer_email": "x"}, ["lijst"]):
            with self.subTest(initial=initial):
                ActivityLog.objects.all().delete()
                log_afgekeurde_invoer(self._request(), errors={}, initial_data=initial)
                self.assertEqual(self._enige().action, ACTIE_BOT)

    def test_onbekende_reden_wordt_overig(self) -> None:
        log_bestelpoging(self._request(), reden="iets-raars", data=self._data())
        self.assertEqual(self._enige().changes["reden"], REDEN_OVERIG)

    def test_falend_loggen_gooit_niet(self) -> None:
        with patch(
            "orders.services.bestelpoging_log.log_activity", side_effect=RuntimeError("db weg")
        ):
            log_bestelpoging(self._request(), reden=REDEN_BOTCONTROLE, data=self._data())
        self.assertFalse(ActivityLog.objects.exists())


class RedenVoorFoutTests(TwoTenantTestCase):
    """Capaciteit is een eigen reden; elke andere checkout-fout is validatie."""

    def test_capacity_error_is_capaciteit(self) -> None:
        self.assertEqual(reden_voor_fout(CapacityError([], message="Vol.")), "capaciteit")

    def test_andere_fout_is_validatie(self) -> None:
        self.assertEqual(reden_voor_fout(ValueError("Minimaal bedrag.")), "validatie")


class GeschatBedragTests(TwoTenantTestCase):
    """Een poging bewaart een geschat bedrag volgens de klantgroep (ca., incl. btw)."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag.rate = Decimal("0.09")
        self.vat_laag.save(update_fields=["rate"])
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="B1", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("5.00")
        )
        self.zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, name="Horeca", slug="horeca", display_incl_vat=False
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.zakelijk, price=Decimal("4.00")
        )
        self.zonder_prijs = Product.objects.create(
            tenant=self.tenant, name="Nieuw", sku="N1", vat_category=self.vat_laag
        )

    def _log(self, email: str, lines: list[dict[str, int]]) -> dict[str, Any]:
        request = RequestFactory().post(
            "/api/orders/", HTTP_ORIGIN="https://testserver", HTTP_USER_AGENT=BROWSER_UA
        )
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        data = {"customer_email": email, "customer_name": "X", "lines": lines}
        log_bestelpoging(request, reden=REDEN_BOTCONTROLE, data=data)
        changes: dict[str, Any] = ActivityLog.objects.get().changes
        return changes

    def test_gast_rekent_met_de_standaardgroep_incl_btw(self) -> None:
        changes = self._log(
            "gast@x.nl",
            [
                {"product_id": self.brood.pk, "quantity": 3},
                {"product_id": self.zonder_prijs.pk, "quantity": 9},
            ],
        )
        self.assertEqual(changes["bedrag"], "16.35")  # 3 x 5,00 x 1,09; zonder prijs telt niet
        self.assertTrue(changes["bedrag_incl_btw"])

    def test_bekende_klant_rekent_met_zijn_eigen_groep(self) -> None:
        self.customer.email = "horeca@x.nl"
        self.customer.price_category = self.zakelijk
        self.customer.save(update_fields=["email", "price_category"])
        changes = self._log("horeca@x.nl", [{"product_id": self.brood.pk, "quantity": 10}])
        self.assertEqual(changes["bedrag"], "40.00")
        self.assertFalse(changes["bedrag_incl_btw"])

    def test_product_van_andere_tenant_telt_niet(self) -> None:
        vreemd = Product.objects.create(
            tenant=self.other_tenant, name="Geheim", sku="G", vat_category=self.other_vat_laag
        )
        changes = self._log("gast@x.nl", [{"product_id": vreemd.pk, "quantity": 2}])
        self.assertEqual(changes["bedrag"], "0.00")

    def test_schatting_die_faalt_breekt_het_vastleggen_niet(self) -> None:
        with patch("orders.services.bestelpoging_log.resolve_price", side_effect=RuntimeError):
            changes = self._log("gast@x.nl", [{"product_id": self.brood.pk, "quantity": 1}])
        self.assertNotIn("bedrag", changes)
        self.assertEqual(changes["reden"], REDEN_BOTCONTROLE)
