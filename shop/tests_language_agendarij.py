"""Geplande leveringen in Mijn bestellingen in de taal van de klant (tekstbatch 61T005).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei.
"""

from __future__ import annotations

from datetime import date

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.models.audit_log import ActorType
from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
from shop.services.klant_status import GEPAUZEERD
from shop.tests_services_agenda import _AgendaBase
from shop.views.agenda import KomendItem

VERWACHT = {
    "nl": (
        "Gepland, het bestelnummer volgt op vr 8 mei </span>",
        "Deze vrijdag sla je over </span>",
        '<span class="order-status order-status-gedempt">Overgeslagen</span>',
        '<span class="order-status order-status-completed">Gepland</span>',
        "<strong>Winkel</strong>",
        "Vaste bestelling, elke vrijdag",
        '<span class="oc-date-strong">Vrijdag 22 mei 2026</span>',
    ),
    "en": (
        "Scheduled, you’ll get the order number on Fri 8 May </span>",
        "You’re skipping this Friday </span>",
        '<span class="order-status order-status-gedempt">Skipped</span>',
        '<span class="order-status order-status-completed">Scheduled</span>',
        "Collection at <strong>Winkel</strong>",
        "Recurring order, every Friday",
    ),
    "de": (
        "Geplant, die Bestellnummer folgt am Fr 8. Mai </span>",
        "Diesen Freitag lässt du aus </span>",
        '<span class="order-status order-status-gedempt">Ausgelassen</span>',
        "Abholung bei <strong>Winkel</strong>",
        "Wiederkehrende Bestellung, jeden Freitag",
        '<span class="oc-date-strong">Freitag, 22. Mai 2026</span>',  # komma en punt (76T019)
    ),
    "fr": (
        "Prévue, le numéro de commande suivra le ven 8 mai </span>",
        "Vous sautez ce vendredi </span>",
        '<span class="order-status order-status-completed">Prévue</span>',
        "Retrait chez <strong>Winkel</strong>",
        "Commande récurrente, chaque vendredi",
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class AgendarijTaalTests(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        klant = User.objects.create_user(username="agenda-taal", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.force_login(klant)
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 22),
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )

    def _html(self, taal: str) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        response = self.browser.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_geplande_rijen_in_vier_talen(self) -> None:
        self.location.name = "Winkel"
        self.location.save(update_fields=["name"])
        for taal, teksten in VERWACHT.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_gepauzeerd_en_locatienaam_met_html_ge_escaped(self) -> None:
        from shop.services.agenda import AgendaRij

        self.location.name = "<b>Kraam</b>"
        self.location.save(update_fields=["name"])
        rij = AgendaRij(
            datum=date(2026, 5, 15),
            soort="gepauzeerd",
            schedule=self.schedule,
            status_label=GEPAUZEERD,
        )
        with translation.override("de"):
            html = render_to_string("shop/account/_agenda_rij.html", {"item": KomendItem(rij=rij)})
        platte = " ".join(html.split())
        self.assertIn("Deine wiederkehrende Bestellung ist pausiert", platte)
        self.assertIn(">Pausiert</span>", platte)
        self.assertIn("Abholung bei <strong>&lt;b&gt;Kraam&lt;/b&gt;</strong>", platte)
