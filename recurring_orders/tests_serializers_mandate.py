"""Betaalwijze op de herhalingen-API (PLAN_HERHALING_INCASSO COMMIT_3).

De buitendeur weigert met exact dezelfde tekst als de service, en alleen de
bakker kan een incasso-herhaling starten.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.mandate import REASON_GATE_OFF

ENDPOINT = "/api/order-schedules/"
_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


def _mollie_methods(*codes: str) -> list[MagicMock]:
    """Een Mollie-methodenlijst met precies deze codes."""
    return [MagicMock(id=code) for code in codes]


class MandateApiTests(MadeFlowTestCase):
    """De buitendeur weigert met dezelfde tekst als de service."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )

    def _payload(self, **overrides: object) -> str:
        base: dict[str, object] = {
            "customer": self.customer.id,
            "template_order": self.template_order.id,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
        }
        base.update(overrides)
        return json.dumps(base)

    def _post(self, **overrides: object) -> Any:
        return self.client.post(
            ENDPOINT,
            data=self._payload(**overrides),
            content_type="application/json",
            HTTP_HOST=self.tenant.domain or "testserver",
        )

    def test_incasso_aanmaken_geeft_wachtende_herhaling(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertFalse(schedule.is_active)
        self.assertEqual(
            DirectDebitMandate.objects.for_tenant(self.tenant).count(),
            1,
        )

    def test_tweede_incasso_post_maakt_geen_tweede_wachtende_herhaling(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            eerste = self._post(payment_method="direct_debit")
            tweede = self._post(payment_method="direct_debit")

        self.assertEqual(eerste.status_code, 201, eerste.content)
        self.assertEqual(tweede.status_code, 400, tweede.content)
        self.assertIn("Er bestaat al een herhaling", tweede.content.decode())
        self.assertEqual(
            OrderSchedule.objects.filter(template_order=self.template_order).count(), 1
        )

    def test_poort_dicht_geeft_400_met_reden(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        response = self._post(payment_method="direct_debit")
        self.assertEqual(response.status_code, 400)
        self.assertIn(REASON_GATE_OFF, json.dumps(response.json()))

    def test_onbekende_betaalwijze_geeft_400(self) -> None:
        response = self._post(payment_method="ideal_direct")
        self.assertEqual(response.status_code, 400)

    def test_zonder_betaalwijze_blijft_bestaand_gedrag(self) -> None:
        response = self._post()
        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertTrue(schedule.is_active)
        self.assertEqual(DirectDebitMandate.objects.count(), 0)

    def _word_klant(self, *, allows_on_account: bool = False) -> None:
        """Zet de ingelogde gebruiker om van bakker naar gewone klant."""
        from core.models import TenantStaff

        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(is_active=False)
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=allows_on_account,
        )
        self.client.force_login(self.user)

    def test_klant_mag_zichzelf_machtigen(self) -> None:
        """De klant start zijn eigen vaste bestelling op incasso.

        De beveiliging zit niet in een rol maar in de flow: de herhaling ontstaat
        inactief en er wordt pas gebakken als de eerste bestelling via iDEAL
        betaald is.
        """
        self._word_klant()
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertFalse(schedule.is_active)
        self.assertEqual(DirectDebitMandate.objects.for_tenant(self.tenant).count(), 1)

    def test_klant_zonder_rekening_account_mag_incasso_kiezen(self) -> None:
        """allows_on_account is geen voorwaarde vooraf, maar een gevolg.

        Het rekening-account gaat pas aan als de eerste iDEAL-betaling binnen is
        (ensure_customer_account_for_mandate). Het vooraf eisen zou betekenen dat
        niemand zichzelf ooit kan machtigen.
        """
        self._word_klant(allows_on_account=False)
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 201, response.content)

    def test_klant_gestart_telt_niet_als_door_de_bakkerij_aangemaakt(self) -> None:
        """created_by_tenant moet vertellen wie hem echt startte.

        De backoffice-kolom leest dit veld letterlijk; stond het altijd op True,
        dan zag de bakker "Bakkerij" bij iets wat de klant zelf aanzette.
        """
        self._word_klant()
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertFalse(schedule.created_by_tenant)

    def test_bakker_gestart_blijft_op_de_bakkerij_staan(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit")

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(pk=response.json()["id"])
        self.assertTrue(schedule.created_by_tenant)

    def test_klant_mag_geen_ander_machtigen(self) -> None:
        """Zichzelf mag, een ander nooit: er ontstaat geen machtiging."""
        from customers.models import Customer

        self._word_klant(allows_on_account=True)
        ander = Customer.objects.create(
            tenant=self.tenant,
            name="Iemand anders",
            email="anders@example.com",
            price_category=self.customer.price_category,
        )
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            response = self._post(payment_method="direct_debit", customer=ander.pk)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(DirectDebitMandate.objects.for_tenant(self.tenant).count(), 0)

    def test_klant_die_mollie_meestuurt_komt_toch_op_rekening(self) -> None:
        """Besluit 19 nov 2026, 1a: een zelfgemaakt verzoek zet de afspraak niet op mollie.

        Op mollie maakt de generator elke week een order zonder betaallink die blijft
        hangen (incident 19 nov 2026).
        """
        self._word_klant(allows_on_account=True)
        for gekozen in ("mollie", "not_paid", "cod"):
            with self.subTest(gekozen=gekozen):
                OrderSchedule.objects.filter(template_order=self.template_order).delete()
                response = self._post(payment_method=gekozen)
                self.assertEqual(response.status_code, 201, response.content)
                schedule = OrderSchedule.objects.get(pk=response.json()["id"])
                assert schedule.template is not None
                self.assertEqual(schedule.template.payment_method, "on_account")

    def test_bakker_die_mollie_kiest_krijgt_rekening_en_contant_blijft(self) -> None:
        """Besluit 19 nov 2026, 2a: alleen wat in de generator blijft hangen gaat om."""
        for gekozen, verwacht in (("mollie", "on_account"), ("cod", "cod")):
            with self.subTest(gekozen=gekozen):
                OrderSchedule.objects.filter(template_order=self.template_order).delete()
                response = self._post(payment_method=gekozen)
                self.assertEqual(response.status_code, 201, response.content)
                schedule = OrderSchedule.objects.get(pk=response.json()["id"])
                assert schedule.template is not None
                self.assertEqual(schedule.template.payment_method, verwacht)
