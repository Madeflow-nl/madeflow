"""Het herhalingen-overzicht van de bakker (PLAN_INCASSO_WACHTTOESTAND COMMIT_9).

Wat hier vastligt: een wachtende aanvraag staat standaard in de lijst, een
gestopte niet, en wachtend telt niet mee als actief.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.tests_closure_skip import (
    _make_delivery_template_order,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_shipping_product,
    _make_template_order,
)

URL = "/herhalingen/"


def _schedule(
    tenant: Tenant,
    customer: Customer,
    *,
    actief: bool = True,
    wachtend: bool = False,
) -> OrderSchedule:
    vandaag = timezone.localdate()
    template_order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("8.00"),
    )
    return OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency="weekly",
        start_date=vandaag,
        next_run_date=vandaag + timedelta(days=2),
        created_by_tenant=True,
        is_active=actief,
        awaiting_confirmation=wachtend,
    )


class RecurringOverviewWachtendTests(MadeFlowTestCase):
    """De bakker ziet zonder filter wie er nog moet bevestigen."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["name"])

    def test_wachtende_aanvraag_staat_in_de_standaardlijst(self) -> None:
        """Besluit 3: niet achter het alles-filter.

        Daar moet de bakker juist iets mee: opnieuw sturen zolang het nog kan.
        """
        wachtend = _schedule(self.tenant, self.customer, actief=False, wachtend=True)

        inhoud = self.client.get(URL).content.decode()

        self.assertIn("Wacht op bevestiging", inhoud)
        self.assertIn(f"confirmStop({wachtend.pk})", inhoud)

    def test_gestopte_herhaling_blijft_achter_het_filter(self) -> None:
        gestopt = _schedule(self.tenant, self.customer, actief=False, wachtend=False)

        standaard = self.client.get(URL).content.decode()
        alles = self.client.get(f"{URL}?status=all").content.decode()

        self.assertNotIn(f"confirmStop({gestopt.pk})", standaard)
        self.assertIn(f"customers/{gestopt.customer_id}/", alles)
        self.assertIn("Gestopt", alles)

    def test_wachtend_telt_niet_mee_als_actief(self) -> None:
        _schedule(self.tenant, self.customer, actief=True)
        _schedule(self.tenant, self.customer, actief=False, wachtend=True)

        inhoud = self.client.get(URL).content.decode()

        self.assertIn("1 actief", inhoud)
        self.assertIn("1 wacht op bevestiging", inhoud)

    def test_wachtende_aanvraag_toont_de_vervaldatum(self) -> None:
        """Zodat opnieuw sturen op tijd kan; zelfde bron als de opruimtaak."""
        wachtend = _schedule(self.tenant, self.customer, actief=False, wachtend=True)
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=wachtend,
            status=DirectDebitMandate.STATUS_PENDING,
            invite_sent_at=timezone.now(),
        )

        inhoud = self.client.get(URL).content.decode()

        vervalt = timezone.localtime(timezone.now() + timedelta(days=7))
        self.assertIn(f"vervalt {vervalt.day} ", inhoud)

    def test_wachtende_aanvraag_kun_je_niet_pauzeren(self) -> None:
        """Er loopt niets; pauzeren zou een knop zijn die niets betekent."""
        wachtend = _schedule(self.tenant, self.customer, actief=False, wachtend=True)

        inhoud = self.client.get(URL).content.decode()

        self.assertNotIn(f"openPause({wachtend.pk})", inhoud)
        self.assertIn("Aanvraag intrekken", inhoud)


class RecurringOverviewTenantTests(TwoTenantTestCase):
    """Misbruikscenario: een herhaling van een andere bakkerij."""

    def test_wachtende_aanvraag_van_een_andere_bakkerij_staat_er_niet(self) -> None:
        van_ander = _schedule(self.other_tenant, self.other_customer, actief=False, wachtend=True)

        inhoud = self.client.get(URL, HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        self.assertNotIn(self.other_customer.name, inhoud)
        self.assertNotIn(f"confirmStop({van_ander.pk})", inhoud)


class OverzichtQuerybudgetTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een bezorgafspraak erbij mag de lijst geen query per rij kosten.

    Het plan zette dat als eis: geen extra query in de lijst. Het adres wordt
    daarom alleen in het paneel opgehaald, niet per rij; de lijst toont het niet.
    """

    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        _make_shipping_product(self.tenant, self.vat_laag, self.price_category)
        self.locatie = _make_pickup_location(self.tenant)

    def _afhaalafspraak(self) -> None:
        _make_schedule(
            self.tenant,
            self.customer,
            _make_template_order(self.tenant, self.customer, self.product, self.locatie),
            next_run=date(2026, 5, 9),
        )

    def _bezorgafspraak(self) -> None:
        _make_schedule(
            self.tenant,
            self.customer,
            _make_delivery_template_order(self.tenant, self.customer, self.product),
            next_run=date(2026, 5, 10),
        )

    def test_een_bezorgafspraak_kost_niet_meer_queries_dan_een_afhaalafspraak(self) -> None:
        self._afhaalafspraak()
        with CaptureQueriesContext(connection) as met_een:
            self.client.get(reverse("recurring-overview"))

        self._bezorgafspraak()
        with CaptureQueriesContext(connection) as met_twee:
            self.client.get(reverse("recurring-overview"))

        self.assertLessEqual(len(met_twee.captured_queries), len(met_een.captured_queries))
