"""Mijn bestellingen als agenda (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_21).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood vanaf vr 15 mei, klaarstaand
vr 8 mei. De bakkerij maakt een bestelling 7 dagen vóór de leverdag (standaard).
"""

from __future__ import annotations

from datetime import date

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.models import TenantStaff
from recurring_orders.models import SOORT_OVERSLAAN
from shop.tests_services_agenda import VR_8, _AgendaBase


@override_settings(ROOT_URLCONF="shop.urls")
class AgendaPaginaTests(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="agenda-klant", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        # De basis heeft al een account voor deze klant; koppel er een inlog aan.
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="agenda-klant", password="pw")

    def _html(self) -> str:
        response = self.browser.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def _komend(self, html: str) -> str:
        begin = html.index('<h2 class="group-title">Komend</h2>')
        return html[begin : html.index('id="vaste-bestelling"', begin)]

    def test_secties_in_volgorde(self) -> None:
        html = self._html()
        komend = html.index('<h2 class="group-title">Komend</h2>')
        vast = html.index('<h2 class="group-title">Je vaste bestelling</h2>')
        self.assertLess(komend, vast)
        self.assertIn("4 leveringen", html)

    def test_klaarstaande_bestelling_als_orderkaart_en_niet_dubbel(self) -> None:
        komend = self._komend(self._html())
        self.assertEqual(komend.count(f"Bestelling {self.klaar.order_number}"), 1)
        self.assertIn(f"/account/bestellingen/{self.klaar.pk}/wijzig/", komend)

    def test_geplande_rijen_op_datum_met_ritme(self) -> None:
        komend = self._komend(self._html())
        dagen = [
            "Vrijdag 8 mei 2026",
            "Vrijdag 15 mei 2026",
            "Vrijdag 22 mei 2026",
            "Vrijdag 29 mei 2026",
        ]
        posities = [komend.index(d) for d in dagen]
        self.assertEqual(posities, sorted(posities))
        self.assertIn("Gepland, het bestelnummer volgt op vr 8 mei", komend)
        self.assertIn("Vaste bestelling, elke vrijdag", komend)
        self.assertIn("2x Brood", komend)

    def test_overgeslagen_rij_is_gedempt(self) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.models import ScheduleRunException

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 22),
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        komend = self._komend(self._html())
        self.assertIn("account-order-card--gedempt", komend)
        self.assertIn("Deze vrijdag sla je over", komend)

    def test_losse_bestelling_op_dezelfde_dag_is_een_eigen_rij(self) -> None:
        from decimal import Decimal

        los = self._order(VR_8)
        self._regel(los, self.croissant, 1, Decimal("2.00"))
        komend = self._komend(self._html())
        self.assertIn(f"Bestelling {los.order_number}", komend)
        self.assertIn(f"Bestelling {self.klaar.order_number}", komend)
        self.assertIn("5 leveringen", self._html())
